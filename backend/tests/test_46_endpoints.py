"""Issue #46 Phase 1, P1-13: the graph, steps, and agent routes.

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-13, §5
(IR3, CX3), §9, §10; the old test cases D1-D5, A7, A10, A11, and C6
(``ff1a9422:PLANS/2026.10.24-subagent-viewer-test-cases.md``); the contract
``PLANS/contracts/46-phase1/models.md`` (§3.4 ``ConversationDetail``, §4.7
``SubagentNode``, §4.11 ``SubagentGraph``, §4.12-§4.14 ``Step`` and
``StepsPage``, ``batch``) and ``sources.md``.

What the routes must do:

* ``GET /{uuid}/subagents``: the session's ``SubagentGraph`` (Claude Code,
  Codex, Cowork). Any Codex thread of a tree gives its root's graph, read
  from discovered paths only. Desktop gives the source's answer: no
  subagents (an empty graph). ``?resolve=<id>`` reads that agent's callers.
  A second request reads no transcript (the graph cache).
* ``GET /{uuid}/steps``: one ``StepsPage``; ``agent_id``, ``cursor`` (both
  ways), ``limit``, ``from=end``, ``batch``; a bad cursor is 400.
* ``GET /{uuid}/subagents/{agent_id}``: also internal runs (``is_internal``,
  ``internal_kind``, the kind as the title) and ghosts (200,
  ``transcript_state: "missing"``, no invented messages). The export and a
  bookmark locator of an internal run work too.
* Lookups go through the session's own graph: never a read of an unrelated
  session, of a symlink target outside the project, or of an
  ``<output-file>``; a bad id is 422, an unknown one 404.

Synthetic data only: the checked-in ``fixtures/subagents``,
``codex_subagents``, and ``cowork_subagents`` sets (the ``env`` fixtures of
``test_46_enrich``), plus sessions built here with ``subagents_gen``.
"""

from __future__ import annotations

import itertools
import json
import os
from pathlib import Path
from typing import Any

import pytest

from backend.long_paths import fs_path
from backend.tests import test_46_enrich as _enrich
from backend.tests.builders import build_desktop_conv, write_desktop_conv
from backend.tests.fixtures import subagents_gen as gen
from backend.tests.test_46_enrich import (
    CASES,
    CW_CASES,
    CX_FIXTURES,
    Env,
    _case,
    _reset,
    _write_case,
    open_spy,
)
from backend.tests.test_46_steps import Sess, _assistant, _singles, _usage, _use

# ---------------------------------------------------------------------------
# The assumed paths and names (one place)
# ---------------------------------------------------------------------------

GRAPH = "/api/conversations/{uuid}/subagents"  # models.md §4.11; frontend api.getSubagentGraph
RESOLVE = "resolve"  # models.md §5
STEPS = "/api/conversations/{uuid}/steps"  # models.md §4.12; frontend api.getSteps
AGENT_ID, CURSOR, LIMIT, FROM, FROM_END, BATCH = "agent_id", "cursor", "limit", "from", "end", "batch"
AGENT = "/api/conversations/{uuid}/subagents/{agent_id}"  # main's agent route (frontend api.getAgentTranscript)
EXPORT_MD = "/api/conversations/{uuid}/export/markdown"  # with ?agent_id=
BOOKMARKS = "/api/bookmarks"
#: ui-words.md: the agent route's title for an internal run.
INTERNAL_TITLES = {"compact": "Compaction", "aside_question": "Side question"}
#: sources.md: Desktop has no subagents. Assumed: 200 and an empty graph of source CLAUDE_AI.
DESKTOP_STATUS = 200
BAD_CURSOR, BAD_ID, UNKNOWN = 400, 422, 404

GRAPH_KEYS = {"session_uuid", "source", "agents", "workflows", "edges", "diagnostics"}
NODE_KEYS = {
    "id", "kind", "source", "locator", "title", "agent_type", "description", "model", "internal_kind",
    "caller_kind", "caller_id", "tool_use_id", "link_quality", "link_candidates", "invocations",
    "started_at", "last_write_at", "evidence", "transcript_state", "workflow_run_id", "workflow_phase",
}
PAGE_KEYS = {"items", "cursor_before", "cursor_after", "total_count", "aggregates", "coverage", "diagnostics"}
STEP_KEYS = {
    "locator", "tool_use_id", "position", "prompt_id", "name", "input_summary", "target", "parallel_group",
    "result_state", "is_error", "started_at", "ended_at", "elapsed_ms", "turn_index", "batch_size",
}


#: The fixtures: the Claude Code and Cowork sets in a temporary home, and the Codex set too.
env = _enrich.env
codex_env = _enrich.codex_env

CX = {c["name"]: c for c in json.loads((CX_FIXTURES / "cases.json").read_text(encoding="utf-8"))}
CX_ROLLOUTS = {Path(f).name for c in CX.values() for f in c["files"]}


