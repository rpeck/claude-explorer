"""Issue #46 Phase 1, P1-33: nested agents under their caller (the graph route).

The rule:

1. The plain graph links a nested agent to the agent that its meta's
   ``parentAgentId`` names, and reads no transcript for it. Until a
   ``?resolve=`` reads the caller, the node keeps ``evidence: partial`` and no
   call (the old test A7: no session-to-child edge, no call guessed).
2. The tree does not depend on the pages that were opened before: a
   ``?resolve=`` answer never moves a node to another parent, and never loses
   the link of the plain graph.
3. An agent whose meta names no parent, and whose call is not in the session's
   own transcript (older Claude Code), has no parent in the plain graph. That
   is not an error. A ``?resolve=`` finds its caller.
4. A ``parentAgentId`` that names no agent of the session, or itself, or that
   makes a cycle, gives no edge. The children of such an agent keep theirs.

"Links" is one ``spawned`` edge from the parent (the Tree, the Graph, and the
breadcrumb place a node by its edges). Through the routes only; synthetic data.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from backend.long_paths import fs_path
from backend.tests import test_46_archive_graph as _archive
from backend.tests import test_46_enrich as _enrich
from backend.tests.fixtures import subagents_gen as gen
from backend.tests.test_46_archive_graph import (
    CHILD,
    PARENT,
    World,
    _files,
    _is_agent_file,
    _named,
    _sid,
)
from backend.tests.test_46_endpoints import _graph_ok, _nodes, _real, _session
from backend.tests.test_46_enrich import (
    Env,
    _case,
    _reset,
    _touch_later,
    _write_case,
    open_spy,
)

env = _enrich.env
w = _archive.w

Graph = dict[str, Any]


# ---------------------------------------------------------------------------
# What the graph shows
# ---------------------------------------------------------------------------


def _into(g: Graph, node: str) -> list[dict[str, Any]]:
    """The edges that place ``node`` in the Tree."""
    return [e for e in g["edges"] if e["target"] == node and e["kind"] in ("spawned", "member")]


def _parents(g: Graph) -> dict[str, list[str]]:
    """``agent id -> the sources of its topology edges``, for each agent of the graph."""
    return {i: [e["source"] for e in _into(g, i)] for i in _nodes(g)}


def _agent_files(seen: list[Path]) -> list[str]:
    return sorted({p.name for p in seen if p.name.startswith("agent-") and p.suffix == ".jsonl"})


def _assert_linked_by_the_meta_only(g: Graph, child: str, parent: str) -> None:
    assert _into(g, child) == [
        {"kind": "spawned", "source": parent, "target": child, "tool_use_id": None, "message_uuid": None}]
    n = _nodes(g)[child]
    assert (n["caller_kind"], n["caller_id"]) == ("agent", parent)
    assert (n["evidence"], n["tool_use_id"], n["link_candidates"], n["invocations"]) == ("partial", None, [], [])


# ---------------------------------------------------------------------------
# Synthetic sessions
# ---------------------------------------------------------------------------

Call = tuple[str, str | None, str, str]  # tool id, the agent that the result names, prompt, result shape


def _agent(c: gen.CCCase, agent: str, m: dict[str, Any] | None, *calls: Call, prompt: str | None = None,
           rel_dir: str = "") -> None:
    """An agent whose transcript holds ``calls``."""
    t = gen.Transcript(f"{c.name}/{agent}", c.session, c.at(10 + len(c.agents)), agent_id=agent)
    t.user(prompt or f"Prompt of {agent}.", promptId=gen._uuid(f"{c.name}/{agent}/prompt"))
    for tool_id, child, text, shape in calls:
        gen.spawn(t, "Agent", tool_id, child, text, "A nested task", shape, "Done.")
    t.say("Done.")
    c.put(c.sub(f"{rel_dir}agent-{agent}.jsonl"), t.bytes())
    if m is not None:
        c.put(c.sub(f"{rel_dir}agent-{agent}.meta.json"), gen.meta_bytes(m))
    c.agents[agent] = "workflow" if rel_dir else "current"


def _start(name: str, n: int) -> gen.CCCase:
    c = _case(f"p133_{name}", n)
    c.root.user("Plan the work (fxp133).")
    return c


def _top(c: gen.CCCase, agent: str, *calls: Call) -> None:
    """An agent that the session started: its call and its meta are complete."""
    t = c.tool_id()
    gen.spawn(c.root, "Agent", t, agent, f"Prompt of {agent}.", "A task", "current_finished", "Done.")
    _agent(c, agent, gen.meta("A task", tool_use_id=t), *calls)


def _nested(agent: str, parent: str, tool_id: str | None = None) -> dict[str, Any]:
    return gen.meta(f"Nested {agent[-2:]}", tool_use_id=tool_id, parentAgentId=parent, spawnDepth=2)


def _chain(c: gen.CCCase) -> dict[str, str]:
    """a -> b -> d, each with its call in its parent's transcript."""
    a, b, d = (gen.aid(c.n, k) for k in (1, 2, 3))
    tb, td = c.tool_id(), c.tool_id()
    _top(c, a, (tb, b, f"Prompt of {b}.", "current_finished"))
    _agent(c, b, _nested(b, a, tb), (td, d, f"Prompt of {d}.", "current_finished"))
    _agent(c, d, _nested(d, b, td))
    return {b: a, d: b}


