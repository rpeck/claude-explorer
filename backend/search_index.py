"""SQLite FTS5 inverted index for full-text search.

Backend caches at a glance (Cache landscape, 2026-05-18):
  * ``FileCache`` (``backend/cache.py``) — in-memory, per-path
    mtime-keyed cache of parsed conversation dicts; LRU-bounded;
    lost on process restart.
  * ``SummaryCache`` (``backend/summary_cache.py``) — SQLite-persisted
    sidebar summaries; mtime+size invalidation per row; full table
    wipe on ``claude_code_reader.LOGIC_VERSION`` mismatch at lifespan
    startup.
  * ``SearchIndex`` (this module) — SQLite FTS5 inverted index;
    drift-first incremental rebuild keyed on ``indexed_files`` mtime;
    a new file per ``SCHEMA_VERSION`` (:func:`index_path`); full
    drop+rebuild on column-set drift in the ``messages`` virtual table.

Replaces the linear-scan search path (``backend/search.py``) for queries that
can be answered by a token-based inverted index. The linear-scan code remains
as the fallback whenever the index is unavailable, not yet built, or returns
a SQLite error.

Architecture (Scatter-Gather):
    The FTS5 index is used purely as an inverted index — it returns
    ``(conv_uuid, message_uuid)`` tuples for matched messages and nothing
    else. The body text is NOT pulled across the SQLite/Python boundary.
    The query path then loads each matched conversation from
    :class:`backend.cache.FileCache` (already warm from listing/rendering)
    and runs the existing :func:`backend.search.create_snippet` on the
    flattened message text. This guarantees the response is byte-for-byte
    compatible with the linear-scan path: same snippet boundaries, same
    title pseudo-message, same sort order, same ``MessageSnippet`` shape.

Lifecycle:
    1. **Initial build**: a background task in the FastAPI lifespan calls
       :func:`build_full_index`, which walks every JSON/JSONL file via
       ``store.get_all_conversations_raw()`` and inserts rows.
    2. **Incremental updates**: the CC watcher (``backend/cc_watcher.py``)
       calls :func:`update_drifted_files` after a debounced batch of
       JSONL events (each pass on a new ``threading.Timer`` thread), and
       once per backstop scan (600 s default). Mtime check
       short-circuits no-op cases.
    3. **Drift safety**: every search query, if the index is ready, queries
       it directly. The watcher catches any drift on its next pass.
    4. **Fallback**: if the index isn't ready (initial build still running)
       OR FTS5 isn't available in this sqlite3 build OR a sqlite3.Error
       fires at query time, the search code falls back to linear scan.

Schema:
    See :data:`SCHEMA_SQL`. :data:`SCHEMA_VERSION` is in the file name
    (:func:`index_path`), so a bump builds a new file on the next open.

Threading:
    Read connections are per-thread (FastAPI runs sync route handlers in
    a thread pool), through :class:`backend.sqlite_read_conns.PerThreadReadConns`.
    A thread's connection closes when the thread ends, so short-lived
    threads (the watcher's debounce Timer) do not leak file descriptors.
    Writes go through a single dedicated connection guarded by
    ``threading.Lock``. WAL mode lets readers proceed concurrently with
    the writer without blocking.

Deleting a conversation's rows:
    FTS5 cannot index the UNINDEXED ``conv_uuid`` column, so a delete by
    ``conv_uuid`` reads every row of ``messages``. Writes find the rows
    through the ``message_rowids`` map and delete them by rowid instead.
    See :meth:`SearchIndex._sync_message_rowids`.
"""

from __future__ import annotations

import functools
import logging
import os
import shutil
import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from fetcher.paths import REMOTE_COWORK_DIRNAME, REMOTE_SESSION_PREFIX

from . import long_paths
from .cc_peer_messages import peer_index_rows
from .compact_prefixes import (
    COMPACTION_TITLE_PREFIX,
    is_compaction_prefix_text,
)
from .config import Settings, get_settings
from .long_paths import fs_path
from .preferences_store import include_internal_runs
from .search_text import _extract_code_mode_text, _extract_searchable_text
from .sources.ids import SourceFilter
from .sources.registry import get_adapter, get_adapter_or_none, get_adapters
from .sqlite_read_conns import PerThreadReadConns, enable_wal
from .tickets import index_rows as ticket_index_rows

logger = logging.getLogger(__name__)


# Bump to force a full drop+rebuild on next open. Used when the schema
# below changes in a way the existing data can't satisfy.
#
# IMPORTANT: bumping this triggers a drop+rebuild only when the
# `SearchIndex` constructor next runs — i.e. on the NEXT PROCESS START.
# A running uvicorn worker that hot-reloads only the Python source will
# NOT pick up the version change until restart. In dev with
# `--reload`, uvicorn restarts workers on .py edits, so this is
# sufficient. In production, deploying new code restarts the workers.
# A documented manual escape hatch (`claude-explorer reindex-search`)
# also forces a fresh rebuild without bumping.
#
# Version history:
#   * v1: initial FTS5 index over message text + content blocks.
#   * v2 (2026-05-12, V1 polish round 3): also indexes the
#     `slash_command` field on CC command markers so searches for
#     `/coding` (literal) or `coding` (FTS5 token) hit the marker
#     bubble even when the user's args body doesn't contain the word.
#   * v3 (2026-05-13, V1 polish): `thinking` content blocks are no
#     longer indexed (see backend/search.py:_extract_searchable_text).
#     Bumping the version forces a one-time rebuild on next startup so
#     stale entries with thinking-only token matches don't poison FTS5
#     top-N ranking (e.g., a thinking-only hit displacing a real prose
#     match from the top 5000). Index rebuild is non-blocking via the
#     existing lifespan task.
#   * v4 (2026-05-13, V1 polish cleanup): argless command markers
#     (`is_command_marker=True` — `/exit`, `/clear`, `/compact`,
#     plus leading-prelude rows) are no longer indexed. They're
#     chrome that the viewer hides behind SessionPreludeAffordance /
#     SlashCommandBadge and the export surfaces drop via
#     export._is_excludable_marker; mirroring that exclusion in
#     search closes the "one truth, three surfaces" invariant.
#     Argful markers (`/coding <prose>`, `/plan <prose>`) carry
#     is_command_marker=False and continue to be searchable on
#     both the user's prose body and the slash_command token.
#     Bumping the version forces a one-time rebuild on next startup
#     so existing argless-marker body rows in the index get cleared.
#   * v5 (2026-05-14, sidebar-scope propagation): adds an
#     ``organization_id UNINDEXED`` column so the workspace dropdown
#     can narrow search results in SQL (mirrors how source and
#     project_path already work). Bumping the version forces a one-
#     time rebuild so the new column gets populated for every row.
#     Cost: ~36 chars per row UNINDEXED — negligible. The lifespan
#     task (backend/main.py:253, asyncio.to_thread) makes the
#     rebuild non-blocking; queries fall back to linear scan during
#     the rebuild window.
#   * v6 (2026-05-16, PHASE_2 Workstream A): adds
#     ``conv_created_at`` and ``conv_updated_at`` UNINDEXED columns
#     so the FTS5 fast path can build SearchResult objects (which
#     carry conversation-level timestamps) without walking the
#     conversation corpus or hitting the summary cache for every
#     hit. Cost: ~50 chars per row UNINDEXED — negligible against
#     the 861 MB index. Bumping the version forces a one-time
#     rebuild so the new columns get populated. The build remains
#     non-blocking via the existing lifespan task.
#   * v7 (2026-05-16, SEARCH_TOOL_AWARENESS plan §A): adds a second
#     indexed body column ``body_text`` carrying the text-only
#     projection (tool_use / tool_result stripped). The query path
#     selects via FTS5 column-scoped MATCH (``{body_text}:(...)`` vs
#     ``{body}:(...)``) so the Tools toggle behaves the same on the
#     fast path as on the linear-scan path — a hit whose only token
#     lives inside a hidden tool block is excluded BEFORE bm25
#     ranks. Cost: ~30% index size growth (text-only is most of the
#     body for typical CC sessions). Bumping the version forces a
#     one-time rebuild; the build remains non-blocking via the
#     existing lifespan task.
#   * v8 (2026-05-18, doubled-snippet bug): no schema change, but
#     ``_extract_searchable_text`` no longer appends both
#     ``message['text']`` AND each text-type content block. Pre-v8
#     rows have the prose indexed twice (``"X\nX"``), which surfaces
#     in the UI as doubled snippets (e.g. "Good! Now deploy this
#     image:\nGood! Now deploy this image:"). Bumping forces a one-
#     time rebuild so existing rows get the deduped projection;
#     query path falls back to linear scan during the rebuild.
#   * v9 (2026-05-19, doubled-snippet bug, tool-arg sibling): no
#     schema change, but ``_stringify_tool_input`` switched from
#     ``json.dumps + per-value append`` (which doubled every
#     value-text) to ``keys-line + deduped values`` (Option C). The
#     visible cost on pre-v9 rows was the same doubled-snippet UX
#     on every tool-call search hit (e.g. a search for "echo hello"
#     against a Bash tool_use rendered as two identical rows).
#     Bumping forces a one-time rebuild so existing rows get the
#     deduped projection.
# v10 (2026-05-23): adds the ``conversations`` projection table that
# accelerates the title sweep. Pre-v10 the sweep ran
# ``SELECT ... FROM messages WHERE title LIKE '%X%' GROUP BY conv_uuid``
# against the FTS5 virtual table (250K rows / 2.5GB on the user's real
# corpus) which cost ~6.3 s per cold search — 82% of total wall time.
# The projection is one row per conversation (~344 on the user's
# corpus) so LIKE scans in microseconds. Bumping the version triggers
# the v9→v10 migration in :meth:`_init_schema` which populates the
# projection via INSERT INTO conversations SELECT ... FROM messages
# GROUP BY conv_uuid — avoids the 30-min full FTS5 rebuild.
#   * v11 (2026-05-23, compact-marker auto-expand fix): no schema
#     change, but ``_extract_searchable_text`` now drops the BODY for
#     manual ``/compact`` trigger rows (the user message that wraps
#     ``<command-name>/compact</command-name>`` + the user prompt inside
#     ``<command-args>``). Pre-v11 the trigger-row body — including the
#     verbatim user prompt — was in the FTS5 inverted index, so a search
#     for words the user typed in their own /compact prompt landed on
#     the trigger row's UUID instead of the isCompactSummary marker
#     UUID. The wrong UUID broke the frontend's compact-marker
#     auto-expand chain (which keys on ``compact_marker.message_uuid``).
#     Bumping the version forces a one-time full rebuild on next start
#     so deployed users get the cleansed index automatically; query path
#     falls back to linear scan during the rebuild window. The slow
#     scatter-gather paths in backend.search also apply a per-conv
#     trigger→marker UUID rewrite as belt-and-suspenders for any latent
#     stale-index hits during the rebuild window AND for the linear-scan
#     fallback's correctness.
#   * v12 (2026-05-25, Cowork search-recovery): two coupled changes that
#     ride one schema bump.
#
#     (a) Add a ``conv_uuid TEXT`` column to ``indexed_files`` so
#     :meth:`delete_by_path` can look up the conv_uuid directly instead
#     of guessing it from ``file_path.stem``. Pre-v12 the stem heuristic
#     worked for CC + Desktop files (``<uuid>.jsonl`` / ``<uuid>.json``)
#     but silently broke for Cowork (``local_<uuid>/audit.jsonl`` ⇒
#     stem == ``"audit"``). A Cowork ``delete_by_path`` call would drop
#     the ``indexed_files`` row (keyed by path, correct) but the
#     ``DELETE FROM messages WHERE conv_uuid = 'audit'`` no-op'd —
#     orphan messages + conversations rows accumulated.
#
#     (b) Purge orphan Cowork state from existing user indexes. The
#     2026-05-25 bug report surfaced a live index with 42 cowork paths
#     in ``indexed_files`` but ZERO ``messages`` rows tagged
#     ``CLAUDE_COWORK``. The transactional code paths make this state
#     "impossible" under normal operation, so the root cause is either
#     an in-flight migration race or an externally-induced corruption
#     (mid-run CLI version mismatch). The recovery path is
#     deterministic regardless: drop all CLAUDE_COWORK rows from
#     ``messages`` + ``conversations`` and drop all ``audit.jsonl``
#     paths from ``indexed_files``. The next drift pass treats the
#     live cowork sessions as "new" and re-upserts them cleanly with
#     real messages.
#
#     Migration shape: FAST migration (mirrors v9→v10), NOT a full
#     DROP+rebuild. The user's real CC corpus is ~252K rows / 2.5 GB
#     of FTS5 inverted-list data — a full rebuild from disk would take
#     ~minutes during which search degrades to the linear-scan
#     fallback. The v12 migration touches only Cowork rows + adds a
#     column to ``indexed_files`` + backfills ``conv_uuid`` from
#     ``path.stem`` for the surviving CC/Desktop rows (where stem ==
#     uuid by construction). Total work: ~ms on any plausible corpus.
#     Pinned by ``test_cowork_search_bug_2026_05_25.py::
#     test_v11_to_v12_fast_migration_purges_orphan_cowork_state``.
#   * v13 (2026-05-26): added the ``is_compaction_summary`` UNINDEXED
#     column on the ``messages`` FTS5 table. Populated by
#     :meth:`upsert_conversation` from ``conv['compact_markers']`` (the
#     synthetic ``isCompactSummary: true`` row UUIDs). Drives the
#     ``include_compactions=False`` query path that mirrors the existing
#     ``include_tool_calls`` architecture: ``_build_match_where_clause``
#     adds ``AND is_compaction_summary = 0`` so the filter applies BEFORE
#     bm25 ranking + LIMIT — same correctness contract that drove the
#     ``body_text`` column for the Tools toggle.
#
#     Migration shape: full DROP+rebuild. Adding an UNINDEXED column to
#     an existing FTS5 virtual table requires a recreate; no FAST
#     migration path exists for FTS5 schema additions. The user's first
#     post-deploy run pays the rebuild cost (~5-15 s for a typical
#     corpus, ~mins for the ~250K-row power user). Council accepted
#     this trade-off vs the alternative (scatter-time post-filter) which
#     would have caused empty result sets when top-bm25 hits cluster in
#     compaction summaries. See PLANS / Decision Records 2026-05-26.
#   * v14 (2026-05-26, same-day follow-up): added the
#     ``is_compaction_titled`` column on the ``conversations``
#     projection table (NOT the FTS5 ``messages`` table). Closes the
#     v13 title-leak bug: when a CC session starts with a compaction-
#     summary message and has no ``summary``/``custom-title``/
#     ``agent-name`` row, the title falls back to the first 100 chars
#     of the compaction-summary text (see
#     ``cc_message_transforms._extract_conversation_metadata``), and
#     the title-substring sweep would surface the conv as a title-only
#     "ran out of context" hit even with Show Compactions OFF.
#     Populated by :meth:`upsert_conversation` from the canonical
#     ``COMPACTION_TITLE_PREFIX`` in :mod:`backend.compact_prefixes`
#     (single source of truth shared with ``cowork_reader``). The
#     title-sweep helpers add ``AND is_compaction_titled = 0`` when
#     ``include_compactions=False``. Linear-scan + slow FTS index path
#     gate their Python-side title pseudo-message emission on the same
#     predicate.
#
#     Migration shape: FAST migration. The column lives on a regular
#     SQLite table (not the FTS5 virtual table), so ``ALTER TABLE
#     conversations ADD COLUMN`` is constant-time and the backfill is
#     a single UPDATE over ~hundreds of rows. Total work: ~ms on any
#     plausible corpus. No reindex pain — the v13 messages table is
#     left intact. Mirrors the v11→v12 fast-migration pattern.
#   * v15 (2026-11-19, issue #52): no schema change. The output of a local
#     slash command (``command_output`` on its marker) is now searchable
#     text, and shell and notice rows lose their tags. A full rebuild
#     indexes the text again.
#   * v16 (2026-11-24, issue #90): a ``body_code`` column holds the text of
#     the Code Mode runs (script, inner calls, returned value). ``body`` and
#     ``body_text`` leave it out, so ``include_code_mode`` and
#     ``include_tool_calls`` are two independent column choices. Full rebuild.
#   * v17 (2026-11-25, issue #96): each subagent transcript is its own
#     indexed source. Its rows use the key ``index_key(session, agent)`` in
#     ``conv_uuid``, so replace and delete work per file. The new
#     ``session_uuid`` and ``agent_id`` columns carry the locator, and the
#     scope filters (pin, bookmarks, active filter) match ``session_uuid``.
#     Full rebuild.
#   * v18 (2026-11-26, issue #90, #80 option B): ``conversations`` gets
#     ``has_code_runs`` (1 when any message of the conversation holds a
#     Code Mode run), so :meth:`SearchIndex.has_code_runs` answers "does the
#     archive hold runs?" with one EXISTS over that small table. Full
#     rebuild (v17 was never released, so users still rebuild only once).
#
# The number is in the file name (issue #46, P1-35), so a bump gives a new file.
SCHEMA_VERSION = 18

#: A build stops below this much free space: a full disk breaks every other
#: write too (new images, settings). Search then uses the linear scan.
MIN_FREE_BYTES = 200 * 1024 * 1024


def _internal_filter() -> list[str]:
    """The query clause that leaves internal runs out while the toggle is off.

    Read at query time (plan §9 H2): the drift pass that drops their rows may
    not have run yet, and the MCP server runs none.
    """
    if include_internal_runs():
        return []
    return ["conv_uuid NOT IN (SELECT conv_uuid FROM index_entries WHERE internal_kind IS NOT NULL)"]


def internal_kind_of(conv: dict[str, Any]) -> str | None:
    """The kind of an internal run (issue #46, plan U-f), else None.

    Claude Code and Cowork set ``internal_kind`` on an ``acompact-*`` or
    ``aside_question-*`` agent; a Codex compact thread has ``subagent_kind``
    ``compact``. Codex review threads are rows, not internal runs (Q3).
    """
    kind = conv.get("internal_kind")
    if isinstance(kind, str) and kind:
        return kind
    return "compact" if conv.get("subagent_kind") == "compact" else None


def index_key(session_uuid: str, agent_id: str | None) -> str:
    """The ``conv_uuid`` of an indexed source: a session, or one agent of it."""
    return f"{session_uuid}::agent::{agent_id}" if agent_id else session_uuid


