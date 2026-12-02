"""P1-30: Cowork subagents (issue #46 Phase 1).

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §10 (U-l, P1-30),
audit ``PLANS/contracts/46-phase1/audit.md`` §5. A Cowork session has
subagents in two forms:

* inline ``audit.jsonl`` rows whose ``parent_tool_use_id`` is the ``id`` of an
  ``Agent`` or ``Task`` ``tool_use`` in the same file;
* inner Claude Code transcripts under ``local_<id>/.claude/projects/<p>/``,
  whose ``agent-<id>.meta.json`` ``toolUseId`` names the same call.

The subagent rows stop showing inline as the main agent's: they belong to the
agent's own transcript, and the main stream keeps the call and its result.

The API under test (``backend/cowork_subagents.py``, imported inside each
accessor):

* ``discover_cowork_subagents(session_dir)``: the members of the session
  ``local_<id>/``, one per Agent or Task call (inline and inner evidence of one
  call give one member), plus the inner internal runs. ``_members`` hides the
  internal runs unless asked, and reads ``agent_id``, ``tool_use_id``,
  ``is_internal``, and ``internal_kind``.
* ``read_cowork_agent(session_dir, agent_id)``: the agent's own transcript, a
  conversation dict with ``chat_messages`` (as the reader's), or ``None``.
  ``agent_id`` is the graph node's ``id``.
* ``build_cowork_graph(adapter, uuid)``: the contract's ``SubagentGraph`` (or
  its dict) of the Cowork session ``uuid``, from the ``CoworkAdapter``.

Data: the checked-in ``fixtures/cowork_subagents`` set (``cw_inline_subagents``,
``cw_inner_transcripts``), the plain ``fixtures/cowork`` set, and one audit
built here with ``subagents_gen.Audit``. Nothing reads a real Cowork folder.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from backend.long_paths import fs_path
from backend.tests._platform_home import patch_home
from backend.tests.fixtures import subagents_gen as sg

FIXTURES = Path(__file__).parent / "fixtures"
CW_FIXTURE = FIXTURES / "cowork_subagents"
CASES = {c["name"]: c for c in json.loads((CW_FIXTURE / "cases.json").read_text(encoding="utf-8"))}
INLINE, INNER = CASES["cw_inline_subagents"], CASES["cw_inner_transcripts"]
INNER_AGENT, INNER_CALL = next(iter(INNER["inner_agents"].items()))
(INNER_INTERNAL,) = INNER["internal"]
PLAIN_SID = "aaaa1111-2222-3333-4444-555566667777"  # fixtures/cowork, no subagents

#: Each inline subagent's own rows: (prompt, Bash call id, reply text).
INLINE_ROWS = {
    "toolu_01FXCW000001000001": ("Group the notes by topic.", "toolu_01FXCW000001000101", "Three topics (fxcwagent)."),
    "toolu_01FXCW000001000002": ("Date every note.", "toolu_01FXCW000001000102", "All dated (fxcwtask)."),
}
INNER_ROWS = {INNER_CALL: ("Collect this week's links.", "toolu_01FXCW000002000101", "Five links (fxcwinneragent).")}


# ---------------------------------------------------------------------------
# The environment
# ---------------------------------------------------------------------------


@dataclass
class Env:
    data_dir: Path
    cowork_root: Path

    def session_dir(self, case: dict[str, Any]) -> Path:
        # The path comes from cases.json: the fixture folder names may change (#138).
        (audit,) = [f for f in case["files"] if f.endswith(f"local_{case['session']}/audit.jsonl")]
        return self.cowork_root / Path(audit).parent

    def store(self) -> Any:
        from backend import config
        from backend.store import (
            ConversationStore,
            clear_cowork_summary_cache,
            invalidate_detail_dict_cache,
        )

        config.get_settings.cache_clear()
        clear_cowork_summary_cache()
        invalidate_detail_dict_cache()
        return ConversationStore()

    def adapter(self) -> Any:
        from backend.sources.registry import get_adapter

        return get_adapter("CLAUDE_COWORK", self.store())

    def archive_sync(self) -> Any:
        from backend import config
        from backend.archive_sync import SyncContext

        config.get_settings.cache_clear()
        ctx = SyncContext(settings=config.get_settings(), reason="refresh", lock_timeout_s=10)
        return self.adapter().archive_sync(ctx)

    def machine(self) -> Path:
        dirs = sorted(p for p in (self.data_dir / "machines").iterdir() if p.is_dir())
        assert len(dirs) == 1, f"expected one machine folder, got {[d.name for d in dirs]}"
        return dirs[0]


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    from backend import config
    from backend import search_index as si
    from backend import summary_cache as sc
    from backend.cache import clear_cache
    from backend.store import clear_cowork_summary_cache, invalidate_detail_dict_cache

    (patch_home(monkeypatch, tmp_path / "home")).mkdir()
    data_dir = tmp_path / "explorer" / "conversations"
    data_dir.mkdir(parents=True)
    claude_dir = tmp_path / "claude"
    (claude_dir / "projects").mkdir(parents=True)
    app_dir = tmp_path / "desktop"
    cowork_root = app_dir / "local-agent-mode-sessions"
    for deployment in (d for d in CW_FIXTURE.iterdir() if d.is_dir()):
        # fs_path: the copies pass MAX_PATH under the Windows pytest temp folder.
        shutil.copytree(fs_path(deployment), fs_path(cowork_root / deployment.name))
    shutil.copytree(fs_path(FIXTURES / "cowork" / "d_deployment1"), fs_path(cowork_root / "d_deployment1"))
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLAUDE_DIR", str(claude_dir))
    monkeypatch.setenv("CLAUDE_DESKTOP_APP_DIR", str(app_dir))
    index_path = tmp_path / "explorer" / "search-index.sqlite"
    monkeypatch.setattr(si, "default_index_path", lambda: index_path)
    monkeypatch.setattr(sc, "default_index_path", lambda: index_path)

    def reset() -> None:
        si.reset_search_index_for_tests()
        sc.reset_summary_cache_for_tests()
        clear_cache()
        clear_cowork_summary_cache()
        invalidate_detail_dict_cache()
        config.get_settings.cache_clear()

    reset()
    try:
        yield Env(data_dir=data_dir, cowork_root=cowork_root)
    finally:
        reset()


# ---------------------------------------------------------------------------
# Accessors (the assumed API, one place each)
# ---------------------------------------------------------------------------


def _get(obj: Any, key: str) -> Any:
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key)


def _members(session_dir: Path, *, include_internal: bool = False) -> list[Any]:
    from backend.cowork_subagents import discover_cowork_subagents

    return [
        {"agent_id": a.agent_id, "tool_use_id": a.tool_use_id, "is_internal": a.is_internal,
         "internal_kind": a.inner.internal_kind if a.inner else None}
        for a in discover_cowork_subagents(session_dir).agents
        if include_internal or not a.is_internal
    ]


def _agent_conversation(session_dir: Path, agent_id: str) -> dict[str, Any] | None:
    from backend.cowork_subagents import read_cowork_agent

    return read_cowork_agent(session_dir, agent_id)


def _graph(adapter: Any, uuid: str) -> Any:
    from backend.cowork_subagents import build_cowork_graph
    from backend.models import SubagentGraph

    graph = build_cowork_graph(adapter, uuid)
    return SubagentGraph.model_validate(graph.model_dump() if hasattr(graph, "model_dump") else graph)


def _main_messages(session_dir: Path) -> list[dict[str, Any]]:
    from backend.cowork_reader import read_cowork_conversation

    conv = read_cowork_conversation(session_dir)
    assert conv is not None
    return conv["chat_messages"]


def _block_ids(messages: list[dict[str, Any]]) -> set[str]:
    """Every ``tool_use`` id and ``tool_result`` ``tool_use_id`` in the messages."""
    return {
        b.get("id") or b.get("tool_use_id")
        for m in messages for b in m.get("content") or []
        if b.get("type") in ("tool_use", "tool_result")
    }


def _texts(messages: list[dict[str, Any]]) -> list[str]:
    return [m.get("text") or "" for m in messages]


def _message_holding(messages: list[dict[str, Any]], call: str) -> str:
    (uuid,) = [
        m["uuid"] for m in messages
        for b in m.get("content") or [] if b.get("type") == "tool_use" and b.get("id") == call
    ]
    return uuid


# ---------------------------------------------------------------------------
# CW1: membership
# ---------------------------------------------------------------------------


def test_cw1_inline_rows_give_one_member_per_agent_or_task_call(env: Env) -> None:
    members = _members(env.session_dir(INLINE))

    assert sorted(_get(m, "tool_use_id") for m in members) == sorted(INLINE["subagents"])
    assert not any(_get(m, "is_internal") for m in members)


def test_cw1_inline_and_inner_evidence_of_one_call_give_one_member(env: Env) -> None:
    """The call is inline in audit.jsonl and is the inner agent meta's toolUseId: one member."""
    members = _members(env.session_dir(INNER))

    assert [(_get(m, "agent_id"), _get(m, "tool_use_id")) for m in members] == [(INNER_AGENT, INNER_CALL)]


