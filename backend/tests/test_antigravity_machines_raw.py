"""#170 G6b: the raw ``.pb`` files of Antigravity move between machines (#92).

The G6b brief: G8b keeps an older IDE conversation that Explorer cannot read
as ``antigravity/<home_key>/raw/<id>.pb``. A bundle and the shared folder now
carry that file, signed like every other file (D2), so the other machine lists
the conversation with the machine chip and the G8b notice.

- A ``.pb`` is a whole binary file: the newest bytes replace the receiving
  copy, and the old bytes first go to ``.sync/raw/<id>.rev-<n>.pb``. An older
  bundle never replaces the copy.
- Nothing leaves by default; a deny rule keeps a raw-only conversation (no
  workspace) on this machine; ``since`` uses the raw file's time when no
  summary gives one.
- A ``.pb`` over the byte cap is skipped with a warning; the rest imports.

Machine B gets a synthetic CLI home (``antigravity_fake``) with the G8b raw
cases: ``RAW_WITH_ROW`` (a ``.pb`` and a summary row), ``RAW_ONLY`` (a ``.pb``
only), and a ``.pb`` beside ``PLAIN``'s step log. Synthetic data only.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from backend.sources.antigravity import UNREADABLE
from backend.tests import antigravity_fake as af
from backend.tests._machines_env import (
    Machine,
    World,
    bundle_manifest,
    bundle_members,
    make_world,
    member_of,
    rewrite_member,
    tree,
)

RAW_CASES = (af.RAW_WITH_ROW, af.RAW_ONLY)
NEW_PB = af.raw_pb("newerpbbytes")


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    with make_world(tmp_path, monkeypatch) as w:
        yield w


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _home(m: Machine) -> Path:
    return m.root / "gemini" / af.HOME_NAMES["cli"]


def _key(home: Path) -> str:
    from backend.archive_sync import home_key

    return home_key(home)


def _copy(m: Machine, home: Path) -> Path:
    """One copier pass of ``home`` into ``m``'s archive; returns ``antigravity/<home_key>``."""
    from backend.antigravity.copier import sync_home
    from backend.archive_sync import SyncReport

    m.activate()
    archive = m.data_dir / "antigravity" / _key(home)
    report = SyncReport()
    sync_home(home, archive, report)
    assert report.counts.get("errors", 0) == 0, report.warnings
    return archive


def _b_with_raw(world: World, **rules: Any) -> Path:
    """B's CLI home with the raw cases, copied into B's archive; the rules send everything."""
    home = af.build_antigravity_home(world.b.root / "gemini", "cli")
    af.write_raw_cases(home)
    af.write_raw_conversation(home, af.PLAIN)  # beside a step log: never copied to raw/
    _copy(world.b, home)
    world.b.write_rules(**({"mode": "export", "allow": [{}]} | rules))
    return home


def _raw_rel(home: Path, conv: str) -> str:
    return f"antigravity/{_key(home)}/raw/{conv}.pb"


def _read(path: Path) -> bytes:
    from backend.long_paths import fs_path

    return fs_path(path).read_bytes()


def _exists(path: Path) -> bool:
    from backend.long_paths import fs_path

    return fs_path(path).exists()


def _b_raw(world: World, home: Path, conv: str) -> bytes:
    return _read(world.b.data_dir / _raw_rel(home, conv))


def _a_raw(world: World, home: Path, conv: str) -> Path:
    return world.a.foreign(world.b.machine_id) / _raw_rel(home, conv)


def _a_revision(world: World, home: Path, conv: str, n: int) -> Path:
    return (
        world.a.foreign(world.b.machine_id)
        / "antigravity"
        / _key(home)
        / ".sync"
        / "raw"
        / f"{conv}.rev-{n}.pb"
    )


def _bundle(world: World, name: str, **kw: Any) -> Path:
    dest = world.tmp / name
    world.b.export(dest, **kw)
    return dest


