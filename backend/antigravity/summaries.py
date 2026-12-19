"""Read the summary rows of an Antigravity home (issue #170, plan A3 and A5).

``conversation_summaries.db`` is read only through the checked private copy
of ``backend.sqlite_private_copy``: SQLite never gets a path in the home.
Only the known columns are read, and a missing column or table is None,
never an error (a later Antigravity version can change the schema).
``raw_summary`` is never read.
"""

from __future__ import annotations

import logging
import sqlite3
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import orjson

from backend.sqlite_private_copy import read_private_copy

log = logging.getLogger(__name__)

SUMMARY_DB = "conversation_summaries.db"
TABLE = "conversation_summaries"
PARENTS_TABLE = "conversation_parents"
COLUMNS = (
    "conversation_id", "title", "preview", "step_count", "last_modified_time", "workspace_uris",
    "status", "source", "project_id", "agent_name", "parent_conversation_id", "nesting_depth",
    "battle_id", "winning_conversation_id", "app_data_dir",
)
TEMP_PREFIX = "claude-explorer-agsum-"
# The file also holds an FTS5 index of every conversation's text, so it can be
# far larger than Codex state_5; the reads run in the background.
MAX_BYTES = 256 << 20
DEADLINE_S = 1.0


@dataclass(frozen=True)
class SummaryRead:
    """``rows`` is conversation id -> the known columns, or ``None`` after a fallback.

    A row has ``workspaces`` (local paths) in place of ``workspace_uris``.
    A fallback adds exactly one entry to ``warnings``, with no path, title, or id.
    """

    rows: dict[str, dict[str, Any]] | None
    warnings: list[str] = field(default_factory=list)


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}


def _select(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    have = _columns(conn, TABLE)
    if "conversation_id" not in have:
        # The shared reader turns this into an "unknown schema" fallback.
        raise sqlite3.OperationalError(f"{TABLE} has no conversation_id")
    names = [c for c in COLUMNS if c in have]
    rows: dict[str, dict[str, Any]] = {}
    for values in conn.execute(f"SELECT {', '.join(names)} FROM {TABLE}"):  # names: from COLUMNS only
        found = dict(zip(names, values, strict=True))
        if isinstance(found["conversation_id"], str) and found["conversation_id"]:
            rows[found["conversation_id"]] = {c: found.get(c) for c in COLUMNS}
    if {"conversation_id", "parent_id"} <= _columns(conn, PARENTS_TABLE):
        for child, parent in conn.execute(f"SELECT conversation_id, parent_id FROM {PARENTS_TABLE}"):
            row = rows.get(child) if isinstance(child, str) else None
            if row is not None and not row["parent_conversation_id"] and isinstance(parent, str) and parent:
                row["parent_conversation_id"] = parent
    return rows


def workspaces(value: object) -> list[str]:
    """The local paths of a ``workspace_uris`` value (a JSON list of ``file://`` URIs)."""
    try:
        uris = orjson.loads(value) if isinstance(value, (str, bytes)) and value else []
    except orjson.JSONDecodeError:
        return []
    if not isinstance(uris, list):
        return []
    out = []
    for uri in uris:
        parts = urllib.parse.urlsplit(uri) if isinstance(uri, str) else None
        # shortcut: a file URI with a host (a network share) is skipped; add it if a recording shows one.
        if parts is not None and parts.scheme == "file" and parts.netloc in ("", "localhost") and parts.path:
            out.append(urllib.request.url2pathname(parts.path))
    return out


def is_own_row(row: dict[str, Any], home: Path) -> bool:
    """A5: the row belongs to this home (its ``app_data_dir`` is the home's folder name, or empty)."""
    return row.get("app_data_dir") in (None, "", home.name)


def read_summaries(home: Path, *, all_homes: bool = False) -> SummaryRead:
    """The summary rows of ``home``, or a fallback with one warning.

    Only the rows of this home (A5), unless ``all_homes`` (the shape report
    counts the others).
    """
    rows, reason = read_private_copy(
        home, SUMMARY_DB, _select,
        log=log, log_label="Antigravity conversation_summaries", temp_prefix=TEMP_PREFIX,
        deadline_s=DEADLINE_S, max_bytes=MAX_BYTES,
    )
    if reason is not None:
        return SummaryRead(None, [reason])
    out = {}
    for conv, row in (rows or {}).items():
        if all_homes or is_own_row(row, home):
            shown = {k: v for k, v in row.items() if k != "workspace_uris"}
            shown["workspaces"] = workspaces(row["workspace_uris"])
            out[conv] = shown
    return SummaryRead(out)
