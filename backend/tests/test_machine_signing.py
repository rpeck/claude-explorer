"""D2 (issue #92): signed bundles and signed shared-folder data.

Contract: ``_orchestration/D2-SIGNING.md`` S1 to S4 (the data paths; the
routes and the CLI are in ``test_machine_trust_routes.py``).

- **S1:** each machine has an Ed25519 key in
  ``~/.claude-explorer/machine-key.pem`` (PKCS#8 PEM, 0600). Its fingerprint
  is the SHA-256 of the raw 32-byte public key, as 16 groups of 4 lowercase
  hex characters joined by "-".
- **S2:** ``export_bundle`` adds ``machines/<id>/signature.json``; the signed
  message is ``b"CEXB-SIG1\\n" + sha256(manifest.json) + sha256(machine.json)``.
  ``import_bundle`` refuses ``unsigned``, ``bad_signature``, ``key_refused``
  before any write. ``ImportResult`` gains ``fingerprint`` and ``key_warning``.
- **S3 with amendment A1** (``D2-SIGNING-AMEND-1.md``): each push writes one
  file, ``signed-manifest.json``: ``{"version": 2, "algorithm": "ed25519",
  "public_key", "manifest": <base64 of the manifest bytes>, "signature"}``, the
  signature of ``b"CESF-SIG2\\n" + sha256(manifest bytes)``. No ``.sig`` file.
  The pull copies only files that the manifest lists, with their size and hash.
- **A2:** no rollback. An older shared manifest (by ``created``) copies nothing,
  with one warning; an older bundle never replaces a ``.json`` file of the
  archive (the older file goes to a revision), and its ``.jsonl`` still comes in.
- **S4:** ``~/.claude-explorer/machine-keys.json`` records the first key of each
  machine; another key is accepted with a warning (``require`` false) or refused.

Every test that fails on the code before D2 is a strict xfail with the reason
"D2 signing". Synthetic data and tmp homes only (``_machines_env``).
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import stat
import sys
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from backend.tests._machines_env import (
    World,
    bundle_manifest,
    bundle_members,
    cc_entries,
    fs_rglob,
    line,
    make_world,
    member_of,
    tree,
)

D2 = pytest.mark.xfail(strict=True, reason="D2 signing")

KEY_FILE = "machine-key.pem"
TRUST_FILE = "machine-keys.json"
SIG_FILE = "signature.json"
SF_MANIFEST = "signed-manifest.json"
SF_SIG = "signed-manifest.sig"  # A1: never written; the pull ignores one
FP_RE = re.compile(r"[0-9a-f]{4}(?:-[0-9a-f]{4}){15}")
B_LABEL = "Work laptop"

S1 = "d2d2d2d2-0000-4000-8000-000000000001"
S2 = "d2d2d2d2-0000-4000-8000-000000000002"
S3 = "d2d2d2d2-0000-4000-8000-000000000003"
W1 = "signedoneword"
W2 = "signedtwoword"
W3 = "signedthreeword"
PASS = "synthetic signing pass"
H = {"X-Claude-Explorer-Action": "machines"}


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    with make_world(tmp_path, monkeypatch) as w:
        yield w


# ---------------------------------------------------------------------------
# Keys, fingerprints, and signatures, computed here from the contract
# ---------------------------------------------------------------------------


def fingerprint_of(raw_public: bytes) -> str:
    digest = hashlib.sha256(raw_public).hexdigest()
    return "-".join(digest[i : i + 4] for i in range(0, 64, 4))


def key_path(m: Any) -> Path:
    return m.explorer_home / KEY_FILE


def private_key(m: Any) -> Any:
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    return load_pem_private_key(key_path(m).read_bytes(), password=None)


def raw_public(priv: Any) -> bytes:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    return priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def raw_private(priv: Any) -> bytes:
    from cryptography.hazmat.primitives.serialization import (
        Encoding,
        NoEncryption,
        PrivateFormat,
    )

    return priv.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())


def fp_of(m: Any) -> str:
    return fingerprint_of(raw_public(private_key(m)))


def foreign_key() -> Any:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    return Ed25519PrivateKey.generate()


def plant_key(m: Any, priv: Any) -> None:
    """Put ``priv`` in ``m``'s key file: an impostor with ``m``'s id and its own key."""
    from cryptography.hazmat.primitives.serialization import (
        Encoding,
        NoEncryption,
        PrivateFormat,
    )

    pem = priv.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    key_path(m).write_bytes(pem)


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def trust(m: Any) -> dict[str, Any]:
    path = m.explorer_home / TRUST_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def bundle_message(members: dict[str, bytes], prefix: str) -> bytes:
    return (
        b"CEXB-SIG1\n"
        + hashlib.sha256(members[prefix + "manifest.json"]).digest()
        + hashlib.sha256(members[prefix + "machine.json"]).digest()
    )


def shared_message(manifest_bytes: bytes) -> bytes:
    return b"CESF-SIG2\n" + hashlib.sha256(manifest_bytes).digest()


def rezip(path: Path, members: dict[str, bytes]) -> None:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    path.write_bytes(buf.getvalue())


def sign_bundle(path: Path, priv: Any) -> None:
    """Write a valid ``signature.json`` for the bundle's current manifest, with ``priv``."""
    members = bundle_members(path)
    prefix, _ = bundle_manifest(path)
    sig = {
        "version": 1,
        "algorithm": "ed25519",
        "public_key": b64(raw_public(priv)),
        "signature": b64(priv.sign(bundle_message(members, prefix))),
    }
    members[prefix + SIG_FILE] = json.dumps(sig).encode("utf-8")
    rezip(path, members)


