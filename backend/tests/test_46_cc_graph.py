"""Issue #46 Phase 1, P1-08: the Claude Code subagent graph (linkage and invocations).

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-08, §5 IR2,
§9 M1 (the old ``continued`` edge is ``messaged``), §10 (forks are P1-27's);
the old test cases A5-A14 and B1-B5
(``ff1a9422:PLANS/2026.10.24-subagent-viewer-test-cases.md``) and the old
plan's §4.1-§4.3 (``ff1a9422:PLANS/2026.10.23-subagent-viewer-and-dag.md``).
The shapes are the contract's (``PLANS/contracts/46-phase1/models.md`` §4).

The rules these tests pin:

* exact evidence first (meta ``toolUseId``, a paired ``toolUseResult.agentId``),
  only inside the verified immediate caller of the owning session;
* then a unique prompt match inside that caller; two matches are ``ambiguous``
  (candidates in a fixed order), none is ``unresolved``;
* a dangling ``toolUseId`` gives ``dangling_tool_use_id`` and no prompt match;
  conflicting exact evidence gives ``conflicting_evidence`` and no winner;
* a self-link, a cycle, or two topology parents gives ``invalid_topology`` and
  no topology edge for that node;
* workflow runs: ``spawned`` root -> run, ``member`` run -> agent;
* ``messaged`` edges only for a SendMessage whose ``input.to`` is an agent id
  of this graph;
* ghosts (a paired result names an agent with no transcript) are nodes;
* progress rows never add a node or an invocation;
* the outcome order: a notification, a non-async result, ``launched``, ``unknown``;
* internal runs get no link attempt and no edge (IR2);
* never a link by time, by the nearest call, or by a name.

The API these tests assume (``backend/cc_subagent_graph.py``, new; imported
inside each test through the accessors below, so a rename touches one place):

* ``build_graph(session_file) -> SubagentGraph`` (or its dict): the graph of
  the session file ``<project>/<uuid>.jsonl``. Nested agents stay
  ``evidence: partial`` until their caller's transcript is read.
* ``resolve(session_file, agent_id) -> SubagentGraph``: the same graph with
  the caller evidence of ``agent_id`` loaded (the ``?resolve=`` route, P1-13).

Synthetic data only: the checked-in ``fixtures/subagents`` set (copied to a
temporary folder) and sessions built here with ``subagents_gen``'s helpers.
"""

from __future__ import annotations

import dataclasses
import json
import os
import random
import shutil
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from backend import cc_subagents
from backend.tests.fixtures import subagents_gen as gen
from backend.tests.test_46_cc_membership import open_spy

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "subagents"
CASES = {c["name"]: c for c in json.loads((FIXTURES / "cases.json").read_text())}
T0 = gen.T0 + timedelta(days=30)
TOPOLOGY = {"spawned", "member"}
USAGE = (1500, 2, 4200)  # totalTokens, totalToolUseCount, totalDurationMs of gen.tool_use_result


# ---------------------------------------------------------------------------
# Accessors: the one place that knows the assumed API
# ---------------------------------------------------------------------------


def _mod() -> Any:
    from backend import cc_subagent_graph

    return cc_subagent_graph


def _dump(graph: Any) -> dict[str, Any]:
    return graph.model_dump(mode="json") if hasattr(graph, "model_dump") else graph


def _build(session_file: Path) -> dict[str, Any]:
    return _dump(_mod().build_graph(session_file))


def _resolve(session_file: Path, agent_id: str) -> dict[str, Any]:
    return _dump(_mod().resolve(session_file, agent_id))


