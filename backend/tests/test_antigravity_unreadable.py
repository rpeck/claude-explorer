"""G8b (#170): Antigravity conversations that Explorer cannot read (plan §3.4, A6, A15, §6).

Older versions of the Antigravity IDE keep a conversation as
``conversations/<id>.pb`` (some of them encrypted) with no readable step log.
Explorer keeps such a file and shows the conversation (guiding principles 1
and 2). The G8b brief:

- The copier (``backend.antigravity.copier.sync_home``) copies
  ``conversations/<id>.pb`` to ``raw/<id>.pb`` in the archive when the
  conversation has no step log, and never deletes it.
- The reader shows such a conversation (only a raw file, maybe a summary row)
  as a row with the notice ``UNREADABLE``. Its name is the summary title, else
  "Antigravity conversation <first 8 of the id>". Its viewer shows only the
  notice; search has nothing to index for it.
- The shape report counts raw-only conversations per home (counts only).

The data comes from ``backend.tests.antigravity_fake`` (its G8b helpers at the
end), and the copy is ``sync_home`` inside ``run_locked_pass``, the way the
adapter calls it. Every test that needs the coder's code is a strict xfail with
the reason "170 G8b coder"; before G8b it fails on an assertion that the raw
copy, the row, the detail, or the count is missing.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.tests import antigravity_fake as af
from backend.tests._platform_home import patch_home

SOURCE = "ANTIGRAVITY"
UNREADABLE = "Explorer cannot read this conversation's format. Its file is kept in the archive."
STEP_LOG_MISSING = "The step log of this conversation is not on disk."


def _cid(n: int) -> str:
    return f"a6000000-0000-4000-8000-{0xB00 + n:012x}"


#: A raw file and a summary row with no title but a preview (desktop home).
RAW_PREVIEW = _cid(1)
#: A brain/ folder with only an artifact (no step log) and a raw file (desktop home).
RAW_ARTIFACT = _cid(2)

#: Raw-only conversations: id -> the home attribute that holds it.
RAW_CASES = {af.RAW_WITH_ROW: "desktop", af.RAW_ONLY: "ide", RAW_PREVIEW: "desktop", RAW_ARTIFACT: "desktop"}
#: Conversations with a step log that also have a .pb: id -> home attribute.
LOGGED_WITH_PB = {af.PLAIN: "cli", af.NO_WORKSPACE: "desktop"}


def tree(root: Path) -> dict[str, Any]:
    """Name, size, mtime, and content hash of every file and folder under ``root`` (plan §6)."""
    out: dict[str, Any] = {}
    for path in sorted(root.rglob("*")):
        st = path.lstat()
        rel = path.relative_to(root).as_posix()
        out[rel] = ("dir", st.st_mtime_ns) if path.is_dir() else (
            st.st_size, st.st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
    return out


@dataclass
class Env:
    gemini: Path
    cli: Path
    desktop: Path
    ide: Path
    data_dir: Path
    claude_dir: Path
    index_path: Path

    @property
    def homes(self) -> list[Path]:
        return [self.cli, self.desktop, self.ide]

    def home(self, conv: str) -> Path:
        return getattr(self, {**RAW_CASES, **LOGGED_WITH_PB}[conv])

    def store(self) -> Any:
        from backend.store import ConversationStore

        return ConversationStore(data_dir=self.data_dir, claude_dir=self.claude_dir)

    def archive(self, home: Path) -> Path:
        from backend.archive_sync import home_key

        return self.data_dir / "antigravity" / home_key(home)

    def raw_copy(self, conv: str) -> Path:
        return self.archive(self.home(conv)) / "raw" / f"{conv}.pb"

    def copy(self) -> None:
        """One copier pass over every existing home, the way the adapter makes it."""
        from backend import config
        from backend.antigravity.copier import sync_home
        from backend.archive_sync import SyncContext, run_locked_pass

        config.get_settings.cache_clear()
        ctx = SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=10)
        for h in self.homes:
            if not h.is_dir():
                continue
            archive = self.archive(h)
            report = run_locked_pass(ctx, source_home=h, archive_dir=archive,
                                     body=lambda r, h=h, a=archive: sync_home(h, a, r))
            assert report.skipped_reason is None, report.skipped_reason

    def rows(self) -> dict[str, Any]:
        return {r.uuid: r for r in self.store().list_conversations(source=SOURCE, show_archived=True)}

    def adapter(self) -> Any:
        from backend.sources.registry import get_adapter

        return get_adapter(SOURCE, self.store())  # type: ignore[arg-type]


def add_raw_cases(env: Env) -> None:
    """The G8b cases: four raw-only conversations, and a .pb beside two step logs."""
    af.write_raw_conversation(env.desktop, af.RAW_WITH_ROW)
    af.write_raw_conversation(env.ide, af.RAW_ONLY)
    af.write_raw_conversation(env.desktop, RAW_PREVIEW)
    af.write_raw_conversation(env.desktop, RAW_ARTIFACT)
    af.write_artifact(env.desktop, RAW_ARTIFACT, "task.md", "# Synthetic task\n")
    af.add_summary_rows(env.desktop, [
        af.raw_row(af.RAW_WITH_ROW, app_data_dir=af.HOME_NAMES["desktop"], title=af.RAW_TITLE),
        af.raw_row(RAW_PREVIEW, app_data_dir=af.HOME_NAMES["desktop"], preview="Synthetic raw preview"),
    ])
    for conv, attr in LOGGED_WITH_PB.items():
        af.write_raw_conversation(getattr(env, attr), conv)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    from backend import config
    from backend import search_index as si
    from backend.store import invalidate_detail_dict_cache

    user = patch_home(monkeypatch, tmp_path / "home")
    user.mkdir()
    gemini = user / ".gemini"
    cli = af.build_antigravity_home(gemini, "cli")
    desktop = af.build_antigravity_home(gemini, "desktop")
    ide = gemini / af.IDE_HOME_NAME
    data_dir = tmp_path / "explorer" / "conversations"
    data_dir.mkdir(parents=True)
    claude_dir = tmp_path / "claude"
    claude_dir.mkdir()
    systmp = tmp_path / "systmp"  # the private copies of the summary read
    systmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(systmp))
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLAUDE_DIR", str(claude_dir))
    index_path = tmp_path / "explorer" / "search-index.sqlite"
    monkeypatch.setattr(si, "default_index_path", lambda: index_path)
    si.reset_search_index_for_tests()
    e = Env(gemini=gemini, cli=cli, desktop=desktop, ide=ide, data_dir=data_dir,
            claude_dir=claude_dir, index_path=index_path)
    add_raw_cases(e)
    monkeypatch.setenv("CLAUDE_EXPLORER_ANTIGRAVITY_HOMES", os.pathsep.join(str(h) for h in e.homes))
    config.get_settings.cache_clear()
    invalidate_detail_dict_cache()
    try:
        yield e
    finally:
        invalidate_detail_dict_cache()
        si.reset_search_index_for_tests()
        config.get_settings.cache_clear()


@pytest.fixture
def api() -> TestClient:
    from backend.main import app

    # No ``with``: the lifespan (watcher, index build) stays off.
    return TestClient(app)


# ---------------------------------------------------------------------------
# The fake's G8b helpers (no coder code)
# ---------------------------------------------------------------------------


def test_the_fake_writes_raw_conversations_and_their_rows(tmp_path: Path) -> None:
    home = tmp_path / af.IDE_HOME_NAME
    path = af.write_raw_conversation(home, af.RAW_ONLY)
    assert path == home / "conversations" / f"{af.RAW_ONLY}.pb"
    assert path.read_bytes() == af.raw_pb() and af.RAW_WORD.encode() in af.raw_pb()
    assert af.write_raw_conversation(home, af.RAW_ONLY, b"\x01\x02").read_bytes() == b"\x01\x02"
    row = af.raw_row(af.RAW_WITH_ROW, app_data_dir=af.IDE_HOME_NAME, title=af.RAW_TITLE)
    assert (row["conversation_id"], row["title"], row["app_data_dir"]) == (af.RAW_WITH_ROW, af.RAW_TITLE, af.IDE_HOME_NAME)
    assert row["step_count"] > 0 and af.RAW_WORD not in json.dumps({k: v for k, v in row.items() if k != "raw_summary"})


def test_the_fixture_puts_the_raw_files_where_the_brief_says(env: Env) -> None:
    for conv in (*RAW_CASES, *LOGGED_WITH_PB):
        assert (env.home(conv) / "conversations" / f"{conv}.pb").is_file(), conv
    for conv in RAW_CASES:
        logs = af.system_dir(env.home(conv), conv) / "logs"
        assert not logs.exists(), conv  # no step log
    for conv in LOGGED_WITH_PB:
        assert (af.system_dir(env.home(conv), conv) / "logs" / "transcript_full.jsonl").is_file(), conv
    assert not (env.ide / "brain").exists() and not (env.ide / "conversation_summaries.db").exists()


# ---------------------------------------------------------------------------
# The copier
# Before G8b: raw/<id>.pb is never written (an assertion on the missing file).
# ---------------------------------------------------------------------------


def test_a_raw_only_conversation_is_copied_to_raw(env: Env) -> None:
    env.copy()
    for conv in RAW_CASES:
        copy = env.raw_copy(conv)
        assert copy.is_file(), f"no raw copy of {conv}"
        assert copy.read_bytes() == (env.home(conv) / "conversations" / f"{conv}.pb").read_bytes(), conv


def test_the_pb_of_a_conversation_with_a_step_log_is_not_copied(env: Env) -> None:
    env.copy()
    assert env.raw_copy(af.RAW_WITH_ROW).is_file()  # the pass copies raw files at all
    for conv in LOGGED_WITH_PB:
        assert not env.raw_copy(conv).exists(), conv
        assert (env.archive(env.home(conv)) / "transcripts" / f"{conv}.jsonl").is_file(), conv


def test_a_raw_copy_is_never_deleted_also_after_the_source_is_gone(env: Env) -> None:
    from backend.tests.test_antigravity_source import set_summary

    env.copy()
    kept = {conv: env.raw_copy(conv).read_bytes() for conv in RAW_CASES}
    (env.desktop / "conversations" / f"{af.RAW_WITH_ROW}.pb").unlink()
    set_summary(env.desktop, af.RAW_WITH_ROW, app_data_dir="antigravity-cli")  # the row is no longer own
    shutil.rmtree(env.ide)
    env.copy()
    env.copy()

    for conv, data in kept.items():
        assert env.raw_copy(conv).read_bytes() == data, conv
    rows = env.rows()
    assert {af.RAW_WITH_ROW, af.RAW_ONLY} <= set(rows)
    assert UNREADABLE in rows[af.RAW_ONLY].notices
    assert rows[af.RAW_WITH_ROW].name == af.RAW_TITLE  # the archived summary stays


def test_an_empty_source_leaves_the_raw_copy_as_it_is(env: Env) -> None:
    env.copy()
    before = env.raw_copy(af.RAW_ONLY).read_bytes()
    (env.ide / "conversations" / f"{af.RAW_ONLY}.pb").write_bytes(b"")
    env.copy()
    assert env.raw_copy(af.RAW_ONLY).read_bytes() == before


def test_a_raw_file_whose_name_is_not_an_id_is_not_copied(env: Env, tmp_path: Path) -> None:
    for name in ("notes.pb", "a6000000-0000-4000-8000-0000000b0099x.pb", "..pb"):
        (env.ide / "conversations" / name).write_bytes(af.raw_pb())
    env.copy()
    assert env.raw_copy(af.RAW_ONLY).is_file()
    raw = env.archive(env.ide) / "raw"
    assert sorted(p.name for p in raw.iterdir()) == [f"{af.RAW_ONLY}.pb"]


def test_a_raw_file_that_links_out_of_the_home_is_not_copied(env: Env, tmp_path: Path) -> None:
    secret = tmp_path / "outside" / "secret.pb"
    secret.parent.mkdir()
    secret.write_bytes(af.raw_pb("OUTSIDE-THE-HOME-8b"))
    conv = _cid(9)
    link = env.ide / "conversations" / f"{conv}.pb"
    try:
        os.symlink(secret, link)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot make a symbolic link here: {exc}")
    env.copy()
    assert env.raw_copy(af.RAW_ONLY).is_file()
    archive = env.archive(env.ide)
    assert not (archive / "raw" / f"{conv}.pb").exists()
    for path in archive.rglob("*"):
        if path.is_file():
            assert b"OUTSIDE-THE-HOME-8b" not in path.read_bytes(), path.name


def test_archive_sync_copies_an_ide_home_that_holds_only_raw_files(env: Env) -> None:
    """The older IDE home has no brain/ and no summary database, only conversations/*.pb (plan A5)."""
    from backend import config
    from backend.archive_sync import SyncContext

    ctx = SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=10)
    report = env.adapter().archive_sync(ctx)
    assert report is not None and report.wrote_any is True
    assert env.raw_copy(af.RAW_ONLY).read_bytes() == af.raw_pb()


# ---------------------------------------------------------------------------
# The list row and the viewer
# Before G8b: the raw-only conversations are not rows (KeyError), and the detail is 404.
# ---------------------------------------------------------------------------


def test_a_raw_only_conversation_is_a_row_with_the_notice(env: Env) -> None:
    env.copy()
    rows = env.rows()
    missing = set(RAW_CASES) - set(rows)
    assert not missing, f"raw-only conversations not in the list: {sorted(missing)}"
    for conv in RAW_CASES:
        row = rows[conv]
        assert row.source == SOURCE, conv
        assert UNREADABLE in row.notices, (conv, row.notices)
        assert STEP_LOG_MISSING not in row.notices, conv  # the file is kept: not "not on disk"
        assert row.human_message_count == 0, conv
        assert af.RAW_WORD not in row.model_dump_json(), conv
    assert len([r for r in env.store().list_conversations(show_archived=True) if r.uuid in RAW_CASES]) == len(RAW_CASES)


def test_the_name_is_the_summary_title_else_the_fallback(env: Env) -> None:
    env.copy()
    rows = env.rows()
    assert rows[af.RAW_WITH_ROW].name == af.RAW_TITLE
    assert rows[af.RAW_WITH_ROW].source_name == af.RAW_TITLE
    assert rows[af.RAW_ONLY].name == f"Antigravity conversation {af.RAW_ONLY[:8]}"
    assert rows[RAW_ARTIFACT].name == f"Antigravity conversation {RAW_ARTIFACT[:8]}"
    # No title: the brief says "the summary", so the preview or the fallback.
    assert rows[RAW_PREVIEW].name in {"Synthetic raw preview", f"Antigravity conversation {RAW_PREVIEW[:8]}"}


def test_a_raw_only_row_names_its_home(env: Env) -> None:
    env.copy()
    rows = env.rows()
    assert (rows[af.RAW_ONLY].source_home, rows[af.RAW_ONLY].source_interface) == (
        "~/.gemini/antigravity-ide", "desktop")
    assert (rows[af.RAW_WITH_ROW].source_home, rows[af.RAW_WITH_ROW].source_interface) == (
        "~/.gemini/antigravity", "desktop")


def test_the_list_route_shows_the_raw_only_rows(env: Env, api: TestClient) -> None:
    env.copy()
    r = api.get("/api/conversations", params={"source": SOURCE})
    assert r.status_code == 200, r.text
    by = {row["uuid"]: row for row in r.json()}
    assert set(RAW_CASES) <= set(by)
    # The list carries no notices for any source; the viewer shows them (see the viewer test).
    assert all(by[c]["source"] == SOURCE for c in RAW_CASES)


@pytest.mark.parametrize("conv", [af.RAW_WITH_ROW, af.RAW_ONLY], ids=["row", "bare"])
def test_the_viewer_shows_only_the_notice(env: Env, api: TestClient, conv: str) -> None:
    env.copy()
    r = api.get(f"/api/conversations/{conv}")
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["notices"] == [UNREADABLE] or (
        detail["notices"] == [] and len(detail["messages"]) == 1), detail["notices"]
    # Either no message, or the notice itself as the one message (never a turn, never the file's text).
    for m in detail["messages"]:
        assert m["sender"] != "human" and UNREADABLE in json.dumps(m), m
    assert UNREADABLE in r.text
    assert af.RAW_WORD not in r.text


# ---------------------------------------------------------------------------
# Search
# Before G8b: the raw-only conversations are not rows, so the guard assertion fails.
# ---------------------------------------------------------------------------


def _index_rows(path: Path, conv: str) -> int:
    with contextlib.closing(sqlite3.connect(path)) as conn:
        # The title sentinel (message_uuid "title") is the index's row for every conversation
        # with no messages, so a title search still finds it; count only real messages.
        return conn.execute(
            "SELECT count(*) FROM messages WHERE conv_uuid = ? AND message_uuid != 'title'", (conv,)
        ).fetchone()[0]


def test_search_indexes_nothing_for_a_raw_only_conversation(
    env: Env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from backend import search_index as si
    from backend.search import search_conversations

    env.copy()
    assert set(RAW_CASES) <= set(env.rows())  # they are rows, so the index sees them
    path = tmp_path / "index.sqlite"
    idx = si.SearchIndex(path)
    si.build_full_index(env.store(), index=idx)
    assert idx.is_ready()
    monkeypatch.setattr(si, "_search_index", idx)

    assert _index_rows(path, af.PLAIN) > 0  # the index is not empty
    for conv in RAW_CASES:
        assert _index_rows(path, conv) == 0, conv
    assert search_conversations(env.store(), af.RAW_WORD).results == []
    assert af.PLAIN in {r.conversation_uuid for r in search_conversations(env.store(), "lantern").results}

    monkeypatch.setattr(si, "get_search_index", lambda: None)  # the linear path
    assert search_conversations(env.store(), af.RAW_WORD).results == []


# ---------------------------------------------------------------------------
# A conversation with a step log is not affected (no coder code needed: a guard)
# ---------------------------------------------------------------------------


def test_a_conversation_with_a_step_log_and_a_pb_reads_as_before(env: Env, api: TestClient) -> None:
    from backend.search import search_conversations

    env.copy()
    rows = env.rows()
    assert rows[af.PLAIN].name == "Answer with one word: lantern"
    assert rows[af.NO_WORKSPACE].name == "Empty Orchard Folder"
    for conv in LOGGED_WITH_PB:
        assert UNREADABLE not in rows[conv].notices, conv
        assert rows[conv].human_message_count >= 1, conv
        detail = api.get(f"/api/conversations/{conv}").json()
        assert UNREADABLE not in json.dumps(detail), conv
        assert af.RAW_WORD not in json.dumps(detail), conv
    assert af.PLAIN in {r.conversation_uuid for r in search_conversations(env.store(), "lantern").results}


# ---------------------------------------------------------------------------
# The shape report
# ---------------------------------------------------------------------------


def _leaves(value: Any, prefix: str = "") -> dict[str, int]:
    """Every int (not bool) of a home's report, by its dotted key path."""
    out: dict[str, int] = {}
    if isinstance(value, dict):
        for k, v in value.items():
            out.update(_leaves(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(value, int) and not isinstance(value, bool):
        out[prefix] = value
    return out


def test_the_report_counts_the_raw_only_conversations_of_each_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The brief names no key, so the count is the one number that rises by the raw-only cases.

    The desktop home gets three raw-only conversations (one with a summary row)
    and a .pb beside a step log, so the summary counts rise by 1 and every .pb
    by 4: only the raw-only count rises by exactly 3.
    """
    from cli.antigravity_report import build_report

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    gemini = tmp_path / "gemini"
    cli = af.build_antigravity_home(gemini, "cli")
    desktop = af.build_antigravity_home(gemini, "desktop")
    ide = gemini / af.IDE_HOME_NAME
    before = build_report([cli, desktop, ide])["homes"]

    af.write_raw_conversation(desktop, af.RAW_WITH_ROW)
    af.add_summary_rows(desktop, [af.raw_row(af.RAW_WITH_ROW, app_data_dir=af.HOME_NAMES["desktop"], title=af.RAW_TITLE)])
    af.write_raw_conversation(desktop, af.RAW_ONLY)
    af.write_raw_conversation(desktop, RAW_PREVIEW)
    af.write_raw_conversation(desktop, af.NO_WORKSPACE)  # has a step log: not raw-only
    af.write_raw_conversation(cli, af.PLAIN)  # has a step log: not raw-only
    af.write_raw_conversation(ide, _cid(7))
    af.write_raw_conversation(ide, _cid(8))
    after = build_report([cli, desktop, ide])["homes"]

    old, new = _leaves(before[1]), _leaves(after[1])
    rose = [k for k in new if new[k] - old.get(k, 0) == 3]
    assert len(rose) == 1, f"no single count of the raw-only conversations: {sorted(set(new) - set(old))}"
    key = rose[0]
    assert old.get(key, 0) == 0
    assert _leaves(after[0]).get(key) == 0, "the CLI home has no raw-only conversation"
    assert after[2]["state"] == "found" and _leaves(after[2]).get(key) == 2, "the IDE home has two"
    assert _leaves(before[0]).get(key, 0) == 0


def test_the_report_of_raw_only_conversations_holds_no_text_path_title_or_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.tests.test_antigravity_report import assert_private
    from cli.antigravity_report import build_report, format_report

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    ide = tmp_path / "gemini" / af.IDE_HOME_NAME
    af.write_raw_conversation(ide, af.RAW_ONLY, af.raw_pb("MRKRAWTEXT secret /home/MRKPATH file://x"))
    af.write_raw_conversation(ide, af.RAW_WITH_ROW, af.raw_pb("MRKRAWTWO"))
    af.write_summaries_db(ide, [af.raw_row(af.RAW_WITH_ROW, app_data_dir=af.IDE_HOME_NAME, title="MRKTITLE secret")])
    report = build_report([ide])
    assert report["homes"][0]["state"] == "found"
    assert_private(json.dumps(report), [ide])
    assert_private(format_report(report), [ide])


# ---------------------------------------------------------------------------
# The Antigravity home stays unchanged (plan §6)
# ---------------------------------------------------------------------------


def test_the_copy_and_every_reader_change_no_file_in_the_homes(env: Env, api: TestClient) -> None:
    from backend.search import search_conversations
    from backend.tests.test_antigravity_summaries import assert_home_rules, guarded
    from cli.antigravity_report import build_report

    before = tree(env.gemini)
    with guarded(*env.homes) as g:
        env.copy()
        env.copy()
    assert_home_rules(g)
    assert env.raw_copy(af.RAW_ONLY).is_file()  # the passes read the raw files
    env.rows()
    for conv in RAW_CASES:
        assert api.get(f"/api/conversations/{conv}").status_code == 200, conv
    search_conversations(env.store(), af.RAW_WORD)
    build_report(env.homes)

    assert tree(env.gemini) == before
    for h in env.homes:
        assert not list(h.glob("*-wal")) and not list(h.glob("*-shm")), h.name
