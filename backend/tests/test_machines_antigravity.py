"""Issue #170 G6: Antigravity conversations move to another machine (#92).

Machine B has a synthetic Antigravity CLI home (``antigravity_fake``); its
archive copy (``antigravity/<home_key>/``) goes to machine A through a bundle
and through the shared folder, and lands in ``machines/<B>/antigravity/``.
Synthetic data only.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from backend.tests import antigravity_fake as af
from backend.tests._machines_env import Machine, World, bundle_members, make_world, tree

ENV = "CLAUDE_EXPLORER_ANTIGRAVITY_HOMES"


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    with make_world(tmp_path, monkeypatch) as w:
        yield w


def _on(m: Machine, home: Path | None = None) -> Machine:
    """Point the process at ``m`` and at its Antigravity home (A has none)."""
    m.mp.setenv(ENV, str(home or m.root / "gemini" / af.HOME_NAMES["cli"]))
    return m.activate()


def _b_with_antigravity(world: World, **rules: object) -> Machine:
    b = world.b
    af.build_antigravity_home(b.root / "gemini", "cli")
    _on(b)
    b.write_rules(**({"mode": "export", "allow": [{}]} | rules))
    b.sync()
    return b


def _archive(root: Path) -> dict[str, bytes]:
    """The Antigravity files that travel: no copy state, no artifacts, not the receiver's ``.sync/`` or lock."""
    return {k: v for k, v in tree(root).items()
            if not k.endswith(".meta.json") and "/artifacts/" not in f"/{k}" and "/." not in f"/{k}"}


def _source_log(m: Machine, conv: str) -> Path:
    return m.root / "gemini" / af.HOME_NAMES["cli"] / "brain" / conv / ".system_generated" / "logs" / "transcript_full.jsonl"


AT = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def _rows(m: Machine) -> dict[str, object]:
    _on(m)
    return m.rows("ANTIGRAVITY")


def test_parts_are_the_machine_folders_of_the_registry() -> None:
    from backend.machines import PARTS, Source
    from backend.sources.registry import get_descriptors

    folders = tuple(d.machine_folder for d in get_descriptors() if d.machine_folder)
    assert PARTS == folders
    assert set(Source.__args__) == set(folders)  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("rel", "ok"),
    [
        (f"antigravity/0123456789ab/transcripts/{af.PLAIN}.jsonl", True),
        (f"antigravity/0123456789ab/conversations/{af.PLAIN}.json", True),
        (f"antigravity/0123456789ab/subagents/{af.PARENT}/{af.CHILD}.json", True),
        (f"antigravity/0123456789ab/messages/{af.PARENT}/read.json", True),
        (f"antigravity/0123456789ab/transcripts/{af.PLAIN}.meta.json", False),
        (f"antigravity/0123456789ab/transcripts/{af.PLAIN}.rev-12.jsonl", True),
        (f"antigravity/0123456789ab/transcripts/{af.PLAIN}.rev-0.jsonl", False),
        (f"antigravity/0123456789ab/transcripts/{af.PLAIN}.rev-1.json", False),
        (f"antigravity/0123456789ab/transcripts/{af.PLAIN}.rev-1.meta.json", False),
        (f"antigravity/0123456789ab/transcripts/{af.PLAIN.upper()}.jsonl", False),
        (f"antigravity/0123456789ab/.sync/transcripts/{af.PLAIN}.meta.json", False),
        (f"antigravity/0123456789ab/conversations/{af.PLAIN}.jsonl", False),
        (f"antigravity/0123456789ab/subagents/{af.PARENT}/read.json", False),
        (f"antigravity/0123456789ab/messages/not-an-id/{af.CHILD}.json", False),
        (f"antigravity/0123456789ab/artifacts/{af.PLAIN}/plan.md.metadata.json", False),
        (f"antigravity/0123456789ab/{af.PLAIN}.json", False),
        (f"antigravity/bad.home/conversations/{af.PLAIN}.json", False),
    ],
    ids=["log", "snap", "sub", "read", "meta", "rev", "rev0", "rev-json", "rev-meta", "upper", "dot-sync", "snap-ext", "sub-read", "bad-id", "artifact", "flat", "bad-home"],
)
def test_valid_relpath_takes_the_copier_layout_only(rel: str, ok: bool) -> None:
    from backend.machines import valid_relpath

    assert valid_relpath(rel) is ok