# ``messages`` is the FTS5 virtual table. UNINDEXED columns store metadata
# we want to retrieve / filter on without paying the inverted-index cost.
# ``title`` and ``body`` are the only indexed columns. With FTS5's default
# ``MATCH`` semantics, an unqualified query searches both — which is what
# we want (the linear-scan path also matches both).
#
# ``indexed_files`` tracks which on-disk files we've already indexed and
# the mtime they had at indexing time. The drift-detection pass uses this
# to decide which files need re-upserting.
#
# ``schema_version`` holds a single integer row. Comparing it to
# :data:`SCHEMA_VERSION` at open time triggers a drop+rebuild on mismatch.
#
# ``conversation_summaries`` is the sidebar-metadata read-through cache
# that powers :mod:`backend.summary_cache`. Co-located in the same
# SQLite file as the FTS5 index so the watcher's drift pass can
# refresh both stores in a single walk. The cache is keyed by the
# on-disk path and stamped with both the file's mtime AND size — a
# miss on either means a re-scan. ``summary_json`` holds the orjson-
# serialized ``ConversationSummary`` payload (~1-2 KB per row). The
# companion ``conversation_summaries_meta`` table holds the source-hash
# of ``read_conversation_summary_fast`` (see ``claude_code_reader.
# LOGIC_VERSION``); a mismatch at startup wipes the cache table.
#
# ``message_rowids`` (2026-11-11) maps each ``messages`` rowid to its
# conversation. ``conv_uuid`` is an UNINDEXED FTS5 column, and FTS5 cannot
# index it, so ``DELETE FROM messages WHERE conv_uuid = ?`` read every row:
# 8.9 s for one conversation on a real index of 393,517 rows, while it held
# the write lock. With the map, a delete finds the rows through an index
# and removes them by rowid. The map is additive (no SCHEMA_VERSION bump):
# code from before it ignores the table, and
# :meth:`SearchIndex._sync_message_rowids` rebuilds it when such code has
# changed ``messages``.
MESSAGE_ROWIDS_SQL = """
CREATE TABLE IF NOT EXISTS message_rowids (
    msg_rowid INTEGER PRIMARY KEY,
    conv_uuid TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS message_rowids_conv_uuid
    ON message_rowids (conv_uuid);
"""


# ``cowork_sidecar_mtimes`` (2026-11-19) holds the mtime of each indexed
# Cowork session's sidecar (``local_<uuid>.json``: title, archive state).
# ``indexed_files.mtime`` is the mtime of ``audit.jsonl`` only, so a change
# to the sidecar alone caused no reindex. The sidecar mtime is in its own
# table, and ``indexed_files.mtime`` keeps its meaning: an older process
# that ignores this table does not see each new upsert as a change, so old
# and new processes do not reindex each other. The table is additive (no
# SCHEMA_VERSION bump). A missing sidecar has no row.
COWORK_SIDECAR_MTIMES_SQL = """
CREATE TABLE IF NOT EXISTS cowork_sidecar_mtimes (
    path TEXT PRIMARY KEY,
    sidecar_mtime REAL NOT NULL
)
"""

# ``source_projection_versions`` (N8, 2026-11-19) holds the projection
# version of each source whose reader can change its output for the same
# file (``backend.sources.codex.CODEX_PROJECTION_VERSION``). At open, a
# different stored value marks that source's ``indexed_files`` rows stale,
# so the drift pass reindexes them. Additive: no SCHEMA_VERSION bump.
SOURCE_PROJECTION_VERSIONS_SQL = """
CREATE TABLE IF NOT EXISTS source_projection_versions (
    source TEXT PRIMARY KEY,
    version INTEGER NOT NULL
)
"""

# ``index_entries`` (issue #46, P1-28a) names the file of each indexed entry
# (``conv_uuid`` key). One file can give several entries: a Cowork
# ``audit.jsonl`` gives the session's main stream and one entry per agent
# whose rows are inline. ``indexed_files`` keeps one row per file (its main
# key), so an upsert or ``delete_by_path`` finds every entry of a file here.
# ``internal_kind`` marks an internal run (Claude Code ``acompact-*`` and
# ``aside_question-*``, Codex compact threads): the query filter leaves them
# out while the internal-runs toggle is off, and a change of the toggle marks
# their files stale. An internal entry is listed even when the toggle kept its
# rows out. Additive: no SCHEMA_VERSION bump; code from before it ignores it,
# and :meth:`SearchIndex.prepare_drift` drops the entries of files that such
# code deleted.
INDEX_ENTRIES_SQL = """
CREATE TABLE IF NOT EXISTS index_entries (
    conv_uuid TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    internal_kind TEXT
);
CREATE INDEX IF NOT EXISTS index_entries_path ON index_entries (path);
"""

#: The ``source_projection_versions`` key of the internal-runs toggle that the
#: index holds now (1 on, 0 off).
_INTERNAL_TOGGLE_KEY = "include_internal_runs"

# ``peer_messages`` (issue #91) holds the keys of the messages between sessions:
# one row per sent or received message, and one row per Codex thread with its
# agent path. The viewer joins on ``msg_id`` to link the two sides: the Claude
# Code msg_id, or a Codex key ("cx|..."; "cxpath|..." for a thread). Additive:
# no SCHEMA_VERSION bump. A new CC_PEER_PROJECTION_VERSION marks the Claude
# Code files stale, so the drift pass fills the table for them.
PEER_MESSAGES_SQL = """
CREATE TABLE IF NOT EXISTS peer_messages (
    msg_id TEXT NOT NULL,
    conv_uuid TEXT NOT NULL,
    message_uuid TEXT NOT NULL,
    direction TEXT NOT NULL,
    block_id TEXT NOT NULL DEFAULT '',
    session_uuid TEXT NOT NULL,
    agent_id TEXT NOT NULL DEFAULT '',
    peer_name TEXT,
    because_uuid TEXT,
    because_text TEXT
);
CREATE INDEX IF NOT EXISTS peer_messages_msg_id ON peer_messages (msg_id);
CREATE INDEX IF NOT EXISTS peer_messages_conv_uuid ON peer_messages (conv_uuid);
"""

# Issue #93: ticket references, the PR links, and each conversation's own repo
# and project path (a bare #N resolves through them at query time). Additive:
# no SCHEMA_VERSION bump. A new tickets.TICKET_REFS_VERSION re-indexes once.
TICKET_SQL = """
CREATE TABLE IF NOT EXISTS ticket_refs (
    repo TEXT,
    number INTEGER NOT NULL,
    conv_uuid TEXT NOT NULL,
    message_uuid TEXT,
    kind TEXT NOT NULL,
    snippet TEXT NOT NULL DEFAULT '',
    system TEXT NOT NULL DEFAULT 'github',
    prefix TEXT,
    url TEXT,
    created_at TEXT,
    pos INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ticket_refs_number ON ticket_refs (number);
CREATE INDEX IF NOT EXISTS ticket_refs_conv_uuid ON ticket_refs (conv_uuid);
CREATE TABLE IF NOT EXISTS ticket_prs (
    conv_uuid TEXT NOT NULL,
    number INTEGER NOT NULL,
    repository TEXT NOT NULL,
    url TEXT NOT NULL,
    timestamp TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ticket_prs_conv_uuid ON ticket_prs (conv_uuid);
CREATE TABLE IF NOT EXISTS ticket_sessions (
    conv_uuid TEXT PRIMARY KEY,
    project_path TEXT NOT NULL,
    repo TEXT
);
-- Raised by each ticket write, in its transaction: the key of the per-process
-- cache of SearchIndex.ticket_keys (another process writes too).
CREATE TABLE IF NOT EXISTS ticket_generation (
    id INTEGER PRIMARY KEY CHECK (id = 0),
    gen INTEGER NOT NULL
);
INSERT OR IGNORE INTO ticket_generation (id, gen) VALUES (0, 0);
"""
_TICKET_TABLES = ("ticket_refs", "ticket_prs", "ticket_sessions")
# Columns added after the first ticket_refs (TICKET_REFS_VERSION 2).
_TICKET_REFS_ADDED = {
    "system": "TEXT NOT NULL DEFAULT 'github'", "prefix": "TEXT", "url": "TEXT",
    "created_at": "TEXT", "pos": "INTEGER NOT NULL DEFAULT 0",
}

SCHEMA_SQL = MESSAGE_ROWIDS_SQL + """
CREATE VIRTUAL TABLE IF NOT EXISTS messages USING fts5(
    conv_uuid UNINDEXED,
    message_uuid UNINDEXED,
    sender UNINDEXED,
    created_at UNINDEXED,
    source UNINDEXED,
    project_path UNINDEXED,
    organization_id UNINDEXED,
    conv_created_at UNINDEXED,
    conv_updated_at UNINDEXED,
    is_compaction_summary UNINDEXED,
    title,
    body,
    body_text,
    body_code,
    session_uuid UNINDEXED,
    agent_id UNINDEXED,
    tokenize = "porter unicode61 remove_diacritics 1"
);

-- v12 (2026-05-25): added ``conv_uuid`` column so :meth:`delete_by_path`
-- can resolve the conv UUID via a path lookup instead of guessing it
-- from ``file_path.stem``. The stem heuristic is correct for CC files
-- (``<uuid>.jsonl``) and Desktop files (``<uuid>.json``) but wrong for
-- Cowork (``local_<uuid>/audit.jsonl`` ⇒ stem == ``"audit"``). The
-- column is populated by :meth:`upsert_conversation` and backfilled
-- for existing CC/Desktop rows by the v11→v12 fast migration in
-- :meth:`_init_schema` (stem is the correct uuid for those rows by
-- construction). The column is NOT a foreign key — the messages /
-- conversations tables have their own conv_uuid columns; this one
-- exists solely so deletion-by-path is a lookup, not a heuristic.
CREATE TABLE IF NOT EXISTS indexed_files (
    path TEXT PRIMARY KEY,
    mtime REAL NOT NULL,
    indexed_at INTEGER NOT NULL,
    conv_uuid TEXT
);

CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_summaries (
    path TEXT PRIMARY KEY,
    mtime REAL NOT NULL,
    size INTEGER NOT NULL,
    summary_json BLOB NOT NULL,
    cached_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_summaries_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- v10 title-sweep projection. One row per conversation; ``conv_uuid`` is
-- PK so the title sweep can ``SELECT conv_uuid FROM conversations
-- WHERE title LIKE '%X%'`` against ~hundreds of rows instead of the
-- 250K-row FTS5 messages virtual table. Substring semantics (e.g.
-- "edul" inside "scheduled") are preserved because we still use LIKE;
-- the only change is the row set it scans. Maintained in the same
-- transaction as the matching messages-table writes so a crash mid-
-- upsert rolls back both or neither.
--
-- v14 (2026-05-26): added ``is_compaction_titled`` so the title-sweep
-- helpers (``title_match_snippets`` / ``title_match_uuids``) can
-- filter out conversations whose title text is the canonical
-- compaction-summary prefix when the user has Show Compactions OFF.
-- Populated in :meth:`upsert_conversation` from the canonical
-- ``COMPACTION_TITLE_PREFIX`` in :mod:`backend.compact_prefixes`.
-- INTEGER NOT NULL DEFAULT 0 so existing rows get the safe default
-- (visible) during fast migration; backfill UPDATE flips
-- compaction-titled rows to 1.
CREATE TABLE IF NOT EXISTS conversations (
    conv_uuid TEXT PRIMARY KEY,
    title TEXT,
    conv_created_at TEXT,
    conv_updated_at TEXT,
    project_path TEXT,
    source TEXT,
    organization_id TEXT,
    is_compaction_titled INTEGER NOT NULL DEFAULT 0,
    session_uuid TEXT,
    agent_id TEXT,
    agent_description TEXT,
    has_code_runs INTEGER NOT NULL DEFAULT 0
);
"""


# Match FTS5 reserved-keyword tokens that, if a user typed them
# unquoted, would be interpreted as query operators. The escape function
# below quotes EVERY token, so this is mostly defensive — but if the
# escape policy ever changes, this list documents the trap.
_FTS5_OPERATORS = {"AND", "OR", "NOT", "NEAR"}


def fts5_available() -> bool:
    """Probe whether the local sqlite3 build supports FTS5.

    macOS Homebrew Python (3.11+) and the python.org installer ship FTS5
    by default. Some Linux distros' system Python builds do not. If FTS5
    is missing, the caller MUST fall back to linear scan.
    """
    try:
        # closing(): a sqlite3 connection as a context manager only commits;
        # it does not close.
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.execute("CREATE VIRTUAL TABLE _probe USING fts5(c)")
        return True
    except sqlite3.OperationalError:
        return False


def index_path(settings: Settings) -> Path:
    """The one place that names the index file, a sibling of the data folder.

    The schema version is in the name, so two versions of Explorer never open
    the same file: each would drop the other's tables (issue #46, P1-35).
    ``backend.old_derived_files`` removes the files of the other versions.
    """
    return settings.data_dir.parent / f"search-index.v{SCHEMA_VERSION}.sqlite"


def default_index_path() -> Path:
    """Return the canonical on-disk index location."""
    return index_path(get_settings())


def translate_query(user_query: str) -> str:
    """Translate a free-form user query into an FTS5 MATCH expression.

    Modes:
      * **Phrase mode** — when the user wraps the whole query in double
        quotes (e.g. ``"foo bar baz"``), emit a single FTS5 phrase
        ``"foo bar baz"`` so MATCH requires the tokens to be adjacent
        in order. No trailing wildcard (an exact phrase shouldn't
        morph as the user types).
      * **Token mode** — unquoted whitespace-separated tokens are each
        quoted (defends FTS5 reserved keywords ``AND/OR/NOT/NEAR`` and
        punctuation) and AND'd. The LAST token gets a ``*`` prefix
        wildcard so search-as-you-type matches: typing ``"pyth"`` finds
        ``"python"``. A single-character last token does NOT get a
        wildcard — FTS5 prefix queries on single letters explode the
        result set.

    Internal ``"`` characters in tokens are doubled so FTS5's phrase
    grammar stays valid.

    Returns the empty string if the user query has no usable tokens; the
    caller treats that as "no query" and skips the SQL.
    """
    stripped = user_query.strip()
    if not stripped:
        return ""

    # Phrase mode: leading + trailing " and at least one char inside.
    if len(stripped) >= 3 and stripped[0] == '"' and stripped[-1] == '"':
        inner = stripped[1:-1].strip()
        if inner:
            clean = inner.replace('"', '""')
            return f'"{clean}"'

    tokens = stripped.split()
    if not tokens:
        return ""

    parts: list[str] = []
    last_idx = len(tokens) - 1
    for i, tok in enumerate(tokens):
        clean = tok.replace('"', '""')
        if i == last_idx and len(tok) >= 2:
            # Trailing prefix wildcard for search-as-you-type.
            parts.append(f'"{clean}" *')
        else:
            parts.append(f'"{clean}"')
    return " AND ".join(parts)


def _tracked_read(method):
    """Count a read method as in progress, so close() can wait for it.

    The read connections are per thread, but close() closes them all
    (Windows keeps the file locked while any is open). Without this
    count, close() could close a connection while another thread was
    inside a query on it (2026-10-23).
    """

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._activity:
            if self._closed:
                raise sqlite3.ProgrammingError("SearchIndex is closed")
            self._active_reads += 1
        try:
            return method(self, *args, **kwargs)
        finally:
            with self._activity:
                self._active_reads -= 1
                self._activity.notify_all()

    return wrapper