def warning_text(label: str, old: str, new: str) -> str:
    return (
        f"The signing key of {label} changed (old {old}, new {new}). If you did not "
        "reinstall Explorer on that machine, someone else may have sent this data."
    )


# ---------------------------------------------------------------------------
# The world
# ---------------------------------------------------------------------------


def _label_b(world: World) -> None:
    from backend import machines

    world.b.activate()
    machines.set_machine_label(B_LABEL)


def _b_two_sessions(world: World) -> None:
    b = world.b
    b.cc_session(S1, W1, cwd=b.cwd("Source", "personal", "one"))
    b.cc_session(S2, W2, cwd=b.cwd("Source", "personal", "two"))
    b.sync()
    b.export_all()
    _label_b(world)


def _export(world: World, name: str = "b1.cebundle", **kw: Any) -> Path:
    dest = world.tmp / name
    world.b.export(dest, **kw)
    return dest


def _b_third_session(world: World) -> None:
    b = world.b
    b.cc_session(S3, W3, cwd=b.cwd("Source", "personal", "three"))
    b.sync()


def _copies(world: World, session: str) -> list[Path]:
    return fs_rglob(world.a.foreign(world.b.machine_id), f"{session}.jsonl")


def _share(world: World, *machines: Any) -> None:
    for m in machines:
        m.write_config(shared_archive_dir=str(world.shared))


def _shared_sync(m: Any) -> Any:
    from backend import machines

    return machines.sync_shared_folder(m.settings(), "refresh", 10)


def _b_folder(world: World) -> Path:
    return world.shared / "machines" / world.b.machine_id


def _push_b(world: World) -> Path:
    _b_two_sessions(world)
    _share(world, world.b)
    _shared_sync(world.b)
    folder = _b_folder(world)
    assert (folder / SF_MANIFEST).is_file(), sorted(tree(folder))
    return folder


def _require_b(world: World, fingerprint: str) -> None:
    """Pair B on A with ``require`` on, through the route (S4)."""
    from fastapi.testclient import TestClient

    from backend.main import app

    world.a.activate()
    r = TestClient(app).put(
        f"/api/machines/{world.b.machine_id}/trust",
        json={"require": True, "fingerprint": fingerprint},
        headers=H,
    )
    assert r.status_code == 200, r.text


