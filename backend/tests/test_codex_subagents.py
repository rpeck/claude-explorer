"""Issue #46 P1-09: the Codex parent kinds, the list-row counts, and the graph.

Coder checks. The tester's suite is ``test_46_codex_graph.py``. Data: the
synthetic tree under ``fixtures/codex_subagents/`` (P1-03), copied as a Codex
home; nothing reads a real ``~/.codex``.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from backend.codex.subagents import spawn_outcome, subagent_parent
from backend.tests._platform_home import patch_home

FIXTURE = Path(__file__).parent / "fixtures" / "codex_subagents"
P = "019ac460-0000-7000-8000-0000000046a"
ROOT, CHILD, GRAND, FORK, FORK2, BOTH, OLD, REVIEW, COMPACT, NOSPAWN = (f"{P}{i}" for i in range(10))
ME, PARENT = "t-me", "t-parent"


@pytest.mark.parametrize(
    ("meta", "expected"),
    [
        ({"source": {"subagent": {"thread_spawn": {"parent_thread_id": PARENT}}}}, (PARENT, "subagent")),
        # §10: spawn evidence wins over forked_from_id.
        ({"forked_from_id": "t-x", "source": {"subagent": {"thread_spawn": {"parent_thread_id": PARENT}}}},
         (PARENT, "subagent")),
        ({"forked_from_id": PARENT, "source": "cli"}, (PARENT, "fork")),
        ({"thread_source": "subagent", "parent_thread_id": PARENT, "source": "cli"}, (PARENT, "subagent")),
        # A /review thread: thread_source subagent, but its kind is review (U-k).
        ({"thread_source": "subagent", "parent_thread_id": PARENT, "session_id": "t-root",
          "source": {"subagent": "review"}}, (PARENT, "review")),
        ({"thread_source": "guardian_review", "session_id": "t-root",
          "source": {"subagent": {"other": "guardian"}}}, ("t-root", "guardian_review")),
        ({"source": {"internal": "memory_consolidation"}, "parent_thread_id": PARENT},
         (PARENT, "memory_consolidation")),
        ({"source": {"subagent": "compact"}, "session_id": ME}, (None, "compact")),
        ({"source": "cli", "session_id": ME}, (None, None)),
        ({"source": {"subagent": {"thread_spawn": {"parent_thread_id": ME}}}}, (None, "subagent")),
    ],
)
def test_subagent_parent(meta: dict[str, Any], expected: tuple[str | None, str | None]) -> None:
    assert subagent_parent({"id": ME, **meta}) == expected


def test_spawn_outcome() -> None:
    assert [spawn_outcome(s) for s in ("running", "completed", None)] == ["launched", "completed", "unknown"]


@pytest.fixture
def adapter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    from backend import config
    from backend.archive_sync import SyncContext
    from backend.sources.codex import clear_codex_caches
    from backend.sources.registry import get_adapter
    from backend.store import ConversationStore

    home = patch_home(monkeypatch, tmp_path / "home")
    codex = home / ".codex"
    shutil.copytree(FIXTURE / "sessions", codex / "sessions")
    data_dir = tmp_path / "explorer" / "conversations"
    data_dir.mkdir(parents=True)
    (tmp_path / "claude").mkdir()
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLAUDE_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(codex))
    config.get_settings.cache_clear()
    clear_codex_caches()
    a = get_adapter("CODEX", ConversationStore(data_dir=data_dir, claude_dir=tmp_path / "claude"))
    a.archive_sync(SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=10))
    try:
        yield a
    finally:
        clear_codex_caches()
        config.get_settings.cache_clear()


def test_list_counts_come_from_rows_only(adapter: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.sources import codex as codex_source

    adapter.list_rows(full_content=False, include_phantom=False)  # warm
    monkeypatch.setattr(codex_source, "read_rollout", lambda *a, **k: pytest.fail("opened a rollout"))
    rows = {r["uuid"]: r for r in adapter.list_rows(full_content=False, include_phantom=False)}
    counts = {u: (r["subagent_count"], r["internal_run_count"]) for u, r in rows.items()}
    # Descendants: CHILD, GRAND, BOTH, OLD, NOSPAWN. Never the forks; the review and
    # compact threads of the fixture name no other parent.
    assert counts[ROOT] == (5, 0)
    assert counts[CHILD] == (1, 0)
    assert counts[FORK] == (0, 0)
    # #79 stays: the fork is still a child by parent_uuid.
    assert rows[FORK]["parent_uuid"] == ROOT


def test_graph(adapter: Any) -> None:
    from backend.codex.subagents import build_codex_graph

    graph = build_codex_graph(adapter, GRAND)  # any thread of the tree gives the root's graph
    assert graph is not None and graph.session_uuid == ROOT and graph.source == "CODEX"
    nodes = {n.id: n for n in graph.agents if n.kind != "fork"}  # P1-27 adds the root's fork
    assert set(nodes) == {CHILD, GRAND, BOTH, OLD, NOSPAWN}
    assert all(n.locator.agent_id is None and n.locator.session_uuid == n.id for n in nodes.values())
    assert nodes[CHILD].link_quality == "exact" and nodes[CHILD].caller_kind == "session"
    assert nodes[CHILD].tool_use_id == "item-a0-spawn1"
    assert nodes[CHILD].invocations[0].outcome == "completed"
    # The grandchild's caller is the child.
    assert (nodes[GRAND].caller_id, nodes[GRAND].caller_kind, nodes[GRAND].tool_use_id) == (CHILD, "agent", "item-a1-spawn1")
    assert nodes[BOTH].invocations[0].outcome == "launched"  # stored "running"
    assert nodes[NOSPAWN].link_quality == "unresolved" and nodes[NOSPAWN].tool_use_id is None
    edges = {(e.source, e.target, e.tool_use_id) for e in graph.edges if e.kind == "spawned"}
    assert (CHILD, GRAND, "item-a1-spawn1") in edges and (ROOT, NOSPAWN, None) in edges
    assert {e.kind for e in graph.edges} == {"spawned", "forked"}
    assert build_codex_graph(adapter, "019ac460-0000-7000-8000-00000000ffff") is None


def test_prompt_rule() -> None:
    from backend.codex.subagents import _link

    def call(cid: str, prompt: str, receivers: list[str] | None = None) -> dict[str, Any]:
        inp: dict[str, Any] = {"prompt": prompt}
        if receivers is not None:
            inp["receiver_thread_ids"] = receivers
        return {"type": "tool_use", "name": "spawn_agent", "id": cid, "input": inp}

    def caller(*blocks: dict[str, Any]) -> dict[str, Any]:
        return {"chat_messages": [{"uuid": "m1", "content": list(blocks)}]}

    same = lambda: {"Do it."}
    assert _link(caller(call("c1", "Do it.", ["other"])), "kid", same) == ("unresolved", [])
    quality, found = _link(caller(call("c1", "Do it."), call("c2", "Else.")), "kid", same)
    assert (quality, [b["id"] for _, b in found]) == ("prompt_match", ["c1"])
    quality, found = _link(caller(call("c1", "Do it."), call("c2", "Do it.")), "kid", same)
    assert (quality, [b["id"] for _, b in found]) == ("ambiguous", ["c1", "c2"])
