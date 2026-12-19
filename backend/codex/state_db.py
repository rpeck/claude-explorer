"""Read ``state_5.sqlite.threads`` from a checked private copy (plan D17).

A SQLite connection on the live file creates ``-wal`` and ``-shm`` in a
clean Codex home, and it takes locks there (plan §3, §1.2). So this module
never gives SQLite a path in the Codex home: the copy, its checks (council
N5, 2026-11-19, rules 1-13), and the read live in
``backend.sqlite_private_copy``, which the Antigravity summary reader shares
(#170, plan A3). A rejected copy is retried; then the read falls back, and
the caller keeps the archived values (rule 11).

The constants and ``_after_chunk`` are read at each call, so a test can
change them on this module.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend import sqlite_private_copy as private_copy

log = logging.getLogger(__name__)

STATE_DB = "state_5.sqlite"
COLUMNS = (
    "id", "rollout_path", "title", "name", "archived", "cwd", "git_sha", "git_branch",
    "git_origin_url", "model", "history_mode", "updated_at_ms", "thread_source", "source",
)
MAX_BYTES = private_copy.MAX_BYTES
DEADLINE_S = private_copy.DEADLINE_S
MAX_ATTEMPTS = private_copy.MAX_ATTEMPTS
CACHE_TTL_S = private_copy.CACHE_TTL_S
CHUNK_SIZE = private_copy.CHUNK_SIZE
TEMP_PREFIX = "claude-explorer-state5-"


@dataclass(frozen=True)
class StateRead:
    """``rows`` is thread id -> the §3 columns, or ``None`` after a fallback.

    A fallback adds exactly one entry to ``warnings``.
    """

    rows: dict[str, dict[str, Any]] | None
    warnings: list[str] = field(default_factory=list)


def _after_chunk(kind: str, copied: int) -> None:
    """A test seam: runs after each chunk read from a Codex file.

    ``kind`` is "main", "wal", or "main_reread"; ``copied`` is the number of
    bytes read from that file so far in this attempt.
    """


def _select_threads(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    cursor = conn.execute(f"SELECT {', '.join(COLUMNS)} FROM threads")
    return {row[0]: dict(zip(COLUMNS, row, strict=True)) for row in cursor if isinstance(row[0], str)}


def read_threads(home: Path) -> StateRead:
    """Read the ``threads`` rows of a Codex home, or fall back with a warning.

    The whole read takes at most 250 ms and 3 attempts. The last accepted
    result is reused for 60 s while the files keep the same stat and salts.
    """
    rows, reason = private_copy.read_private_copy(
        home, STATE_DB, _select_threads,
        log=log, log_label="Codex state_5", temp_prefix=TEMP_PREFIX,
        deadline_s=DEADLINE_S, max_bytes=MAX_BYTES, max_attempts=MAX_ATTEMPTS,
        cache_ttl_s=CACHE_TTL_S, chunk_size=CHUNK_SIZE, after_chunk=_after_chunk,
    )
    return StateRead(rows) if reason is None else StateRead(None, [reason])


def cleanup_stale_temp_dirs(min_age_s: float = 0.0) -> None:
    """Delete leftover temp folders of this reader (the startup sweep).

    Only a folder with the prefix, owned by this user, mode 0700, and not a
    symlink or a reparse point. A folder younger than ``min_age_s`` stays.
    """
    private_copy.cleanup_stale_temp_dirs(TEMP_PREFIX, "state_5", log, min_age_s)
