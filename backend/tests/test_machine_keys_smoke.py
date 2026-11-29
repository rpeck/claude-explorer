"""D2: the coder's smoke tests of signed bundles, the signed shared folder, and pairing.

The tester's suites (test_machine_signing.py, test_machine_trust_routes.py)
cover the contract; these check the main paths while the code is written.
Synthetic data only.
"""

from __future__ import annotations

import json
import os
import stat
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from backend.tests._machines_env import (
    World,
    bundle_manifest,
    fs_rglob,
    make_world,
    member_of,
    rewrite_member,
)

S1 = "d2d2d2d2-0000-4000-8000-000000000001"
W1 = "signedbundleword"


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    with make_world(tmp_path, monkeypatch) as w:
        yield w


def _b_session(world: World) -> None:
    b = world.b
    b.cc_session(S1, W1, cwd=b.cwd("Source", "personal", "one"))
    b.sync()
    b.export_all()


def _export(world: World, name: str = "b.cebundle") -> Path:
    dest = world.tmp / name
    world.b.export(dest)
    return dest


def _shared_sync(m: Any) -> Any:
    from backend import machines

    return machines.sync_shared_folder(m.settings(), "refresh", 10)


def _new_b_key(world: World) -> None:
    from backend import machine_keys

    world.b.activate()
    machine_keys.key_path().unlink()


def test_the_key_file_is_private_and_outside_the_data_folder(world: World) -> None:
    from backend import machine_keys

    world.b.activate()
    fp = machine_keys.own_fingerprint()
    path = machine_keys.key_path()
    assert path.parent == world.b.explorer_home
    assert not path.is_relative_to(world.b.data_dir)
    assert machine_keys.FINGERPRINT_RE.fullmatch(fp or "")
    if sys.platform != "win32":
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert machine_keys.own_fingerprint() == fp  # made once


def test_a_signed_bundle_imports_and_records_the_key(world: World) -> None:
    from backend import machine_keys

    _b_session(world)
    dest = _export(world)
    b_fp = (world.b.activate(), machine_keys.own_fingerprint())[1]
    pem = machine_keys.key_path().read_bytes()

    result = world.a.import_(dest)

    assert result.fingerprint == b_fp and result.key_warning is None
    assert machine_keys.load_trust()[world.b.machine_id]["require"] is False
    raw = dest.read_bytes()
    assert pem not in raw and b"PRIVATE KEY" not in raw


def test_a_changed_manifest_is_refused(world: World) -> None:
    from backend import machines

    _b_session(world)
    dest = _export(world)
    prefix, manifest = bundle_manifest(dest)
    manifest["label"] = "Evil"
    rewrite_member(dest, member_of(prefix, "manifest.json"), json.dumps(manifest).encode())

    with pytest.raises(machines.BundleError) as err:
        world.a.import_(dest)
    assert err.value.reason == "bad_signature"


def test_a_bundle_without_a_signature_is_refused(world: World) -> None:
    import io
    import zipfile

    from backend import machines

    _b_session(world)
    dest = _export(world)
    with zipfile.ZipFile(dest) as zf:
        members = {n: zf.read(n) for n in zf.namelist() if not n.endswith("signature.json")}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for n, d in members.items():
            zf.writestr(n, d)
    dest.write_bytes(buf.getvalue())

    with pytest.raises(machines.BundleError) as err:
        world.a.import_(dest)
    assert err.value.reason == "unsigned"


def test_a_new_key_warns_then_require_refuses_then_pairing_accepts(world: World) -> None:
    from backend import machine_keys, machines

    _b_session(world)
    world.a.import_(_export(world, "one.cebundle"))
    _new_b_key(world)
    second = _export(world, "two.cebundle")
    new_fp = (world.b.activate(), machine_keys.own_fingerprint())[1]

    result = world.a.import_(second)
    assert result.key_warning and "changed" in result.key_warning
    world.a.activate()
    info = machines.set_machine_trust(world.b.machine_id, require=True, fingerprint=new_fp or "")
    assert info.require_key and info.key_changed is None

    _new_b_key(world)
    third = _export(world, "three.cebundle")
    third_fp = (world.b.activate(), machine_keys.own_fingerprint())[1]
    with pytest.raises(machines.BundleError) as err:
        world.a.import_(third)
    assert err.value.reason == "key_refused"
    world.a.activate()
    [row] = [m for m in machines.list_machines() if m.machine_id == world.b.machine_id]
    assert row.key_changed is not None and row.key_changed.fingerprint == third_fp
    with pytest.raises(machine_keys.TrustConflict):
        machines.set_machine_trust(world.b.machine_id, require=True, fingerprint="0" * 4 + "-0000" * 15)
    machines.set_machine_trust(world.b.machine_id, require=True, fingerprint=third_fp or "")
    assert world.a.import_(third).fingerprint == third_fp


