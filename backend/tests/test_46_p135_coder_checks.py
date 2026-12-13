"""Issue #46 P1-35, coder checks: derived files with a version in their name.

Two Explorer versions never open the same index or outline cache, the old
files go away only when that is safe, and the first start (a new, empty index
file, several processes, maybe a full disk) is safe too.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import subprocess
import sys
import threading
import time
from collections import namedtuple
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from backend import old_derived_files as odf
from backend import search_index as si
from backend import summary_cache as sc
from backend.tests._platform_home import patch_home
from backend.tests.builders import build_cc_user_entry, write_cc_jsonl

DAY = 24 * 3600
CURRENT = f"search-index.v{si.SCHEMA_VERSION}.sqlite"
SUFFIXES = ("", "-wal", "-shm")
INDEX_TABLES = ("messages", "indexed_files", "schema_version", "conversation_summaries")
CACHE_TABLES = tuple(f"{t} ({', '.join(sorted(c))})" for t, c in odf._CACHE_COLUMNS.items())
no_symlink = pytest.mark.skipif(sys.platform == "win32", reason="a symlink needs extra rights on Windows")


def _age(path: Path, days: float) -> None:
    t = time.time() - days * DAY
    os.utime(path, (t, t))


def _db(path: Path, tables: tuple[str, ...], days: float = 8) -> list[Path]:
    """A SQLite file with a ``-wal`` and a ``-shm`` beside it, all ``days`` old."""
    with closing(sqlite3.connect(path)) as conn:
        for t in tables:
            conn.execute(f"CREATE TABLE {t}" if "(" in t else f"CREATE TABLE {t} (x)")
        conn.commit()
    files = [path.with_name(path.name + s) for s in SUFFIXES]
    for f in files[1:]:
        f.write_bytes(b"x")
    for f in files:
        _age(f, days)
    return files


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The app folder (the parent of the data folder), outside every cloud folder."""
    from backend.config import get_settings

    home = patch_home(monkeypatch, tmp_path / "home")
    app = home / ".claude-explorer"
    (app / "conversations").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(app / "conversations"))
    get_settings.cache_clear()
    # The real name again: the conftest points it at a scratch file.
    monkeypatch.setattr(si, "default_index_path", lambda: si.index_path(get_settings()))
    return app


# ----- the names -----------------------------------------------------


