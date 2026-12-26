"""#170 G6: Antigravity conversations move to other machines (#92).

The G5-G6-G8b brief, "G6"; PLANS/2026.12.16-antigravity-source.md 4.1:
another machine's conversations go to ``machines/<machine_id>/antigravity/<home_key>/``.

- An export bundle and an import, and a shared-folder push and pull, carry
  this machine's Antigravity archive (``antigravity/<home_key>/``). On the
  other machine the registered ANTIGRAVITY source lists them, with that
  machine's id.
- "Nothing leaves by default": with no export rules (mode "off") or in
  "receive-only", no Antigravity file leaves.
- Signing (D2) covers the Antigravity files: a changed file is refused.
- This machine's own copy of a conversation wins over another machine's
  newer copy (A5).

The homes come from ``backend.tests.antigravity_fake``; the copier
(``backend.antigravity.copier.sync_home``) copies them into each machine's
archive. Synthetic data only.

Each test marked ``xfail(strict=True, reason="170 G6 coder")`` fails today
because ``backend.machines`` carries no ``antigravity/`` file.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from backend.tests import antigravity_fake as af
from backend.tests._machines_env import (
    Machine,
    World,
    bundle_manifest,
    bundle_members,
    fs_rglob,
    make_world,
    member_of,
    rewrite_member,
    tree,
)

#: A conversation of the tests' own (not a fake case), lowercase hex for ID_RE.
ORCHARD = "a6000000-0000-4000-8000-0000000006a1"


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    with make_world(tmp_path, monkeypatch) as w:
        yield w


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _gemini(m: Machine) -> Path:
    return m.root / "gemini"


def _build(m: Machine, *kinds: af.Kind) -> list[Path]:
    """The fake homes of ``m`` (``kinds`` in order), each copied into its archive."""
    homes = [af.build_antigravity_home(_gemini(m), kind) for kind in kinds]
    for home in homes:
        _copy(m, home)
    return homes


def _copy(m: Machine, home: Path) -> Path:
    """One copier pass of ``home`` into ``m``'s archive; returns ``antigravity/<home_key>``."""
    from backend.antigravity.copier import sync_home
    from backend.archive_sync import SyncReport, home_key

    archive = m.data_dir / "antigravity" / home_key(home)
    report = SyncReport()
    sync_home(home, archive, report)
    assert report.counts.get("errors", 0) == 0, report.warnings
    return archive


def _orchard(home: Path, word: str, day: str, *, turns: int = 1) -> None:
    """ORCHARD in ``home`` (a CLI home): ``turns`` question-and-answer pairs that name ``word``.

    Turn ``n`` is on ``day`` + ``n`` days, so more turns only append lines. The
    summary database holds only ORCHARD's row.
    """
    lines: list[dict[str, Any] | str] = []
    for n in range(turns):
        t = datetime.fromisoformat(f"{day}T10:00:00+00:00") + timedelta(days=n)
        lines += [
            af.user_input(2 * n, t, f"Name tree {n}: {word}{n}"),
            af.planner(2 * n + 1, t, content=f"Tree {n} is {word}{n}."),
        ]
    # write_steps_db makes the steps database anew.
    (home / "conversations" / f"{ORCHARD}.db").unlink(missing_ok=True)
    af.write_conversation(home, ORCHARD, lines)
    db = home / "conversation_summaries.db"
    for suffix in ("", "-wal", "-shm"):
        Path(f"{db}{suffix}").unlink(missing_ok=True)
    af.write_summaries_db(
        home,
        [
            af.summary_row(
                ORCHARD,
                lines,
                app_data_dir=af.HOME_NAMES["cli"],
                workspace=None,
                project_id=af.CLI_PROJECT,
                title=f"Orchard {word}",
            )
        ],
    )


def _rows(m: Machine) -> dict[str, Any]:
    from backend.sources.antigravity import clear_antigravity_caches

    m.activate()
    clear_antigravity_caches()
    return m.rows("ANTIGRAVITY")


def _foreign_home(world: World, home: Path) -> Path:
    """Where A keeps B's archive of ``home``."""
    from backend.archive_sync import home_key

    return world.a.foreign(world.b.machine_id) / "antigravity" / home_key(home)


def _is_file(path: Path) -> bool:
    from backend.long_paths import fs_path

    return fs_path(path).is_file()


def _read(path: Path) -> bytes:
    from backend.long_paths import fs_path

    return fs_path(path).read_bytes()


def _bundle(world: World, name: str = "ag.cebundle", **kw: Any) -> Path:
    dest = world.tmp / name
    world.b.export(dest, **kw)
    return dest


def _ag_entries(dest: Path) -> list[dict[str, Any]]:
    _, manifest = bundle_manifest(dest)
    return [f for f in manifest["files"] if f["path"].startswith("antigravity/")]


