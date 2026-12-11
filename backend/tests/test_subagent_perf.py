"""Issue #46 Phase 1, P1-23: the cost guards of the list and the subagent views (P1, P2).

Counts of opened files, never a time: the wall-clock numbers are in
``PLANS/contracts/46-phase1/benchmark.md``. Each guard also checks the content,
so that a fast but incomplete answer fails. Synthetic data only: the
295-agent session of ``subagents_gen.big_cases`` beside the checked-in set.

Guarded elsewhere, so not repeated here: the warm list opens no agent file
(``test_46_cache_list.py``), a warm detail no agent file (``test_46_enrich.py``),
a second graph request no transcript (``test_46_endpoints.py``), and a cold
detail no other session's file (``test_46_fork_detail.py``).
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from backend.long_paths import fs_path
from backend.tests import test_46_enrich as _enrich
from backend.tests.fixtures import subagents_gen as gen
from backend.tests.test_46_enrich import Env, _reset, open_spy

env = _enrich.env

BIG, LONG = 46, 47  # the case numbers: many_agents_295, long_agent_426
BIG_UUID, BIG_AGENT = gen.sid(BIG), gen.aid(BIG, 7)


@pytest.fixture
def big(env: Env) -> Iterator[Env]:
    out = gen.Out()
    gen.big_cases(out, n=BIG)
    for rel, data in out.files.items():
        path = env.claude / rel.removeprefix("claude/")
        fs_path(path.parent).mkdir(parents=True, exist_ok=True)
        fs_path(path).write_bytes(data)
    # An old mtime: a file changed in the last 20 ms has no stable stamp, so nothing would be cached.
    for d, _dirs, files in os.walk(fs_path(env.claude)):
        for name in [*files, ""]:
            os.utime(os.path.join(d, name), (1_700_000_000, 1_700_000_000))
    _reset()
    yield env


def _new_process() -> None:
    """Drop the in-memory caches; the SQLite cache stays, as after a restart."""
    from backend import cc_subagents, store

    _reset()
    cc_subagents._legacy_owner_cache.clear()
    cc_subagents._sidecar_cache.clear()
    store._LINK_INDEXES.clear()
    store._STEPS_CACHE.clear()


def _get(env: Env, path: str) -> tuple[Any, Counter[str]]:
    """The route's JSON, and how often each file under the Claude folder was opened, by name."""
    root = Path(os.path.realpath(env.claude))
    with open_spy() as seen:
        r = env.client.get(f"/api/conversations{path}")
    assert r.status_code == 200, r.text
    return r.json(), Counter(p.name for p in seen if root in p.parents)


def _agent_files(opened: Counter[str]) -> set[str]:
    return {n for n in opened if n.startswith("agent-")}


def _badge(rows: list[dict[str, Any]]) -> int:
    return next(r["subagent_count"] for r in rows if r["uuid"] == BIG_UUID)


def test_the_warm_sidebar_list_opens_no_session_and_no_agent_file(big: Env) -> None:
    """P1: the sidebar's own request (every source). It also builds the fork-link index."""
    rows, opened = _get(big, "")
    assert opened, "the spy saw no file on the cold list"
    assert _badge(rows) == gen.BIG_AGENTS

    again, opened = _get(big, "")
    assert again == rows
    assert opened == Counter()

    _new_process()  # a restarted server: only the SQLite cache is warm
    restarted, opened = _get(big, "")
    assert restarted == rows
    assert opened == Counter()


def test_the_cold_detail_of_295_agents_opens_no_agent_transcript(big: Env) -> None:
    """P2: the metas name each call, so no agent transcript is read, not even its first row."""
    _get(big, "")
    detail, opened = _get(big, f"/{BIG_UUID}")
    refs = [b["subagent_ref"] for m in detail["messages"] for b in m["content"] if b.get("subagent_ref")]
    assert len({r["agent_id"] for r in refs}) == len(detail["subagents_found"]) == gen.BIG_AGENTS
    assert {n for n in _agent_files(opened) if n.endswith(".jsonl")} == set()
    # Each meta once, whatever the number of passes over the members.
    assert max(opened[n] for n in _agent_files(opened)) == 1
    # The root, the slow part of a big session: the messages and the links share one read (P1-34).
    assert opened[f"{BIG_UUID}.jsonl"] == 1

    again, opened = _get(big, f"/{BIG_UUID}")
    assert again == detail
    assert opened == Counter()


def test_the_graph_of_295_agents_opens_no_agent_transcript(big: Env) -> None:
    _get(big, "")
    graph, opened = _get(big, f"/{BIG_UUID}/subagents")
    assert sum(e["kind"] == "spawned" for e in graph["edges"]) == gen.BIG_AGENTS
    assert {n for n in _agent_files(opened) if n.endswith(".jsonl")} == set()
    assert opened[f"{BIG_UUID}.jsonl"] == 1

    _new_process()
    again, opened = _get(big, f"/{BIG_UUID}/subagents")
    assert again == graph
    assert opened == Counter()


@pytest.mark.parametrize("what", ["page", "resolve"])
def test_one_agent_of_295_opens_no_other_agent(big: Env, what: str) -> None:
    """An agent page, or ``?resolve=``, with the graph cached: its own transcript."""
    _get(big, "")
    _get(big, f"/{BIG_UUID}/subagents")
    path = f"/{BIG_UUID}/subagents" + (f"/{BIG_AGENT}" if what == "page" else f"?resolve={BIG_AGENT}")
    body, opened = _get(big, path)
    assert body["agent_id"] == BIG_AGENT if what == "page" else len(body["agents"]) == gen.BIG_AGENTS
    own = f"agent-{BIG_AGENT}.jsonl"
    assert {n for n in _agent_files(opened) if n.endswith(".jsonl")} == {own}
    # The root, the slow part of a big session, is not read again (P1-34): the page opens only its head (the cwd).
    assert opened[f"{BIG_UUID}.jsonl"] <= (1 if what == "page" else 0)
    if what == "page":
        again, opened = _get(big, path)
        assert again["messages"] == body["messages"]
        assert opened[own] == 0


def test_the_steps_of_one_agent_open_only_its_transcript(big: Env) -> None:
    _get(big, "")
    uuid, agent = gen.sid(LONG), gen.aid(LONG, 1)
    page, opened = _get(big, f"/{uuid}/steps?agent_id={agent}")
    assert page["total_count"] == gen.LONG_CALLS
    assert _agent_files(opened) - {f"agent-{agent}.meta.json"} == {f"agent-{agent}.jsonl"}