def _raw_paths(paths: Any) -> set[str]:
    return {p for p in paths if "/raw/" in p}


def _rows(m: Machine) -> dict[str, Any]:
    from backend.sources.antigravity import clear_antigravity_caches

    m.activate()
    clear_antigravity_caches()
    return m.rows("ANTIGRAVITY")


def _shared_sync(m: Machine) -> Any:
    from backend import machines

    return machines.sync_shared_folder(m.settings(), "refresh", 10)


def _assert_a_shows_the_raw_rows(world: World, home: Path) -> None:
    """A has B's raw bytes, and lists each raw-only conversation as B's, with the notice only."""
    for conv in RAW_CASES:
        copy = _a_raw(world, home, conv)
        assert _exists(copy), f"no raw copy of {conv} on A"
        assert _read(copy) == _b_raw(world, home, conv), conv
    rows = _rows(world.a)
    for conv in RAW_CASES:
        assert conv in rows, f"A does not list {conv}"
        row = rows[conv]
        assert row.machine_id == world.b.machine_id, conv
        assert UNREADABLE in row.notices, (conv, row.notices)
        assert row.human_message_count == 0, conv
    assert rows[af.RAW_WITH_ROW].name == af.RAW_TITLE
    assert rows[af.RAW_ONLY].name == f"Antigravity conversation {af.RAW_ONLY[:8]}"
    for conv in RAW_CASES:
        detail = world.a.store().get_conversation(conv)
        assert detail is not None, conv
        text = json.dumps(detail.model_dump(exclude={"file_path"}), default=str)
        assert UNREADABLE in text, conv
        assert af.RAW_WORD not in text, conv
        assert all(m.sender != "human" for m in detail.messages), conv


# ---------------------------------------------------------------------------
# A guard on the fixture (no coder code)
# ---------------------------------------------------------------------------


def test_b_lists_its_raw_only_conversations_and_keeps_no_raw_file_beside_a_step_log(
    world: World,
) -> None:
    home = _b_with_raw(world)
    archive = world.b.data_dir / "antigravity" / _key(home)
    for conv in RAW_CASES:
        assert _read(archive / "raw" / f"{conv}.pb") == af.RAW_PB, conv
    assert not _exists(archive / "raw" / f"{af.PLAIN}.pb")
    assert _exists(archive / "transcripts" / f"{af.PLAIN}.jsonl")
    rows = _rows(world.b)
    for conv in RAW_CASES:
        assert UNREADABLE in rows[conv].notices, conv


# ---------------------------------------------------------------------------
# A bundle round trip
# ---------------------------------------------------------------------------


def test_a_bundle_carries_the_raw_files_whole(world: World) -> None:
    home = _b_with_raw(world)
    dest = _bundle(world, "raw.cebundle")

    prefix, manifest = bundle_manifest(dest)
    entries = {f["path"]: f for f in manifest["files"]}
    members = bundle_members(dest)
    assert _raw_paths(entries) == {_raw_rel(home, c) for c in RAW_CASES}
    for conv in RAW_CASES:
        entry = entries[_raw_rel(home, conv)]
        data = _b_raw(world, home, conv)
        assert (entry["offset"], entry["bytes"]) == (0, len(data))
        assert entry["sha256"] == hashlib.sha256(data).hexdigest()
        assert members[member_of(prefix, entry["path"])] == data
        assert f"antigravity/{_key(home)}/conversations/{conv}.json" in entries, conv


def test_an_imported_bundle_lists_the_raw_only_rows_with_the_notice(
    world: World,
) -> None:
    home = _b_with_raw(world)
    dest = _bundle(world, "raw.cebundle")

    result = world.a.import_(dest)

    assert result.machine_id == world.b.machine_id
    _assert_a_shows_the_raw_rows(world, home)
    assert not _exists(world.a.data_dir / "antigravity"), (
        "B's files never go to A's own folder"
    )


