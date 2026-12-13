"""P1-24: an update to Phase 1 of issue #46 keeps an older install working.

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-24, §7 item 9;
the old test cases K1, K2, and D7 (``ff1a9422:PLANS/2026.10.24-subagent-viewer-test-cases.md``).

* **K1** (one app home, two versions at once): each version opens the derived
  files that it would open itself, so neither breaks the other. v1.2.0 is a
  simulation with its own file names and SQL statements; this version runs its
  own code (:func:`own_file_names`). The file names are P1-35's:
  ``test_versioned_files.py``.
* **K2:** agent files do not change a session's own Markdown and PDF export.
* **D7:** the bodies of the list, detail, tree, search, and bookmark routes
  hold every field of the v1.2.0 client, with its old type.

The real v1.2.0 wheel, and the byte comparison with ``9e6d9a55``, are one-time
checks: they need the network or another commit. Where other suites have the
case, this file does not repeat it: H10 is in ``test_bookmarks_agent.py`` and
``bookmarks.agent.test.tsx``; IR4 is in ``test_46_internal_search.py`` and
``mcp_server/tests/test_46_mcp_internal.py``.

Synthetic data only.
"""

from __future__ import annotations

import io
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

import jsonschema  # a dependency of fastmcp
import pytest

from backend import search_index as si
from backend.long_paths import fs_path
from backend.tests import test_46_enrich as _enrich
from backend.tests import test_46_internal_search as _search
from backend.tests.builders import build_desktop_conv, write_desktop_conv
from backend.tests.fixtures import subagents_gen as gen
from backend.tests.test_46_enrich import Env, _reset
from backend.tests.test_subagent_discovery import CUR_AGENT, SESSION, WORDS

env = _enrich.env
codex_env = _enrich.codex_env
corpus = _search.corpus

# ---------------------------------------------------------------------------
# K1: v1.2.0 and this version in one app home
# ---------------------------------------------------------------------------

#: The function that names this version's index file, before a fixture replaces it.
_INDEX_PATH = si.default_index_path


def own_file_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """The file names that the released code uses: the fixtures give a name of their own."""
    from backend import config
    from backend import summary_cache as sc

    for module in (si, sc):
        monkeypatch.setattr(module, "default_index_path", _INDEX_PATH)
    si.reset_search_index_for_tests()
    sc.reset_summary_cache_for_tests()
    config.get_settings.cache_clear()


#: v1.2.0's ``SCHEMA_SQL`` (``backend/search_index.py``, schema 15), with its version row.
V120_INDEX = """
CREATE TABLE IF NOT EXISTS message_rowids (msg_rowid INTEGER PRIMARY KEY, conv_uuid TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS message_rowids_conv_uuid ON message_rowids (conv_uuid);
CREATE VIRTUAL TABLE IF NOT EXISTS messages USING fts5(
    conv_uuid UNINDEXED, message_uuid UNINDEXED, sender UNINDEXED, created_at UNINDEXED,
    source UNINDEXED, project_path UNINDEXED, organization_id UNINDEXED,
    conv_created_at UNINDEXED, conv_updated_at UNINDEXED, is_compaction_summary UNINDEXED,
    title, body, body_text, tokenize = "porter unicode61 remove_diacritics 1"
);
CREATE TABLE IF NOT EXISTS indexed_files (
    path TEXT PRIMARY KEY, mtime REAL NOT NULL, indexed_at INTEGER NOT NULL, conv_uuid TEXT
);
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS conversation_summaries (
    path TEXT PRIMARY KEY, mtime REAL NOT NULL, size INTEGER NOT NULL,
    summary_json BLOB NOT NULL, cached_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS conversation_summaries_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS conversations (
    conv_uuid TEXT PRIMARY KEY, title TEXT, conv_created_at TEXT, conv_updated_at TEXT,
    project_path TEXT, source TEXT, organization_id TEXT, is_compaction_titled INTEGER NOT NULL DEFAULT 0
);
INSERT INTO schema_version (version) SELECT 15 WHERE NOT EXISTS (SELECT 1 FROM schema_version);
"""
#: What v1.2.0 runs first when its index file has another version (``_init_schema``).
V120_DROPS = "".join(
    f"DROP TABLE IF EXISTS {t};"
    for t in ("messages", "indexed_files", "schema_version", "conversations", "message_rowids")
)
#: v1.2.0's outline cache (``mcp_server/server.py``, ``_ensure_schema``).
V120_OUTLINE = """
CREATE TABLE IF NOT EXISTS session_files (
    session_id TEXT PRIMARY KEY, file_path TEXT NOT NULL, file_mtime REAL NOT NULL,
    leaf_message_uuid TEXT NOT NULL DEFAULT '', message_count INTEGER NOT NULL, cached_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS message_summaries (
    message_uuid TEXT PRIMARY KEY, session_id TEXT NOT NULL, position INTEGER NOT NULL, sender TEXT NOT NULL,
    summary TEXT, char_count INTEGER NOT NULL, tool_count INTEGER DEFAULT 0, timestamp TEXT,
    FOREIGN KEY (session_id) REFERENCES session_files(session_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_msg_session ON message_summaries(session_id, position);
"""