# ---------------------------------------------------------------------------
# Accessors
# ---------------------------------------------------------------------------


def _graph(env: Env, uuid: str, resolve: str | None = None) -> Any:
    return env.client.get(GRAPH.format(uuid=uuid), params={RESOLVE: resolve} if resolve is not None else None)


def _graph_ok(env: Env, uuid: str, resolve: str | None = None) -> dict[str, Any]:
    from backend.models import SubagentGraph

    r = _graph(env, uuid, resolve)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == GRAPH_KEYS
    assert all(set(n) == NODE_KEYS for n in body["agents"]), body["agents"]
    SubagentGraph.model_validate(body)
    return body


def _steps(env: Env, uuid: str, **params: Any) -> Any:
    return env.client.get(STEPS.format(uuid=uuid), params={k: v for k, v in params.items() if v is not None})


def _steps_ok(env: Env, uuid: str, **params: Any) -> dict[str, Any]:
    from backend.models import StepsPage

    r = _steps(env, uuid, **params)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == PAGE_KEYS
    assert all(set(s) == STEP_KEYS for s in body["items"]), body["items"]
    StepsPage.model_validate(body)
    return body


def _agent(env: Env, uuid: str, agent_id: str) -> Any:
    return env.client.get(AGENT.format(uuid=uuid, agent_id=agent_id))


def _agent_ok(env: Env, uuid: str, agent_id: str) -> dict[str, Any]:
    from backend.models import ConversationDetail

    r = _agent(env, uuid, agent_id)
    assert r.status_code == 200, r.text
    ConversationDetail.model_validate(r.json())
    return r.json()


def _nodes(g: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {n["id"]: n for n in g["agents"]}


def _ids(pages: list[dict[str, Any]]) -> list[str]:
    return [s["tool_use_id"] for p in pages for s in p["items"]]


def _walk(first: dict[str, Any], fetch: Any, key: str) -> list[dict[str, Any]]:
    pages = [first]
    while (cursor := pages[-1][key]) is not None:
        assert len(pages) < 100, "the cursors do not end"
        pages.append(fetch(cursor))
    return pages


def _session(env: Env, name: str) -> Path:
    c = CASES[name]
    return env.claude / "projects" / c["project"] / f"{c['session']}.jsonl"


def _raw_uuids(path: Path) -> set[str]:
    out = set()
    for line in fs_path(path).read_bytes().splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("uuid"), str):
            out.add(row["uuid"])
    return out


def _real(p: Path) -> Path:
    return Path(os.path.realpath(p))


def _foreign(seen: list[Path], env: Env, own: str, *, siblings_ok: bool = False) -> list[Path]:
    """Opened paths of another session: its session file (unless ``siblings_ok``), its own
    folder, or another project. Legacy ``agent-*.jsonl`` heads in the project folder are allowed (D3)."""
    projects = _real(env.claude / "projects")
    out = []
    for p in seen:
        try:
            rel = p.relative_to(projects)
        except ValueError:
            continue
        parts = rel.parts
        if parts[0] != gen.PROJECT:
            out.append(p)
        elif len(parts) == 2 and parts[1].endswith(".jsonl") and not parts[1].startswith("agent-"):
            if parts[1] != f"{own}.jsonl" and not siblings_ok:
                out.append(p)
        elif len(parts) > 2 and parts[1] != own:
            out.append(p)
    return out


# ---------------------------------------------------------------------------
# D1: the graph route gives the contract graph of each Claude Code session
# ---------------------------------------------------------------------------

D1_CASES = ["legacy", "nested", "workflow", "internal_only", "internal_mixed", "ghost", "malformed", "spanning",
            "both_layouts_same_id", "is_fork_agent", "chat_only", "live"]


@pytest.mark.parametrize("name", D1_CASES)
def test_d1_the_graph_route_gives_the_sessions_contract_graph(env: Env, name: str) -> None:
    case = CASES[name]
    r = _graph(env, case["session"])
    g = _graph_ok(env, case["session"])
    assert (g["session_uuid"], g["source"]) == (case["session"], "CLAUDE_CODE")
    nodes = _nodes(g)
    expected = {k for k, v in case["agents"].items() if v != "unknown"} | set(case["internal"]) | set(case["ghosts"])
    assert set(nodes) == expected
    for i in case["internal"]:
        assert (nodes[i]["kind"], nodes[i]["link_quality"]) == ("internal", "unresolved")
        assert nodes[i]["internal_kind"] == ("compact" if i.startswith("acompact-") else "aside_question")
    for i in case["ghosts"]:
        assert (nodes[i]["kind"], nodes[i]["transcript_state"]) == ("ghost", "missing")
    assert {w["run_id"] for w in g["workflows"]} == set(case.get("workflow_runs", []))
    assert all(n["locator"]["session_uuid"] == case["session"] for n in g["agents"])
    ends = [e[k] for e in g["edges"] for k in ("source", "target")]
    assert not any("/" in i for i in [*nodes, *ends]), "a slash id"
    assert str(env.tmp) not in r.text, "a filesystem path in the body"


