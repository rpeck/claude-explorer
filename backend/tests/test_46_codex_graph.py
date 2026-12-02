"""P1-09: the Codex subagent graph (issue #46 Phase 1).

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-09, §5
(CX1, CX2, CX4), and §10, which replaces §9 H5:

* ``thread_spawn`` evidence makes a **subagent**, even with ``forked_from_id``
  (a spawned child that starts with copied history);
* ``forked_from_id`` without spawn evidence makes a **fork**, never a subagent;
* ``review``, ``guardian_review``, and ``memory_consolidation`` threads that
  name a parent stay list rows and also show under that parent (U-j, U-k);
* a parent known only from the state database stays unclassified;
* the stored ``running`` state maps to ``launched``.

The API these tests expect (``backend/codex/subagents.py``, imported inside
each test):

* ``subagent_parent(meta)``: ``meta`` is a ``session_meta`` payload. Returns
  ``(parent_thread_id, kind)`` (or an object with ``parent_thread_id`` and
  ``kind``), or ``None`` when the thread names no subagent parent.
* ``build_codex_graph(adapter, uuid)``: the ``SubagentGraph`` (or its dict) of the
  Codex tree whose root is ``uuid``, from the ``CodexAdapter``.
* CX4: ``CodexAdapter.list_rows`` rows carry ``subagent_count`` and
  ``internal_run_count``; the warm list opens no rollout. P1-10 wires them
  into the API (CX4 wire), so these tests stop at the adapter.

The data is the checked-in ``fixtures/codex_subagents`` set plus synthetic
threads built here with the same helpers (``subagents_gen``, ``codex_fake``).
Nothing reads a real ``~/.codex``.
"""

from __future__ import annotations

import builtins
import io
import json
import shutil
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from backend.long_paths import display_path
from backend.tests import codex_fake as cf
from backend.tests._platform_home import patch_home
from backend.tests.fixtures import subagents_gen as sg

ROOT, CHILD, GRANDCHILD = sg.CX_ROOT, sg.CX_CHILD, sg.CX_GRANDCHILD
FORK, FORK_OF_FORK, FORK_AND_SPAWN = (
    sg.CX_FORK,
    sg.CX_FORK_OF_FORK,
    sg.CX_FORK_AND_SPAWN,
)
NO_SPAWN_CALL = sg.CX_NO_SPAWN_CALL

#: Synthetic threads of this file, apart from the checked-in ids (0x46a0-0x46a9).
T = sg.CX_T0 + timedelta(hours=2)
ROOT2, DECOY_CHILD = sg.cx(0xB0), sg.cx(0xB1)
ROOT3, REVIEW, GUARDIAN, MEMORY = sg.cx(0xC0), sg.cx(0xC1), sg.cx(0xC2), sg.cx(0xC3)
ROOT4, SPAWNED, COPIED, FORK4, STATE_ONLY = (
    sg.cx(0xD0),
    sg.cx(0xD1),
    sg.cx(0xD2),
    sg.cx(0xD3),
    sg.cx(0xD4),
)
ROOT5, SPAWNED5, COMPACT5 = sg.cx(0xE0), sg.cx(0xE1), sg.cx(0xE2)

#: Accepted ``kind`` words of ``subagent_parent`` per thread kind.
SPAWN_KINDS = {"thread_spawn", "subagent"}
DELEGATE_KINDS = {
    "review": {"review"},
    "guardian_review": {"guardian_review", "guardian"},
    "memory_consolidation": {"memory_consolidation"},
}


# ---------------------------------------------------------------------------
# Synthetic threads
# ---------------------------------------------------------------------------

Thread = tuple[str, datetime, list[dict[str, Any] | str]]


def _meta(tid: str, **kw: Any) -> dict[str, Any]:
    """A ``session_meta`` payload in the v0.170.0 shape (audit §2.2)."""
    forked_from = kw.pop("forked_from_id", None)
    payload = cf.session_meta(T, tid, cwd=sg.CX_CWD, history_mode="paginated", **kw)[
        "payload"
    ]
    if forked_from is not None:
        payload["forked_from_id"] = forked_from
    return payload