def test_a_raw_only_conversation_without_a_snapshot_still_leaves_as_its_own_session(
    world: World,
) -> None:
    home = _b_with_raw(world)
    snap = (
        world.b.data_dir
        / "antigravity"
        / _key(home)
        / "conversations"
        / f"{af.RAW_ONLY}.json"
    )
    os.unlink(snap)

    files = world.b.preview().files

    [raw] = [f for f in files if f.path == _raw_rel(home, af.RAW_ONLY)]
    assert raw.source == "antigravity"
    assert raw.project is None


# ---------------------------------------------------------------------------
# The shared folder
# ---------------------------------------------------------------------------


def test_a_push_and_a_pull_carry_the_raw_files(world: World) -> None:
    home = _b_with_raw(world)
    world.b.write_config(shared_archive_dir=str(world.shared))
    _shared_sync(world.b)
    b_folder = world.shared / "machines" / world.b.machine_id
    for conv in RAW_CASES:
        assert _read(b_folder / _raw_rel(home, conv)) == _b_raw(world, home, conv), conv
    signed = json.loads(
        base64.b64decode(
            json.loads(_read(b_folder / "signed-manifest.json"))["manifest"]
        )
    )
    listed = {f["path"]: f for f in signed["files"]}
    for conv in RAW_CASES:
        data = _b_raw(world, home, conv)
        assert (
            listed[_raw_rel(home, conv)]["sha256"] == hashlib.sha256(data).hexdigest()
        ), "signed (D2)"
    world.a.write_config(shared_archive_dir=str(world.shared))

    _shared_sync(world.a)

    _assert_a_shows_the_raw_rows(world, home)


# ---------------------------------------------------------------------------
# A changed .pb, and an older bundle
# ---------------------------------------------------------------------------


def _change_raw_only(world: World, home: Path) -> None:
    af.write_raw_conversation(home, af.RAW_ONLY, NEW_PB)
    _copy(world.b, home)
    assert _b_raw(world, home, af.RAW_ONLY) == NEW_PB


def test_a_changed_pb_replaces_the_copy_and_the_old_bytes_become_a_revision(
    world: World,
) -> None:
    home = _b_with_raw(world)
    world.a.import_(_bundle(world, "first.cebundle"))
    assert _read(_a_raw(world, home, af.RAW_ONLY)) == af.RAW_PB

    _change_raw_only(world, home)
    second = _bundle(world, "second.cebundle")
    _, manifest = bundle_manifest(second)
    [entry] = [f for f in manifest["files"] if f["path"] == _raw_rel(home, af.RAW_ONLY)]
    assert (entry["offset"], entry["bytes"]) == (0, len(NEW_PB)), (
        "no incremental part: the whole file"
    )
    world.a.import_(second)
    world.a.import_(second)  # the same bundle again adds no revision

    assert _read(_a_raw(world, home, af.RAW_ONLY)) == NEW_PB
    assert _read(_a_revision(world, home, af.RAW_ONLY, 1)) == af.RAW_PB
    assert not _exists(_a_revision(world, home, af.RAW_ONLY, 2))
    assert UNREADABLE in _rows(world.a)[af.RAW_ONLY].notices


def test_an_older_bundle_never_replaces_the_raw_copy(world: World) -> None:
    from backend import machines

    home = _b_with_raw(world)
    older = _bundle(world, "older.cebundle")
    _change_raw_only(world, home)
    world.b.activate()
    machines.export_bundle(world.tmp / "newer.cebundle", full=True)

    world.a.import_(world.tmp / "newer.cebundle")
    world.a.import_(older)

    assert _read(_a_raw(world, home, af.RAW_ONLY)) == NEW_PB
    assert _read(_a_revision(world, home, af.RAW_ONLY, 1)) == af.RAW_PB


# ---------------------------------------------------------------------------
# valid_relpath
# ---------------------------------------------------------------------------

HOME = "0123456789ab"
ID = af.RAW_ONLY


