"""The coder's own checks of P1-12 enrichment (issue #46); the tester's suite is test_46_enrich.py.

Synthetic fixtures only (``fixtures/subagents``, ``codex_subagents``, ``cowork_subagents``).
"""

from __future__ import annotations

import copy
import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import orjson
import pytest
from fastapi.testclient import TestClient

from backend.long_paths import fs_path
from backend.tests._platform_home import patch_home
from backend.tests.fixtures import subagents_gen as gen

CASES = {c["name"]: c for c in json.loads((gen.CHECKED_IN["claude"] / "cases.json").read_text())}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TestClient, Path]]:
    from backend import config
    from backend import search_index as si
    from backend import summary_cache as sc
    from backend.cache import get_conversation_cache
    from backend.main import app
    from backend.sources.codex import clear_codex_caches
    from backend.store import invalidate_detail_dict_cache

    home = patch_home(monkeypatch, tmp_path / "home")
    claude = tmp_path / "claude"
    shutil.copytree(fs_path(gen.CHECKED_IN["claude"]), fs_path(claude))
    codex = home / ".codex"
    shutil.copytree(fs_path(gen.CHECKED_IN["codex"] / "sessions"), fs_path(codex / "sessions"))
    app_dir = tmp_path / "desktop"
    shutil.copytree(fs_path(gen.CHECKED_IN["cowork"]), fs_path(app_dir / "local-agent-mode-sessions"))
    data_dir = tmp_path / "explorer" / "conversations"
    data_dir.mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLAUDE_DIR", str(claude))
    monkeypatch.setenv("CODEX_HOME", str(codex))
    monkeypatch.setenv("CLAUDE_DESKTOP_APP_DIR", str(app_dir))
    index = tmp_path / "explorer" / "search-index.sqlite"
    monkeypatch.setattr(si, "default_index_path", lambda: index)
    monkeypatch.setattr(sc, "default_index_path", lambda: index)

    def reset() -> None:
        si.reset_search_index_for_tests()
        sc.reset_summary_cache_for_tests()
        get_conversation_cache().clear()
        clear_codex_caches()
        invalidate_detail_dict_cache()
        config.get_settings.cache_clear()

    reset()
    try:
        yield TestClient(app), claude
    finally:
        reset()


def _detail(client: TestClient, uuid: str) -> dict[str, Any]:
    r = client.get(f"/api/conversations/{uuid}")
    assert r.status_code == 200, r.text
    return r.json()


def _blocks(detail: dict[str, Any], name: str) -> list[dict[str, Any]]:
    return [b for m in detail["messages"] for b in m["content"] if b.get("type") == "tool_use" and b.get("name") == name]


def test_linked_call_gets_its_target_and_the_report(client: tuple[TestClient, Path]) -> None:
    c = CASES["current_tool_use_id"]
    [block] = _blocks(_detail(client[0], c["session"]), "Agent")
    ref = block["subagent_ref"]
    assert ref["agent_id"] == next(iter(c["agents"]))
    assert ref["invocation"]["tool_use_id"] == block["id"]
    assert ref["invocation"]["outcome"] == "completed"
    assert ref["result"]
    assert "is_fork" not in ref and "transcript_state" not in ref


def test_old_shapes_keep_their_facts_and_a_notification_is_parsed(client: tuple[TestClient, Path]) -> None:
    c = CASES["old_shapes"]
    detail = _detail(client[0], c["session"])
    calls = _blocks(detail, "Agent") + _blocks(detail, "Task")
    assert calls and all("subagent_ref" in b for b in calls)
    assert all(b["subagent_ref"]["invocation"]["outcome"] for b in calls)
    notes = [m for m in detail["messages"] if m.get("task_notification")]
    assert len(notes) == 1 and notes[0]["notice_kind"] == "task-notification"
    note = notes[0]["task_notification"]
    [async_call] = [b for b in calls if b["id"] == note["tool_use_id"]]
    assert async_call["subagent_ref"]["invocation"]["outcome"] == note["status"]
    assert async_call["subagent_ref"]["result"] == note["result"]
    # Other tools never get a ref.
    assert not [b for m in detail["messages"] for b in m["content"]
                if b.get("subagent_ref") and b.get("name") not in ("Agent", "Task", "Workflow", "SendMessage")]


