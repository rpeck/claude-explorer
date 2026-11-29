"""Signing keys of the machines (D2): this machine's key, and the keys it trusts.

Every machine signs its bundles and its shared-folder data with an Ed25519
key (S1). The private key is ``~/.claude-explorer/machine-key.pem`` and
never leaves this machine: not into ``data_dir``, a bundle, the shared
folder, a log line, the API, or MCP.

The first signed data from another machine records its key in
``~/.claude-explorer/machine-keys.json`` (S4), a local file like the key.
Data with another key is accepted with a warning, unless the user paired
the machine with "Require this key"; then it is refused.

The MCP closure imports this module through ``backend.machines``, so
``cryptography`` stays inside the functions.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from backend.archive_sync import MACHINE_ID_RE, ArchiveLock, _read_meta
from backend.config import canonical_home_dir
from backend.long_paths import error_text, fs_path
from fetcher.atomic import atomic_write_bytes

log = logging.getLogger(__name__)

KEY_FILE = "machine-key.pem"
TRUST_FILE = "machine-keys.json"
#: The rollback times (A2, B2): per machine and kind, the fingerprint and ``created`` of the newest accepted data.
TIMES_FILE = "machine-times.json"
SIGNATURE_VERSION = 1
ALGORITHM = "ed25519"
PUBLIC_KEY_BYTES = 32
SIGNATURE_BYTES = 64
#: B2: signed data whose ``created`` is further ahead of this machine's clock is refused.
MAX_AHEAD = timedelta(hours=24)
#: The two kinds of signed data, each with its own rollback time (A2).
TimeKind = Literal["shared", "bundle"]
#: 16 groups of 4 hex characters.
FINGERPRINT_RE = re.compile(r"[0-9a-f]{4}(?:-[0-9a-f]{4}){15}")


def fingerprint(public_key: bytes) -> str:
    """The fingerprint of a raw public key: SHA-256 as 16 groups of 4 hex characters."""
    digest = hashlib.sha256(public_key).hexdigest()
    return "-".join(digest[i:i + 4] for i in range(0, len(digest), 4))


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def unb64(text: object, size: int) -> bytes | None:
    """The bytes of a base64 string of exactly ``size`` bytes, else None."""
    if not isinstance(text, str) or len(text) > 4 * size:
        return None
    try:
        data = base64.b64decode(text.strip(), validate=True)
    except (binascii.Error, ValueError):
        return None
    return data if len(data) == size else None


def unb64_max(text: object, max_size: int) -> bytes | None:
    """The bytes of a base64 string of at most ``max_size`` bytes, else None."""
    if not isinstance(text, str) or len(text) > 4 * ((max_size + 2) // 3):
        return None
    try:
        data = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return None
    return data if len(data) <= max_size else None


# --- S1: this machine's key ---------------------------------------------------


def key_path() -> Path:
    # Not in data_dir: a shared data folder must not give two machines one key.
    return canonical_home_dir() / KEY_FILE


# (path, mtime_ns, size) -> (private key, raw public key); every signature asks.
_key_cache: tuple[tuple[str, int, int], Any, bytes] | None = None


def _raw_public(key: Any) -> bytes:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    return key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def _load(path: Path) -> tuple[Any, bytes] | None:
    """The key in ``path``; None when the file is missing or holds no Ed25519 key."""
    global _key_cache
    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    try:
        st = fs_path(path).stat()
        stamp = (str(path), st.st_mtime_ns, st.st_size)
        hit = _key_cache
        if hit is not None and hit[0] == stamp:
            return hit[1], hit[2]
        data = fs_path(path).read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        log.warning("cannot read the machine key file %s: %s; a new key replaces it when one is needed", path, error_text(exc))
        return None
    try:
        key = load_pem_private_key(data, password=None)
    except (ValueError, TypeError, UnsupportedAlgorithm):
        # Never the bytes of the file in a message.
        log.warning("the machine key file %s holds no valid key; a new key replaces it when one is needed", path)
        return None
    if not isinstance(key, Ed25519PrivateKey):
        log.warning("the machine key file %s holds no Ed25519 key; a new key replaces it when one is needed", path)
        return None
    public = _raw_public(key)
    _key_cache = (stamp, key, public)
    return key, public


def signing_key(*, create: bool = True) -> tuple[Any, bytes] | None:
    """``(private key, raw public key)`` of this machine; with ``create``, made on first need.

    A missing or unreadable key file gives a new key (the old fingerprint
    is gone, and other machines see a key change). Raises ``OSError``
    when a new key cannot be written; ``None`` without ``create``.
    """
    path = key_path()
    found = _load(path)
    if found is not None or not create:
        return found
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import (
        Encoding,
        NoEncryption,
        PrivateFormat,
    )

    lock = ArchiveLock(path.with_name(path.name + ".lock"))
    if not lock.acquire(5.0):
        raise OSError(f"another process is writing {path}")
    try:
        found = _load(path)  # another process can have made it
        if found is not None:
            return found
        key = Ed25519PrivateKey.generate()
        pem = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
        fs_path(path.parent).mkdir(parents=True, exist_ok=True)
        # mkstemp makes the temp file with mode 0600, and the rename keeps it.
        atomic_write_bytes(fs_path(path), pem)
        if os.name != "nt":
            os.chmod(fs_path(path), 0o600)
        log.info("made a new machine signing key, fingerprint %s", fingerprint(_raw_public(key)))
    finally:
        lock.release()
    found = _load(path)
    if found is None:
        raise OSError(f"cannot read the new machine key file {path}")
    return found


def own_fingerprint(*, create: bool = True) -> str | None:
    """This machine's fingerprint; None when there is no key (and none can be made)."""
    try:
        found = signing_key(create=create)
    except OSError as exc:
        log.warning("cannot make the machine signing key: %s", error_text(exc))
        return None
    return fingerprint(found[1]) if found else None