def _spawned(
    tid: str, parent: str, started: datetime, prompt: str, nickname: str, **kw: Any
) -> Thread:
    return (
        tid,
        started,
        sg.cx_rollout(
            tid,
            started,
            prompt,
            f"{nickname} is done.",
            source=sg.thread_spawn(parent, 1, f"/root/{nickname.lower()}", nickname),
            thread_source="subagent",
            agent_nickname=nickname,
            **kw,
        ),
    )


def _copied_history_child(
    tid: str, parent: str, started: datetime, prompt: str
) -> Thread:
    """A spawned child that starts from the parent's history (``fork_turns = "all"``).

    Codex 0.170.0 writes ``forked_from_id`` and the ``thread_spawn`` source;
    the parent's records follow the child's own ``session_meta`` (as in
    ``fixtures/codex_peer_messages/worker.jsonl``), and the child's own turn
    starts with a ``task_started`` that names a parent turn.
    """
    _, _, lines = _spawned(tid, parent, started, prompt, "Copier", forked_from=parent)
    copied: list[dict[str, Any] | str] = [
        cf.session_meta(
            started - timedelta(minutes=1),
            parent,
            cwd=sg.CX_CWD,
            history_mode="paginated",
        ),
        cf.item_completed(
            started - timedelta(seconds=59),
            parent,
            "turn-copied",
            cf.user_message_item(
                "item-copied-user", "Plan the parser work (fxcxcopied)."
            ),
        ),
        cf.rollout_line(
            started,
            "event_msg",
            {
                "type": "task_started",
                "turn_id": f"turn-{tid[-4:]}",
                "turn_attribution": {
                    "turn_id": f"turn-{tid[-4:]}",
                    "parent_turn_id": "turn-copied",
                    "initiating_agent_path": "/root",
                    "root_turn_id": "turn-copied",
                },
            },
        ),
    ]
    return tid, started, [lines[0], *copied, *lines[1:]]


def _root(tid: str, started: datetime, *spawns: dict[str, Any]) -> Thread:
    return (
        tid,
        started,
        sg.cx_rollout(tid, started, f"Root task {tid[-2:]}.", "Planned.", items=spawns),
    )


# ---------------------------------------------------------------------------
# The environment
# ---------------------------------------------------------------------------


@pytest.fixture
def codex_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[..., Any]]:
    """``build(threads, state_rows=...)`` writes a Codex home, syncs it, and returns the adapter.

    The home always holds the checked-in ``codex_subagents`` set.
    """
    from backend import config
    from backend import search_index as si
    from backend.archive_sync import SyncContext
    from backend.sources.codex import clear_codex_caches
    from backend.sources.registry import get_adapter
    from backend.store import ConversationStore, invalidate_detail_dict_cache

    home = patch_home(monkeypatch, tmp_path / "home")
    codex = home / ".codex"
    shutil.copytree(sg.CHECKED_IN["codex"] / "sessions", codex / "sessions")
    data_dir = tmp_path / "explorer" / "conversations"
    data_dir.mkdir(parents=True)
    claude_dir = tmp_path / "claude"
    claude_dir.mkdir()
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLAUDE_DIR", str(claude_dir))
    monkeypatch.setenv("CODEX_HOME", str(codex))
    monkeypatch.setattr(
        si, "default_index_path", lambda: tmp_path / "explorer" / "search-index.sqlite"
    )
    si.reset_search_index_for_tests()

    def build(
        threads: list[Thread] = (),
        state_rows: Callable[[Path], list[dict[str, Any]]] | None = None,
    ) -> Any:
        for tid, started, lines in threads:
            cf.write_rollout(cf.rollout_path(codex, started, tid), lines)
        if state_rows is not None:
            cf.write_state_db(codex, state_rows(codex))
        config.get_settings.cache_clear()
        clear_codex_caches()
        invalidate_detail_dict_cache()
        store = ConversationStore(data_dir=data_dir, claude_dir=claude_dir)
        adapter = get_adapter("CODEX", store)
        adapter.archive_sync(
            SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=10)
        )
        return adapter

    try:
        yield build
    finally:
        clear_codex_caches()
        invalidate_detail_dict_cache()
        si.reset_search_index_for_tests()
        config.get_settings.cache_clear()