def _two_parents(c: gen.CCCase) -> dict[str, str]:
    """Two agents of the session, one nested agent each."""
    a1, a2, b1, b2 = (gen.aid(c.n, k) for k in (1, 2, 3, 4))
    t1, t2 = c.tool_id(), c.tool_id()
    _top(c, a1, (t1, b1, f"Prompt of {b1}.", "current_finished"))
    _top(c, a2, (t2, b2, f"Prompt of {b2}.", "current_finished"))
    _agent(c, b1, _nested(b1, a1, t1))
    _agent(c, b2, _nested(b2, a2, t2))
    return {b1: a1, b2: a2}


def _prompt_only(c: gen.CCCase) -> dict[str, str]:
    """The meta names the parent, and nothing names the call: only the equal prompt does."""
    a, b = gen.aid(c.n, 1), gen.aid(c.n, 2)
    _top(c, a, (c.tool_id(), None, f"Prompt of {b}.", "oldest"))
    _agent(c, b, _nested(b, a))
    return {b: a}


def _equal_prompts(c: gen.CCCase) -> dict[str, str]:
    """Two calls of the parent have the nested agents' prompt: which call is open, the parent is not."""
    a, b1, b2 = (gen.aid(c.n, k) for k in (1, 2, 3))
    _top(c, a, *((c.tool_id(), None, "Check the build.", "oldest") for _ in range(2)))
    for b in (b1, b2):
        _agent(c, b, _nested(b, a), prompt="Check the build.")
    return {b1: a, b2: a}


def _no_call(c: gen.CCCase) -> dict[str, str]:
    """The parent's transcript holds no call for the nested agent."""
    a, b = gen.aid(c.n, 1), gen.aid(c.n, 2)
    _top(c, a)
    _agent(c, b, _nested(b, a))
    return {b: a}


def _dangling(c: gen.CCCase) -> dict[str, str]:
    """The meta names the parent, and a call that is in no transcript."""
    a, b = gen.aid(c.n, 1), gen.aid(c.n, 2)
    _top(c, a)
    _agent(c, b, _nested(b, a, c.tool_id()))
    return {b: a}


def _call_in_grandparent(c: gen.CCCase) -> dict[str, str]:
    """The meta names the parent, and a call that the parent's own parent holds."""
    a, b, d = (gen.aid(c.n, k) for k in (1, 2, 3))
    tb, td = c.tool_id(), c.tool_id()
    _top(c, a, (tb, b, f"Prompt of {b}.", "current_finished"), (td, None, f"Prompt of {d}.", "oldest"))
    _agent(c, b, _nested(b, a, tb))
    _agent(c, d, _nested(d, b, td))
    return {b: a, d: b}


def _workflow_parent(c: gen.CCCase) -> dict[str, str]:
    """The parent is an agent of a workflow run."""
    run, m, b = f"wf_4600{c.n:04d}-0a1", gen.aid(c.n, 1), gen.aid(c.n, 2)
    t, tb = c.tool_id(), c.tool_id()
    c.root.call(t, "Workflow", {"description": "A run", "workflow": "fixture-review"})
    c.root.result(t, [{"type": "text", "text": "Finished."}], {"runId": run, "status": "completed", "agentCount": 1})
    _agent(c, m, gen.meta("A step", agent_type="workflow-step"), (tb, b, f"Prompt of {b}.", "current_finished"),
           rel_dir=f"workflows/{run}/")
    _agent(c, b, _nested(b, m, tb))
    return {b: m}


BUILDERS: list[Callable[[gen.CCCase], dict[str, str]]] = [
    _chain, _two_parents, _prompt_only, _equal_prompts, _no_call, _dangling, _call_in_grandparent, _workflow_parent]
EACH = pytest.mark.parametrize(
    ("build", "n"), [pytest.param(b, 1330 + i, id=b.__name__.strip("_").replace("_", "-")) for i, b in enumerate(BUILDERS)])