def test_nothing_leaves_by_default(world: World) -> None:
    b = world.b
    af.build_antigravity_home(b.root / "gemini", "cli")
    _on(b)
    b.sync()
    assert _rows(b), "the fake home gives rows"
    assert b.preview().file_count == 0

    b.cc_session("a2c5c5c5-0000-4000-8000-0000000000a6", "ccword")
    b.write_rules(mode="export", allow=[{}])
    assert {f.source for f in b.preview().files} == {"antigravity", "claude-code"}

    b.write_rules(mode="export", allow=[{"source": "antigravity"}])
    files = b.preview().files
    assert {f.source for f in files} == {"antigravity"}
    assert {f.path.split("/")[2] for f in files} == {"conversations", "transcripts", "subagents", "messages"}
    assert not any(f.path.endswith(".meta.json") for f in files), "the copy state never leaves"

    b.write_rules(mode="export", allow=[{"source": "codex"}])
    assert b.preview().file_count == 0


def test_a_bundle_carries_the_antigravity_archive(world: World) -> None:
    b = _b_with_antigravity(world)
    expected = _rows(b)
    assert expected, "the fake home gives rows"
    dest = world.tmp / "ag.cebundle"
    b.export(dest)

    a = _on(world.a)
    a.import_(dest)

    foreign = a.foreign(b.machine_id) / "antigravity"
    assert _archive(foreign) == _archive(b.data_dir / "antigravity")
    rows = _rows(a)
    assert set(rows) == set(expected)
    assert {r.machine_id for r in rows.values()} == {b.machine_id}
    assert not (a.data_dir / "antigravity").exists(), "another machine's copy never goes to A's own folder"


def test_the_shared_folder_carries_the_antigravity_archive(world: World) -> None:
    from backend import machines

    b = _b_with_antigravity(world)
    _source_log(b, af.PLAIN).write_bytes(af.encode_lines([af.user_input(0, AT, "rewrittenword")]))
    _on(b).sync()  # a revision travels too
    assert list((b.data_dir / "antigravity").glob(f"*/transcripts/{af.PLAIN}.rev-1.jsonl"))
    expected = _rows(b)
    assert expected, "the fake home gives rows"
    b.write_config(shared_archive_dir=str(world.shared))
    machines.sync_shared_folder(_on(b).settings(), "refresh", 10)
    assert _archive(world.shared / "machines" / b.machine_id / "antigravity") == _archive(b.data_dir / "antigravity")

    a = world.a
    a.write_config(shared_archive_dir=str(world.shared))
    machines.sync_shared_folder(_on(a).settings(), "refresh", 10)

    assert _archive(a.foreign(b.machine_id) / "antigravity") == _archive(b.data_dir / "antigravity")
    rows = _rows(a)
    assert set(rows) == set(expected)
    assert {r.machine_id for r in rows.values()} == {b.machine_id}


def test_revisions_and_later_steps_reach_the_other_machine(world: World) -> None:
    b = _b_with_antigravity(world)
    a = world.a
    b.export(world.tmp / "first.cebundle")
    _on(a).import_(world.tmp / "first.cebundle")

    # B's step log diverges (its copier keeps the old copy as rev-1), then a step only the old copy holds.
    log = _source_log(b, af.PLAIN)
    old = log.read_bytes()
    log.write_bytes(af.encode_lines([af.user_input(0, AT, "rewrittenword")]))
    _on(b).sync()
    rev = b.data_dir.joinpath("antigravity").glob(f"*/transcripts/{af.PLAIN}.rev-1.jsonl")
    assert [p.read_bytes() for p in rev] == [old]
    _on(b).export(world.tmp / "second.cebundle")
    _on(a).import_(world.tmp / "second.cebundle")

    assert _archive(a.foreign(b.machine_id) / "antigravity") == _archive(b.data_dir / "antigravity")
    assert list(a.foreign(b.machine_id).glob(f"antigravity/*/.sync/transcripts/{af.PLAIN}.meta.json")), \
        "A's own copy state stays apart from B's"
    assert "rewrittenword" in _on(a).detail_text(af.PLAIN)
    # The steps that only rev-1 holds show on A too (the reader reads the copy and its revisions).
    count = _rows(b)[af.PLAIN].message_count
    assert count > 1
    assert _rows(a)[af.PLAIN].message_count == count


