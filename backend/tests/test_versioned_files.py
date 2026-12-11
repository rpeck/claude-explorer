"""P1-35: derived files carry their format version, and old ones are cleaned up (issue #46).

Two versions of Claude Explorer that run at once never open the same derived
file (the bug that P1-24 found; ``test_subagent_compat.py`` K1):

* search index and summary cache: ``search-index.v<SCHEMA_VERSION>.sqlite``;
* MCP outline cache: ``cache.v2.db``.

The server and the watcher remove the old files (``search-index.sqlite``,
other ``search-index.v<number>.sqlite``, ``cache.db``, each with its ``-wal``
and ``-shm``) when none of the three changed for 7 days. **Most of this file
is about what must stay:** a wrong removal deletes a user's data.

Each test of the removal runs the public start of the server (the lifespan) or
of the watcher (``run_watcher``). A removal must be over when the server's
startup tasks end. In each "must stay" test one old file must go (the control),
so a start that removes nothing cannot pass.

Synthetic data only, in a temporary home.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import time
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from backend import search_index as si
from backend.tests import test_archive_sync_wiring as _wiring
from backend.tests import test_cloud_sync_gate as _gate
from backend.tests.test_cloud_sync_gate import CC_SESSION, NEEDLE, CloudEnv
from backend.tests.test_subagent_compat import (
    V120_INDEX,
    V120_OUTLINE,
    own_file_names,
)

local, cloud, mcp, watcher_state = _gate.local, _gate.cloud, _gate.mcp, _gate.watcher_state
fake_observers = _wiring.fake_observers

# ---------------------------------------------------------------------------
# The names (one place)
# ---------------------------------------------------------------------------


def index_file() -> Path:
    """This version's search index and summary cache."""
    return si.default_index_path()


def outline_file() -> Path:
    """This version's MCP outline cache."""
    from mcp_server import server

    return server._db_path()


INDEX_NAME = f"search-index.v{si.SCHEMA_VERSION}.sqlite"
OUTLINE_NAME = "cache.v2.db"
#: The names that v1.2.0 uses.
OLD_INDEX, OLD_OUTLINE = "search-index.sqlite", "cache.db"
OLDER, NEWER = "search-index.v15.sqlite", f"search-index.v{si.SCHEMA_VERSION + 1}.sqlite"

HOUR, DAY = 3600, 86400
OLD = 7 * DAY + HOUR
RECENT = 7 * DAY - HOUR

# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------


def _database(path: Path, script: str) -> None:
    con = sqlite3.connect(str(path))
    con.executescript(script)
    con.close()


def _age(path: Path, seconds: float) -> None:
    stamp = time.time() - seconds
    os.utime(path, (stamp, stamp))


def put(folder: Path, name: str, age: float = OLD, *, wal: float | None = None, shm: float | None = None) -> Path:
    """A real old file ``name``, last changed ``age`` seconds ago, with a ``-wal`` and ``-shm`` of these ages."""
    path = folder / name
    _database(path, V120_OUTLINE if name == OLD_OUTLINE else V120_INDEX)
    for suffix, seconds in (("-wal", wal), ("-shm", shm)):
        if seconds is not None:
            sibling = folder / f"{name}{suffix}"
            sibling.write_bytes(b"old")
            _age(sibling, seconds)
    _age(path, age)
    return path


def names(folder: Path) -> set[str]:
    return {p.name for p in folder.iterdir()}


# ---------------------------------------------------------------------------
# The starts
# ---------------------------------------------------------------------------

Start = Callable[[Callable[[], bool]], Awaitable[None]]


def _fresh_process() -> None:
    from backend import cc_watcher, config
    from backend import summary_cache as sc

    si.reset_search_index_for_tests()
    sc.reset_summary_cache_for_tests()
    config.get_settings.cache_clear()
    cc_watcher.reset_projects_drift_for_tests()


async def start_server(done: Callable[[], bool]) -> None:
    """Start the server, and stop it when ``done()``, or when its startup tasks have ended."""
    from backend import main

    _fresh_process()
    end = time.monotonic() + 60
    async with main.lifespan(main.app):
        while not done() and time.monotonic() < end and len(asyncio.all_tasks()) > 1:
            await asyncio.sleep(0.02)
    _fresh_process()