class SearchIndex:
    """A single SQLite/FTS5 file-backed inverted index.

    One instance per index file. The module-level :func:`get_search_index`
    singleton wraps this for the canonical location.

    Invalidation policy:
      * **Trigger (per file)**: :func:`update_drifted_files` /
        :func:`_drift_first_scan` compare each live file's ``os.stat``
        mtime against the value stamped in ``indexed_files``; any
        mismatch (or missing row) re-upserts the conversation in a
        single transaction. Files in ``indexed_files`` whose paths are
        gone from disk get dropped via :meth:`delete_by_path`.
        :meth:`upsert_conversation` wraps DELETE+INSERT in
        ``with self._write_conn:`` so a partial failure rolls back —
        no half-deleted conversations.
      * **Persists across restart**: yes — the FTS5 tables, the
        ``indexed_files`` mtime ledger, and the ``schema_version`` row
        all live in the SQLite file. A warm restart picks up where the
        last process left off; the lifespan task runs a drift pass to
        absorb any edits that happened while the process was down.
      * **Full rebuild**: :meth:`_init_schema` drops and recreates the
        tables on ANY of (a) ``schema_version`` row missing,
        (b) stored version ≠ :data:`SCHEMA_VERSION` (the file name holds
        the version, so this is a file opened by its path), or (c) the
        on-disk ``messages`` column set ≠ ``_EXPECTED_MESSAGES_COLS``
        (defends against the historical "version stamped but rebuild
        failed" bug). ``_schema_ok=False`` during the rebuild so
        in-flight queries fall back. The manual escape hatch
        ``claude-explorer reindex-search`` forces a rebuild without
        bumping the version.
      * **Failure mode**: builds without FTS5 return ``None`` from
        :func:`get_search_index`. ``is_ready()`` stays False until the
        first :func:`build_full_index` pass completes, and flips back
        to False during a destructive migration. In all these cases
        :func:`backend.search.search_conversations` falls back to the
        linear scan — search never goes "down". A ``sqlite3.Error``
        at query time is caught at the dispatcher layer and also
        falls back to linear scan.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

        # One read connection per thread. Each closes when its thread
        # ends, and close() closes the rest (see sqlite_read_conns).
        self._read_conns = PerThreadReadConns(self.path)

        # Single dedicated write connection guarded by a lock. WAL mode
        # ensures readers don't block on this writer.
        #
        # NOTE: we deliberately do NOT pass isolation_level=None here.
        # Python's sqlite3 default ("legacy" mode) auto-BEGINs a deferred
        # transaction before DML statements, and ``with conn:`` commits on
        # success / rolls back on exception. That's exactly the
        # crash-safety we need for upsert_conversation's DELETE+INSERT.
        # In autocommit (isolation_level=None) ``with conn:`` is a no-op
        # so a failed INSERT after a successful DELETE would leave the
        # rows GONE. A failing test in test_search_index.py
        # (test_upsert_rollback_on_executemany_failure) pins this.
        self._write_conn = sqlite3.connect(
            str(self.path),
            check_same_thread=False,
        )
        self._write_lock = threading.Lock()
        # close() support: reads in progress, and whether close() ran.
        self._activity = threading.Condition()
        self._active_reads = 0
        self._closed = False

        # Files that loaded as "nothing" (a 0-byte session, a remote task
        # without a prompt), as ``{path: (mtime, size)}``. The drift scan
        # skips them until the mtime or the size changes. Each process
        # keeps its own record, in memory: a new version of a reader then
        # reads each such file again once, and no process writes rows that
        # an older watcher process does not know. ``_unloadable_logged``
        # holds the ``(path, mtime, size)`` states already logged, so that
        # each state gives one log line.
        self._unloadable: dict[str, tuple[float, int]] = {}
        self._unloadable_logged: set[tuple[str, float, int]] = set()
        self._unloadable_lock = threading.Lock()

        # Configure WAL + sensible pragmas. Done on the write connection
        # but applies to the whole database file.
        #
        # 2026-05-24 concurrency fix: added busy_timeout=30000 (30 s).
        # search_index and summary_cache share the same SQLite database
        # file; each opens its own writer connection guarded by its own
        # threading.Lock. WAL mode lets the writers serialize at the
        # SQLite level via busy_timeout, but only IF a timeout is set —
        # the default is 0, which makes the second writer raise
        # ``database is locked`` immediately on any contention. 30 s
        # outlasts all known writers (summary_cache.upsert_many is the
        # slow path here, occasionally taking seconds during a fetch
        # backfill). Matches the value set on summary_cache._write_conn.
        enable_wal(self._write_conn)
        self._write_conn.execute("PRAGMA synchronous = NORMAL")
        self._write_conn.execute("PRAGMA busy_timeout = 30000")
        self._write_conn.execute("PRAGMA temp_store = MEMORY")

        # _is_ready toggles to True after the first full build pass
        # finishes. Queries fall back to linear scan while this is False.
        self._is_ready = False
        # Set to False during a destructive schema migration so in-flight
        # queries fall back gracefully while the rebuild runs.
        self._schema_ok = True

        # Issue #93: (ticket_generation.gen, ticket_key_sets()); see ticket_key_sets.
        self._ticket_keys_cache: tuple[int, dict[str, dict[str, list[str]]]] | None = None
        try:
            self._init_schema()
        except sqlite3.OperationalError:
            # FTS5 cannot read its tables while another process adds tables to
            # the same new file ("vtable constructor failed").
            time.sleep(0.2)
            self._init_schema()
        # Outside _init_schema, so that each of its paths gets the table.
        with self._write_lock, self._write_conn:
            self._write_conn.execute(COWORK_SIDECAR_MTIMES_SQL)
            self._write_conn.execute(SOURCE_PROJECTION_VERSIONS_SQL)
            for statement in (PEER_MESSAGES_SQL + TICKET_SQL + INDEX_ENTRIES_SQL).split(";"):
                if statement.strip():
                    self._write_conn.execute(statement)
            have = {r[1] for r in self._write_conn.execute("PRAGMA table_info(ticket_refs)")}
            for col, decl in _TICKET_REFS_ADDED.items():
                if col not in have:
                    self._write_conn.execute(f"ALTER TABLE ticket_refs ADD COLUMN {col} {decl}")
            self._mark_stale_projections(self._write_conn)

    # ----- schema ----------------------------------------------------

    # Expected user-facing columns of the ``messages`` FTS5 table for the
    # current SCHEMA_VERSION. Used at open time to detect when an on-disk
    # ``messages`` table predates the current code (column-level drift),
    # which the version-row check alone can miss — see below.
    _EXPECTED_MESSAGES_COLS = frozenset({
        "conv_uuid", "message_uuid", "sender", "created_at",
        "source", "project_path", "organization_id",
        "conv_created_at", "conv_updated_at",
        "is_compaction_summary",
        "title", "body", "body_text", "body_code",
        "session_uuid", "agent_id",
    })

    def _init_schema(self) -> None:
        """Create tables if missing; drop+rebuild if the on-disk schema
        doesn't match the current code.

        A file with none of our tables gets them all in one transaction, and
        drops nothing, so processes that open a new file at once agree.

        We trigger a drop+rebuild on ANY of:

          * the ``schema_version`` row is missing;
          * the ``schema_version`` row doesn't equal ``SCHEMA_VERSION``;
          * the existing ``messages`` table's column set doesn't match
            ``_EXPECTED_MESSAGES_COLS`` (defensive: catches the historical
            bug where a prior process stamped the version row but failed
            to actually rebuild the table, leaving the DB in a state where
            ``upsert_conversation`` raises "no column named X" forever
            because the version-row check declares the schema "current").

        On rebuild we set ``_schema_ok=False`` BEFORE the DROP so any
        concurrent query falls back to linear scan instead of seeing a
        half-rebuilt index. Once the rebuild finishes we restore the flag
        but leave ``_is_ready=False`` until :func:`build_full_index`
        completes its first pass.
        """
        with self._write_lock:
            cur = self._write_conn.cursor()

            if not cur.execute(
                "SELECT 1 FROM sqlite_master WHERE name IN ('messages', 'indexed_files', "
                "'schema_version', 'conversations', 'message_rowids', 'index_entries')"
            ).fetchone():
                cur.executescript(
                    f"BEGIN IMMEDIATE;\n{SCHEMA_SQL}\n"
                    f"INSERT INTO schema_version (version) SELECT {SCHEMA_VERSION} "
                    "WHERE NOT EXISTS (SELECT 1 FROM schema_version);\nCOMMIT;"
                )
                return

            # Inspect what's actually on disk BEFORE running CREATE IF NOT
            # EXISTS — otherwise we'd lose the ability to distinguish a
            # genuinely fresh DB from a stale-tables-without-version-row
            # case. ``PRAGMA table_info`` works on FTS5 virtual tables and
            # returns the user-defined column list.
            existing_cols = {
                r[1] for r in cur.execute("PRAGMA table_info(messages)").fetchall()
            }

            # ``schema_version`` may not exist yet on a fresh file; guard
            # the SELECT with a table-existence check.
            sv_exists = cur.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_version'"
            ).fetchone() is not None
            row = (
                cur.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
                if sv_exists else None
            )

            cols_ok = (not existing_cols) or existing_cols == self._EXPECTED_MESSAGES_COLS
            version_ok = row is not None and row[0] == SCHEMA_VERSION

            # v14 self-repair (2026-05-26): trust schema_version ONLY when
            # the conversations projection also has the v14 column set.
            # Observed live: uvicorn --reload race with the supervised
            # watcher stamped schema_version=14 against a v13-shaped
            # conversations table (no is_compaction_titled column). Pre-
            # v14, the early-return below skipped the ALTER → every
            # subsequent upsert crashed on INSERT into the missing
            # column. We re-add the column + backfill here when the
            # state is detected.
            conv_table_exists = cur.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='table' AND name='conversations'"
            ).fetchone() is not None
            conv_cols_ok = True
            if version_ok and conv_table_exists:
                conv_cols = {
                    r[1] for r in cur.execute(
                        "PRAGMA table_info(conversations)"
                    ).fetchall()
                }
                conv_cols_ok = "is_compaction_titled" in conv_cols
                if not conv_cols_ok:
                    logger.warning(
                        "search_index: v14 self-repair — schema_version=14 "
                        "but conversations.is_compaction_titled missing; "
                        "adding column + backfilling (silent prior failure "
                        "recovery)"
                    )
                    cur.execute(
                        "ALTER TABLE conversations "
                        "ADD COLUMN is_compaction_titled "
                        "INTEGER NOT NULL DEFAULT 0"
                    )
                    cur.execute(
                        "UPDATE conversations "
                        "SET is_compaction_titled = 1 "
                        "WHERE ltrim(title) LIKE ? || '%'",
                        (COMPACTION_TITLE_PREFIX,),
                    )
                    self._write_conn.commit()
                    conv_cols_ok = True
                # v17 (issue #96): the same race can leave the agent columns
                # out. A row from before them is a session: its own session.
                missing = [c for c in ("session_uuid", "agent_id", "agent_description")
                           if c not in conv_cols]
                for col in missing:
                    cur.execute(f"ALTER TABLE conversations ADD COLUMN {col} TEXT")
                if missing:
                    cur.execute(
                        "UPDATE conversations SET session_uuid = conv_uuid "
                        "WHERE session_uuid IS NULL"
                    )
                    self._write_conn.commit()
                # v18 (#80 option B): the same race can leave has_code_runs
                # out. Add it and fill it from ``messages`` in one pass.
                if "has_code_runs" not in conv_cols:
                    cur.execute(
                        "ALTER TABLE conversations ADD COLUMN has_code_runs INTEGER NOT NULL DEFAULT 0"
                    )
                    cur.execute(
                        "UPDATE conversations SET has_code_runs = 1 WHERE conv_uuid IN "
                        "(SELECT DISTINCT conv_uuid FROM messages WHERE body_code <> '')"
                    )
                    self._write_conn.commit()

            if cols_ok and version_ok and conv_cols_ok:
                # On-disk schema matches; ensure all tables exist (no-op if
                # already there) and we're done.
                cur.executescript(SCHEMA_SQL)
                self._sync_message_rowids(self._write_conn)
                # v10 conditional backfill (2026-05-23): a CHEAP count
                # check guards against the race that surfaced in dev
                # when SCHEMA_VERSION was bumped from 9 to 10 while a
                # backend with the OLD code was still running. The OLD
                # code wrote to ``messages`` only, leaving rows in
                # ``messages`` that the v9→v10 migration (which fired
                # in a different process) had already snapshotted. The
                # next open finds version_ok=True so the migration
                # shim skips — without this backfill the orphaned
                # messages would never get projection rows and the
                # title sweep would silently miss them.
                #
                # The count check (~2 fast aggregate queries) runs on
                # every open. The corrective backfill INSERT only
                # fires when counts disagree — the steady-state cost
                # is ~ms, NOT the ~5 s full GROUP BY scan.
                conv_count = cur.execute(
                    "SELECT COUNT(*) FROM conversations"
                ).fetchone()[0]
                # 2026-11-11: count from the rowid map. On ``messages``
                # this was a full FTS5 scan on every open (about 9 s on
                # 393,517 rows), not the "~ms" that the note above says.
                msg_conv_count = cur.execute(
                    "SELECT COUNT(DISTINCT conv_uuid) FROM message_rowids "
                    "WHERE conv_uuid != ''"
                ).fetchone()[0]
                if conv_count < msg_conv_count:
                    logger.info(
                        "search_index: conversations projection drift "
                        "(projection=%d, messages distinct=%d); "
                        "backfilling",
                        conv_count, msg_conv_count,
                    )
                    # v14 (2026-05-26): populate ``is_compaction_titled``
                    # from the title text via SQL ``ltrim()`` + ``LIKE``
                    # so the backfilled rows respect the Show Compactions
                    # filter immediately. Predicate is anchored after
                    # leading whitespace (matches the Python
                    # ``is_compaction_prefix_text`` helper). Using SQL
                    # CASE here avoids a Python round-trip per row.
                    cur.execute(
                        "INSERT OR IGNORE INTO conversations "
                        "(conv_uuid, title, conv_created_at, "
                        " conv_updated_at, project_path, source, "
                        " organization_id, is_compaction_titled, "
                        " session_uuid, agent_id) "
                        "SELECT conv_uuid, title, conv_created_at, "
                        "       conv_updated_at, project_path, source, "
                        "       organization_id, "
                        "       CASE WHEN ltrim(title) LIKE ? || '%' "
                        "            THEN 1 ELSE 0 END, "
                        "       session_uuid, agent_id "
                        "FROM messages WHERE conv_uuid != '' "
                        "GROUP BY conv_uuid",
                        (COMPACTION_TITLE_PREFIX,),
                    )
                self._forget_remote_cowork_without_workspace(cur)
                self._forget_cc_files_under_another_uuid(self._write_conn)
                self._write_conn.commit()
                return

            # v9 → v10 fast migration (2026-05-23): add the
            # ``conversations`` projection without dropping the
            # (potentially 2.5 GB) messages table. The user's real
            # corpus would otherwise re-walk every JSONL — ~30 min on
            # ~1,200 files. The targeted INSERT INTO conversations
            # SELECT ... FROM messages GROUP BY conv_uuid takes one
            # cold scan (~6 s) and is then done.
            #
            # Gating condition: v9 stamped, messages cols already match
            # current code (no body-schema drift), so the only delta is
            # the missing projection table.
            on_disk_version = row[0] if row is not None else None
            if (
                on_disk_version == 9
                and SCHEMA_VERSION == 10
                and existing_cols == self._EXPECTED_MESSAGES_COLS
            ):
                logger.info(
                    "search_index: fast-migrating v9 → v10 "
                    "(populating conversations projection from messages)"
                )
                self._schema_ok = False
                try:
                    cur.executescript(SCHEMA_SQL)
                    # Populate the projection from existing messages.
                    # GROUP BY collapses the per-message rows to one
                    # row per conv; conv_uuid='' rows (none should
                    # exist, but be defensive) are excluded so the
                    # PK doesn't collide.
                    cur.execute(
                        "INSERT OR IGNORE INTO conversations "
                        "(conv_uuid, title, conv_created_at, "
                        " conv_updated_at, project_path, source, "
                        " organization_id) "
                        "SELECT conv_uuid, title, conv_created_at, "
                        "       conv_updated_at, project_path, source, "
                        "       organization_id "
                        "FROM messages WHERE conv_uuid != '' "
                        "GROUP BY conv_uuid"
                    )
                    cur.execute("DELETE FROM schema_version")
                    cur.execute(
                        "INSERT INTO schema_version (version) VALUES (?)",
                        (SCHEMA_VERSION,),
                    )
                    self._write_conn.commit()
                finally:
                    self._schema_ok = True
                return

            # v11 → v12 fast migration (2026-05-25): two coupled changes.
            #
            # (a) Add ``conv_uuid`` to ``indexed_files`` and backfill from
            #     ``path.stem`` for existing rows. Pre-v12 the only
            #     ``delete_by_path`` strategy was to guess the conv_uuid
            #     from the file stem — correct for CC (``<uuid>.jsonl``)
            #     and Desktop (``<uuid>.json``) but wrong for Cowork
            #     (``local_<uuid>/audit.jsonl`` ⇒ stem == ``"audit"``).
            #     The column makes the deletion a SQL lookup.
            #
            # (b) Purge orphan Cowork state. The 2026-05-25 bug surfaced
            #     a live index with cowork paths in ``indexed_files``
            #     and ZERO matching ``messages`` rows. The transactional
            #     write paths make that state impossible under normal
            #     operation, so the migration deterministically purges
            #     all CLAUDE_COWORK rows + all ``audit.jsonl`` indexed
            #     paths and lets the next drift pass re-upsert from
            #     scratch.
            #
            # Gating condition: v11 stamped + messages cols match
            # current code (no body-schema drift). If either fails we
            # fall through to the full DROP+rebuild below — safer than
            # half-migrating.
            if (
                on_disk_version == 11
                and SCHEMA_VERSION == 12
                and existing_cols == self._EXPECTED_MESSAGES_COLS
            ):
                logger.info(
                    "search_index: fast-migrating v11 → v12 "
                    "(adding conv_uuid to indexed_files + purging orphan "
                    "Cowork rows)"
                )
                self._schema_ok = False
                try:
                    # Step 1: add the new column. ALTER TABLE ADD COLUMN
                    # is constant-time in SQLite (no row rewrite); the
                    # default is NULL for existing rows.
                    #
                    # Use PRAGMA table_info to check whether the column
                    # already exists (a partial prior migration could
                    # have added the column but failed to bump
                    # schema_version; idempotency preserves the recovery
                    # path).
                    existing_idx_cols = {
                        r[1] for r in cur.execute(
                            "PRAGMA table_info(indexed_files)"
                        ).fetchall()
                    }
                    if "conv_uuid" not in existing_idx_cols:
                        cur.execute(
                            "ALTER TABLE indexed_files ADD COLUMN conv_uuid TEXT"
                        )

                    # Step 2: backfill conv_uuid for existing rows. For
                    # ALL pre-v12 rows the stem heuristic was correct
                    # (Cowork rows weren't reachable via delete_by_path
                    # in the broken state anyway — that was the bug).
                    # Use Python-side stem extraction because SQLite has
                    # no portable path-stem function.
                    rows_to_backfill = cur.execute(
                        "SELECT path FROM indexed_files WHERE conv_uuid IS NULL"
                    ).fetchall()
                    backfill: list[tuple[str, str]] = []
                    for (path_str,) in rows_to_backfill:
                        p = Path(path_str)
                        # For Cowork: stem is "audit" — we're purging
                        # those rows below so the backfill value is
                        # irrelevant. For CC/Desktop: stem == uuid.
                        backfill.append((p.stem, path_str))
                    if backfill:
                        cur.executemany(
                            "UPDATE indexed_files SET conv_uuid = ? WHERE path = ?",
                            backfill,
                        )

                    # Step 3: purge orphan Cowork state. The audit.jsonl
                    # filename is a hard discriminator — no other code
                    # path writes a file with that exact name to the
                    # index. The DELETE FROM messages drops any rows
                    # that DID make it into the FTS5 table (handles the
                    # case where the live state has both indexed_files
                    # AND messages cowork rows; the bug report had only
                    # the former, but the migration is safe either way).
                    cur.execute(
                        "DELETE FROM messages WHERE source = 'CLAUDE_COWORK'"
                    )
                    cur.execute(
                        "DELETE FROM conversations WHERE source = 'CLAUDE_COWORK'"
                    )
                    cur.execute(
                        "DELETE FROM indexed_files WHERE path LIKE '%audit.jsonl'"
                    )

                    cur.execute("DELETE FROM schema_version")
                    cur.execute(
                        "INSERT INTO schema_version (version) VALUES (?)",
                        (SCHEMA_VERSION,),
                    )
                    self._write_conn.commit()
                finally:
                    self._schema_ok = True
                return

            # The v13 → v14 fast migration (2026-05-26) ran only while
            # SCHEMA_VERSION was 14. v15 needs a full rebuild, so it is gone.

            logger.info(
                "search_index: rebuilding (version on-disk=%s code=%s; messages cols match=%s)",
                on_disk_version, SCHEMA_VERSION, existing_cols == self._EXPECTED_MESSAGES_COLS,
            )
            self._schema_ok = False
            try:
                cur.execute("DROP TABLE IF EXISTS messages")
                cur.execute("DROP TABLE IF EXISTS indexed_files")
                cur.execute("DROP TABLE IF EXISTS schema_version")
                # v10: also drop the projection so the rebuild starts
                # clean — every upsert will repopulate it row-by-row.
                cur.execute("DROP TABLE IF EXISTS conversations")
                cur.execute("DROP TABLE IF EXISTS message_rowids")
                cur.execute("DROP TABLE IF EXISTS index_entries")
                cur.executescript(SCHEMA_SQL)
                cur.execute(
                    "INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,)
                )
                self._write_conn.commit()
            finally:
                self._schema_ok = True

    @staticmethod
    def _mark_stale_projections(cur: sqlite3.Connection) -> None:
        """Mark a source's files stale when its projection version changed.

        The sources: Codex (``CODEX_PROJECTION_VERSION``), Antigravity
        (``ANTIGRAVITY_PROJECTION_VERSION``, issue #170), and Claude Code
        (``backend.cc_peer_messages.CC_PEER_PROJECTION_VERSION``, issue #91).

        An mtime of -1 never equals a file's mtime, so the next drift pass
        upserts each file again; the upsert replaces the old rows. Search
        keeps the old rows until then.
        """
        from . import cc_peer_messages, tickets

        # The module attributes: a test patches them.
        from .sources import antigravity, codex

        for source, version in (
            (codex.DESCRIPTOR.id, codex.CODEX_PROJECTION_VERSION),
            (antigravity.DESCRIPTOR.id, antigravity.ANTIGRAVITY_PROJECTION_VERSION),
            ("CLAUDE_CODE", cc_peer_messages.CC_PEER_PROJECTION_VERSION),
        ):
            SearchIndex._mark_stale_source(cur, source, version)
        # Issue #46 P1-28a, once: Cowork agents get their own entries, and Codex
        # compact threads get their internal-run mark.
        SearchIndex._mark_stale_source(cur, "CLAUDE_COWORK", 1, key="cowork_agent_entries")
        SearchIndex._mark_stale_source(cur, codex.DESCRIPTOR.id, 1, key="codex_internal_runs")
        # Issue #93: every source, under its own key. A changed "ticket_keys" re-indexes too.
        SearchIndex._mark_stale_source(
            cur, None, tickets.keys_version(get_settings().ticket_keys), key="tickets"
        )

    @staticmethod
    def _mark_stale_source(
        cur: sqlite3.Connection, source: str | None, version: int, key: str | None = None
    ) -> None:
        """``source`` None marks every file; ``key`` (default: the source) names the version row."""
        key = key or source
        row = cur.execute(
            "SELECT version FROM source_projection_versions WHERE source = ?", (key,)
        ).fetchone()
        if row is not None and row[0] == version:
            return
        if source is None:
            stale = cur.execute("UPDATE indexed_files SET mtime = -1").rowcount
        else:
            stale = cur.execute(
                "UPDATE indexed_files SET mtime = -1 WHERE conv_uuid IN ("
                "  SELECT conv_uuid FROM conversations WHERE source = ?)",
                (source,),
            ).rowcount
        cur.execute(
            "INSERT OR REPLACE INTO source_projection_versions (source, version) VALUES (?, ?)",
            (key, version),
        )
        if stale:
            logger.info(
                "search_index: re-indexing %d %s file(s) for projection version %d",
                stale, source, version,
            )

    @staticmethod
    def _forget_remote_cowork_without_workspace(cur: sqlite3.Cursor) -> None:
        """Make the next drift pass re-read remote Cowork tasks that the
        index holds without a workspace.

        Before 2026-10-21 the reader gave every Cowork session an empty
        ``organization_id``. Remote tasks now carry their workspace, but
        their audit files do not change, so the drift pass alone never
        re-reads them, and a workspace filter in the Search Pane misses
        them. Dropping their ``indexed_files`` rows makes the drift pass
        upsert them again. The old rows stay searchable until then.

        Local Cowork sessions have no workspace by design and stay as they
        are. In the steady state this is one query that matches no rows.
        """
        cur.execute(
            "DELETE FROM indexed_files "
            "WHERE path LIKE ? AND conv_uuid IN ("
            "  SELECT conv_uuid FROM conversations "
            "  WHERE source = 'CLAUDE_COWORK' "
            "    AND COALESCE(organization_id, '') = '')",
            (f"%{REMOTE_COWORK_DIRNAME}%{REMOTE_SESSION_PREFIX}%",),
        )
        if cur.rowcount:
            logger.info(
                "search_index: re-indexing %d remote Cowork task(s) to add "
                "their workspace",
                cur.rowcount,
            )

    @staticmethod
    def _forget_cc_files_under_another_uuid(cur: sqlite3.Connection) -> None:
        """Re-index Claude Code files that the index holds under another uuid.

        Before 2026-10-21 a Claude Code conversation took its uuid from the
        first user row's ``sessionId``. A continued session's file starts
        with rows copied from the session that it continues, so the index
        stored it under that older session's uuid, and its search hits
        opened the wrong file. The uuid is now the file name
        (``cc_message_transforms.cc_session_uuid``), but the files do not
        change, so the drift pass alone never re-reads them.

        For each affected uuid, drop its rows and the ``indexed_files`` rows
        of every file stored under it, so the drift pass indexes each file
        again under its own uuid. In the steady state this is one read of
        the Claude Code rows, and nothing matches.
        """
        rows = cur.execute(
            "SELECT f.path, f.conv_uuid FROM indexed_files f "
            "JOIN conversations c ON c.conv_uuid = f.conv_uuid "
            # An agent source's key is not its file name (issue #96).
            "WHERE c.source = 'CLAUDE_CODE' AND COALESCE(c.agent_id, '') = ''"
        ).fetchall()
        stale = sorted({conv for path, conv in rows if Path(path).stem != conv})
        if not stale:
            return
        for conv_uuid in stale:
            SearchIndex._delete_messages_of(cur, conv_uuid)
            cur.execute("DELETE FROM conversations WHERE conv_uuid = ?", (conv_uuid,))
            cur.execute("DELETE FROM indexed_files WHERE conv_uuid = ?", (conv_uuid,))
        logger.info(
            "search_index: re-indexing the Claude Code files of %d "
            "conversation(s) that were stored under another session's uuid",
            len(stale),
        )

    # ----- the rowid map of messages ---------------------------------

    @staticmethod
    def _sync_message_rowids(conn: sqlite3.Connection) -> None:
        """Make ``message_rowids`` map every ``messages`` row, and only those.

        Call it in the write transaction, before a write that uses the map.
        The check compares the row count and the highest rowid of the map
        with those of ``messages_docsize`` (FTS5 keeps one row there for
        each document). These lookups do not scan ``messages``.

        They differ only when code from before the map changed ``messages``.
        Such code still runs until the user restarts it: an old ``serve``,
        an MCP server. Then the map is rebuilt from ``messages``: one full
        scan, about 9 s on 393,517 rows. The first open after the upgrade
        does the same, once.

        An old-code upsert that keeps the same row count and the same
        highest rowid re-inserts the same conversation at the same rowids,
        so the map stays right in that case too.
        """
        for statement in MESSAGE_ROWIDS_SQL.split(";"):
            if statement.strip():
                conn.execute(statement)
        mapped = conn.execute("SELECT count(*) FROM message_rowids").fetchone()[0]
        rows = conn.execute("SELECT count(*) FROM messages_docsize").fetchone()[0]
        if mapped == rows:
            top_mapped = conn.execute("SELECT max(msg_rowid) FROM message_rowids").fetchone()[0]
            top_row = conn.execute("SELECT max(id) FROM messages_docsize").fetchone()[0]
            if top_mapped == top_row:
                return
        logger.info(
            "search_index: rebuilding the rowid map of messages "
            "(%d rows mapped, %d rows indexed)",
            mapped, rows,
        )
        conn.execute("DELETE FROM message_rowids")
        conn.execute(
            "INSERT INTO message_rowids (msg_rowid, conv_uuid) "
            "SELECT rowid, conv_uuid FROM messages"
        )

    @staticmethod
    def _delete_messages_of(conn: sqlite3.Connection, conv_uuid: str) -> None:
        """Delete the ``messages`` rows of one conversation by rowid.

        The map gives the rowids through its index. ``AND conv_uuid = ?``
        keeps a stale map entry from deleting another conversation's row.
        """
        rowids = conn.execute(
            "SELECT msg_rowid FROM message_rowids WHERE conv_uuid = ?",
            (conv_uuid,),
        ).fetchall()
        for (rowid,) in rowids:
            conn.execute(
                "DELETE FROM messages WHERE rowid = ? AND conv_uuid = ?",
                (rowid, conv_uuid),
            )
        conn.execute("DELETE FROM message_rowids WHERE conv_uuid = ?", (conv_uuid,))

    # ----- read connections ------------------------------------------

    def _get_read_conn(self) -> sqlite3.Connection:
        """Get the per-thread read connection, creating it on first call.

        The connection closes when the thread ends.
        """
        return self._read_conns.get()

    # ----- archive facts ---------------------------------------------

    def peer_rows(self, conv_uuid: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Issue #91: the peer rows of one conversation, and the rows of the other
        conversations that share a ``msg_id`` with them (with their title).

        A row whose conversation is gone from ``conversations`` is left out.
        """
        conn = self._get_read_conn()

        def dicts(cur: sqlite3.Cursor) -> list[dict[str, Any]]:
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r, strict=True)) for r in cur]

        own = dicts(conn.execute("SELECT * FROM peer_messages WHERE conv_uuid = ?", (conv_uuid,)))
        keys = sorted({r["msg_id"] for r in own} | {
            f"cxpath|{r['peer_name']}" for r in own if r["msg_id"].startswith("cx|") and r["peer_name"]
        })
        others: list[dict[str, Any]] = []
        for i in range(0, len(keys), 500):
            chunk = keys[i:i + 500]
            others += dicts(conn.execute(
                "SELECT p.*, c.title AS title FROM peer_messages p "
                "JOIN conversations c ON c.conv_uuid = p.conv_uuid "
                f"WHERE p.conv_uuid != ? AND p.msg_id IN ({','.join('?' * len(chunk))})",
                (conv_uuid, *chunk),
            ))
        return own, others

    def peer_graph_rows(self) -> list[dict[str, Any]]:
        """Issue #91 (Messages tab): every ``peer_messages`` row, with the title of
        its conversation. A row whose conversation is gone is left out."""
        cur = self._get_read_conn().execute(
            "SELECT p.msg_id, p.conv_uuid, p.message_uuid, p.direction, p.block_id, p.session_uuid, "
            "p.agent_id, p.peer_name, c.title AS title FROM peer_messages p "
            "JOIN conversations c ON c.conv_uuid = p.conv_uuid"
        )
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r, strict=True)) for r in cur]

    def message_facts(self, wanted: dict[str, set[str]]) -> dict[tuple[str, str], tuple[str, str]]:
        """``{(conv_uuid, message_uuid): (created_at, text)}`` for the given messages.

        Finds the rows of a conversation through ``message_rowids``, never by a
        scan of the UNINDEXED ``conv_uuid`` column. The text is ``body_text``,
        else ``body`` (a Codex agent message is a tool call).
        """
        conn = self._get_read_conn()
        out: dict[tuple[str, str], tuple[str, str]] = {}
        for conv, uuids in wanted.items():
            ids = sorted(u for u in uuids if u)
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                for mu, created, text, body in conn.execute(
                    "SELECT message_uuid, created_at, body_text, body FROM messages WHERE rowid IN "
                    "(SELECT msg_rowid FROM message_rowids WHERE conv_uuid = ?) "
                    f"AND message_uuid IN ({','.join('?' * len(chunk))})",
                    (conv, *chunk),
                ):
                    out[(conv, mu)] = (created or "", text or body or "")
        return out

    def idle_notice_messages(self) -> list[tuple[str, str]]:
        """``(conv_uuid, message_uuid)`` of each Claude Code idle notice (one FTS5 MATCH)."""
        rows = self._get_read_conn().execute(
            "SELECT conv_uuid, message_uuid, body_text FROM messages WHERE messages MATCH ?",
            ('body_text : "cross session idle notice"',),
        )
        return [(c, m) for c, m, t in rows if (t or "").lstrip().startswith("[Cross-session idle notice]")]

    def _ticket_repos(self, conn: sqlite3.Connection) -> dict[str, str | None]:
        from .tickets import resolve_repos

        return resolve_repos({c: (p, r) for c, p, r in conn.execute(
            "SELECT conv_uuid, project_path, repo FROM ticket_sessions")})

    def ticket_keys(self) -> dict[str, list[str]]:
        """Issue #93: conv_uuid -> its ticket keys (sorted, unique); a bare #N resolved
        (``tickets.row_key``)."""
        return self.ticket_key_sets()["tickets"]

    def ticket_key_sets(self) -> dict[str, dict[str, list[str]]]:
        """Issue #93: three maps conv_uuid -> sorted unique keys:

        * "tickets": every key (the filter target);
        * "named_keys": the keys of title, message, and branch references;
        * "pr_keys": the keys of the session's valid GitHub pr-link records.

        The list calls it on each request: 131 ms on 400k messages and 50k refs,
        so the result is cached until ``ticket_generation`` changes.
        """
        conn = self._get_read_conn()
        row = conn.execute("SELECT gen FROM ticket_generation WHERE id = 0").fetchone()
        gen = row[0] if row else None
        cached = self._ticket_keys_cache
        if gen is not None and cached is not None and cached[0] == gen:
            sets = cached[1]
        else:
            sets = self._read_ticket_key_sets(conn)
            self._ticket_keys_cache = (gen, sets) if gen is not None else None
        return {name: {c: list(k) for c, k in m.items()} for name, m in sets.items()}

    def _read_ticket_key_sets(self, conn: sqlite3.Connection) -> dict[str, dict[str, list[str]]]:
        from .tickets import row_key, ticket_key

        repos = self._ticket_repos(conn)
        every: dict[str, set[str]] = {}
        named: dict[str, set[str]] = {}
        for conv, system, repo, prefix, number, kind in conn.execute(
            "SELECT DISTINCT conv_uuid, system, repo, prefix, number, kind FROM ticket_refs"
        ):
            key = row_key(system, repo, prefix, number, kind, repos.get(conv))
            if key is not None:
                every.setdefault(conv, set()).add(key)
                if kind != "pr_link":
                    named.setdefault(conv, set()).add(key)
        prs: dict[str, set[str]] = {}
        # ticket_prs holds only valid GitHub PR URLs (tickets.pr_rows).
        for conv, repository, number in conn.execute(
            "SELECT DISTINCT conv_uuid, repository, number FROM ticket_prs"
        ):
            prs.setdefault(conv, set()).add(ticket_key(repository, number))

        def done(m: dict[str, set[str]]) -> dict[str, list[str]]:
            return {c: sorted(keys) for c, keys in m.items()}

        return {"tickets": done(every), "named_keys": done(named), "pr_keys": done(prs)}

    def ticket_prefixes_seen(self) -> set[str]:
        """The Linear and Jira prefixes that a URL in the archive names."""
        return {r[0] for r in self._get_read_conn().execute(
            "SELECT DISTINCT prefix FROM ticket_refs WHERE system != 'github' AND url IS NOT NULL")}

    def ticket_rows(self, scope: str | None, number: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Issue #93: the ref rows of one ticket, and every PR row of the conversations
        that refer to it. ``scope`` as in ``tickets.ticket_key``: "owner/repo", None
        (the unknown-repo ticket), or a Linear or Jira prefix."""
        from .tickets import row_key, ticket_key

        conn = self._get_read_conn()
        repos = self._ticket_repos(conn)
        want = ticket_key(scope, number)
        cur = conn.execute(
            "SELECT conv_uuid, system, repo, prefix, kind, message_uuid, snippet, url, created_at, pos "
            "FROM ticket_refs "
            "WHERE number = ? ORDER BY rowid",
            (number,),
        )
        refs = [
            {"conv_uuid": c, "system": sy, "message_uuid": m, "kind": k, "snippet": s, "url": u,
             "created_at": t, "pos": pos}
            for c, sy, r, p, k, m, s, u, t, pos in cur
            if row_key(sy, r, p, number, k, repos.get(c)) == want
        ]
        convs = sorted({r["conv_uuid"] for r in refs})
        prs: list[dict[str, Any]] = []
        for i in range(0, len(convs), 500):
            chunk = convs[i:i + 500]
            prs += [
                {"conv_uuid": c, "number": n, "repository": rp, "url": u, "timestamp": t}
                for c, n, rp, u, t in conn.execute(
                    "SELECT conv_uuid, number, repository, url, timestamp FROM ticket_prs "
                    f"WHERE conv_uuid IN ({','.join('?' * len(chunk))})",
                    chunk,
                )
            ]
        return refs, prs

    def has_code_runs(self) -> bool:
        """True when any indexed conversation holds a Code Mode run (#80 option B).

        One EXISTS over the small ``conversations`` table, not a scan of
        ``messages``.
        """
        row = self._get_read_conn().execute(
            "SELECT EXISTS(SELECT 1 FROM conversations WHERE has_code_runs = 1)"
        ).fetchone()
        return bool(row and row[0])

    # ----- readiness flags -------------------------------------------

    def is_ready(self) -> bool:
        """True when the index has been fully built at least once and the
        schema is intact. False during initial build or schema migration."""
        return self._is_ready and self._schema_ok

    def mark_ready(self) -> None:
        """Mark the index as queryable. Called by build_full_index after
        the first complete walk."""
        self._is_ready = True

    # ----- writers ---------------------------------------------------

    def upsert_conversation(
        self,
        conv: dict[str, Any],
        file_path: Path,
        mtime: float,
        sidecar_mtime: float | None = None,
        include_internal: bool | None = None,
        *,
        skip_if_current: bool = False,
    ) -> int:
        """Insert all messages for one file; replace any existing rows.

        ``skip_if_current``: write nothing when the file's rows already have
        this ``mtime`` and ``sidecar_mtime``. Another process wrote them after
        this one's drift scan (the server and the watcher both build a new index).

        ``sidecar_mtime`` is the mtime of a Cowork session's sidecar, or
        ``None`` when it has no sidecar (and for the other sources).

        The file gives ``conv`` and each entry in ``conv["extra_index_entries"]``
        (issue #46: a Cowork ``audit.jsonl`` and its inline agents). The rows
        of every entry that the file gave before are replaced, so an entry that
        left the file leaves the index. An internal run (``internal_kind``)
        gets rows only while the internal-runs toggle is on;
        ``include_internal`` None reads it.

        Wrapped in a single transaction so a crash mid-upsert leaves either
        the OLD state (rolled back) or the NEW state — never a half-deleted
        conversation. Returns the count of message rows written.
        """
        if not conv.get("uuid", ""):
            return 0
        if include_internal is None:
            include_internal = include_internal_runs()
        entries: list[dict[str, Any]] = []
        for c in [conv, *(conv.get("extra_index_entries") or [])]:
            entry = self._entry_rows(c)
            if entry is not None and all(e["key"] != entry["key"] for e in entries):
                entries.append(entry)
        path = str(file_path)
        written = 0
        # The connection context auto-COMMITs or ROLLBACKs. BEGIN IMMEDIATE
        # takes the write lock first, so no other process changes
        # ``messages`` between the map check and the writes.
        with self._write_lock, self._write_conn:
            self._write_conn.execute("BEGIN IMMEDIATE")
            if skip_if_current and self._write_conn.execute(
                "SELECT f.mtime, s.sidecar_mtime FROM indexed_files f "
                "LEFT JOIN cowork_sidecar_mtimes s ON s.path = f.path WHERE f.path = ?",
                (path,),
            ).fetchone() == (float(mtime), sidecar_mtime):
                return 0
            self._sync_message_rowids(self._write_conn)
            for key in self._keys_of_path(self._write_conn, path) | {e["key"] for e in entries}:
                self._delete_entry(self._write_conn, key)
            for entry in entries:
                self._write_conn.execute(
                    "INSERT INTO index_entries (conv_uuid, path, internal_kind) VALUES (?, ?, ?)",
                    (entry["key"], path, entry["internal_kind"]),
                )
                if entry["internal_kind"] and not include_internal:
                    continue
                self._write_entry(entry)
                written += len(entry["rows"])
            # v12 (2026-05-25): also persist the conv_uuid so
            # delete_by_path can resolve it via a SQL lookup
            # instead of the stem heuristic that silently failed
            # for Cowork (``local_<uuid>/audit.jsonl`` ⇒ stem ==
            # "audit", DELETE no-op). The main entry's key: code from
            # before ``index_entries`` deletes the file by it.
            self._write_conn.execute(
                "INSERT OR REPLACE INTO indexed_files "
                "(path, mtime, indexed_at, conv_uuid) "
                "VALUES (?, ?, ?, ?)",
                (path, float(mtime), int(time.time()), entries[0]["key"]),
            )
            self._set_sidecar_mtime(file_path, sidecar_mtime)

        return written

    def _entry_rows(self, conv: dict[str, Any]) -> dict[str, Any] | None:
        """The rows of one index entry, built outside the write lock; None without a uuid."""
        session_uuid = conv.get("uuid", "")
        if not session_uuid:
            return None
        # Issue #96: an agent transcript is its own source under its own key.
        agent_id = conv.get("agent_id") or ""
        agent_description = conv.get("agent_description") or ""
        conv_uuid = index_key(session_uuid, agent_id)

        # Agents give no title hits (contract item 5); a result shows the
        # session's title, read at query time.
        title = "" if agent_id else (conv.get("name", "") or "")
        source = conv.get("source", "CLAUDE_AI") or "CLAUDE_AI"
        project_path = conv.get("project_path") or ""
        # 2026-05-14 (v5): workspace gate. Empty string ("") for legacy
        # untagged Desktop blobs and for all Claude Code conversations
        # (CC has no workspace concept). The query path treats empty as
        # "no workspace" — only an exact UUID match counts.
        organization_id = conv.get("organization_id") or ""
        # 2026-05-16 (v6): conv-level timestamps so the FTS5 fast path
        # can build SearchResult objects without re-walking the corpus.
        # Stored as ISO 8601 strings (same format as per-message
        # created_at) so the SQL doesn't have to parse/coerce.
        conv_created_at = conv.get("created_at", "") or ""
        conv_updated_at = conv.get("updated_at", "") or ""

        # v13 (2026-05-26): build the set of UUIDs that are compaction-
        # summary rows (the synthetic ``isCompactSummary: true`` messages
        # backend.cc_image_markers.extract_compact_markers emits). Read
        # from ``conv['compact_markers']`` — the post-parse projection
        # the exporters also consume (backend/exporters/_shared.py:
        # _is_compact_summary_message). Same source of truth → no drift.
        # Empty for the common case (Desktop convs, CC sessions without
        # compactions); cheap dict.get + comprehension.
        compaction_uuids: set[str] = {
            m.get("message_uuid", "")
            for m in (conv.get("compact_markers") or [])
            if isinstance(m, dict) and m.get("message_uuid")
        }

        peer_rows = peer_index_rows(conv)
        ticket_refs, ticket_prs, own_repo = ticket_index_rows(conv, get_settings().ticket_keys)
        rows: list[tuple[Any, ...]] = []
        for msg in conv.get("chat_messages", []) or []:
            # 2026-05-16 (v7): two parallel projections from the SAME
            # source message via the existing linear-scan helper.
            # body_text strips tool_use / tool_result so a hit whose
            # only token lives inside a hidden tool block is excluded
            # at MATCH time when the user has Tools off. Both columns
            # share the same image-marker handling (the extractor
            # treats image content uniformly), so an [Image: ...]
            # placeholder appears in both — image markers stay
            # visible regardless of the Tools toggle.
            body = _extract_searchable_text(msg, include_tool_calls=True)
            body_text = _extract_searchable_text(msg, include_tool_calls=False)
            body_code = _extract_code_mode_text(msg)
            msg_uuid = msg.get("uuid", "") or ""
            # v13 (2026-05-26): 1 iff this is a compaction-summary row
            # by UUID; 0 otherwise. The exporters' identity predicate
            # (``_is_compact_summary_message``) keys on the same set,
            # so search + export agree on what counts as compaction
            # content. Stored as INTEGER (FTS5 has no native bool) so
            # the WHERE filter is ``is_compaction_summary = 0``.
            is_compact = 1 if msg_uuid in compaction_uuids else 0
            # We index even messages with empty body so the title-only
            # match still has a stable ``conv_uuid`` to anchor against.
            # Title-only matches are produced by the title column.
            rows.append(
                (
                    conv_uuid,
                    msg_uuid,
                    msg.get("sender", "") or "",
                    msg.get("created_at", "") or "",
                    source,
                    project_path,
                    organization_id,
                    conv_created_at,
                    conv_updated_at,
                    is_compact,
                    title,
                    body,
                    body_text,
                    body_code,
                    session_uuid,
                    agent_id,
                )
            )

        # If a conversation has no messages we still want a row so a
        # title-only query hits something. Use a sentinel message_uuid.
        # is_compaction_summary=0 — title-only sentinel is never a
        # compaction row.
        if not rows:
            rows.append(
                (
                    conv_uuid, "title", "title", "",
                    source, project_path, organization_id,
                    conv_created_at, conv_updated_at,
                    0,
                    title, "", "", "",
                    session_uuid, agent_id,
                )
            )

        return {
            "key": conv_uuid, "rows": rows, "peer_rows": peer_rows, "ticket_refs": ticket_refs,
            "ticket_prs": ticket_prs, "own_repo": own_repo, "session_uuid": session_uuid,
            "agent_id": agent_id, "agent_description": agent_description, "title": title,
            "source": source, "project_path": project_path, "organization_id": organization_id,
            "conv_created_at": conv_created_at, "conv_updated_at": conv_updated_at,
            "internal_kind": internal_kind_of(conv),
        }

    def _write_entry(self, e: dict[str, Any]) -> None:
        """Write one entry's rows; call it in the write transaction, after its delete."""
        conv_uuid, rows, session_uuid, agent_id = e["key"], e["rows"], e["session_uuid"], e["agent_id"]
        title, project_path = e["title"], e["project_path"]
        mapped: list[tuple[int, str]] = []
        for row in rows:
            cur = self._write_conn.execute(
                "INSERT INTO messages "
                "(conv_uuid, message_uuid, sender, created_at, source, "
                " project_path, organization_id, conv_created_at, "
                " conv_updated_at, is_compaction_summary, "
                " title, body, body_text, body_code, session_uuid, agent_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                row,
            )
            mapped.append((cur.lastrowid, conv_uuid))
        self._write_conn.executemany(
            "INSERT INTO message_rowids (msg_rowid, conv_uuid) VALUES (?, ?)",
            mapped,
        )
        self._write_conn.executemany(
            "INSERT INTO peer_messages (msg_id, conv_uuid, message_uuid, block_id, direction, "
            " peer_name, because_uuid, because_text, session_uuid, agent_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(r[0], conv_uuid, *r[1:], session_uuid, agent_id) for r in e["peer_rows"]],
        )
        self._write_conn.executemany(
            "INSERT INTO ticket_refs (system, repo, prefix, number, message_uuid, kind, snippet, url, "
            " created_at, pos, conv_uuid) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(*r, conv_uuid) for r in e["ticket_refs"]],
        )
        self._write_conn.executemany(
            "INSERT INTO ticket_prs (number, repository, url, timestamp, conv_uuid) VALUES (?, ?, ?, ?, ?)",
            [(*p, conv_uuid) for p in e["ticket_prs"]],
        )
        if not agent_id:
            self._write_conn.execute(
                "INSERT INTO ticket_sessions (conv_uuid, project_path, repo) VALUES (?, ?, ?)",
                (conv_uuid, project_path, e["own_repo"]),
            )
        # v10 title projection (2026-05-23). INSERT OR REPLACE
        # keeps one-row-per-conv invariant on title renames /
        # re-upserts. Same transaction as the messages writes
        # so a crash mid-upsert rolls both back — no split-brain
        # "projection updated, messages stale" state.
        #
        # v14 (2026-05-26): also write ``is_compaction_titled``
        # so the title-sweep helpers can filter out compaction-
        # derived titles when Show Compactions is OFF. The
        # ``is_compaction_prefix_text`` shared helper applies
        # the canonical anchored ``.lstrip().startswith()``
        # check — same predicate as
        # ``cowork_reader._extract_cowork_compact_markers``.
        # User-renamed sessions (``/rename`` writes a
        # ``custom-title`` row that WINS over the fallback in
        # ``cc_message_transforms``) get the new title here, so
        # this flag re-evaluates correctly on the next upsert.
        is_compaction_titled = 1 if is_compaction_prefix_text(title) else 0
        # v18: row index 13 is body_code.
        has_code_runs = 1 if any(row[13] for row in rows) else 0
        self._write_conn.execute(
            "INSERT OR REPLACE INTO conversations "
            "(conv_uuid, title, conv_created_at, conv_updated_at, "
            " project_path, source, organization_id, "
            " is_compaction_titled, session_uuid, agent_id, agent_description, "
            " has_code_runs) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                conv_uuid,
                title,
                e["conv_created_at"],
                e["conv_updated_at"],
                project_path,
                e["source"],
                e["organization_id"],
                is_compaction_titled,
                session_uuid,
                agent_id,
                e["agent_description"],
                has_code_runs,
            ),
        )

    def delete_conversation(self, conv_uuid: str, file_path: Path | None = None) -> None:
        """Remove a conversation's rows from the index."""
        with self._write_lock, self._write_conn:
            self._write_conn.execute("BEGIN IMMEDIATE")
            self._sync_message_rowids(self._write_conn)
            self._delete_entry(self._write_conn, conv_uuid)
            if file_path is not None:
                self._write_conn.execute(
                    "DELETE FROM indexed_files WHERE path = ?", (str(file_path),)
                )
                self._set_sidecar_mtime(file_path, None)

    def delete_by_path(self, file_path: Path) -> None:
        """Remove all rows for a file that no longer exists on disk.

        Used by the drift-cleanup pass: if ``indexed_files`` mentions a
        path that ``os.path.exists`` says is gone, drop both the file
        record and any messages whose source file was that path.

        v12 (2026-05-25, Cowork search-recovery): resolve the conv_uuid
        by SQL lookup against the new ``indexed_files.conv_uuid``
        column. Pre-v12 the lookup was a ``file_path.stem`` heuristic
        — correct for CC (``<uuid>.jsonl``) and Desktop
        (``<uuid>.json``) where stem == uuid, but silently broken for
        Cowork (``local_<uuid>/audit.jsonl`` ⇒ stem == ``"audit"``).
        A Cowork ``delete_by_path`` call would drop the
        ``indexed_files`` row (correct, keyed by path) but the
        ``DELETE FROM messages WHERE conv_uuid = 'audit'`` no-op'd,
        leaking orphan ``messages`` + ``conversations`` rows until
        the next full rebuild.

        Defensive fallback: if no ``indexed_files`` row exists for the
        path (e.g., caller invoked delete_by_path on a path that was
        never indexed, or on a partial write), fall back to the stem
        heuristic so the legacy correctness contract for CC/Desktop
        paths still holds. The fallback is no-op for Cowork (stem ==
        "audit" matches no real conv_uuid), which is the same safety
        story as pre-v12 for that branch — the migration has already
        purged any orphans by the time this fallback would fire.

        Issue #46 (P1-28a): a file can hold several entries (a Cowork
        ``audit.jsonl`` and its inline agents); ``index_entries`` lists them,
        and every one goes.
        """
        with self._write_lock, self._write_conn:
            self._write_conn.execute("BEGIN IMMEDIATE")
            self._sync_message_rowids(self._write_conn)
            has_row = self._write_conn.execute(
                "SELECT 1 FROM indexed_files WHERE path = ?", (str(file_path),)
            ).fetchone() is not None
            keys = self._keys_of_path(self._write_conn, str(file_path))
            if not has_row and not keys:
                # No indexed_files row → fall back to the historical
                # stem heuristic. Correct for CC/Desktop; no-op for
                # Cowork (acceptable: the migration purged orphans;
                # any post-migration Cowork upsert wrote conv_uuid
                # so the primary lookup above succeeds).
                keys = {file_path.stem}
            for key in keys:
                self._delete_entry(self._write_conn, key)
            self._write_conn.execute(
                "DELETE FROM indexed_files WHERE path = ?", (str(file_path),)
            )
            self._set_sidecar_mtime(file_path, None)

    @staticmethod
    def _keys_of_path(conn: sqlite3.Connection, path: str) -> set[str]:
        """The keys of every entry that the file ``path`` gave to the index.

        ``index_entries`` lists them. A file indexed by code from before that
        table has only its ``indexed_files`` key, which counts unless another
        file now owns it.
        """
        keys = {r[0] for r in conn.execute("SELECT conv_uuid FROM index_entries WHERE path = ?", (path,))}
        row = conn.execute("SELECT conv_uuid FROM indexed_files WHERE path = ?", (path,)).fetchone()
        if row is not None and row[0] and row[0] not in keys and conn.execute(
            "SELECT 1 FROM index_entries WHERE conv_uuid = ?", (row[0],)
        ).fetchone() is None:
            keys.add(row[0])
        return keys

    @staticmethod
    def _delete_entry(conn: sqlite3.Connection, conv_uuid: str) -> None:
        """Delete every row of one entry; call it in the write transaction, after the map sync."""
        SearchIndex._delete_messages_of(conn, conv_uuid)
        # v10: purge the projection row alongside. Otherwise the
        # title sweep would still surface a deleted conversation.
        conn.execute("DELETE FROM conversations WHERE conv_uuid = ?", (conv_uuid,))
        conn.execute("DELETE FROM peer_messages WHERE conv_uuid = ?", (conv_uuid,))
        SearchIndex._delete_tickets_of(conn, conv_uuid)
        conn.execute("DELETE FROM index_entries WHERE conv_uuid = ?", (conv_uuid,))

    def prepare_drift(self, include_internal: bool) -> None:
        """Start of a drift pass (issue #46, P1-28a); every pass reads the toggle fresh.

        * The toggle changed since the index last saw it: mark the files of
          the internal entries stale, so the pass writes or drops their rows.
          (Claude Code and Cowork internal runs also enter or leave the file
          list; a Codex compact thread is a normal file, so only this re-reads it.)
        * Drop the entries of files that are no longer indexed: code from
          before ``index_entries`` deleted such a file by its main key only.
        """
        with self._write_lock, self._write_conn:
            self._write_conn.execute("BEGIN IMMEDIATE")
            row = self._write_conn.execute(
                "SELECT version FROM source_projection_versions WHERE source = ?", (_INTERNAL_TOGGLE_KEY,)
            ).fetchone()
            if row is None or row[0] != int(include_internal):
                self._write_conn.execute(
                    "UPDATE indexed_files SET mtime = -1 WHERE path IN "
                    "(SELECT path FROM index_entries WHERE internal_kind IS NOT NULL)"
                )
                self._write_conn.execute(
                    "INSERT OR REPLACE INTO source_projection_versions (source, version) VALUES (?, ?)",
                    (_INTERNAL_TOGGLE_KEY, int(include_internal)),
                )
            orphans = [r[0] for r in self._write_conn.execute(
                "SELECT conv_uuid FROM index_entries WHERE path NOT IN (SELECT path FROM indexed_files)"
            )]
            if orphans:
                self._sync_message_rowids(self._write_conn)
                for key in orphans:
                    self._delete_entry(self._write_conn, key)

    @staticmethod
    def _delete_tickets_of(conn: sqlite3.Connection, conv_uuid: str) -> None:
        """Delete a conversation's ticket rows; every ticket write path calls it first."""
        for table in _TICKET_TABLES:
            conn.execute(f"DELETE FROM {table} WHERE conv_uuid = ?", (conv_uuid,))
        conn.execute("UPDATE ticket_generation SET gen = gen + 1")

    def _set_sidecar_mtime(self, file_path: Path, sidecar_mtime: float | None) -> None:
        """Record the sidecar mtime of ``file_path``; ``None`` removes it.

        Call it in the write transaction of the ``indexed_files`` change.
        """
        if sidecar_mtime is None:
            self._write_conn.execute(
                "DELETE FROM cowork_sidecar_mtimes WHERE path = ?", (str(file_path),)
            )
        else:
            self._write_conn.execute(
                "INSERT OR REPLACE INTO cowork_sidecar_mtimes (path, sidecar_mtime) "
                "VALUES (?, ?)",
                (str(file_path), float(sidecar_mtime)),
            )

    @_tracked_read
    def needs_update(self, file_path: Path, current_mtime: float) -> bool:
        """True if the file isn't indexed or its mtime has changed since.

        Threading: uses the per-thread read connection so cross-thread
        callers (the projects-dir Timer; asyncio.to_thread workers)
        don't share ``_write_conn`` with the writer.
        """
        conn = self._get_read_conn()
        cur = conn.execute(
            "SELECT mtime FROM indexed_files WHERE path = ?", (str(file_path),)
        )
        row = cur.fetchone()
        if row is None:
            return True
        # mtime equality with float tolerance — if the file was rewritten
        # within the same nanosecond we'd theoretically miss it, but in
        # practice the watcher poll interval (5s) dwarfs any plausible
        # mtime collision.
        return float(row[0]) != float(current_mtime)

    @_tracked_read
    def list_indexed_paths(self) -> list[Path]:
        """All paths currently recorded in ``indexed_files``.

        Threading: uses the per-thread read connection so it's safe
        to call from a watchdog Timer thread or an asyncio.to_thread
        worker without contending with the writer for ``_write_conn``.
        """
        conn = self._get_read_conn()
        cur = conn.execute("SELECT path FROM indexed_files")
        return [Path(row[0]) for row in cur.fetchall()]

    @_tracked_read
    def _read_indexed_files_map(self) -> dict[str, float]:
        """Snapshot of every ``indexed_files`` row as ``{path: mtime}``.

        One-shot bulk read used by :func:`_drift_first_scan` instead
        of per-file ``needs_update`` calls; saves N SQL round-trips
        and (critically) routes the query through the per-thread
        read connection so cross-thread callers (the projects-dir
        Timer; asyncio.to_thread workers) don't share ``_write_conn``
        with the writer or with each other. Returns ``{}`` if the
        table is empty.
        """
        conn = self._get_read_conn()
        cur = conn.execute("SELECT path, mtime FROM indexed_files")
        return {row[0]: row[1] for row in cur.fetchall()}

    @_tracked_read
    def _read_sidecar_mtimes_map(self) -> dict[str, float]:
        """Snapshot of ``cowork_sidecar_mtimes`` as ``{path: sidecar_mtime}``."""
        conn = self._get_read_conn()
        cur = conn.execute("SELECT path, sidecar_mtime FROM cowork_sidecar_mtimes")
        return {row[0]: row[1] for row in cur.fetchall()}

    def clear_all(self) -> None:
        """Wipe all rows. Caller is responsible for a subsequent rebuild.

        v12 (2026-05-25): also truncates the v10 ``conversations``
        projection. Pre-v12 ``clear_all`` deleted ``messages`` +
        ``indexed_files`` only, leaking projection rows for any
        conversations whose source file later disappeared between
        the wipe and the subsequent rebuild. A subsequent
        :func:`build_full_index` repopulated the projection for
        files still present (via INSERT OR REPLACE), so the leak
        was partly self-healing — but the title sweep would still
        surface deleted-from-disk conversations until the next
        watcher cleanup pass caught them.
        """
        with self._write_lock, self._write_conn:
            self._write_conn.execute("DELETE FROM messages")
            self._write_conn.execute("DELETE FROM message_rowids")
            self._write_conn.execute("DELETE FROM indexed_files")
            self._write_conn.execute("DELETE FROM cowork_sidecar_mtimes")
            self._write_conn.execute("DELETE FROM conversations")
            self._write_conn.execute("DELETE FROM peer_messages")
            self._write_conn.execute("DELETE FROM index_entries")
            for table in _TICKET_TABLES:
                self._write_conn.execute(f"DELETE FROM {table}")
            self._write_conn.execute("UPDATE ticket_generation SET gen = gen + 1")
        with self._unloadable_lock:
            self._unloadable.clear()
            self._unloadable_logged.clear()

    # ----- files that load as nothing --------------------------------

    def _unloadable_map(self) -> dict[str, tuple[float, int]]:
        """Snapshot of the unloadable files, as ``{path: (mtime, size)}``."""
        with self._unloadable_lock:
            return dict(self._unloadable)

    def _record_unloadable(self, path: Path, mtime: float, size: int) -> None:
        """Skip ``path`` in later drift scans while its mtime and size stay."""
        with self._unloadable_lock:
            self._unloadable[str(path)] = (float(mtime), int(size))

    def _forget_unloadable(self, path: Path) -> None:
        with self._unloadable_lock:
            self._unloadable.pop(str(path), None)

    def _prune_unloadable(self, live: set[str]) -> None:
        """Drop the records of files that are no longer on disk, so that a
        new file at the same path is read."""
        with self._unloadable_lock:
            for p in [p for p in self._unloadable if p not in live]:
                del self._unloadable[p]
            self._unloadable_logged = {
                k for k in self._unloadable_logged if k[0] in live
            }

    def _first_log_of(self, path: Path, mtime: float, size: int) -> bool:
        """True once for each ``(path, mtime, size)``: log that state only once."""
        key = (str(path), float(mtime), int(size))
        with self._unloadable_lock:
            if key in self._unloadable_logged:
                return False
            self._unloadable_logged.add(key)
            return True

    # ----- query -----------------------------------------------------

    @_tracked_read
    def query(
        self,
        user_query: str,
        *,
        source: SourceFilter = "all",
        conversation_uuid: str | None = None,
        project_path: str | None = None,
        bookmarks: set[str] | None = None,
        organization_id: str | None = None,
        conversation_uuids: set[str] | None = None,
        include_compactions: bool = True,
        limit: int = 5000,
    ) -> list[dict[str, Any]]:
        """Run an FTS5 MATCH query and return matched message metadata.

        Returns a list of dicts with keys: ``conv_uuid``, ``message_uuid``,
        ``sender``, ``created_at``. Body text is NOT returned — the caller
        re-loads the conversation from FileCache and runs the existing
        Python snippet logic on it (Scatter-Gather: FTS5 is a pre-filter).

        Filters (all AND'd with the MATCH clause):
          * source: "all" | "CLAUDE_AI" | "CLAUDE_CODE"
          * conversation_uuid: most-specific scope; wins over
            project_path / bookmarks / conversation_uuids
          * project_path: exact match against the conv's project_path
          * bookmarks: restrict to UUIDs in this set
          * organization_id (2026-05-14): workspace gate; UNINDEXED
            equality. None means "no constraint".
          * conversation_uuids (2026-05-14): active-filter set gate.
            Pushed into SQL via a TEMP TABLE join — NOT a Python post-
            filter — to avoid the `top-N-bm25 + post-filter = silent
            drop` correctness bug Council flagged. Empty set returns
            [] immediately. SQLite's SQLITE_MAX_VARIABLE_NUMBER (often
            999) is dodged by the TEMP table approach; bm25 ranking is
            preserved within the allowed set.
        """
        match_expr = translate_query(user_query)
        if not match_expr:
            return []

        # Empty active-filter set → empty results. (Distinct from None
        # which means "no constraint".) This is also short-circuited at
        # the search.py entry point but we re-check here for direct
        # callers of SearchIndex.query.
        if conversation_uuids is not None and not conversation_uuids:
            return []

        clauses: list[str] = ["messages MATCH ?"]
        params: list[Any] = [match_expr]

        # Whether to populate + join allowed_conv. The TEMP table is
        # per-connection (threading.local); _populate_allowed_conv
        # DROPs and recreates it idempotently.
        use_allowed_join = False

        if conversation_uuid is not None:
            clauses.append("session_uuid = ?")
            params.append(conversation_uuid)
        else:
            if project_path is not None:
                clauses.append("project_path = ?")
                params.append(project_path)
            if bookmarks is not None:
                if not bookmarks:
                    return []
                placeholders = ",".join("?" * len(bookmarks))
                clauses.append(f"session_uuid IN ({placeholders})")
                params.extend(sorted(bookmarks))
            if conversation_uuids is not None:
                # NOT an IN(?, ?, ...) — that hits SQLITE_MAX_VARIABLE_NUMBER
                # (often 999) on large active-filter sets. Use a TEMP
                # TABLE join instead. bm25 ranking is preserved within
                # the allowed set, which fixes the LIMIT-5000-drift
                # correctness bug Council flagged.
                use_allowed_join = True
                clauses.append("session_uuid IN (SELECT uuid FROM allowed_conv)")

        if source != "all":
            clauses.append("source = ?")
            params.append(source)
        if organization_id is not None:
            clauses.append("organization_id = ?")
            params.append(organization_id)
        # v14 (2026-05-26): same is_compaction_summary gate the
        # ``_build_match_where_clause`` helper applies on the snippet
        # path. The legacy ``query()`` predates the helper, so we
        # mirror the clause here. Without this, the slow
        # ``_search_via_index`` path would still surface compaction-
        # summary message-body hits even with Show Compactions OFF
        # (the same vector v13 closed on the fast paths).
        if not include_compactions:
            clauses.append("is_compaction_summary = 0")
        clauses.extend(_internal_filter())

        sql = (
            "SELECT conv_uuid, message_uuid, sender, created_at "
            "FROM messages "
            f"WHERE {' AND '.join(clauses)} "
            # bm25() returns negative floats; lower (more negative) = more
            # relevant. ASC order yields top-relevance first.
            "ORDER BY bm25(messages) "
            "LIMIT ?"
        )
        params.append(int(limit))

        conn = self._get_read_conn()
        if use_allowed_join:
            # Populate the TEMP TABLE on this connection BEFORE the
            # query references it. The title-sweep in search._search_via_index
            # also calls _populate_allowed_conv on the same connection
            # (idempotent — reuses the same TEMP table).
            assert conversation_uuids is not None  # narrowed above
            self._populate_allowed_conv(conn, conversation_uuids)

        cur = conn.execute(sql, tuple(params))
        return [
            {
                "conv_uuid": row[0],
                "message_uuid": row[1],
                "sender": row[2],
                "created_at": row[3],
            }
            for row in cur.fetchall()
        ]

    # FTS5 snippet() marker pair. The marks are intentionally OBSCURE
    # (no HTML, no characters that appear in natural prose) so the
    # Python parser can split on them deterministically without an
    # escape pass. The literal byte sequence ``\x01\x01`` would also
    # work but the printable form is easier to grep in test failures.
    _SNIPPET_OPEN = "\u0001\u0001MARK\u0001\u0001"
    _SNIPPET_CLOSE = "\u0001\u0001/MARK\u0001\u0001"
    # FTS5 snippet() args: (table, column_index, open, close,
    # ellipsis, max_tokens). column_index is the position in the
    # messages FTS5 schema (0-indexed). Sweep is bm25-driven so we
    # get the densest match cluster across multi-token queries.
    # v13 schema column order: conv_uuid(0), message_uuid(1), sender(2),
    # created_at(3), source(4), project_path(5), organization_id(6),
    # conv_created_at(7), conv_updated_at(8), is_compaction_summary(9),
    # title(10), body(11), body_text(12). The indices shifted by +1 vs
    # v12 when is_compaction_summary was inserted before title.
    _SNIPPET_BODY_COL_IDX = 11
    _SNIPPET_BODY_TEXT_COL_IDX = 12
    _SNIPPET_TITLE_COL_IDX = 10
    _SNIPPET_ELLIPSIS = "..."
    _SNIPPET_MAX_TOKENS = 30  # ~150 chars for English prose

    def _build_match_where_clause(
        self,
        user_query: str,
        *,
        source: SourceFilter = "all",
        conversation_uuid: str | None = None,
        project_path: str | None = None,
        bookmarks: set[str] | None = None,
        organization_id: str | None = None,
        conversation_uuids: set[str] | None = None,
        include_tool_calls: bool = True,
        include_code_mode: bool = False,
        include_compactions: bool = True,
    ) -> tuple[str, list[Any], bool] | None:
        """Shared WHERE-clause builder for FTS5 MATCH queries.

        Returns ``(where_sql_without_WHERE, params, use_allowed_join)``,
        or ``None`` if the query short-circuits to empty results (empty
        query, empty bookmarks, empty conversation_uuids).

        Risk #5 in the plan: this helper is the single source of truth
        for the MATCH expression + scope filters so ``count_matches``
        and ``query_with_snippets`` can NEVER drift on what they're
        matching against. Both call this and stitch the SELECT / ORDER /
        LIMIT around the returned WHERE.

        2026-05-16 (v7): the ``include_tool_calls`` flag selects which
        body column the MATCH expression targets. Column-scoped MATCH
        syntax (``{body_text}:(...)``) excludes hits whose only token
        lives inside a hidden tool block — exact parity with the
        linear-scan path under ``Tools off``.
        """
        match_expr = translate_query(user_query)
        if not match_expr:
            return None

        if conversation_uuids is not None and not conversation_uuids:
            return None

        # Column-scoped MATCH. Wrap the translated expression in
        # parentheses so AND-of-tokens binds tighter than the column
        # qualifier (FTS5 parses ``col:foo AND bar`` as
        # ``col:foo AND bar`` — the AND clause loses the column
        # qualifier on the right side). With explicit grouping
        # ``col:(foo AND bar)`` both sides honor the column.
        column = "body_text" if not include_tool_calls else "body"
        # Issue #90: Code Mode runs are in their own column.
        columns = f"{column} body_code" if include_code_mode else column
        scoped_match = f"{{{columns}}} : ({match_expr})"

        clauses: list[str] = ["messages MATCH ?"]
        params: list[Any] = [scoped_match]
        use_allowed_join = False

        if conversation_uuid is not None:
            clauses.append("session_uuid = ?")
            params.append(conversation_uuid)
        else:
            if project_path is not None:
                clauses.append("project_path = ?")
                params.append(project_path)
            if bookmarks is not None:
                if not bookmarks:
                    return None
                placeholders = ",".join("?" * len(bookmarks))
                clauses.append(f"session_uuid IN ({placeholders})")
                params.extend(sorted(bookmarks))
            if conversation_uuids is not None:
                use_allowed_join = True
                clauses.append("session_uuid IN (SELECT uuid FROM allowed_conv)")

        if source != "all":
            clauses.append("source = ?")
            params.append(source)
        if organization_id is not None:
            clauses.append("organization_id = ?")
            params.append(organization_id)
        # v13 (2026-05-26): compaction-aware filter. When the user has
        # "Show Compactions" OFF in the conversation header, the wire
        # carries ``include_compactions=False``. Filtering at SQL —
        # BEFORE bm25 ranking and LIMIT — mirrors the include_tool_calls
        # treatment of body_text. Council rejected the alternative
        # (post-filter at scatter time) because top-bm25 hits can
        # cluster in compaction summaries (they're long, prose-heavy
        # bodies), which would empty the result set under LIMIT.
        # See PLANS / Decision Records 2026-05-26.
        if not include_compactions:
            clauses.append("is_compaction_summary = 0")
        clauses.extend(_internal_filter())

        return " AND ".join(clauses), params, use_allowed_join

    @_tracked_read
    def query_with_snippets(
        self,
        user_query: str,
        *,
        source: SourceFilter = "all",
        conversation_uuid: str | None = None,
        project_path: str | None = None,
        bookmarks: set[str] | None = None,
        organization_id: str | None = None,
        conversation_uuids: set[str] | None = None,
        include_tool_calls: bool = True,
        include_code_mode: bool = False,
        include_compactions: bool = True,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        """FTS5 fast path with body snippets in-band.

        Same filter/scope semantics as :meth:`query` but each row also
        carries ``body_snippet`` (the FTS5 ``snippet()`` output for
        the body column) AND the conversation-level metadata
        (``title``, ``project_path``, ``organization_id``,
        ``source``) so the caller can build ``SearchResult`` objects
        without re-reading any JSON/JSONL.

        Marker characters in ``body_snippet``:
          * ``\\x01\\x01MARK\\x01\\x01`` — opens a highlighted span.
          * ``\\x01\\x01/MARK\\x01\\x01`` — closes the span.

        The caller parses these into ``SnippetFragment`` objects.
        We use non-printable sentinels (not HTML ``<mark>``) so the
        parser can split deterministically without an escape pass
        and so accidental ``<mark>`` text in user content can never
        be confused for a real highlight marker.

        LIMIT 1000 (down from 5000):
          FTS5 ``snippet()`` is the dominant cost in this query —
          ~140 µs per row for a typical hit (FTS5 has to scan the
          body column to locate token positions). At 5000 rows
          that's ~700 ms; at 1000 it's ~140 ms.

          The cap distributes across conversations naturally: a
          query that hits 100 conversations gets ~10 snippets per
          conv, plenty for the UI's "first 3 + show N more"
          affordance. A query that hits 5 conversations gets ~200
          snippets per conv, far more than any UI surfaces.

          A two-pass strategy (fetch top-N rowids cheap; snippet
          only the chosen rowids) was prototyped and was SLOWER
          than the single-pass with smaller LIMIT — combining
          ``rowid IN (?, ?, ...) AND messages MATCH ?`` forced
          FTS5 to scan with both predicates, defeating the win.
          Single-pass with bounded LIMIT is both simpler and
          faster on this index shape.

        ``include_tool_calls=False`` (2026-05-16, v7):
          Column-scoped MATCH targets ``body_text`` instead of
          ``body``. body_text excludes tool_use / tool_result, so a
          hit whose only token lives inside a hidden tool block is
          dropped at MATCH time — same semantics as the linear-scan
          path's runtime filter, but without the post-hoc Python
          walk. The corresponding ``snippet()`` call uses the
          body_text column too, so the highlighted span comes from
          the text the user can actually see.
        """
        built = self._build_match_where_clause(
            user_query,
            source=source, conversation_uuid=conversation_uuid,
            project_path=project_path, bookmarks=bookmarks,
            organization_id=organization_id,
            conversation_uuids=conversation_uuids,
            include_tool_calls=include_tool_calls,
            include_code_mode=include_code_mode,
            include_compactions=include_compactions,
        )
        if built is None:
            return []
        where_sql, params, use_allowed_join = built

        body_col_idx = (
            self._SNIPPET_BODY_COL_IDX if include_tool_calls
            else self._SNIPPET_BODY_TEXT_COL_IDX
        )
        if include_code_mode:
            # -1: FTS5 picks the column with the match (body or body_code).
            body_col_idx = -1
        body_snippet_expr = (
            f"snippet(messages, {body_col_idx}, "
            f"?, ?, ?, ?)"
        )
        snippet_params = [
            self._SNIPPET_OPEN,
            self._SNIPPET_CLOSE,
            self._SNIPPET_ELLIPSIS,
            self._SNIPPET_MAX_TOKENS,
        ]

        sql = (
            "SELECT conv_uuid, message_uuid, sender, created_at, "
            "       title, project_path, organization_id, source, "
            "       conv_created_at, conv_updated_at, "
            f"      {body_snippet_expr} "
            "FROM messages "
            f"WHERE {where_sql} "
            "ORDER BY bm25(messages) "
            "LIMIT ?"
        )
        full_params: list[Any] = list(snippet_params) + list(params) + [int(limit)]

        conn = self._get_read_conn()
        if use_allowed_join:
            assert conversation_uuids is not None
            self._populate_allowed_conv(conn, conversation_uuids)

        cur = conn.execute(sql, tuple(full_params))
        return [
            {
                "conv_uuid": row[0],
                "message_uuid": row[1],
                "sender": row[2],
                "created_at": row[3],
                "title": row[4],
                "project_path": row[5],
                "organization_id": row[6],
                "source": row[7],
                "conv_created_at": row[8],
                "conv_updated_at": row[9],
                "body_snippet": row[10],
            }
            for row in cur.fetchall()
        ]

    @_tracked_read
    def query_with_full_body(
        self,
        user_query: str,
        *,
        source: SourceFilter = "all",
        conversation_uuid: str | None = None,
        project_path: str | None = None,
        bookmarks: set[str] | None = None,
        organization_id: str | None = None,
        conversation_uuids: set[str] | None = None,
        include_tool_calls: bool = True,
        include_code_mode: bool = False,
        include_compactions: bool = True,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        """FTS5 fast path that returns the FULL body text in-band.

        Mirrors :meth:`query_with_snippets` but selects the indexed
        ``body``/``body_text`` column directly instead of calling
        ``snippet()``. Used by the ``context_size='full'`` fast path
        (:func:`backend.search._search_via_index_fast_full`) to avoid
        the slow corpus walk that was the cold-cache "tens of seconds"
        bottleneck (2026-05-22 perf fix).

        Bytes-on-wire warning: a body can be 100KB+ for large
        conversations. The LIMIT (1000 by default) caps the worst-
        case response payload at ~100MB. The HTTP transport plus
        the frontend's already-deployed contextSize toggle render
        path absorb that volume fine for the current corpus, but if
        you raise the LIMIT you should also revisit the FastAPI
        response-streaming story.

        ``include_tool_calls=False`` returns ``body_text`` (the same
        text-only projection ``snippet()`` would target under the
        same flag). Otherwise returns ``body`` (full content
        including tool blocks).
        """
        built = self._build_match_where_clause(
            user_query,
            source=source, conversation_uuid=conversation_uuid,
            project_path=project_path, bookmarks=bookmarks,
            organization_id=organization_id,
            conversation_uuids=conversation_uuids,
            include_tool_calls=include_tool_calls,
            include_code_mode=include_code_mode,
            include_compactions=include_compactions,
        )
        if built is None:
            return []
        where_sql, params, use_allowed_join = built

        body_col = "body" if include_tool_calls else "body_text"
        if include_code_mode:
            body_col = f"{body_col} || char(10) || body_code"

        sql = (
            "SELECT conv_uuid, message_uuid, sender, created_at, "
            "       title, project_path, organization_id, source, "
            "       conv_created_at, conv_updated_at, "
            f"      {body_col} "
            "FROM messages "
            f"WHERE {where_sql} "
            "ORDER BY bm25(messages) "
            "LIMIT ?"
        )
        full_params: list[Any] = list(params) + [int(limit)]

        conn = self._get_read_conn()
        if use_allowed_join:
            assert conversation_uuids is not None
            self._populate_allowed_conv(conn, conversation_uuids)

        cur = conn.execute(sql, tuple(full_params))
        return [
            {
                "conv_uuid": row[0],
                "message_uuid": row[1],
                "sender": row[2],
                "created_at": row[3],
                "title": row[4],
                "project_path": row[5],
                "organization_id": row[6],
                "source": row[7],
                "conv_created_at": row[8],
                "conv_updated_at": row[9],
                "body": row[10] or "",
            }
            for row in cur.fetchall()
        ]

    @_tracked_read
    def count_matches(
        self,
        user_query: str,
        *,
        source: SourceFilter = "all",
        conversation_uuid: str | None = None,
        project_path: str | None = None,
        bookmarks: set[str] | None = None,
        organization_id: str | None = None,
        conversation_uuids: set[str] | None = None,
        include_tool_calls: bool = True,
        include_code_mode: bool = False,
        include_compactions: bool = True,
    ) -> int:
        """COUNT(*) of FTS5 MATCH rows under the same WHERE clauses as
        ``query_with_snippets``.

        ~5-10 ms on a 13k-row index — FTS5 walks the inverted lists for
        the matched tokens and the WHERE-clause UNINDEXED filters happen
        on the matched rowids. No ``snippet()`` call, no ORDER BY, no
        LIMIT. The result drives the truncation envelope on the
        /api/search response so the UI can render "Showing first N of M"
        without a second round-trip.

        Risk #5 (plan): shares the WHERE-clause builder with
        ``query_with_snippets`` via ``_build_match_where_clause``, so
        the two queries can NEVER drift on what they're matching
        against. The shared helper is the single source of truth for
        scope filters + the column-scoped MATCH expression.
        """
        built = self._build_match_where_clause(
            user_query,
            source=source, conversation_uuid=conversation_uuid,
            project_path=project_path, bookmarks=bookmarks,
            organization_id=organization_id,
            conversation_uuids=conversation_uuids,
            include_tool_calls=include_tool_calls,
            include_code_mode=include_code_mode,
            include_compactions=include_compactions,
        )
        if built is None:
            return 0
        where_sql, params, use_allowed_join = built

        sql = f"SELECT COUNT(*) FROM messages WHERE {where_sql}"

        conn = self._get_read_conn()
        if use_allowed_join:
            assert conversation_uuids is not None
            self._populate_allowed_conv(conn, conversation_uuids)
        cur = conn.execute(sql, tuple(params))
        row = cur.fetchone()
        return int(row[0]) if row else 0

    @_tracked_read
    def title_match_snippets(
        self,
        user_query: str,
        *,
        source: SourceFilter = "all",
        conversation_uuid: str | None = None,
        project_path: str | None = None,
        bookmarks: set[str] | None = None,
        organization_id: str | None = None,
        conversation_uuids: set[str] | None = None,
        include_compactions: bool = True,
    ) -> dict[str, str]:
        """Return ``{conv_uuid: title_snippet}`` for conversations whose
        TITLE matched the query as a LIKE substring.

        Mirrors the title-sweep in ``_search_via_index`` but produces
        the marked snippet at SQL time. The output substring is
        wrapped in the SAME ``\\x01\\x01MARK\\x01\\x01`` /
        ``\\x01\\x01/MARK\\x01\\x01`` sentinels so the caller can
        parse fragments with the same code path as ``body_snippet``.

        Why we don't reuse FTS5's ``snippet()`` for titles: the
        ``title`` column is FTS5-indexed (so MATCH works) but a
        LIKE-based substring sweep is what catches mid-token
        substrings (e.g. "edul" inside "scheduled") that the
        porter+unicode61 tokenizer rejects. The Python wrapper here
        builds the marked snippet by hand from a case-insensitive
        find() — identical semantics to the legacy linear-scan
        title sweep.
        """
        stripped = user_query.strip()
        if not stripped:
            return {}

        # Phrase-mode handling mirrors backend.search.parse_user_query:
        # when the whole query is wrapped in double quotes, treat the
        # quoted phrase as the literal title needle. Otherwise the
        # full string is the needle (matches linear-scan policy).
        if len(stripped) >= 3 and stripped[0] == '"' and stripped[-1] == '"':
            inner = stripped[1:-1].strip()
            needle = inner if inner else stripped
        else:
            needle = stripped

        title_clauses: list[str] = ["title LIKE ?"]
        title_params: list[Any] = [f"%{needle}%"]
        use_allowed_join = False

        if conversation_uuid is not None:
            title_clauses.append("session_uuid = ?")
            title_params.append(conversation_uuid)
        else:
            if project_path is not None:
                title_clauses.append("project_path = ?")
                title_params.append(project_path)
            if bookmarks is not None:
                if not bookmarks:
                    return {}
                placeholders = ",".join("?" * len(bookmarks))
                title_clauses.append(f"session_uuid IN ({placeholders})")
                title_params.extend(sorted(bookmarks))
            if conversation_uuids is not None:
                if not conversation_uuids:
                    return {}
                use_allowed_join = True
                title_clauses.append("session_uuid IN (SELECT uuid FROM allowed_conv)")
        if source != "all":
            title_clauses.append("source = ?")
            title_params.append(source)
        if organization_id is not None:
            title_clauses.append("organization_id = ?")
            title_params.append(organization_id)
        # v14 (2026-05-26): compaction-titled gate. When the user has
        # Show Compactions OFF (``include_compactions=False``), suppress
        # title-only hits whose conversation TITLE is the canonical
        # compaction-summary prefix (fallback-derived from the first
        # 100 chars of an isCompactSummary row body when no
        # summary/custom-title/agent-name row was emitted). The flag
        # is per-conversation, populated in :meth:`upsert_conversation`
        # via :func:`is_compaction_prefix_text` and backfilled by the
        # v13→v14 fast migration. The conv's BODY matches still surface
        # via the separate body-MATCH path (see
        # ``_build_match_where_clause``'s ``is_compaction_summary = 0``
        # gate) — this filter only suppresses the title pseudo-message.
        if not include_compactions:
            title_clauses.append("is_compaction_titled = 0")
        title_clauses.extend(_internal_filter())

        # Per-conv metadata (timestamps, project_path) returned alongside
        # the marked title so the caller can build SearchResult objects
        # for title-only hits without loading the conversation body.
        #
        # v10 (2026-05-23): scan the ``conversations`` projection (1
        # row per conv, ~hundreds of rows) instead of the FTS5 ``messages``
        # virtual table (250K rows / 2.5GB). conv_uuid is the PK so
        # GROUP BY is unnecessary — every match is already unique.
        # See SCHEMA_VERSION=10 docstring for the cold-search bench.
        sql = (
            "SELECT conv_uuid, title, conv_created_at, conv_updated_at, "
            "       project_path, source, organization_id "
            "FROM conversations "
            f"WHERE {' AND '.join(title_clauses)}"
        )
        conn = self._get_read_conn()
        if use_allowed_join:
            assert conversation_uuids is not None
            self._populate_allowed_conv(conn, conversation_uuids)
        try:
            cur = conn.execute(sql, tuple(title_params))
            rows = cur.fetchall()
        except sqlite3.Error:
            logger.exception("search_index: title sweep failed")
            return {}

        out: dict[str, dict[str, Any]] = {}
        needle_lower = needle.lower()
        for conv_uuid, title, c_created, c_updated, proj, src, org in rows:
            if not title:
                continue
            tlow = title.lower()
            idx = tlow.find(needle_lower)
            if idx < 0:
                continue  # SQL caught case-folded but Python str.find missed? defensive
            marked = (
                title[:idx]
                + self._SNIPPET_OPEN
                + title[idx:idx + len(needle)]
                + self._SNIPPET_CLOSE
                + title[idx + len(needle):]
            )
            out[conv_uuid] = {
                "title": title,
                "marked_title": marked,
                "conv_created_at": c_created,
                "conv_updated_at": c_updated,
                "project_path": proj,
                "source": src,
                "organization_id": org,
            }
        return out

    @_tracked_read
    def title_match_uuids(
        self,
        needle: str,
        *,
        source: SourceFilter = "all",
        conversation_uuid: str | None = None,
        project_path: str | None = None,
        bookmarks: set[str] | None = None,
        organization_id: str | None = None,
        conversation_uuids: set[str] | None = None,
        include_compactions: bool = True,
    ) -> set[str]:
        """Return the set of ``conv_uuid`` whose ``title`` contains
        ``needle`` as a case-insensitive LIKE substring, honoring all
        the same scope filters as :meth:`query`.

        Council A1, 2026-05-21: extracted as a public method so
        ``backend/search.py`` no longer reaches into private internals
        (``_get_read_conn`` + ``_populate_allowed_conv``). The body of
        this method preserves the exact SQL shape and semantics of the
        original inline reach-through — including the ``SELECT
        DISTINCT conv_uuid`` shape and the per-connection
        ``allowed_conv`` TEMP table population — so the
        :func:`_search_via_index` title sweep is byte-for-byte
        equivalent to the pre-refactor behavior.

        Unlike :meth:`title_match_snippets`, this method does NOT
        re-parse the query for quoted-phrase semantics — callers pass
        the already-extracted needle (the result of
        ``parse_user_query()``). It also returns only UUIDs (not
        snippets), which is what the legacy ``context_size="full"``
        path needs.

        Returns ``set()`` on:
          * empty / whitespace-only ``needle``;
          * ``conversation_uuids=set()`` (explicit "nothing allowed");
          * ``bookmarks=set()`` (explicit "nothing allowed");
          * SQL error (defensive — the body sweep still wins).
        """
        if not needle or not needle.strip():
            return set()

        title_sql_clauses: list[str] = ["title LIKE ?"]
        title_sql_params: list[Any] = [f"%{needle}%"]
        use_allowed_join = False

        if conversation_uuid is not None:
            title_sql_clauses.append("session_uuid = ?")
            title_sql_params.append(conversation_uuid)
        else:
            if project_path is not None:
                title_sql_clauses.append("project_path = ?")
                title_sql_params.append(project_path)
            if bookmarks is not None:
                if not bookmarks:
                    return set()
                placeholders = ",".join("?" * len(bookmarks))
                title_sql_clauses.append(f"session_uuid IN ({placeholders})")
                title_sql_params.extend(sorted(bookmarks))
            if conversation_uuids is not None:
                if not conversation_uuids:
                    return set()
                use_allowed_join = True
                title_sql_clauses.append(
                    "session_uuid IN (SELECT uuid FROM allowed_conv)"
                )
        if source != "all":
            title_sql_clauses.append("source = ?")
            title_sql_params.append(source)
        if organization_id is not None:
            title_sql_clauses.append("organization_id = ?")
            title_sql_params.append(organization_id)
        # v14 (2026-05-26): mirror of the gate in
        # :meth:`title_match_snippets`. See that method for rationale.
        if not include_compactions:
            title_sql_clauses.append("is_compaction_titled = 0")
        title_sql_clauses.extend(_internal_filter())

        try:
            conn = self._get_read_conn()
            if use_allowed_join:
                assert conversation_uuids is not None
                self._populate_allowed_conv(conn, conversation_uuids)
            # v10 (2026-05-23): same projection-table switch as
            # title_match_snippets. conv_uuid PK ⇒ DISTINCT unneeded.
            sql = (
                "SELECT conv_uuid FROM conversations "
                f"WHERE {' AND '.join(title_sql_clauses)}"
            )
            cur = conn.execute(sql, tuple(title_sql_params))
            return {row[0] for row in cur.fetchall()}
        except sqlite3.Error:
            # Fall back to empty — body matches still win.
            logger.exception("search_index: title_match_uuids sweep failed")
            return set()

    @_tracked_read
    def agent_sources(self, keys: set[str]) -> dict[str, dict[str, Any]]:
        """For each agent key in ``keys``: its session, agent id, description,
        and the session's current title (issue #96)."""
        out: dict[str, dict[str, Any]] = {}
        conn = self._get_read_conn()
        ordered = sorted(keys)
        for start in range(0, len(ordered), 500):
            chunk = ordered[start:start + 500]
            rows = conn.execute(
                "SELECT a.conv_uuid, a.session_uuid, a.agent_id, a.agent_description, s.title "
                "FROM conversations a LEFT JOIN conversations s "
                "  ON s.conv_uuid = a.session_uuid "
                f"WHERE a.conv_uuid IN ({','.join('?' * len(chunk))}) "
                "  AND COALESCE(a.agent_id, '') != ''",
                chunk,
            ).fetchall()
            for key, session_uuid, agent_id, description, session_title in rows:
                out[key] = {
                    "session_uuid": session_uuid,
                    "agent_id": agent_id,
                    "agent_description": description or None,
                    "session_title": session_title,
                }
        return out

    def _populate_allowed_conv(
        self, conn: sqlite3.Connection, uuids: set[str]
    ) -> None:
        """Idempotent populate of the per-connection TEMP TABLE
        ``allowed_conv(uuid TEXT PRIMARY KEY)``.

        Drops + recreates + executemany-inserts. This is called per query
        when ``conversation_uuids`` is set; per-connection means safe
        across threads (each thread has its own threading.local read conn).
        SQLite TEMP tables have ~zero file overhead; the PRIMARY KEY gives
        O(log n) for the JOIN.

        Spec §2 (2026-05-14, Council convergence): we do NOT use
        ``IN (?, ?, ..., ?N)`` because SQLITE_MAX_VARIABLE_NUMBER is
        often 999 on Linux distro builds — 1500-conv corpora would
        error out. The TEMP table avoids that limit AND preserves bm25
        ranking within the allowed set, which fixes the
        ``LIMIT 5000 + post-filter = silent drop`` correctness bug.
        """
        # DROP IF EXISTS then CREATE — order matters. We can't use
        # CREATE TEMP TABLE IF NOT EXISTS + DELETE because if a prior
        # call left rows in place (e.g., the test reused the same
        # connection across cases), DELETE would still need to fire
        # before INSERT, and the round-trip cost is the same as
        # DROP+CREATE. Single-statement is clearer.
        conn.execute("DROP TABLE IF EXISTS allowed_conv")
        conn.execute(
            "CREATE TEMP TABLE allowed_conv (uuid TEXT PRIMARY KEY)"
        )
        conn.executemany(
            "INSERT OR IGNORE INTO allowed_conv (uuid) VALUES (?)",
            [(u,) for u in uuids],
        )

    def run_pragma_optimize(self) -> None:
        """Run ``PRAGMA optimize`` on the write connection.

        SQLite recommends this after large schema changes / bulk inserts —
        the pragma checks whether per-table statistics are stale and runs
        ``ANALYZE`` selectively where it would help the query planner. On
        a fresh full FTS5 rebuild the gain is real: the first search after
        a cold restart otherwise plans against empty stats.

        Goes through ``_write_lock`` because the pragma may write to
        ``sqlite_stat1``; running it without the lock could race with a
        concurrent upsert and trigger ``database is locked``.
        """
        with self._write_lock:
            self._write_conn.execute("PRAGMA optimize")
            self._write_conn.commit()

    def stats(self) -> dict[str, int]:
        """Return basic index size counters for diagnostics."""
        cur = self._write_conn.execute("SELECT COUNT(*) FROM messages")
        msg_count = cur.fetchone()[0]
        cur = self._write_conn.execute("SELECT COUNT(*) FROM indexed_files")
        file_count = cur.fetchone()[0]
        return {"messages": msg_count, "files": file_count}

    def close(self) -> None:
        """Close every connection this index opened. Idempotent.

        Closes the read connections too, including ones other threads
        created. Waiting for thread death is not good enough: Windows keeps
        the database file locked while any connection is open, so a leftover
        reader blocks deletion of the file and of its directory.

        So it must not close a connection that another thread is using
        (2026-10-23): it marks the index closed (new reads raise
        ``sqlite3.ProgrammingError``), waits for the reads in progress, and
        takes the write lock, which waits for a write in progress. It does
        not hold the write lock while it waits for readers, so a read that
        needs the write lock cannot deadlock it.
        """
        with self._activity:
            self._closed = True
            self._activity.wait_for(lambda: self._active_reads == 0, timeout=30)

        with self._write_lock:
            try:
                self._write_conn.close()
            except sqlite3.Error:
                pass

        # Also the connections of threads that are still alive. A later
        # call builds a fresh one rather than handing back a closed one.
        self._read_conns.close_all()


# ----- module-level singleton --------------------------------------

# Module-level singleton, mirrors the FileCache pattern in cache.py.
# Set to None when FTS5 isn't available so callers know to fall back.
_search_index: SearchIndex | None = None
_search_index_lock = threading.Lock()


def _cloud_sync_gate_closed() -> bool:
    """Plan D13: while the gate is closed the index writes nothing, and search
    uses its linear-scan fallback. Checked on each call, so an opt-in or a
    revoke applies at once."""
    from .write_gate import cloud_sync_block

    return cloud_sync_block(get_settings()) is not None


def get_search_index() -> SearchIndex | None:
    """Return the process-wide SearchIndex, or None if FTS5 is unavailable.

    Lazy-initializes on first call. Returns the same instance on every
    subsequent call within this process. Returns None while the cloud-sync
    gate is closed. Test code may call
    :func:`reset_search_index_for_tests` to reset between tests.
    """
    global _search_index
    if _cloud_sync_gate_closed():
        return None
    if _search_index is not None:
        return _search_index

    with _search_index_lock:
        if _search_index is not None:
            return _search_index
        if not fts5_available():
            logger.warning(
                "search_index: FTS5 not available in this sqlite3 build; "
                "search will use linear-scan fallback"
            )
            return None
        try:
            _search_index = SearchIndex(default_index_path())
        except sqlite3.Error:
            logger.exception("search_index: failed to open index")
            return None
    return _search_index


def reset_search_index_for_tests() -> None:
    """Test-only: reset the module-level singleton.

    Production code MUST NOT call this. Used by pytest fixtures so each
    test starts with a fresh index pointed at its own tmp_path.

    Best-effort close: tests sometimes inject mock objects that don't
    implement ``close()``; we tolerate AttributeError so the fixture
    teardown doesn't crash.
    """
    global _search_index
    if _search_index is not None:
        try:
            _search_index.close()
        except (AttributeError, sqlite3.Error):
            pass
        _search_index = None


# ----- bulk indexing -----------------------------------------------


def _file_path_for_conv(conv: dict[str, Any], data_dir: Path, claude_dir: Path) -> Path | None:
    """Resolve the on-disk path for a conversation dict.

    For Desktop conversations: ``data_dir/by-org/<org>/<uuid>.json`` or
    legacy ``data_dir/<uuid>.json``. For CC sessions: walk
    ``claude_dir/projects/<encoded-cwd>/<uuid>.jsonl``.

    Returns None if no plausible path is found — the conversation will
    still be indexed (we use a synthetic path) but drift detection won't
    fire on it. This shouldn't happen for production data.
    """
    uuid = conv.get("uuid", "")
    if not uuid:
        return None

    source = conv.get("source", "CLAUDE_AI")
    if source == "CLAUDE_CODE":
        # CC files: claude_dir/projects/<encoded-cwd>/<uuid>.jsonl
        # Live first, then the archive copies (machines/<id>/claude-code).
        from .archive_sync import archive_roots
        for root in (claude_dir, *archive_roots(data_dir, "claude-code")):
            projects_dir = root / "projects"
            if fs_path(projects_dir).exists():
                for project_dir in long_paths.iterdir(projects_dir):
                    candidate = project_dir / f"{uuid}.jsonl"
                    if fs_path(candidate).exists():
                        return candidate
        return None

    if source == "CLAUDE_COWORK":
        # Cowork files: claude_desktop_app_dir/local-agent-mode-sessions/
        # <deployment>/<org>/local_<uuid>/audit.jsonl, or a remote task
        # archived under data_dir/cowork-remote/<org>/remote_<id>/. We don't
        # have the cowork_root in this helper's signature (call sites are
        # pinned to data_dir + claude_dir for back-compat), so consult
        # Settings directly. Drift detection on Cowork without a tagged
        # path can fall back to the next backstop poll, so a missing
        # session dir just returns None.
        from .archive_sync import archive_roots
        from .cowork_reader import find_cowork_session_dirs, remote_cowork_root
        for session_dir in find_cowork_session_dirs(
            get_settings().claude_desktop_app_dir / "local-agent-mode-sessions",
            remote_cowork_root(data_dir),
            uuid,
            archive_roots(data_dir, "cowork"),
        ):
            candidate = session_dir / "audit.jsonl"
            if fs_path(candidate).exists():
                return candidate
        return None

    # Desktop: by-org first, legacy flat last.
    by_org = data_dir / "by-org"
    if fs_path(by_org).exists():
        for org_dir in long_paths.iterdir(by_org):
            candidate = org_dir / f"{uuid}.json"
            if fs_path(candidate).exists():
                return candidate
    legacy = data_dir / f"{uuid}.json"
    if fs_path(legacy).exists():
        return legacy
    return None


def _enumerate_conversation_paths(store: Any) -> list[tuple[Path, str]]:
    """Stat-only enumeration of every on-disk conversation file.

    Returns ``[(path, source), ...]`` where ``source`` is a source id. NO
    content is loaded — we only need the file list and (later)
    ``os.stat`` for mtime.

    The ``discover()`` of each source adapter is the single source of
    truth for "what counts as a conversation file on disk."

    Cowork (2026-05-25): its adapter lists ``cowork_root / <deployment>/<org>/
    local_*/audit.jsonl``. Since Cowork's audit.jsonl shares the
    ``.jsonl`` extension with CC, the source tag in the returned
    tuple is LOAD-BEARING for :func:`_load_conversation_at` — that
    dispatcher routes on the tag, not the extension.
    """
    return [
        (p, adapter.descriptor().id)
        for adapter in get_adapters(store)
        for p in adapter.discover()
    ]


def _load_conversation_at(
    path: Path, store: Any, source: str | None = None
) -> dict[str, Any] | None:
    """Load a single conversation's full content from its on-disk path.

    Dispatches by SOURCE TAG (when provided), not by file extension —
    Cowork's ``audit.jsonl`` shares the ``.jsonl`` extension with CC,
    so extension-based dispatch would silently route Cowork through
    the CC reader and corrupt every Cowork session in the index.

    Source dispatch, through the ``load`` of the source adapter:
      * ``CLAUDE_COWORK`` → :func:`backend.cowork_reader.read_cowork_conversation`
        (reads ``path.parent`` since the Cowork reader takes the
        session directory, not the audit.jsonl path).
      * ``CLAUDE_CODE`` → :func:`backend.claude_code_reader.read_claude_code_conversation`
        (CC streaming format; also runs the
        ``cache_all_markers`` image-warm side effect).
      * ``CLAUDE_AI`` (or any unrecognized source) →
        :meth:`ConversationStore._load_conversation` (Desktop JSON;
        mtime-cached via FileCache).

    Back-compat: when ``source`` is ``None`` (legacy callers that
    weren't updated when the source-tag dispatch landed), we fall
    back to the pre-Cowork extension-based behavior. New call sites
    MUST pass the source tag explicitly.

    Returns ``None`` on read failure, and also for a file that holds no
    conversation (a 0-byte session, a Cowork session without a user
    turn). The drift callers pass a ``None`` to :func:`_note_unloadable`,
    which logs it once and makes later scans skip the file until it
    changes.
    """
    if source is None:
        source = "CLAUDE_CODE" if path.suffix.lower() == ".jsonl" else "CLAUDE_AI"
    adapter = get_adapter_or_none(source, store) or get_adapter("CLAUDE_AI", store)
    descriptor = adapter.descriptor()
    try:
        return adapter.load_for_index(path)
    except Exception:
        name = _INDEX_LOG_NAMES.get(descriptor.id, descriptor.short_label)
        logger.exception("search_index: failed to read %s %s", name, path)
        return None


#: Log text only: the name that the read-failure line used before the adapters.
_INDEX_LOG_NAMES = {"CLAUDE_CODE": "CC"}


def _cowork_sidecar_mtime(path: Path, source: str) -> float | None:
    """The mtime of the sidecar of a Cowork ``audit.jsonl``, or ``None``.

    ``None`` also for the other sources, and for a missing sidecar. The
    sidecar path matches ``cowork_reader.read_cowork_conversation``.
    Antigravity (issue #170): the conversation file is the summary snapshot
    ``conversations/<id>.json``, and its step log ``transcripts/<id>.jsonl``
    grows without a change of the snapshot, so the step log is its sidecar.
    Its ``subagents/<id>`` and ``messages/<id>`` folders count too (G7a): a
    message that only a sidecar holds changes no step log. The value is the
    sum of their mtimes, so a change of any one of them changes it.
    """
    if source == "ANTIGRAVITY":
        from .antigravity.subagents import sidecar_dirs
        from .sources.antigravity import transcript_of

        stamps = []
        for p in (transcript_of(path), *sidecar_dirs(path.parent.parent, path.stem)):
            try:
                stamps.append(fs_path(p).stat().st_mtime)
            except OSError:
                continue
        return sum(stamps) if stamps else None
    elif source == "CLAUDE_COWORK":
        sidecar = path.parent.with_suffix(".json")
    else:
        return None
    try:
        return fs_path(sidecar).stat().st_mtime
    except OSError:
        return None


def _note_unloadable(
    index: SearchIndex, path: Path, source: str, before: os.stat_result | None
) -> None:
    """Record a drifted file that loaded as nothing, and log it once.

    Some files hold no conversation: a 0-byte Claude Code session, or a
    remote Cowork task that was opened but never got a prompt (it holds only
    setup events, and the reader drops a session with no turns). Before
    2026-11-13 the drift scan listed each of them as changed on every pass,
    and every pass read them again. Now the scan skips such a file until its
    mtime or its size changes.

    Not recorded:

    * A file that changed during the read: the next pass reads it again.
    * A file that cannot be opened. The readers turn an ``OSError`` into "no
      entries", so a permission, a Windows lock, or "Too many open files"
      looks like an empty file. Those states pass, so the next pass tries
      again.
    """
    try:
        after = fs_path(path).stat()
    except OSError:
        return  # gone: the missing pass of the next scan handles it
    if before is None or (after.st_mtime, after.st_size) != (
        before.st_mtime,
        before.st_size,
    ):
        return
    mtime, size = after.st_mtime, after.st_size
    try:
        with open(fs_path(path), "rb"):
            pass
    except OSError as exc:
        if index._first_log_of(path, mtime, size):
            logger.info(
                "search_index: cannot load %s: cannot open it (%s); "
                "each pass tries again",
                path, exc,
            )
        return
    index._record_unloadable(path, mtime, size)
    if index._first_log_of(path, mtime, size):
        logger.info(
            "search_index: cannot load %s (%s, %d bytes): it holds no "
            "conversation; skipping it until the file changes",
            path, source, size,
        )


def _drift_first_scan(
    store: Any, index: SearchIndex
) -> tuple[list[tuple[Path, str]], list[Path]]:
    """Diff the live file set against ``indexed_files`` WITHOUT loading
    content. Returns ``(drifted_paths, missing_paths)``.

    ``drifted_paths``: paths whose mtime no longer matches the indexed
    row, OR which aren't in ``indexed_files`` at all (new files /
    first install), OR whose Cowork sidecar mtime no longer matches
    ``cowork_sidecar_mtimes``. A path that loaded as nothing at its current mtime
    and size is left out (see :func:`_note_unloadable`).

    ``missing_paths``: paths in ``indexed_files`` that no longer exist
    on disk. The caller deletes their rows via
    :meth:`SearchIndex.delete_by_path` (cleanup pass).

    Cost:
      * One ``os.stat`` per live path (~1 ms × 1,200 = 50–200 ms on
        SSD; possibly 1–2 s on slow network mounts).
      * One SELECT against ``indexed_files`` (full table dump into
        a Python dict) — 1.2k rows is ~10–30 ms.
      * One set diff for the missing pass.

    Threading:
      The SQL fetch goes through ``SearchIndex._read_indexed_files_map``,
      which uses the per-thread read connection (``threading.local``).
      Calling this helper from a watchdog Timer thread, an asyncio
      thread-pool thread, or the lifespan task all work; each thread
      gets its own SQLite handle on first call.

    Versus today's behavior (``get_all_conversations_raw`` walks every
    JSON/JSONL into memory): this drops warm-restart latency from
    ~10 s to ~100–300 ms.
    """
    live_paths_with_source = _enumerate_conversation_paths(store)
    live_set = {p for p, _ in live_paths_with_source}

    # Bulk-fetch the entire indexed_files table in one round-trip via
    # the per-thread read connection. The dict lookup below is O(1)
    # per live path and avoids the cross-thread sharing of _write_conn
    # that the old per-file needs_update() check had.
    indexed_mtimes = index._read_indexed_files_map()
    sidecar_mtimes = index._read_sidecar_mtimes_map()
    # Files that loaded as nothing at this mtime and size: skip them, or
    # every pass reads them again (see _note_unloadable).
    index._prune_unloadable({str(p) for p in live_set})
    unloadable = index._unloadable_map()

    # Carry the source tag through with each drifted path — Cowork
    # dispatch in _load_conversation_at depends on it (extension
    # collides with CC's .jsonl).
    drifted: list[tuple[Path, str]] = []
    for path, source in live_paths_with_source:
        try:
            st = fs_path(path).stat()
        except OSError:
            # File vanished between enumeration and stat; ignore — the
            # next backstop pass will pick up the deletion via the
            # missing-pass below (path won't appear in live_set).
            continue
        current_mtime = st.st_mtime
        indexed_mtime = indexed_mtimes.get(str(path))
        if (
            indexed_mtime is None
            or float(indexed_mtime) != float(current_mtime)
            # A Cowork title or archive change touches only the sidecar.
            or sidecar_mtimes.get(str(path)) != _cowork_sidecar_mtime(path, source)
        ):
            if unloadable.get(str(path)) == (float(current_mtime), int(st.st_size)):
                continue
            drifted.append((path, source))

    # Missing pass: any indexed_files row whose path is no longer on disk.
    missing: list[Path] = []
    for indexed_path_str in indexed_mtimes:
        indexed_path = Path(indexed_path_str)
        if indexed_path not in live_set:
            missing.append(indexed_path)

    return drifted, missing


def _check_free_space(index: SearchIndex) -> None:
    """Raise what SQLite raises on a full disk, while some space is left."""
    try:
        free = shutil.disk_usage(index.path.parent).free
    except OSError:
        return
    if free < MIN_FREE_BYTES:
        raise sqlite3.OperationalError("the disk is almost full: the search index does not grow")


def _disk_full(exc: sqlite3.Error) -> bool:
    return getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL


def build_full_index(
    store: Any,
    *,
    index: SearchIndex | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    stop: threading.Event | None = None,
) -> tuple[int, int]:
    """Walk every conversation and (re)populate the index.

    Idempotent — re-runs are no-ops for unchanged files because the
    drift-first scan returns an empty drifted set when ``indexed_files``
    is already in sync with disk.

    Returns ``(files_indexed, messages_indexed)``.

    Side effect: calls ``index.mark_ready()`` at the end so subsequent
    queries hit the index instead of falling back. The correctness
    invariant is that ``mark_ready()`` fires AFTER the drifted set has
    been absorbed, never before — otherwise FTS5 would serve stale
    rows between schema-rebuild and drift-absorption.

    ``stop``: optional cooperative-cancel flag. The lifespan sets it on
    server shutdown (Quit, Ctrl+C). The build checks it before each
    conversation and returns early with the counts so far. An early
    return does NOT call ``mark_ready()``: search keeps the linear-scan
    fallback, and the next startup's drift scan indexes the rest.
    Without the flag, a long first build kept the process alive after
    shutdown, because Python joins executor threads at exit.

    A full disk raises ``sqlite3.OperationalError``, also without
    ``mark_ready()``: a partial index would hide matches.
    """
    if index is None:
        index = get_search_index()
    if index is None:
        return (0, 0)

    if stop is not None and stop.is_set():
        return (0, 0)

    include_internal = include_internal_runs()
    index.prepare_drift(include_internal)
    drifted, missing = _drift_first_scan(store, index)

    # Cleanup pass first (cheap, no content reads).
    for path in missing:
        try:
            index.delete_by_path(path)
        except sqlite3.Error:
            logger.exception("search_index: cleanup-delete failed for %s", path)

    files_indexed = 0
    messages_indexed = 0
    total = len(drifted)
    for i, (path, source) in enumerate(drifted):
        if stop is not None and stop.is_set():
            logger.info(
                "search_index: build stopped at shutdown after %d of %d "
                "file(s); the next startup indexes the rest",
                i, total,
            )
            return files_indexed, messages_indexed
        _check_free_space(index)
        # Hunt #8 TOCTOU fix: check-read-check (see update_drifted_files
        # for the full rationale). Stat before AND after the read; if
        # the file was mutated during the read, skip the upsert so the
        # index never stamps stale content with a fresh mtime.
        try:
            st_before = fs_path(path).stat()
            mtime_before = st_before.st_mtime
        except OSError:
            st_before = mtime_before = None
        # Stat the sidecar before the read too: if it changes during the
        # read, the stored value differs from it, and the next pass retries.
        sidecar_mtime = _cowork_sidecar_mtime(path, source)
        conv = _load_conversation_at(path, store, source=source)
        if conv is None:
            _note_unloadable(index, path, source, st_before)
            if on_progress is not None:
                on_progress(i + 1, total)
            continue
        try:
            mtime_after = fs_path(path).stat().st_mtime
        except OSError:
            mtime_after = None
        # If we couldn't stat the file at all, fall back to 0.0 (legacy
        # behavior) — the file just disappeared and the next drift pass
        # will resolve via the cleanup branch.
        if mtime_before is None or mtime_after is None:
            mtime = 0.0
        elif mtime_before != mtime_after:
            logger.info(
                "search_index: file mtime drifted during initial-build "
                "read (%s → %s); skipping upsert, drift pass will retry: %s",
                mtime_before, mtime_after, path,
            )
            if on_progress is not None:
                on_progress(i + 1, total)
            continue
        else:
            mtime = mtime_before
        try:
            messages_indexed += index.upsert_conversation(
                conv, path, mtime, sidecar_mtime, include_internal, skip_if_current=True
            )
            files_indexed += 1
            index._forget_unloadable(path)
        except sqlite3.Error as exc:
            if _disk_full(exc):
                raise
            logger.exception("search_index: upsert failed for %s", path)
        if on_progress is not None:
            on_progress(i + 1, total)

    # Refresh query-planner statistics now that the inverted lists have
    # their final shape. Cheap (~ms on a small index; SQLite skips the
    # work for tables it deems already-analyzed) and pays back on every
    # search until the next big drift pass. Runs BEFORE mark_ready() so
    # the first query post-build sees fresh stats. (perf-polish A3.)
    try:
        index.run_pragma_optimize()
    except sqlite3.Error:
        logger.exception("search_index: PRAGMA optimize failed (non-fatal)")

    index.mark_ready()
    logger.info(
        "search_index: build complete: %d files / %d messages (drifted=%d, missing=%d)",
        files_indexed, messages_indexed, len(drifted), len(missing),
    )
    return files_indexed, messages_indexed


def update_drifted_files(
    store: Any,
    *,
    index: SearchIndex | None = None,
) -> int:
    """Re-index any file whose mtime no longer matches the indexed value.

    Also drops rows for files that have disappeared from disk (the
    cleanup pass). Returns the number of files re-indexed (does not
    count cleanup-only deletions).

    Thin wrapper over :func:`_drift_first_scan`. Cheap to call
    repeatedly — for unchanged files it does one ``os.stat`` per live
    path plus one ``SELECT`` against ``indexed_files`` and bails.
    Designed to be invoked from the watcher's event-driven and
    backstop-poll passes.
    """
    if index is None:
        index = get_search_index()
    if index is None:
        return 0

    include_internal = include_internal_runs()
    index.prepare_drift(include_internal)
    drifted, missing = _drift_first_scan(store, index)

    # Cleanup pass.
    for path in missing:
        try:
            index.delete_by_path(path)
        except sqlite3.Error:
            logger.exception("search_index: cleanup-delete failed for %s", path)

    updated = 0
    for path, source in drifted:
        _check_free_space(index)
        # Hunt #8 TOCTOU fix: check-read-check. Stat BEFORE the read so
        # the mtime we stamp into the index reflects the snapshot we
        # actually read, not a later one. If the file is mutated during
        # the read (CC appends a line between _load_conversation_at and
        # the upsert), the post-read stat will differ — skip this pass
        # and let the next drift fire pick up the post-race content.
        # Without this, the index would store stale content under a
        # fresh mtime and never re-detect the unread bytes.
        try:
            st_before = fs_path(path).stat()
        except OSError:
            continue
        mtime_before = st_before.st_mtime
        # Before the read, as in build_full_index.
        sidecar_mtime = _cowork_sidecar_mtime(path, source)
        conv = _load_conversation_at(path, store, source=source)
        if conv is None:
            _note_unloadable(index, path, source, st_before)
            continue
        try:
            mtime_after = fs_path(path).stat().st_mtime
        except OSError:
            continue
        if mtime_before != mtime_after:
            logger.info(
                "search_index: file mtime drifted during read (%s → %s); "
                "skipping upsert, next drift pass will retry: %s",
                mtime_before, mtime_after, path,
            )
            continue
        try:
            index.upsert_conversation(
                conv, path, mtime_before, sidecar_mtime, include_internal, skip_if_current=True
            )
            updated += 1
            index._forget_unloadable(path)
        except sqlite3.Error as exc:
            if _disk_full(exc):
                raise
            logger.exception("search_index: drift-upsert failed for %s", path)

    return updated
