"""The coder's own checks of issue #46 P1-31: the subagent views read archive copies.

The tester's suite is ``test_46_archive_graph.py``. Every case copies the live
files into the archive, then takes files out of the live tree, one by one.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from backend.long_paths import fs_path
from backend.tests import test_46_archive_fix as fix
from backend.tests import test_cc_archive_copy as cc
from backend.tests.fixtures import subagents_gen as gen
from backend.tests.test_cc_archive_copy import Env

env = cc.env

S, RUN, WF, COMPACT = fix.LIVE_SESSION, fix.RUN, fix.WF_AGENT, fix.COMPACT
MACHINE = ("machine_id", "machine_ids", "machine_label", "machine_labels")
CURRENT = "a4600640000000001"
CW = "46c0e000-0000-4000-8000-000000000002"
CW_AGENT, CW_COMPACT = "a460c020000000001", "acompact-46c0e00000000002"
COWORK = Path(__file__).parent / "fixtures" / "cowork_subagents" / "d_f"


@pytest.fixture
def live(env: Env) -> Env:
    gen.write(env.claude_dir.parent, big=False, symlinks=False)
    with open(fs_path(_sub(env.claude_dir) / "workflows" / RUN / "journal.jsonl"), "ab") as f:
        f.write(b'{"type":"started","agentId":"%s","label":"fxjournallabel"}\n' % WF.encode())
    env.adapter_sync("CLAUDE_CODE")
    return env


def _sub(root: Path) -> Path:
    return root / "projects" / "-home-fixture-live" / S / "subagents"


def _inside(path: Path, root: Path) -> bool:
    """``path`` is under ``root``; on Windows only one of them can have the long-path prefix."""
    a, b = (os.path.normcase(os.path.realpath(p).removeprefix("\\\\?\\")) for p in (path, root))
    return Path(a).is_relative_to(b)


def _lose(folder: Path, pattern: str = "*") -> None:
    files = [p for p in fs_path(folder).rglob(pattern) if p.is_file()]
    assert files
    for p in files:
        p.unlink()


def _views(store: Any) -> dict[str, Any]:
    """Every view of the session's agents, without the file times and paths."""
    graph = store.subagent_graph(S).model_dump(mode="json")
    ids = [n["id"] for n in graph["agents"]]
    for n in graph["agents"]:
        n.pop("last_write_at", None)
    detail = store.get_conversation_dict(S)
    agents = {i: store.get_agent_conversation_dict(S, i, internal=True) for i in ids}
    return {
        "graph": graph,
        "found": detail["subagents_found"], "messages": detail["messages"],
        "agents": {i: {k: v for k, v in a.items() if k not in ("file_path", "state", *MACHINE)} for i, a in agents.items()},
        "steps": {i: store.steps_page(S, i).model_dump(mode="json") for i in (None, *ids)},
        "resolve": {i: [n.id for n in store.subagent_graph(S, i).agents] for i in ids},
    }


@pytest.mark.parametrize("lost", ["*", "agent-a4600640000000001.jsonl", "workflows/**/*", "journal.jsonl",
                                  "*.meta.json", "agent-acompact-*"],
                         ids=["all", "one", "workflow", "journal", "metas", "internal"])
def test_a_live_session_shows_what_only_its_archive_copy_keeps(live: Env, lost: str) -> None:
    before = _views(live.store())
    assert len(before["graph"]["agents"]) == 5 and "fxjournallabel" in str(before["graph"])
    _lose(_sub(live.claude_dir), lost)
    after = _views(live.store())
    assert after == before


def test_a_missing_folder_is_not_a_ghost_and_a_live_file_wins(live: Env) -> None:
    from backend.cc_subagents import discover_agents

    store = live.store()
    session, *copies = store._claude_code_session_paths(S)
    assert session.is_relative_to(live.claude_dir) and [c.is_relative_to(live.data_dir) for c in copies] == [True]
    assert all(_inside(a.path, live.claude_dir)
               for a in discover_agents(session, *copies, include_internal=True))
    newer = _sub(live.claude_dir) / f"agent-{CURRENT}.jsonl"
    with open(fs_path(newer), "ab") as f:
        f.write(b'{"type":"user","uuid":"u-new","timestamp":"2026-12-01T00:00:00Z",'
                b'"message":{"role":"user","content":"fxnewerword"}}\n')
    assert "fxnewerword" in str(store.get_agent_conversation_dict(S, CURRENT))