def _made(env: Env, build: Callable[[gen.CCCase], dict[str, str]], n: int) -> tuple[str, dict[str, str], list[str]]:
    """The session of ``build``, its ``{nested agent: parent}``, and all its agents."""
    c = _start(build.__name__.strip("_"), n)
    expected = build(c)
    c.root.say("Done.")
    return _write_case(env, c), expected, sorted(c.agents)


# ---------------------------------------------------------------------------
# 1: the plain graph links a nested agent by its meta, and reads no transcript
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("name", "parent", "child"), [
    pytest.param("nested", PARENT, CHILD, id="nested"),
    pytest.param("nesting_keys", "a46001c0000000001", "a46001c0000000002", id="nesting-keys"),
])
def test_the_plain_graph_links_the_nested_agent_of_a_fixture(env: Env, name: str, parent: str, child: str) -> None:
    case = _enrich.CASES[name]
    folder = _real(_session(env, name).parent / case["session"] / "subagents")
    with open_spy() as seen:
        g = _graph_ok(env, case["session"])
    assert [p.name for p in seen if p in (folder / f"agent-{parent}.jsonl", folder / f"agent-{child}.jsonl")] == []
    _assert_linked_by_the_meta_only(g, child, parent)


@EACH
def test_the_plain_graph_links_each_nested_agent_and_reads_no_transcript(env: Env, build: Any, n: int) -> None:
    session, expected, agents = _made(env, build, n)
    with open_spy() as seen:
        g = _graph_ok(env, session)
    assert [f for f in _agent_files(seen) if any(a in f for a in agents)] == []
    assert set(_nodes(g)) == set(agents)
    for child, parent in expected.items():
        _assert_linked_by_the_meta_only(g, child, parent)


def test_a_meta_that_gets_its_parent_later_moves_the_agent_under_it(env: Env) -> None:
    """The graph's cache sees the meta's change, with every transcript unchanged."""
    c = _start("later", 1340)
    a, b = gen.aid(c.n, 1), gen.aid(c.n, 2)
    _top(c, a)
    _agent(c, b, gen.meta("Nested"))
    c.root.say("Done.")
    session = _write_case(env, c)
    assert _parents(_graph_ok(env, session))[b] == []
    meta = env.session_file(session).parent / session / "subagents" / f"agent-{b}.meta.json"
    fs_path(meta).write_bytes(gen.meta_bytes(_nested(b, a)))
    _touch_later(meta)
    _assert_linked_by_the_meta_only(_graph_ok(env, session), b, a)


@pytest.mark.parametrize("lost", [
    pytest.param(_named(f"agent-{PARENT}."), id="parent"),
    pytest.param(_named(f"agent-{CHILD}."), id="child"),
    pytest.param(_is_agent_file, id="both"),
])
def test_an_agent_that_only_the_archive_holds_is_a_parent_and_a_child(w: World, lost: Callable[[str], bool]) -> None:
    """P1-31's rule: the copies of a session are one session."""
    w.lose(_files("nested"), lost)
    with open_spy() as seen:
        g = _graph_ok(w.env, _sid("nested"))
    assert _agent_files(seen) == []
    assert {i: (n["kind"], n["transcript_state"]) for i, n in _nodes(g).items()} == {
        i: ("agent", "present") for i in (PARENT, CHILD)}
    _assert_linked_by_the_meta_only(g, CHILD, PARENT)


# ---------------------------------------------------------------------------
# 2: no ?resolve= answer moves a nested agent
# ---------------------------------------------------------------------------


@EACH
def test_every_answer_gives_a_nested_agent_the_same_parent(env: Env, build: Any, n: int) -> None:
    session, expected, agents = _made(env, build, n)
    wrong = {}
    for resolve in (None, *agents):
        got = _parents(_graph_ok(env, session, resolve))
        wrong |= {(resolve, i): got[i] for i, parent in expected.items() if got[i] != [parent]}
    assert wrong == {}


@EACH
def test_the_plain_graph_is_the_same_before_and_after_a_resolve(env: Env, build: Any, n: int) -> None:
    """Guard: a ``?resolve=`` leaves no trace in the cached plain graph, also when it comes first."""
    session, _expected, agents = _made(env, build, n)
    plain = _graph_ok(env, session)
    _reset()
    for agent in reversed(agents):
        _graph_ok(env, session, agent)
    assert _graph_ok(env, session) == plain


# ---------------------------------------------------------------------------
# 3: older Claude Code: no meta names the parent
# ---------------------------------------------------------------------------