def test_cw1_inner_internal_run_is_tagged_internal(env: Env) -> None:
    members = {_get(m, "agent_id"): m for m in _members(env.session_dir(INNER), include_internal=True)}

    assert set(members) == {INNER_AGENT, INNER_INTERNAL}
    run = members[INNER_INTERNAL]
    assert _get(run, "is_internal") is True
    assert _get(run, "internal_kind") == "compact"
    assert _get(run, "tool_use_id") is None
    assert _get(members[INNER_AGENT], "is_internal") is False


def test_cw1_only_an_exact_agent_or_task_call_makes_a_member(tmp_path: Path) -> None:
    """Progress rows under another tool, a dangling id, and a near-miss id give no member."""
    audit = sg.Audit(sg.cw(0x46F1), sg.CW_T0)
    audit.user("Tidy the folder.")
    audit.assistant({"type": "tool_use", "id": "toolu_01FXCWNEG0000000BASH", "name": "Bash", "input": {"command": "ls"}})
    audit.user([{"type": "text", "text": "progress: listing"}], "toolu_01FXCWNEG0000000BASH")
    audit.result("toolu_01FXCWNEG0000000BASH", "a.txt\n")
    audit.subagent("Agent", "toolu_01FXCWNEG000000AGENT", "Read a.txt.", "It is empty.", "toolu_01FXCWNEG00000ABASH")
    audit.user([{"type": "text", "text": "orphan"}], "toolu_01FXCWNEG00000GONE")
    audit.user([{"type": "text", "text": "near miss"}], "toolu_01FXCWNEG000000AGENTX")
    audit.assistant({"type": "text", "text": "Done."})
    session_dir = tmp_path / f"local_{audit.session}"
    session_dir.mkdir()
    (session_dir / "audit.jsonl").write_bytes(sg.jsonl(audit.rows))

    members = _members(session_dir, include_internal=True)

    assert [_get(m, "tool_use_id") for m in members] == ["toolu_01FXCWNEG000000AGENT"]