def test_the_caches_see_a_lost_live_file_and_a_new_copy(env: Env) -> None:
    gen.write(env.claude_dir.parent, big=False, symlinks=False)
    store = env.store()

    def ids() -> set[str]:
        store.steps_page(S)
        store.get_conversation_dict(S)
        return {n.id for n in store.subagent_graph(S).agents if n.kind != "ghost"}

    assert len(ids()) == 5
    _lose(_sub(env.claude_dir), f"agent-{COMPACT}.jsonl")
    assert COMPACT not in ids()
    env.adapter_sync("CLAUDE_CODE")
    _lose(_sub(env.claude_dir), f"agent-{CURRENT}.jsonl")
    assert CURRENT in ids()
    copy = _sub(env.machine() / "claude-code")
    shutil.copyfile(fs_path(copy / f"agent-{CURRENT}.jsonl"), fs_path(copy / "agent-acopied01.jsonl"))
    assert "acopied01" in ids()


def test_a_full_copy_adds_nothing_and_a_folder_without_the_session_file_is_no_copy(env: Env) -> None:
    gen.write(env.claude_dir.parent, big=False, symlinks=False)
    sub = _sub(env.claude_dir)
    fs_path(sub.parents[1] / "agent-anoowner1.jsonl").write_bytes(b'{"type":"user"}\n')
    fs_path(sub / f"agent-{CURRENT}.meta.json").write_bytes(b"{broken")
    before = _views(env.store())
    assert len(before["graph"]["diagnostics"]) >= 2
    env.adapter_sync("CLAUDE_CODE")
    assert _views(env.store()) == before
    fs_path(_sub(env.machine() / "claude-code").parents[1] / f"{S}.jsonl").unlink()
    _lose(sub, f"agent-{COMPACT}.jsonl")
    assert COMPACT not in {n["id"] for n in _views(env.store())["graph"]["agents"]}


def test_the_search_entry_keeps_the_title_of_an_archived_meta(live: Env) -> None:
    from backend.sources.registry import get_adapter

    path = _sub(live.claude_dir) / "workflows" / RUN / f"agent-{WF}.jsonl"
    before = get_adapter("CLAUDE_CODE", live.store()).load_for_index(path)
    assert before["agent_description"]
    _lose(_sub(live.claude_dir), "*.meta.json")
    assert get_adapter("CLAUDE_CODE", live.store()).load_for_index(path) == before
    assert {c["agent_id"]: c["name"] for c in live.store().get_agent_conversations_raw("CLAUDE_CODE")}[WF] \
        == before["name"]


@pytest.mark.parametrize("source", ["CLAUDE_CODE", "CLAUDE_COWORK"])
def test_the_views_and_the_detail_show_the_same_one_of_two_copies(env: Env, source: str) -> None:
    """No live file, and two other machines: the longer copy shows (``pick_copies``)."""
    ids = ["00000000-0000-4000-8000-00000000000a", "00000000-0000-4000-8000-00000000000b"]
    if source == "CLAUDE_CODE":
        gen.write(env.claude_dir.parent, big=False, symlinks=False)
        rel, uuid = Path("claude-code/projects/-home-fixture-live"), S
        src, log = _sub(env.claude_dir).parents[1], f"{S}.jsonl"
    else:
        rel, uuid = Path("cowork/d_f/o_f"), CW
        src, log = COWORK / "o_f", f"local_{CW}/audit.jsonl"
    for m in ids:
        shutil.copytree(fs_path(src), fs_path(env.machines / m / rel))
    short = fs_path(env.machines / ids[0] / rel / log)
    short.write_bytes(short.read_bytes().splitlines(keepends=True)[0])
    if source == "CLAUDE_CODE":
        shutil.move(fs_path(env.claude_dir / "projects"), fs_path(env.claude_dir / "away"))
    store = env.store()
    detail = store.get_conversation_dict(uuid)
    assert ids[1] in detail["file_path"]
    assert store.get_conversation_dict(uuid)["machine_labels"] == ["Machine 00000000"] * 2
    if source == "CLAUDE_COWORK":  # looking for the other copies must not forget who holds one
        assert store.get_agent_conversation_dict(uuid, CW_AGENT, internal=True)["machine_labels"] == ["Machine 00000000"] * 2
    assert store.steps_page(uuid).total_count > 0
    assert all(n.link_quality == "exact" for n in store.subagent_graph(uuid).agents if n.kind != "internal")


