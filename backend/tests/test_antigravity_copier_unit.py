"""#170 G3: unit tests of ``backend/antigravity/copier.py`` (the archive copy of one home).

The data comes from ``backend.tests.antigravity_fake``; no test reads a real ``~/.gemini``.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
from pathlib import Path

import pytest

from backend.antigravity import copier
from backend.antigravity.copier import sync_home
from backend.antigravity.summaries import SUMMARY_DB, read_summaries
from backend.archive_sync import SyncReport
from backend.tests import antigravity_fake as af


@pytest.fixture
def system_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "system-tmp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture
def gemini(tmp_path: Path, system_tmp: Path) -> Path:
    root = tmp_path / "gemini"
    af.build_antigravity_home(root, "cli")
    af.build_antigravity_home(root, "desktop")
    return root


@pytest.fixture
def cli(gemini: Path) -> Path:
    return gemini / af.HOME_NAMES["cli"]


@pytest.fixture
def archive(tmp_path: Path) -> Path:
    return tmp_path / "archive"


def run(home: Path, archive: Path) -> SyncReport:
    report = SyncReport()
    sync_home(home, archive, report)
    return report


def files(root: Path) -> dict[str, tuple[int, int, str]]:
    """Each file under ``root``: (size, mtime_ns, sha256)."""
    return {
        p.relative_to(root).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
        for p in sorted(root.rglob("*")) if p.is_file()
    }


def logs(home: Path, conv: str) -> Path:
    return af.system_dir(home, conv) / "logs"


def copy_of(archive: Path, conv: str) -> bytes:
    return (archive / copier.TRANSCRIPTS_DIR / f"{conv}.jsonl").read_bytes()


def snapshot(archive: Path, conv: str) -> dict:
    return json.loads((archive / copier.CONVERSATIONS_DIR / f"{conv}.json").read_bytes())


def complete_lines(data: bytes) -> bytes:
    return data[: data.rfind(b"\n") + 1]


# --- The layout -------------------------------------------------------------------


def test_the_cli_home_gets_the_layout(cli: Path, archive: Path) -> None:
    report = run(cli, archive)
    assert report.warnings == []
    rows = read_summaries(cli).rows
    assert rows is not None
    with_brain = [c for c in af.ALL_CLI if c != af.SUMMARY_ONLY]
    for conv in with_brain:
        assert copy_of(archive, conv) == complete_lines((logs(cli, conv) / "transcript_full.jsonl").read_bytes())
        snap = snapshot(archive, conv)
        assert snap["version"] == 1
        assert snap["conversation_id"] == conv
        assert snap["home_name"] == "antigravity-cli"
        assert snap["source_file"] == "transcript_full.jsonl"
        assert snap["summary"] == rows.get(conv)
        assert (snap["summary_seen_at"] is None) == (conv == af.CLEANED)
    assert snapshot(archive, af.CLEANED)["summary"] is None
    only = snapshot(archive, af.SUMMARY_ONLY)
    assert only["source_file"] is None and only["summary"] == rows[af.SUMMARY_ONLY]
    assert isinstance(only["summary_seen_at"], str)
    assert not (archive / copier.TRANSCRIPTS_DIR / f"{af.SUMMARY_ONLY}.jsonl").exists()
    assert report.counts["copied"] == len(with_brain)
    assert report.counts["skipped_ids"] == report.counts["skipped_links"] == report.counts["errors"] == 0
    assert report.wrote_any


def test_the_last_line_with_no_newline_is_not_copied(cli: Path, archive: Path) -> None:
    run(cli, archive)
    assert af.PARTIAL_LINE.encode() not in copy_of(archive, af.DAMAGED)
    with (logs(cli, af.DAMAGED) / "transcript_full.jsonl").open("ab") as fh:
        fh.write(b'NE"}\n')
    report = run(cli, archive)
    assert report.counts["appended"] == 1
    assert copy_of(archive, af.DAMAGED).endswith(af.PARTIAL_LINE.encode() + b'NE"}\n')


def test_the_sidecars_are_copied(cli: Path, archive: Path) -> None:
    run(cli, archive)
    sub = archive / copier.SUBAGENTS_DIR / af.PARENT / f"{af.CHILD}.json"
    assert sub.read_bytes() == (af.system_dir(cli, af.PARENT) / "subagents" / f"{af.CHILD}.json").read_bytes()
    for conv in (af.PARENT, af.CHILD):
        src = af.system_dir(cli, conv) / "messages"
        dest = archive / copier.MESSAGES_DIR / conv
        assert sorted(p.name for p in dest.iterdir()) == sorted(p.name for p in src.iterdir())
        assert "read.json" in {p.name for p in dest.iterdir()}
        for p in src.iterdir():
            assert (dest / p.name).read_bytes() == p.read_bytes()


def test_only_the_markdown_artifacts_are_copied(cli: Path, archive: Path) -> None:
    folder = cli / "brain" / af.PLAIN
    (folder / "implementation_plan.md").write_text("# Plan\n")
    (folder / "implementation_plan.md.metadata.json").write_text('{"kind":"plan"}')
    (folder / "notes.txt").write_text("not an artifact")
    (folder / "image.png").write_bytes(b"\x89PNG")
    run(cli, archive)
    got = archive / copier.ARTIFACTS_DIR / af.PLAIN
    assert sorted(p.name for p in got.iterdir()) == ["implementation_plan.md", "implementation_plan.md.metadata.json"]
    assert (got / "implementation_plan.md").read_text() == "# Plan\n"


def test_the_desktop_home_copies_only_its_own_conversations(gemini: Path, archive: Path) -> None:
    home = gemini / af.HOME_NAMES["desktop"]
    report = run(home, archive)
    assert report.warnings == []
    names = {p.stem for p in (archive / copier.CONVERSATIONS_DIR).iterdir()}
    assert names == set(af.ALL_DESKTOP)
    assert snapshot(archive, af.NO_WORKSPACE)["home_name"] == "antigravity"
    assert (archive / copier.SUBAGENTS_DIR / af.DESKTOP_PARENT / f"{af.DESKTOP_CHILD}.json").is_file()


# --- Passes over time -----------------------------------------------------------------


def test_a_second_pass_changes_nothing(cli: Path, archive: Path) -> None:
    (cli / "brain" / af.PLAIN / "plan.md").write_text("# Plan\n")
    run(cli, archive)
    before = files(archive)
    report = run(cli, archive)
    assert files(archive) == before
    assert not report.wrote_any
    assert report.counts["copied"] == report.counts["appended"] == report.counts["revisions"] == 0


def test_an_added_step_is_appended(cli: Path, archive: Path) -> None:
    run(cli, archive)
    old = copy_of(archive, af.PLAIN)
    path = logs(cli, af.PLAIN) / "transcript_full.jsonl"
    with path.open("ab") as fh:
        fh.write(b'{"step_index":9,"type":"CHECKPOINT","source":"SYSTEM","status":"DONE"}\n')
    report = run(cli, archive)
    assert report.counts["appended"] == 1
    assert copy_of(archive, af.PLAIN).startswith(old)
    assert copy_of(archive, af.PLAIN) == path.read_bytes()


def test_a_rewritten_source_keeps_the_old_copy_as_a_revision(cli: Path, archive: Path) -> None:
    run(cli, archive)
    old = copy_of(archive, af.TOOLS)
    path = logs(cli, af.TOOLS) / "transcript_full.jsonl"
    path.write_bytes(b'{"step_index":0,"type":"CHECKPOINT","source":"SYSTEM","status":"DONE"}\n')
    report = run(cli, archive)
    assert report.counts["revisions"] == 1
    assert (archive / copier.TRANSCRIPTS_DIR / f"{af.TOOLS}.rev-1.jsonl").read_bytes() == old
    assert copy_of(archive, af.TOOLS) == path.read_bytes()


def test_a_switch_from_the_short_to_the_full_transcript(cli: Path, archive: Path) -> None:
    full = logs(cli, af.LONG) / "transcript_full.jsonl"
    full_bytes = full.read_bytes()
    full.unlink()
    run(cli, archive)
    short = copy_of(archive, af.LONG)
    assert short == (logs(cli, af.LONG) / "transcript.jsonl").read_bytes()
    assert snapshot(archive, af.LONG)["source_file"] == "transcript.jsonl"
    full.write_bytes(full_bytes)
    report = run(cli, archive)
    assert report.counts["revisions"] == 1
    assert (archive / copier.TRANSCRIPTS_DIR / f"{af.LONG}.rev-1.jsonl").read_bytes() == short
    assert copy_of(archive, af.LONG) == full_bytes
    assert snapshot(archive, af.LONG)["source_file"] == "transcript_full.jsonl"


def test_the_copy_never_switches_back_from_the_full_to_the_short_transcript(cli: Path, archive: Path) -> None:
    run(cli, archive)
    full = logs(cli, af.LONG) / "transcript_full.jsonl"
    short = logs(cli, af.LONG) / "transcript.jsonl"
    assert short.read_bytes() != full.read_bytes()
    before = files(archive)
    full.unlink()
    with short.open("ab") as fh:  # the short file still grows
        fh.write(b'{"step_index":9,"type":"CHECKPOINT"}\n')
    for _ in range(2):
        report = run(cli, archive)
        assert report.counts["revisions"] == report.counts["appended"] == report.counts["copied"] == 0
        assert not report.wrote_any
        assert files(archive) == before
    assert snapshot(archive, af.LONG)["source_file"] == "transcript_full.jsonl"
    short.unlink()  # no transcript at all
    assert run(cli, archive).counts["revisions"] == 0
    assert files(archive) == before


def test_a_changed_row_updates_the_snapshot(cli: Path, archive: Path) -> None:
    run(cli, archive)
    old = snapshot(archive, af.PLAIN)
    with contextlib.closing(sqlite3.connect(cli / SUMMARY_DB)) as conn, conn:
        conn.execute("UPDATE conversation_summaries SET title = 'New title' WHERE conversation_id = ?", (af.PLAIN,))
    conn.close()
    run(cli, archive)
    new = snapshot(archive, af.PLAIN)
    assert new["summary"]["title"] == "New title"
    assert new["summary_seen_at"] >= old["summary_seen_at"]


def test_a_cleaned_and_removed_conversation_keeps_its_archive(cli: Path, archive: Path) -> None:
    run(cli, archive)
    before = files(archive)
    with contextlib.closing(sqlite3.connect(cli / SUMMARY_DB)) as conn, conn:
        conn.execute("DELETE FROM conversation_summaries WHERE conversation_id IN (?, ?)", (af.PLAIN, af.PARENT))
    conn.close()
    (cli / "conversations" / f"{af.PLAIN}.db").unlink()
    shutil.rmtree(cli / "brain" / af.PARENT)
    report = run(cli, archive)
    assert report.counts["errors"] == 0
    assert files(archive) == before


def test_a_fallback_of_the_summary_read_keeps_every_snapshot(cli: Path, archive: Path) -> None:
    run(cli, archive)
    before = files(archive)
    (cli / SUMMARY_DB).write_bytes(b"not a database" * 100)
    report = run(cli, archive)
    assert len(report.warnings) == 1
    assert files(archive) == before


def test_a_snapshot_of_a_newer_explorer_is_not_overwritten(cli: Path, archive: Path) -> None:
    path = archive / copier.CONVERSATIONS_DIR / f"{af.PLAIN}.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(b'{"version": 2}')
    run(cli, archive)
    assert path.read_bytes() == b'{"version": 2}'


def test_one_bad_conversation_does_not_stop_the_pass(cli: Path, archive: Path) -> None:
    (archive / copier.CONVERSATIONS_DIR / f"{af.PLAIN}.json").mkdir(parents=True)  # cannot be written
    report = run(cli, archive)
    assert report.counts["errors"] == 1
    assert snapshot(archive, af.TOOLS)["conversation_id"] == af.TOOLS
    assert snapshot(archive, af.SUMMARY_ONLY)["conversation_id"] == af.SUMMARY_ONLY


# --- Concurrency and open readers ---------------------------------------------------------


def test_the_copy_is_always_whole_lines_of_the_source_while_it_grows(cli: Path, archive: Path) -> None:
    path = logs(cli, af.PLAIN) / "transcript_full.jsonl"
    stop = threading.Event()

    def writer() -> None:
        n = 100
        while not stop.is_set():
            line = json.dumps({"step_index": n, "type": "GENERIC", "content": "x" * (n % 700)}).encode() + b"\n"
            half = len(line) // 2
            with path.open("ab") as fh:
                fh.write(line[:half])
                fh.flush()
                fh.write(line[half:])
            n += 1

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        for _ in range(40):
            run(cli, archive)
            copy = copy_of(archive, af.PLAIN)
            assert path.read_bytes().startswith(copy)
            assert copy.endswith(b"\n")
            for line in copy.splitlines():
                json.loads(line)
    finally:
        stop.set()
        thread.join()
    run(cli, archive)
    assert copy_of(archive, af.PLAIN) == path.read_bytes()


def test_an_open_reader_of_the_copy_does_not_break_a_pass(cli: Path, archive: Path) -> None:
    # Windows refuses to rename a file that a reader holds open; G9 runs this in the VM.
    run(cli, archive)
    path = logs(cli, af.TOOLS) / "transcript_full.jsonl"
    copy = archive / copier.TRANSCRIPTS_DIR / f"{af.TOOLS}.jsonl"
    old = copy.read_bytes()
    added = b'{"step_index":50,"type":"CHECKPOINT"}\n'
    with copy.open("rb") as reader:
        with path.open("ab") as fh:
            fh.write(added)
        report = run(cli, archive)
        assert report.counts["appended"] == 1
        path.write_bytes(b'{"step_index":0,"type":"CHECKPOINT"}\n')
        run(cli, archive)  # on Windows the revision waits until the reader closes
        assert reader.read() == old + added  # the reader never sees a cut or mixed file
    run(cli, archive)
    rev = archive / copier.TRANSCRIPTS_DIR / f"{af.TOOLS}.rev-1.jsonl"
    assert rev.read_bytes() == old + added
    assert copy.read_bytes() == path.read_bytes()


# --- Privacy (plan 6) and containment (A15) -------------------------------------------------


def test_the_home_is_never_changed_and_never_opened_with_sqlite(
    gemini: Path, archive: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = files(gemini)
    opened: list[str] = []
    real_connect = sqlite3.connect

    def spy(database, *args, **kwargs):  # type: ignore[no-untyped-def]
        opened.append(os.path.realpath(str(database).removeprefix("file:").split("?")[0]))
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", spy)
    for kind in ("cli", "desktop"):
        run(gemini / af.HOME_NAMES[kind], archive / kind)
        run(gemini / af.HOME_NAMES[kind], archive / kind)
    monkeypatch.setattr(sqlite3, "connect", real_connect)
    assert opened
    root = os.path.realpath(gemini)
    assert not [p for p in opened if p.startswith(root)]
    assert files(gemini) == before


def test_a_folder_that_is_not_a_conversation_id_is_skipped(cli: Path, archive: Path) -> None:
    (cli / "brain" / "notes").mkdir()
    (cli / "brain" / "notes" / "transcript_full.jsonl").write_text("{}\n")
    upper = "A6000000-0000-4000-8000-0000000000FF"  # not lowercase
    (cli / "brain" / upper).mkdir()
    bad_msg = af.system_dir(cli, af.PARENT) / "messages" / "notes.json"
    bad_msg.write_text("{}")
    report = run(cli, archive)
    assert report.counts["skipped_ids"] == 3
    names = {p.name for p in archive.rglob("*")}
    assert "notes" not in names and upper not in {Path(n).stem for n in names} and "notes.json" not in names


def _symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError):
        pytest.skip("this system cannot make a symbolic link")


def test_a_symbolic_link_out_of_the_home_is_not_followed(cli: Path, archive: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    conv = "a6000000-0000-4000-8000-00000000ffff"
    af.write_conversation(outside, conv, [af.user_input(0, af._t("2026-12-17", "10:00:00"), "Secret.")], db=False)
    _symlink(cli / "brain" / conv, outside / "brain" / conv)
    secret = tmp_path / "secret.md"
    secret.write_text("secret")
    _symlink(cli / "brain" / af.PLAIN / "linked.md", secret)
    sub = tmp_path / f"{af.CLEANED}.json"
    sub.write_text("{}")
    _symlink(af.system_dir(cli, af.PARENT) / "subagents" / sub.name, sub)
    report = run(cli, archive)
    assert report.counts["skipped_links"] == 3
    assert not (archive / copier.TRANSCRIPTS_DIR / f"{conv}.jsonl").exists()
    assert not (archive / copier.ARTIFACTS_DIR / af.PLAIN / "linked.md").exists()
    assert not (archive / copier.SUBAGENTS_DIR / af.PARENT / sub.name).exists()
    assert b"Secret" not in b"".join(p.read_bytes() for p in archive.rglob("*") if p.is_file())


def test_a_file_link_in_a_step_is_not_followed(cli: Path, archive: Path, tmp_path: Path) -> None:
    target = tmp_path / "linked-secret.txt"
    target.write_text("do not copy me")
    path = logs(cli, af.PLAIN) / "transcript_full.jsonl"
    with path.open("ab") as fh:
        line = {"step_index": 9, "type": "PLANNER_RESPONSE", "content": f"See [it](file://{target.as_posix()})."}
        fh.write(json.dumps(line).encode() + b"\n")
    run(cli, archive)
    assert b"do not copy me" not in b"".join(p.read_bytes() for p in archive.rglob("*") if p.is_file())
    tops = {p.relative_to(archive).parts[0] for p in archive.rglob("*")}
    assert tops <= {copier.TRANSCRIPTS_DIR, copier.CONVERSATIONS_DIR, copier.SUBAGENTS_DIR, copier.MESSAGES_DIR}