class HashSpy:
    """Records the bytes that every SHA-256 object receives.

    It replaces ``hashlib.sha256`` and ``hashlib.new`` (for "sha256") in the
    ``hashlib`` module, which every ``hashlib.sha256(...)`` call and
    ``hashlib.file_digest(f, "sha256")`` reach, and every ``sha256`` name that
    a ``backend`` module bound with ``from hashlib import sha256``. A file was
    hashed when some object received its bytes.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.fed: list[bytearray] = []
        real_sha256, real_new = hashlib.sha256, hashlib.new
        spy = self

        class Tap:
            def __init__(self, inner: Any, buf: bytearray) -> None:
                self._h, self._buf = inner, buf
                self.name, self.digest_size, self.block_size = (
                    inner.name,
                    inner.digest_size,
                    inner.block_size,
                )

            def update(self, data: Any) -> None:
                self._buf.extend(bytes(data))
                self._h.update(data)

            def digest(self) -> bytes:
                return self._h.digest()

            def hexdigest(self) -> str:
                return self._h.hexdigest()

            def copy(self) -> Tap:
                buf = bytearray(self._buf)
                spy.fed.append(buf)
                return Tap(self._h.copy(), buf)

        def sha256(data: Any = b"", **kw: Any) -> Tap:
            buf = bytearray()
            spy.fed.append(buf)
            tap = Tap(real_sha256(**kw), buf)
            if data:
                tap.update(data)
            return tap

        def new(name: str, data: Any = b"", **kw: Any) -> Any:
            if name.lower().replace("-", "").replace("_", "") == "sha256":
                return sha256(data, **kw)
            return real_new(name, data, **kw)

        monkeypatch.setattr(hashlib, "sha256", sha256)
        monkeypatch.setattr(hashlib, "new", new)
        for modname, mod in list(sys.modules.items()):
            if (
                modname.startswith("backend")
                and getattr(mod, "sha256", None) is real_sha256
            ):
                monkeypatch.setattr(mod, "sha256", sha256)

    def saw(self, data: bytes) -> bool:
        return any(data in buf for buf in self.fed)

    def reset(self) -> None:
        self.fed.clear()


# ===========================================================================
# S1. Each machine has a signing key
# ===========================================================================


@D2
def test_s1_the_first_export_makes_the_key_once_outside_the_data_folder(
    world: World,
) -> None:
    _b_two_sessions(world)
    assert not key_path(world.b).exists()

    _export(world, "b1.cebundle")
    first = key_path(world.b).read_bytes()
    mtime = key_path(world.b).stat().st_mtime_ns
    _export(world, "b2.cebundle", full=True)

    assert b"-----BEGIN PRIVATE KEY-----" in first  # PKCS#8 PEM
    assert key_path(world.b).read_bytes() == first
    assert key_path(world.b).stat().st_mtime_ns == mtime
    assert key_path(world.b).parent == world.b.explorer_home
    assert not fs_rglob(world.b.data_dir, KEY_FILE)
    assert not fs_rglob(world.b.data_dir, "*.pem")


@D2
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_s1_the_key_file_has_mode_0600(world: World) -> None:
    _b_two_sessions(world)

    _export(world)

    assert stat.S_IMODE(key_path(world.b).stat().st_mode) == 0o600


@D2
def test_s1_the_first_push_makes_the_key(world: World) -> None:
    _push_b(world)

    assert key_path(world.b).is_file()
    assert not fs_rglob(world.shared, KEY_FILE)
    assert not fs_rglob(world.shared, "*.pem")


def test_s1_a_shared_folder_pass_in_mode_off_makes_no_key(world: World) -> None:
    # A pass that makes nothing else makes no key.
    _share(world, world.a)
    world.a.write_rules(mode="off")

    _shared_sync(world.a)

    assert not key_path(world.a).exists()


@D2
def test_s1_the_fingerprint_is_16_groups_of_4_hex_of_the_raw_public_key(
    world: World,
) -> None:
    _b_two_sessions(world)
    dest = _export(world)

    result = world.a.import_(dest)

    assert FP_RE.fullmatch(result.fingerprint), result.fingerprint
    assert result.fingerprint == fp_of(world.b)
    assert len(raw_public(private_key(world.b))) == 32


@D2
@pytest.mark.parametrize("damage", ["missing", "unreadable"])
def test_s1_a_lost_key_file_makes_a_new_key_with_another_fingerprint(
    world: World, damage: str
) -> None:
    _b_two_sessions(world)
    _export(world, "b1.cebundle")
    old = fp_of(world.b)
    if damage == "missing":
        key_path(world.b).unlink()
    else:
        key_path(world.b).write_bytes(b"not a key at all\n")

    dest = _export(world, "b2.cebundle", full=True)

    new = fp_of(world.b)
    assert FP_RE.fullmatch(new)
    assert new != old
    prefix, _ = bundle_manifest(dest)
    sig = json.loads(bundle_members(dest)[prefix + SIG_FILE])
    assert base64.b64decode(sig["public_key"]) == raw_public(private_key(world.b))


@D2
def test_s1_no_bundle_shared_file_route_or_log_line_holds_the_private_key(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    from fastapi.testclient import TestClient

    from backend.main import app

    caplog.set_level(logging.DEBUG)
    _b_two_sessions(world)
    enc = _export(world, "enc.cebundle", passphrase=PASS)
    plain = _export(world, "plain.cebundle", full=True)
    _share(world, world.b, world.a)
    _shared_sync(world.b)
    _shared_sync(world.a)
    world.a.import_(plain)
    world.a.import_(enc, passphrase=PASS)
    world.b.activate()
    client = TestClient(app)
    responses = [
        client.get("/api/machines"),
        client.post(
            "/api/machines/export", json={"passphrase": None, "full": True}, headers=H
        ),
    ]
    world.a.activate()
    responses.append(TestClient(app).get("/api/machines"))

    pem = key_path(world.b).read_text(encoding="ascii")
    body = "".join(ln for ln in pem.splitlines() if ln and not ln.startswith("-----"))
    raw = raw_private(private_key(world.b))
    texts = [body, b64(raw), raw.hex()]
    blobs: list[bytes] = [enc.read_bytes(), plain.read_bytes()]
    blobs += list(bundle_members(plain).values())
    blobs += list(tree(world.shared).values())
    blobs += list(tree(world.a.data_dir).values()) + list(
        tree(world.b.data_dir).values()
    )
    blobs += [r.content for r in responses]
    assert all(r.status_code == 200 for r in responses), [
        r.status_code for r in responses
    ]
    for blob in blobs:
        assert raw not in blob
        for t in texts:
            assert t.encode("ascii") not in blob
    for t in texts:
        assert t not in caplog.text
    # The only copy of the private key is the key file itself.
    others = {k: v for k, v in tree(world.b.explorer_home).items() if k != KEY_FILE}
    for data in others.values():
        assert body.encode("ascii") not in data and raw not in data


# ===========================================================================
# S2. Bundles are signed
# ===========================================================================


@D2
def test_s2_a_bundle_carries_a_valid_signature_over_manifest_and_machine_json(
    world: World,
) -> None:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    _b_two_sessions(world)
    dest = _export(world)

    prefix, _ = bundle_manifest(dest)
    members = bundle_members(dest)
    sig = json.loads(members[prefix + SIG_FILE])
    assert set(sig) == {"version", "algorithm", "public_key", "signature"}
    assert sig["version"] == 1
    assert sig["algorithm"] == "ed25519"
    public = base64.b64decode(sig["public_key"])
    assert public == raw_public(private_key(world.b))
    # Raises InvalidSignature on a wrong message.
    Ed25519PublicKey.from_public_bytes(public).verify(
        base64.b64decode(sig["signature"]), bundle_message(members, prefix)
    )


@D2
def test_s2_a_signed_bundle_imports_and_the_result_has_the_fingerprint(
    world: World,
) -> None:
    _b_two_sessions(world)
    dest = _export(world)

    result = world.a.import_(dest)

    assert result.fingerprint == fp_of(world.b)
    assert result.key_warning is None
    assert result.counts["copied"] >= 2
    assert W1 in world.a.detail_text(S1)


@D2
def test_s2_an_encrypted_bundle_is_signed_too(world: World) -> None:
    _b_two_sessions(world)
    dest = _export(world, "enc.cebundle", passphrase=PASS)

    result = world.a.import_(dest, passphrase=PASS)

    assert result.fingerprint == fp_of(world.b)
    assert result.key_warning is None
    assert len(_copies(world, S1)) == 1


@D2
def test_s2_a_bundle_resigned_with_the_contract_message_imports(world: World) -> None:
    # The positive control of the tamper tests: a changed manifest with a fresh,
    # valid signature of the same key passes, so the refusals below come from
    # the signature check, not from the re-zip.
    _b_two_sessions(world)
    dest = _export(world)
    prefix, manifest = bundle_manifest(dest)
    members = bundle_members(dest)
    manifest["exported_at"] = "2026-11-29T00:00:00+00:00"
    members[prefix + "manifest.json"] = json.dumps(manifest).encode("utf-8")
    rezip(dest, members)
    sign_bundle(dest, private_key(world.b))

    result = world.a.import_(dest)

    assert result.fingerprint == fp_of(world.b)
    assert result.key_warning is None
    assert len(_copies(world, S1)) == 1


def _tamper(world: World, dest: Path, kind: str) -> None:
    prefix, manifest = bundle_manifest(dest)
    members = bundle_members(dest)
    name = prefix + SIG_FILE
    sig = json.loads(members[name])
    if kind == "no_signature":
        del members[name]
    elif kind == "not_json":
        members[name] = b"{ this is not json"
    elif kind == "version_2":
        members[name] = json.dumps({**sig, "version": 2}).encode()
    elif kind == "algorithm":
        members[name] = json.dumps({**sig, "algorithm": "rsa-pss"}).encode()
    elif kind == "over_limit":
        from backend import machines

        data = json.dumps(sig).encode()
        members[name] = data + b" " * (machines.MAX_MANIFEST_BYTES + 1 - len(data))
    elif kind == "flipped_signature":
        raw = bytearray(base64.b64decode(sig["signature"]))
        raw[0] ^= 0x01
        members[name] = json.dumps({**sig, "signature": b64(bytes(raw))}).encode()
    elif kind == "foreign_public_key":
        members[name] = json.dumps(
            {**sig, "public_key": b64(raw_public(foreign_key()))}
        ).encode()
    elif kind == "changed_manifest":
        manifest["exported_at"] = "2026-11-29T00:00:00+00:00"
        members[prefix + "manifest.json"] = json.dumps(manifest).encode()
    elif kind == "changed_label":
        marker = json.loads(members[prefix + "machine.json"])
        marker["label"] = "Evil laptop"
        members[prefix + "machine.json"] = json.dumps(marker).encode()
    elif kind == "changed_file_and_manifest":
        [f] = [f for f in manifest["files"] if f["path"].endswith(f"/{S2}.jsonl")]
        member = member_of(prefix, f["path"])
        data = members[member].replace(W2.encode(), b"tamperedword")
        members[member] = data
        f["sha256"] = hashlib.sha256(data).hexdigest()
        f["bytes"] = len(data)
        members[prefix + "manifest.json"] = json.dumps(manifest).encode()
    else:  # pragma: no cover
        raise AssertionError(kind)
    rezip(dest, members)


TAMPER = {
    "no_signature": "unsigned",
    "not_json": "unsigned",
    "version_2": "unsigned",
    "algorithm": "unsigned",
    "over_limit": "unsigned",
    "flipped_signature": "bad_signature",
    "foreign_public_key": "bad_signature",
    "changed_manifest": "bad_signature",
    "changed_label": "bad_signature",
    "changed_file_and_manifest": "bad_signature",
}


@D2
@pytest.mark.parametrize("kind", sorted(TAMPER))
def test_s2_a_tampered_bundle_is_refused_before_any_write(
    world: World, kind: str
) -> None:
    from backend import machines

    _b_two_sessions(world)
    dest = _export(world)
    _tamper(world, dest, kind)

    with pytest.raises(machines.BundleError) as err:
        world.a.import_(dest)

    assert err.value.reason == TAMPER[kind]
    assert tree(world.a.data_dir / "machines") == {}
    assert world.b.machine_id not in trust(world.a)


# ===========================================================================
# S3 (with amendment A1). Shared-folder data is signed: one file
# ===========================================================================


def read_signed(folder: Path) -> tuple[dict[str, Any], bytes, dict[str, Any]]:
    """``(the signed file, the exact manifest bytes, the manifest)`` (A1)."""
    outer = json.loads((folder / SF_MANIFEST).read_bytes())
    data = base64.b64decode(outer["manifest"])
    return outer, data, json.loads(data)


def write_signed(folder: Path, data: bytes, priv: Any) -> None:
    """Write ``signed-manifest.json`` (version 2) for the manifest bytes ``data``."""
    outer = {
        "version": 2,
        "algorithm": "ed25519",
        "public_key": b64(raw_public(priv)),
        "manifest": b64(data),
        "signature": b64(priv.sign(shared_message(data))),
    }
    (folder / SF_MANIFEST).write_bytes(json.dumps(outer).encode("utf-8"))


def resign_manifest(world: World, folder: Path, manifest: dict[str, Any]) -> bytes:
    """Re-sign an edited manifest with B's own key, so the signature stays valid."""
    data = json.dumps(manifest).encode("utf-8")
    write_signed(folder, data, private_key(world.b))
    return data