def _old(env: Env, key: str, n: int) -> tuple[str, str, str, str]:
    """a starts b, and no meta names a: the session, a, b, and the call."""
    c = _start("old", n)
    a, b, tb = gen.aid(c.n, 1), gen.aid(c.n, 2), c.tool_id()
    _top(c, a, (tb, b, f"Prompt of {b}.", "current_finished"))
    _agent(c, b, {"enclosing": gen.meta("Old", enclosingToolUseId=tb), "tool-use-id": gen.meta("Old", tool_use_id=tb),
                  "no-meta": None}[key])
    c.root.say("Done.")
    return _write_case(env, c), a, b, tb


OLD = [("enclosing", 1350), ("tool-use-id", 1351), ("no-meta", 1352)]


@pytest.mark.parametrize(("key", "n"), OLD, ids=[k for k, _ in OLD])
def test_an_old_nested_agent_has_no_parent_in_the_plain_graph_and_no_error(env: Env, key: str, n: int) -> None:
    """Guard: a plain agent with its transcript, no parent, no invented outcome, and no read of its caller."""
    session, a, b, _ = _old(env, key, n)
    with open_spy() as seen:
        g = _graph_ok(env, session)
    assert f"agent-{a}.jsonl" not in _agent_files(seen)
    assert _parents(g) == {a: [session], b: []}
    node = _nodes(g)[b]
    assert (node["kind"], node["transcript_state"]) == ("agent", "present")
    assert (node["tool_use_id"], node["link_candidates"], node["invocations"]) == (None, [], [])


@pytest.mark.parametrize(("key", "n"), OLD, ids=[k for k, _ in OLD])
def test_a_resolve_of_the_caller_links_an_old_nested_agent(env: Env, key: str, n: int) -> None:
    """Guard: the answer that reads the caller's transcript holds the link."""
    session, a, b, tb = _old(env, key, n)
    g = _graph_ok(env, session, a)
    assert _parents(g) == {a: [session], b: [a]}
    assert _nodes(g)[b]["tool_use_id"] == tb


@pytest.mark.parametrize(("key", "n"), [
    pytest.param(k, n, id=k) for k, n in OLD])
def test_a_resolve_of_an_old_nested_agent_finds_its_caller(env: Env, key: str, n: int) -> None:
    """Else the tree depends on the pages: the caller's page first, then the agent's, gives a link."""
    session, a, b, tb = _old(env, key, n)
    g = _graph_ok(env, session, b)
    assert _parents(g) == {a: [session], b: [a]}
    assert _nodes(g)[b]["tool_use_id"] == tb


# ---------------------------------------------------------------------------
# 4: a parentAgentId that names no agent of the session
# ---------------------------------------------------------------------------


def _invalid(env: Env, bad: str, n: int) -> tuple[str, list[str], str]:
    """Agents whose ``parentAgentId`` is invalid, and a child of the first one: session, agents, child."""
    c = _start("invalid", n)
    x, y, z, child = (gen.aid(c.n, k) for k in (1, 2, 3, 4))
    parents = {
        "unknown": {x: gen.aid(c.n, 9)},
        "other-session": {x: PARENT},  # an agent of the fixture "nested"
        "the-session": {x: c.session},
        "not-an-id": {x: "../../agent"},
        "itself": {x: x},
        "cycle-of-two": {x: y, y: x},
        "cycle-of-three": {x: y, y: z, z: x},
    }[bad]
    for agent, parent in parents.items():
        _agent(c, agent, _nested(agent, parent))
    _agent(c, child, _nested(child, x))
    c.root.say("Done.")
    return _write_case(env, c), sorted(parents), child


INVALID = [(bad, 1360 + i) for i, bad in enumerate(
    ["unknown", "other-session", "the-session", "not-an-id", "itself", "cycle-of-two", "cycle-of-three"])]


@pytest.mark.parametrize(("bad", "n"), INVALID, ids=[b for b, _ in INVALID])
def test_an_invalid_parent_gives_no_edge(env: Env, bad: str, n: int) -> None:
    """Guard: every agent stays in the graph, in each answer."""
    session, agents, child = _invalid(env, bad, n)
    for resolve in (None, *agents, child):
        got = _parents(_graph_ok(env, session, resolve))
        assert set(got) == {*agents, child}, resolve
        assert {i: got[i] for i in agents} == {i: [] for i in agents}, resolve


@pytest.mark.parametrize(("bad", "n"), INVALID, ids=[b for b, _ in INVALID])
def test_the_child_of_an_agent_with_an_invalid_parent_stays_under_it(env: Env, bad: str, n: int) -> None:
    session, agents, child = _invalid(env, bad, n)
    assert {r: _parents(_graph_ok(env, session, r))[child] for r in (None, child)} == {
        None: [agents[0]], child: [agents[0]]}