def test_d1_the_graph_route_of_an_unknown_session_is_404(env: Env) -> None:
    _graph_ok(env, CASES["nested"]["session"])  # the route works: a 404 comes from the lookup
    assert _graph(env, gen.sid(990)).status_code == UNKNOWN


def test_the_graph_route_of_a_desktop_conversation_is_an_empty_graph(env: Env) -> None:
    uuid = "46d00000-0000-4000-8000-000000000013"
    write_desktop_conv(env.data_dir / "by-org" / "org-p113", build_desktop_conv(uuid=uuid, name="Desktop", body="hi"))
    _reset()
    assert env.client.get(f"/api/conversations/{uuid}").status_code == 200  # the conversation is there
    r = _graph(env, uuid)
    assert r.status_code == DESKTOP_STATUS, r.text
    g = _graph_ok(env, uuid)
    assert (g["session_uuid"], g["source"]) == (uuid, "CLAUDE_AI")
    assert g["agents"] == g["workflows"] == g["edges"] == []


def test_d1_the_agent_route_gives_only_that_agents_transcript(env: Env) -> None:
    case = CASES["live"]
    agent = "a460064000000000a"
    d = _agent_ok(env, case["session"], agent)
    assert (d["uuid"], d["agent_id"], d["source"]) == (case["session"], agent, "CLAUDE_CODE")
    (rel,) = [f for f in case["files"] if f.endswith(f"agent-{agent}.jsonl")]
    own = _raw_uuids(env.claude / rel)
    got = {m["uuid"] for m in d["messages"]}
    assert got and got <= own
    assert not got & _raw_uuids(_session(env, "live"))


def test_d2_an_agents_own_agent_call_carries_a_ref_to_its_child(env: Env) -> None:
    case = CASES["nested"]
    d = _agent_ok(env, case["session"], "a4600060000000001")
    refs = [b["subagent_ref"] for m in d["messages"] for b in m["content"]
            if b.get("type") == "tool_use" and b.get("name") in ("Agent", "Task") and b.get("subagent_ref")]
    assert [r.get("agent_id") for r in refs] == ["a4600060000000002"]


# ---------------------------------------------------------------------------
# A7: ?resolve= loads the ancestry of one agent
# ---------------------------------------------------------------------------


def test_a7_resolve_loads_the_callers_transcript_and_links_the_nested_agent(env: Env) -> None:
    case = CASES["nested"]
    a, b = "a4600060000000001", "a4600060000000002"
    parent = _real(_session(env, "nested").parent / case["session"] / "subagents" / f"agent-{a}.jsonl")
    with open_spy() as seen:
        first = _graph_ok(env, case["session"])
    assert parent not in seen, "the first graph read the parent's transcript"
    assert (_nodes(first)[b]["evidence"], _nodes(first)[b]["tool_use_id"]) == ("partial", None)

    g = _graph_ok(env, case["session"], resolve=b)
    node = _nodes(g)[b]
    assert (node["evidence"], node["link_quality"], node["caller_kind"], node["caller_id"]) == (
        "complete", "exact", "agent", a)
    assert node["tool_use_id"]
    assert [(e["source"], e["tool_use_id"]) for e in g["edges"] if e["kind"] == "spawned" and e["target"] == b] == [
        (a, node["tool_use_id"])]


@pytest.mark.parametrize("child", ["a46001c0000000002", "a46001c0000000003"], ids=["parent-agent-id", "enclosing"])
def test_a7_resolve_links_a_nested_agent_through_its_nesting_keys(env: Env, child: str) -> None:
    case = CASES["nesting_keys"]
    g = _graph_ok(env, case["session"], resolve=child)
    node = _nodes(g)[child]
    assert (node["caller_kind"], node["caller_id"]) == ("agent", case["parents"][child])
    assert [e["source"] for e in g["edges"] if e["kind"] == "spawned" and e["target"] == child] == [
        case["parents"][child]]


# ---------------------------------------------------------------------------
# D3: bad ids, unknown ids, another session's ids
# ---------------------------------------------------------------------------

BAD_IDS = ["a.b", "a b", "é", "a" * 65, "a\x01b", "../x"]
BAD_IDS_N = ["dot", "space", "unicode", "65-chars", "control", "traversal"]


@pytest.mark.parametrize("bad", BAD_IDS, ids=BAD_IDS_N)
def test_d3_a_bad_resolve_id_is_422(env: Env, bad: str) -> None:
    assert _graph(env, CASES["nested"]["session"], resolve=bad).status_code == BAD_ID


@pytest.mark.parametrize("bad", BAD_IDS, ids=BAD_IDS_N)
def test_d3_a_bad_steps_agent_id_is_422(env: Env, bad: str) -> None:
    assert _steps(env, CASES["nested"]["session"], **{AGENT_ID: bad}).status_code == BAD_ID


