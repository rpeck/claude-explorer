"""Issue #46 P1-05: the coder's own checks of Claude Code membership.

The tester's suite is ``test_46_cc_membership.py``; these are small guards
for the rules the coder relies on: workflows, tagged internal runs, the
stale-copy meta rule, containment before every read, and ``fullmatch`` ids.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from backend import cc_subagents as cs
from backend.long_paths import display_path
from backend.tests.fixtures import subagents_gen as gen


@pytest.fixture(scope="module")
def tree(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, bool]:
    root = tmp_path_factory.mktemp("p105_tree")
    return root, gen.write(root, big=False)


def _case(root: Path, name: str) -> dict[str, Any]:
    return next(c for c in json.loads((root / "claude" / "cases.json").read_text()) if c["name"] == name)


def _session(root: Path, case: dict[str, Any]) -> Path:
    return root / "claude" / "projects" / case["project"] / f"{case['session']}.jsonl"


@pytest.fixture
def read_spy(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    seen: list[Path] = []
    real = cs._first_object

    def spy(path: Path) -> Any:
        seen.append(Path(display_path(path)))  # Windows passes the ``\\?\`` form (fs_path)
        return real(path)

    monkeypatch.setattr(cs, "_first_object", spy)
    cs._sidecar_cache.clear()
    return seen


def test_live_session_files(tree: tuple[Path, bool], read_spy: list[Path]) -> None:
    root, linked = tree
    case = _case(root, "live")
    found = cs.discover_session_files(_session(root, case))
    by_id = {a.agent_id: a for a in found.agents}
    internal = {a.agent_id: a.internal_kind for a in found.agents if a.is_internal}
    assert internal == {i: ("compact" if i.startswith("acompact-") else "aside_question") for i in case["internal"]}
    for agent_id, layout in case["agents"].items():
        assert by_id[agent_id].layout == layout
    wf = next(a for a in found.agents if a.layout == "workflow")
    assert wf.workflow_run_id == case["workflow_runs"][0] and wf.workflow_phase in ("read", "write")
    run = next(r for r in found.workflows if r.run_id == case["workflow_runs"][0])
    assert {r["agentId"] for r in run.journal_rows} == {a.agent_id for a in found.agents if a.workflow_run_id == run.run_id}
    # Internal runs stay out of the default lists.
    assert not any(a.is_internal for a in cs.discover_agents(_session(root, case)))
    assert set(case["internal"]) <= {a.agent_id for a in cs.discover_agents(_session(root, case), include_internal=True)}
    if not linked:
        return
    outside = (root / "outside").resolve()
    assert not set(case["escaped_agents"]) & set(by_id)
    assert all(not p.resolve().is_relative_to(outside) for p in read_spy)
    codes = [d.code for d in found.diagnostics]
    assert codes.count("skipped_file") >= 3  # the run folder, the journal, the meta
    assert all(str(root) not in (d.detail or "") for d in found.diagnostics)
    journal_run = case["workflow_runs"][2]
    assert next(r for r in found.workflows if r.run_id == journal_run).journal is None
    assert case["workflow_runs"][1] not in {r.run_id for r in found.workflows}


def test_iter_agent_files_and_owner_of_know_workflows(tree: tuple[Path, bool]) -> None:
    root, _ = tree
    case = _case(root, "workflow")
    paths = list(cs.iter_agent_files(root / "claude"))
    assert not any(cs._internal_kind(p.stem[6:]) for p in paths)
    wf = [p for p in paths if p.parent.parent.name == "workflows" and case["session"] in p.parts]
    assert {p.stem[6:] for p in wf} == set(case["agents"])
    session_file, agent = cs.owner_of(wf[0])  # type: ignore[misc]
    assert session_file == _session(root, case)
    assert agent.layout == "workflow" and agent.workflow_run_id == case["workflow_runs"][0]
    internal = list(cs.iter_agent_files(root / "claude", include_internal=True))
    assert len(internal) > len(paths)


def test_diagnostics_of_bad_files(tree: tuple[Path, bool]) -> None:
    root, _ = tree
    found = cs.discover_session_files(_session(root, _case(root, "malformed")))
    codes = {(d.code, d.node_id) for d in found.diagnostics}
    assert ("unknown_layout", "a4600150000000003") in codes
    assert ("parse_failure", "a4600150000000001") in codes  # the bad meta
    assert any(d.code == "parse_failure" and "journal.jsonl" in (d.detail or "") for d in found.diagnostics)
    assert "a4600150000000003" not in {a.agent_id for a in found.agents}
    dup = cs.discover_session_files(_session(root, _case(root, "both_layouts_same_id")))
    assert [a.layout for a in dup.agents] == ["current"]
    assert [d.node_id for d in dup.diagnostics if d.code == "duplicate_agent_id"] == ["4601101"]
    no_owner = cs.discover_session_files(_session(root, _case(root, "legacy")))
    assert ("unknown_owner", "4600201") in {(d.code, d.node_id) for d in no_owner.diagnostics}


def test_meta_stale_copy_rule(tmp_path: Path) -> None:
    project = tmp_path / "projects" / "p"
    sub = project / "s1" / "subagents"
    sub.mkdir(parents=True)
    (project / "s1.jsonl").write_text("{}\n")
    (sub / "agent-a1.jsonl").write_text("{}\n")
    meta = sub / "agent-a1.meta.json"
    session = project / "s1.jsonl"

    stale: list[bool] = []

    def look() -> tuple[cs.AgentFile, list[str]]:
        found = cs.discover_session_files(session)
        stale[:] = [d.stale for d in found.diagnostics]
        return found.agents[0], [d.detail or "" for d in found.diagnostics]

    meta.write_text('{"description": "One", "isFork": true, "parentAgentId": "a0", "enclosingToolUseId": "t9"}')
    agent, notes = look()
    assert (agent.description, agent.is_fork, agent.parent_agent_id, agent.enclosing_tool_use_id) == ("One", True, "a0", "t9")
    assert notes == []
    meta.write_text('{"description": "Tw')  # in place
    agent, notes = look()
    assert agent.description == "One" and len(notes) == 1 and stale == [True]
    tmp = sub / "new.json"
    tmp.write_text('{"description": "Two"} trailing')
    os.replace(tmp, meta)  # atomic replace
    agent, notes = look()
    assert agent.description == "Two" and notes == ["agent-a1.meta.json has bytes after its JSON object"]
    meta.unlink()
    agent, notes = look()
    assert agent.description is None and notes == []
    meta.write_text("not json")
    agent, notes = look()
    assert agent.description is None and len(notes) == 1 and stale == [False]


def test_owner_of_checks_the_transcript_before_reading_its_meta(tmp_path: Path, read_spy: list[Path]) -> None:
    project = tmp_path / "projects" / "p"
    sub = project / "s1" / "subagents"
    sub.mkdir(parents=True)
    (project / "s1.jsonl").write_text("{}\n")
    (tmp_path / "out.jsonl").write_text("{}\n")
    (sub / "agent-a1.jsonl").symlink_to(tmp_path / "out.jsonl")
    (sub / "agent-a1.meta.json").write_text('{"description": "x"}')
    assert cs.owner_of(sub / "agent-a1.jsonl") is None
    assert read_spy == []


@pytest.mark.parametrize("bad", ["a1\n", "a1 ", "", "a" * 65, "../a"])
def test_ids_fullmatch(bad: str) -> None:
    assert not cs.is_valid_agent_id(bad)
