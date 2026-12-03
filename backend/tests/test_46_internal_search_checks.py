"""Coder's checks for P1-28a (internal runs in search; Cowork agent entries).

The tester's IR4, IR6, and IR7 live elsewhere. Synthetic data only.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import orjson
import pytest

from backend import preferences_store
from backend.tests import test_46_cowork_subagents as cw
from backend.tests.test_subagent_discovery import (
    ASIDE_RUN,
    COMPACT_RUN,
    SESSION,
    WORDS,
    close_tree,
    use_tree,
)

env = cw.env


def _set_toggle(value: Any) -> None:
    path = preferences_store.preferences_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(orjson.dumps({"version": 1, "data": {preferences_store.INTERNAL_RUNS_KEY: value}}))


def _search(q: str, path: str, mp: pytest.MonkeyPatch) -> set[tuple[str, str | None]]:
    from backend.search import search_conversations
    from backend.store import ConversationStore
    from backend.tests.test_search_all_sources import use_path

    with mp.context() as m:
        resp = search_conversations(ConversationStore(), q, context_size=use_path(path, m))
    return {(r.conversation_uuid, r.agent_id) for r in resp.results}


@pytest.fixture
def cc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    from backend import search_index as si
    from backend.store import ConversationStore

    root = use_tree(tmp_path, monkeypatch)
    idx = si.SearchIndex(root / "index.sqlite")
    si.build_full_index(ConversationStore(), index=idx)
    monkeypatch.setattr(si, "_search_index", idx)
    try:
        yield idx
    finally:
        idx.close()
        close_tree()


@pytest.mark.parametrize(("value", "on"), [(True, True), ("true", False), (1, False), (None, False)])
def test_the_toggle_is_a_strict_boolean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: Any, on: bool) -> None:
    monkeypatch.setattr(preferences_store, "preferences_path", lambda: tmp_path / "preferences.json")
    assert preferences_store.include_internal_runs() is False  # missing file
    _set_toggle(value)
    assert preferences_store.include_internal_runs() is on
    (tmp_path / "preferences.json").write_bytes(b"{not json")
    assert preferences_store.include_internal_runs() is False


def test_claude_code_internal_runs_follow_the_toggle(cc: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend import search_index as si
    from backend.store import ConversationStore

    for path in ("fts-snippet", "linear"):
        assert _search(WORDS["internal"], path, monkeypatch) == set()
    _set_toggle(True)
    si.update_drifted_files(ConversationStore(), index=cc)
    want = {(SESSION, COMPACT_RUN), (SESSION, ASIDE_RUN)}
    for path in ("fts-snippet", "fts-full", "linear"):
        assert _search(WORDS["internal"], path, monkeypatch) == want, path
    _set_toggle(False)
    # The query filter applies before any drift pass (plan §9 H2).
    assert _search(WORDS["internal"], "fts-snippet", monkeypatch) == set()
    si.update_drifted_files(ConversationStore(), index=cc)
    keys = {si.index_key(SESSION, COMPACT_RUN), si.index_key(SESSION, ASIDE_RUN)}
    conn = cc._write_conn
    assert not keys & {r[0] for r in conn.execute("SELECT conv_uuid FROM conversations")}
    assert not keys & {r[0] for r in conn.execute("SELECT conv_uuid FROM message_rowids")}


def test_an_internal_codex_thread_keeps_no_rows_while_off_and_is_read_again_on_change(tmp_path: Path) -> None:
    from backend import search_index as si

    idx = si.SearchIndex(tmp_path / "index.sqlite")
    try:
        conv = {"uuid": "t-compact", "source": "CODEX", "name": "Compact", "subagent_kind": "compact",
                "chat_messages": [{"uuid": "m1", "sender": "assistant", "text": "cxcompactword"}]}
        path = tmp_path / "t-compact.json"
        assert idx.upsert_conversation(conv, path, 1.0, include_internal=False) == 0
        conn = idx._write_conn
        assert conn.execute("SELECT internal_kind FROM index_entries").fetchall() == [("compact",)]
        idx.prepare_drift(False)
        idx.prepare_drift(True)  # the toggle changed: the file is stale
        assert conn.execute("SELECT mtime FROM indexed_files").fetchall() == [(-1.0,)]
        assert idx.upsert_conversation(conv, path, 1.0, include_internal=True) == 1
        idx.delete_by_path(path)
        assert conn.execute("SELECT count(*) FROM index_entries").fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM message_rowids").fetchone() == (0,)
    finally:
        idx.close()


def test_cowork_agents_get_their_own_entries_and_leave_with_their_file(
    env: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend import search_index as si

    store = env.store()
    idx = si.SearchIndex(tmp_path / "cw-index.sqlite")
    monkeypatch.setattr(si, "_search_index", idx)
    try:
        si.build_full_index(store, index=idx)
        inline, inner = cw.INLINE["session"], cw.INNER["session"]
        for path in ("fts-snippet", "linear"):
            # The main stream keeps each call's result, so a reply word hits both.
            assert _search("fxcwtask", path, monkeypatch) == {(inline, None), (inline, "toolu_01FXCW000001000002")}, path
            # The agents' own Bash calls ("ls docs") are only in their entries.
            assert {h for h in _search("docs", path, monkeypatch) if h[0] == inline} == {
                (inline, "toolu_01FXCW000001000001"), (inline, "toolu_01FXCW000001000002")}, path
            assert _search("fxcwroot", path, monkeypatch) == {(inline, None)}, path
            # The inline rows win over the inner transcript: one agent entry.
            assert _search("fxcwinneragent", path, monkeypatch) == {(inner, None), (inner, cw.INNER_AGENT)}, path
            assert _search("fxcwcompact", path, monkeypatch) == set(), path
        _set_toggle(True)
        si.update_drifted_files(store, index=idx)
        assert _search("fxcwcompact", "fts-snippet", monkeypatch) == {(inner, cw.INNER_INTERNAL)}

        audit = env.session_dir(cw.INLINE) / "audit.jsonl"
        idx.delete_by_path(audit)
        left = {r[0] for r in idx._write_conn.execute(
            "SELECT conv_uuid FROM conversations WHERE session_uuid = ?", (inline,))}
        assert left == set()
        assert idx._write_conn.execute(
            "SELECT count(*) FROM index_entries WHERE path = ?", (str(audit),)).fetchone() == (0,)
    finally:
        idx.close()
