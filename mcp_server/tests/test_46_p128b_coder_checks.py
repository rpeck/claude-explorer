"""Issue #46 P1-28b: the coder's own checks of internal runs in the MCP tools.

The corpus (Claude Code, Codex, and Cowork trees, an index, and the toggle) is
P1-28a's, in ``backend/tests/test_46_internal_search.py``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest

from backend.tests import codex_fake as cf
from backend.tests.fixtures import subagents_gen as sg
from backend.tests.test_46_internal_search import (
    CC_INTERNAL_WORD,
    CW2,
    CW_INNER_COMPACT,
    CX_COMPACT,
    CX_ROWS,
    Corpus,
)
from backend.tests.test_46_internal_search import corpus as corpus  # noqa: PLC0414  the fixture
from backend.tests.test_subagent_discovery import (
    ASIDE_RUN,
    COMPACT_RUN,
    CUR_AGENT,
    SESSION,
    _write,
)

TOOLS = ["get_session_outline", "get_messages", "export_session"]
CX_ROOT, CX_RUN = sg.cx(0xE0), sg.cx(0xE2)


@pytest.fixture(autouse=True)
def fresh_sync() -> Iterator[None]:
    from mcp_server import server

    server.reset_archive_sync_for_tests()
    yield
    server.reset_archive_sync_for_tests()


def _call(tool: str, conversation_id: str, agent_id: str | None = None) -> Any:
    from mcp_server import server

    return getattr(server, tool)(conversation_id=conversation_id, agent_id=agent_id)


def _runs(conversation_id: str) -> dict[str, str]:
    runs = _call("get_session_outline", conversation_id)["internal_runs"]
    assert all(set(r) == {"agent_id", "internal_kind", "last_write_at"} for r in runs)
    return {r["agent_id"]: r["internal_kind"] for r in runs}


def _codex_compact_thread(corpus: Corpus) -> None:
    t = datetime(2026, 9, 1, 12, tzinfo=UTC)
    for tid, kw in (
        (CX_ROOT, {}),
        (CX_RUN, {"source": {"subagent": "compact"}, "thread_source": "subagent", "parent_thread_id": CX_ROOT}),
    ):
        cf.write_rollout(cf.rollout_path(corpus.root / "codex", t, tid),
                         sg.cx_rollout(tid, t, f"Prompt of {tid[-4:]}.", f"Reply of {tid[-4:]}.", **kw))
    corpus.sync_codex()


def _cases(corpus: Corpus) -> list[tuple[str, dict[str, str]]]:
    _codex_compact_thread(corpus)
    return [
        (SESSION, {COMPACT_RUN: "compact", ASIDE_RUN: "aside_question"}),
        (CW2, {CW_INNER_COMPACT: "compact"}),
        (CX_ROOT, {CX_RUN: "compact"}),
    ]


def _assert_off(session: str, runs: dict[str, str]) -> None:
    assert "internal_runs" not in _call("get_session_outline", session)
    for run in runs:
        for tool in TOOLS:
            with pytest.raises(ValueError, match="not found"):
                _call(tool, session, run)


def test_the_toggle_decides_in_both_directions_in_one_process(corpus: Corpus) -> None:
    for session, runs in _cases(corpus):
        corpus.set_toggle(None)
        _assert_off(session, runs)
        off = _call("get_session_outline", session)
        corpus.set_toggle(True)
        assert _runs(session) == runs
        for run in runs:
            outline, messages, text = (_call(tool, session, run) for tool in TOOLS)
            assert "internal_runs" not in outline
            assert len(outline["messages"]) == len(messages) == outline["message_count"] > 0
            assert text
        corpus.set_toggle(False)
        _assert_off(session, runs)
        assert _call("get_session_outline", session) == off


def test_a_codex_compact_thread_follows_the_toggle_as_a_session(corpus: Corpus) -> None:
    """Off: no tool lists or reads it; the paging and the counts agree. The other Codex rows stay."""
    from mcp_server import server

    _codex_compact_thread(corpus)
    hidden = {CX_COMPACT, CX_RUN}

    def listed() -> set[str]:
        """Every Codex session, read in pages of 3; the total and ``list_projects`` agree."""
        out: list[str] = []
        while page := server.list_sessions(source="codex", limit=3, offset=len(out)):
            assert page["total"] == len(server.list_sessions(source="codex", limit=100)["sessions"])
            if not page["sessions"]:
                break
            out += [s["uuid"] for s in page["sessions"]]
        assert len(out) == len(set(out)) == page["total"]
        assert sum(p["session_count"] for p in server.list_projects(source="codex")) == len(out)
        return set(out)

    corpus.set_toggle(True)
    on = listed()
    assert hidden | set(CX_ROWS) <= on
    assert CX_RUN in _call("get_session_outline", CX_ROOT)["child_uuids"]
    for tool in TOOLS:
        assert _call(tool, CX_RUN)

    corpus.set_toggle(False)
    assert listed() == on - hidden
    assert CX_RUN not in _call("get_session_outline", CX_ROOT)["child_uuids"]
    for tool in TOOLS:
        for thread in hidden:
            with pytest.raises(ValueError, match="not found"):
                _call(tool, thread)
        for thread in CX_ROWS:
            assert _call(tool, thread)

    # The web app's list does not follow the toggle.
    assert hidden <= {c.uuid for c in corpus.store().list_conversations(source="CODEX")}


def test_on_changes_nothing_for_a_session_without_runs_and_for_a_plain_agent(corpus: Corpus) -> None:
    from backend.tests.test_subagent_discovery import REAL_SESSION

    agent = {tool: _call(tool, SESSION, CUR_AGENT) for tool in TOOLS}
    corpus.set_toggle(True)
    assert _runs(REAL_SESSION) == {}
    assert {tool: _call(tool, SESSION, CUR_AGENT) for tool in TOOLS} == agent
    for tool in TOOLS:
        with pytest.raises(ValueError, match="not found"):
            _call(tool, SESSION, "acompact-unknown")


def test_list_sessions_hides_stale_index_rows_after_a_flip_to_off(corpus: Corpus) -> None:
    from mcp_server import server

    def hits() -> set[tuple[str, str | None]]:
        return {(s["uuid"], s["agent_id"]) for s in server.list_sessions(query=CC_INTERNAL_WORD)["sessions"]}

    corpus.set_toggle(True)
    corpus.build()
    assert hits() == {(SESSION, COMPACT_RUN), (SESSION, ASIDE_RUN)}
    corpus.set_toggle(False)  # no drift pass
    assert corpus.matched_keys(CC_INTERNAL_WORD)
    assert hits() == set()


def test_a_run_that_copies_its_sessions_messages_leaves_the_session_outline_whole(corpus: Corpus) -> None:
    """An old cache.db (keyed on ``message_uuid`` alone) is replaced too."""
    from backend.tests.test_subagent_discovery import _own, fake

    old = sqlite3.connect(corpus.data_dir.parent / "cache.db")
    old.execute(
        "CREATE TABLE message_summaries (message_uuid TEXT PRIMARY KEY, session_id TEXT, position INTEGER,"
        " sender TEXT, summary TEXT, char_count INTEGER, tool_count INTEGER, timestamp TEXT)"
    )
    old.close()
    before = _call("get_session_outline", SESSION)
    uuids = [m["message_uuid"] for m in before["messages"]]
    assert uuids
    _write(corpus.cc_run(COMPACT_RUN), _own([
        fake.user(uuids[0], None, "A copied prompt."), fake.text_reply("copy-t1", uuids[0], "Done."),
    ], SESSION, COMPACT_RUN))
    corpus.set_toggle(True)
    run = _call("get_session_outline", SESSION, COMPACT_RUN)
    assert uuids[0] in [m["message_uuid"] for m in run["messages"]]
    corpus.set_toggle(False)
    assert _call("get_session_outline", SESSION) == before