@pytest.mark.parametrize("unknown", ["a", "a" * 64], ids=["1-char", "64-chars"])
def test_d3_a_valid_unknown_id_is_404_on_every_route(env: Env, unknown: str) -> None:
    s = CASES["nested"]["session"]
    _graph_ok(env, s)  # the route works: a 404 comes from the lookup
    assert _graph(env, s, resolve=unknown).status_code == UNKNOWN
    assert _steps(env, s, **{AGENT_ID: unknown}).status_code == UNKNOWN
    assert _agent(env, s, unknown).status_code == UNKNOWN


def test_d3_another_sessions_agent_is_404_and_its_file_is_never_read(env: Env) -> None:
    own, other = CASES["current_prompt_match"], CASES["current_tool_use_id"]
    agent = "a4600030000000001"
    path = _real(_session(env, "current_tool_use_id").parent / other["session"] / "subagents" / f"agent-{agent}.jsonl")
    _graph_ok(env, own["session"])
    with open_spy() as seen:
        assert _graph(env, own["session"], resolve=agent).status_code == UNKNOWN
        assert _steps(env, own["session"], **{AGENT_ID: agent}).status_code == UNKNOWN
        assert _agent(env, own["session"], agent).status_code == UNKNOWN
    assert path not in seen


# ---------------------------------------------------------------------------
# Lookups go through the session's own graph
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("route", ["agent", pytest.param("steps-agent"),
                                   pytest.param("steps-root")])
def test_lookups_never_read_an_unrelated_session(env: Env, route: str) -> None:
    s, agent = CASES["current_tool_use_id"]["session"], "a4600030000000001"
    with open_spy() as seen:
        if route == "agent":
            _agent_ok(env, s, agent)
        elif route == "steps-agent":
            _steps_ok(env, s, **{AGENT_ID: agent})
        else:
            _steps_ok(env, s)
    assert _foreign(seen, env, s) == []


def test_the_graph_route_never_reads_another_sessions_agents(env: Env) -> None:
    """Sibling session files may give fork evidence (P1-27); their agents and other projects never."""
    s = CASES["internal_mixed"]["session"]
    with open_spy() as seen:
        _graph_ok(env, s)
        _graph_ok(env, s, resolve="a46000b0000000001")
    assert _foreign(seen, env, s, siblings_ok=True) == []


@pytest.mark.parametrize("name", ["live", "internal_mixed", "ghost", "workflow", "nested", "spanning"])
def test_every_graph_node_opens_on_the_agent_route_and_the_steps_route(env: Env, name: str) -> None:
    s = CASES[name]["session"]
    for node in _graph_ok(env, s)["agents"]:
        agent = node["locator"]["agent_id"]
        if agent is None:
            continue
        assert node["locator"]["session_uuid"] == s
        d = _agent_ok(env, s, agent)
        assert (d["uuid"], d["agent_id"]) == (s, agent)
        page = _steps_ok(env, s, **{AGENT_ID: agent})
        assert all((st["locator"]["session_uuid"], st["locator"]["agent_id"]) == (s, agent) for st in page["items"])


# ---------------------------------------------------------------------------
# D4: a symlink cannot escape the project
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("layout", ["file", "dir"])
def test_d4_a_symlink_outside_the_project_is_never_read_or_served(env: Env, layout: str) -> None:
    s = CASES["chat_only"]["session"]
    agent = "a4600130000000099"
    words = "p113 sentinel d4 words"
    outside = env.tmp / "outside" / "d4"
    fs_path(outside).mkdir(parents=True)
    target = outside / f"agent-{agent}.jsonl"
    t = gen.agent_file("p113/d4", s, agent, words, words, gen.T0)
    fs_path(target).write_bytes(t.bytes())
    sub = _session(env, "chat_only").parent / s / "subagents"
    try:
        if layout == "file":
            fs_path(sub).mkdir(parents=True)
            os.symlink(target, sub / f"agent-{agent}.jsonl")
        else:
            fs_path(sub.parent).mkdir(parents=True)
            os.symlink(outside, sub, target_is_directory=True)
    except (OSError, NotImplementedError) as e:
        pytest.skip(f"no symlinks here: {e}")
    _reset()
    with open_spy() as seen:
        g = _graph(env, s)
        steps = _steps(env, s, **{AGENT_ID: agent})
        detail = _agent(env, s, agent)
    assert g.status_code == 200, g.text
    assert agent not in _nodes(g.json()) or _nodes(g.json())[agent]["transcript_state"] == "missing"
    assert (steps.status_code, detail.status_code) == (UNKNOWN, UNKNOWN)
    assert _real(target) not in seen
    assert not any(words in r.text for r in (g, steps, detail))


# ---------------------------------------------------------------------------
# D5: an <output-file> is never opened
# ---------------------------------------------------------------------------