def test_cw1_a_session_without_subagents_has_no_members(env: Env) -> None:
    session_dir = env.cowork_root / "d_deployment1" / "o_org1" / f"local_{PLAIN_SID}"

    assert _members(session_dir, include_internal=True) == []


# ---------------------------------------------------------------------------
# CW2: subagent rows leave the main stream
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("case", "rows"), [(INLINE, INLINE_ROWS), (INNER, INNER_ROWS)], ids=["inline", "inner"])
def test_cw2_main_stream_keeps_the_call_and_drops_the_subagent_rows(
    env: Env, case: dict[str, Any], rows: dict[str, tuple[str, str, str]]
) -> None:
    messages = _main_messages(env.session_dir(case))
    ids, texts = _block_ids(messages), _texts(messages)

    for call, (prompt, bash, reply) in rows.items():
        # The main agent's call and its result stay.
        assert call in ids
        assert any(
            b.get("type") == "tool_result" and b.get("tool_use_id") == call
            for m in messages for b in m.get("content") or []
        )
        # The subagent's prompt, its own tool call and result, and its reply leave.
        assert bash not in ids
        assert prompt not in texts
        assert reply not in texts
    # The main agent's own turns stay.
    assert texts[0].startswith(("Sort my notes", "Draft the newsletter"))
    assert texts[-1] in ("Your notes are sorted.", "The draft is ready.")


def test_cw2_each_subagent_row_is_in_its_own_agent_transcript(env: Env) -> None:
    session_dir = env.session_dir(INLINE)
    graph = _graph(env.adapter(), INLINE["session"])
    node_of = {n.tool_use_id: n.id for n in graph.agents}

    for call, (prompt, bash, reply) in INLINE_ROWS.items():
        conv = _agent_conversation(session_dir, node_of[call])
        assert conv is not None
        messages = conv["chat_messages"]
        ids, texts = _block_ids(messages), _texts(messages)
        assert bash in ids
        assert prompt in texts
        assert reply in texts
        # Not the main agent's rows, nor the other subagent's.
        assert "Sort my notes (fxcwroot)." not in texts
        assert call not in ids
        other_bash = {b for c, (_, b, _) in INLINE_ROWS.items() if c != call}
        assert not other_bash & ids


