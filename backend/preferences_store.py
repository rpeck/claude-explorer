"""Read ``preferences.json`` without FastAPI (issue #46, plan §9 H3).

The routers, the search index, the watcher, and the MCP server read the
preferences through this module, so the MCP bundle needs no FastAPI.
The writes stay in ``backend/routers/preferences.py``.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import orjson

from .config import get_settings

PREFS_VERSION = 1

#: The one internal-runs toggle (plan U-f, Q1): Claude Code ``acompact-*`` and
#: ``aside_question-*`` runs and Codex compact threads in search and MCP.
INTERNAL_RUNS_KEY = "includeInternalRuns"

_lock = threading.Lock()
#: ``(path, mtime_ns, size) -> data``: one read per change of the file.
_cache: tuple[tuple[str, int, int], dict[str, Any]] | None = None


def preferences_path() -> Path:
    """``~/.claude-explorer/preferences.json`` for the default data dir: the data dir's parent."""
    return get_settings().data_dir.parent / "preferences.json"


def read_blob() -> dict[str, Any]:
    """The versioned envelope ``{"version", "data"}``; empty data when missing or bad."""
    path = preferences_path()
    if not path.exists():
        return {"version": PREFS_VERSION, "data": {}}
    try:
        raw = orjson.loads(path.read_bytes())
    except (OSError, orjson.JSONDecodeError):
        return {"version": PREFS_VERSION, "data": {}}
    if not isinstance(raw, dict):
        return {"version": PREFS_VERSION, "data": {}}
    data = raw.get("data") if isinstance(raw.get("data"), dict) else {}
    version = raw.get("version") if isinstance(raw.get("version"), int) else PREFS_VERSION
    return {"version": version, "data": data}


def _data() -> dict[str, Any]:
    global _cache
    path = preferences_path()
    try:
        st = path.stat()
    except OSError:
        return {}
    key = (str(path), st.st_mtime_ns, st.st_size)
    with _lock:
        if _cache is not None and _cache[0] == key:
            return _cache[1]
    data = read_blob()["data"]
    with _lock:
        _cache = (key, data)
    return data


def include_internal_runs(data: dict[str, Any] | None = None) -> bool:
    """The internal-runs toggle: only a JSON ``true`` turns it on (default off)."""
    return (data if data is not None else _data()).get(INTERNAL_RUNS_KEY) is True
