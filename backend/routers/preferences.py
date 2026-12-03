"""Preferences router (P3a).

Per-user preferences blob, persisted as a single JSON file under
``~/.claude-explorer/preferences.json``. Versioned envelope so we can evolve
the schema without breaking existing installs:

    {"version": 1, "data": {"theme": "dark", "keyboardMode": "vim", ...}}

PATCH is the primary write path used by the frontend: it deep-merges (top-
level overwrite per key) into the existing data so unrelated keys are
preserved when a single setting is toggled. PUT replaces the whole blob and
is exposed for completeness / future use.
"""

from __future__ import annotations

import threading
from typing import Any

import orjson
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from fetcher.atomic import atomic_write_bytes
from fetcher.credentials import harden_path_permissions

from .. import preferences_store
from ..config import get_settings
from ..deps import refuse_if_config_corrupt
from ..preferences_store import PREFS_VERSION
from .write_consent import refuse_if_cloud_sync_gate

router = APIRouter(prefix="/preferences", tags=["preferences"])

# In-process lock that guards the read-modify-write window for PATCH/PUT.
# A single backend process is the deployment model, so a threading.Lock
# is sufficient and simpler than fcntl.flock.
_write_lock = threading.Lock()

# The reads live in the FastAPI-free ``backend.preferences_store`` (plan §9 H3).
_resolve_path = preferences_store.preferences_path
_read_blob = preferences_store.read_blob


def _write_atomic(blob: dict[str, Any]) -> None:
    path = _resolve_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(
        path, orjson.dumps(blob, option=orjson.OPT_INDENT_2 | orjson.OPT_APPEND_NEWLINE)
    )
    # Windows ignores mode bits, so route through the shared helper that also
    # sets an NTFS ACL there. On POSIX the temp file is already 0o600.
    harden_path_permissions(path)


def _reindex_if_toggle_changed(before: bool, data: dict[str, Any]) -> None:
    """A change of the internal-runs toggle starts a drift pass, which adds or
    removes the internal-run rows (plan P1-28, §9 H3). Queries filter at once."""
    if preferences_store.include_internal_runs(data) != before:
        from .. import cc_watcher

        cc_watcher._schedule_drift(get_settings().data_dir)


class PreferencesEnvelope(BaseModel):
    version: int = Field(default=PREFS_VERSION)
    data: dict[str, Any] = Field(default_factory=dict)


class PreferencesWrite(BaseModel):
    # ``extra='forbid'`` turns a typo'd top-level field (e.g. a frontend bug
    # writing ``themee`` at the root instead of inside ``data``) into a 422
    # at the wire boundary instead of a silent no-op write. The ``data``
    # field itself stays ``dict[str, Any]`` so unknown KEYS INSIDE ``data``
    # keep working — forward-compat for future preference keys is preserved
    # while the envelope shape is locked. See
    # ``test_preferences.test_patch_preferences_{unknown,typo}_field_returns_422``.
    model_config = ConfigDict(extra="forbid")

    data: dict[str, Any] = Field(default_factory=dict)


@router.get(
    "",
    response_model=PreferencesEnvelope,
    summary="Get the full preferences blob (versioned envelope)",
)
async def get_preferences() -> PreferencesEnvelope:
    blob = _read_blob()
    return PreferencesEnvelope(version=blob["version"], data=blob["data"])


@router.put(
    "",
    response_model=PreferencesEnvelope,
    summary="Replace the whole preferences blob",
    # Layer 2 of PLANS/2026.05.18-config-corruption-safe-mode.md:
    # refuse writes when config.json is corrupt. GET is unchanged.
    dependencies=[Depends(refuse_if_config_corrupt), Depends(refuse_if_cloud_sync_gate)],
)
async def put_preferences(payload: PreferencesWrite) -> PreferencesEnvelope:
    if not isinstance(payload.data, dict):
        raise HTTPException(status_code=400, detail="`data` must be an object")
    with _write_lock:
        before = preferences_store.include_internal_runs(_read_blob()["data"])
        blob = {"version": PREFS_VERSION, "data": dict(payload.data)}
        _write_atomic(blob)
    _reindex_if_toggle_changed(before, blob["data"])
    return PreferencesEnvelope(version=blob["version"], data=blob["data"])


@router.patch(
    "",
    response_model=PreferencesEnvelope,
    summary="Top-level merge into existing preferences blob (per-key overwrite)",
    # See put_preferences for Layer-2 gate rationale.
    dependencies=[Depends(refuse_if_config_corrupt), Depends(refuse_if_cloud_sync_gate)],
)
async def patch_preferences(payload: PreferencesWrite) -> PreferencesEnvelope:
    if not isinstance(payload.data, dict):
        raise HTTPException(status_code=400, detail="`data` must be an object")
    with _write_lock:
        existing = _read_blob()
        merged: dict[str, Any] = dict(existing.get("data", {}))
        # Top-level overwrite per key — nested objects are values, not merge
        # targets, per the P3a spec.
        for k, v in payload.data.items():
            merged[k] = v
        blob = {"version": PREFS_VERSION, "data": merged}
        _write_atomic(blob)
    _reindex_if_toggle_changed(preferences_store.include_internal_runs(existing["data"]), merged)
    return PreferencesEnvelope(version=blob["version"], data=blob["data"])