# ---------------------------------------------------------------------------
# CW3: the graph
# ---------------------------------------------------------------------------


def _assert_agent_node(node: Any, session: str, call: str, messages: list[dict[str, Any]], graph: Any) -> None:
    prompt = (INLINE_ROWS | INNER_ROWS)[call][0]
    assert node.kind == "agent"
    assert node.source == "CLAUDE_COWORK"
    assert node.locator.session_uuid == session
    assert node.locator.agent_id == node.id
    assert node.tool_use_id == call
    assert node.link_quality == "exact"
    assert node.caller_kind == "session"
    assert node.caller_id == session
    assert node.agent_type == "general-purpose"
    assert node.description == prompt.rstrip(".")
    assert node.transcript_state == "present"
    assert [(i.tool_use_id, i.kind, i.outcome) for i in node.invocations] == [(call, "spawn", "completed")]
    assert [
        (e.source, e.tool_use_id, e.message_uuid) for e in graph.edges if e.kind == "spawned" and e.target == node.id
    ] == [(session, call, _message_holding(messages, call))]


def test_cw3_graph_of_inline_subagents(env: Env) -> None:
    session = INLINE["session"]
    graph = _graph(env.adapter(), session)
    messages = _main_messages(env.session_dir(INLINE))

    assert graph.session_uuid == session
    assert graph.source == "CLAUDE_COWORK"
    assert sorted(n.tool_use_id for n in graph.agents) == sorted(INLINE["subagents"])
    assert len({n.id for n in graph.agents}) == len(graph.agents)
    for node in graph.agents:
        _assert_agent_node(node, session, node.tool_use_id, messages, graph)
    assert {e.kind for e in graph.edges} == {"spawned"}
    assert len(graph.edges) == len(INLINE["subagents"])
    assert graph.workflows == []
    assert graph.diagnostics == []


def test_cw3_graph_of_inner_transcripts(env: Env) -> None:
    session = INNER["session"]
    graph = _graph(env.adapter(), session)
    nodes = {n.id: n for n in graph.agents}

    assert graph.session_uuid == session
    assert graph.source == "CLAUDE_COWORK"
    assert set(nodes) == {INNER_AGENT, INNER_INTERNAL}
    _assert_agent_node(nodes[INNER_AGENT], session, INNER_CALL, _main_messages(env.session_dir(INNER)), graph)
    run = nodes[INNER_INTERNAL]
    assert run.kind == "internal"
    assert run.internal_kind == "compact"
    assert run.source == "CLAUDE_COWORK"
    assert run.locator.session_uuid == session
    assert run.locator.agent_id == INNER_INTERNAL
    assert run.link_quality == "unresolved"
    assert run.tool_use_id is None
    assert [(e.kind, e.source, e.target) for e in graph.edges] == [("spawned", session, INNER_AGENT)]
    assert graph.diagnostics == []


def test_cw3_graph_of_a_session_without_subagents_is_empty(env: Env) -> None:
    graph = _graph(env.adapter(), PLAIN_SID)

    assert (graph.session_uuid, graph.source) == (PLAIN_SID, "CLAUDE_COWORK")
    assert (graph.agents, graph.workflows, graph.edges) == ([], [], [])


# ---------------------------------------------------------------------------
# CW4: the archive copy
# ---------------------------------------------------------------------------


def test_cw4_archive_copy_keeps_inner_transcripts_and_metas(env: Env) -> None:
    env.archive_sync()

    archive = env.machine() / "cowork"
    for rel in INNER["files"]:
        live = env.cowork_root / rel
        copy = archive / rel
        assert fs_path(copy).is_file(), f"not in the archive: {rel}"
        assert fs_path(copy).read_bytes() == fs_path(live).read_bytes(), rel
    assert any(rel.endswith(".meta.json") for rel in INNER["files"])
    assert any(f"agent-{INNER_INTERNAL}.jsonl" in rel for rel in INNER["files"])


def test_cw4_graph_survives_when_the_live_session_is_gone(env: Env) -> None:
    session = INNER["session"]
    env.archive_sync()
    live = env.session_dir(INNER)
    shutil.rmtree(fs_path(live))
    live.with_suffix(".json").unlink()

    graph = _graph(env.adapter(), session)

    assert {(n.id, n.kind) for n in graph.agents} == {(INNER_AGENT, "agent"), (INNER_INTERNAL, "internal")}
    assert [(e.kind, e.source, e.target, e.tool_use_id) for e in graph.edges] == [
        ("spawned", session, INNER_AGENT, INNER_CALL)
    ]