def test_valid_relpath_accepts_a_raw_file() -> None:
    from backend.machines import valid_relpath

    assert valid_relpath(f"antigravity/{HOME}/raw/{ID}.pb") is True


@pytest.mark.parametrize(
    "rel",
    [
        f"antigravity/{HOME}/raw/{ID.upper()}.pb",
        f"antigravity/{HOME}/raw/not-an-id.pb",
        f"antigravity/{HOME}/raw/{ID}x.pb",
        f"antigravity/{HOME}/raw/{ID}.json",
        f"antigravity/{HOME}/raw/{ID}.jsonl",
        f"antigravity/{HOME}/raw/{ID}.rev-1.pb",
        f"antigravity/{HOME}/raw/{ID}.pb.meta.json",
        f"antigravity/{HOME}/raw/sub/{ID}.pb",
        f"antigravity/{HOME}/raw/{ID}/{ID}.pb",
        f"antigravity/{HOME}/.sync/raw/{ID}.rev-1.pb",
        f"antigravity/{HOME}/transcripts/{ID}.pb",
        f"antigravity/{HOME}/conversations/{ID}.pb",
        f"antigravity/{HOME}/{ID}.pb",
        f"antigravity/bad.home/raw/{ID}.pb",
        f"codex/{HOME}/raw/{ID}.pb",
        f"claude-code/projects/p/raw/{ID}.pb",
        f"cowork/d/o/raw/{ID}.pb",
    ],
    ids=[
        "upper",
        "not-id",
        "id-x",
        "json",
        "jsonl",
        "rev",
        "meta",
        "sub",
        "id-dir",
        "dot-sync",
        "transcripts",
        "conversations",
        "flat",
        "bad-home",
        "codex",
        "cc",
        "cowork",
    ],
)
def test_valid_relpath_refuses_every_other_pb_and_raw_path(rel: str) -> None:
    from backend.machines import valid_relpath

    assert valid_relpath(rel) is False


# ---------------------------------------------------------------------------
# The export rules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "mode", [None, "off", "receive-only"], ids=["default", "off", "receive"]
)
def test_no_raw_file_leaves_unless_the_mode_is_export(
    world: World, mode: str | None
) -> None:
    from backend import machines

    home = af.build_antigravity_home(world.b.root / "gemini", "cli")
    af.write_raw_cases(home)
    _copy(world.b, home)
    if mode is not None:
        world.b.write_rules(mode=mode, allow=[{}])
    world.b.write_config(shared_archive_dir=str(world.shared))

    assert world.b.preview().files == []
    with pytest.raises(machines.BundleError):
        world.b.export(world.tmp / "never.cebundle")
    _shared_sync(world.b)

    assert [p for p in tree(world.shared) if p.endswith(".pb")] == []


def test_a_deny_rule_keeps_a_raw_only_conversation_home(world: World) -> None:
    home = _b_with_raw(world, allow=[{"source": "antigravity"}])
    wanted = {_raw_rel(home, c) for c in RAW_CASES}
    assert _raw_paths(f.path for f in world.b.preview().files) == wanted, (
        "with no deny rule, the raw files go"
    )

    world.b.write_rules(
        mode="export",
        allow=[{"source": "antigravity"}],
        deny=[str(Path(af.CLI_WORK).parent / "elsewhere")],
    )
    files = {f.path for f in world.b.preview().files}

    assert _raw_paths(files) == set(), (
        "no workspace to check: the deny rule fails closed"
    )
    assert f"antigravity/{_key(home)}/transcripts/{af.PLAIN}.jsonl" in files, (
        "a conversation with a workspace goes"
    )


