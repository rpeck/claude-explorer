"""G3 (#170): the Antigravity archive copier, ``backend.antigravity.copier.sync_home``.

Acceptance tests from the G3 brief and plan v5 (A1, A2, A3, A5, A15, §4.1, §6).
The interface:

- ``sync_home(home, archive_dir, report)``: one pass over one home. G4 calls it
  inside ``run_locked_pass(ctx, source_home=home, archive_dir=archive, ...)``
  with ``archive = <data_dir>/antigravity/<home_key(home)>``, so these tests
  call it the same way. It writes only under ``archive_dir``.
- The layout::

      transcripts/<id>.jsonl          sync_stream of transcript_full.jsonl, else transcript.jsonl
      transcripts/<id>.meta.json      sync_stream's own state
      transcripts/<id>.rev-<n>.jsonl  sync_stream's revisions
      conversations/<id>.json         the summary snapshot
      subagents/<id>/<child>.json     .system_generated/subagents/*.json
      messages/<id>/<msg>.json        .system_generated/messages/*.json (read.json too)
      artifacts/<id>/<name>           brain/<id>/*.md and *.md.metadata.json only

- The snapshot: ``version`` 1, ``conversation_id``, ``home_name``,
  ``source_file``, ``summary`` (the G2 row or null), ``summary_seen_at``.

Every test that needs the coder's module is a strict xfail until G3 lands.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from backend import config
from backend.antigravity.summaries import read_summaries
from backend.archive_sync import (
    LOCK_FILE_NAME,
    SyncContext,
    SyncReport,
    home_key,
    run_locked_pass,
)
from backend.tests import antigravity_fake as af
from backend.tests.test_antigravity_summaries import (
    assert_home_rules,
    guarded,
    snapshot,
)

LAYOUT = ("transcripts", "conversations", "subagents", "messages", "artifacts")
FULL, SHORT = "transcript_full.jsonl", "transcript.jsonl"
SNAPSHOT_KEYS = {"version", "conversation_id", "home_name", "source_file", "summary", "summary_seen_at"}
DB = "conversation_summaries.db"

#: Conversations with a ``brain/`` folder (SUMMARY_ONLY has only a row).
BRAIN = {
    "cli": tuple(c for c in af.ALL_CLI if c != af.SUMMARY_ONLY),
    "desktop": af.ALL_DESKTOP,
}
ALL = {"cli": af.ALL_CLI, "desktop": af.ALL_DESKTOP}
#: The sidecars that the fake writes: conversation -> file stems.
SUBAGENTS = {
    "cli": {af.PARENT: (af.CHILD,)},
    "desktop": {af.DESKTOP_PARENT: (af.DESKTOP_CHILD,)},
}
MESSAGES = {
    "cli": {af.PARENT: (af.MSG_TO_PARENT, af.MSG_NOTICE, "read"), af.CHILD: (af.MSG_TO_CHILD, "read")},
    "desktop": {
        af.DESKTOP_PARENT: (af.MSG_TO_DESKTOP_PARENT, "read"),
        af.DESKTOP_CHILD: (af.MSG_TO_DESKTOP_CHILD, "read"),
    },
}
#: The artifacts these tests add: conversation -> Markdown names.
ARTIFACTS = {
    "cli": {af.PLAIN: ("task.md", "walkthrough.md"), af.PARENT: ("implementation_plan.md",)},
    "desktop": {af.DESKTOP_PARENT: ("task.md",)},
}
#: Files in ``brain/<id>/`` that are not artifacts of the layout.
DECOYS = ("task.md.resolved", "task.md.resolved.0", "notes.txt", "sketch.png", "drafts/inner.md")

SECRET = b"OUTSIDE-THE-HOME-6f1d"


def _cid(n: int) -> str:
    return f"a6000000-0000-4000-8000-{0xC00 + n:012x}"


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def sys_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The private copies of the summary read go to a temp folder of this test."""
    folder = tmp_path / "systmp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture
def gemini(tmp_path: Path) -> Path:
    return tmp_path / "gemini"


@pytest.fixture
def data(tmp_path: Path) -> Path:
    folder = tmp_path / "data"
    folder.mkdir()
    return folder


def _add_artifacts(home: Path, kind: str) -> None:
    for conv, names in ARTIFACTS[kind].items():
        for name in names:
            af.write_artifact(home, conv, name, f"# {name}\n\nSynthetic plan for {conv[-4:]}.\n")


