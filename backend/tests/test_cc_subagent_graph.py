"""The coder's own checks of ``backend.cc_subagent_graph`` (issue #46, P1-08).

The tester's suite is ``test_46_cc_graph.py``. These use the checked-in
synthetic fixtures and a few small trees written here.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from backend import cc_subagents
from backend.cc_subagent_graph import build_graph, ghost_progress, resolve

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "subagents"
CASES = {c["name"]: c for c in json.loads((FIXTURES / "cases.json").read_text())}


def session_file(name: str) -> Path:
    c = CASES[name]
    return FIXTURES / "projects" / c["project"] / f"{c['session']}.jsonl"


def node(graph, agent_id: str):
    return next(n for n in graph.agents if n.id == agent_id)


def spawned(graph) -> dict[str, tuple[str, str | None]]:
    return {e.target: (e.source, e.tool_use_id) for e in graph.edges if e.kind == "spawned"}


def codes(graph, agent_id: str) -> list[str]:
    return [d.code for d in graph.diagnostics if d.node_id == agent_id]


@pytest.mark.parametrize(("case", "quality"), [
    ("current_tool_use_id", "exact"), ("current_prompt_match", "prompt_match"), ("legacy", "exact"),
])
def test_linked_agent_has_one_spawned_edge_from_its_call(case: str, quality: str) -> None:
    g = build_graph(session_file(case))
    [agent_id] = CASES[case]["agents"]
    n = node(g, agent_id)
    assert n.link_quality == quality
    assert spawned(g)[agent_id] == (CASES[case]["session"], n.tool_use_id)


def test_equal_prompts_are_ambiguous_without_an_edge() -> None:
    g = build_graph(session_file("same_prompt"))
    for agent_id in CASES["same_prompt"]["agents"]:
        n = node(g, agent_id)
        assert (n.link_quality, n.tool_use_id) == ("ambiguous", None)
        assert len(n.link_candidates) == 2
        assert agent_id not in spawned(g)


def test_dangling_tool_use_id_beats_a_prompt_match() -> None:
    g = build_graph(session_file("dangling_tool_use_id"))
    [agent_id] = CASES["dangling_tool_use_id"]["agents"]
    assert node(g, agent_id).link_quality == "unresolved"
    assert "dangling_tool_use_id" in codes(g, agent_id)
    assert agent_id not in spawned(g)


def test_nested_agent_is_partial_until_its_caller_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    sf = session_file("nested")
    parent, child = sorted(CASES["nested"]["agents"])
    opened: list[str] = []
    real_open = open
    monkeypatch.setattr("builtins.open", lambda p, *a, **k: (opened.append(str(p)), real_open(p, *a, **k))[1])
    g = build_graph(sf)
    assert not any(f"agent-{parent}.jsonl" in p for p in opened)
    assert (node(g, child).evidence, node(g, child).link_quality) == ("partial", "unresolved")
    assert spawned(g)[child] == (parent, None)  # the meta names the parent (P1-33)
    g = resolve(sf, child)
    n = node(g, child)
    assert (n.evidence, n.link_quality, n.caller_kind, n.caller_id) == ("complete", "exact", "agent", parent)
    assert spawned(g)[child] == (parent, n.tool_use_id)


def test_nesting_keys_link_inside_the_parent() -> None:
    sf = session_file("nesting_keys")
    parents = CASES["nesting_keys"]["parents"]
    g = resolve(sf, next(iter(parents)))
    for child, parent in parents.items():
        assert node(g, child).caller_id == parent
        assert spawned(g)[child][0] == parent


def test_internal_runs_get_no_link() -> None:
    g = build_graph(session_file("internal_mixed"))
    for agent_id in CASES["internal_mixed"]["internal"]:
        n = node(g, agent_id)
        assert (n.kind, n.link_quality, n.caller_kind) == ("internal", "unresolved", "unknown")
        assert not any(agent_id in (e.source, e.target) for e in g.edges)


def test_ghosts_are_nodes_from_the_parent() -> None:
    g = build_graph(session_file("ghost"))
    for agent_id in CASES["ghost"]["ghosts"]:
        n = node(g, agent_id)
        assert (n.kind, n.transcript_state, n.link_quality) == ("ghost", "missing", "exact")
        assert [i.outcome for i in n.invocations] == ["completed"]
        assert "ghost_agent" in codes(g, agent_id)


def test_old_shapes_outcomes() -> None:
    g = build_graph(session_file("old_shapes"))
    outcomes = {n.tool_use_id: n.invocations[0] for n in g.agents}
    got = sorted((i.outcome, i.usage.source if i.usage else None) for i in outcomes.values())
    # Task/Agent x (older, current) completed; Task background launched; Agent background notified.
    assert got == [("completed", "task_notification")] + [("completed", "tool_result")] * 4 + [("launched", None)]


def test_send_message_is_a_message_invocation_and_a_messaged_edge() -> None:
    g = build_graph(session_file("send_message"))
    [agent_id] = CASES["send_message"]["agents"]
    assert [(i.kind, i.outcome) for i in node(g, agent_id).invocations] == [("spawn", "completed"), ("message", "launched")]
    assert [(e.source, e.target) for e in g.edges if e.kind == "messaged"] == [(CASES["send_message"]["session"], agent_id)]


def test_workflow_members() -> None:
    g = build_graph(session_file("workflow"))
    [run] = CASES["workflow"]["workflow_runs"]
    assert [w.run_id for w in g.workflows] == [run]
    assert spawned(g)[run][0] == CASES["workflow"]["session"]
    assert sorted(e.target for e in g.edges if e.kind == "member") == sorted(CASES["workflow"]["agents"])


def test_read_order_does_not_change_the_graph(monkeypatch: pytest.MonkeyPatch) -> None:
    sf = session_file("nesting_keys")
    focus = next(iter(CASES["nesting_keys"]["agents"]))
    first = resolve(sf, focus).model_dump()
    real = cc_subagents._glob
    monkeypatch.setattr(cc_subagents, "_glob", lambda d, p: list(reversed(real(d, p))))
    assert resolve(sf, focus).model_dump() == first


# --- Small synthetic trees ------------------------------------------------------

SID = "46000000-0000-4000-8000-00000000a801"


def _write(project: Path, rows: list[dict[str, Any]], agents: dict[str, tuple[list[dict[str, Any]], dict | None]]) -> Path:
    sf = project / f"{SID}.jsonl"
    sf.write_text("".join(json.dumps(r) + "\n" for r in rows))
    sub = project / SID / "subagents"
    sub.mkdir(parents=True, exist_ok=True)
    for agent_id, (arows, meta) in agents.items():
        (sub / f"agent-{agent_id}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in arows))
        if meta is not None:
            (sub / f"agent-{agent_id}.meta.json").write_text(json.dumps(meta))
    return sf


def _call(tid: str, prompt: str, name: str = "Agent", **extra: Any) -> dict[str, Any]:
    return {"type": "assistant", "uuid": f"u-{tid}", **extra,
            "message": {"content": [{"type": "tool_use", "id": tid, "name": name, "input": {"prompt": prompt}}]}}


def _result(tid: str, tur: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    row = {"type": "user", "uuid": f"r-{tid}", **extra,
           "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": "ok"}]}}
    if tur is not None:
        row["toolUseResult"] = tur
    return row


def _prompt(text: str) -> list[dict[str, Any]]:
    return [{"type": "user", "message": {"content": text}}]


def test_conflicting_exact_evidence_gives_no_link(tmp_path: Path) -> None:
    sf = _write(tmp_path, [_call("t1", "p"), _result("t1", {"agentId": "a1", "status": "completed"}),
                           _call("t2", "q"), _result("t2")],
                {"a1": (_prompt("q"), {"toolUseId": "t2"})})
    g = build_graph(sf)
    assert node(g, "a1").link_quality == "unresolved"
    assert "conflicting_evidence" in codes(g, "a1")
    assert "a1" not in spawned(g)


def test_parent_agent_cycle_is_invalid_topology(tmp_path: Path) -> None:
    sf = _write(tmp_path, [], {"a1": (_prompt("x"), {"parentAgentId": "a2"}),
                               "a2": (_prompt("y"), {"parentAgentId": "a1"})})
    g = resolve(sf, "a1")
    assert all("invalid_topology" in codes(g, i) for i in ("a1", "a2"))
    assert not spawned(g)


def test_self_link_is_invalid_topology(tmp_path: Path) -> None:
    sf = _write(tmp_path, [], {"a1": ([*_prompt("x"), _call("t1", "x")], {"enclosingToolUseId": "t1"})})
    g = resolve(sf, "a1")
    assert "invalid_topology" in codes(g, "a1")
    assert not spawned(g)


def test_copied_branch_records_make_no_ghost(tmp_path: Path) -> None:
    copied = {"forkedFrom": {"sessionId": "other", "messageUuid": "m"}}
    sf = _write(tmp_path, [_call("t1", "p", **copied), _result("t1", {"agentId": "g1"}, **copied)], {})
    assert build_graph(sf).agents == []


def test_ghost_progress_is_owned_and_deduplicated(tmp_path: Path) -> None:
    def progress(agent: str, parent_tid: str, msg_uuid: str) -> dict[str, Any]:
        return {"type": "progress", "uuid": f"p-{msg_uuid}-{agent}", "parentToolUseID": parent_tid,
                "data": {"type": "agent_progress", "agentId": agent, "message": {"uuid": msg_uuid}}}
    rows = [_call("t1", "p", name="Task"), progress("g1", "t1", "m1"), progress("g1", "t1", "m1"),
            progress("g1", "t9", "m2"), progress("zz", "t1", "m3"), _result("t1", {"agentId": "g1", "status": "completed"})]
    sf = _write(tmp_path, rows, {})
    got = ghost_progress(sf, "g1")
    assert [p["message"]["uuid"] for p in got] == ["m1"]
    assert got[0]["locator"].agent_id is None


def test_bare_notification_does_not_pick_among_invocations(tmp_path: Path) -> None:
    note = ("<task-notification><task-id>a1</task-id><status>killed</status></task-notification>")
    rows = [_call("t1", "p"), _result("t1", {"agentId": "a1", "isAsync": True, "status": "async_launched"}),
            {"type": "assistant", "uuid": "s", "message": {"content": [
                {"type": "tool_use", "id": "t2", "name": "SendMessage", "input": {"to": "a1", "message": "more"}}]}},
            {"type": "user", "message": {"content": note}}]
    sf = _write(tmp_path, rows, {"a1": (_prompt("p"), None)})
    assert [i.outcome for i in node(build_graph(sf), "a1").invocations] == ["launched", "launched"]
