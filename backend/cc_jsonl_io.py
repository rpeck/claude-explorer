"""Raw JSONL I/O for Claude Code conversations.

Owns the lowest-level reads against ``~/.claude/projects/**/*.jsonl``:
  * ``DEFAULT_CLAUDE_DIR`` — path constant.
  * ``parse_jsonl_file`` — full-file parse delegating to the orjson-backed
    helper in :mod:`backend.cache`.
  * ``discover_jsonl_files`` — generator that yields every top-level
    JSONL session file (excluding ``agent-*.jsonl`` sub-conversations).
  * ``read_conversation_summary_fast`` — streaming single-pass metadata
    reader used by the listing path.
  * ``LOGIC_VERSION`` — sha256(inspect.getsource(read_conversation_summary_fast))
    truncated to 16 hex chars, used to invalidate
    :class:`backend.summary_cache.SummaryCache` rows when the producer's
    body changes (whitespace and comments included — acceptable since a
    refactor that touches this function will always force a one-time
    cache rebuild on next startup).

Layering:
  * Imports from :mod:`backend.cc_message_transforms` for the pure text
    helpers (``_title_from_entry``, ``_is_system_message``,
    ``_extract_title_from_message``). These are stateless leaf functions
    that operate on already-parsed dicts; the import does not pull any
    other I/O machinery.
  * Imported by :mod:`backend.cc_agent_reader` for ``parse_jsonl_file``
    and by the facade :mod:`backend.claude_code_reader` for everything.

History (refactor B5, 2026-05-18): extracted from the 1540-line
monolithic ``backend.claude_code_reader``. The facade re-exports every
public symbol from this module so existing imports
(``from backend.claude_code_reader import discover_jsonl_files`` etc.)
keep working unchanged.
"""

from __future__ import annotations

import hashlib
import inspect
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import orjson

from . import long_paths
from .agent_session_io import parse_jsonl_file  # noqa: F401  re-export
from .cc_message_transforms import (
    _extract_title_from_message,
    _is_system_message,
    _title_from_entry,
    cc_session_uuid,
)
from .parsing import parse_datetime as _parse_datetime

# Default Claude directory
DEFAULT_CLAUDE_DIR = Path.home() / ".claude"


def read_conversation_summary_fast(jsonl_path: Path) -> dict[str, Any] | None:
    """Read metadata from a JSONL file for fast listing.

    Scans the entire file to:
    - Find first user/assistant entries for metadata
    - Count all user entries and unique assistant message IDs
    """
    latest_title: str | None = None  # Last non-empty title from any title row
    first_user = None
    first_real_user = None  # First user message that's not a system "Caveat" message
    first_assistant = None
    # A slash command in the newer system-row form is a turn too (#52), but
    # the counts stay those of the older reader.
    first_command = None
    first_timestamp = None
    # The latest timestamp of any row: the session's last activity.
    last_timestamp = None
    # Issue #93: the launcher, from the first row that names one.
    entrypoint = None

    # Message counting
    user_count = 0
    assistant_message_ids: set[str] = set()

    try:
        with open(long_paths.fs_path(jsonl_path), "rb") as f:  # Binary mode for orjson
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = orjson.loads(line)
                    entry_type = entry.get("type")

                    # Extract metadata from first occurrences
                    ts = entry.get("timestamp")
                    if ts and first_timestamp is None:
                        first_timestamp = ts
                    # Claude Code writes ISO-8601 UTC ("...Z") everywhere, so
                    # a string compare orders them without a parse per row.
                    if ts and (last_timestamp is None or ts > last_timestamp):
                        last_timestamp = ts
                    if entrypoint is None and isinstance(entry.get("entrypoint"), str) and entry["entrypoint"]:
                        entrypoint = entry["entrypoint"]

                    # Title-event rows (custom-title / agent-name / summary):
                    # last non-empty value wins. See `_TITLE_FIELD_BY_TYPE`.
                    title_candidate = _title_from_entry(entry)
                    if title_candidate:
                        latest_title = title_candidate

                    if entry_type == "user":
                        user_count += 1
                        if not first_user:
                            first_user = entry
                        # Track first real user message for title extraction
                        if not first_real_user and not _is_system_message(entry):
                            first_real_user = entry
                    elif entry_type == "assistant":
                        # Dedupe by message.id to handle streaming chunks
                        msg = entry.get("message", {})
                        msg_id = msg.get("id")
                        if msg_id:
                            assistant_message_ids.add(msg_id)
                        if not first_assistant:
                            first_assistant = entry
                    elif (
                        entry_type == "system"
                        and entry.get("subtype") == "local_command"
                        and not first_command
                    ):
                        first_command = entry

                except orjson.JSONDecodeError:
                    pass
    except OSError:
        return None

    # Hide only a session with no turns (AGENTS.md, guiding principle 1). A
    # session whose only turn is an assistant message still shows: before
    # 2026-11-14 the list hid it, but search found it.
    first_turn = first_user or first_assistant or first_command
    if not first_turn:
        return None

    # Build metadata - prefer the most recent title-event (custom-title /
    # agent-name / summary). Fall back to first-real-user truncation only
    # when no title rows exist (e.g. unrenamed sessions on older CC).
    name = latest_title
    if not name and first_real_user:
        name = _extract_title_from_message(first_real_user)

    if not name:
        name = jsonl_path.stem

    # Detect phantom sessions (local command artifacts with no real conversation)
    # A phantom session starts with "Caveat:" AND has no assistant responses
    is_phantom = (
        name.startswith("Caveat: The messages below were generated")
        and len(assistant_message_ids) == 0
    )

    session_id = cc_session_uuid(jsonl_path)
    cwd = first_turn.get("cwd", "")
    git_branch = first_turn.get("gitBranch", "")

    # Get model
    model = ""
    if first_assistant:
        msg = first_assistant.get("message", {})
        model = msg.get("model", "")

    # updated_at is the last row's time, not the file's mtime: Claude Code
    # writes rows without a timestamp (such as ``atis-latch``) into old
    # session files, which moves the mtime with no new activity. The
    # detail view (parse_jsonl_file) uses the last timestamp too.
    created_at = _parse_datetime(first_timestamp)
    updated_at = _parse_datetime(last_timestamp) if last_timestamp else created_at

    # Total messages = user messages + unique assistant responses
    message_count = user_count + len(assistant_message_ids)

    return {
        "uuid": session_id,
        "name": name,
        "summary": "",
        "model": model,
        "created_at": created_at.isoformat(),
        "updated_at": updated_at.isoformat(),
        "is_starred": False,
        "project_path": cwd,
        "git_branch": git_branch,
        "entrypoint": entrypoint,
        "source": "CLAUDE_CODE",
        "message_count": message_count,
        "human_message_count": user_count,
        "has_branches": False,
        "is_phantom": is_phantom,
    }


