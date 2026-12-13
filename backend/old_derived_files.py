"""Remove the search index and the outline cache of other Explorer versions.

Each derived file has its format version in its name (issue #46, P1-35), so an
upgrade leaves the old file behind (the index can be several GB). The server
calls this when it starts, the watcher at each scan. The MCP server does not.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import stat
import time
from contextlib import closing, suppress
from pathlib import Path

from backend import search_index
from backend.config import get_settings
from backend.long_paths import fs_path
from backend.write_gate import cloud_sync_block, same_path

log = logging.getLogger(__name__)

#: An older process can still use its file, so it must be idle this long.
MIN_IDLE_SEC = 7 * 24 * 3600

_INDEX_NAME = re.compile(r"search-index(\.v[0-9]+)?\.sqlite")
_INDEX_TABLES = {"messages", "indexed_files", "schema_version"}
# The current outline cache, cache.v2.db (mcp_server.server._db_path), never matches.
_CACHE_NAME = "cache.db"
_CACHE_COLUMNS = {
    "session_files": {"session_id", "file_path", "file_mtime", "leaf_message_uuid", "message_count", "cached_at"},
    "message_summaries": {
        "message_uuid", "session_id", "position", "sender", "summary", "char_count", "tool_count", "timestamp",
    },
}


def _is_ours(db: Path) -> bool:
    """True when the tables show that Explorer made the database.

    The user chooses the data folder, so a ``cache.db`` beside it can belong
    to another program. ``immutable`` reads without a ``-wal`` or ``-shm``.
    """
    with closing(sqlite3.connect(f"{db.as_uri()}?mode=ro&immutable=1", uri=True)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if db.name != _CACHE_NAME:
            return tables >= _INDEX_TABLES
        return tables == set(_CACHE_COLUMNS) and all(
            {r[0] for r in conn.execute("SELECT name FROM pragma_table_info(?)", (t,))} == columns
            for t, columns in _CACHE_COLUMNS.items()
        )


def _remove_if_idle(db: Path) -> bool:
    """Remove ``db`` with its ``-wal`` and ``-shm``; False when a check says no."""
    files = []
    for path in (db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
        try:
            files.append((path, os.lstat(fs_path(path))))
        except FileNotFoundError:
            continue
    if not files or not all(stat.S_ISREG(st.st_mode) for _, st in files):
        return False
    if time.time() - max(st.st_mtime for _, st in files) < MIN_IDLE_SEC:
        return False
    has_db = files[0][0] == db
    # Without its database, only a name that is the index's own says whose it is.
    if not (_is_ours(db) if has_db else _INDEX_NAME.fullmatch(db.name)):
        return False
    # The database first: if it is open (Windows), this raises, and all three stay.
    if has_db:
        os.unlink(fs_path(db))
    for path, _ in files[1:] if has_db else files:
        with suppress(OSError):  # A later call gets it, as a file without a database.
            os.unlink(fs_path(path))
    return True


def remove_old_derived_files() -> list[Path]:
    """Remove each old file with its ``-wal`` and ``-shm``; return the databases.

    Never raises: what fails now (on Windows, a file that is open) gets its
    next try at the next call.
    """
    removed: list[Path] = []
    try:
        settings = get_settings()
        if settings.config_corrupt_reason or cloud_sync_block(settings) is not None:
            return removed
        folder = settings.data_dir.parent.absolute()
        current = search_index.default_index_path()
        names = {n.removesuffix("-wal").removesuffix("-shm") for n in os.listdir(fs_path(folder))}
        for name in sorted(names):
            db = folder / name
            if not (_INDEX_NAME.fullmatch(name) or name == _CACHE_NAME) or same_path(db, current):
                continue
            try:
                if _remove_if_idle(db):
                    removed.append(db)
                    log.info("removed the old derived file %s", db)
            except (OSError, ValueError, sqlite3.Error) as exc:
                log.info("did not remove the old derived file %s: %s", db, exc)
    except FileNotFoundError:
        pass  # No data folder yet.
    except Exception:
        log.exception("removing the old derived files failed")
    return removed
