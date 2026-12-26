"""Issue #170 G6b: an Antigravity ``raw/<id>.pb`` moves between machines (coder's unit tests).

Machine B has an older IDE home with two ``.pb`` conversations (``af.write_raw_cases``:
one with a summary row, one without). Its archive copy goes to machine A by a
bundle and by the shared folder. Synthetic data only.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from backend.tests import antigravity_fake as af
from backend.tests._machines_env import Machine, World, make_world

ENV = "CLAUDE_EXPLORER_ANTIGRAVITY_HOMES"
UNREADABLE = "Explorer cannot read this conversation's format. Its file is kept in the archive."
#: The source's modification time of RAW_ONLY; the other machine shows it (no summary time).
MTIME_NS = 1_765_000_000_000_000_000
NEW_PB = af.raw_pb("turnipglade")


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    with make_world(tmp_path, monkeypatch) as w:
        yield w


def _home(m: Machine) -> Path:
    return m.root / "gemini" / af.IDE_HOME_NAME


def _on(m: Machine) -> Machine:
    m.mp.setenv(ENV, str(_home(m)))
    return m.activate()


def _b(world: World, **rules: object) -> Machine:
    b = world.b
    _, only = af.write_raw_cases(_home(b))
    os.utime(only, ns=(MTIME_NS, MTIME_NS))
    _on(b).write_rules(**({"mode": "export", "allow": [{}]} | rules))
    b.sync()
    return b


def _raw(root: Path, conv: str) -> list[Path]:
    return list(root.glob(f"antigravity/*/raw/{conv}.pb"))


def _assert_shown(a: Machine, b: Machine) -> None:
    rows = _on(a).rows("ANTIGRAVITY")
    assert set(rows) == {af.RAW_WITH_ROW, af.RAW_ONLY}
    for row in rows.values():
        assert row.machine_id == b.machine_id
        assert UNREADABLE in row.notices
    assert rows[af.RAW_WITH_ROW].name == af.RAW_TITLE
    assert rows[af.RAW_ONLY].updated_at == datetime.fromtimestamp(MTIME_NS / 1e9, UTC), "the sender's time"
    foreign = a.foreign(b.machine_id)
    for conv in (af.RAW_WITH_ROW, af.RAW_ONLY):
        assert [p.read_bytes() for p in _raw(foreign, conv)] == [af.RAW_PB]


@pytest.mark.parametrize(
    ("rel", "ok"),
    [
        (f"antigravity/0123456789ab/raw/{af.RAW_ONLY}.pb", True),
        ("antigravity/0123456789ab/raw/not-an-id.pb", False),
        (f"antigravity/0123456789ab/conversations/{af.RAW_ONLY}.pb", False),
        (f"antigravity/0123456789ab/transcripts/{af.RAW_ONLY}.pb", False),
        (f"antigravity/0123456789ab/raw/{af.RAW_ONLY}.json", False),
        (f"antigravity/0123456789ab/raw/sub/{af.RAW_ONLY}.pb", False),
        (f"antigravity/0123456789ab/raw/{af.RAW_ONLY}.rev-1.pb", False),
        (f"codex/0123456789ab/raw/{af.RAW_ONLY}.pb", False),
    ],
    ids=["raw", "bad-id", "pb-snap", "pb-log", "raw-json", "raw-sub", "raw-rev", "codex"],
)
def test_valid_relpath_takes_raw_pb_only(rel: str, ok: bool) -> None:
    from backend.machines import valid_relpath

    assert valid_relpath(rel) is ok


def test_a_bundle_carries_the_raw_files(world: World) -> None:
    b = _b(world)
    assert {f.path.rsplit("/", 1)[1] for f in b.preview().files if "/raw/" in f.path} == {
        f"{af.RAW_WITH_ROW}.pb", f"{af.RAW_ONLY}.pb"}
    dest = world.tmp / "raw.cebundle"
    b.export(dest)
    _on(world.a).import_(dest)
    _assert_shown(world.a, b)


def test_the_shared_folder_carries_the_raw_files(world: World) -> None:
    from backend import machines

    b = _b(world)
    b.write_config(shared_archive_dir=str(world.shared))
    machines.sync_shared_folder(_on(b).settings(), "refresh", 10)
    a = world.a
    a.write_config(shared_archive_dir=str(world.shared))
    machines.sync_shared_folder(_on(a).settings(), "refresh", 10)
    _assert_shown(a, b)

    # A changed .pb: the pull replaces the copy, and the old bytes go to a revision.
    af.write_raw_conversation(_home(b), af.RAW_ONLY, NEW_PB)
    _on(b).sync()
    machines.sync_shared_folder(_on(b).settings(), "refresh", 10)
    machines.sync_shared_folder(_on(a).settings(), "refresh", 10)
    foreign = a.foreign(b.machine_id)
    assert [p.read_bytes() for p in _raw(foreign, af.RAW_ONLY)] == [NEW_PB]
    assert [p.read_bytes() for p in foreign.glob(f"antigravity/*/.sync/raw/{af.RAW_ONLY}.rev-1.pb")] == [af.RAW_PB]


def test_a_changed_pb_replaces_the_copy_and_an_older_bundle_does_not(world: World) -> None:
    b = _b(world)
    a = world.a
    first, second = world.tmp / "first.cebundle", world.tmp / "second.cebundle"
    b.export(first)
    af.write_raw_conversation(_home(b), af.RAW_ONLY, NEW_PB)
    _on(b).sync()
    _on(b).export(second)
    assert {f.path for f in b.preview().files} == set(), "an unchanged .pb is not sent again"

    _on(a).import_(first)
    _on(a).import_(second)
    foreign = a.foreign(b.machine_id)
    revs = f"antigravity/*/.sync/raw/{af.RAW_ONLY}.rev-*.pb"
    assert [p.read_bytes() for p in _raw(foreign, af.RAW_ONLY)] == [NEW_PB]
    assert [p.name for p in foreign.glob(revs)] == [f"{af.RAW_ONLY}.rev-1.pb"]

    result = _on(a).import_(first)  # older: its bytes are a revision already
    assert [p.read_bytes() for p in _raw(foreign, af.RAW_ONLY)] == [NEW_PB]
    assert [p.read_bytes() for p in foreign.glob(revs)] == [af.RAW_PB]
    assert result.counts["copied"] == 0


def test_an_older_bundle_keeps_the_newer_pb(world: World) -> None:
    b = _b(world)
    a = world.a
    first, second = world.tmp / "first.cebundle", world.tmp / "second.cebundle"
    b.export(first)
    af.write_raw_conversation(_home(b), af.RAW_ONLY, NEW_PB)
    _on(b).sync()
    _on(b).export(second)

    _on(a).import_(second)  # the newer bundle has only the changed .pb
    result = _on(a).import_(first)
    foreign = a.foreign(b.machine_id)
    assert [p.read_bytes() for p in _raw(foreign, af.RAW_WITH_ROW)] == [af.RAW_PB]
    assert [p.read_bytes() for p in _raw(foreign, af.RAW_ONLY)] == [NEW_PB]
    assert [p.read_bytes() for p in foreign.glob(f"antigravity/*/.sync/raw/{af.RAW_ONLY}.rev-1.pb")] == [af.RAW_PB]
    assert result.older_revisions >= 1


def test_a_pb_over_the_cap_is_skipped_and_the_rest_imports(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend import machines

    b = _b(world)
    dest = world.tmp / "raw.cebundle"
    b.export(dest)
    monkeypatch.setattr(machines, "MAX_RAW_BYTES", len(af.RAW_PB) - 1)
    result = _on(world.a).import_(dest)
    foreign = world.a.foreign(b.machine_id)
    assert not list(foreign.glob("antigravity/*/raw/*.pb"))
    assert list(foreign.glob(f"antigravity/*/conversations/{af.RAW_ONLY}.json")), "the rest imports"
    assert sum("MAX_RAW_BYTES" in w for w in result.warnings) == 2
    assert result.counts["skipped"] == 2

    # The sender skips it too.
    assert not [f for f in _on(b).preview(full=True).files if f.path.endswith(".pb")]


def test_a_pb_without_a_snapshot_goes_alone_and_a_deny_rule_keeps_it(world: World) -> None:
    from backend.antigravity.copier import ID_RE

    b = _b(world)
    snap = next(b.data_dir.glob(f"antigravity/*/conversations/{af.RAW_ONLY}.json"))
    snap.unlink()
    assert ID_RE.fullmatch(af.RAW_ONLY)
    files = {f.path.rsplit("/", 1)[1] for f in _on(b).preview().files}
    assert f"{af.RAW_ONLY}.pb" in files and f"{af.RAW_ONLY}.json" not in files

    b.write_rules(mode="export", allow=[{}], deny=["/nowhere"])
    assert not [f for f in _on(b).preview().files if f.path.endswith(".pb")], "no project: a deny keeps it"


def test_since_reads_the_pb_time_without_a_summary_time(world: World) -> None:
    b = _b(world, since="2026-01-01")
    raws = {f.path.rsplit("/", 1)[1] for f in _on(b).preview().files if f.path.endswith(".pb")}
    assert f"{af.RAW_ONLY}.pb" not in raws, "its .pb time (2025-12) is before since"