def _listed(folder: Path, mid: str) -> dict[str, dict[str, Any]]:
    _, _, manifest = read_signed(folder)
    out = {}
    for f in manifest["files"]:
        path = f["path"].removeprefix(f"machines/{mid}/")
        out[path] = f
    return out


def _older(created: str, **delta: float) -> str:
    """An ISO time before ``created``, in the same style."""
    from datetime import timedelta

    older = (datetime.fromisoformat(created) - timedelta(**delta)).isoformat()
    return older.replace("+00:00", "Z") if created.endswith("Z") else older


@D2
def test_s3_a_push_writes_one_signed_manifest_of_every_pushed_file(
    world: World,
) -> None:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    folder = _push_b(world)
    mid = world.b.machine_id

    outer, data, manifest = read_signed(folder)
    assert set(outer) == {"version", "algorithm", "public_key", "manifest", "signature"}
    assert outer["version"] == 2
    assert outer["algorithm"] == "ed25519"
    public = base64.b64decode(outer["public_key"])
    assert public == raw_public(private_key(world.b))
    Ed25519PublicKey.from_public_bytes(public).verify(
        base64.b64decode(outer["signature"]), shared_message(data)
    )
    assert not (folder / SF_SIG).exists(), "A1: no .sig file"
    assert manifest["machine_id"] == mid
    assert "version" in manifest
    assert base64.b64decode(manifest["public_key"]) == public
    assert datetime.fromisoformat(manifest["created"])
    files = {
        k: v
        for k, v in tree(folder).items()
        if k not in (SF_MANIFEST, ".sync.lock", "machine.json")
    }
    assert any(k.endswith(f"/{S1}.jsonl") for k in files), sorted(files)
    listed = _listed(folder, mid)
    assert set(listed) == set(files)
    for path, body in files.items():
        assert listed[path]["bytes"] == len(body), path
        assert listed[path]["sha256"] == hashlib.sha256(body).hexdigest(), path