def test_d5_the_output_file_of_a_notification_is_never_opened(env: Env) -> None:
    c = _case("p113_d5", 913)
    c.root.user("A background helper (fxp113d5).")
    agent, tid = gen.aid(c.n, 1), c.tool_id()
    gen.spawn(c.root, "Agent", tid, agent, "Scan the logs.", "Scan logs", "background", "")
    c.current(agent, "Scan the logs.", "No errors.", gen.meta("Scan logs", tool_use_id=tid))
    c.root.user(gen.notification(agent, tid, "Scan logs", "No errors.", c.session),
                origin={"kind": "task-notification"}, promptSource="system")
    c.root.say("Done.")
    s = _write_case(env, c)
    sentinel = env.tmp / "outside" / "d5.output"
    fs_path(sentinel.parent).mkdir(parents=True)
    fs_path(sentinel).write_text("p113 sentinel d5 words", encoding="utf-8")
    session = env.claude / "projects" / gen.PROJECT / f"{s}.jsonl"
    old = json.dumps(gen.output_file(gen.PROJECT, s, agent))[1:-1].encode()
    new = json.dumps(str(sentinel))[1:-1].encode()
    raw = fs_path(session).read_bytes()
    assert old in raw
    fs_path(session).write_bytes(raw.replace(old, new))
    _reset()
    with open_spy() as seen:
        bodies = [
            _graph_ok(env, s), _graph_ok(env, s, resolve=agent), _agent_ok(env, s, agent),
            _steps_ok(env, s), _steps_ok(env, s, **{AGENT_ID: agent}),
        ]
    assert _real(sentinel) not in seen
    assert "p113 sentinel d5 words" not in json.dumps(bodies)


# ---------------------------------------------------------------------------
# A10: bad files do not break the routes
# ---------------------------------------------------------------------------


def test_a10_bad_files_keep_every_route_up_and_are_named_in_the_diagnostics(env: Env) -> None:
    case = CASES["malformed"]
    s = case["session"]
    g = _graph_ok(env, s)
    assert set(_nodes(g)) == {"a4600150000000001", "a4600150000000002", "a4600150000000004"}
    details = " ".join(d.get("detail") or "" for d in g["diagnostics"])
    assert "agent-a4600150000000001.meta.json" in details and "journal.jsonl" in details
    assert any(d["code"] == "unknown_layout" and d["node_id"] == "a4600150000000003" for d in g["diagnostics"])
    session = env.client.get(f"/api/conversations/{s}")
    assert session.status_code == 200 and session.json()["messages"]
    bad = _steps_ok(env, s, **{AGENT_ID: "a4600150000000002"})
    assert any("agent-a4600150000000002.jsonl" in (d.get("detail") or "") for d in bad["diagnostics"])
    assert _agent(env, s, "a4600150000000002").status_code != 500
    assert _agent(env, s, "a4600150000000003").status_code == UNKNOWN


def test_a10_a_meta_with_trailing_bytes_keeps_its_node_and_says_so(env: Env) -> None:
    g = _graph_ok(env, CASES["meta_trailing_bytes"]["session"])
    assert "a46000e0000000001" in _nodes(g)
    assert [d["node_id"] for d in g["diagnostics"] if d["code"] == "trailing_bytes"] == ["a46000e0000000001"]


# ---------------------------------------------------------------------------
# A11: a ghost on every route
# ---------------------------------------------------------------------------


def test_a11_a_ghost_opens_with_transcript_missing_and_no_steps(env: Env) -> None:
    case = CASES["ghost"]
    s = case["session"]
    nodes = _nodes(_graph_ok(env, s))
    for ghost in case["ghosts"]:
        assert (nodes[ghost]["kind"], nodes[ghost]["transcript_state"]) == ("ghost", "missing")
        d = _agent_ok(env, s, ghost)
        assert (d["uuid"], d["agent_id"], d.get("transcript_state")) == (s, ghost, "missing")
        assert d["messages"] == []
        page = _steps_ok(env, s, **{AGENT_ID: ghost})
        assert page["items"] == [] and page["total_count"] == 0
        assert page["aggregates"]["tokens"]["total_tokens"] is None
        assert [d["code"] for d in page["diagnostics"]] == ["ghost_agent"]


def test_a11_a_ghost_whose_transcript_appears_becomes_one_agent_node(env: Env) -> None:
    case = CASES["ghost"]
    s, ghost = case["session"], case["ghosts"][0]
    before = _nodes(_graph_ok(env, s))[ghost]
    folder = _session(env, "ghost").parent / s / "subagents"
    fs_path(folder).mkdir(parents=True)
    t = gen.agent_file("p113/a11", s, ghost, "Late prompt.", "Late reply.", gen.T0)
    fs_path(folder / f"agent-{ghost}.jsonl").write_bytes(t.bytes())
    fs_path(folder / f"agent-{ghost}.meta.json").write_bytes(
        gen.meta_bytes(gen.meta("Late", tool_use_id=before["tool_use_id"])))
    g = _graph_ok(env, s)  # no reset: the cache must see the new file
    (node,) = [n for n in g["agents"] if n["id"] == ghost]
    assert (node["kind"], node["transcript_state"]) == ("agent", "present")
    assert [i["tool_use_id"] for i in node["invocations"]] == [i["tool_use_id"] for i in before["invocations"]]
    assert _agent_ok(env, s, ghost).get("transcript_state") in (None, "present")


