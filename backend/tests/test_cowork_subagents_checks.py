"""Coder's checks for P1-30 (Cowork subagents). The tester's CW1-CW4 live elsewhere."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from backend import long_paths
from backend.cowork_reader import iter_cowork_session_dirs, read_cowork_conversation
from backend.cowork_subagents import (
    graph_of_session_dir,
    inner_transcript_files,
    read_cowork_agent,
)
from backend.long_paths import fs_path
from backend.tests import test_cc_archive_copy as _a1

#: The archive-copy environment of the A1 tests (temporary home, data dir, roots).
env = _a1.env

FIXTURES = Path(__file__).parent / "fixtures" / "cowork_subagents"
INLINE = "46c0e000-0000-4000-8000-000000000001"
INNER = "46c0e000-0000-4000-8000-000000000002"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    shutil.copytree(fs_path(FIXTURES), fs_path(tmp_path / "cowork"))
    return tmp_path / "cowork"


def _session(root: Path, uuid: str) -> Path:
    return next(d for d in iter_cowork_session_dirs(root) if d.name.endswith(uuid))


def _texts(conv: dict) -> str:
    return "\n".join(str(m.get("content")) + (m.get("text") or "") for m in conv["chat_messages"])


def test_agent_rows_leave_the_main_stream_and_form_the_agent_transcript(root: Path) -> None:
    d = _session(root, INLINE)
    main = _texts(read_cowork_conversation(d))
    assert "toolu_01FXCW000001000001" in main  # the call and its result stay
    assert "fxcwagent" in main  # only through the call's result
    assert "Group the notes by topic." not in [m.get("text") for m in read_cowork_conversation(d)["chat_messages"]]
    assert "toolu_01FXCW000001000101" not in main  # the agent's own Bash call left
    from backend.store import ConversationStore

    # P1-28a (the user's decision of 2026-12-02): each agent is its own index entry.
    loaded = ConversationStore._load_cowork_for_index(d / "audit.jsonl")
    assert "toolu_01FXCW000001000101" not in _texts(loaded)
    extra = {e["agent_id"]: _texts(e) for e in loaded["extra_index_entries"]}
    assert "toolu_01FXCW000001000101" in extra["toolu_01FXCW000001000001"]
    assert "fxcwtask" in extra["toolu_01FXCW000001000002"]
    agent = read_cowork_agent(d, "toolu_01FXCW000001000001")
    assert agent["uuid"] == INLINE and agent["agent_id"] == "toolu_01FXCW000001000001"
    assert agent["source"] == "CLAUDE_COWORK" and agent["name"] == "Group the notes by topic"
    assert "toolu_01FXCW000001000101" in _texts(agent) and "fxcwtask" not in _texts(agent)
    assert read_cowork_agent(d, "toolu_nope") is None


def test_graph_links_inline_and_inner_agents_exactly(root: Path) -> None:
    g = graph_of_session_dir(_session(root, INLINE), INLINE)
    assert {(n.id, n.tool_use_id, n.link_quality) for n in g.agents} == {
        ("toolu_01FXCW000001000001", "toolu_01FXCW000001000001", "exact"),
        ("toolu_01FXCW000001000002", "toolu_01FXCW000001000002", "exact"),
    }
    assert {(e.source, e.target) for e in g.edges} == {(INLINE, n.id) for n in g.agents}

    g = graph_of_session_dir(_session(root, INNER), INNER)
    by_id = {n.id: n for n in g.agents}
    assert set(by_id) == {"a460c020000000001", "acompact-46c0e00000000002"}  # one node per call
    assert by_id["a460c020000000001"].tool_use_id == "toolu_01FXCW000002000001"
    assert by_id["a460c020000000001"].invocations[0].usage.total_tokens == 1500
    assert by_id["acompact-46c0e00000000002"].kind == "internal"
    assert [e.target for e in g.edges] == ["a460c020000000001"]


def test_nested_call_and_self_link(tmp_path: Path) -> None:
    import json

    from backend.cowork_subagents import split_subagent_rows

    def call(cid: str, parent: str | None) -> dict:
        return {"type": "assistant", "uuid": cid, "parent_tool_use_id": parent,
                "message": {"id": cid, "content": [{"type": "tool_use", "id": cid, "name": "Task"}]}}

    entries = [{"type": "user", "uuid": "u0", "message": {"content": "go"}},
               call("t1", None), call("t2", "t1"), call("t3", "t3")]
    main, rows = split_subagent_rows(entries)
    assert [e["uuid"] for e in main] == ["u0", "t1"]
    assert {k: [e["uuid"] for e in v] for k, v in rows.items()} == {"t1": ["t2"], "t3": ["t3"]}

    d = tmp_path / "local_x"
    d.mkdir()
    (d / "audit.jsonl").write_text("".join(json.dumps(e) + "\n" for e in entries))
    g = graph_of_session_dir(d, "x")
    assert {(n.id, n.caller_kind, n.caller_id) for n in g.agents} == {
        ("t1", "session", "x"), ("t2", "agent", "t1"), ("t3", "agent", "t3")}
    assert {(e.source, e.target) for e in g.edges} == {("x", "t1"), ("t1", "t2")}
    assert [(x.code, x.node_id) for x in g.diagnostics] == [("invalid_topology", "t3")]


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_inner_project_outside_the_session_is_not_read(root: Path, tmp_path: Path) -> None:
    d = _session(root, INNER)
    projects = d / ".claude" / "projects"
    (project,) = list(projects.iterdir())
    outside = tmp_path / "outside"
    shutil.move(str(project), outside)
    project.symlink_to(outside, target_is_directory=True)
    assert inner_transcript_files(d) == []
    assert [n.id for n in graph_of_session_dir(d, INNER).agents] == ["toolu_01FXCW000002000001"]


def test_archive_copy_keeps_inner_transcripts_and_metas(env) -> None:
    shutil.copytree(fs_path(FIXTURES), fs_path(env.cowork_root), dirs_exist_ok=True)
    d = _session(env.cowork_root, INNER)
    live = [p for p in long_paths.glob(d, "**/*") if fs_path(p).is_file()]
    assert len(live) == 5  # audit, inner session, two agents, one meta
    env.adapter_sync("CLAUDE_COWORK")
    for p in live:
        assert fs_path(env.archived(p)).read_bytes() == fs_path(p).read_bytes(), p.name

    # The live copy goes; the agent detail still reads from the archive copy.
    shutil.rmtree(fs_path(d))
    d.with_suffix(".json").unlink()
    detail = env.store().get_agent_conversation(INNER, "a460c020000000001")
    assert detail is not None and detail.uuid == INNER and detail.source == "CLAUDE_COWORK"
    assert env.store().get_agent_conversation(INNER, "acompact-46c0e00000000002") is not None