# Source-hash of the fast metadata reader. Bumps every time the function
# body changes (including whitespace + comments — acceptable since the
# function changes rarely and the trade-off is "never serve cached rows
# from an out-of-date producer"). Stored in
# ``conversation_summaries_meta.value`` and compared at lifespan startup;
# mismatch → :meth:`backend.summary_cache.SummaryCache.clear_on_logic_mismatch`
# wipes the cache table.
#
# inspect.getsource is stable for module-level functions in CPython
# (verified manually); if it ever returns something fragile we can fall
# back to a manually-maintained version string.
#
# Refactor note (B5, 2026-05-18): the constant moved here from
# ``backend.claude_code_reader`` alongside its hashed function. The
# move re-hashes the source (different physical file, but inspect.getsource
# returns only the function body) — in practice the hash IS stable across
# the move because inspect.getsource ignores enclosing module identity.
# Re-exported from the facade so the existing
# ``from backend.claude_code_reader import LOGIC_VERSION`` import path
# is preserved.
# The title helper is hashed too: its output is the cached list title (issue #91
# changed it for sessions that start with a message from another session).
# The last string is a manual bump: issue #46 P1-10 added the subagent counts
# to the list rows, and the ``subagent_cache`` table that a wipe also clears.
LOGIC_VERSION = hashlib.sha256(
    (inspect.getsource(read_conversation_summary_fast) + inspect.getsource(_extract_title_from_message)
     + "46-P1-10 subagent counts").encode()
).hexdigest()[:16]


def find_jsonl_files(claude_dir: Path, stem: str) -> list[Path]:
    """The files of :func:`discover_jsonl_files` with this stem, in the same order.

    Fast: it lists names. ``stem`` can come from a request: it is only compared
    with the listed names.
    """
    name = f"{stem}.jsonl"
    if not stem or name.startswith("agent-"):
        return []
    out = []
    try:
        for project_dir in long_paths.iterdir(claude_dir / "projects"):
            try:
                if name in os.listdir(long_paths.fs_path(project_dir)):
                    out.append(project_dir / name)
            except OSError:  # not a folder, or not readable
                continue
    except OSError:  # no projects folder
        pass
    return out


def discover_jsonl_files(claude_dir: Path = DEFAULT_CLAUDE_DIR) -> Iterator[Path]:
    """Find all JSONL session files in the Claude directory."""
    projects_dir = claude_dir / "projects"

    if not long_paths.fs_path(projects_dir).exists():
        return

    for project_dir in long_paths.iterdir(projects_dir):
        if not long_paths.fs_path(project_dir).is_dir():
            continue

        for jsonl_file in long_paths.glob(project_dir, "*.jsonl"):
            # Skip agent sub-conversations
            if jsonl_file.name.startswith("agent-"):
                continue
            yield jsonl_file