def _rows(adapter: Any) -> dict[str, dict[str, Any]]:
    return {
        r["uuid"]: r
        for r in adapter.list_rows(full_content=False, include_phantom=False)
    }


def _parent_kind(meta: dict[str, Any]) -> tuple[str | None, str] | None:
    from backend.codex.subagents import subagent_parent

    r = subagent_parent(meta)
    if r is None or r == (None, None):  # the coder's "no parent" is (None, None)
        return None
    if isinstance(r, tuple):
        return r
    return getattr(r, "parent_thread_id", None) or getattr(r, "parent", None), r.kind


def _graph(adapter: Any, uuid: str) -> Any:
    from backend.codex.subagents import build_codex_graph
    from backend.models import SubagentGraph

    return SubagentGraph.model_validate(build_codex_graph(adapter, uuid))


def _nodes(graph: Any) -> dict[str, Any]:
    return {n.id: n for n in graph.agents}


def _topology_edges_to(graph: Any, target: str) -> list[Any]:
    return [
        e for e in graph.edges if e.target == target and e.kind in ("spawned", "member")
    ]


# ---------------------------------------------------------------------------
# subagent_parent: the classification of one session_meta
# ---------------------------------------------------------------------------


def test_cx1_thread_spawn_is_a_subagent() -> None:
    meta = _meta(
        CHILD,
        source=sg.thread_spawn(ROOT, 1, "/root/scout", "Scout"),
        thread_source="subagent",
    )
    parent, kind = _parent_kind(meta)
    assert parent == ROOT
    assert kind in SPAWN_KINDS


def test_cx1_a_fork_is_never_a_subagent() -> None:
    r = _parent_kind(_meta(FORK, forked_from_id=ROOT))
    assert r is None or r[1] == "fork"


def test_s10_spawn_with_forked_from_id_is_a_subagent() -> None:
    """Codex 0.170.0: a spawned child with copied history also has ``forked_from_id``."""
    meta = _meta(
        FORK_AND_SPAWN,
        forked_from_id=ROOT,
        source=sg.thread_spawn(ROOT, 1, "/root/reviewer", "Reviewer"),
        thread_source="subagent",
    )
    parent, kind = _parent_kind(meta)
    assert parent == ROOT
    assert kind in SPAWN_KINDS


@pytest.mark.parametrize(
    ("source", "thread_source", "kinds"),
    [
        ({"subagent": "review"}, "subagent", DELEGATE_KINDS["review"]),
        (
            {"subagent": {"other": "guardian"}},
            "guardian_review",
            DELEGATE_KINDS["guardian_review"],
        ),
        (
            {"subagent": "memory_consolidation"},
            "memory_consolidation",
            DELEGATE_KINDS["memory_consolidation"],
        ),
    ],
    ids=["review", "guardian_review", "memory_consolidation"],
)
def test_s10_delegate_threads_name_their_parent_and_are_not_spawned_subagents(
    source: Any, thread_source: str, kinds: set[str]
) -> None:
    """v0.170.0: a delegate thread sets the top-level ``parent_thread_id`` (U-k)."""
    meta = _meta(
        REVIEW, source=source, thread_source=thread_source, parent_thread_id=ROOT
    )
    parent, kind = _parent_kind(meta)
    assert parent == ROOT
    assert kind in kinds


def test_s10_a_plain_thread_names_no_subagent_parent() -> None:
    assert _parent_kind(_meta(ROOT)) is None


# ---------------------------------------------------------------------------
# The graph
# ---------------------------------------------------------------------------