def test_since_uses_the_raw_files_time_when_no_summary_gives_one(world: World) -> None:
    home = af.build_antigravity_home(world.b.root / "gemini", "cli")
    af.write_raw_cases(home)
    when = datetime(2025, 6, 1, 12, 0, tzinfo=UTC).timestamp()
    for conv in RAW_CASES:
        os.utime(home / "conversations" / f"{conv}.pb", (when, when))
    _copy(world.b, home)
    raw_only = _raw_rel(home, af.RAW_ONLY)

    world.b.write_rules(mode="export", allow=[{}], since="2025-05-01")
    assert _raw_paths(f.path for f in world.b.preview().files) == {
        _raw_rel(home, c) for c in RAW_CASES
    }

    world.b.write_rules(mode="export", allow=[{}], since="2025-07-01")
    later = _raw_paths(f.path for f in world.b.preview().files)
    assert raw_only not in later, "the raw file's time is before since"
    assert _raw_rel(home, af.RAW_WITH_ROW) in later, (
        "the summary time (2026) is after since"
    )


# ---------------------------------------------------------------------------
# Signing, the byte cap, and a conversation with a step log
# ---------------------------------------------------------------------------


def test_a_bundle_with_a_changed_raw_file_is_refused(world: World) -> None:
    from backend import machines

    home = _b_with_raw(world)
    dest = _bundle(world, "raw.cebundle")
    prefix, manifest = bundle_manifest(dest)
    [entry] = [f for f in manifest["files"] if f["path"] == _raw_rel(home, af.RAW_ONLY)]
    name = member_of(prefix, entry["path"])
    changed = bundle_members(dest)[name].replace(af.RAW_WORD.encode(), b"kohlrabiquilx")
    rewrite_member(dest, name, changed)
    entry["sha256"] = hashlib.sha256(changed).hexdigest()
    rewrite_member(dest, prefix + "manifest.json", json.dumps(manifest).encode("utf-8"))

    with pytest.raises(machines.BundleError) as err:
        world.a.import_(dest)

    assert err.value.reason == "bad_signature"
    assert tree(world.a.data_dir / "machines") == {}


def _raw_cap_name() -> str:
    """The brief names no constant: the one ``MAX_*_BYTES`` of ``backend.machines`` for raw files."""
    from backend import machines

    names = [n for n in vars(machines) if re.fullmatch(r"MAX_\w*(RAW|PB)\w*_BYTES", n)]
    assert len(names) == 1, f"one named byte cap of the raw files expected, got {names}"
    return names[0]


def test_a_pb_over_the_cap_is_skipped_with_a_warning_and_the_rest_imports(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend import machines

    home = _b_with_raw(world)
    dest = _bundle(world, "raw.cebundle")
    assert _raw_paths(f["path"] for f in bundle_manifest(dest)[1]["files"]), (
        "the bundle carries the raw files"
    )
    cap = _raw_cap_name()
    assert getattr(machines, cap) >= 1 << 20, "a real .pb is far larger than the fake's"
    monkeypatch.setattr(machines, cap, len(af.RAW_PB) - 1)

    result = world.a.import_(dest)

    for conv in RAW_CASES:
        assert not _exists(_a_raw(world, home, conv)), conv
        assert any(conv in w for w in result.warnings), (conv, result.warnings)
    foreign = world.a.foreign(world.b.machine_id) / "antigravity" / _key(home)
    assert _read(foreign / "transcripts" / f"{af.PLAIN}.jsonl") == _read(
        world.b.data_dir
        / "antigravity"
        / _key(home)
        / "transcripts"
        / f"{af.PLAIN}.jsonl"
    )
    assert "lantern" in world.a.detail_text(af.PLAIN)


def test_a_conversation_with_a_step_log_sends_no_raw_file(world: World) -> None:
    home = _b_with_raw(world)
    assert (home / "conversations" / f"{af.PLAIN}.pb").is_file(), (
        "the source has a .pb beside the step log"
    )
    dest = _bundle(world, "raw.cebundle")
    paths = {f["path"] for f in bundle_manifest(dest)[1]["files"]}

    assert _raw_paths(paths), "the bundle carries raw files at all"
    assert _raw_rel(home, af.PLAIN) not in paths
    assert f"antigravity/{_key(home)}/transcripts/{af.PLAIN}.jsonl" in paths