def test_message_id_is_the_raw_id(client: tuple[TestClient, Path]) -> None:
    c = CASES["current_tool_use_id"]
    session = client[1] / "projects" / c["project"] / f"{c['session']}.jsonl"
    raw = {r["uuid"]: r["message"].get("id") for line in session.read_bytes().splitlines() if line.strip()
           for r in [orjson.loads(line)] if r.get("type") in ("user", "assistant")}
    for m in _detail(client[0], c["session"])["messages"]:
        assert m.get("message_id") == raw.get(m["uuid"])
    assert any(m.get("message_id") for m in _detail(client[0], c["session"])["messages"])


def test_ghost_and_send_message_and_workflow(client: tuple[TestClient, Path]) -> None:
    ghost = CASES["ghost"]
    refs = [b["subagent_ref"] for b in _blocks(_detail(client[0], ghost["session"]), "Agent")]
    assert any(r.get("transcript_state") == "missing" and r["agent_id"] in ghost["ghosts"] for r in refs)
    sends = _blocks(_detail(client[0], CASES["send_message"]["session"]), "SendMessage")
    assert sends and all(b["subagent_ref"]["invocation"]["kind"] == "message" for b in sends)
    [wf] = _blocks(_detail(client[0], CASES["workflow"]["session"]), "Workflow")
    assert wf["subagent_ref"]["run_id"]


def test_the_shared_dict_cache_is_not_changed(client: tuple[TestClient, Path]) -> None:
    from backend import store

    uuid = CASES["old_shapes"]["session"]
    _detail(client[0], uuid)
    [(base_key, (_, base))] = [(k, v) for k, v in store._DETAIL_DICT_CACHE.items() if k[0] == uuid]
    before = copy.deepcopy(base)
    _detail(client[0], uuid)
    assert store._DETAIL_DICT_CACHE[base_key][1] is base and base == before
    blob = json.dumps(base)
    assert "subagent_ref" not in blob and "task_notification" not in blob


def test_a_meta_only_change_updates_the_ref(client: tuple[TestClient, Path]) -> None:
    c = CASES["current_prompt_match"]
    uuid = c["session"]
    [block] = _blocks(_detail(client[0], uuid), "Agent")
    assert block["subagent_ref"]["agent_id"]  # a prompt match
    agent = block["subagent_ref"]["agent_id"]
    meta = next((client[1] / "projects" / c["project"]).rglob(f"agent-{agent}.jsonl")).with_suffix(".meta.json")
    meta.write_text(json.dumps({"agentType": "general-purpose", "toolUseId": "toolu_does_not_exist"}))
    [block] = _blocks(_detail(client[0], uuid), "Agent")
    assert block["subagent_ref"].get("agent_id") is None  # dangling exact evidence beats the prompt match


def test_nested_agent_route_gets_refs(client: tuple[TestClient, Path]) -> None:
    c = CASES["nested"]
    uuid = c["session"]
    callers = {b["subagent_ref"]["agent_id"] for b in _blocks(_detail(client[0], uuid), "Agent")}
    caller = next(a for a in callers if a)
    r = client[0].get(f"/api/conversations/{uuid}/subagents/{caller}")
    assert r.status_code == 200
    inner = [b for b in _blocks(r.json(), "Agent")]
    assert inner and all(b["subagent_ref"]["agent_id"] for b in inner)


def test_codex_spawn_agent_refs(client: tuple[TestClient, Path]) -> None:
    from backend import config
    from backend.archive_sync import SyncContext
    from backend.sources.registry import get_adapter
    from backend.store import ConversationStore

    config.get_settings.cache_clear()
    s = config.get_settings()
    get_adapter("CODEX", ConversationStore(data_dir=s.data_dir, claude_dir=client[1])).archive_sync(
        SyncContext(settings=s, reason="cli", lock_timeout_s=10))
    refs = {b["subagent_ref"]["conversation_uuid"]: b["subagent_ref"]
            for b in _blocks(_detail(client[0], gen.CX_ROOT), "spawn_agent") if "subagent_ref" in b}
    assert gen.CX_CHILD in refs
    assert refs[gen.CX_FORK_AND_SPAWN]["invocation"]["outcome"] == "launched"  # stored running


def test_cowork_agent_and_task_refs(client: tuple[TestClient, Path]) -> None:
    detail = _detail(client[0], gen.cw(1))
    calls = _blocks(detail, "Agent") + _blocks(detail, "Task")
    assert len(calls) == 2
    for b in calls:
        assert b["subagent_ref"]["agent_id"] == b["id"]
        assert b["subagent_ref"]["result"]