def sign(message: bytes) -> tuple[bytes, bytes]:
    """``(raw public key, signature)`` of ``message`` with this machine's key (made on first need)."""
    found = signing_key(create=True)
    assert found is not None
    key, public = found
    return public, key.sign(message)


def verify(public_key: bytes, signature: bytes, message: bytes) -> bool:
    """True when ``signature`` is a valid Ed25519 signature of ``message`` by ``public_key``."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, message)
    except (InvalidSignature, ValueError):
        return False
    return True


# --- S4: the keys of the other machines ----------------------------------------


def trust_path() -> Path:
    # Local to this machine: never in data_dir or the shared folder.
    return canonical_home_dir() / TRUST_FILE


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _valid_entry(entry: object) -> bool:
    if not isinstance(entry, dict):
        return False
    fp, pub = entry.get("fingerprint"), entry.get("public_key")
    if not isinstance(fp, str) or unb64(pub, PUBLIC_KEY_BYTES) is None:
        return False
    return fingerprint(unb64(pub, PUBLIC_KEY_BYTES) or b"") == fp


def load_trust() -> dict[str, dict[str, Any]]:
    """``{machine id: entry}`` of the trust file; a bad entry is left out. Never raises."""
    data = _read_meta(trust_path()) or {}
    out = {}
    for mid, entry in data.items():
        if MACHINE_ID_RE.fullmatch(mid) and _valid_entry(entry):
            changed = entry.get("changed")
            if not (isinstance(changed, dict) and isinstance(changed.get("fingerprint"), str)):
                changed = None
            out[mid] = {**entry, "require": entry.get("require") is True, "changed": changed}
    return out


def _save_trust(data: dict[str, dict[str, Any]]) -> None:
    path = trust_path()
    fs_path(path.parent).mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(fs_path(path), (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))


class _TrustLock:
    """The lock around a read and a write of the trust file (the server and the watcher)."""

    def __enter__(self) -> None:
        path = trust_path()
        self._lock = ArchiveLock(path.with_name(path.name + ".lock"))
        if not self._lock.acquire(10.0):
            raise OSError(f"another process is writing {path}")

    def __exit__(self, *exc: object) -> None:
        self._lock.release()


@dataclass
class KeyCheck:
    """The answer of the trust rule for one piece of signed data."""

    accepted: bool
    fingerprint: str
    #: The key-change warning (accepted with another key), else None.
    warning: str | None = None
    #: Why the data is refused (``accepted`` False), else None.
    refusal: str | None = None


def change_warning(label: str, old: str, new: str) -> str:
    return (f"The signing key of {label} changed (old {old}, new {new}). If you did not reinstall "
            f"Explorer on that machine, someone else may have sent this data.")


def refusal_text(label: str, required: str, got: str) -> str:
    return (f"Explorer refused data from {label}: it has another signing key ({got}) than the key "
            f"you require ({required}). If you reinstalled Explorer on {label}, pair again in the "
            f"Machines dialog.")


def check_key(mid: str, public_key: bytes, label: str) -> KeyCheck:
    """S4: accept or refuse signed data from machine ``mid``; record what the rule saw.

    First data records the key. The same key is accepted. Another key is
    accepted with a warning (the new key replaces the old one, and
    ``changed`` keeps the old fingerprint), or, with ``require``, refused
    (``changed`` keeps the refused key, so that pairing can accept it).
    """
    fp = fingerprint(public_key)
    with _TrustLock():
        data = load_trust()
        entry = data.get(mid)
        if entry is None:
            data[mid] = {"fingerprint": fp, "public_key": b64(public_key), "first_seen": _now(),
                         "require": False, "changed": None}
            _save_trust(data)
            return KeyCheck(True, fp)
        if entry["fingerprint"] == fp:
            return KeyCheck(True, fp)
        if entry["require"]:
            changed = entry.get("changed")
            if not changed or changed.get("fingerprint") != fp:
                entry["changed"] = {"fingerprint": fp, "seen": _now(), "public_key": b64(public_key)}
                _save_trust(data)
            return KeyCheck(False, fp, refusal=refusal_text(label, entry["fingerprint"], fp))
        old = entry["fingerprint"]
        # The old public key stays, so that pairing can go back to it (B2).
        entry.update(fingerprint=fp, public_key=b64(public_key),
                     changed={"fingerprint": old, "seen": _now(), "public_key": entry["public_key"]})
        _save_trust(data)
        _keep_times_of(mid, fp)
        return KeyCheck(True, fp, warning=change_warning(label, old, fp))


def older_key_check(mid: str, public_key: bytes, label: str) -> KeyCheck:
    """B3: the trust rule for data that is older than data already accepted; it changes no record.

    The recorded key is accepted. Another key is refused with ``require``,
    and else accepted without a warning: older data never changes the key.
    """
    fp = fingerprint(public_key)
    entry = load_trust().get(mid)
    if entry is None or entry["fingerprint"] == fp or not entry["require"]:
        return KeyCheck(True, fp)
    return KeyCheck(False, fp, refusal=refusal_text(label, entry["fingerprint"], fp))


# --- A2, B2: the rollback times ------------------------------------------------------


def _times_path() -> Path:
    # Local to this machine, like the trust file.
    return canonical_home_dir() / TIMES_FILE


def _load_times() -> dict[str, dict[str, Any]]:
    data = _read_meta(_times_path()) or {}
    return {k: v for k, v in data.items() if MACHINE_ID_RE.fullmatch(k) and isinstance(v, dict)}


def _save_times(data: dict[str, dict[str, Any]]) -> None:
    path = _times_path()
    fs_path(path.parent).mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(fs_path(path), (json.dumps(data, indent=2) + "\n").encode("utf-8"))


def _times_by_key(times: object, kind: TimeKind) -> dict[str, datetime]:
    """``{fingerprint: newest accepted created}`` of one kind; bad records are left out."""
    recs = times.get(kind) if isinstance(times, dict) else None
    out = {}
    for fp, value in (recs.items() if isinstance(recs, dict) else []):
        try:
            when = datetime.fromisoformat(value) if isinstance(value, str) else None
        except ValueError:
            when = None
        if isinstance(fp, str) and when is not None and when.tzinfo:
            out[fp] = when
    return out


def _keep_times_of(mid: str, fp: str) -> None:
    """B2: drop the rollback times of ``mid`` that another key signed (a key change, or a pairing).

    The caller holds the trust lock.
    """
    data = _load_times()
    times = data.get(mid)
    if not times:
        return
    kept = {k: {f: t for f, t in v.items() if f == fp} for k, v in times.items() if isinstance(v, dict)}
    if kept != times:
        data[mid] = kept
        _save_times(data)


def time_check(mid: str, kind: TimeKind, public_key: bytes,
               created: datetime) -> Literal["ok", "future", "older", "older_key"]:
    """A2, B2, B3: the time rule for signed data of ``kind`` from ``mid``, before the trust rule.

    - ``future``: ``created`` is over MAX_AHEAD past this machine's clock.
    - ``older`` (B2, a rollback): before the newest accepted data that the same key signed.
    - ``older_key`` (B3, clarification 2): another key than the recorded one, before the
      newest accepted data of the recorded key. Such data is not skipped, but it never
      changes the recorded key and follows the older-data rules.
    - else ``ok``. The same ``created`` is ``ok``: the data has not changed.

    A key change or a pairing drops the times of the other keys, so a time
    that another key signed cannot lock the real machine out after you pair it.
    """
    if created > datetime.now(UTC) + MAX_AHEAD:
        return "future"
    fp = fingerprint(public_key)
    times = _load_times().get(mid)
    own = _times_by_key(times, kind).get(fp)
    if own is not None and created < own:
        return "older"
    entry = load_trust().get(mid)
    if entry is not None and entry["fingerprint"] != fp:
        recorded = [t for k in ("shared", "bundle") if (t := _times_by_key(times, k).get(entry["fingerprint"]))]
        if recorded and created < max(recorded):
            return "older_key"
    return "ok"


def record_time(mid: str, kind: TimeKind, public_key: bytes, created: datetime) -> None:
    """Record ``created`` for the key of accepted data of ``kind`` from ``mid`` (after :func:`check_key`)."""
    fp = fingerprint(public_key)
    with _TrustLock():
        data = _load_times()
        times = data.get(mid) if isinstance(data.get(mid), dict) else {}
        last = _times_by_key(times, kind).get(fp)
        if last is not None and created <= last:
            return
        recs = times.get(kind) if isinstance(times.get(kind), dict) else {}
        data[mid] = {**times, kind: {**recs, fp: created.isoformat()}}
        _save_times(data)


class TrustConflict(Exception):
    """A pairing with a fingerprint that the trust rule would not accept (HTTP 409)."""


def set_trust(mid: str, *, require: bool, shown_fingerprint: str) -> dict[str, Any]:
    """Pairing: save ``require`` for machine ``mid``, and clear ``changed``.

    ``shown_fingerprint`` is the fingerprint the user compared. It must be
    the recorded key, or the key in ``changed`` (the refused new key, or the
    old key that an accepted change replaced), which pairing then accepts;
    else :class:`TrustConflict`, so that a stale dialog cannot pair a key the
    user did not see. The rollback times of other keys are dropped (B2).
    """
    if not MACHINE_ID_RE.fullmatch(mid or ""):
        raise ValueError("not a machine id")
    if not FINGERPRINT_RE.fullmatch(shown_fingerprint or ""):
        raise ValueError("a fingerprint is 16 groups of 4 hex characters")
    with _TrustLock():
        data = load_trust()
        entry = data.get(mid)
        if entry is None:
            raise TrustConflict("No signed data from this machine yet, so there is no key to pair.")
        changed = entry.get("changed")
        if changed and changed.get("fingerprint") == shown_fingerprint:
            public = unb64(changed.get("public_key"), PUBLIC_KEY_BYTES)
            if public is None or fingerprint(public) != shown_fingerprint:
                raise TrustConflict("The changed key is not on record; wait for its data and pair again.")
            entry.update(fingerprint=shown_fingerprint, public_key=b64(public))
        elif entry["fingerprint"] != shown_fingerprint:
            raise TrustConflict("This fingerprint is not the key that Explorer has for this machine. "
                                "Open the Machines dialog again and compare the fingerprints.")
        entry.update(require=require, changed=None)
        _save_trust(data)
        _keep_times_of(mid, shown_fingerprint)
        return entry


def trust_view(entry: dict[str, Any] | None) -> dict[str, Any]:
    """The fields of the trust entry that the API shows (no public key)."""
    if entry is None:
        return {"fingerprint": None, "require_key": False, "key_changed": None}
    changed = entry.get("changed")
    return {
        "fingerprint": entry["fingerprint"],
        "require_key": entry["require"],
        "key_changed": {"fingerprint": changed["fingerprint"], "seen": changed.get("seen")} if changed else None,
    }


__all__ = [
    "ALGORITHM",
    "FINGERPRINT_RE",
    "KeyCheck",
    "TrustConflict",
    "check_key",
    "older_key_check",
    "record_time",
    "time_check",
    "fingerprint",
    "key_path",
    "load_trust",
    "own_fingerprint",
    "set_trust",
    "sign",
    "signing_key",
    "trust_path",
    "trust_view",
    "verify",
]