def _v120_index(app: Path, script: str) -> None:
    """A v1.2.0 process runs ``script`` on its own index file."""
    con = sqlite3.connect(str(app / "search-index.sqlite"), timeout=30)
    try:
        con.executescript(script)
    finally:
        con.close()


def _start(c: _search.Corpus) -> Any:
    """This version starts, and its first index build ends."""
    si.reset_search_index_for_tests()
    store = c.store()
    si.build_full_index(store)
    return store


def _hits(store: Any, word: str, **scope: Any) -> set[tuple[str, str | None]]:
    from backend.search import search_conversations

    return {(r.conversation_uuid, r.agent_id) for r in search_conversations(store, word, **scope).results}



def test_k1_after_v120_ran_the_next_start_finds_the_same(
    corpus: _search.Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    own_file_names(monkeypatch)
    words = [WORDS["text"], WORDS["session"], WORDS["internal"]]
    store = _start(corpus)
    before = {w: _hits(store, w) for w in words}
    assert before[WORDS["text"]] == {(SESSION, CUR_AGENT)}
    si.reset_search_index_for_tests()

    # A row of v1.2.0 that this version must not answer with.
    _v120_index(corpus.data_dir.parent, V120_DROPS + V120_INDEX + f"""
        INSERT INTO messages (conv_uuid, message_uuid, title, body, body_text)
            VALUES ('stale', 'stale', '', '{WORDS['text']}', '{WORDS['text']}');
    """)

    store = _start(corpus)
    assert {w: _hits(store, w) for w in words} == before


def test_k1_search_does_not_go_down_when_a_v120_process_opens_its_index(
    corpus: _search.Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    own_file_names(monkeypatch)
    store = _start(corpus)
    before = _hits(store, WORDS["text"])
    assert before

    _v120_index(corpus.data_dir.parent, V120_DROPS + V120_INDEX)

    assert _hits(store, WORDS["text"]) == before


def test_k1_a_v120_watcher_does_not_change_the_answers_of_this_version(
    corpus: _search.Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    own_file_names(monkeypatch)
    store = _start(corpus)
    word = WORDS["session"]
    before = _hits(store, word, conversation_uuid=SESSION)
    assert before == {(SESSION, None)}

    # v1.2.0 opened its file before the upgrade, so it drops nothing; it indexes the session (``upsert_conversation``).
    _v120_index(corpus.data_dir.parent, V120_INDEX + f"""
        DELETE FROM messages WHERE conv_uuid = '{SESSION}';
        INSERT INTO messages (conv_uuid, message_uuid, sender, created_at, source, project_path, organization_id,
            conv_created_at, conv_updated_at, is_compaction_summary, title, body, body_text)
            VALUES ('{SESSION}', 'm', 'human', '', 'CLAUDE_CODE', '', '', '', '', 0, '', '{word}', '{word}');
        INSERT OR REPLACE INTO conversations (conv_uuid, title, conv_created_at, conv_updated_at, project_path,
            source, organization_id, is_compaction_titled) VALUES ('{SESSION}', '', '', '', '', 'CLAUDE_CODE', '', 0);
    """)

    assert _hits(store, word, conversation_uuid=SESSION) == before
    assert _hits(_start(corpus), word, conversation_uuid=SESSION) == before


def test_k1_the_list_counts_subagents_after_v120_ran(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """v1.2.0 leaves a file with no ``subagent_cache`` table, and with the summaries of its reader."""
    own_file_names(monkeypatch)
    _v120_index(env.data_dir.parent, V120_INDEX + "INSERT INTO conversation_summaries_meta VALUES ('logic_version', 'v120');")

    rows = {r["uuid"]: r for r in env.client.get("/api/conversations").json()}

    for name in ("current_tool_use_id", "internal_mixed", "workflow", "chat_only"):
        case = _enrich.CASES[name]
        row = rows[case["session"]]
        assert (row["subagent_count"], row["internal_run_count"]) == (len(case["agents"]), len(case["internal"])), name


# ---------------------------------------------------------------------------
# K2: the session export
# ---------------------------------------------------------------------------


def _without_agent_files(env: Env) -> None:
    """Move every agent file out of the Claude Code tree, and read it fresh."""
    project = env.claude / "projects" / gen.PROJECT
    away = env.tmp / "away"
    fs_path(away).mkdir()
    moved = [p for p in fs_path(project).iterdir() if p.is_dir() or p.name.startswith("agent-")]
    assert moved
    for p in moved:
        shutil.move(str(p), str(fs_path(away / p.name)))
    _reset()


def _claude_code_sessions(env: Env) -> list[str]:
    uuids = [r["uuid"] for r in env.client.get("/api/conversations").json() if r["source"] == "CLAUDE_CODE"]
    assert len(uuids) > 20
    return uuids


def _export(env: Env, uuid: str, kind: str, **params: Any) -> bytes:
    r = env.client.get(f"/api/conversations/{uuid}/export/{kind}", params=params)
    assert r.status_code == 200, r.text
    return r.content


def test_k2_agent_files_do_not_change_a_sessions_markdown(env: Env) -> None:
    params = {"include_code_mode": True, "include_compact": True}
    uuids = _claude_code_sessions(env)
    with_agents = {u: _export(env, u, "markdown", **params) for u in uuids}

    _without_agent_files(env)

    assert {u: _export(env, u, "markdown", **params) for u in uuids} == with_agents


def _pdf_text(pdf: bytes) -> list[str]:
    from pypdf import PdfReader

    return [page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf)).pages]


def test_k2_agent_files_do_not_change_a_sessions_pdf(env: Env) -> None:
    """K2 for a PDF: the same text on the same pages. Not the bytes: a render holds its
    creation time, so two renders in two seconds differ (a CI failure, 2026-12-13)."""
    uuid = _enrich.CASES["internal_mixed"]["session"]
    with_agents = _pdf_text(_export(env, uuid, "pdf"))
    assert any("fx" in page for page in with_agents), "the PDF holds no text of the session"

    _without_agent_files(env)

    assert _pdf_text(_export(env, uuid, "pdf")) == with_agents


# ---------------------------------------------------------------------------
# D7: a v1.2.0 client reads the new bodies
# ---------------------------------------------------------------------------

V120 = json.loads((Path(__file__).parent / "fixtures" / "client-v1.2.0.schema.json").read_text(encoding="utf-8"))


def _errors(model: str, body: Any) -> list[str]:
    schema = {"$ref": f"#/$defs/{model}", "$defs": V120["$defs"]}
    return [f"{model} {e.json_path}: {e.message[:200]}" for e in jsonschema.Draft202012Validator(schema).iter_errors(body)]


def test_d7_the_v120_schema_refuses_a_removed_or_changed_field() -> None:
    """The check itself: a body that lost a field, or changed a type, must fail."""
    good = {"id": "1", "conversation_id": "c", "message_uuid": "m", "source": "claude_code",
            "created_at": "t", "note": "", "snippet": "", "new_field": 1}
    assert _errors("Bookmark", good) == []
    assert _errors("Bookmark", {k: v for k, v in good.items() if k != "note"})
    assert _errors("Bookmark", {**good, "note": None})


def test_d7_a_v120_client_reads_every_list_row_detail_and_tree(codex_env: Env) -> None:
    write_desktop_conv(codex_env.data_dir, build_desktop_conv(
        uuid="dddd0000-0000-4000-8000-000000000046", name="Desktop chat", body="hello"))
    _reset()
    get = codex_env.client.get
    rows = get("/api/conversations").json()
    assert {r["source"] for r in rows} == {"CLAUDE_AI", "CLAUDE_CODE", "CLAUDE_COWORK", "CODEX"}

    errors = []
    for row in rows:
        url = f"/api/conversations/{row['uuid']}"
        for model, body in (("ConversationListItem", row), ("ConversationDetail", get(url).json()),
                            ("ConversationTree", get(f"{url}/tree").json())):
            errors += [f"{row['source']} {e}" for e in _errors(model, body)]
    assert errors == []


def test_d7_a_v120_client_reads_search_hits_and_bookmarks(
    codex_env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    get = codex_env.client.get
    found = get("/api/search", params={"q": "parser"}).json()
    assert any(r["agent_id"] for r in found["results"]) and any(not r["agent_id"] for r in found["results"])
    assert _errors("SearchResponse", found) == []

    monkeypatch.setenv("CLAUDE_EXPLORER_BOOKMARKS_FILE", str(codex_env.tmp / "bookmarks.json"))
    r = codex_env.client.post("/api/bookmarks", json={
        "conversation_id": SESSION, "message_uuid": "m", "source": "claude_code", "agent_id": CUR_AGENT})
    assert r.status_code == 201, r.text
    assert _errors("BookmarkList", get("/api/bookmarks").json()) == []