def _nodes(g: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {n["id"]: n for n in g["agents"]}


def _edges(g: dict[str, Any], kind: str | None = None, target: str | None = None) -> list[dict[str, Any]]:
    return [e for e in g["edges"] if (kind is None or e["kind"] == kind) and (target is None or e["target"] == target)]


def _topology_into(g: dict[str, Any], node_id: str) -> list[dict[str, Any]]:
    return [e for e in _edges(g, target=node_id) if e["kind"] in TOPOLOGY]


def _diags(g: dict[str, Any], code: str) -> list[dict[str, Any]]:
    return [d for d in g["diagnostics"] if d["code"] == code]


def _names(diag: dict[str, Any], node_id: str) -> bool:
    return diag.get("node_id") == node_id or node_id in (diag.get("detail") or "")


def _unlinked(g: dict[str, Any]) -> set[str]:
    """The Tree's "Unlinked" group: a non-internal node with no topology edge into it."""
    targets = {e["target"] for e in g["edges"] if e["kind"] in TOPOLOGY}
    return {n["id"] for n in g["agents"] if n["kind"] != "internal" and n["id"] not in targets}


def _internal_group(g: dict[str, Any]) -> set[str]:
    return {n["id"] for n in g["agents"] if n["kind"] == "internal"}


def _usage(inv: dict[str, Any]) -> tuple[Any, ...] | None:
    """``(total_tokens, tool_uses, duration_ms, source)``; None for no usage."""
    u = inv.get("usage")
    if not u or all(u.get(k) is None for k in ("total_tokens", "tool_uses", "duration_ms")):
        return None
    return (u["total_tokens"], u["tool_uses"], u["duration_ms"], u["source"])


# ---------------------------------------------------------------------------
# Raw-file helpers
# ---------------------------------------------------------------------------


def _rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _calls(path: Path) -> list[tuple[str, dict[str, Any]]]:
    """``(row uuid, tool_use block)`` of every call in a transcript, in order."""
    out = []
    for r in _rows(path):
        content = (r.get("message") or {}).get("content")
        for b in content if isinstance(content, list) else []:
            if b.get("type") == "tool_use":
                out.append((r["uuid"], b))
    return out


def _call_of(path: Path, agent_id: str) -> tuple[str, str]:
    """``(tool_use_id, row uuid)`` of the call whose paired result names ``agent_id``."""
    holders = {b["id"]: u for u, b in _calls(path)}
    for r in _rows(path):
        tur = r.get("toolUseResult")
        if isinstance(tur, dict) and tur.get("agentId") == agent_id:
            tool_id = r["message"]["content"][0]["tool_use_id"]
            return tool_id, holders[tool_id]
    raise AssertionError(f"no result names {agent_id}")


def _notification(agent_id: str, tool_id: str | None, status: str, usage: tuple[int, int, int] | None = None) -> str:
    parts = ["<task-notification>", f"<task-id>{agent_id}</task-id>"]
    if tool_id:
        parts.append(f"<tool-use-id>{tool_id}</tool-use-id>")
    parts += [f"<status>{status}</status>", f"<summary>Agent {status}</summary>", "<result>Fixture result.</result>"]
    if usage:
        parts.append(f"<usage><subagent_tokens>{usage[0]}</subagent_tokens><tool_uses>{usage[1]}</tool_uses>"
                     f"<duration_ms>{usage[2]}</duration_ms></usage>")
    parts.append("</task-notification>")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Trees
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def fx(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A read-only copy of the checked-in set; returns its ``claude`` dir."""
    root = tmp_path_factory.mktemp("p108_fx") / "claude"
    shutil.copytree(FIXTURES, root)
    return root


@pytest.fixture
def fx_rw(tmp_path: Path) -> Path:
    root = tmp_path / "claude"
    shutil.copytree(FIXTURES, root)
    return root


def _case(claude: Path, name: str) -> Path:
    c = CASES[name]
    return claude / "projects" / c["project"] / f"{c['session']}.jsonl"


class Sess:
    """One synthetic Claude Code session: a root transcript and its agents (current or workflow layout)."""

    def __init__(self, base: Path, n: int) -> None:
        self.n, self.session = n, gen.sid(n)
        self.project_dir = base / "claude" / "projects" / gen.PROJECT
        self.file = self.project_dir / f"{self.session}.jsonl"
        self.root = gen.Transcript(f"p108/{n}/root", self.session, T0 + timedelta(hours=n))
        self.root.user(f"Synthetic root {n} (fxp108).")
        self.k = 0
        self.transcripts: dict[Path, gen.Transcript] = {}
        self.extra: dict[Path, bytes] = {}

    def tid(self) -> str:
        self.k += 1
        return gen.tuid(self.n, self.k)

    def call(self, tool: str, agent_id: str | None, prompt: str, shape: str = "current_finished", *,
             by: gen.Transcript | None = None, description: str | None = None) -> str:
        """An agent call in ``by`` (default the root) and its paired result."""
        t = self.tid()
        gen.spawn(by or self.root, tool, t, agent_id, prompt, description or f"Task {self.k}", shape, f"Reply {self.k}.")
        return t

    def agent(self, agent_id: str, prompt: str, *, meta: dict[str, Any] | None = None, rel: str = "",
              start_minutes: int = 30) -> gen.Transcript:
        t = gen.Transcript(f"p108/{self.n}/{agent_id}", self.session,
                           self.root.start + timedelta(minutes=start_minutes), agent_id=agent_id)
        t.user(prompt, promptId=gen._uuid(f"p108/{self.n}/{agent_id}/prompt"))
        folder = self.project_dir / self.session / "subagents" / rel
        self.transcripts[folder / f"agent-{agent_id}.jsonl"] = t
        if meta is not None:
            self.extra[folder / f"agent-{agent_id}.meta.json"] = gen.meta_bytes(meta)
        return t

    def journal(self, run: str, agent_ids: list[str]) -> None:
        rows = [{"type": "started", "agentId": a, "label": f"Step {i}", "phase": f"phase{i}",
                 "timestamp": gen._ts(self.root.start + timedelta(minutes=40 + i))} for i, a in enumerate(agent_ids)]
        self.extra[self.project_dir / self.session / "subagents" / "workflows" / run / "journal.jsonl"] = gen.jsonl(rows)

    def notify(self, agent_id: str, tool_id: str | None, status: str, usage: tuple[int, int, int] | None = None) -> None:
        self.root.user(_notification(agent_id, tool_id, status, usage),
                       origin={"kind": "task-notification"}, promptSource="system")

    def write(self) -> Path:
        self.root.say("Done.")
        for path, t in self.transcripts.items():
            t.say(f"Finished ({path.stem}).")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(t.bytes())
        for path, data in self.extra.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_bytes(self.root.bytes())
        return self.file


def aid(n: int, k: int) -> str:
    return gen.aid(n, k)


# ---------------------------------------------------------------------------
# A5: call linkage
# ---------------------------------------------------------------------------


def test_a5_meta_tool_use_id_links_exact_with_one_spawned_edge_from_the_session(fx: Path) -> None:
    session = _case(fx, "current_tool_use_id")
    agent = "a4600030000000001"
    tool_id, row = _call_of(session, agent)
    g = _build(session)
    assert g["session_uuid"] == session.stem and g["source"] == "CLAUDE_CODE"
    node = _nodes(g)[agent]
    assert node["kind"] == "agent" and node["transcript_state"] == "present"
    assert node["locator"] == {"session_uuid": session.stem, "agent_id": agent, "message_uuid": None}
    assert (node["link_quality"], node["tool_use_id"], node["link_candidates"]) == ("exact", tool_id, [])
    assert (node["caller_kind"], node["caller_id"], node["evidence"]) == ("session", session.stem, "complete")
    assert _edges(g, target=agent) == [
        {"kind": "spawned", "source": session.stem, "target": agent, "tool_use_id": tool_id, "message_uuid": row}]


def test_a5_a_paired_result_agent_id_links_exact_without_a_meta_file(fx: Path) -> None:
    """The legacy fixture: a ``Task`` call whose result names the agent; legacy agents have no meta."""
    session = _case(fx, "legacy")
    tool_id, row = _call_of(session, "4600101")
    g = _build(session)
    node = _nodes(g)["4600101"]
    assert (node["link_quality"], node["tool_use_id"], node["caller_kind"]) == ("exact", tool_id, "session")
    assert [(e["kind"], e["source"], e["tool_use_id"], e["message_uuid"]) for e in _edges(g, target="4600101")] == [
        ("spawned", session.stem, tool_id, row)]


def test_a5_a_unique_prompt_match_links_with_one_edge_from_the_matching_call(fx: Path) -> None:
    session = _case(fx, "current_prompt_match")
    agent = "a4600040000000001"
    [(_row, block)] = _calls(session)
    g = _build(session)
    node = _nodes(g)[agent]
    assert (node["link_quality"], node["tool_use_id"]) == ("prompt_match", block["id"])
    assert [(e["kind"], e["source"], e["tool_use_id"]) for e in _edges(g, target=agent)] == [
        ("spawned", session.stem, block["id"])]


def test_a5_two_equal_prompts_are_ambiguous_with_both_calls_in_a_fixed_order_and_no_edge(fx: Path) -> None:
    session = _case(fx, "same_prompt")
    call_ids = [b["id"] for _, b in _calls(session)]
    g = _build(session)
    for agent in ("a4600090000000001", "a4600090000000002"):
        node = _nodes(g)[agent]
        assert node["link_quality"] == "ambiguous"
        assert node["link_candidates"] == sorted(call_ids)
        assert node["tool_use_id"] is None
        assert _edges(g, target=agent) == []
        assert agent in _unlinked(g)


@pytest.mark.parametrize("decoy", ["time_and_nearest_call", "description"])
def test_a5_no_link_by_time_nearest_call_or_name(tmp_path: Path, decoy: str) -> None:
    """The only call is right before the agent and shares its description; the prompt differs."""
    s = Sess(tmp_path, 901)
    s.call("Agent", None, "Check the lexer.", "oldest", description="Check lexer")
    a = aid(901, 1)
    meta = gen.meta("Check lexer") if decoy == "description" else None
    s.agent(a, "Check the parser.", meta=meta, start_minutes=1)
    g = _build(s.write())
    node = _nodes(g)[a]
    assert (node["link_quality"], node["tool_use_id"], node["link_candidates"]) == ("unresolved", None, [])
    assert node["invocations"] == []
    assert _edges(g, target=a) == [] and a in _unlinked(g)


def test_a5_a_dangling_tool_use_id_is_unresolved_even_with_a_unique_prompt_match(fx: Path) -> None:
    session = _case(fx, "dangling_tool_use_id")
    agent = "a4600120000000001"
    g = _build(session)
    node = _nodes(g)[agent]
    assert (node["link_quality"], node["tool_use_id"]) == ("unresolved", None)
    assert any(_names(d, agent) for d in _diags(g, "dangling_tool_use_id"))
    assert _edges(g, target=agent) == [] and agent in _unlinked(g)


def test_a5_a_tool_use_id_that_names_a_call_in_another_session_gives_no_link(tmp_path: Path) -> None:
    other = Sess(tmp_path, 902)
    foreign = other.call("Agent", None, "Profile the parser.", "oldest")
    other.write()
    s = Sess(tmp_path, 903)
    s.call("Agent", None, "Profile the parser.", "oldest")  # a unique prompt match must not win either
    a = aid(903, 1)
    s.agent(a, "Profile the parser.", meta=gen.meta("Profile", tool_use_id=foreign))
    g = _build(s.write())
    node = _nodes(g)[a]
    assert (node["link_quality"], node["tool_use_id"]) == ("unresolved", None)
    assert _edges(g, target=a) == []
    assert a not in _nodes(_build(other.file))


def test_a5_conflicting_exact_evidence_gives_a_diagnostic_and_no_winner(tmp_path: Path) -> None:
    s = Sess(tmp_path, 904)
    a = aid(904, 1)
    t1 = s.call("Agent", None, "Rename the module.", "oldest")
    t2 = s.call("Agent", a, "Rename the package.", "current_finished")
    s.agent(a, "Rename the module.", meta=gen.meta("Rename", tool_use_id=t1))
    g = _build(s.write())
    node = _nodes(g)[a]
    assert (node["link_quality"], node["tool_use_id"]) == ("unresolved", None)
    conflicts = [d for d in _diags(g, "conflicting_evidence") if _names(d, a)]
    assert conflicts and all(t in (conflicts[0]["detail"] or "") for t in (t1, t2))
    assert _topology_into(g, a) == [] and a in _unlinked(g)


def test_a5_a_loaded_parent_agent_is_the_caller_of_its_paired_results_present_and_ghost(tmp_path: Path) -> None:
    s = Sess(tmp_path, 905)
    p, q, c1, c2 = (aid(905, k) for k in (1, 2, 3, 4))
    tp = s.call("Agent", p, "Plan the refactor.")
    pt = s.agent(p, "Plan the refactor.", meta=gen.meta("Plan", tool_use_id=tp))
    tq = s.call("Agent", q, "Check module q.", by=pt)
    tc1 = s.call("Agent", c1, "Check module c1.", by=pt)
    tc2 = s.call("Agent", c2, "Check module c2.", by=pt)
    s.agent(q, "Check module q.", meta=gen.meta("Q", tool_use_id=tq, parentAgentId=p))
    s.agent(c1, "Check module c1.", meta=gen.meta("C1"))  # no parent metadata
    session = s.write()

    first = _build(session)
    assert not [e for e in first["edges"] if e["source"] == session.stem and e["target"] in (c1, c2)]

    g = _resolve(session, q)
    nodes = _nodes(g)
    for child, tool_id in ((q, tq), (c1, tc1), (c2, tc2)):
        n = nodes[child]
        assert (n["link_quality"], n["tool_use_id"], n["caller_kind"], n["caller_id"]) == ("exact", tool_id, "agent", p)
        assert [(e["kind"], e["source"], e["tool_use_id"]) for e in _topology_into(g, child)] == [("spawned", p, tool_id)]
    assert (nodes[c2]["kind"], nodes[c2]["transcript_state"]) == ("ghost", "missing")


def test_a5_a_parent_agent_id_outside_the_owning_session_gives_no_link_and_no_foreign_read(tmp_path: Path) -> None:
    other = Sess(tmp_path, 906)
    y, x = aid(906, 1), aid(907, 1)
    ty = other.call("Agent", y, "Survey the repo.")
    yt = other.agent(y, "Survey the repo.", meta=gen.meta("Survey", tool_use_id=ty))
    tx = other.call("Agent", x, "Count the lines.", by=yt)  # tempting evidence, in another session
    other.write()
    s = Sess(tmp_path, 907)
    s.agent(x, "Count the lines.", meta=gen.meta("Count", tool_use_id=tx, parentAgentId=y))
    session = s.write()
    foreign = Path(os.path.realpath(other.project_dir / other.session / "subagents" / f"agent-{y}.jsonl"))
    with open_spy() as seen:
        g = _resolve(session, x)
    assert foreign not in seen
    node = _nodes(g)[x]
    assert (node["link_quality"], node["tool_use_id"]) == ("unresolved", None)
    assert _edges(g, target=x) == [] and y not in _nodes(g)


# ---------------------------------------------------------------------------
# A6: an equal prompt in another session
# ---------------------------------------------------------------------------


def test_a6_only_the_owning_session_holds_or_links_the_agent(fx: Path) -> None:
    owner, other = _case(fx, "current_prompt_match"), _case(fx, "equal_prompt_other_session")
    agent = "a4600040000000001"
    [(_, own_call)] = _calls(owner)
    g_other = _build(other)
    assert agent not in _nodes(g_other)
    assert not [e for e in g_other["edges"] if e["target"] == agent]
    assert _nodes(_build(owner))[agent]["tool_use_id"] == own_call["id"]


# ---------------------------------------------------------------------------
# A7, A14: nested agents load the caller's evidence lazily
# ---------------------------------------------------------------------------


def test_a7_a_nested_agent_is_partial_until_its_caller_loads_then_links_to_the_parent(fx: Path) -> None:
    session = _case(fx, "nested")
    a, b = "a4600060000000001", "a4600060000000002"
    parent_transcript = Path(os.path.realpath(session.parent / session.stem / "subagents" / f"agent-{a}.jsonl"))
    tb, row_b = _call_of(parent_transcript, b)
    with open_spy() as seen:
        first = _build(session)
    assert parent_transcript not in seen, "build_graph read the parent's transcript"
    child = _nodes(first)[b]
    assert (child["evidence"], child["link_quality"], child["tool_use_id"]) == ("partial", "unresolved", None)
    # The meta names the parent (P1-33): an edge without a call.
    under = {"kind": "spawned", "source": a, "target": b, "tool_use_id": None, "message_uuid": None}
    assert _topology_into(first, b) == [under]
    assert _nodes(first)[a]["link_quality"] == "exact"

    g = _resolve(session, b)
    child = _nodes(g)[b]
    assert (child["evidence"], child["link_quality"], child["tool_use_id"]) == ("complete", "exact", tb)
    assert (child["caller_kind"], child["caller_id"]) == ("agent", a)
    assert _topology_into(g, b) == [
        {"kind": "spawned", "source": a, "target": b, "tool_use_id": tb, "message_uuid": row_b}]


def test_a7_a_parent_linked_by_prompt_does_not_load_its_own_calls_until_resolved(tmp_path: Path) -> None:
    """``a`` needs its first user row for its own link; its later rows hold ``b``'s exact evidence."""
    s = Sess(tmp_path, 910)
    a, b = aid(910, 1), aid(910, 2)
    ta = s.call("Agent", None, "Map the services.", "oldest")
    at = s.agent(a, "Map the services.")
    tb = s.call("Agent", b, "Map service b.", by=at)
    s.agent(b, "Map service b.", meta=gen.meta("B", parentAgentId=a))
    session = s.write()
    first = _build(session)
    assert (_nodes(first)[a]["link_quality"], _nodes(first)[a]["tool_use_id"]) == ("prompt_match", ta)
    assert (_nodes(first)[b]["evidence"], _nodes(first)[b]["link_quality"]) == ("partial", "unresolved")
    assert [(e["source"], e["tool_use_id"]) for e in _topology_into(first, b)] == [(a, None)]
    g = _resolve(session, b)
    assert (_nodes(g)[b]["link_quality"], _nodes(g)[b]["tool_use_id"], _nodes(g)[b]["caller_id"]) == ("exact", tb, a)


def test_a7_two_equal_prompts_in_the_parent_are_ambiguous_among_the_parents_calls_only(tmp_path: Path) -> None:
    s = Sess(tmp_path, 911)
    p, b1, b2 = aid(911, 1), aid(911, 2), aid(911, 3)
    tp = s.call("Agent", p, "Build twice.")
    root_decoy = s.call("Agent", None, "Check the build.", "oldest")
    pt = s.agent(p, "Build twice.", meta=gen.meta("Build", tool_use_id=tp))
    calls = [s.call("Agent", None, "Check the build.", "oldest", by=pt) for _ in range(2)]
    for b in (b1, b2):
        s.agent(b, "Check the build.", meta=gen.meta("Check", parentAgentId=p))
    session = s.write()
    g = _resolve(session, b1)
    node = _nodes(g)[b1]
    assert node["link_quality"] == "ambiguous"
    assert node["link_candidates"] == sorted(calls) and root_decoy not in node["link_candidates"]
    assert (node["tool_use_id"], node["caller_id"]) == (None, p)
    assert [(e["source"], e["tool_use_id"]) for e in _topology_into(g, b1)] == [(p, None)]  # P1-33


def test_a7_parent_agent_id_alone_gives_a_prompt_match_inside_that_caller(fx: Path) -> None:
    session = _case(fx, "nesting_keys")
    a, b = "a46001c0000000001", "a46001c0000000002"
    caller = session.parent / session.stem / "subagents" / f"agent-{a}.jsonl"
    tb = next(blk["id"] for _, blk in _calls(caller) if blk["input"]["prompt"] == "Audit src/a.py.")
    g = _resolve(session, b)
    node = _nodes(g)[b]
    assert (node["link_quality"], node["tool_use_id"], node["caller_kind"], node["caller_id"]) == (
        "prompt_match", tb, "agent", a)
    assert [(e["source"], e["tool_use_id"]) for e in _topology_into(g, b)] == [(a, tb)]


def test_a7_enclosing_tool_use_id_links_exact_to_the_agent_that_holds_the_call(fx: Path) -> None:
    session = _case(fx, "nesting_keys")
    a, d = "a46001c0000000001", "a46001c0000000003"
    caller = session.parent / session.stem / "subagents" / f"agent-{a}.jsonl"
    td = next(blk["id"] for _, blk in _calls(caller) if blk["input"]["prompt"] == "Audit src/b.py.")
    g = _resolve(session, d)
    node = _nodes(g)[d]
    assert (node["link_quality"], node["tool_use_id"], node["caller_id"]) == ("exact", td, a)
    assert [(e["source"], e["tool_use_id"]) for e in _topology_into(g, d)] == [(a, td)]


def test_a14_two_agents_with_the_same_description_stay_two_nodes_each_with_its_own_call(tmp_path: Path) -> None:
    s = Sess(tmp_path, 912)
    a1, a2 = aid(912, 1), aid(912, 2)
    t1 = s.call("Agent", a1, "Check the build on Linux.", description="Check the build")
    t2 = s.call("Agent", a2, "Check the build on macOS.", description="Check the build")
    s.agent(a1, "Check the build on Linux.", meta=gen.meta("Check the build", tool_use_id=t1))
    s.agent(a2, "Check the build on macOS.", meta=gen.meta("Check the build", tool_use_id=t2))
    g = _build(s.write())
    nodes = _nodes(g)
    assert (nodes[a1]["tool_use_id"], nodes[a2]["tool_use_id"]) == (t1, t2)
    assert sorted((e["target"], e["tool_use_id"]) for e in _edges(g, "spawned")) == [(a1, t1), (a2, t2)]


def test_a14_an_agent_call_and_a_task_call_both_link_exact(tmp_path: Path) -> None:
    s = Sess(tmp_path, 913)
    a1, a2 = aid(913, 1), aid(913, 2)
    t1 = s.call("Agent", a1, "Agent-tool task.")
    t2 = s.call("Task", a2, "Task-tool task.", "older_finished")
    s.agent(a1, "Agent-tool task.", meta=gen.meta("A"))
    s.agent(a2, "Task-tool task.", meta=gen.meta("T"))
    g = _build(s.write())
    assert [(_nodes(g)[a]["link_quality"], _nodes(g)[a]["tool_use_id"]) for a in (a1, a2)] == [
        ("exact", t1), ("exact", t2)]


# ---------------------------------------------------------------------------
# A8: workflows
# ---------------------------------------------------------------------------


def test_a8_workflow_membership_comes_from_the_journal(fx: Path) -> None:
    session = _case(fx, "workflow")
    run = CASES["workflow"]["workflow_runs"][0]
    members = ["a4600070000000001", "a4600070000000002"]
    [(row, wf_call)] = _calls(session)
    g = _build(session)
    [wf] = g["workflows"]
    assert (wf["run_id"], wf["tool_use_id"], wf["agent_ids"]) == (run, wf_call["id"], members)
    assert _edges(g, target=run) == [
        {"kind": "spawned", "source": session.stem, "target": run, "tool_use_id": wf_call["id"], "message_uuid": row}]
    for agent, phase in zip(members, ("read", "write"), strict=True):
        node = _nodes(g)[agent]
        assert (node["kind"], node["workflow_run_id"], node["workflow_phase"]) == ("workflow", run, phase)
        assert [(e["kind"], e["source"]) for e in _topology_into(g, agent)] == [("member", run)]
    assert not [e for e in g["edges"] if e["source"] in members]


# ---------------------------------------------------------------------------
# A9: SendMessage
# ---------------------------------------------------------------------------


def test_a9_send_message_adds_a_message_invocation_and_one_messaged_edge(fx: Path) -> None:
    session = _case(fx, "send_message")
    agent = "a4600080000000001"
    spawn_id, _ = _call_of(session, agent)
    row, send = next((u, b) for u, b in _calls(session) if b["name"] == "SendMessage")
    g = _build(session)
    assert [n["id"] for n in g["agents"]] == [agent]
    node = _nodes(g)[agent]
    assert [(i["kind"], i["tool_use_id"]) for i in node["invocations"]] == [("spawn", spawn_id), ("message", send["id"])]
    assert _edges(g, "messaged") == [
        {"kind": "messaged", "source": session.stem, "target": agent, "tool_use_id": send["id"], "message_uuid": row}]
    # The ranks do not change: the topology is the same as without the SendMessage.
    assert [(e["kind"], e["source"], e["tool_use_id"]) for e in _topology_into(g, agent)] == [
        ("spawned", session.stem, spawn_id)]
    assert (node["caller_kind"], node["caller_id"], node["tool_use_id"]) == ("session", session.stem, spawn_id)


def test_a9_a_send_message_to_a_name_or_a_foreign_agent_id_adds_no_edge_and_no_node(tmp_path: Path) -> None:
    s = Sess(tmp_path, 914)
    a = aid(914, 1)
    t = s.call("Agent", a, "Draft the notes.")
    s.agent(a, "Draft the notes.", meta=gen.meta("Draft", tool_use_id=t))
    for to in ("Draft the notes", "general-purpose", aid(915, 1)):
        st = s.tid()
        s.root.call(st, "SendMessage", {"to": to, "message": "Shorter, please.", "summary": "Shorten"})
        s.root.result(st, [{"type": "text", "text": "Message sent."}], {"success": True})
    g = _build(s.write())
    assert _edges(g, "messaged") == []
    assert [n["id"] for n in g["agents"]] == [a]
    assert [i["kind"] for i in _nodes(g)[a]["invocations"]] == ["spawn"]


# ---------------------------------------------------------------------------
# A10: bad files do not break the graph
# ---------------------------------------------------------------------------


def test_a10_bad_files_keep_the_good_nodes_and_name_each_problem(fx: Path) -> None:
    session = _case(fx, "malformed")
    bad_meta, bad_transcript, unknown, workflow_agent = (f"a46001500000000{k:02d}" for k in (1, 2, 3, 4))
    g = _build(session)
    nodes = _nodes(g)
    assert {bad_meta, bad_transcript, workflow_agent} <= set(nodes)
    assert unknown not in nodes
    # A transcript that cannot be read is not a ghost: it keeps its identity and its exact link.
    tt, _ = _call_of(session, bad_transcript)
    assert (nodes[bad_transcript]["kind"], nodes[bad_transcript]["transcript_state"]) == ("agent", "present")
    assert (nodes[bad_transcript]["link_quality"], nodes[bad_transcript]["tool_use_id"]) == ("exact", tt)
    assert nodes[bad_meta]["kind"] == "agent"
    assert nodes[workflow_agent]["kind"] == "workflow"
    assert len(_diags(g, "parse_failure")) >= 2  # the meta and the journal
    assert _diags(g, "unknown_layout")
    assert all(not os.path.isabs(d.get("detail") or "x") for d in g["diagnostics"])


# ---------------------------------------------------------------------------
# A11: ghosts
# ---------------------------------------------------------------------------


def test_a11_a_ghost_is_an_exact_node_with_its_outcome_and_usage_from_the_parent(fx: Path) -> None:
    session = _case(fx, "ghost")
    g = _build(session)
    for ghost in CASES["ghost"]["ghosts"]:
        tool_id, row = _call_of(session, ghost)
        node = _nodes(g)[ghost]
        assert (node["kind"], node["transcript_state"]) == ("ghost", "missing")
        assert (node["link_quality"], node["tool_use_id"], node["caller_kind"]) == ("exact", tool_id, "session")
        assert node["locator"] == {"session_uuid": session.stem, "agent_id": ghost, "message_uuid": None}
        [inv] = node["invocations"]
        assert (inv["tool_use_id"], inv["kind"], inv["outcome"]) == (tool_id, "spawn", "completed")
        assert _usage(inv) == (*USAGE, "tool_result")
        assert _topology_into(g, ghost) == [
            {"kind": "spawned", "source": session.stem, "target": ghost, "tool_use_id": tool_id, "message_uuid": row}]
        assert any(_names(d, ghost) for d in _diags(g, "ghost_agent"))


def test_a11_a_ghost_whose_transcript_appears_becomes_one_agent_with_one_invocation(fx_rw: Path) -> None:
    session = _case(fx_rw, "ghost")
    ghost = CASES["ghost"]["ghosts"][0]
    tool_id, _ = _call_of(session, ghost)
    assert _nodes(_build(session))[ghost]["kind"] == "ghost"
    t = gen.agent_file("p108/ghost-back", session.stem, ghost, "Quick check 1.", "Check 1 passed.", T0)
    path = session.parent / session.stem / "subagents" / f"agent-{ghost}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(t.bytes())
    g = _build(session)
    assert [n["id"] for n in g["agents"]].count(ghost) == 1
    node = _nodes(g)[ghost]
    assert (node["kind"], node["transcript_state"], node["link_quality"]) == ("agent", "present", "exact")
    assert [i["tool_use_id"] for i in node["invocations"]] == [tool_id]
    assert not any(_names(d, ghost) for d in _diags(g, "ghost_agent"))


# ---------------------------------------------------------------------------
# A12: progress rows are not counted twice (ownership)
# ---------------------------------------------------------------------------


def test_a12_progress_rows_beside_a_transcript_add_no_node_or_invocation(fx: Path) -> None:
    session = _case(fx, "progress_2026_03")
    agent = "a46000d0000000001"
    tool_id, _ = _call_of(session, agent)
    g = _build(session)
    assert [n["id"] for n in g["agents"]] == [agent]
    node = _nodes(g)[agent]
    assert (node["kind"], node["link_quality"], node["tool_use_id"]) == ("agent", "exact", tool_id)
    assert [(i["tool_use_id"], i["outcome"]) for i in node["invocations"]] == [(tool_id, "completed")]


def test_a12_a_ghost_with_duplicate_progress_rows_is_one_node_with_one_invocation(tmp_path: Path) -> None:
    s = Sess(tmp_path, 916)
    g_id = aid(916, 1)
    t = s.tid()
    s.root.call(t, "Task", gen.agent_input("Index the repo files.", "Index repo"))
    progress = {"toolUseID": "agent_msg_fxp108", "parentToolUseID": t, "data": {
        "type": "agent_progress", "agentId": g_id, "prompt": "Index the repo files.", "normalizedMessages": [],
        "message": {"type": "assistant", "uuid": gen._uuid("p108/progress"), "message": {
            "role": "assistant", "id": "msg_fxp108progress", "model": gen.MODEL,
            "content": [{"type": "tool_use", "id": gen.tuid(916, 100), "name": "Bash", "input": {"command": "ls"}}]}}}}
    for _ in range(2):
        s.root.row("progress", None, **progress)
    s.root.result(t, [{"type": "text", "text": "Indexed."}], gen.tool_use_result(
        "older_finished", agent_id=g_id, prompt="Index the repo files.", text="Indexed.", description="Index repo",
        session=s.session))
    g = _build(s.write())
    assert [n["id"] for n in g["agents"]] == [g_id]
    node = _nodes(g)[g_id]
    assert (node["kind"], node["link_quality"], node["tool_use_id"]) == ("ghost", "exact", t)
    assert [(i["tool_use_id"], i["outcome"]) for i in node["invocations"]] == [(t, "completed")]
    assert _usage(node["invocations"][0]) == (*USAGE, "tool_result")


# ---------------------------------------------------------------------------
# A13: read order, conflicting evidence, invalid topology
# ---------------------------------------------------------------------------


RUN_Z = "wf_p108-0z1"


def _a13_session(base: Path) -> tuple[Path, dict[str, str]]:
    """Exact, ambiguous, conflicting, self-link, cycle, and two-parent agents in one session."""
    s = Sess(base, 920)
    ids = {k: aid(920, i) for i, k in enumerate(("ok", "amb1", "amb2", "conflict", "self", "x", "y", "z", "wf"), 1)}
    t_ok = s.call("Agent", ids["ok"], "Exact task.")
    s.agent(ids["ok"], "Exact task.", meta=gen.meta("OK", tool_use_id=t_ok))
    for k in ("amb1", "amb2"):
        s.call("Agent", None, "Same prompt.", "oldest")
        s.agent(ids[k], "Same prompt.", meta=gen.meta("Amb"))
    t1 = s.call("Agent", None, "Conflict prompt.", "oldest")
    s.call("Agent", ids["conflict"], "Another prompt.")
    s.agent(ids["conflict"], "Conflict prompt.", meta=gen.meta("Conflict", tool_use_id=t1))
    t_self = s.call("Agent", None, "Self task.", "oldest")
    s.agent(ids["self"], "Self task.", meta=gen.meta("Self", tool_use_id=t_self, parentAgentId=ids["self"]))
    s.agent(ids["x"], "Cycle x.", meta=gen.meta("X", parentAgentId=ids["y"]))
    s.agent(ids["y"], "Cycle y.", meta=gen.meta("Y", parentAgentId=ids["x"]))
    wt = s.tid()
    s.root.call(wt, "Workflow", {"description": "Two parents", "workflow": "fixture-review"})
    s.root.result(wt, [{"type": "text", "text": f"Workflow {RUN_Z} finished."}],
                  {"runId": RUN_Z, "status": "completed", "agentCount": 2})
    for k in ("z", "wf"):
        s.agent(ids[k], f"Workflow step {k}.", meta=gen.meta(k, agent_type="workflow-step"),
                rel=f"workflows/{RUN_Z}/")
    s.journal(RUN_Z, [ids["z"], ids["wf"]])
    s.call("Agent", ids["z"], "Spawned z too.")  # a second topology parent for z
    return s.write(), ids


def _canon(g: dict[str, Any]) -> dict[str, Any]:
    """Sort only the collections whose order the contract leaves open.

    ``last_write_at`` is a file time: each read order uses a fresh copy of the
    session, so it differs by design and is left out of the comparison.
    """
    key = lambda o: json.dumps(o, sort_keys=True)
    no_time = lambda items: [{k: v for k, v in o.items() if k != "last_write_at"} for o in items]
    return {**g, "agents": sorted(no_time(g["agents"]), key=lambda n: n["id"]), "edges": sorted(g["edges"], key=key),
            "workflows": sorted(no_time(g["workflows"]), key=lambda w: w["run_id"]),
            "diagnostics": sorted(g["diagnostics"], key=key)}


def test_a13_invalid_topology_and_conflicts_give_diagnostics_and_no_topology_edge(tmp_path: Path) -> None:
    session, ids = _a13_session(tmp_path)
    g = _build(session)
    nodes = _nodes(g)
    for k in ("conflict", "self", "x", "y", "z"):
        assert ids[k] in nodes, k
        assert _topology_into(g, ids[k]) == [], k
        assert ids[k] in _unlinked(g), k
    bad = _diags(g, "invalid_topology")
    assert any(_names(d, ids["z"]) for d in bad)
    assert any(_names(d, ids["self"]) for d in bad)
    assert any(_names(d, ids["x"]) or _names(d, ids["y"]) for d in bad)
    assert any(_names(d, ids["conflict"]) for d in _diags(g, "conflicting_evidence"))
    assert nodes[ids["ok"]]["link_quality"] == "exact"
    assert [(e["kind"], e["source"]) for e in _topology_into(g, ids["wf"])] == [("member", RUN_Z)]


def test_a13_the_graph_is_the_same_for_20_read_orders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_discover, real_glob = cc_subagents.discover_session_files, cc_subagents._glob
    mod = _mod()
    graphs = []
    for i in range(20):
        rng = random.Random(4600 + i)

        def shuffled(items: list[Any], rng: random.Random = rng) -> list[Any]:
            out = list(items)
            rng.shuffle(out)
            return out

        def discover(session_file: Path, shuffled: Any = shuffled) -> Any:
            res = real_discover(session_file)
            return dataclasses.replace(res, agents=shuffled(res.agents), workflows=shuffled(res.workflows),
                                       diagnostics=shuffled(res.diagnostics))

        # A fresh copy per order: no cache keyed by path can serve an earlier result.
        session, _ = _a13_session(tmp_path / f"order{i}")
        with monkeypatch.context() as m:
            m.setattr(cc_subagents, "_glob", lambda d, p, shuffled=shuffled: shuffled(real_glob(d, p)))
            m.setattr(cc_subagents, "discover_session_files", discover)
            if hasattr(mod, "discover_session_files"):
                m.setattr(mod, "discover_session_files", discover)
            graphs.append(_canon(_build(session)))
    assert all(g == graphs[0] for g in graphs[1:])


# ---------------------------------------------------------------------------
# B1, B5: the five result shapes under Task and Agent, and the outcomes
# ---------------------------------------------------------------------------

#: ``(tool, shape, link, outcome, usage)``; ``unknown_status`` is a finished result with a new status text.
B1_ROWS = [
    ("Task", "older_finished", "exact", "completed", (*USAGE, "tool_result")),
    ("Task", "current_finished", "exact", "completed", (*USAGE, "tool_result")),
    ("Task", "oldest", "prompt_match", "unknown", (*USAGE, "tool_result")),
    ("Task", "oldest_interrupted", "prompt_match", "interrupted", (*USAGE, "tool_result")),
    ("Task", "background", "exact", "launched", None),
    ("Agent", "older_finished", "exact", "completed", (*USAGE, "tool_result")),
    ("Agent", "current_finished", "exact", "completed", (*USAGE, "tool_result")),
    ("Agent", "oldest", "prompt_match", "unknown", (*USAGE, "tool_result")),
    ("Agent", "oldest_interrupted", "prompt_match", "interrupted", (*USAGE, "tool_result")),
    ("Agent", "background", "exact", "completed", (*USAGE, "task_notification")),
    ("Agent", "unknown_status", "exact", "paused_for_fixture", (*USAGE, "tool_result")),
]


@pytest.fixture(scope="module")
def b1_session(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[tuple[str, str], tuple[str, str]]]:
    """One session with every row of ``B1_ROWS``; agents carry no meta, so only the result links them."""
    s = Sess(tmp_path_factory.mktemp("p108_b1"), 930)
    calls = {}
    for k, (tool, shape, *_rest) in enumerate(B1_ROWS, 1):
        a, prompt = aid(930, k), f"Shape check {k}: {tool} {shape}."
        named = shape not in ("oldest", "oldest_interrupted")
        t = s.tid()
        s.root.call(t, tool, gen.agent_input(prompt, f"{tool} {shape}", background=shape == "background"))
        real_shape = "current_finished" if shape == "unknown_status" else shape
        tur = gen.tool_use_result(real_shape, agent_id=a if named else None, prompt=prompt, text="Done.",
                                  description=f"{tool} {shape}", session=s.session)
        if shape == "unknown_status":
            tur["status"] = "paused_for_fixture"
        s.root.result(t, gen.result_text(real_shape, a, "Done."), tur)
        if (tool, shape) == ("Agent", "background"):
            s.notify(a, t, "completed", USAGE)
        s.agent(a, prompt)
        calls[(tool, shape)] = (a, t)
    return s.write(), calls


@pytest.mark.parametrize(("tool", "shape", "link", "outcome", "usage"), B1_ROWS,
                         ids=[f"{r[0]}-{r[1]}" for r in B1_ROWS])
def test_b1_b5_each_result_shape_pairs_by_tool_use_id_with_its_outcome_and_usage(
    b1_session: Any, tool: str, shape: str, link: str, outcome: str, usage: Any,
) -> None:
    session, calls = b1_session
    g = _build(session)
    agent, tool_id = calls[(tool, shape)]
    node = _nodes(g)[agent]
    assert (node["link_quality"], node["tool_use_id"]) == (link, tool_id)
    [inv] = node["invocations"]
    assert (inv["tool_use_id"], inv["kind"], inv["outcome"]) == (tool_id, "spawn", outcome)
    assert _usage(inv) == usage


# ---------------------------------------------------------------------------
# B2: an old result without a linked transcript keeps its data
# ---------------------------------------------------------------------------


def test_b2_a_transcript_whose_call_cannot_be_linked_is_unlinked_and_claims_no_invocation(tmp_path: Path) -> None:
    s = Sess(tmp_path, 931)
    t = s.call("Task", None, "Write the changelog.", "oldest")
    a = aid(931, 1)
    s.agent(a, "Write the release blog post.")
    g = _build(s.write())
    node = _nodes(g)[a]
    assert a in _unlinked(g) and node["link_quality"] == "unresolved"
    assert t not in [i["tool_use_id"] for i in node["invocations"]]


def test_b2_a_result_with_neither_agent_id_nor_transcript_invents_no_node(tmp_path: Path) -> None:
    s = Sess(tmp_path, 932)
    t1 = s.call("Task", None, "Old shape call.", "oldest")
    t2 = s.call("Agent", None, "Old interrupted call.", "oldest_interrupted")
    g = _build(s.write())
    assert g["agents"] == []
    assert not [e for e in g["edges"] if e["tool_use_id"] in (t1, t2)]


# ---------------------------------------------------------------------------
# B3, B4: evidence order and resumed agents
# ---------------------------------------------------------------------------


def test_b3_a_notification_and_a_tool_result_give_one_invocation_with_one_selected_source(tmp_path: Path) -> None:
    """Both report usage; the notification comes first in the evidence order, and the two never add."""
    s = Sess(tmp_path, 933)
    a = aid(933, 1)
    t = s.call("Agent", a, "Benchmark the parser.")
    s.notify(a, t, "completed", (2600, 5, 9100))
    s.agent(a, "Benchmark the parser.", meta=gen.meta("Bench", tool_use_id=t))
    g = _build(s.write())
    [inv] = _nodes(g)[a]["invocations"]
    assert (inv["tool_use_id"], inv["outcome"]) == (t, "completed")
    assert _usage(inv) == (2600, 5, 9100, "task_notification")


def test_b4_a_resumed_agent_keeps_each_invocations_own_outcome(tmp_path: Path) -> None:
    s = Sess(tmp_path, 934)
    a = aid(934, 1)
    t = s.call("Agent", a, "Draft the notes.", "background")
    s.notify(a, t, "killed")
    s.notify(a, t, "completed")  # the newest notification of the spawn wins
    st = s.tid()
    s.root.call(st, "SendMessage", {"to": a, "message": "Make them shorter.", "summary": "Shorten"})
    s.root.result(st, [{"type": "text", "text": "Message sent."}], {"success": True, "message": "Message sent."})
    s.notify(a, st, "killed")
    s.notify(a, None, "failed")  # names only the agent: it cannot tell the invocations apart
    at = s.agent(a, "Draft the notes.", meta=gen.meta("Draft", tool_use_id=t))
    at.say("Drafted.")
    at.user("Make them shorter.", promptId=gen._uuid("p108/934/prompt2"))
    g = _build(s.write())
    invs = _nodes(g)[a]["invocations"]
    assert [(i["kind"], i["tool_use_id"], i["outcome"]) for i in invs] == [
        ("spawn", t, "completed"), ("message", st, "killed")]


# ---------------------------------------------------------------------------
# IR2: internal runs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["internal_mixed", "internal_only"])
def test_ir2_internal_runs_get_no_link_and_sit_in_the_internal_runs_group(fx: Path, name: str) -> None:
    session = _case(fx, name)
    g = _build(session)
    internal = CASES[name]["internal"]
    assert _internal_group(g) == set(internal)
    for run in internal:
        node = _nodes(g)[run]
        assert node["internal_kind"] == ("compact" if run.startswith("acompact-") else "aside_question")
        assert (node["link_quality"], node["tool_use_id"], node["link_candidates"]) == ("unresolved", None, [])
        assert (node["caller_kind"], node["caller_id"], node["invocations"]) == ("unknown", None, [])
        assert node["locator"] == {"session_uuid": session.stem, "agent_id": run, "message_uuid": None}
        assert _edges(g, target=run) == []
        assert run not in _unlinked(g)
    assert _unlinked(g) == set()


def test_ir2_an_internal_run_whose_prompt_equals_a_call_still_gets_no_link(tmp_path: Path) -> None:
    s = Sess(tmp_path, 935)
    t = s.call("Agent", None, "Which file holds the lexer?", "oldest")
    run = "aside_question-46000000000003a7"
    s.agent(run, "Which file holds the lexer?")
    g = _build(s.write())
    node = _nodes(g)[run]
    assert (node["kind"], node["internal_kind"]) == ("internal", "aside_question")
    assert (node["link_quality"], node["tool_use_id"], node["link_candidates"]) == ("unresolved", None, [])
    assert _edges(g, target=run) == [] and not [e for e in g["edges"] if e["tool_use_id"] == t]
    assert run not in _unlinked(g) and len(g["agents"]) == 1
