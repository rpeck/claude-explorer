"""The coder's own checks of the issue #46 P1-13 routes (graph, steps, agent).

The tester's suite is ``test_46_endpoints.py``; these are small smoke checks
on the checked-in fixture sets (``env`` and ``codex_env`` of
``test_46_enrich``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from backend.long_paths import fs_path
from backend.models import ConversationDetail, StepsPage, SubagentGraph
from backend.tests import test_46_enrich as en
from backend.tests.test_46_enrich import CASES, CW_CASES, Env

env, codex_env = en.env, en.codex_env  # the fixtures

NESTED = CASES["nested"]["session"]
NESTED_CHILD = "a4600060000000002"
WORKFLOW = CASES["workflow"]["session"]
INTERNAL = CASES["internal_only"]["session"]
COMPACT, ASIDE = CASES["internal_only"]["internal"]
GHOST = CASES["ghost"]["session"]
GHOST_AGENT = CASES["ghost"]["ghosts"][0]
CURRENT = CASES["current_tool_use_id"]["session"]
CURRENT_AGENT = "a4600030000000001"
CX_ROOT, CX_CHILD, CX_GRAND = (f"019ac460-0000-7000-8000-0000000046a{i}" for i in range(3))
CW_INLINE = CW_CASES["cw_inline_subagents"]["session"]
CW_AGENT = "toolu_01FXCW000001000001"
UNKNOWN = "00000000-0000-4000-8000-000000000000"


def _graph(env: Env, uuid: str, resolve: str | None = None) -> SubagentGraph:
    q = f"?resolve={resolve}" if resolve else ""
    r = env.client.get(f"/api/conversations/{uuid}/subagents{q}")
    assert r.status_code == 200, r.text
    return SubagentGraph.model_validate(r.json())


def _steps(env: Env, uuid: str, **params: Any) -> StepsPage:
    r = env.client.get(f"/api/conversations/{uuid}/steps", params=params)
    assert r.status_code == 200, r.text
    return StepsPage.model_validate(r.json())


def _agent(env: Env, uuid: str, agent: str) -> dict[str, Any]:
    r = env.client.get(f"/api/conversations/{uuid}/subagents/{agent}")
    assert r.status_code == 200, r.text
    ConversationDetail.model_validate(r.json())
    return r.json()


# --- The graph route ---------------------------------------------------------


def test_the_graph_route_serves_the_session_graph(env: Env) -> None:
    g = _graph(env, NESTED)
    assert g.session_uuid == NESTED and {n.id for n in g.agents} >= {NESTED_CHILD}
    assert {n.id for n in _graph(env, WORKFLOW).agents} == set(CASES["workflow"]["agents"])


def test_resolve_reads_the_callers_of_a_nested_agent(env: Env) -> None:
    child = next(n for n in _graph(env, NESTED, NESTED_CHILD).agents if n.id == NESTED_CHILD)
    assert (child.caller_kind, child.evidence) == ("agent", "complete")
    # The cached answer is the same.
    assert _graph(env, NESTED, NESTED_CHILD) == _graph(env, NESTED, NESTED_CHILD)


@pytest.mark.parametrize("name", [NESTED, "wf_46000007-0a1"])
def test_resolve_accepts_the_root_and_a_workflow_run(env: Env, name: str) -> None:
    _graph(env, NESTED if name == NESTED else WORKFLOW, name)


@pytest.mark.parametrize(("uuid", "resolve", "status"), [
    (NESTED, "a.b", 422),
    (NESTED, "a" * 65, 422),
    (NESTED, "aunknown46000001", 404),
    (NESTED, CURRENT_AGENT, 404),  # an agent of another session
    (UNKNOWN, None, 404),
])
def test_the_graph_route_refuses(env: Env, uuid: str, resolve: str | None, status: int) -> None:
    q = f"?resolve={resolve}" if resolve else ""
    assert env.client.get(f"/api/conversations/{uuid}/subagents{q}").status_code == status


def test_any_codex_thread_gives_its_roots_graph(codex_env: Env) -> None:
    g = _graph(codex_env, CX_GRAND)
    assert g.session_uuid == CX_ROOT and g.source == "CODEX"
    assert {CX_CHILD, CX_GRAND} <= {n.id for n in g.agents}
    assert _graph(codex_env, CX_ROOT, CX_GRAND) == g


def test_the_cowork_graph(env: Env) -> None:
    g = _graph(env, CW_INLINE)
    assert g.source == "CLAUDE_COWORK" and CW_AGENT in {n.id for n in g.agents}


def test_a_desktop_conversation_has_an_empty_graph_and_no_steps(env: Env) -> None:
    uuid = "46d00000-0000-4000-8000-000000000001"
    when = "2026-11-20T10:00:00Z"
    conv = {"uuid": uuid, "name": "Desk", "created_at": when, "updated_at": when, "chat_messages": []}
    (fs_path(env.data_dir) / f"{uuid}.json").write_text(json.dumps(conv), encoding="utf-8")
    g = _graph(env, uuid)
    assert (g.source, g.agents, g.edges) == ("CLAUDE_AI", [], [])
    assert env.client.get(f"/api/conversations/{uuid}/steps").status_code == 404


# --- The steps route ---------------------------------------------------------


def test_the_steps_route_pages_an_agent_and_the_root(env: Env) -> None:
    root = _steps(env, NESTED, **{"from": "end"})
    agent = _steps(env, NESTED, agent_id="a4600060000000001", **{"from": "end"})
    assert root.total_count >= 1 and agent.total_count >= 1
    assert {s.locator.agent_id for s in agent.items} == {"a4600060000000001"}
    assert {s.locator.agent_id for s in root.items} == {None}


def test_the_steps_cache_keys_on_the_agent(env: Env) -> None:
    """C6: alternating requests always give their own locator's page."""
    pages = [_steps(env, NESTED, agent_id=a) for a in ("a4600060000000001", NESTED_CHILD) * 2]
    assert pages[0] == pages[2] and pages[1] == pages[3]
    assert {s.locator.agent_id for s in pages[1].items} <= {NESTED_CHILD}