# ---------------------------------------------------------------------------
# IR3: internal runs on the agent route, the export, and a bookmark
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("run", ["acompact-460000000000000b", "aside_question-460000000000000b"])
def test_ir3_the_agent_route_opens_an_internal_run(env: Env, run: str) -> None:
    s = CASES["internal_mixed"]["session"]
    kind = "compact" if run.startswith("acompact-") else "aside_question"
    d = _agent_ok(env, s, run)
    assert (d["uuid"], d["agent_id"], d.get("is_internal"), d.get("internal_kind")) == (s, run, True, kind)
    assert d["name"] == INTERNAL_TITLES[kind]
    assert d.get("transcript_state") in (None, "present")
    assert d["messages"]


def test_ir3_a_normal_agent_is_not_marked_internal(env: Env) -> None:
    d = _agent_ok(env, CASES["internal_mixed"]["session"], "a46000b0000000001")
    assert not d.get("is_internal") and d.get("internal_kind") is None


def test_ir3_the_export_of_an_internal_run_works(env: Env) -> None:
    s, run = CASES["internal_mixed"]["session"], "acompact-460000000000000b"
    r = env.client.get(EXPORT_MD.format(uuid=s), params={"agent_id": run})
    assert r.status_code == 200, r.text
    assert run in r.headers.get("content-disposition", "")