async def start_watcher(done: Callable[[], bool]) -> None:
    """Start the watcher, and stop it when ``done()``, or after 5 scans."""
    from backend import cc_watcher

    _fresh_process()
    scans = 0
    scan_once = cc_watcher.scan_once

    def counted() -> int:
        nonlocal scans
        scans += 1
        return scan_once()

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(cc_watcher, "SCAN_INTERVAL_SEC", 0.02)
        mp.setattr(cc_watcher, "scan_once", counted)
        stop = asyncio.Event()
        task = asyncio.create_task(cc_watcher.run_watcher(stop))
        while not done() and scans < 5 and not task.done():
            await asyncio.sleep(0.02)
        stop.set()
        await asyncio.wait_for(task, timeout=60)
    _fresh_process()


STARTS = [pytest.param(start_server, id="server"), pytest.param(start_watcher, id="watcher")]


def call(tool: str, **kwargs: Any) -> Any:
    """Call an MCP tool."""
    from mcp_server import server

    return _wiring._tool(server, tool, **kwargs)


def _never() -> bool:
    return False


def _gone(*paths: Path) -> Callable[[], bool]:
    return lambda: not any(os.path.lexists(p) for p in paths)


# ---------------------------------------------------------------------------
# The environment
# ---------------------------------------------------------------------------