def test_cx1_spawned_threads_are_agent_nodes_and_forks_are_not(codex_env: Any) -> None:
    g = _graph(codex_env(), ROOT)
    assert g.session_uuid == ROOT
    assert g.source == "CODEX"
    nodes = _nodes(g)
    for tid in (CHILD, GRANDCHILD, FORK_AND_SPAWN, NO_SPAWN_CALL):
        node = nodes[tid]
        assert node.kind == "agent", tid
        assert node.source == "CODEX"
        # A Codex node opens its own conversation (models.md §4.4, §4.7).
        assert (node.locator.session_uuid, node.locator.agent_id) == (tid, None)
    for tid in (FORK, FORK_OF_FORK):
        assert tid not in nodes or nodes[tid].kind == "fork", tid
        assert _topology_edges_to(g, tid) == [], tid


def test_cx2_exact_link_through_receiver_thread_ids_and_the_grandchild_caller_is_the_child(
    codex_env: Any,
) -> None:
    g = _graph(codex_env(), ROOT)
    nodes = _nodes(g)

    child = nodes[CHILD]
    assert (child.caller_kind, child.caller_id) == ("session", ROOT)
    assert (child.link_quality, child.tool_use_id) == ("exact", "item-a0-spawn1")

    grand = nodes[GRANDCHILD]
    assert (grand.caller_kind, grand.caller_id) == ("agent", CHILD)
    assert (grand.link_quality, grand.tool_use_id) == ("exact", "item-a1-spawn1")

    assert [(e.source, e.tool_use_id) for e in _topology_edges_to(g, CHILD)] == [
        (ROOT, "item-a0-spawn1")
    ]
    assert [(e.source, e.tool_use_id) for e in _topology_edges_to(g, GRANDCHILD)] == [
        (CHILD, "item-a1-spawn1")
    ]
    assert {e.kind for e in _topology_edges_to(g, GRANDCHILD)} == {"spawned"}


def test_cx2_no_link_by_time_agent_path_or_name(codex_env: Any) -> None:
    """A ``spawn_agent`` call that names the child's nickname and path, one second
    before the child starts, but not in ``receiver_thread_ids``, links nothing."""
    decoy = sg.spawn_item(
        "item-b0-decoy", ROOT2, [], "Start Decoy at /root/decoy now (fxcxdecoy).", {}
    )
    adapter = codex_env(
        [
            _root(ROOT2, T, decoy),
            _spawned(
                DECOY_CHILD,
                ROOT2,
                T + timedelta(seconds=4),
                "An unannounced task (fxcxdecoychild).",
                "Decoy",
            ),
        ]
    )

    for root, tid in ((ROOT2, DECOY_CHILD), (ROOT, NO_SPAWN_CALL)):
        node = _nodes(_graph(adapter, root))[tid]
        assert node.kind == "agent"
        # The caller is known from thread_spawn; the call is not.
        assert node.caller_id == root
        assert (node.link_quality, node.tool_use_id) == ("unresolved", None)
        assert node.link_candidates == []


def test_s10_stored_running_maps_to_launched(codex_env: Any) -> None:
    nodes = _nodes(_graph(codex_env(), ROOT))
    both = {i.tool_use_id: i for i in nodes[FORK_AND_SPAWN].invocations}
    assert both["item-a0-spawn2"].kind == "spawn"
    assert both["item-a0-spawn2"].outcome == "launched"
    assert {i.tool_use_id: i.outcome for i in nodes[CHILD].invocations} == {
        "item-a0-spawn1": "completed"
    }
    assert all(i.outcome != "running" for n in nodes.values() for i in n.invocations)


def test_s10_spawned_child_with_copied_history_is_a_subagent_not_a_fork(
    codex_env: Any,
) -> None:
    prompt = "Check the copied plan (fxcxcopiedchild)."
    adapter = codex_env(
        [
            _root(
                ROOT4,
                T,
                sg.spawn_item(
                    "item-d0-spawn",
                    ROOT4,
                    [COPIED],
                    prompt,
                    {COPIED: {"completed": "Checked."}},
                ),
            ),
            _copied_history_child(COPIED, ROOT4, T + timedelta(seconds=5), prompt),
        ]
    )
    g = _graph(adapter, ROOT4)
    node = _nodes(g)[COPIED]
    assert node.kind == "agent"
    assert (node.caller_id, node.link_quality, node.tool_use_id) == (
        ROOT4,
        "exact",
        "item-d0-spawn",
    )
    assert [e for e in g.edges if e.target == COPIED and e.kind == "forked"] == []