def _pull_a(world: World) -> Any:
    _share(world, world.a)
    return _shared_sync(world.a)


@D2
def test_s3_the_pull_copies_a_file_that_matches_the_manifest(world: World) -> None:
    folder = _push_b(world)

    report = _pull_a(world)

    [copy] = _copies(world, S1)
    [shared] = fs_rglob(folder, f"{S1}.jsonl")
    assert copy.read_bytes() == shared.read_bytes()
    assert report.warnings == []
    assert trust(world.a)[world.b.machine_id]["fingerprint"] == fp_of(world.b)


@D2
def test_a1_a_sig_file_next_to_the_manifest_is_ignored(world: World) -> None:
    folder = _push_b(world)
    (folder / SF_SIG).write_bytes(base64.b64encode(b"\x00" * 64))

    report = _pull_a(world)

    assert len(_copies(world, S1)) == 1
    assert len(_copies(world, S2)) == 1
    assert report.warnings == []


@D2
def test_s3_a_file_that_differs_is_skipped_and_copied_when_it_matches(
    world: World,
) -> None:
    folder = _push_b(world)
    [shared] = fs_rglob(folder, f"{S1}.jsonl")
    good = shared.read_bytes()
    extra = line(
        cc_entries(
            S1,
            "midcopyword",
            cwd=world.b.cwd("x"),
            ts="2026-11-20T11:00:00Z",
            prefix="m-",
        )[0]
    )
    shared.write_bytes(good + extra)  # a sync client mid-copy, or a change

    first = _pull_a(world)

    assert _copies(world, S1) == []
    assert len(_copies(world, S2)) == 1, "the other files still come in"
    assert [w for w in first.warnings if S1 in w] == []

    second = _shared_sync(world.a)

    assert _copies(world, S1) == []
    assert len([w for w in second.warnings if S1 in w]) == 1, second.warnings

    shared.write_bytes(good)
    _shared_sync(world.a)

    [copy] = _copies(world, S1)
    assert copy.read_bytes() == good


def _plant_session(world: World, folder: Path, session: str, word: str) -> Path:
    """A valid session file in B's shared folder, next to S1's."""
    [s1] = fs_rglob(folder, f"{S1}.jsonl")
    planted = Path(str(s1.parent)) / f"{session}.jsonl"
    planted.write_bytes(
        b"".join(
            line(e)
            for e in cc_entries(
                session, word, cwd=world.b.cwd("p"), ts="2026-11-20T10:00:00Z"
            )
        )
    )
    return planted


@D2
def test_s3_the_pull_never_copies_a_file_that_the_manifest_does_not_list(
    world: World,
) -> None:
    folder = _push_b(world)
    _plant_session(world, folder, S3, "plantedword")
    assert f"{S3}.jsonl" not in {
        Path(p).name for p in _listed(folder, world.b.machine_id)
    }

    _pull_a(world)

    assert len(_copies(world, S1)) == 1
    assert _copies(world, S3) == []