def _as_released(env: CloudEnv, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The folder of the derived files, with the names that the released code uses."""
    own_file_names(monkeypatch)
    # The server alone: ``start_watcher`` runs the watcher. No read of real credentials.
    for name in ("CLAUDE_EXPLORER_DISABLE_CC_WATCHER", "CLAUDE_EXPLORER_SKIP_MIGRATION"):
        monkeypatch.setenv(name, "1")
    return env.data_dir.parent


@pytest.fixture
def app(local: CloudEnv, monkeypatch: pytest.MonkeyPatch, fake_observers: Any) -> Iterator[Path]:
    """The app folder ``~/.claude-explorer``, which holds the derived files."""
    yield _as_released(local, monkeypatch)
    _fresh_process()


# ---------------------------------------------------------------------------
# The names
# ---------------------------------------------------------------------------


def test_each_derived_file_has_its_version_in_its_name(app: Path, mcp: Any) -> None:
    assert index_file() == app / INDEX_NAME
    assert outline_file() == app / OUTLINE_NAME


async def test_a_start_and_the_mcp_tools_never_make_a_file_of_the_old_name(app: Path, mcp: Any) -> None:
    await start_server(_never)
    call("get_session_outline", conversation_id=CC_SESSION)
    call("list_sessions", query=NEEDLE)

    assert {INDEX_NAME, OUTLINE_NAME} <= names(app)
    assert not {n for n in names(app) if n.startswith((OLD_INDEX, OLD_OUTLINE))}


# ---------------------------------------------------------------------------
# What goes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("start", STARTS)
async def test_old_files_go_after_seven_days(app: Path, start: Start) -> None:
    old = [
        put(app, OLD_INDEX, wal=OLD, shm=OLD),
        put(app, OLDER, wal=OLD),
        put(app, NEWER),  # of a newer version that the user left
        put(app, OLD_OUTLINE, wal=OLD, shm=OLD),
    ]
    doomed = {n for n in names(app) if n.startswith((OLD_INDEX, OLDER, NEWER, OLD_OUTLINE))}
    assert len(doomed) == 9
    others = names(app) - doomed

    await start(_gone(*old))

    assert names(app) & doomed == set()
    assert others <= names(app)


async def test_a_wal_without_its_database_goes_too(app: Path) -> None:
    """What is left when an earlier start removed the database and then failed."""
    old = put(app, OLD_INDEX)
    orphans = [app / f"{OLDER}{suffix}" for suffix in ("-wal", "-shm")]
    for path in orphans:
        path.write_bytes(b"old")
        _age(path, OLD)

    await start_server(_gone(old, *orphans))

    assert not {n for n in names(app) if n.startswith((OLDER, OLD_INDEX))}


async def test_a_file_that_cannot_be_removed_stops_nothing_and_goes_at_the_next_start(
    app: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    locked = put(app, OLDER)
    others = [put(app, n) for n in (OLD_OUTLINE, OLD_INDEX, "search-index.v3.sqlite", NEWER)]

    with monkeypatch.context() as m:
        # Path.unlink calls os.unlink.
        for name, real in {"unlink": os.unlink, "remove": os.remove}.items():

            def refuse(path: Any, *a: Any, _real: Any = real, **kw: Any) -> None:
                if os.path.basename(os.fspath(path)) == OLDER:
                    raise PermissionError(13, "The process cannot access the file", str(path))
                _real(path, *a, **kw)

            m.setattr(os, name, refuse)
        await start_server(_gone(*others))
        assert locked.exists()
        assert [p.name for p in others if p.exists()] == [], "one locked file must not keep the others"

    await start_server(_gone(locked))
    assert not locked.exists()


# ---------------------------------------------------------------------------
# What stays
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("start", STARTS)
async def test_a_family_with_a_recent_change_stays_whole(app: Path, start: Start) -> None:
    """An older version still runs: it writes the ``-wal``, and the database keeps its old time."""
    recent: dict[str, dict[str, float]] = {
        "search-index.v3.sqlite": {"age": RECENT},
        "search-index.v4.sqlite": {"wal": RECENT},
        "search-index.v5.sqlite": {"wal": OLD, "shm": 0},
        "search-index.v6.sqlite": {"age": RECENT, "wal": OLD, "shm": OLD},
        "search-index.v7.sqlite": {"age": -DAY},  # a clock that was wrong
        OLD_OUTLINE: {"wal": RECENT, "shm": OLD},
    }
    for name, ages in recent.items():
        put(app, name, **ages)
    before = {p.name: p.read_bytes() for p in app.iterdir() if p.name.startswith(tuple(recent))}
    assert len(before) == 13
    control = put(app, OLD_INDEX)

    await start(_gone(control))

    assert not control.exists(), "the control: this start removes old files"
    assert {n: (app / n).read_bytes() for n in before if (app / n).exists()} == before


@pytest.mark.parametrize("start", STARTS)
async def test_every_other_name_stays(app: Path, tmp_path: Path, start: Start) -> None:
    kept = [
        "search-index.sqlite.bak", "search-index.sqlite.bak-2026-12-01", "search-index.v15.sqlite.bak",
        "search-index.sqlite.bak-wal", "search-index.v15.bak.sqlite", "search-index.bak.sqlite",
        "search-index.v15-copy.sqlite", "search-index.v.sqlite", "search-index.vold.sqlite",
        "search-index.v15.sqlite.old", "search-index copy.sqlite", "search-index-v15.sqlite",
        "my-search-index.sqlite", "search-index.db",
        "cache.db.bak", "cache.db.bak-wal", "cache.v1.db", "cache.v3.db", "cache.v2.db.bak", "my-cache.db", "cache.sqlite",
        "bookmarks.json", "preferences.json", "machine.json", "credentials.json", "notes.sqlite",
    ]
    # Real databases: only the name tells them from an old file of the app.
    index, outline = (put(tmp_path, n).read_bytes() for n in (OLD_INDEX, OLD_OUTLINE))
    for name in kept:
        (app / name).write_bytes(index if "search" in name else outline if "cache" in name else b"mine")
        _age(app / name, 400 * DAY)
    # The old names, but not in the app folder itself.
    elsewhere = [app / d / n for d in ("conversations", "cc-images", "backup") for n in (OLD_INDEX, OLDER, OLD_OUTLINE)]
    for path in elsewhere:
        path.parent.mkdir(exist_ok=True)
        put(path.parent, path.name, 400 * DAY)
    control = put(app, OLD_INDEX)

    await start(_gone(control))

    assert not control.exists(), "the control: this start removes old files"
    assert [n for n in kept if not (app / n).exists()] == []
    assert [str(p.relative_to(app)) for p in elsewhere if not p.exists()] == []


async def test_a_folder_and_a_symlink_stay_and_so_does_the_links_target(app: Path, tmp_path: Path) -> None:
    folder = app / OLDER
    folder.mkdir()
    (folder / "mine.txt").write_text("mine")
    outside = tmp_path / "outside"
    outside.mkdir()
    target = put(outside, "real.sqlite", 400 * DAY)
    link, dead_link = app / "search-index.v9.sqlite", app / "search-index.v10.sqlite"
    try:
        link.symlink_to(target)
        dead_link.symlink_to(outside / "missing.sqlite")
    except OSError:
        pytest.skip("no right to make symbolic links")
    os.utime(folder, (1, 1))
    if os.utime in os.supports_follow_symlinks:  # not on Windows
        for p in (link, dead_link):
            os.utime(p, (1, 1), follow_symlinks=False)
    control = put(app, OLD_INDEX)

    await start_server(_gone(control))

    assert not control.exists(), "the control: this start removes old files"
    assert (folder / "mine.txt").read_text() == "mine"
    assert link.is_symlink() and dead_link.is_symlink()
    assert target.exists()


@pytest.mark.parametrize("name", [OLD_INDEX, OLD_OUTLINE])
async def test_a_file_of_another_program_stays(app: Path, name: str) -> None:
    """The files are in the parent of the data folder, and the user chooses the data folder.

    With ``data_dir`` = ``~/Documents/claude``, a ``cache.db`` in ``~/Documents`` can be anybody's.
    """
    theirs = app / name
    _database(theirs, "CREATE TABLE photos (id INTEGER PRIMARY KEY, pixels BLOB); INSERT INTO photos (id) VALUES (1);")
    _age(theirs, 400 * DAY)
    control = put(app, OLDER)

    await start_server(_gone(control))

    assert not control.exists(), "the control: this start removes old files"
    assert theirs.exists()


@pytest.mark.parametrize("start", STARTS)
async def test_the_current_files_stay_however_old(app: Path, mcp: Any, start: Start) -> None:
    await start_server(_never)
    call("get_session_outline", conversation_id=CC_SESSION)
    _fresh_process()
    current = [index_file(), outline_file()]
    inodes = [p.stat().st_ino for p in current]
    control = put(app, OLDER)
    for p in app.iterdir():
        if p.is_file():
            _age(p, 400 * DAY)

    await start(_gone(control))

    assert not control.exists(), "the control: this start removes old files"
    assert [p.name for p in current if not p.exists()] == []
    assert [p.stat().st_ino for p in current] == inodes


# ---------------------------------------------------------------------------
# The gates
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("start", STARTS)
async def test_nothing_goes_in_corrupt_config_safe_mode(app: Path, local: CloudEnv, start: Start) -> None:
    old = [put(app, OLD_INDEX), put(app, OLDER), put(app, OLD_OUTLINE)]
    _wiring.write_corrupt_config(local.home)

    await start(_never)
    assert [p.name for p in old if not p.exists()] == []

    local.write_config({})  # the user repairs it
    for p in old:
        _age(p, OLD)  # a start without P1-35 opens these files
    await start(_gone(*old))
    assert [p.name for p in old if p.exists()] == []


@pytest.mark.parametrize("start", STARTS)
async def test_nothing_goes_while_the_cloud_sync_gate_is_closed(
    cloud: CloudEnv, monkeypatch: pytest.MonkeyPatch, fake_observers: Any, start: Start
) -> None:
    folder = _as_released(cloud, monkeypatch)
    old = [put(folder, OLD_INDEX), put(folder, OLDER), put(folder, OLD_OUTLINE)]

    await start(_never)
    assert [p.name for p in old if not p.exists()] == []

    cloud.opt_in()
    await start(_gone(*old))
    assert [p.name for p in old if p.exists()] == []


def test_the_mcp_server_removes_nothing(app: Path, mcp: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A user can have many of them, and each starts and stops at any time. (A guard: it passes today.)"""
    from mcp_server import server

    old = [put(app, n) for n in (OLD_INDEX, OLDER, NEWER, OLD_OUTLINE)]
    monkeypatch.setattr(server.mcp, "run", lambda *a, **k: None)

    server.main()
    call("list_projects")
    call("list_sessions", query=NEEDLE)
    for tool in ("get_session_outline", "get_messages", "export_session"):
        call(tool, conversation_id=CC_SESSION)

    assert [p.name for p in old if not p.exists()] == []


# ---------------------------------------------------------------------------
# After an upgrade
# ---------------------------------------------------------------------------


async def test_the_first_start_after_an_upgrade_leaves_the_old_index_alone(app: Path) -> None:
    """Nothing is shared or migrated: v1.2.0 still finds its own file as it left it."""
    old = put(app, OLD_INDEX, age=HOUR)
    before = old.read_bytes()

    await start_server(_never)

    assert old.read_bytes() == before
    assert index_file() == app / INDEX_NAME
    assert index_file().exists()