def test_the_peer_graph_has_the_agents_of_the_copies(live: Env) -> None:
    def agents() -> set[str]:
        g = live.store().peer_graph(S, 1, True)
        return {s.agent_id for s in g.sessions if s.agent_id}

    before = agents()
    assert before >= {CURRENT, WF}
    _lose(_sub(live.claude_dir))
    assert agents() == before


def test_a_cowork_session_shows_the_inner_agents_that_only_its_copy_keeps(env: Env) -> None:
    from backend.sources.registry import get_adapter

    shutil.copytree(fs_path(COWORK), fs_path(env.cowork_root / "d_f"))
    env.adapter_sync("CLAUDE_COWORK")

    def views() -> dict[str, Any]:
        store = env.store()
        graph = store.subagent_graph(CW).model_dump(mode="json")
        agent = store.get_agent_conversation_dict(CW, CW_AGENT, internal=True)
        return {
            "graph": graph, "steps": store.steps_page(CW, CW_AGENT).model_dump(mode="json"),
            "agent": {k: v for k, v in (agent or {}).items() if k != "state"},
            "internal": store.get_agent_conversation(CW, CW_COMPACT, internal=True).internal_kind,
            "detail": store.get_conversation_dict(CW)["messages"],
            # An inline agent keeps its inner id in the index: a search hit must open.
            "entries": [e["agent_id"] for p in store._discover_cowork() if CW in str(p) and p.name == "audit.jsonl"
                        for e in get_adapter("CLAUDE_COWORK", store).load_for_index(p)["extra_index_entries"]],
            "indexed": sorted(p.name for p in store._discover_cowork()),
            "linear": sorted(c["agent_id"] for c in store.get_agent_conversations_raw("CLAUDE_COWORK")),
        }

    before = views()
    assert before["entries"] == [CW_AGENT]
    assert before["indexed"].count(f"agent-{CW_AGENT}.jsonl") == 1
    _lose(env.cowork_root / "d_f" / "o_f" / f"local_{CW}" / ".claude" / "projects", "agent-*")
    after = views()
    assert after == before
    path = next(p for p in env.store()._discover_cowork() if p.name == f"agent-{CW_AGENT}.jsonl")
    assert path.is_relative_to(env.data_dir)


def test_a_live_cowork_folder_without_its_audit_file_does_not_hide_the_archive_copy(env: Env) -> None:
    shutil.copytree(fs_path(COWORK), fs_path(env.cowork_root / "d_f"))
    env.adapter_sync("CLAUDE_COWORK")
    _lose(env.cowork_root / "d_f" / "o_f" / f"local_{CW}", "audit.jsonl")
    store = env.store()
    assert CW in {c.uuid for c in store.list_conversations()}
    assert store.get_conversation_dict(CW)["messages"]
    assert [p for p in store._discover_cowork() if CW in str(p) and p.name == "audit.jsonl"]


def test_no_file_of_another_session_is_read_from_the_archive(live: Env) -> None:
    """The archive repeats the live legacy files of other sessions: none of them is read again."""
    from backend import cc_subagents

    sub = _sub(live.claude_dir)
    other = b'{"type":"user","sessionId":"46000000-0000-4000-8000-0000000000ff","message":{"content":"x"}}\n'
    name = "agent-aforeign1.jsonl"
    for project in (sub.parents[1], _sub(live.machine() / "claude-code").parents[1]):
        fs_path(project / name).write_bytes(other)
    seen: list[Path] = []
    real = cc_subagents._first_session_id
    with pytest.MonkeyPatch.context() as m:
        m.setattr(cc_subagents, "_first_session_id", lambda p: (seen.append(p), real(p))[1])
        cc_subagents.discover_session_files(*live.store()._claude_code_session_paths(S))
    assert [_inside(p, live.claude_dir) for p in seen if p.name == name] == [True]