def _share(world: World, *machines: Machine) -> None:
    for m in machines:
        m.write_config(shared_archive_dir=str(world.shared))


def _shared_sync(m: Machine) -> Any:
    from backend import machines

    return machines.sync_shared_folder(m.settings(), "refresh", 10)


def _b_shared(world: World) -> Path:
    return world.shared / "machines" / world.b.machine_id


def _assert_b_rows_on_a(world: World, homes: list[Path]) -> None:
    """A lists every Antigravity row that B lists, as B's, from A's copy of B's archive."""
    b_rows = _rows(world.b)
    assert b_rows, "B lists no Antigravity row: the fixture is wrong"
    a_rows = _rows(world.a)

    assert set(a_rows) == set(b_rows)
    for conv in b_rows:
        assert a_rows[conv].machine_id == world.b.machine_id, conv
        assert any(
            _is_file(_foreign_home(world, h) / "conversations" / f"{conv}.json")
            for h in homes
        ), conv


# ---------------------------------------------------------------------------
# A bundle round trip
# ---------------------------------------------------------------------------


def test_a_bundle_carries_the_antigravity_archive_of_every_home(world: World) -> None:
    from backend.archive_sync import home_key

    cli, desktop = _build(world.b, "cli", "desktop")
    world.b.export_all()

    dest = _bundle(world)

    prefix, _ = bundle_manifest(dest)
    members = bundle_members(dest)
    paths = {f["path"] for f in _ag_entries(dest)}
    for home, conv in ((cli, af.PLAIN), (desktop, af.NO_WORKSPACE)):
        key = home_key(home)
        assert f"antigravity/{key}/conversations/{conv}.json" in paths, sorted(paths)
        rel = f"antigravity/{key}/transcripts/{conv}.jsonl"
        assert rel in paths, sorted(paths)
        archived = _read(world.b.data_dir / rel)
        assert members[member_of(prefix, rel)] == archived


def test_an_imported_bundle_lists_the_other_machines_antigravity_rows(
    world: World,
) -> None:
    homes = _build(world.b, "cli", "desktop")
    world.b.export_all()
    dest = _bundle(world)

    result = world.a.import_(dest)

    assert result.machine_id == world.b.machine_id
    _assert_b_rows_on_a(world, homes)
    assert "lantern" in world.a.detail_text(af.PLAIN)
    # The import writes only into B's folder: A's own Antigravity archive stays empty.
    assert tree(world.a.data_dir / "antigravity") == {}


def test_a_later_bundle_carries_the_new_steps_and_the_import_appends_them(
    world: World,
) -> None:
    home = _gemini(world.b) / af.HOME_NAMES["cli"]
    _orchard(home, "maple", "2026-12-18")
    _copy(world.b, home)
    world.b.export_all()
    world.a.import_(_bundle(world, "first.cebundle"))
    assert "maple0" in world.a.detail_text(ORCHARD)

    _orchard(home, "maple", "2026-12-18", turns=2)
    archive = _copy(world.b, home)
    second = _bundle(world, "second.cebundle")

    [entry] = [
        f for f in _ag_entries(second) if f["path"].endswith(f"/{ORCHARD}.jsonl")
    ]
    assert entry["offset"] > 0, "an incremental bundle carries only the new bytes"
    world.a.import_(second)

    copy = _foreign_home(world, home) / "transcripts" / f"{ORCHARD}.jsonl"
    assert _read(copy) == _read(archive / "transcripts" / f"{ORCHARD}.jsonl")
    assert "maple1" in world.a.detail_text(ORCHARD)


# ---------------------------------------------------------------------------
# The shared sync folder
# ---------------------------------------------------------------------------


def _push_b(world: World) -> list[Path]:
    homes = _build(world.b, "cli", "desktop")
    _share(world, world.b)
    world.b.export_all()
    _shared_sync(world.b)
    return homes


def test_a_push_and_a_pull_list_the_other_machines_antigravity_rows(
    world: World,
) -> None:
    from backend.archive_sync import home_key

    homes = _push_b(world)
    for home in homes:
        pushed = _b_shared(world) / "antigravity" / home_key(home) / "conversations"
        assert fs_rglob(pushed, "*.json"), f"nothing pushed of {home.name}"
    _share(world, world.a)

    _shared_sync(world.a)

    _assert_b_rows_on_a(world, homes)
    assert "lantern" in world.a.detail_text(af.PLAIN)


# ---------------------------------------------------------------------------
# Nothing leaves by default
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "mode", [None, "off", "receive-only"], ids=["default", "off", "receive"]
)
def test_nothing_of_antigravity_leaves_unless_the_mode_is_export(
    world: World, mode: str | None
) -> None:
    from backend import machines

    _build(world.b, "cli", "desktop")
    if mode is not None:
        world.b.write_rules(mode=mode, allow=[{}])
    _share(world, world.b)

    world.b.activate()
    assert machines.load_export_rules().mode == (mode or "off")
    assert machines.preview_export().files == []
    with pytest.raises(machines.BundleError) as err:
        world.b.export(world.tmp / "never.cebundle")
    assert err.value.reason == "export_off"
    _shared_sync(world.b)

    assert not (world.tmp / "never.cebundle").exists()
    assert [p for p in tree(world.shared) if "antigravity" in p] == []