def test_the_index_and_the_gate_name_the_same_versioned_file(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.config import get_settings
    from backend.write_gate import write_targets

    settings = get_settings()
    assert si.index_path(settings) == folder / CURRENT
    assert folder / CURRENT in write_targets(settings)
    monkeypatch.setattr(si, "SCHEMA_VERSION", 99)
    assert si.index_path(settings) == folder / "search-index.v99.sqlite"
    assert folder / "search-index.v99.sqlite" in write_targets(settings)


def test_the_mcp_server_leaves_an_old_outline_cache_alone(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server import server

    monkeypatch.setattr(server, "_settings", None)
    with closing(sqlite3.connect(folder / "cache.db")) as conn:
        conn.execute("CREATE TABLE message_summaries (message_uuid TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO message_summaries VALUES ('old')")
        conn.commit()
    with closing(server._get_db()) as conn:
        server._ensure_schema(conn)
    assert (folder / "cache.v2.db").exists()
    with closing(sqlite3.connect(folder / "cache.db")) as conn:
        assert conn.execute("SELECT message_uuid FROM message_summaries").fetchall() == [("old",)]


# ----- the removal of old files ---------------------------------------


def test_idle_old_files_go_with_their_wal_and_shm(folder: Path) -> None:
    newer = f"search-index.v{si.SCHEMA_VERSION + 1}.sqlite"
    gone = [f for name in ("search-index.sqlite", "search-index.v17.sqlite", newer)
            for f in _db(folder / name, INDEX_TABLES)]
    gone += _db(folder / "cache.db", CACHE_TABLES)
    stays = _db(folder / CURRENT, INDEX_TABLES) + _db(folder / "cache.v2.db", CACHE_TABLES)

    removed = odf.remove_old_derived_files()

    assert {p.name for p in removed} == {"search-index.sqlite", "search-index.v17.sqlite", newer, "cache.db"}
    assert [f for f in gone if f.exists()] == []
    assert all(f.exists() for f in stays)
    assert (folder / "conversations").is_dir()


def test_a_database_without_wal_and_shm_goes_too(folder: Path) -> None:
    db, wal, shm = _db(folder / "cache.db", CACHE_TABLES)
    wal.unlink()
    shm.unlink()
    odf.remove_old_derived_files()
    assert not db.exists()


@pytest.mark.parametrize("days", [0, 6.9, -30], ids=["now", "under-7-days", "in-the-future"])
@pytest.mark.parametrize("recent", SUFFIXES, ids=["db", "wal", "shm"])
def test_one_recent_file_of_the_three_keeps_all_three(folder: Path, recent: str, days: float) -> None:
    files = _db(folder / "search-index.sqlite", INDEX_TABLES) + _db(folder / "cache.db", CACHE_TABLES)
    for name in ("search-index.sqlite", "cache.db"):
        _age(folder / (name + recent), days)
    assert odf.remove_old_derived_files() == []
    assert all(f.exists() for f in files)


@pytest.mark.parametrize("name", [
    "search-index.sqlite.bak", "search-index.sqlite.bak-20261124", "search-index.v17.sqlite.bak",
    "search-index.vX.sqlite", "search-index.vold.sqlite", "search-index.v.sqlite", "search-index.v15-copy.sqlite",
    "search-index.sqlite-wal.bak", "search-index.v15.sqlite-copy", "search-index.v17.sqlite.", "search-index-v17.sqlite",
    "search-index.v17.1.sqlite", "my-search-index.sqlite", "search-index.sqlite3", "search-index.db",
    "cache.db.bak", "my-cache.db", "cache.v1.db", "cache.v2.db", "cache.v3.db", "cache.sqlite",
    "preferences.json", "config.json", "credentials.json", "search-index.v１７.sqlite",
])
def test_no_other_name_matches(folder: Path, name: str) -> None:
    if sys.platform == "win32" and name.endswith("."):
        pytest.skip("Windows drops the trailing dot")
    files = _db(folder / name, INDEX_TABLES + CACHE_TABLES)
    assert odf.remove_old_derived_files() == []
    assert all(f.exists() for f in files)


def test_only_the_one_folder_is_searched(folder: Path) -> None:
    files = [f for d in (folder / "conversations", folder.parent) for f in _db(d / "cache.db", CACHE_TABLES)]
    assert odf.remove_old_derived_files() == []
    assert all(f.exists() for f in files)


@no_symlink
@pytest.mark.parametrize("suffix", SUFFIXES, ids=["db", "wal", "shm"])
def test_a_symlink_keeps_all_three(folder: Path, tmp_path: Path, suffix: str) -> None:
    files = _db(folder / "search-index.sqlite", INDEX_TABLES)
    target = tmp_path / "elsewhere"
    link = folder / ("search-index.sqlite" + suffix)
    link.rename(target)
    link.symlink_to(target)
    os.utime(link, (0, 0), follow_symlinks=False)
    assert odf.remove_old_derived_files() == []
    assert all(f.exists() for f in files) and target.exists()


def test_a_folder_with_the_name_stays(folder: Path) -> None:
    (folder / "search-index.sqlite").mkdir()
    (folder / "cache.db").mkdir()
    for name in ("search-index.sqlite", "cache.db"):
        _age(folder / name, 30)
    assert odf.remove_old_derived_files() == []
    assert (folder / "search-index.sqlite").is_dir() and (folder / "cache.db").is_dir()


@no_symlink
def test_a_file_that_the_current_name_links_to_stays(folder: Path) -> None:
    files = _db(folder / "search-index.v17.sqlite", INDEX_TABLES)
    (folder / CURRENT).symlink_to(folder / "search-index.v17.sqlite")
    assert odf.remove_old_derived_files() == []
    assert all(f.exists() for f in files)


@pytest.mark.parametrize("name", ["cache.db", "search-index.sqlite"])
@pytest.mark.parametrize("tables", [("bookmarks", "accounts"), ("schema_version",), ()], ids=["other", "part", "empty"])
def test_a_database_of_another_program_stays(folder: Path, name: str, tables: tuple[str, ...]) -> None:
    files = _db(folder / name, tables)
    assert odf.remove_old_derived_files() == []
    assert all(f.exists() for f in files)


def test_a_cache_db_that_also_holds_other_tables_stays(folder: Path) -> None:
    """Explorer 1.2.0 adds its tables to any ``cache.db`` that it finds."""
    files = _db(folder / "cache.db", (*CACHE_TABLES, "accounts"))
    assert odf.remove_old_derived_files() == []
    assert all(f.exists() for f in files)


def test_a_cache_db_with_other_columns_stays(folder: Path) -> None:
    files = _db(folder / "cache.db", ("session_files", "message_summaries"))
    assert odf.remove_old_derived_files() == []
    assert all(f.exists() for f in files)


def test_a_lone_wal_or_shm_goes_only_with_the_name_of_the_index(folder: Path) -> None:
    for name in ("search-index.sqlite", "search-index.v17.sqlite", CURRENT, "cache.db", "search-index.v17.sqlite.bak"):
        for f in _db(folder / name, INDEX_TABLES)[:1]:
            f.unlink()
    _age(folder / "search-index.v17.sqlite-wal", 1)
    odf.remove_old_derived_files()
    assert {f.name for f in folder.iterdir() if f.is_file()} == {
        n + s for n in ("search-index.v17.sqlite", CURRENT, "cache.db", "search-index.v17.sqlite.bak") for s in SUFFIXES[1:]
    }


def test_a_file_that_is_not_sqlite_stays(folder: Path) -> None:
    (folder / "cache.db").write_bytes(b"not a database, but somebody's data" * 50)
    _age(folder / "cache.db", 30)
    assert odf.remove_old_derived_files() == []
    assert (folder / "cache.db").exists()


def test_the_check_of_the_tables_changes_nothing_in_the_folder(folder: Path) -> None:
    db, wal, shm = _db(folder / "cache.db", ("accounts",))
    wal.unlink()
    shm.unlink()
    before = (sorted(os.listdir(folder)), db.stat().st_mtime, db.read_bytes())
    odf.remove_old_derived_files()
    assert (sorted(os.listdir(folder)), db.stat().st_mtime, db.read_bytes()) == before


def test_safe_mode_removes_nothing(folder: Path) -> None:
    from backend.config import get_settings

    files = _db(folder / "search-index.sqlite", INDEX_TABLES)
    (folder / "config.json").write_text("{ not json", encoding="utf-8")
    get_settings.cache_clear()
    assert get_settings().config_corrupt_reason
    assert odf.remove_old_derived_files() == []
    assert all(f.exists() for f in files)


def test_the_cloud_sync_gate_stops_it_until_the_opt_in(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend import write_gate
    from backend.config import get_settings

    files = _db(folder / "search-index.sqlite", INDEX_TABLES)
    monkeypatch.setattr(write_gate, "detect_cloud_sync", lambda _path: "Dropbox")
    assert odf.remove_old_derived_files() == []
    assert all(f.exists() for f in files)

    monkeypatch.setattr(get_settings(), "allow_writes_in_cloud_sync", get_settings().data_dir)
    assert odf.remove_old_derived_files() == [folder / "search-index.sqlite"]


@pytest.mark.parametrize("stuck", SUFFIXES, ids=["db", "wal", "shm"])
def test_a_file_that_is_open_on_windows_gets_a_next_try(
    folder: Path, monkeypatch: pytest.MonkeyPatch, stuck: str
) -> None:
    other = _db(folder / "cache.db", CACHE_TABLES)
    files = _db(folder / "search-index.sqlite", INDEX_TABLES)
    real = os.unlink

    def unlink(path: Any, *a: Any, **kw: Any) -> None:
        if os.path.basename(path) == "search-index.sqlite" + stuck:
            raise PermissionError(13, "in use")
        real(path, *a, **kw)

    with monkeypatch.context() as m:
        m.setattr(odf.os, "unlink", unlink)
        assert folder / "cache.db" in odf.remove_old_derived_files()
    # An open database keeps all three; an open -wal or -shm stays alone.
    left = [f for f in files if f.exists()]
    assert left == (files if not stuck else [folder / ("search-index.sqlite" + stuck)])
    assert odf.remove_old_derived_files() == [folder / "search-index.sqlite"]
    assert not any(f.exists() for f in files + other)


def test_it_never_raises(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(odf.search_index, "default_index_path", boom)
    assert odf.remove_old_derived_files() == []
    monkeypatch.undo()
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(folder / "missing" / "conversations"))
    from backend.config import get_settings

    get_settings.cache_clear()
    assert odf.remove_old_derived_files() == []


def test_the_server_removes_old_files_when_it_starts(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    from backend import main

    # The supervised watcher runs, so this is the server's own call.
    monkeypatch.setenv("CLAUDE_EXPLORER_DISABLE_CC_WATCHER", "1")
    files = _db(folder / "search-index.sqlite", INDEX_TABLES)
    with TestClient(main.app):
        pass
    assert not any(f.exists() for f in files)


def test_the_watcher_removes_old_files_when_it_starts(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend import cc_watcher

    for name in ("_try_start_observer", "_try_start_projects_observer", "_try_start_cowork_observer"):
        monkeypatch.setattr(cc_watcher, name, lambda: None)
    monkeypatch.setattr(cc_watcher, "_start_extra_observers", lambda _d: None)
    files = _db(folder / "search-index.sqlite", INDEX_TABLES)

    async def run() -> None:
        stop = asyncio.Event()
        stop.set()
        await cc_watcher.run_watcher(stop)

    asyncio.run(run())
    assert not any(f.exists() for f in files)


def test_the_mcp_server_does_not_load_the_removal() -> None:
    out = subprocess.run(
        [sys.executable, "-c", "import sys, mcp_server.server; print('backend.old_derived_files' in sys.modules)"],
        capture_output=True, text=True, check=True, cwd=Path(__file__).parents[2],
    )
    assert out.stdout.strip() == "False"


# ----- the first start on a new file -----------------------------------


def test_connections_that_open_a_new_file_at_once_all_succeed(tmp_path: Path) -> None:
    """Before the fix: "database is locked", and tables that one open dropped under another."""
    errors: list[BaseException] = []
    opened: list[Any] = []  # A real process keeps its index open; the conftest closes these.
    for n in range(8):
        start = threading.Barrier(4)

        def opens(path: Path = tmp_path / f"{n}.sqlite", start: threading.Barrier = start) -> None:
            start.wait()
            for cls in (sc.SummaryCache, si.SearchIndex):
                try:
                    opened.append(cls(path))
                except sqlite3.Error as exc:
                    errors.append(exc)

        threads = [threading.Thread(target=opens) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        with closing(sqlite3.connect(tmp_path / f"{n}.sqlite")) as conn:
            assert conn.execute("SELECT version FROM schema_version").fetchall() == [(si.SCHEMA_VERSION,)]
    assert errors == []


def test_an_open_that_saw_an_empty_file_drops_nothing_that_another_process_wrote(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "i.sqlite"
    conv = {"uuid": "c", "name": "t", "source": "CLAUDE_AI", "messages": [
        {"uuid": "m", "sender": "human", "text": "hello", "content": [{"type": "text", "text": "hello"}]}]}
    first: list[si.SearchIndex] = []
    real = si.enable_wal

    def traced(conn: sqlite3.Connection) -> None:
        def on_statement(sql: str) -> None:  # Runs before the statement.
            if not first and sql.startswith(("BEGIN IMMEDIATE", "DROP TABLE")):
                conn.set_trace_callback(None)
                monkeypatch.setattr(si, "enable_wal", real)
                first.append(si.SearchIndex(path))
                first[0].upsert_conversation(conv, tmp_path / "c.json", 1.0)

        real(conn)
        conn.set_trace_callback(on_statement)

    monkeypatch.setattr(si, "enable_wal", traced)
    second = si.SearchIndex(path)
    assert first
    assert second.stats() == {"messages": 1, "files": 1}


def test_wal_mode_waits_for_the_process_that_makes_the_file(tmp_path: Path) -> None:
    from backend.sqlite_read_conns import enable_wal

    with (closing(sqlite3.connect(tmp_path / "f", isolation_level=None, check_same_thread=False)) as first,
          closing(sqlite3.connect(tmp_path / "f", timeout=0)) as second):
        first.execute("BEGIN EXCLUSIVE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            enable_wal(second, timeout=0)
        release = threading.Timer(0.1, first.execute, ["COMMIT"])
        release.start()
        enable_wal(second)
        release.join()
        assert second.execute("PRAGMA journal_mode").fetchone() == ("wal",)


@pytest.fixture
def sessions(folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    from backend.config import get_settings

    claude = tmp_path / "claude"
    monkeypatch.setenv("CLAUDE_DIR", str(claude))
    get_settings.cache_clear()
    paths = []
    for n in range(6):
        sid = f"00000000-0000-4000-8000-00000000000{n}"
        paths.append(write_cc_jsonl(
            claude / "projects" / "-tmp-p" / f"{sid}.jsonl",
            [build_cc_user_entry(uuid=f"u{n}", text="needle " + os.urandom(20000).hex(), session_id=sid)],
        ))
    return paths


def _counting(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    written: list[str] = []
    real = si.SearchIndex._write_entry

    def write(self: si.SearchIndex, entry: dict[str, Any]) -> None:
        written.append(entry["key"])
        real(self, entry)

    monkeypatch.setattr(si.SearchIndex, "_write_entry", write)
    return written


def test_two_processes_that_build_at_once_write_each_file_once(
    sessions: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.store import ConversationStore

    path = tmp_path / "i.sqlite"
    server, watcher = si.SearchIndex(path), si.SearchIndex(path)
    written = _counting(monkeypatch)
    real = si._drift_first_scan

    def scan(store: Any, index: si.SearchIndex) -> Any:
        found = real(store, index)
        if index is server:  # The watcher's whole pass, after the server's scan.
            si.update_drifted_files(store, index=watcher)
        return found

    monkeypatch.setattr(si, "_drift_first_scan", scan)
    si.build_full_index(ConversationStore(), index=server)

    assert server.is_ready()
    assert sorted(written) == sorted(p.stem for p in sessions)
    assert server.stats() == {"messages": 6, "files": 6}


def test_a_changed_file_or_sidecar_is_still_written(tmp_path: Path) -> None:
    index = si.SearchIndex(tmp_path / "i.sqlite")
    conv = {"uuid": "c", "name": "t", "source": "CLAUDE_COWORK", "messages": [
        {"uuid": "m", "sender": "human", "text": "hello", "content": [{"type": "text", "text": "hello"}]}]}
    file = tmp_path / "audit.jsonl"
    assert index.upsert_conversation(conv, file, 1.0, 5.0, skip_if_current=True) == 1
    assert index.upsert_conversation(conv, file, 1.0, 5.0, skip_if_current=True) == 0
    assert index.upsert_conversation(conv, file, 2.0, 5.0, skip_if_current=True) == 1
    assert index.upsert_conversation(conv, file, 2.0, 6.0, skip_if_current=True) == 1
    assert index.upsert_conversation(conv, file, 2.0, None, skip_if_current=True) == 1
    assert index.upsert_conversation(conv, file, 2.0, None) == 1


def _full_disk(index: si.SearchIndex) -> None:
    """SQLite itself raises SQLITE_FULL at the next page."""
    pages = index._write_conn.execute("PRAGMA page_count").fetchone()[0]
    index._write_conn.execute(f"PRAGMA max_page_count = {pages + 15}")


def _almost_full_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(si.shutil, "disk_usage", lambda _p: usage(10**12, 10**12, si.MIN_FREE_BYTES - 1))


@pytest.mark.parametrize("low", [False, True], ids=["full", "almost-full"])
@pytest.mark.parametrize("build", [si.build_full_index, si.update_drifted_files], ids=["build", "drift"])
def test_a_full_disk_stops_the_build_and_search_still_finds_everything(
    sessions: list[Path], monkeypatch: pytest.MonkeyPatch, build: Any, low: bool
) -> None:
    from backend.search import search_conversations
    from backend.store import ConversationStore

    index = si.get_search_index()
    assert index is not None
    written = _counting(monkeypatch)
    with monkeypatch.context() as m:
        if low:
            _almost_full_disk(m)
        else:
            _full_disk(index)
        with pytest.raises(sqlite3.OperationalError, match="full"):
            build(ConversationStore(), index=index)
        assert len(written) < len(sessions), "it stops at the first failure"
        assert not index.is_ready(), "a partial index must not answer"
        assert len(search_conversations(ConversationStore(), "needle").results) == len(sessions)

    # Space again: the next start builds the rest.
    index._write_conn.execute("PRAGMA max_page_count = 1073741823")
    si.build_full_index(ConversationStore(), index=index)
    assert index.is_ready()
    assert len(search_conversations(ConversationStore(), "needle").results) == len(sessions)