def _push_b(world: World) -> Path:
    b = world.b
    b.cc_session(S1, W1, cwd=b.cwd("Source", "personal", "one"))
    b.write_config(shared_archive_dir=str(world.shared))
    b.export_all()
    b.sync()
    _shared_sync(b)
    return world.shared / "machines" / b.machine_id


def test_a_push_signs_its_folder_and_a_second_push_hashes_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend import machines

    folder = _push_b(world)
    listed = _signed(folder)[1]
    [entry] = [f for f in listed["files"] if f["path"].endswith(f"{S1}.jsonl")]
    [copy] = fs_rglob(folder, f"{S1}.jsonl")
    assert entry["bytes"] == len(copy.read_bytes())
    before = (folder / "signed-manifest.json").stat().st_mtime_ns

    calls: list[Path] = []
    real = machines._sha256_file
    monkeypatch.setattr(machines, "_sha256_file", lambda p: (calls.append(p), real(p))[1])
    _shared_sync(world.b)
    assert calls == []
    assert (folder / "signed-manifest.json").stat().st_mtime_ns == before


def test_the_pull_copies_only_matching_listed_files(world: World) -> None:
    folder = _push_b(world)
    world.a.write_config(shared_archive_dir=str(world.shared))

    _shared_sync(world.a)
    [copy] = fs_rglob(world.a.foreign(world.b.machine_id), f"{S1}.jsonl")
    good = copy.read_bytes()

    # A changed shared file waits: one quiet pass, then one warning.
    [shared_copy] = fs_rglob(folder, f"{S1}.jsonl")
    shared_copy.write_bytes(good + b'{"type":"user"}\n')
    first = _shared_sync(world.a)
    second = _shared_sync(world.a)
    assert copy.read_bytes() == good
    assert not [w for w in first.warnings if "differs" in w]
    assert len([w for w in second.warnings if "differs" in w]) == 1

    # An unlisted file is never copied.
    extra = shared_copy.with_name("d2d2d2d2-0000-4000-8000-0000000000ff.jsonl")
    extra.write_bytes(good)
    _shared_sync(world.a)
    assert not fs_rglob(world.a.foreign(world.b.machine_id), extra.name)