def test_a_changed_transcript_gives_a_new_page(env: Env) -> None:
    before = _steps(env, CURRENT)
    sf = Path(env.session_file(CURRENT))
    with open(fs_path(sf), "ab") as f:
        f.write(b'{"type":"assistant","uuid":"p113-new","timestamp":"2026-11-21T00:00:00Z","message":'
                b'{"role":"assistant","id":"msg_p113","content":[{"type":"tool_use","id":"toolu_p113",'
                b'"name":"Bash","input":{"command":"echo p113"}}]}}\n')
    assert _steps(env, CURRENT).total_count == before.total_count + 1


@pytest.mark.parametrize(("params", "status"), [
    ({"cursor": "nonsense"}, 400),
    ({"cursor": "after:x"}, 400),
    ({"agent_id": "a.b"}, 422),
    ({"agent_id": "aunknown46000001"}, 404),
    ({"agent_id": CURRENT_AGENT}, 404),  # another session's agent
    ({"from": "start"}, 422),
])
def test_the_steps_route_refuses(env: Env, params: dict[str, str], status: int) -> None:
    assert env.client.get(f"/api/conversations/{NESTED}/steps", params=params).status_code == status


def test_ghost_and_internal_run_steps(env: Env) -> None:
    ghost = _steps(env, GHOST, agent_id=GHOST_AGENT)
    assert "ghost_agent" in {d.code for d in ghost.diagnostics}
    _steps(env, INTERNAL, agent_id=COMPACT)


def test_codex_and_cowork_steps(codex_env: Env) -> None:
    _steps(codex_env, CX_ROOT)
    assert codex_env.client.get(f"/api/conversations/{CX_ROOT}/steps",
                                params={"agent_id": "a4600060000000001"}).status_code == 404
    _steps(codex_env, CW_INLINE, agent_id=CW_AGENT)


# --- The agent route ---------------------------------------------------------


@pytest.mark.parametrize(("run", "title", "kind"), [(COMPACT, "Compaction", "compact"),
                                                    (ASIDE, "Side question", "aside_question")])
def test_an_internal_run_opens(env: Env, run: str, title: str, kind: str) -> None:
    body = _agent(env, INTERNAL, run)
    assert (body["is_internal"], body["internal_kind"], body["name"]) == (True, kind, title)
    assert body["transcript_state"] == "present" and body["agent_id"] == run
    assert env.client.get(f"/api/conversations/{INTERNAL}/export/markdown?agent_id={run}").status_code == 200


def test_a_ghost_opens_with_no_messages(env: Env) -> None:
    body = _agent(env, GHOST, GHOST_AGENT)
    assert (body["transcript_state"], body["messages"], body["uuid"]) == ("missing", [], GHOST)
    assert body["invocations"], "the ghost's invocation comes from the parent's call"


def test_an_agent_carries_its_invocations(env: Env) -> None:
    body = _agent(env, CURRENT, CURRENT_AGENT)
    assert body["transcript_state"] == "present" and body["invocations"]
    assert "is_internal" not in body


def test_the_session_detail_is_unchanged(env: Env) -> None:
    body = env.client.get(f"/api/conversations/{CURRENT}").json()
    assert not {"transcript_state", "is_internal", "invocations"} & body.keys()