def test_a_deny_rule_checks_the_workspaces(world: World) -> None:
    b = world.b
    af.build_antigravity_home(b.root / "gemini", "cli")
    _on(b)
    b.sync()
    snaps = {p.stem: json.loads(p.read_bytes()) for p in (b.data_dir / "antigravity").glob("*/conversations/*.json")}
    spaces = {c: (s.get("summary") or {}).get("workspaces") or [] for c, s in snaps.items()}
    work = next(w[0] for w in spaces.values() if w)

    def sent(deny: str) -> set[str]:
        b.write_rules(mode="export", allow=[{"source": "antigravity"}], deny=[deny])
        return {f.path.split("/")[3].split(".")[0] for f in b.preview().files}

    # Another folder: every conversation with a workspace goes; one with none stays (fail closed).
    assert sent(str(Path(work).parent / "elsewhere")) == {c for c, w in spaces.items() if w}
    assert any(not w for w in spaces.values())
    # The workspace itself: none of its conversations goes.
    assert sent(work) == {c for c, w in spaces.items() if w and work not in w}


MARKER = "zqmarkeruser"


def test_no_carried_file_holds_the_home_path_or_the_user_name(world: World) -> None:
    """The copy state holds the absolute source path; it and nothing else with the home path leaves.

    The conversation's own steps here name no home path (a real step can, as in
    any session: that is conversation content, which the user chose to export).
    """
    from backend import machines

    b = world.b
    home = b.root / "Users" / MARKER / ".gemini" / af.HOME_NAMES["cli"]
    msg = "a6000000-0000-4000-8000-0000000009a1"
    lines = [af.user_input(0, AT, "plan the garden"), af.planner(1, AT, content="Here is the plan.")]
    child_lines = [af.user_input(0, AT, "water the beds")]
    af.write_conversation(home, af.PARENT, lines)
    af.write_conversation(home, af.CHILD, child_lines)
    af.write_subagent(home, af.PARENT, af.CHILD, "gardener", 1, af.CLI_WORK)
    af.write_messages(home, af.PARENT, [af.agent_message(
        msg, sender=af.CHILD, recipient=af.PARENT, at=AT, title="Done", content="The beds are wet.",
        tool="send_message", args={"recipient": af.PARENT}, step_index=0, root=af.PARENT,
    )])
    cli = af.HOME_NAMES["cli"]
    af.write_summaries_db(home, [
        af.summary_row(af.PARENT, lines, app_data_dir=cli, workspace=af.CLI_WORK, project_id=af.CLI_PROJECT),
        af.summary_row(af.CHILD, child_lines, app_data_dir=cli, workspace=af.CLI_WORK, project_id=af.CLI_PROJECT,
                       parent=af.PARENT),
    ])
    _on(b, home)
    b.export_all()
    b.sync()
    metas = list((b.data_dir / "antigravity").glob(f"*/transcripts/{af.PARENT}.meta.json"))
    assert metas and MARKER.encode() in metas[0].read_bytes(), "the local copy state holds the home path"

    dest = world.tmp / "privacy.cebundle"
    _on(b, home).export(dest)
    b.write_config(shared_archive_dir=str(world.shared))
    machines.sync_shared_folder(_on(b, home).settings(), "refresh", 10)

    sent = {**bundle_members(dest), **{f"shared/{k}": v for k, v in tree(world.shared).items()}}
    kinds = {k.split("/antigravity/", 1)[1].split("/")[1] for k in sent if "/antigravity/" in k}
    assert kinds == {"conversations", "transcripts", "subagents", "messages"}
    forms = {MARKER, home.as_posix(), str(home), json.dumps(str(home))[1:-1]}
    leaks = sorted(k for k, v in sent.items() for f in forms if f in k or f.encode() in v)
    assert leaks == []