def _signed(folder: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    import base64

    outer = json.loads((folder / "signed-manifest.json").read_bytes())
    return outer, json.loads(base64.b64decode(outer["manifest"]))


def test_a_push_writes_one_signed_file_and_a_sig_file_is_ignored(world: World) -> None:
    folder = _push_b(world)
    outer, manifest = _signed(folder)
    assert outer["version"] == 2 and outer["algorithm"] == "ed25519"
    assert manifest["machine_id"] == world.b.machine_id and manifest["created"]
    assert not (folder / "signed-manifest.sig").exists()
    (folder / "signed-manifest.sig").write_bytes(b"garbage")
    world.a.write_config(shared_archive_dir=str(world.shared))

    report = _shared_sync(world.a)

    assert fs_rglob(world.a.foreign(world.b.machine_id), f"{S1}.jsonl")
    assert report.warnings == []


@pytest.mark.parametrize("field", ["manifest", "signature"])
def test_a_flipped_byte_in_the_signed_file_gives_nothing(world: World, field: str) -> None:
    import base64

    folder = _push_b(world)
    outer, _ = _signed(folder)
    raw = bytearray(base64.b64decode(outer[field]))
    raw[len(raw) // 2] ^= 1
    outer[field] = base64.b64encode(bytes(raw)).decode()
    (folder / "signed-manifest.json").write_text(json.dumps(outer))
    world.a.write_config(shared_archive_dir=str(world.shared))

    report = _shared_sync(world.a)

    assert not fs_rglob(world.a.data_dir, f"{S1}.jsonl")
    assert len([w for w in report.warnings if "signature" in w]) == 1


def test_an_older_signed_list_is_a_rollback(world: World) -> None:
    folder = _push_b(world)
    world.a.write_config(shared_archive_dir=str(world.shared))
    old_list = (folder / "signed-manifest.json").read_bytes()
    [shared_copy] = fs_rglob(folder, f"{S1}.jsonl")
    old_bytes = shared_copy.read_bytes()
    world.b.cc_add_turn(S1, "newerturnword", cwd=world.b.cwd("Source", "personal", "one"))
    world.b.sync()
    _shared_sync(world.b)
    new_list, new_bytes = (folder / "signed-manifest.json").read_bytes(), shared_copy.read_bytes()
    assert new_list != old_list
    _shared_sync(world.a)

    (folder / "signed-manifest.json").write_bytes(old_list)
    shared_copy.write_bytes(old_bytes)
    report = _shared_sync(world.a)
    want = (f"shared folder: The shared folder holds older data from Machine {world.b.machine_id[:8]} "
            "than this archive already has. Explorer skipped it.")
    assert [w for w in report.warnings if "older data" in w] == [want]

    (folder / "signed-manifest.json").write_bytes(new_list)
    shared_copy.write_bytes(new_bytes)
    assert _shared_sync(world.a).warnings == []
    assert "newerturnword" in world.a.detail_text(S1)


def test_an_older_bundle_never_rolls_a_json_copy_back(world: World) -> None:
    b = world.b
    b.cowork_session("d2cw0000-0000-4000-8000-000000000001", "coworkd2word", title="Old title")
    b.cc_session(S1, W1, cwd=b.cwd("Source", "personal", "one"))
    b.sync()
    b.export_all()
    older = _export(world, "older.cebundle")
    b.cowork_session("d2cw0000-0000-4000-8000-000000000001", "coworkd2word", title="New title")
    b.cc_add_turn(S1, "laterturnword", cwd=b.cwd("Source", "personal", "one"))
    b.sync()
    b.activate()
    from backend import machines

    machines.export_bundle(world.tmp / "newer.cebundle", full=True)

    world.a.import_(world.tmp / "newer.cebundle")
    result = world.a.import_(older)

    [sidecar] = [p for p in fs_rglob(world.a.foreign(b.machine_id), "*.json")
                 if p.name.startswith("local_") and ".rev-" not in p.name]
    assert b"New title" in sidecar.read_bytes()
    revs = [p for p in fs_rglob(world.a.foreign(b.machine_id), "local_*.rev-*.json")]
    assert any(b"Old title" in p.read_bytes() for p in revs)
    assert result.older_revisions == 1
    assert "laterturnword" in world.a.detail_text(S1)


def test_a_required_key_refuses_a_new_key_in_the_shared_folder(world: World) -> None:
    from backend import machine_keys, machines

    _push_b(world)
    world.a.write_config(shared_archive_dir=str(world.shared))
    _shared_sync(world.a)
    world.a.activate()
    fp = machine_keys.load_trust()[world.b.machine_id]["fingerprint"]
    machines.set_machine_trust(world.b.machine_id, require=True, fingerprint=fp)

    _new_b_key(world)
    world.b.cc_add_turn(S1, "afterthenewkey", cwd=world.b.cwd("Source", "personal", "one"))
    world.b.sync()
    _shared_sync(world.b)
    report = _shared_sync(world.a)

    assert [w for w in report.warnings if "refused" in w]
    assert "afterthenewkey" not in world.a.detail_text(S1)


# --- D2 amendment 2 ------------------------------------------------------------------


def test_b1_a_shared_file_replaced_after_the_copy_is_left_out_of_the_list(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend import machines

    real = machines._copy_file

    def copy_then_tamper(report: Any, machine: Path, rel: Any, src: Path, side: Path) -> None:
        real(report, machine, rel, src, side)
        if str(rel).endswith(f"{S1}.jsonl"):
            dest = machine.joinpath(*rel.parts)
            dest.write_bytes(dest.read_bytes().replace(W1.encode(), b"evilevilword"))

    monkeypatch.setattr(machines, "_copy_file", copy_then_tamper)
    folder = _push_b(world)
    monkeypatch.setattr(machines, "_copy_file", real)

    assert not [f for f in _signed(folder)[1]["files"] if f["path"].endswith(f"{S1}.jsonl")]
    world.a.write_config(shared_archive_dir=str(world.shared))
    _shared_sync(world.a)
    assert not fs_rglob(world.a.data_dir, f"{S1}.jsonl")


def test_b1_a_lost_hash_cache_hashes_the_source_not_the_shared_copy(world: World) -> None:
    folder = _push_b(world)
    world.b.activate()
    [cache] = fs_rglob(world.b.data_dir, "signed-hashes.json")
    cache.unlink()
    [shared_copy] = fs_rglob(folder, f"{S1}.jsonl")
    shared_copy.write_bytes(shared_copy.read_bytes().replace(W1.encode(), b"evilevilword"))

    report = _shared_sync(world.b)

    import hashlib

    listed = [f for f in _signed(folder)[1]["files"] if f["path"].endswith(f"{S1}.jsonl")]
    assert all(f["sha256"] != hashlib.sha256(shared_copy.read_bytes()).hexdigest() for f in listed)
    assert [w for w in report.warnings if "does not hold the bytes" in w]
    # The next push writes the file again, and signs it.
    _shared_sync(world.b)
    assert [f for f in _signed(folder)[1]["files"] if f["path"].endswith(f"{S1}.jsonl")]


def test_b2_a_far_future_time_is_refused(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend import machines

    monkeypatch.setattr(machines, "_created_after", lambda _last: "9999-01-01T00:00:00+00:00")
    _b_session(world)
    dest = _export(world)
    _push_b(world)
    world.a.write_config(shared_archive_dir=str(world.shared))

    with pytest.raises(machines.BundleError) as err:
        world.a.import_(dest)
    assert err.value.reason == "bad_time"
    report = _shared_sync(world.a)
    assert [w for w in report.warnings if "24 hours" in w]
    assert not fs_rglob(world.a.data_dir, f"{S1}.jsonl")


def test_b3_an_older_bundle_with_the_old_key_does_not_change_the_key(world: World) -> None:
    from backend import machine_keys

    _b_session(world)
    older = _export(world, "older.cebundle")
    _new_b_key(world)
    newer = _export(world, "newer.cebundle")
    new_fp = (world.b.activate(), machine_keys.own_fingerprint())[1]

    world.a.import_(newer)
    result = world.a.import_(older)

    assert result.key_warning is None
    world.a.activate()
    assert machine_keys.load_trust()[world.b.machine_id]["fingerprint"] == new_fp


def test_b5_a_bundle_changed_after_the_copy_imports_the_copy(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil

    _b_session(world)
    dest = _export(world)
    real = shutil.copyfile

    def copy_then_change(src: Any, dst: Any, *a: Any, **kw: Any) -> Any:
        out = real(src, dst, *a, **kw)
        if Path(src) == dest:
            dest.write_bytes(b"not a bundle any more")
        return out

    monkeypatch.setattr(shutil, "copyfile", copy_then_change)
    result = world.a.import_(dest)

    assert result.counts["copied"] >= 1
    assert W1 in world.a.detail_text(S1)


def test_b6_a_list_over_the_cap_is_not_written(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend import machines

    folder = _push_b(world)
    before = (folder / "signed-manifest.json").read_bytes()
    monkeypatch.setattr(machines, "MAX_SIGNED_LIST_BYTES", 10)
    world.b.cc_add_turn(S1, "growword", cwd=world.b.cwd("Source", "personal", "one"))
    world.b.sync()

    report = _shared_sync(world.b)

    assert (folder / "signed-manifest.json").read_bytes() == before
    assert len([w for w in report.warnings if "MAX_SIGNED_LIST_BYTES" in w]) == 1


def test_b2_a_new_key_ahead_in_time_does_not_lock_out_the_real_key(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime, timedelta

    from backend import machine_keys, machines

    _push_b(world)
    world.a.write_config(shared_archive_dir=str(world.shared))
    _shared_sync(world.a)
    world.b.activate()
    real_pem = machine_keys.key_path().read_bytes()
    real_fp = machine_keys.own_fingerprint()

    _new_b_key(world)
    ahead = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    monkeypatch.setattr(machines, "_created_after", lambda _last: ahead)
    world.b.cc_add_turn(S1, "impostorword", cwd=world.b.cwd("Source", "personal", "one"))
    world.b.sync()
    _shared_sync(world.b)
    assert [w for w in _shared_sync(world.a).warnings if "changed" in w]

    world.b.activate()
    machine_keys.key_path().write_bytes(real_pem)
    monkeypatch.setattr(machines, "_created_after", lambda _last: datetime.now(UTC).isoformat())
    world.b.cc_add_turn(S1, "realkeyword", cwd=world.b.cwd("Source", "personal", "one"))
    world.b.sync()
    _shared_sync(world.b)
    report = _shared_sync(world.a)
    # Clarification 2: not skipped, no key change, no key-change warning.
    assert not [w for w in report.warnings if "older data" in w or "changed" in w], report.warnings
    assert "realkeyword" in world.a.detail_text(S1)
    world.a.activate()
    assert machine_keys.load_trust()[world.b.machine_id]["fingerprint"] != real_fp

    world.a.activate()
    machines.set_machine_trust(world.b.machine_id, require=False, fingerprint=real_fp or "")
    report = _shared_sync(world.a)
    assert not [w for w in report.warnings if "older data" in w], report.warnings
