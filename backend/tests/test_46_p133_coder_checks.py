"""The coder's own checks of issue #46 P1-33: a nested agent sits under its caller.

The tester's suite is ``test_46_nested_agents.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.cc_subagent_graph import _PLACES, build_graph, resolve
from backend.models import SubagentGraph
from backend.tests.test_46_cc_membership import open_spy
from backend.tests.test_cc_subagent_graph import (
    CASES,
    _call,
    _prompt,
    _result,
    _write,
    codes,
    node,
    session_file,
)


def places(graph: SubagentGraph) -> dict[str, str]:
    return {e.target: e.source for e in graph.edges if e.kind in _PLACES}


def test_the_plain_graph_puts_a_nested_agent_under_its_parent_and_reads_no_transcript() -> None:
    parent, child = sorted(CASES["nested"]["agents"])
    with open_spy() as seen:
        g = build_graph(session_file("nested"))
    assert places(g)[child] == parent
    n = node(g, child)
    assert (n.evidence, n.tool_use_id, n.caller_kind, n.caller_id) == ("partial", None, "agent", parent)
    assert [e.tool_use_id for e in g.edges if e.target == child] == [None]
    assert not any(p.name == f"agent-{parent}.jsonl" for p in seen)


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_resolve_answer_keeps_every_place_of_the_plain_graph(case: str) -> None:
    plain = places(build_graph(session_file(case)))
    for agent in CASES[case].get("agents", ()):
        assert plain.items() <= places(resolve(session_file(case), agent)).items()


def test_a_conflict_in_a_callers_transcript_does_not_move_the_agent(tmp_path: Path) -> None:
    """The call that the meta of ``c`` names is in ``top``, but its parent is ``mid``."""
    sf = _write(tmp_path, [], {
        "top": ([*_prompt("t"), _call("t1", "c")], {}),
        "mid": (_prompt("m"), {"parentAgentId": "top"}),
        "c": (_prompt("c"), {"parentAgentId": "mid", "toolUseId": "t1"})})
    assert places(build_graph(sf))["c"] == "mid"
    g = resolve(sf, "c")
    assert "conflicting_evidence" in codes(g, "c")
    n = node(g, "c")
    assert (places(g)["c"], n.caller_id, n.link_quality, n.tool_use_id, n.evidence) == (
        "mid", "mid", "unresolved", None, "complete")


def test_a_prompt_match_in_the_session_stays_when_another_agent_names_the_agent(tmp_path: Path) -> None:
    sf = _write(tmp_path, [_call("t1", "p")], {
        "a": (_prompt("p"), None),
        "b": ([*_prompt("q"), _call("t2", "p"), _result("t2", {"agentId": "a", "status": "completed"})], None)})
    for g in (build_graph(sf), resolve(sf, "b")):
        n = node(g, "a")
        assert (n.tool_use_id, n.caller_id, places(g)["a"]) == ("t1", sf.stem, sf.stem)
        assert [i.tool_use_id for i in n.invocations] == ["t1"]


def test_a_cycle_through_a_found_call_drops_the_call_and_keeps_the_meta_parent(tmp_path: Path) -> None:
    sf = _write(tmp_path, [], {
        "a": ([*_prompt("x"), _call("t1", "y"), _result("t1", {"agentId": "b"})], {"parentAgentId": "b"}),
        "b": (_prompt("y"), None)})
    g = resolve(sf, "a")
    assert places(g) == {"a": "b"}
    assert "invalid_topology" in codes(g, "b")


def test_a_bad_parent_gives_no_edge_and_keeps_its_children(tmp_path: Path) -> None:
    parents = {"gone": "nobody", "me": "me", "x": "y", "y": "x", "kid": "x"}
    sf = _write(tmp_path, [], {i: (_prompt(i), {"parentAgentId": p}) for i, p in parents.items()})
    assert places(build_graph(sf)) == {"kid": "x"}


def test_two_equal_prompts_in_the_parent_keep_the_agent_under_it(tmp_path: Path) -> None:
    sf = _write(tmp_path, [], {
        "p": ([*_prompt("x"), _call("t1", "y"), _call("t2", "y")], None),
        "c": (_prompt("y"), {"parentAgentId": "p"})})
    g = resolve(sf, "c")
    assert (node(g, "c").link_quality, places(g)["c"]) == ("ambiguous", "p")


def test_a_parent_that_only_the_archive_copy_holds_is_a_parent(tmp_path: Path) -> None:
    child = (_prompt("y"), {"parentAgentId": "p"})
    for d in ("live", "copy"):
        (tmp_path / d).mkdir()
    live = _write(tmp_path / "live", [], {"c": child})
    copy = _write(tmp_path / "copy", [], {"p": (_prompt("x"), None), "c": child})
    assert "c" not in places(build_graph(live))
    assert places(build_graph(live, copies=[copy]))["c"] == "p"


def test_a_call_in_the_session_does_not_move_the_agent_from_its_meta_parent(tmp_path: Path) -> None:
    sf = _write(tmp_path, [_call("t1", "c")], {
        "p": (_prompt("x"), {}), "c": (_prompt("c"), {"parentAgentId": "p", "toolUseId": "t1"})})
    for g in (build_graph(sf), resolve(sf, "c")):
        assert "conflicting_evidence" in codes(g, "c")
        assert (places(g)["c"], node(g, "c").caller_id, node(g, "c").tool_use_id) == ("p", "p", None)


OLD: dict[str, dict | None] = {"toolUseId": {"toolUseId": "t2"}, "enclosingToolUseId": {"enclosingToolUseId": "t2"},
                               "no meta": None, "no keys": {"description": "old"}}


@pytest.mark.parametrize("meta", list(OLD.values()), ids=list(OLD))
def test_resolve_finds_the_caller_of_an_older_agent(tmp_path: Path, meta: dict | None) -> None:
    """``mid`` calls ``c``, and ``top`` calls ``mid``: no meta names a parent."""
    sf = _write(tmp_path, [_call("t0", "top"), _result("t0", {"agentId": "top"})], {
        "top": ([*_prompt("top"), _call("t1", "m"), _result("t1", {"agentId": "mid"})], None),
        "mid": ([*_prompt("mid"), _call("t2", "c"), _result("t2", {"agentId": "c"})], None),
        "c": (_prompt("c"), meta),
        "other": ([*_prompt("o"), {"type": "user", "message": {"content": "c and t2"}}], None)})
    plain = build_graph(sf)
    assert places(plain) == {"top": sf.stem}
    g = resolve(sf, "c")
    assert places(g) == {"top": sf.stem, "mid": "top", "c": "mid"}
    assert (node(g, "c").tool_use_id, node(g, "c").link_quality) == ("t2", "exact")
    assert places(resolve(sf, "top"))["mid"] == "top"


def test_an_older_agent_that_no_transcript_names_stays_unlinked(tmp_path: Path) -> None:
    sf = _write(tmp_path, [], {"p": (_prompt("x"), None), "c": (_prompt("y"), {"toolUseId": "t9"}), "d": (_prompt("z"), None)})
    for i in ("c", "d"):
        assert places(resolve(sf, i)) == {}