def test_s10_delegate_threads_are_rows_and_show_under_their_parent(
    codex_env: Any,
) -> None:
    """U-j: guardian and memory-consolidation threads are rows, not internal runs.
    U-k: review, guardian, and memory threads that name a parent show under it."""

    def delegate(tid: str, minutes: int, source: Any, thread_source: str) -> Thread:
        started = T + timedelta(minutes=minutes)
        return (
            tid,
            started,
            sg.cx_rollout(
                tid,
                started,
                f"Delegate task {tid[-2:]}.",
                "Checked.",
                source=source,
                thread_source=thread_source,
                parent_thread_id=ROOT3,
            ),
        )

    adapter = codex_env(
        [
            _root(ROOT3, T),
            delegate(REVIEW, 1, {"subagent": "review"}, "subagent"),
            delegate(
                GUARDIAN, 2, {"subagent": {"other": "guardian"}}, "guardian_review"
            ),
            delegate(
                MEMORY, 3, {"subagent": "memory_consolidation"}, "memory_consolidation"
            ),
        ]
    )
    rows = _rows(adapter)
    g = _graph(adapter, ROOT3)
    nodes = _nodes(g)
    for tid in (REVIEW, GUARDIAN, MEMORY):
        assert tid in rows, tid
        assert nodes[tid].kind not in ("internal", "fork", "ghost"), tid
        assert nodes[tid].internal_kind is None, tid
        assert [(e.kind, e.source) for e in _topology_edges_to(g, tid)] == [
            ("spawned", ROOT3)
        ], tid
    assert rows[ROOT3]["internal_run_count"] == 0


def test_s10_a_parent_known_only_from_the_state_db_stays_unclassified(
    codex_env: Any,
) -> None:
    started = T + timedelta(minutes=9)
    adapter = codex_env(
        [
            _root(ROOT4, T),
            (
                STATE_ONLY,
                started,
                sg.cx_rollout(STATE_ONLY, started, "A task (fxcxstateonly).", "Done."),
            ),
        ],
        state_rows=lambda home: [
            cf.state_row(
                STATE_ONLY,
                cf.rollout_path(home, started, STATE_ONLY),
                started=started,
                updated=started,
                cwd=sg.CX_CWD,
                title="A task",
                model=sg.CX_MODEL,
                history_mode="paginated",
                source=sg.thread_spawn(ROOT4, 1, "/root/stateonly", "StateOnly"),
                thread_source="subagent",
            )
        ],
    )
    # #79 keeps its merged parent link (plan §3 P1-09: parent_uuid stays unchanged).
    assert _rows(adapter)[STATE_ONLY]["parent_uuid"] == ROOT4
    g = _graph(adapter, ROOT4)
    nodes = _nodes(g)
    assert STATE_ONLY not in nodes or nodes[STATE_ONLY].kind not in ("agent", "fork")
    assert _topology_edges_to(g, STATE_ONLY) == []


# ---------------------------------------------------------------------------
# CX4: the counts on Codex list rows
# ---------------------------------------------------------------------------


def _count_tree(home: Path) -> list[dict[str, Any]]:
    return [
        cf.state_row(
            STATE_ONLY,
            cf.rollout_path(home, T + timedelta(minutes=9), STATE_ONLY),
            started=T + timedelta(minutes=9),
            updated=T + timedelta(minutes=9),
            cwd=sg.CX_CWD,
            title="A task",
            model=sg.CX_MODEL,
            history_mode="paginated",
            source=sg.thread_spawn(ROOT4, 1, "/root/stateonly", "StateOnly"),
            thread_source="subagent",
        )
    ]