def test_ir3_a_bookmark_locator_of_an_internal_run_opens_its_message(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_EXPLORER_BOOKMARKS_FILE", str(env.tmp / "bookmarks.json"))
    s, run = CASES["internal_mixed"]["session"], "acompact-460000000000000b"
    message = _agent_ok(env, s, run)["messages"][-1]["uuid"]
    r = env.client.post(BOOKMARKS, json={"conversation_id": s, "message_uuid": message, "source": "claude_code",
                                         "snippet": "x", "note": "", "agent_id": run})
    assert r.status_code == 201, r.text
    (mark,) = env.client.get(BOOKMARKS).json()["bookmarks"]
    d = _agent_ok(env, mark["conversation_id"], mark["agent_id"])
    assert mark["message_uuid"] in [m["uuid"] for m in d["messages"]]


def test_ir3_a_cowork_inner_internal_run_opens_on_the_agent_route(env: Env) -> None:
    case = CW_CASES["cw_inner_transcripts"]
    (run,) = case["internal"]
    d = _agent_ok(env, case["session"], run)
    assert (d.get("is_internal"), d.get("internal_kind"), d["name"]) == (True, "compact", "Compaction")


# ---------------------------------------------------------------------------
# The steps route: agent_id, cursor both ways, limit, from=end, batch, 400
# ---------------------------------------------------------------------------


def _root_with_calls(env: Env, n: int, count: int) -> tuple[str, list[str], str, list[str]]:
    """A session with ``count`` own Bash calls and one agent with 7 calls."""
    s = Sess(env.tmp, n)
    s.root.user(f"Many calls (fxp113steps{n}).")
    a, t = gen.aid(n, 1), s.tid()
    gen.spawn(s.root, "Agent", t, a, "Side work.", "Side", "current_finished", "Side done.")
    ag = s.agent(a, "Side work.", tool_use_id=t)
    agent_calls = [gen.tuid(n, 900 + k) for k in range(7)]
    _singles(ag, agent_calls, "agent")
    own = [gen.tuid(n, 100 + k) for k in range(count)]
    _singles(s.root, own, "root")
    s.write()
    _reset()
    return s.session, [t, *own], a, agent_calls


def test_steps_from_end_opens_on_the_last_page_and_the_cursors_walk_both_ways(env: Env) -> None:
    s, every, _, _ = _root_with_calls(env, 1301, 130)

    def fetch(cursor: str) -> dict[str, Any]:
        return _steps_ok(env, s, **{CURSOR: cursor, LIMIT: 50})

    last = _steps_ok(env, s, **{FROM: FROM_END, LIMIT: 50})
    assert last["cursor_after"] is None and every[-1] in _ids([last])
    back = _walk(last, fetch, "cursor_before")
    for later, earlier in itertools.pairwise(back):
        assert max(st["position"] for st in earlier["items"]) < min(st["position"] for st in later["items"])
    assert sorted(_ids(back), key=every.index) == every and len(_ids(back)) == len(every)
    forward = _walk(back[-1], fetch, "cursor_after")
    assert back[-1]["cursor_before"] is None and _ids(forward) == every
    assert all(len(p["items"]) <= 50 for p in back + forward)
    assert {p["total_count"] for p in back + forward} == {len(every)}

    first = _steps_ok(env, s, **{LIMIT: 50})  # without from: the first page
    assert first["cursor_before"] is None and first["items"][0]["position"] == 0


def test_steps_limit_bounds_the_page(env: Env) -> None:
    s, every, _, _ = _root_with_calls(env, 1302, 20)
    page = _steps_ok(env, s, **{LIMIT: 7})
    assert _ids([page]) == every[:7] and page["cursor_after"] is not None


def test_steps_agent_id_gives_that_agents_calls_only(env: Env) -> None:
    s, _, agent, calls = _root_with_calls(env, 1303, 3)
    page = _steps_ok(env, s, **{AGENT_ID: agent, LIMIT: 50})
    assert _ids([page]) == calls
    assert all((st["locator"]["session_uuid"], st["locator"]["agent_id"]) == (s, agent) for st in page["items"])


def test_steps_batch_pages_the_calls_of_one_oversized_batch(env: Env) -> None:
    s = Sess(env.tmp, 1304)
    a = gen.aid(1304, 1)
    s.root.user("A huge batch (fxp113batch).")
    ag = s.agent(a, "Read 60 files at once.")
    head, huge = [gen.tuid(1304, 100 + k) for k in range(3)], [gen.tuid(1304, 200 + k) for k in range(60)]
    _singles(ag, head, "head")
    for tid in huge:
        _assistant(ag, [_use(tid, "Read", {"file_path": f"/x/{tid}"})], "msg_huge", _usage(1, 1))
    s.write()
    _reset()
    page = _steps_ok(env, s.session, **{AGENT_ID: a, LIMIT: 50})
    assert [(st["tool_use_id"], st["batch_size"]) for st in page["items"]] == [
        *[(t, None) for t in head], (huge[0], 60)]

    def fetch(cursor: str) -> dict[str, Any]:
        return _steps_ok(env, s.session, **{AGENT_ID: a, LIMIT: 50, BATCH: "msg_huge", CURSOR: cursor})

    detail = _walk(_steps_ok(env, s.session, **{AGENT_ID: a, LIMIT: 50, BATCH: "msg_huge"}), fetch, "cursor_after")
    assert _ids(detail) == huge
    assert all(len(p["items"]) <= 50 for p in detail)


@pytest.mark.parametrize("cursor", ["garbage", "after:", "sideways:3", "after:-1", "before:1x"])
def test_steps_a_bad_cursor_is_400(env: Env, cursor: str) -> None:
    s = CASES["tools_only"]["session"]
    _steps_ok(env, s)
    assert _steps(env, s, **{CURSOR: cursor}).status_code == BAD_CURSOR


def test_steps_of_an_unknown_session_is_404(env: Env) -> None:
    _steps_ok(env, CASES["tools_only"]["session"])
    assert _steps(env, gen.sid(991)).status_code == UNKNOWN


def test_steps_of_an_internal_run_open(env: Env) -> None:
    s, run = CASES["internal_mixed"]["session"], "acompact-460000000000000b"
    page = _steps_ok(env, s, **{AGENT_ID: run})
    assert all(st["locator"]["agent_id"] == run for st in page["items"])


# ---------------------------------------------------------------------------
# C6: cache keys include the agent
# ---------------------------------------------------------------------------


def test_c6_alternating_requests_always_get_their_own_locators_content(env: Env) -> None:
    s = Sess(env.tmp, 1306)
    shared = "46c6c6c6-0000-4000-8000-000000001306"
    words: dict[str | None, str] = {None: "c6 root words", "one": "c6 agent one words", "two": "c6 agent two words"}
    s.root.user("Two helpers (fxp113c6).")
    s.root.say(words[None], uuid=shared)
    agents: dict[str, str] = {}
    for k in ("one", "two"):
        a, t = gen.aid(1306, len(agents) + 1), s.tid()
        gen.spawn(s.root, "Agent", t, a, f"Work {k}.", k, "current_finished", "ok")
        ag = s.agent(a, f"Work {k}.", tool_use_id=t)
        ag.say(words[k], uuid=shared)
        ag.bash(gen.tuid(1306, 500 + len(agents)), f"echo {k}", k)
        agents[k] = a
    s.write()
    _reset()

    def text_of(body: dict[str, Any]) -> str:
        (m,) = [m for m in body["messages"] if m["uuid"] == shared]
        return json.dumps(m["content"])

    for who in [None, "one", "two", "one", None, "two", "two", None, "one"]:
        if who is None:
            r = env.client.get(f"/api/conversations/{s.session}")
            assert r.status_code == 200
            got = text_of(r.json())
        else:
            got = text_of(_agent_ok(env, s.session, agents[who]))
            page = _steps_ok(env, s.session, **{AGENT_ID: agents[who]})
            assert [st["input_summary"] for st in page["items"]] == [f"echo {who}"]
        assert words[who] in got and not any(w in got for kk, w in words.items() if kk != who)


# ---------------------------------------------------------------------------
# The graph cache: a second request reads no transcript
# ---------------------------------------------------------------------------


def test_a_second_claude_code_graph_request_reads_no_transcript(env: Env) -> None:
    s = CASES["internal_mixed"]["session"]
    first = _graph_ok(env, s)
    with open_spy() as seen:
        second = _graph_ok(env, s)
    assert second == first
    assert [p for p in seen if p.suffix == ".jsonl"] == []


def test_a_second_cowork_graph_request_reads_no_transcript(env: Env) -> None:
    s = CW_CASES["cw_inner_transcripts"]["session"]
    first = _graph_ok(env, s)
    with open_spy() as seen:
        second = _graph_ok(env, s)
    assert second == first
    assert [p for p in seen if p.suffix == ".jsonl"] == []


def test_a_second_codex_graph_request_reads_no_rollout(codex_env: Env) -> None:
    root = CX["cx_root"]["thread"]
    first = _graph_ok(codex_env, root)
    with open_spy() as seen:
        second = _graph_ok(codex_env, root)
    assert second == first
    assert [p for p in seen if p.suffix == ".jsonl"] == []


# ---------------------------------------------------------------------------
# CX3: Codex: any thread of the tree gives the root's graph
# ---------------------------------------------------------------------------

CX3_THREADS = [("cx_root", "cx_root"), ("cx_child", "cx_root"), ("cx_grandchild", "cx_root"),
               ("cx_fork_and_spawn", "cx_root"), ("cx_old_format", "cx_root"), ("cx_no_spawn_call", "cx_root"),
               ("cx_spawn_copied_history", "cx_root_170"), ("cx_review_170", "cx_root_170"),
               ("cx_guardian_review", "cx_root_170"), ("cx_memory_consolidation", "cx_root_170")]


@pytest.mark.parametrize(("thread", "root"), CX3_THREADS, ids=[t for t, _ in CX3_THREADS])
def test_cx3_any_thread_of_the_tree_gives_the_roots_graph(codex_env: Env, thread: str, root: str) -> None:
    uuid, root_uuid = CX[thread]["thread"], CX[root]["thread"]
    g = _graph_ok(codex_env, uuid)
    assert (g["session_uuid"], g["source"]) == (root_uuid, "CODEX")
    assert uuid == root_uuid or uuid in _nodes(g)
    assert g == _graph_ok(codex_env, root_uuid)


def test_cx3_the_codex_graph_reads_discovered_rollouts_only(codex_env: Env) -> None:
    with open_spy() as seen:
        _graph_ok(codex_env, CX["cx_grandchild"]["thread"])
        _graph_ok(codex_env, CX["cx_root"]["thread"], resolve=CX["cx_grandchild"]["thread"])
    opened = {p.name for p in seen if p.suffix == ".jsonl"}
    assert opened <= CX_ROLLOUTS, opened - CX_ROLLOUTS


def test_cx7_codex_steps_on_the_route_never_group_and_have_unknown_tokens(codex_env: Env) -> None:
    uuid = CX["cx_root"]["thread"]
    page = _steps_ok(codex_env, uuid, **{FROM: FROM_END})
    assert page["items"] and all(st["parallel_group"] is None for st in page["items"])
    assert all(st["locator"]["session_uuid"] == uuid for st in page["items"])
    assert set(page["aggregates"]["tokens"].values()) == {None}


# ---------------------------------------------------------------------------
# Cowork: the graph and the steps of its agents
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["cw_inline_subagents", "cw_inner_transcripts"])
def test_the_cowork_graph_has_one_node_per_agent_call(env: Env, name: str) -> None:
    case = CW_CASES[name]
    g = _graph_ok(env, case["session"])
    assert (g["session_uuid"], g["source"]) == (case["session"], "CLAUDE_COWORK")
    inner = case.get("inner_agents", {})
    linked = set(inner.values())
    expected = {c for c in case["subagents"] if c not in linked} | set(inner) | set(case.get("internal", []))
    assert set(_nodes(g)) == expected


def test_cowork_steps_of_an_agent_come_from_its_rows_and_leave_the_main_stream(env: Env) -> None:
    case = CW_CASES["cw_inline_subagents"]
    s = case["session"]
    main = _steps_ok(env, s)
    for call in case["subagents"]:
        page = _steps_ok(env, s, **{AGENT_ID: call})
        assert page["items"], call
        assert all(st["locator"]["agent_id"] == call for st in page["items"])
        assert not set(_ids([page])) & set(_ids([main]))


def test_cowork_resolve_names_an_agent_of_the_session(env: Env) -> None:
    case = CW_CASES["cw_inline_subagents"]
    call = next(iter(case["subagents"]))
    assert call in _nodes(_graph_ok(env, case["session"], resolve=call))