def _flip_field(folder: Path, field: str) -> None:
    outer = json.loads((folder / SF_MANIFEST).read_bytes())
    raw = bytearray(base64.b64decode(outer[field]))
    raw[len(raw) // 2] ^= 0x01
    outer[field] = b64(bytes(raw))
    (folder / SF_MANIFEST).write_bytes(json.dumps(outer).encode("utf-8"))


def _damage_folder(world: World, folder: Path, kind: str) -> None:
    if kind == "no_manifest":
        (folder / SF_MANIFEST).unlink()
    elif kind == "no_signature_field":
        outer = json.loads((folder / SF_MANIFEST).read_bytes())
        del outer["signature"]
        (folder / SF_MANIFEST).write_bytes(json.dumps(outer).encode("utf-8"))
    elif kind == "version_1":
        outer = json.loads((folder / SF_MANIFEST).read_bytes())
        outer["version"] = 1
        (folder / SF_MANIFEST).write_bytes(json.dumps(outer).encode("utf-8"))
    elif kind == "flipped_manifest_byte":
        _flip_field(folder, "manifest")
    elif kind == "flipped_signature_byte":
        _flip_field(folder, "signature")
    elif kind == "changed_manifest":
        outer, _, manifest = read_signed(folder)
        manifest["created"] = "2026-11-29T00:00:00+00:00"
        outer["manifest"] = b64(json.dumps(manifest).encode("utf-8"))
        (folder / SF_MANIFEST).write_bytes(json.dumps(outer).encode("utf-8"))
    else:  # pragma: no cover
        raise AssertionError(kind)


@D2
@pytest.mark.parametrize(
    "kind",
    [
        "no_manifest",
        "no_signature_field",
        "version_1",
        "flipped_manifest_byte",
        "flipped_signature_byte",
        "changed_manifest",
    ],
)
def test_s3_a_folder_without_a_valid_signed_manifest_copies_nothing(
    world: World, kind: str
) -> None:
    folder = _push_b(world)
    _damage_folder(world, folder, kind)

    report = _pull_a(world)

    assert _copies(world, S1) == [] and _copies(world, S2) == []
    assert len(report.warnings) == 1, report.warnings
    assert world.b.machine_id not in trust(world.a)


@D2
def test_s3_a_signed_manifest_over_its_limit_copies_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A1: the limit applies to the whole signed file.
    from backend import machines

    folder = _push_b(world)
    size = (folder / SF_MANIFEST).stat().st_size
    assert (folder / "machine.json").stat().st_size < size - 1
    monkeypatch.setattr(machines, "MAX_MANIFEST_BYTES", size - 1)

    report = _pull_a(world)

    assert _copies(world, S1) == [] and _copies(world, S2) == []
    assert len(report.warnings) == 1, report.warnings


@D2
def test_s3_a_folder_whose_manifest_names_another_machine_copies_nothing(
    world: World,
) -> None:
    # A replay: B's whole, validly signed folder under another machine id.
    folder = _push_b(world)
    fake = "d2fa4e00-0000-4000-8000-0000000000fe"
    shutil.copytree(folder, world.shared / "machines" / fake)

    report = _pull_a(world)

    assert len(_copies(world, S1)) == 1, "B's own folder still comes in"
    assert fs_rglob(world.a.data_dir / "machines" / fake, "*.jsonl") == []
    assert len(report.warnings) == 1, report.warnings
    assert fake not in trust(world.a)


@D2
def test_s3_a_file_that_left_the_manifest_is_not_deleted(world: World) -> None:
    folder = _push_b(world)
    _pull_a(world)
    [kept] = _copies(world, S2)
    before = kept.read_bytes()
    # B's next manifest no longer lists S2 (re-signed with B's real key).
    _, _, manifest = read_signed(folder)
    manifest["files"] = [
        f for f in manifest["files"] if not f["path"].endswith(f"/{S2}.jsonl")
    ]
    resign_manifest(world, folder, manifest)

    _shared_sync(world.a)

    assert kept.read_bytes() == before
    assert S2 in world.a.rows("CLAUDE_CODE")


@D2
def test_s3_an_unchanged_second_push_hashes_no_file(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _b_two_sessions(world)
    _share(world, world.b)
    spy = HashSpy(monkeypatch)

    _shared_sync(world.b)

    assert (_b_folder(world) / SF_MANIFEST).is_file()
    assert spy.saw(W1.encode()), "the first push hashes the pushed files"
    spy.reset()

    _shared_sync(world.b)

    assert (_b_folder(world) / SF_MANIFEST).is_file()
    assert not spy.saw(W1.encode())
    assert not spy.saw(W2.encode())


@D2
def test_s3_an_unchanged_second_pull_hashes_no_file(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _push_b(world)
    _share(world, world.a)
    spy = HashSpy(monkeypatch)

    _shared_sync(world.a)

    assert len(_copies(world, S1)) == 1
    assert spy.saw(W1.encode()), "the first pull checks the hash of each file"
    spy.reset()

    _shared_sync(world.a)

    assert not spy.saw(W1.encode())
    assert not spy.saw(W2.encode())


# ===========================================================================
# A2. No rollback from older signed data
# ===========================================================================

S4_PLANT = "d2d2d2d2-0000-4000-8000-000000000004"


def rollback_text(label: str) -> str:
    return (
        f"The shared folder holds older data from {label} than this archive "
        "already has. Explorer skipped it."
    )


def _a_has_m2(world: World) -> tuple[Path, bytes, dict[str, Any]]:
    """B pushes M1, A takes it; B adds S3 and pushes M2, A takes it."""
    folder = _push_b(world)
    _pull_a(world)
    _b_third_session(world)
    _shared_sync(world.b)
    report = _shared_sync(world.a)
    assert len(_copies(world, S3)) == 1
    assert report.warnings == []
    m2 = (folder / SF_MANIFEST).read_bytes()
    return folder, m2, read_signed(folder)[2]


@D2
def test_a2_an_older_shared_manifest_copies_nothing_and_warns(world: World) -> None:
    folder, m2, manifest = _a_has_m2(world)
    # An older, validly signed manifest that lists one more file.
    planted = _plant_session(world, folder, S4_PLANT, "rollbackword")
    body = planted.read_bytes()
    rel = planted.relative_to(fs_path_of(folder)).as_posix()
    manifest["files"].append(
        {"path": rel, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
    )
    manifest["created"] = _older(manifest["created"], days=1)
    resign_manifest(world, folder, manifest)

    report = _shared_sync(world.a)

    assert _copies(world, S4_PLANT) == []
    assert len(report.warnings) == 1, report.warnings
    assert rollback_text(B_LABEL) in report.warnings[0]

    (folder / SF_MANIFEST).write_bytes(m2)  # M2 again: the same created
    again = _shared_sync(world.a)

    assert again.warnings == []


@D2
def test_a2_putting_back_the_older_manifest_with_its_files_copies_nothing(
    world: World,
) -> None:
    folder = _push_b(world)
    _pull_a(world)
    snapshot = world.tmp / "m1-snapshot"
    shutil.copytree(folder, snapshot)
    _b_third_session(world)
    _shared_sync(world.b)
    _shared_sync(world.a)
    assert len(_copies(world, S3)) == 1
    before = _sessions_of_b(world)
    m2 = (folder / SF_MANIFEST).read_bytes()
    shutil.rmtree(folder)
    shutil.copytree(snapshot, folder)

    report = _shared_sync(world.a)

    assert _sessions_of_b(world) == before
    assert len(report.warnings) == 1, report.warnings
    assert rollback_text(B_LABEL) in report.warnings[0]

    (folder / SF_MANIFEST).write_bytes(m2)
    assert _shared_sync(world.a).warnings == []


def fs_path_of(path: Path) -> Path:
    from backend.long_paths import fs_path

    return fs_path(path)


SID_SIDE = "d2c0ffee-2222-3333-4444-555566667777"
BASE_COUNTS = {"copied", "appended", "unchanged", "revisions", "skipped"}
BASE_FIELDS = {
    "machine_id",
    "label",
    "counts",
    "warnings",
    "fingerprint",
    "key_warning",
}


@D2
def test_a2_an_older_bundle_keeps_the_newer_json_and_still_appends_jsonl(
    world: World,
) -> None:
    from backend.tests._machines_env import bundle_manifest as manifest_of

    b = world.b
    b.cc_session(S1, W1, cwd=b.cwd("Source", "personal", "one"))
    b.cowork_session(SID_SIDE, "sidecarword", title="First synthetic title")
    b.sync()
    b.export_all()
    _label_b(world)
    b1 = _export(world, "b1.cebundle")
    prefix, manifest = manifest_of(b1)
    assert "created" in manifest, sorted(manifest)
    # B1 is older: its created is a day before B2's (re-signed with B's own key).
    members = bundle_members(b1)
    manifest["created"] = _older(manifest["created"], days=1)
    members[prefix + "manifest.json"] = json.dumps(manifest).encode("utf-8")
    rezip(b1, members)
    sign_bundle(b1, private_key(b))
    b.cowork_session(SID_SIDE, "sidecarword", title="Second synthetic title")
    b.cc_add_turn(S1, "laterturnword", cwd=b.cwd("Source", "personal", "one"))
    b.sync()
    b2 = _export(world, "b2.cebundle")

    world.a.import_(b2)
    assert _copies(world, S1) == [], "B2 holds only the new part of S1"
    result = world.a.import_(b1)

    copy = world.a.foreign(b.machine_id)
    [current] = fs_rglob(copy, f"local_{SID_SIDE}.json")
    assert b"Second synthetic title" in current.read_bytes()
    revs = fs_rglob(copy, f"local_{SID_SIDE}.rev-*.json")
    assert len(revs) == 1, revs
    assert b"First synthetic title" in revs[0].read_bytes()
    [s1] = _copies(world, S1)
    assert W1 in s1.read_text(encoding="utf-8"), "B1's .jsonl still comes in"
    extra = {k: v for k, v in result.counts.items() if k not in BASE_COUNTS}
    extra |= {
        k: v
        for k, v in result.model_dump().items()
        if k not in BASE_FIELDS and isinstance(v, int) and not isinstance(v, bool)
    }
    assert 1 in extra.values(), (result.counts, result.model_dump())


# ===========================================================================
# S4. The trust rule, for bundles and the shared folder
# ===========================================================================


def _check_first_record(world: World) -> None:
    rec = trust(world.a)[world.b.machine_id]
    assert rec["fingerprint"] == fp_of(world.b)
    assert base64.b64decode(rec["public_key"]) == raw_public(private_key(world.b))
    assert rec["first_seen"]
    assert rec["require"] is False
    assert rec["changed"] is None
    assert not fs_rglob(world.a.data_dir, TRUST_FILE)
    assert not fs_rglob(world.shared, TRUST_FILE)


@D2
def test_s4_a_first_bundle_records_the_key_with_require_off(world: World) -> None:
    _b_two_sessions(world)

    world.a.import_(_export(world))

    _check_first_record(world)


@D2
def test_s4_first_shared_folder_data_records_the_key_with_require_off(
    world: World,
) -> None:
    _push_b(world)

    _pull_a(world)

    _check_first_record(world)


@D2
def test_s4_the_same_key_later_is_accepted_and_changes_nothing(world: World) -> None:
    _b_two_sessions(world)
    world.a.import_(_export(world, "b1.cebundle"))
    before = trust(world.a)
    _b_third_session(world)

    result = world.a.import_(_export(world, "b2.cebundle"))

    assert result.key_warning is None
    assert trust(world.a) == before
    assert len(_copies(world, S3)) == 1


@D2
def test_s4_a_bundle_with_another_key_and_require_off_is_accepted_with_a_warning(
    world: World,
) -> None:
    _b_two_sessions(world)
    world.a.import_(_export(world, "b1.cebundle"))
    old = fp_of(world.b)
    impostor = foreign_key()
    plant_key(world.b, impostor)
    new = fingerprint_of(raw_public(impostor))
    _b_third_session(world)

    result = world.a.import_(_export(world, "b2.cebundle"))

    assert result.fingerprint == new
    assert result.key_warning == warning_text(B_LABEL, old, new)
    assert len(_copies(world, S3)) == 1
    rec = trust(world.a)[world.b.machine_id]
    assert rec["fingerprint"] == new
    assert base64.b64decode(rec["public_key"]) == raw_public(impostor)
    assert rec["require"] is False
    assert rec["changed"]["fingerprint"] == old
    assert rec["changed"]["seen"]


@D2
def test_s4_a_hand_signed_bundle_with_another_key_gives_the_warning(
    world: World,
) -> None:
    # The same rule for a bundle that someone re-signed by hand with the contract message.
    _b_two_sessions(world)
    world.a.import_(_export(world, "b1.cebundle"))
    old = fp_of(world.b)
    _b_third_session(world)
    dest = _export(world, "b2.cebundle")
    impostor = foreign_key()
    sign_bundle(dest, impostor)

    result = world.a.import_(dest)

    new = fingerprint_of(raw_public(impostor))
    assert result.key_warning == warning_text(B_LABEL, old, new)
    assert trust(world.a)[world.b.machine_id]["changed"]["fingerprint"] == old


@D2
def test_s4_a_bundle_with_another_key_and_require_on_is_refused(world: World) -> None:
    from backend import machines

    _b_two_sessions(world)
    world.a.import_(_export(world, "b1.cebundle"))
    old = fp_of(world.b)
    _require_b(world, old)
    impostor = foreign_key()
    plant_key(world.b, impostor)
    _b_third_session(world)
    dest = _export(world, "b2.cebundle")
    before = tree(world.a.data_dir)

    with pytest.raises(machines.BundleError) as err:
        world.a.import_(dest)

    assert err.value.reason == "key_refused"
    assert tree(world.a.data_dir) == before
    rec = trust(world.a)[world.b.machine_id]
    assert rec["fingerprint"] == old
    assert rec["require"] is True
    assert rec["changed"]["fingerprint"] == fingerprint_of(raw_public(impostor))


def _sessions_of_b(world: World) -> dict[str, bytes]:
    """A's copy of B's session files (not the copy metadata)."""
    return {
        k: v
        for k, v in tree(world.a.foreign(world.b.machine_id)).items()
        if k.endswith(".jsonl") and "/sync/" not in f"/{k}"
    }


def _b_new_key_and_push(world: World) -> Any:
    impostor = foreign_key()
    plant_key(world.b, impostor)
    _b_third_session(world)
    _shared_sync(world.b)
    outer, _, _ = read_signed(_b_folder(world))
    assert base64.b64decode(outer["public_key"]) == raw_public(impostor)
    return impostor


@D2
def test_s4_shared_folder_data_with_another_key_and_require_off_is_accepted_with_a_warning(
    world: World,
) -> None:
    _push_b(world)
    _pull_a(world)
    old = fp_of(world.b)
    impostor = _b_new_key_and_push(world)
    new = fingerprint_of(raw_public(impostor))

    report = _shared_sync(world.a)

    assert len(_copies(world, S3)) == 1
    assert [w for w in report.warnings if warning_text(B_LABEL, old, new) in w], (
        report.warnings
    )
    rec = trust(world.a)[world.b.machine_id]
    assert rec["fingerprint"] == new
    assert rec["require"] is False
    assert rec["changed"]["fingerprint"] == old


@D2
def test_s4_shared_folder_data_with_another_key_and_require_on_is_refused(
    world: World,
) -> None:
    _push_b(world)
    _pull_a(world)
    old = fp_of(world.b)
    _require_b(world, old)
    impostor = _b_new_key_and_push(world)
    before = _sessions_of_b(world)

    report = _shared_sync(world.a)

    assert _copies(world, S3) == []
    assert _sessions_of_b(world) == before
    assert len(report.warnings) == 1, report.warnings
    rec = trust(world.a)[world.b.machine_id]
    assert rec["fingerprint"] == old
    assert rec["require"] is True
    assert rec["changed"]["fingerprint"] == fingerprint_of(raw_public(impostor))


def test_s4_this_machines_own_id_in_a_bundle_is_refused_whatever_the_key(
    world: World,
) -> None:
    from backend import machines

    _b_two_sessions(world)
    dest = _export(world)
    sign_bundle(dest, foreign_key())
    before = tree(world.b.data_dir)

    with pytest.raises(machines.BundleError) as err:
        world.b.import_(dest)

    assert err.value.reason == "own_machine"
    assert tree(world.b.data_dir) == before