def test_cx4_codex_rows_carry_both_counts_and_the_warm_list_opens_no_rollout(
    codex_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    p_spawned, p_copied = (
        "Count the lexers (fxcxcount1).",
        "Count the parsers (fxcxcount2).",
    )
    adapter = codex_env(
        [
            _root(
                ROOT4,
                T,
                sg.spawn_item(
                    "item-d0-spawn1",
                    ROOT4,
                    [SPAWNED],
                    p_spawned,
                    {SPAWNED: {"completed": "2."}},
                ),
                sg.spawn_item(
                    "item-d0-spawn2", ROOT4, [COPIED], p_copied, {COPIED: "running"}
                ),
            ),
            _spawned(SPAWNED, ROOT4, T + timedelta(minutes=1), p_spawned, "Counter"),
            _copied_history_child(COPIED, ROOT4, T + timedelta(minutes=2), p_copied),
            (
                FORK4,
                T + timedelta(minutes=3),
                sg.cx_rollout(
                    FORK4,
                    T + timedelta(minutes=3),
                    "Fork it (fxcxfork4).",
                    "Forked.",
                    forked_from=ROOT4,
                ),
            ),
            (
                STATE_ONLY,
                T + timedelta(minutes=9),
                sg.cx_rollout(
                    STATE_ONLY,
                    T + timedelta(minutes=9),
                    "A task (fxcxstateonly).",
                    "Done.",
                ),
            ),
        ],
        state_rows=_count_tree,
    )
    # Two spawned children; never the fork or the state-only thread.
    expected = {
        ROOT4: (2, 0),
        SPAWNED: (0, 0),
        COPIED: (0, 0),
        FORK4: (0, 0),
        STATE_ONLY: (0, 0),
    }

    def counts() -> dict[str, tuple[Any, Any]]:
        rows = _rows(adapter)
        return {
            tid: (rows[tid].get("subagent_count"), rows[tid].get("internal_run_count"))
            for tid in expected
        }

    rollouts = adapter._store.data_dir / "codex"
    opened: list[str] = []
    real_open = builtins.open

    def spy_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        # Windows opens through fs_path (``\\?\C:\...``): compare the normal form.
        path = Path(display_path(file)) if isinstance(file, str | Path) else None
        if (
            path is not None
            and path.suffix in (".jsonl", ".zst")
            and rollouts in path.parents
        ):
            opened.append(path.name)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(io, "open", spy_open)
    assert counts() == expected  # cold
    assert opened, "the spy saw no rollout read on the cold list"
    opened.clear()
    assert counts() == expected  # warm
    assert opened == []


def test_cx4_a_compact_thread_counts_as_an_internal_run(codex_env: Any) -> None:
    """models.md §3.3: ``internal_run_count`` holds Codex compact threads."""
    prompt = "Count the tokens (fxcxcount5)."
    adapter = codex_env(
        [
            _root(
                ROOT5,
                T,
                sg.spawn_item(
                    "item-e0-spawn",
                    ROOT5,
                    [SPAWNED5],
                    prompt,
                    {SPAWNED5: {"completed": "9."}},
                ),
            ),
            _spawned(SPAWNED5, ROOT5, T + timedelta(minutes=1), prompt, "Tokens"),
            (
                COMPACT5,
                T + timedelta(minutes=2),
                sg.cx_rollout(
                    COMPACT5,
                    T + timedelta(minutes=2),
                    "Summarize the thread (fxcxcompact5).",
                    "Summary.",
                    source={"subagent": "compact"},
                    thread_source="subagent",
                    parent_thread_id=ROOT5,
                ),
            ),
        ]
    )
    row = _rows(adapter)[ROOT5]
    assert (row.get("subagent_count"), row.get("internal_run_count")) == (1, 1)


def test_fixture_spawn_items_name_their_children() -> None:
    """Guard on the data the graph tests use: the root's spawn items name these children."""
    path = next((sg.CHECKED_IN["codex"] / "sessions").rglob(f"*{ROOT}.jsonl"))
    items = [
        json.loads(line)["payload"].get("item", {})
        for line in path.read_text().splitlines()
    ]
    spawns = {
        i["id"]: i["receiver_thread_ids"]
        for i in items
        if i.get("tool") == "spawn_agent"
    }
    assert spawns == {
        "item-a0-spawn1": [CHILD],
        "item-a0-spawn2": [FORK_AND_SPAWN],
        "item-a0-spawn3": [sg.CX_OLD_FORMAT],
    }