def test_an_allow_rule_for_antigravity_sends_only_antigravity(world: World) -> None:
    from backend import machines

    _build(world.b, "cli")
    world.b.cc_session("a6c0c0c0-0000-4000-8000-000000000001", "claudecodeword")
    world.b.sync()
    world.b.write_rules(mode="export", allow=[{"source": "antigravity"}])

    world.b.activate()
    files = machines.preview_export().files

    assert files, "an allow rule for antigravity sends its conversations"
    assert {f.source for f in files} == {"antigravity"}
    assert all(f.path.startswith("antigravity/") for f in files)


def test_an_allow_rule_for_another_source_sends_no_antigravity_file(
    world: World,
) -> None:
    from backend import machines

    _build(world.b, "cli")
    world.b.cc_session("a6c0c0c0-0000-4000-8000-000000000002", "claudecodeword")
    world.b.sync()
    world.b.write_rules(mode="export", allow=[{"source": "claude-code"}])

    world.b.activate()
    files = machines.preview_export().files

    assert files, "the claude-code session leaves: the rules are in force"
    assert [f.path for f in files if f.path.startswith("antigravity/")] == []


# ---------------------------------------------------------------------------
# Signing covers the Antigravity files (D2)
# ---------------------------------------------------------------------------


def test_a_bundle_with_a_changed_antigravity_file_is_refused(world: World) -> None:
    import hashlib

    from backend import machines

    _build(world.b, "cli")
    world.b.export_all()
    dest = _bundle(world)
    prefix, manifest = bundle_manifest(dest)
    entries = [
        f
        for f in manifest["files"]
        if f["path"].endswith(f"transcripts/{af.PLAIN}.jsonl")
    ]
    assert len(entries) == 1, "the bundle carries the PLAIN transcript once"
    [entry] = entries
    name = member_of(prefix, entry["path"])
    changed = bundle_members(dest)[name].replace(b"lantern", b"lanxern")
    assert b"lanxern" in changed
    # The file and its manifest entry change together: only the signature can see it.
    rewrite_member(dest, name, changed)
    entry["sha256"] = hashlib.sha256(changed).hexdigest()
    entry["bytes"] = len(changed)
    rewrite_member(dest, prefix + "manifest.json", json.dumps(manifest).encode("utf-8"))

    with pytest.raises(machines.BundleError) as err:
        world.a.import_(dest)

    assert err.value.reason == "bad_signature"
    assert tree(world.a.data_dir / "machines") == {}


def test_a_changed_antigravity_file_in_the_shared_folder_is_not_pulled(
    world: World,
) -> None:
    from backend.archive_sync import home_key

    [cli] = _build(world.b, "cli")
    _share(world, world.b)
    world.b.export_all()
    _shared_sync(world.b)
    transcripts = _b_shared(world) / "antigravity" / home_key(cli) / "transcripts"
    pushed = fs_rglob(transcripts, f"{af.PLAIN}.jsonl")
    assert len(pushed) == 1, "the push carries the PLAIN transcript once"
    [shared] = pushed
    shared.write_bytes(shared.read_bytes().replace(b"lantern", b"lanxern"))
    _share(world, world.a)

    _shared_sync(world.a)

    foreign = _foreign_home(world, cli) / "transcripts"
    assert not _is_file(foreign / f"{af.PLAIN}.jsonl")
    assert _is_file(foreign / f"{af.TOOLS}.jsonl"), "the other files still come in"
    assert all(b"lanxern" not in data for data in tree(world.a.data_dir).values())


# ---------------------------------------------------------------------------
# This machine's copy wins (A5)
# ---------------------------------------------------------------------------


def test_this_machines_copy_wins_over_another_machines_newer_copy(world: World) -> None:
    a_home = _gemini(world.a) / af.HOME_NAMES["cli"]
    b_home = _gemini(world.b) / af.HOME_NAMES["cli"]
    _orchard(a_home, "aspen", "2026-12-17")
    _copy(world.a, a_home)
    _orchard(b_home, "birch", "2026-12-20")
    _copy(world.b, b_home)
    world.b.export_all()
    world.a.import_(_bundle(world))
    # B's newer copy arrived: the rule below has two copies to choose from.
    assert _is_file(_foreign_home(world, b_home) / "conversations" / f"{ORCHARD}.json")

    rows = _rows(world.a)

    assert rows[ORCHARD].machine_id != world.b.machine_id
    text = world.a.detail_text(ORCHARD)
    assert "aspen0" in text
    assert "birch0" not in text
