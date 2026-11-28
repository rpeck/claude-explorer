"""``POST /api/write-consent/cloud-sync``: allow writes in a cloud-synced folder.

Plan D13 and §4.3: no Explorer writer puts data into a cloud-sync folder
until the user opts in. The UI calls this route only after the last step
of its consent dialog. The route writes ``allow_writes_in_cloud_sync`` into
``~/.claude-explorer/config.json``, with the resolved ``data_dir`` as its
value, so a moved folder closes the gate again. To revoke, delete the key.

The request must name the folder and the provider that detection finds
now, so a stale dialog cannot allow another folder. It follows the
``POST /api/shutdown`` rules: a custom header (which needs a preflight that
the server never answers) and an Origin check against the Host guard's
allowlist. A corrupt config refuses the write (503).
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel

from fetcher.atomic import atomic_write_bytes

from ..cloud_sync import detect_cloud_sync
from ..config import Settings, canonical_home_dir, get_settings, legacy_home_dir
from ..deps import refuse_if_config_corrupt
from ..long_paths import fs_path, real_path
from ..write_gate import (
    cloud_sync_block,
    cloud_sync_message,
    cloud_synced_target,
    same_path,
)
from .shutdown import _origin_allowed

router = APIRouter()

ACTION_HEADER_VALUE = "allow-cloud-sync-writes"


def refuse_if_cloud_sync_gate() -> None:
    """Plan D13: refuse a writer route (409) while the cloud-sync gate is closed.

    A fetch refuses before any network call. The message names the folder
    and the provider. Put it after ``refuse_if_config_corrupt``.

    It reads the config again, as ``run_archive_syncs`` does. A config that
    broke since the cached read gets the corrupt-config 503, because a
    corrupt config always wins over the cloud gate.
    """
    get_settings.cache_clear()
    settings = refuse_if_config_corrupt(get_settings())
    block = cloud_sync_block(settings)
    if block is not None:
        raise HTTPException(status_code=409, detail=cloud_sync_message(block))


class CloudSyncConsent(BaseModel):
    #: The resolved data directory that the dialog showed.
    data_dir: str
    #: The provider name that the dialog showed and the user typed.
    provider: str


def _read_config() -> dict:
    """The keys of the config that ``Settings`` read: canonical, then legacy."""
    for path in (canonical_home_dir() / "config.json", legacy_home_dir() / "config.json"):
        if fs_path(path).exists():
            data = json.loads(fs_path(path).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    return {}


def write_config_key(key: str, value: object) -> None:
    """Set (or, with ``None``, delete) one key of the canonical ``config.json``."""
    config = _read_config()
    if value is None:
        config.pop(key, None)
    else:
        config[key] = value
    path = canonical_home_dir() / "config.json"
    fs_path(path.parent).mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(fs_path(path), (json.dumps(config, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    get_settings.cache_clear()


@router.post(
    "/write-consent/cloud-sync",
    summary="Allow Claude Explorer to write in a cloud-synced data folder",
    responses={
        400: {"description": "The data folder is not cloud-synced"},
        403: {"description": "Missing action header, or a cross-origin request"},
        409: {"description": "The folder or the provider differs from the current detection"},
        503: {"description": "Config file is corrupt; refuse to write"},
    },
)
async def allow_cloud_sync_writes(
    body: CloudSyncConsent,
    request: Request,
    x_claude_explorer_action: str | None = Header(default=None),
    settings: Settings = Depends(refuse_if_config_corrupt),
) -> dict[str, str]:
    if x_claude_explorer_action != ACTION_HEADER_VALUE:
        raise HTTPException(
            status_code=403,
            detail=f"Missing header X-Claude-Explorer-Action: {ACTION_HEADER_VALUE}.",
        )
    if not _origin_allowed(request.headers.get("origin"), request.headers.get("host")):
        raise HTTPException(status_code=403, detail="Cross-origin consent refused.")

    target = cloud_synced_target(settings)
    if target is None:
        raise HTTPException(status_code=400, detail="The data folder is not cloud-synced.")
    provider, folder = target
    if not same_path(body.data_dir, settings.data_dir) or body.provider.casefold() != provider.casefold():
        raise HTTPException(
            status_code=409,
            detail=f"The data folder is now {settings.data_dir}, synced by {provider} ({folder}). "
            "Open the dialog again.",
        )

    allowed = real_path(settings.data_dir)
    write_config_key("allow_writes_in_cloud_sync", allowed)
    return {"allow_writes_in_cloud_sync": allowed}


SHARED_ACTION_HEADER_VALUE = "allow-shared-archive-writes"


class SharedArchiveConsent(BaseModel):
    #: The shared sync folder that the dialog showed.
    shared_archive_dir: str
    #: The provider name that the dialog showed.
    provider: str


@router.post(
    "/write-consent/shared-archive",
    summary="Allow Claude Explorer to write in a cloud-synced shared sync folder (#92)",
    responses={
        400: {"description": "No shared folder, or it is not cloud-synced"},
        403: {"description": "Missing action header, or a cross-origin request"},
        409: {"description": "The folder or the provider differs from the current detection"},
        503: {"description": "Config file is corrupt; refuse to write"},
    },
)
async def allow_shared_archive_writes(
    body: SharedArchiveConsent,
    request: Request,
    x_claude_explorer_action: str | None = Header(default=None),
    settings: Settings = Depends(refuse_if_config_corrupt),
) -> dict[str, str]:
    if x_claude_explorer_action != SHARED_ACTION_HEADER_VALUE:
        raise HTTPException(
            status_code=403,
            detail=f"Missing header X-Claude-Explorer-Action: {SHARED_ACTION_HEADER_VALUE}.",
        )
    if not _origin_allowed(request.headers.get("origin"), request.headers.get("host")):
        raise HTTPException(status_code=403, detail="Cross-origin consent refused.")
    shared = settings.shared_archive_dir
    provider = detect_cloud_sync(shared) if shared is not None else None
    if shared is None or provider is None:
        raise HTTPException(status_code=400, detail="The shared folder is not set or not cloud-synced.")
    if not same_path(body.shared_archive_dir, shared) or body.provider.casefold() != provider.casefold():
        raise HTTPException(
            status_code=409,
            detail=f"The shared folder is now {shared}, synced by {provider}. Open the dialog again.",
        )
    allowed = real_path(shared)
    write_config_key("allow_writes_in_shared_archive", allowed)
    return {"allow_writes_in_shared_archive": allowed}