@pytest.fixture
def cli(gemini: Path) -> Path:
    home = af.build_antigravity_home(gemini, "cli")
    _add_artifacts(home, "cli")
    for decoy in DECOYS:
        path = home / "brain" / af.PLAIN / decoy
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not an artifact of the layout\n")
    return home


@pytest.fixture
def desktop(gemini: Path, cli: Path) -> Path:
    """The desktop home, next to the CLI home (its summary database lists the CLI rows too)."""
    home = af.build_antigravity_home(gemini, "desktop")
    _add_artifacts(home, "desktop")
    return home


@pytest.fixture(params=["cli", "desktop"], ids=["cli", "desk"])
def kind(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture
def home(kind: str, request: pytest.FixtureRequest) -> Path:
    return request.getfixturevalue(kind)


def archive_of(data: Path, home: Path) -> Path:
    return data / "antigravity" / home_key(home)


def run_pass(home: Path, archive: Path) -> SyncReport:
    """One pass, the way G4 calls it."""
    from backend.antigravity.copier import sync_home

    ctx = SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=10)
    report = run_locked_pass(
        ctx, source_home=home, archive_dir=archive, body=lambda r: sync_home(home, archive, r)
    )
    assert report.skipped_reason is None, report.skipped_reason
    return report


def tree(root: Path) -> dict[str, tuple[int, int, str]]:
    """Every file under root (not the lock file): size, mtime, and content hash."""
    out: dict[str, tuple[int, int, str]] = {}
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            p = Path(dirpath) / f
            rel = p.relative_to(root).as_posix()
            if rel == LOCK_FILE_NAME:
                continue
            st = p.stat()
            out[rel] = (st.st_size, st.st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
    return out


def whole_lines(data: bytes) -> bytes:
    return data[: data.rfind(b"\n") + 1]


def src(home: Path, conv: str, name: str = FULL) -> Path:
    return af.system_dir(home, conv) / "logs" / name


def copy_of(archive: Path, conv: str) -> bytes:
    return (archive / "transcripts" / f"{conv}.jsonl").read_bytes()


def snap(archive: Path, conv: str) -> dict[str, Any]:
    return json.loads((archive / "conversations" / f"{conv}.json").read_bytes())


def revisions(archive: Path, conv: str) -> list[str]:
    folder = archive / "transcripts"
    return sorted(p.name for p in folder.glob(f"{conv}.rev-*.jsonl")) if folder.is_dir() else []


def expected_files(kind: str) -> set[str]:
    out: set[str] = set()
    for conv in BRAIN[kind]:
        out |= {f"transcripts/{conv}.jsonl", f"transcripts/{conv}.meta.json"}
    out |= {f"conversations/{conv}.json" for conv in ALL[kind]}
    for conv, stems in SUBAGENTS[kind].items():
        out |= {f"subagents/{conv}/{s}.json" for s in stems}
    for conv, stems in MESSAGES[kind].items():
        out |= {f"messages/{conv}/{s}.json" for s in stems}
    for conv, names in ARTIFACTS[kind].items():
        out |= {f"artifacts/{conv}/{n}" for n in names}
        out |= {f"artifacts/{conv}/{n}.metadata.json" for n in names}
    return out


def skipped_ids(report: SyncReport) -> int:
    """The skipped-id count. The brief names no key, so any count whose name says "skip"."""
    return sum(v for k, v in report.counts.items() if "skip" in k)


def append_line(path: Path, line: dict[str, Any]) -> None:
    with open(path, "ab") as fh:
        fh.write(af.encode_lines([line]))


def in_pass_window(value: Any, start: datetime, end: datetime) -> bool:
    when = datetime.fromisoformat(value)
    assert when.tzinfo is not None, f"summary_seen_at has no time zone: {value!r}"
    return start - timedelta(seconds=1) <= when <= end + timedelta(seconds=1)


def delete_row(home: Path, conv: str) -> None:
    with contextlib.closing(sqlite3.connect(home / DB)) as conn, conn:
        conn.execute("DELETE FROM conversation_summaries WHERE conversation_id = ?", (conv,))


# ---------------------------------------------------------------------------
# The fake's own helpers (no coder code)
# ---------------------------------------------------------------------------


def test_the_fake_writes_artifacts_and_the_row_of_the_cleaned_case(tmp_path: Path) -> None:
    home = tmp_path / "h"
    doc, meta = af.write_artifact(home, af.PLAIN, "task.md", "# Plan\n")
    assert doc == home / "brain" / af.PLAIN / "task.md" and doc.read_bytes() == b"# Plan\n"
    assert meta.name == "task.md.metadata.json" and isinstance(json.loads(meta.read_bytes()), dict)
    row = af.cleaned_row(home)
    assert (row["conversation_id"], row["app_data_dir"]) == (af.CLEANED, "antigravity-cli")
    assert row["step_count"] == len(af.case_lines(home, af.CLEANED)) == 4


# ---------------------------------------------------------------------------
# The interface
# ---------------------------------------------------------------------------


def test_the_layout_constants_have_the_brief_values() -> None:
    from backend.antigravity import copier

    mod = copier if hasattr(copier, "TRANSCRIPTS_DIR") else importlib.import_module(
        "backend.antigravity.archive_layout"
    )
    names = (mod.TRANSCRIPTS_DIR, mod.CONVERSATIONS_DIR, mod.SUBAGENTS_DIR, mod.MESSAGES_DIR, mod.ARTIFACTS_DIR)
    assert names == LAYOUT


def test_the_copier_stays_in_the_mcp_closure() -> None:
    """MCP closure: only the standard library, orjson, and backend modules."""
    importlib.import_module("backend.antigravity.copier")
    code = (
        "import sys, backend.antigravity.copier\n"
        "bad = {'fastapi', 'starlette', 'uvicorn', 'weasyprint', 'mitmproxy', 'watchdog', 'playwright', 'click'}\n"
        "print(sorted({m.split('.')[0] for m in sys.modules} & bad))\n"
    )
    root = Path(__file__).resolve().parents[2]
    out = subprocess.run([sys.executable, "-c", code], check=False, cwd=root, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]", out.stdout


# ---------------------------------------------------------------------------
# Every case of the fake: the layout, the sidecars, the artifacts
# ---------------------------------------------------------------------------


def test_every_case_is_copied_into_the_layout_and_nothing_else(home: Path, kind: str, data: Path) -> None:
    archive = archive_of(data, home)
    report = run_pass(home, archive)
    assert set(tree(archive)) == expected_files(kind)
    for conv in BRAIN[kind]:
        assert copy_of(archive, conv) == whole_lines(src(home, conv).read_bytes()), conv
    sysgen = {"subagents": SUBAGENTS[kind], "messages": MESSAGES[kind]}
    for part, convs in sysgen.items():
        for conv, stems in convs.items():
            for s in stems:
                want = (af.system_dir(home, conv) / part / f"{s}.json").read_bytes()
                assert (archive / part / conv / f"{s}.json").read_bytes() == want, (part, conv, s)
    for conv, names in ARTIFACTS[kind].items():
        for n in (*names, *(f"{x}.metadata.json" for x in names)):
            assert (archive / "artifacts" / conv / n).read_bytes() == (home / "brain" / conv / n).read_bytes()
    assert report.counts["copied"] >= len(BRAIN[kind])
    assert (report.counts["appended"], report.counts["revisions"]) == (0, 0)
    assert report.wrote_any is True


def test_each_conversation_gets_a_snapshot_of_its_own_summary_row(home: Path, kind: str, data: Path) -> None:
    archive = archive_of(data, home)
    rows = read_summaries(home).rows
    assert rows is not None
    start = datetime.now(UTC)
    run_pass(home, archive)
    end = datetime.now(UTC)
    assert sorted(p.stem for p in (archive / "conversations").iterdir()) == sorted(ALL[kind])
    for conv in ALL[kind]:
        s = snap(archive, conv)
        assert SNAPSHOT_KEYS <= s.keys(), (conv, sorted(s))
        assert (s["version"], s["conversation_id"], s["home_name"]) == (1, conv, home.name)
        assert s["source_file"] == (FULL if conv in BRAIN[kind] else None), conv
        assert s["summary"] == rows.get(conv), conv
        if rows.get(conv) is None:  # CLEANED: never had a row in this archive
            assert s["summary_seen_at"] is None, conv
        else:
            assert in_pass_window(s["summary_seen_at"], start, end), (conv, s["summary_seen_at"])
    if kind == "cli":
        assert snap(archive, af.CLEANED)["summary"] is None
        assert snap(archive, af.SUMMARY_ONLY)["summary"]["conversation_id"] == af.SUMMARY_ONLY


def test_the_desktop_home_does_not_copy_the_cli_rows_it_lists(desktop: Path, data: Path) -> None:
    every = read_summaries(desktop, all_homes=True).rows
    assert every is not None and set(af.ALL_CLI) - {af.CLEANED} <= set(every)  # the database lists them
    archive = archive_of(data, desktop)
    run_pass(desktop, archive)
    names = "\n".join(tree(archive))
    for conv in af.ALL_CLI:
        assert conv not in names, conv
    assert {snap(archive, c)["home_name"] for c in af.ALL_DESKTOP} == {"antigravity"}


def test_two_homes_write_only_their_own_archive_folders(cli: Path, desktop: Path, data: Path) -> None:
    keep = data / "keep.txt"
    keep.write_bytes(b"x")
    run_pass(cli, archive_of(data, cli))
    run_pass(desktop, archive_of(data, desktop))
    assert archive_of(data, cli) != archive_of(data, desktop)
    allowed = (archive_of(data, cli), archive_of(data, desktop))
    for path in data.rglob("*"):
        if path.is_file() and path != keep:
            assert any(path.is_relative_to(a) for a in allowed), path
    assert set(tree(archive_of(data, cli))) == expected_files("cli")
    assert set(tree(archive_of(data, desktop))) == expected_files("desktop")


# ---------------------------------------------------------------------------
# The copy rules
# ---------------------------------------------------------------------------


def test_a_second_pass_changes_nothing(home: Path, kind: str, data: Path) -> None:
    archive = archive_of(data, home)
    run_pass(home, archive)
    before = tree(archive)
    time.sleep(0.05)  # a rewrite of the same bytes would show in the mtime
    report = run_pass(home, archive)
    assert tree(archive) == before
    assert report.wrote_any is False
    assert (report.counts["copied"], report.counts["appended"], report.counts["revisions"]) == (0, 0, 0)
    assert report.counts["unchanged"] >= len(BRAIN[kind])


def test_a_step_added_to_the_source_is_appended(cli: Path, data: Path) -> None:
    archive = archive_of(data, cli)
    run_pass(cli, archive)
    old = copy_of(archive, af.PLAIN)
    inode = os.stat(archive / "transcripts" / f"{af.PLAIN}.jsonl").st_ino
    at = af._t("2026-12-17", "09:01:00")
    append_line(src(cli, af.PLAIN), af.user_input(2, at, "And a second word?"))
    append_line(src(cli, af.PLAIN), af.planner(3, at, content="wick"))
    report = run_pass(cli, archive)
    new = copy_of(archive, af.PLAIN)
    assert new == src(cli, af.PLAIN).read_bytes() and new.startswith(old) and len(new) > len(old)
    assert os.stat(archive / "transcripts" / f"{af.PLAIN}.jsonl").st_ino == inode  # appended in place
    assert (report.counts["appended"], report.counts["revisions"]) == (1, 0)
    assert revisions(archive, af.PLAIN) == []


def test_a_last_line_with_no_newline_is_copied_only_when_it_is_complete(cli: Path, data: Path) -> None:
    source = src(cli, af.DAMAGED)
    raw = source.read_bytes()
    assert raw.endswith(af.PARTIAL_LINE.encode()) and not raw.endswith(b"\n")
    archive = archive_of(data, cli)
    run_pass(cli, archive)
    assert copy_of(archive, af.DAMAGED) == whole_lines(raw)
    assert af.PARTIAL_LINE.encode() not in copy_of(archive, af.DAMAGED)
    assert af.DAMAGED_LINE.encode() + b"\n" in copy_of(archive, af.DAMAGED)  # a damaged whole line is copied

    with open(source, "ab") as fh:  # still no newline
        fh.write(b'NE","created_at":"2026-12-17T09:40:20Z"')
    run_pass(cli, archive)
    assert copy_of(archive, af.DAMAGED) == whole_lines(raw)

    with open(source, "ab") as fh:
        fh.write(b',"content":"compost"}\n')
    report = run_pass(cli, archive)
    assert copy_of(archive, af.DAMAGED) == source.read_bytes()
    assert json.loads(copy_of(archive, af.DAMAGED).splitlines()[-1])["status"] == "DONE"
    assert (report.counts["appended"], report.counts["revisions"]) == (1, 0)


def test_a_rewritten_source_keeps_the_old_copy_as_a_revision(cli: Path, data: Path) -> None:
    archive = archive_of(data, cli)
    run_pass(cli, archive)
    old = copy_of(archive, af.LONG)
    lines = af.case_lines(cli, af.LONG)
    compacted = [lines[0], lines[1], af.result(2, af._t("2026-12-17", "09:15:06"), "Output compacted."), lines[3]]
    src(cli, af.LONG).write_bytes(af.encode_lines(compacted))
    assert not src(cli, af.LONG).read_bytes().startswith(old)
    report = run_pass(cli, archive)
    assert revisions(archive, af.LONG) == [f"{af.LONG}.rev-1.jsonl"]
    assert (archive / "transcripts" / f"{af.LONG}.rev-1.jsonl").read_bytes() == old
    assert copy_of(archive, af.LONG) == src(cli, af.LONG).read_bytes()
    assert report.counts["revisions"] == 1
    again = run_pass(cli, archive)
    assert revisions(archive, af.LONG) == [f"{af.LONG}.rev-1.jsonl"] and again.counts["revisions"] == 0


def test_a_switch_from_the_short_to_the_full_transcript_keeps_the_short_copy(cli: Path, data: Path) -> None:
    full_bytes = src(cli, af.LONG).read_bytes()
    short_bytes = src(cli, af.LONG, SHORT).read_bytes()
    assert not full_bytes.startswith(short_bytes)  # the short form cut a step, so this is a divergence
    src(cli, af.LONG).unlink()
    archive = archive_of(data, cli)
    run_pass(cli, archive)
    assert copy_of(archive, af.LONG) == short_bytes
    assert snap(archive, af.LONG)["source_file"] == SHORT

    src(cli, af.LONG).write_bytes(full_bytes)
    run_pass(cli, archive)
    assert copy_of(archive, af.LONG) == full_bytes
    assert revisions(archive, af.LONG) == [f"{af.LONG}.rev-1.jsonl"]
    assert (archive / "transcripts" / f"{af.LONG}.rev-1.jsonl").read_bytes() == short_bytes
    assert snap(archive, af.LONG)["source_file"] == FULL


def test_a_changed_summary_row_rewrites_only_its_snapshot(cli: Path, data: Path) -> None:
    archive = archive_of(data, cli)
    run_pass(cli, archive)
    before = tree(archive)
    seen = datetime.fromisoformat(snap(archive, af.PLAIN)["summary_seen_at"])
    with contextlib.closing(sqlite3.connect(cli / DB)) as conn, conn:
        conn.execute("UPDATE conversation_summaries SET title = ? WHERE conversation_id = ?", ("Lantern", af.PLAIN))
    time.sleep(0.05)
    run_pass(cli, archive)
    after = tree(archive)
    changed = {k for k in after if before.get(k) != after[k]}
    assert changed == {f"conversations/{af.PLAIN}.json"}
    s = snap(archive, af.PLAIN)
    assert s["summary"]["title"] == "Lantern"
    assert s["summary"] == read_summaries(cli).rows[af.PLAIN]
    assert datetime.fromisoformat(s["summary_seen_at"]) >= seen


# ---------------------------------------------------------------------------
# Never lose a value, never delete
# ---------------------------------------------------------------------------


def test_a_cleaned_conversation_keeps_its_copy_snapshot_and_sidecars(cli: Path, data: Path) -> None:
    # CLEANED as it was before ``agy conversations clean``: a row, a .db, sidecars, an artifact.
    af.add_summary_rows(cli, [af.cleaned_row(cli)])
    af.write_steps_db(cli, af.CLEANED, [x for x in af.case_lines(cli, af.CLEANED) if isinstance(x, dict)])
    af.write_subagent(cli, af.CLEANED, _cid(1), "Folder Checker", 2, af.CLI_WORK)
    note = af.notice_message(_cid(2), recipient=af.CLEANED, at=af._t("2026-12-17", "09:36:00"), content="Stopped.")
    af.write_messages(cli, af.CLEANED, [note])
    af.write_artifact(cli, af.CLEANED, "task.md", "# Print the folder\n")
    archive = archive_of(data, cli)
    run_pass(cli, archive)
    first = snap(archive, af.CLEANED)
    assert first["summary"]["conversation_id"] == af.CLEANED and first["summary_seen_at"] is not None
    mine = {k: v for k, v in tree(archive).items() if af.CLEANED in k}
    assert {
        f"transcripts/{af.CLEANED}.jsonl", f"conversations/{af.CLEANED}.json",
        f"subagents/{af.CLEANED}/{_cid(1)}.json", f"messages/{af.CLEANED}/{_cid(2)}.json",
        f"messages/{af.CLEANED}/read.json", f"artifacts/{af.CLEANED}/task.md",
    } <= set(mine)

    delete_row(cli, af.CLEANED)  # the clean: the row and the .db go, brain/ stays
    (cli / "conversations" / f"{af.CLEANED}.db").unlink()
    assert af.CLEANED not in read_summaries(cli).rows
    run_pass(cli, archive)
    after = tree(archive)
    assert {k: after.get(k) for k in mine} == mine
    assert snap(archive, af.CLEANED) == first


def test_nothing_is_deleted_when_the_source_is_gone(cli: Path, data: Path) -> None:
    archive = archive_of(data, cli)
    run_pass(cli, archive)
    before = tree(archive)
    parent_snapshot = snap(archive, af.PARENT)
    shutil.rmtree(cli / "brain" / af.PARENT)
    delete_row(cli, af.PARENT)
    (cli / "brain" / af.PLAIN / "task.md").unlink()
    (cli / "brain" / af.PLAIN / "task.md.metadata.json").unlink()
    (af.system_dir(cli, af.CHILD) / "messages" / f"{af.MSG_TO_CHILD}.json").unlink()
    run_pass(cli, archive)
    after = tree(archive)
    missing = sorted(set(before) - set(after))
    assert missing == []
    snapshot_name = f"conversations/{af.PARENT}.json"
    assert {k: v for k, v in after.items() if k in before and k != snapshot_name} == {
        k: v for k, v in before.items() if k != snapshot_name
    }
    assert snap(archive, af.PARENT)["summary"] == parent_snapshot["summary"]


def test_a_fallback_of_the_summary_read_keeps_every_snapshot(cli: Path, data: Path) -> None:
    archive = archive_of(data, cli)
    run_pass(cli, archive)
    snapshots = {k: v for k, v in tree(archive).items() if k.startswith("conversations/")}
    assert len(snapshots) == len(af.ALL_CLI)
    (cli / DB).write_bytes(b"this is not a SQLite database\n" * 64)
    assert read_summaries(cli).rows is None  # the read falls back
    at = af._t("2026-12-17", "09:01:00")
    append_line(src(cli, af.PLAIN), af.user_input(2, at, "Still there?"))
    time.sleep(0.05)
    report = run_pass(cli, archive)
    after = tree(archive)
    assert {k: v for k, v in after.items() if k.startswith("conversations/")} == snapshots
    assert copy_of(archive, af.PLAIN) == src(cli, af.PLAIN).read_bytes()  # the pass still copies
    assert report.counts["appended"] == 1


# ---------------------------------------------------------------------------
# Concurrency and an open reader
# ---------------------------------------------------------------------------


def test_a_writer_appending_during_passes_leaves_a_prefix_of_whole_lines(cli: Path, data: Path) -> None:
    from backend.antigravity.copier import sync_home  # noqa: F401 - the xfail reason before the writer starts

    source = src(cli, af.PLAIN)
    archive = archive_of(data, cli)
    run_pass(cli, archive)
    done = threading.Event()
    # The writer waits for one more pass every 25 lines, so at least 5 passes
    # overlap with it on any machine (a slow Windows runner managed only 4).
    pass_done = threading.Event()
    errors: list[BaseException] = []

    def writer() -> None:
        try:
            at = af._t("2026-12-17", "09:02:00")
            for i in range(150):
                line = af.encode_lines([af.planner(2 + i, at, content=f"line {i} " + "leaf " * (i % 40))])
                cut = len(line) // 2
                with open(source, "ab") as fh:  # half a line, as a writer that is not done
                    fh.write(line[:cut])
                    fh.flush()
                time.sleep(0.002)
                with open(source, "ab") as fh:
                    fh.write(line[cut:])
                if i % 25 == 24 and i < 149:
                    pass_done.clear()
                    pass_done.wait(60)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            done.set()

    t = threading.Thread(target=writer, daemon=True)
    t.start()
    passes = 0
    deadline = time.monotonic() + 120
    try:
        while not done.is_set() and time.monotonic() < deadline:
            run_pass(cli, archive)
            copy = copy_of(archive, af.PLAIN)
            now = source.read_bytes()
            assert now.startswith(copy), f"pass {passes}: the copy is not a prefix of the source"
            assert copy.endswith(b"\n"), f"pass {passes}: the copy ends inside a line"
            for raw in copy.splitlines():
                json.loads(raw)
            passes += 1
            pass_done.set()
    finally:
        t.join(30)
    assert not errors, errors
    assert passes >= 5, f"only {passes} passes ran while the writer wrote"
    run_pass(cli, archive)
    assert copy_of(archive, af.PLAIN) == source.read_bytes()
    assert revisions(archive, af.PLAIN) == []


def test_an_open_reader_on_the_copy_does_not_break_an_append_or_a_revision(cli: Path, data: Path) -> None:
    """Windows: a reader holds the copy open (no delete sharing) during an append and a revision.

    The append must work; the revision may wait for the next pass, but the old
    bytes are never lost. POSIX runs the same steps (the revision is made at once).
    """
    archive = archive_of(data, cli)
    run_pass(cli, archive)
    copy_path = archive / "transcripts" / f"{af.LONG}.jsonl"
    at = af._t("2026-12-17", "09:16:00")
    with open(copy_path, "rb") as reader:
        first = reader.read()
        append_line(src(cli, af.LONG), af.user_input(4, at, "Thanks."))
        run_pass(cli, archive)
        held = copy_of(archive, af.LONG)
        assert held == src(cli, af.LONG).read_bytes() and held.startswith(first) and len(held) > len(first)

        lines = af.case_lines(cli, af.LONG)
        src(cli, af.LONG).write_bytes(af.encode_lines([lines[0], af.planner(1, at, content="Compacted.")]))
        run_pass(cli, archive)  # must not raise
        revs = revisions(archive, af.LONG)
        kept = copy_of(archive, af.LONG) == held or (
            revs == [f"{af.LONG}.rev-1.jsonl"] and (archive / "transcripts" / revs[0]).read_bytes() == held
        )
        assert kept, "the old copy is neither the copy nor rev-1"
        reader.seek(0)
        assert reader.read() == held
    run_pass(cli, archive)
    assert revisions(archive, af.LONG) == [f"{af.LONG}.rev-1.jsonl"]
    assert (archive / "transcripts" / f"{af.LONG}.rev-1.jsonl").read_bytes() == held
    assert copy_of(archive, af.LONG) == src(cli, af.LONG).read_bytes()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
@pytest.mark.parametrize("what", ["file", "folder"], ids=["file", "dir"])
def test_a_read_error_of_one_conversation_does_not_stop_the_pass(cli: Path, data: Path, what: str) -> None:
    from backend.antigravity.copier import sync_home  # noqa: F401 - the xfail reason before the chmod

    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root reads a file with mode 000")
    target = src(cli, af.PLAIN) if what == "file" else af.system_dir(cli, af.PLAIN)
    mode = target.stat().st_mode
    archive = archive_of(data, cli)
    target.chmod(0)
    try:
        report = run_pass(cli, archive)
    finally:
        target.chmod(mode)
    for conv in BRAIN["cli"]:
        if conv != af.PLAIN:
            assert copy_of(archive, conv) == whole_lines(src(cli, conv).read_bytes()), conv
    assert report.warnings, "the read error is not in the report"


# ---------------------------------------------------------------------------
# Privacy (plan §6)
# ---------------------------------------------------------------------------


def test_a_pass_changes_no_file_in_the_home_and_sqlite_never_opens_one(
    home: Path, gemini: Path, data: Path
) -> None:
    from backend.antigravity.copier import sync_home  # noqa: F401 - the xfail reason before the guard

    before = snapshot(gemini)
    with guarded(home) as g:
        run_pass(home, archive_of(data, home))
    assert_home_rules(g)
    assert g.connects, "the guard saw no sqlite3.connect (the summary read did not run)"
    assert snapshot(gemini) == before


# ---------------------------------------------------------------------------
# Containment (A15)
# ---------------------------------------------------------------------------


def test_non_uuid_names_are_skipped_and_counted(cli: Path, data: Path, tmp_path: Path) -> None:
    archive = archive_of(data, cli)
    clean = run_pass(cli, archive)
    assert skipped_ids(clean) == 0
    body = src(cli, af.PLAIN).read_bytes()
    for name in ("not-a-uuid", _cid(30).upper()):  # an upper-case UUID is not a conversation id either
        logs = cli / "brain" / name / ".system_generated" / "logs"
        logs.mkdir(parents=True)
        (logs / FULL).write_bytes(body)
    bad_rows = [{**af.cleaned_row(cli), "conversation_id": cid} for cid in ("../escape", "NOT-A-UUID")]
    af.add_summary_rows(cli, bad_rows)
    (af.system_dir(cli, af.PARENT) / "subagents" / "not-a-uuid.json").write_bytes(b'{"conversationId":"x"}')
    (af.system_dir(cli, af.CHILD) / "messages" / "notes.json").write_bytes(b'{"id":"x"}')
    report = run_pass(cli, archive)
    assert set(tree(archive)) == expected_files("cli")
    assert skipped_ids(report) >= 2, report.counts
    assert not list(tmp_path.rglob("escape*")), "a row id reached a path"


def _symlink(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot make a symbolic link here: {exc}")


def test_no_symbolic_link_out_of_the_home_is_followed(cli: Path, data: Path, tmp_path: Path) -> None:
    from backend.antigravity.copier import sync_home  # noqa: F401 - the xfail reason before the links

    outside = tmp_path / "outside"
    conv_dir = outside / "conv" / ".system_generated" / "logs"
    conv_dir.mkdir(parents=True)
    secret_line = {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE",
                   "content": SECRET.decode()}
    (conv_dir / FULL).write_bytes(af.encode_lines([secret_line]))
    (outside / "secret.jsonl").write_bytes(af.encode_lines([secret_line]))
    (outside / "secret.json").write_bytes(json.dumps({"id": SECRET.decode()}).encode())
    (outside / "secret.md").write_bytes(b"# " + SECRET + b"\n")
    a, b, c, d, e = (_cid(10 + n) for n in range(5))
    _symlink(cli / "brain" / a, outside / "conv")
    _symlink(af.system_dir(cli, b), outside / "conv" / ".system_generated")
    _symlink(src(cli, c), outside / "secret.jsonl")
    _symlink(af.system_dir(cli, af.PLAIN) / "subagents" / f"{d}.json", outside / "secret.json")
    _symlink(af.system_dir(cli, af.PLAIN) / "messages" / f"{e}.json", outside / "secret.json")
    _symlink(cli / "brain" / af.PLAIN / "secret.md", outside / "secret.md")
    _symlink(cli / "brain" / af.PLAIN / "secret.md.metadata.json", outside / "secret.json")
    archive = archive_of(data, cli)
    run_pass(cli, archive)
    files = tree(archive)
    for rel in files:
        assert SECRET not in (archive / rel).read_bytes(), rel
    for conv in (a, b, c):
        assert f"transcripts/{conv}.jsonl" not in files, conv
    assert f"subagents/{af.PLAIN}/{d}.json" not in files
    assert f"messages/{af.PLAIN}/{e}.json" not in files
    assert not any(k.startswith(f"artifacts/{af.PLAIN}/secret") for k in files)
    assert copy_of(archive, af.PLAIN) == src(cli, af.PLAIN).read_bytes()  # the rest is still copied


def test_a_file_link_in_a_step_is_not_followed(cli: Path, data: Path, tmp_path: Path) -> None:
    secret = tmp_path / "outside" / "secret.txt"
    secret.parent.mkdir()
    secret.write_bytes(SECRET + b"\n")
    conv = _cid(20)
    at = af._t("2026-12-17", "10:00:00")
    lines: list[dict[str, Any] | str] = [
        af.user_input(0, at, "Read the notes."),
        af.planner(1, at, tool_calls=[af.tool_call("read_file", Path=secret.as_posix())]),
        af.result(2, at, f"The full output is in a file at file://{secret.as_posix()}."),
        af.planner(3, at, content=f"See [the notes](file://{secret.as_posix()})."),
    ]
    af.write_conversation(cli, conv, lines)
    archive = archive_of(data, cli)
    run_pass(cli, archive)
    assert copy_of(archive, conv) == src(cli, conv).read_bytes()  # the step itself is copied
    files = tree(archive)
    for rel in files:
        data_bytes = (archive / rel).read_bytes()
        assert SECRET not in data_bytes, rel
        assert b"tomato row 2999" not in data_bytes, rel  # LONG's steps/2/output.txt, named by a file:// link
    assert not [k for k in files if "steps/" in k or k.endswith("output.txt")]
