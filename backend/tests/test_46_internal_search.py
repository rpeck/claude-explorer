"""P1-28a: internal runs in search, and Cowork agents as their own search entries (issue #46).

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §0 U-f, §3 P1-28
(the 28a part), §5 IR4, IR6, IR7, §8.1, §9 H3, H4, H8, L4, §10 (U-j, U-l); the
contract ``PLANS/contracts/46-phase1/sources.md``.

* **One toggle, off by default, the same for Claude Code and Codex.** Internal
  runs are Claude Code ``acompact-*`` and ``aside_question-*`` and Codex compact
  threads. Off: the index and every search path leave them out. On: the drift
  pass indexes them, each as its own entry, and search finds them. A change of
  the toggle through the preferences PATCH or PUT starts a drift pass that adds
  or removes their rows.
* **A FastAPI-free reader** (``backend/preferences_store.py``, H3): a strict
  boolean, off when the file is missing or bad or the value is not a bool.
* **``load_for_index`` reads an internal run as an agent of its owner**, never
  as a session (H4), through ``owner_of``.
* **Codex review, guardian, and memory threads stay rows** (Q3, U-j): searchable
  whatever the toggle says.
* **The archive copy ignores the toggle** (P1-06, guard).
* **Cowork (the user's decision of 2026-12-02):** a hit in a Cowork subagent's
  rows, inline in ``audit.jsonl`` or in an inner transcript, gives the agent's
  locator ``(session uuid, agent_id)``, as a Claude Code agent hit does. The
  session's own entry no longer holds those rows. A change or a delete of the
  ``audit.jsonl`` updates every entry of that file, with no orphan and no
  ``DELETE FROM messages WHERE conv_uuid`` scan (AGENTS.md).

Data: ``test_subagent_discovery.write_tree`` (Claude Code, with one ``acompact``
and one ``aside_question`` run), the checked-in ``fixtures/codex_subagents`` and
``fixtures/cowork_subagents`` sets, and a temporary index. Synthetic only.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from backend.long_paths import fs_path
from backend.tests._platform_home import patch_home
from backend.tests.fixtures import subagents_gen as sg
from backend.tests.test_subagent_discovery import (
    ASIDE_RUN,
    COMPACT_RUN,
    CUR_AGENT,
    PROJECT,
    SESSION,
    WORDS,
    write_tree,
)
from backend.tests.test_subagent_search import _locators, _search

PATHS = ("fts-snippet", "fts-full", "linear")

# ---------------------------------------------------------------------------
# The assumed API (one place each)
# ---------------------------------------------------------------------------

# Also assumed: an internal-run or Cowork agent entry has ``conv_uuid = index_key(session, agent_id)``
# in ``messages`` and ``conversations`` (as #96's Claude Code agents); a Cowork inline agent's
# ``agent_id`` is its graph node id (the call id, or the linked inner agent id); a Codex compact
# thread's entry is its own thread (``agent_id`` null, contract ``TranscriptLocator``); the
# preferences router writes ``<data_dir>.parent/preferences.json`` and starts the drift pass itself.

#: The preference key of the toggle in ``preferences.json`` ``data`` (camelCase, as the other keys).
TOGGLE_KEY = "includeInternalRuns"


def _toggle() -> bool:
    """``backend.preferences_store.include_internal_runs()``: reads the settings' preferences file."""
    from backend.preferences_store import include_internal_runs

    return include_internal_runs()


def _owner_of_internal(path: Path) -> Any:
    """``cc_subagents.owner_of(path)``: ``(session file, AgentFile)`` or None; it knows internal runs."""
    from backend.cc_subagents import owner_of

    return owner_of(path)


def _load_for_index(store: Any, path: Path) -> dict[str, Any] | None:
    from backend.sources.registry import get_adapter

    return get_adapter("CLAUDE_CODE", store).load_for_index(path)


def _index_key(session_uuid: str, agent_id: str | None) -> str:
    from backend.search_index import index_key

    return index_key(session_uuid, agent_id)


# ---------------------------------------------------------------------------
# The data
# ---------------------------------------------------------------------------

#: Claude Code: both internal runs hold this word (``write_tree``).
CC_INTERNAL_WORD = WORDS["internal"]
CC_INTERNAL = {(SESSION, COMPACT_RUN, "sc-t1"), (SESSION, ASIDE_RUN, "sq-t1")}

CX = {
    c["name"]: c
    for c in json.loads(
        (sg.CHECKED_IN["codex"] / "cases.json").read_text(encoding="utf-8")
    )
}
CX_COMPACT = CX["cx_compact"]["thread"]
CX_COMPACT_WORD = "fxcxcompact"
#: Rows, never internal runs (Q3, U-j): thread -> the word only its rollout holds.
CX_ROWS = {
    CX["cx_review"]["thread"]: "fxcxreview",
    CX["cx_review_170"]["thread"]: "fxcxreview170",
    CX["cx_guardian_review"]["thread"]: "fxcxguardian",
    CX["cx_guardian_internal"]["thread"]: "fxcxguardianint",
    CX["cx_memory_consolidation"]["thread"]: "fxcxmemory",
    CX["cx_memory_internal"]["thread"]: "fxcxmemoryint",
}

CW = {
    c["name"]: c
    for c in json.loads(
        (sg.CHECKED_IN["cowork"] / "cases.json").read_text(encoding="utf-8")
    )
}
CW_INLINE, CW_INNER = CW["cw_inline_subagents"], CW["cw_inner_transcripts"]
CW1, CW2 = CW_INLINE["session"], CW_INNER["session"]
CW_AGENT_CALL, CW_TASK_CALL = "toolu_01FXCW000001000001", "toolu_01FXCW000001000002"
((CW_INNER_AGENT, CW_INNER_CALL),) = CW_INNER["inner_agents"].items()
(CW_INNER_COMPACT,) = CW_INNER["internal"]
#: A word only the inner agent transcript holds (this file writes it there).
CW_INNER_ONLY_WORD = "cwqinneronlyword"

#: A delete that finds its rows by ``conv_uuid`` alone scans the whole FTS table.
#: ``_delete_messages_of``'s form, ``WHERE rowid = ? AND conv_uuid = ?``, is a rowid lookup.
_DELETE_SCAN = re.compile(
    r"DELETE\s+FROM\s+messages\s+WHERE\b(?![^;]*\browid\s*=)[^;]*\bconv_uuid\b", re.IGNORECASE
)


# ---------------------------------------------------------------------------
# The environment
# ---------------------------------------------------------------------------


class Corpus:
    """Claude Code, Codex, and Cowork trees, a temporary index, and the toggle."""

    def __init__(
        self, root: Path, data_dir: Path, claude_dir: Path, cowork_root: Path
    ) -> None:
        self.root, self.data_dir, self.claude_dir, self.cowork_root = (
            root,
            data_dir,
            claude_dir,
            cowork_root,
        )
        self.index: Any = None

    # -- the toggle ------------------------------------------------------------

    @property
    def prefs(self) -> Path:
        return self.data_dir.parent / "preferences.json"

    def set_toggle(self, value: Any) -> None:
        """Write the toggle as the preferences router does; ``None`` removes the file."""
        if value is None:
            self.prefs.unlink(missing_ok=True)
        else:
            self.write_prefs(
                json.dumps(
                    {"version": 1, "data": {"theme": "dark", TOGGLE_KEY: value}}
                ).encode()
            )

    def write_prefs(self, raw: bytes) -> None:
        self.prefs.write_bytes(raw)
        _bump(self.prefs)  # a reader that caches on mtime must see each write
        _reset_caches()

    # -- the store and the index ----------------------------------------------

    def store(self) -> Any:
        from backend.store import ConversationStore

        _reset_caches()
        return ConversationStore()

    def build(self) -> Any:
        from backend import search_index as si

        self.index = si.SearchIndex(self.data_dir.parent / "search-index.sqlite")
        si._search_index = self.index
        si.build_full_index(self.store(), index=self.index)
        assert self.index.is_ready()
        return self.store()

    def sync_codex(self) -> None:
        """Codex is read from its archive copy (D7): copy the rollouts there first."""
        from backend import config
        from backend.archive_sync import SyncContext
        from backend.sources.registry import get_adapter

        _reset_caches()
        ctx = SyncContext(
            settings=config.get_settings(), reason="cli", lock_timeout_s=10
        )
        get_adapter("CODEX", self.store()).archive_sync(ctx)

    def drift(self) -> None:
        from backend import search_index as si

        si.update_drifted_files(self.store(), index=self.index)

    def hits(
        self, word: str, path: str, mp: pytest.MonkeyPatch, **kw: Any
    ) -> set[tuple[str, str | None, str]]:
        _reset_caches()
        return _locators(_search(self.store(), word, path, mp, **kw))

    def results(
        self, word: str, path: str, mp: pytest.MonkeyPatch, **kw: Any
    ) -> set[tuple[str, str | None]]:
        """Every result, title hits too: a "no hit" answer must hold for titles as well."""
        _reset_caches()
        return {
            (r.conversation_uuid, r.agent_id)
            for r in _search(self.store(), word, path, mp, **kw).results
        }

    def entries(
        self, word: str, path: str, mp: pytest.MonkeyPatch, **kw: Any
    ) -> set[tuple[str, str | None]]:
        return {(s, a) for s, a, _ in self.hits(word, path, mp, **kw)}

    def keys_with_rows(self, like: str) -> set[str]:
        """Every ``conv_uuid`` with ``messages`` or ``conversations`` rows that starts with ``like``."""
        conn = self.index._get_read_conn()
        found = set()
        for table in ("messages", "conversations"):
            found |= {
                r[0]
                for r in conn.execute(
                    f"SELECT DISTINCT conv_uuid FROM {table} WHERE conv_uuid LIKE ?",
                    (like + "%",),
                )
            }
        return found

    def matched_keys(self, word: str, column: str = "body") -> set[str]:
        """Every ``conv_uuid`` whose rows match ``word`` in ``column``, read straight from the index."""
        conn = self.index._get_read_conn()
        return {
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT conv_uuid FROM messages WHERE messages MATCH ?",
                (f'{column}:"{word}"',),
            )
        }

    def rows_of(self, keys: set[str]) -> int:
        conn = self.index._get_read_conn()
        marks = ",".join("?" * len(keys))
        return sum(
            conn.execute(
                f"SELECT COUNT(*) FROM {t} WHERE conv_uuid IN ({marks})", sorted(keys)
            ).fetchone()[0]
            for t in ("messages", "conversations")
        )

    # -- the files ------------------------------------------------------------

    def cc_run(self, run: str) -> Path:
        return (
            self.claude_dir
            / "projects"
            / PROJECT
            / SESSION
            / "subagents"
            / f"agent-{run}.jsonl"
        )

    def cw_dir(self, case: dict[str, Any]) -> Path:
        (audit,) = [
            f
            for f in case["files"]
            if f.endswith(f"local_{case['session']}/audit.jsonl")
        ]
        return self.cowork_root / Path(audit).parent

    def cw_inner(self, name: str) -> Path:
        (rel,) = [f for f in CW_INNER["files"] if f.endswith(f"/{name}")]
        return self.cowork_root / rel


def _bump(path: Path) -> None:
    st = os.stat(fs_path(path))
    os.utime(fs_path(path), ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))


def _reset_caches() -> None:
    from backend import config
    from backend.cache import clear_cache
    from backend.sources.codex import clear_codex_caches
    from backend.store import clear_cowork_summary_cache, invalidate_detail_dict_cache

    config.get_settings.cache_clear()
    clear_cache()
    clear_codex_caches()
    clear_cowork_summary_cache()
    invalidate_detail_dict_cache()


def _stop_drift_timers() -> None:
    """A drift pass that a PATCH queued must not run after the env points back at the real home."""
    from backend import cc_watcher

    for name in ("_drift_timer", "_drift_last_timer"):
        timer = getattr(cc_watcher, name, None)
        if timer is not None:
            timer.cancel()
            if timer.is_alive():
                timer.join(timeout=30)


@pytest.fixture
def corpus(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Corpus]:
    from backend import search_index as si
    from backend import summary_cache as sc

    patch_home(monkeypatch, tmp_path / "home").mkdir()
    root = tmp_path / "c"
    data_dir = root / "explorer" / "conversations"
    data_dir.mkdir(parents=True)
    claude_dir = root / "claude"
    write_tree(claude_dir, tmp_path / "outside")
    codex = root / "codex"
    shutil.copytree(
        fs_path(sg.CHECKED_IN["codex"] / "sessions"), fs_path(codex / "sessions")
    )
    app_dir = root / "desktop"
    cowork_root = app_dir / "local-agent-mode-sessions"
    for deployment in (d for d in sg.CHECKED_IN["cowork"].iterdir() if d.is_dir()):
        # fs_path: the copies pass MAX_PATH under the Windows pytest temp folder.
        shutil.copytree(fs_path(deployment), fs_path(cowork_root / deployment.name))
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLAUDE_DIR", str(claude_dir))
    monkeypatch.setenv("CODEX_HOME", str(codex))
    monkeypatch.setenv("CLAUDE_DESKTOP_APP_DIR", str(app_dir))
    monkeypatch.setenv("CLAUDE_EXPLORER_SEARCH_DRIFT_DEBOUNCE_SEC", "0.05")
    index_path = data_dir.parent / "search-index.sqlite"
    monkeypatch.setattr(si, "default_index_path", lambda: index_path)
    monkeypatch.setattr(sc, "default_index_path", lambda: index_path)
    si.reset_search_index_for_tests()
    sc.reset_summary_cache_for_tests()
    _reset_caches()
    c = Corpus(root, data_dir, claude_dir, cowork_root)
    c.sync_codex()
    try:
        yield c
    finally:
        _stop_drift_timers()
        si.reset_search_index_for_tests()
        sc.reset_summary_cache_for_tests()
        _reset_caches()


# ---------------------------------------------------------------------------
# The reader (H3)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        (None, False),
        (b"", False),
        (b"{not json", False),
        (b"[]", False),
        (b'"on"', False),
        (b'{"version": 1}', False),
        (b'{"version": 1, "data": []}', False),
        (b'{"version": 1, "data": {"theme": "dark"}}', False),
        (json.dumps({"version": 1, "data": {TOGGLE_KEY: "true"}}).encode(), False),
        (json.dumps({"version": 1, "data": {TOGGLE_KEY: 1}}).encode(), False),
        (json.dumps({"version": 1, "data": {TOGGLE_KEY: None}}).encode(), False),
        (json.dumps({"version": 1, "data": {TOGGLE_KEY: [True]}}).encode(), False),
        (json.dumps({"version": 1, "data": {TOGGLE_KEY: False}}).encode(), False),
        (json.dumps({"version": 1, "data": {TOGGLE_KEY: True}}).encode(), True),
    ],
    ids=[
        "missing",
        "empty",
        "bad-json",
        "list-root",
        "string-root",
        "no-data",
        "data-not-object",
        "key-missing",
        "string-true",
        "int-1",
        "null",
        "list",
        "false",
        "true",
    ],
)
def test_the_reader_is_a_strict_boolean_and_off_unless_true(
    corpus: Corpus, raw: bytes | None, want: bool
) -> None:
    if raw is None:
        corpus.set_toggle(None)
    else:
        corpus.write_prefs(raw)
    assert _toggle() is want


def test_the_reader_reads_the_file_at_call_time(corpus: Corpus) -> None:
    corpus.set_toggle(True)
    assert _toggle() is True
    corpus.set_toggle(False)
    assert _toggle() is False
    corpus.set_toggle(None)
    assert _toggle() is False


def test_the_reader_imports_no_server_code() -> None:
    """The MCP bundle reads the toggle too (H3): no FastAPI, Starlette, or router import."""
    code = (
        "import sys\n"
        "import backend.preferences_store\n"
        "bad = [m for m in ('fastapi', 'starlette', 'backend.routers', 'backend.main') if m in sys.modules]\n"
        "assert not bad, bad\n"
    )
    root = Path(__file__).resolve().parents[2]
    subprocess.run([sys.executable, "-c", code], check=True, cwd=root)


# ---------------------------------------------------------------------------
# Toggle off (the default): no internal run in the index or in search (IR4)
# ---------------------------------------------------------------------------


def _internal_keys() -> set[str]:
    return {
        _index_key(SESSION, COMPACT_RUN),
        _index_key(SESSION, ASIDE_RUN),
        CX_COMPACT,
        _index_key(CW2, CW_INNER_COMPACT),
    }


def _user_agents_are_searched(c: Corpus, path: str, mp: pytest.MonkeyPatch) -> None:
    """Precondition of each "no hit" answer: agent transcripts are searched at all."""
    assert c.entries(WORDS["text"], path, mp) == {(SESSION, CUR_AGENT)}


@pytest.mark.parametrize("toggle", [None, False], ids=["no-setting", "off"])
def test_with_the_toggle_off_no_internal_run_is_indexed(
    corpus: Corpus, toggle: bool | None
) -> None:
    corpus.set_toggle(toggle)
    corpus.build()
    assert corpus.rows_of(_internal_keys()) == 0
    # No row under any key holds an internal run's word.
    for word in (CC_INTERNAL_WORD, CX_COMPACT_WORD, "fxcwcompact"):
        assert corpus.matched_keys(word) == set(), word


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize(
    "word",
    [
        pytest.param(CC_INTERNAL_WORD, id="claude-code"),
        # Codex compact threads are rows on main: this changes main (U-f).
        pytest.param(CX_COMPACT_WORD, id="codex"),
        pytest.param("fxcwcompact", id="cowork-inner"),
    ],
)
def test_with_the_toggle_off_search_returns_no_internal_run(
    corpus: Corpus, path: str, word: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus.set_toggle(False)
    corpus.build()
    _user_agents_are_searched(corpus, path, monkeypatch)
    assert corpus.results(word, path, monkeypatch) == set()


@pytest.mark.parametrize("path", PATHS)
def test_the_query_filter_follows_the_toggle_before_the_drift_pass(
    corpus: Corpus, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Index built with the toggle on; the toggle goes off and no drift pass runs yet:
    search already leaves internal runs out (the query filter)."""
    corpus.set_toggle(True)
    corpus.build()
    assert corpus.hits(CC_INTERNAL_WORD, path, monkeypatch) == CC_INTERNAL
    corpus.set_toggle(False)
    for word in (CC_INTERNAL_WORD, CX_COMPACT_WORD, "fxcwcompact"):
        assert corpus.results(word, path, monkeypatch) == set(), word


# ---------------------------------------------------------------------------
# Toggle on: indexed and found, each as its own entry (IR6); off again (IR7)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", PATHS)
def test_with_the_toggle_on_a_full_build_indexes_internal_runs_as_their_own_entries(
    corpus: Corpus, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus.set_toggle(True)
    corpus.build()
    assert corpus.hits(CC_INTERNAL_WORD, path, monkeypatch) == CC_INTERNAL
    assert corpus.entries(CX_COMPACT_WORD, path, monkeypatch) == {(CX_COMPACT, None)}
    assert corpus.entries("fxcwcompact", path, monkeypatch) == {(CW2, CW_INNER_COMPACT)}


def test_turning_the_toggle_on_then_off_adds_then_removes_the_rows_in_one_drift_pass_each(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus.set_toggle(False)
    corpus.build()
    assert corpus.rows_of(_internal_keys()) == 0

    corpus.set_toggle(True)
    corpus.drift()
    assert corpus.hits(CC_INTERNAL_WORD, "fts-snippet", monkeypatch) == CC_INTERNAL
    assert corpus.entries(CX_COMPACT_WORD, "fts-snippet", monkeypatch) == {
        (CX_COMPACT, None)
    }
    assert corpus.entries("fxcwcompact", "fts-snippet", monkeypatch) == {
        (CW2, CW_INNER_COMPACT)
    }

    corpus.set_toggle(False)
    corpus.drift()
    # IR7: the rows are gone from the index, not only filtered out of the answer.
    assert corpus.rows_of(_internal_keys()) == 0
    # The user agents and the sessions keep their rows.
    _user_agents_are_searched(corpus, "fts-snippet", monkeypatch)
    assert corpus.entries(WORDS["session"], "fts-snippet", monkeypatch) == {
        (SESSION, None)
    }


def _wait_for(check: Any, timeout: float = 60.0) -> bool:
    """The drift pass may run on the watcher's debounce thread: poll for its result.

    60 s, not 20: under a full parallel check on a loaded machine, 20 s once ran out.
    The wait ends as soon as the check passes, so a pass costs no more.
    """
    end = time.monotonic() + timeout
    while True:
        if check():
            return True
        if time.monotonic() > end:
            return False
        time.sleep(0.1)


@pytest.mark.parametrize("method", ["patch", "put"])
def test_changing_the_toggle_through_the_preferences_route_starts_a_drift_pass(
    corpus: Corpus, method: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    from backend.main import app

    corpus.set_toggle(False)
    corpus.build()
    client = TestClient(app)
    keys = {_index_key(SESSION, COMPACT_RUN), _index_key(SESSION, ASIDE_RUN)}

    on = getattr(client, method)("/api/preferences", json={"data": {TOGGLE_KEY: True}})
    assert on.status_code == 200, on.text
    # Wait for EVERY internal run: the drift pass writes them one by one, and a search
    # between the two writes found only the first (a CI failure on main).
    assert _wait_for(lambda: all(corpus.rows_of({k}) > 0 for k in keys)), (
        "no drift pass indexed the internal runs"
    )
    assert corpus.hits(CC_INTERNAL_WORD, "fts-snippet", monkeypatch) == CC_INTERNAL

    off = getattr(client, method)(
        "/api/preferences", json={"data": {TOGGLE_KEY: False}}
    )
    assert off.status_code == 200, off.text
    assert _wait_for(lambda: corpus.rows_of(keys) == 0), (
        "no drift pass removed the internal runs"
    )


def test_a_preferences_write_that_keeps_the_toggle_leaves_internal_runs_out(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Guard: another setting's write is no reason to index internal runs."""
    from fastapi.testclient import TestClient

    from backend.main import app

    corpus.set_toggle(None)
    corpus.build()
    assert (
        TestClient(app)
        .patch("/api/preferences", json={"data": {"theme": "light"}})
        .status_code
        == 200
    )
    corpus.drift()
    assert corpus.hits(CC_INTERNAL_WORD, "fts-snippet", monkeypatch) == set()


# ---------------------------------------------------------------------------
# load_for_index and owner_of (H4)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("run", "kind"), [(COMPACT_RUN, "compact"), (ASIDE_RUN, "aside_question")]
)
def test_owner_of_names_the_session_of_an_internal_run(
    corpus: Corpus, run: str, kind: str
) -> None:
    owner = _owner_of_internal(corpus.cc_run(run))
    assert owner is not None
    session_file, agent = owner
    assert Path(session_file).name == f"{SESSION}.jsonl"
    assert (agent.agent_id, agent.is_internal, agent.internal_kind) == (run, True, kind)


def test_owner_of_still_names_the_session_of_a_user_agent(corpus: Corpus) -> None:
    """Guard: the internal-run change keeps user agents."""
    from backend.cc_subagents import owner_of

    owner = owner_of(corpus.cc_run(CUR_AGENT))
    assert (
        owner is not None
        and owner[1].agent_id == CUR_AGENT
        and not owner[1].is_internal
    )


@pytest.mark.parametrize("run", [COMPACT_RUN, ASIDE_RUN])
def test_load_for_index_reads_an_internal_run_as_an_agent_of_its_owner(
    corpus: Corpus, run: str
) -> None:
    corpus.set_toggle(True)
    conv = _load_for_index(corpus.store(), corpus.cc_run(run))
    assert conv is not None
    assert (conv["uuid"], conv.get("agent_id")) == (SESSION, run)


@pytest.mark.parametrize("run", [COMPACT_RUN, ASIDE_RUN])
def test_with_the_toggle_off_load_for_index_never_reads_an_internal_run_as_a_session(
    corpus: Corpus, run: str
) -> None:
    """Off: nothing, or the agent of its owner; never a conversation of its own (H4)."""
    corpus.set_toggle(False)
    conv = _load_for_index(corpus.store(), corpus.cc_run(run))
    assert conv is None or (conv["uuid"], conv.get("agent_id")) == (SESSION, run)


# ---------------------------------------------------------------------------
# Codex review, guardian, and memory threads stay rows (Q3, U-j)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("toggle", [None, False, True], ids=["no-setting", "off", "on"])
@pytest.mark.parametrize(
    ("thread", "word"), list(CX_ROWS.items()), ids=list(CX_ROWS.values())
)
def test_codex_review_guardian_and_memory_threads_are_searchable_whatever_the_toggle(
    corpus: Corpus,
    path: str,
    toggle: bool | None,
    thread: str,
    word: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    corpus.set_toggle(toggle)
    corpus.build()
    # Membership: a word also prefixes longer fixture words (fxcxreview, fxcxreview170).
    assert (thread, None) in corpus.entries(word, path, monkeypatch)


# ---------------------------------------------------------------------------
# The archive copy ignores the toggle (P1-06, guard)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("toggle", [False, True], ids=["off", "on"])
def test_the_archive_keeps_internal_runs_after_the_toggle_removed_them_from_the_index(
    corpus: Corpus, toggle: bool
) -> None:
    from backend import config
    from backend.archive_sync import SyncContext, archive_roots
    from backend.sources.registry import get_adapter

    corpus.set_toggle(not toggle)
    corpus.build()
    corpus.set_toggle(toggle)
    corpus.drift()
    store = corpus.store()
    ctx = SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=10)
    get_adapter("CLAUDE_CODE", store).archive_sync(ctx)
    get_adapter("CLAUDE_COWORK", store).archive_sync(ctx)

    (cc_root,) = archive_roots(corpus.data_dir, "claude-code")
    for run in (COMPACT_RUN, ASIDE_RUN):
        live = corpus.cc_run(run)
        copy = cc_root / live.relative_to(corpus.claude_dir)
        assert fs_path(copy).read_bytes() == fs_path(live).read_bytes(), (
            f"{run} is not in the archive"
        )
    (cw_root,) = archive_roots(corpus.data_dir, "cowork")
    live = corpus.cw_inner(f"agent-{CW_INNER_COMPACT}.jsonl")
    assert (
        fs_path(cw_root / live.relative_to(corpus.cowork_root)).read_bytes()
        == fs_path(live).read_bytes()
    )


# ---------------------------------------------------------------------------
# Cowork: one entry per agent (the user's decision, 2026-12-02)
# ---------------------------------------------------------------------------


def _rewrite_audit(session_dir: Path, edit: Any) -> None:
    """Rewrite ``audit.jsonl`` line by line; ``edit(line)`` returns the new line, or None to drop it."""
    audit = session_dir / "audit.jsonl"
    lines = fs_path(audit).read_text(encoding="utf-8").splitlines()
    kept = [e for e in (edit(line) for line in lines) if e is not None]
    fs_path(audit).write_text("".join(f"{line}\n" for line in kept), encoding="utf-8")
    _bump(audit)


def _inner_only(c: Corpus) -> None:
    """Make CW2's agent an inner-only agent with a word that only its inner transcript holds.

    Its inline rows leave ``audit.jsonl`` (the call and its result stay), so the
    agent's transcript is the inner file, whichever way the index keys it.
    """
    _rewrite_audit(
        c.cw_dir(CW_INNER),
        lambda line: (
            None
            if json.loads(line).get("parent_tool_use_id") == CW_INNER_CALL
            else line
        ),
    )
    inner = c.cw_inner(f"agent-{CW_INNER_AGENT}.jsonl")
    fs_path(inner).write_text(
        fs_path(inner)
        .read_text(encoding="utf-8")
        .replace("fxcwinneragent", CW_INNER_ONLY_WORD),
        encoding="utf-8",
    )
    _bump(inner)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize(
    ("word", "call"),
    [("fxcwagent", CW_AGENT_CALL), ("fxcwtask", CW_TASK_CALL)],
    ids=["agent-call", "task-call"],
)
def test_a_hit_in_inline_subagent_rows_gives_the_agent_locator(
    corpus: Corpus, path: str, word: str, call: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tools off: the main stream holds the word only in the call's tool_result."""
    corpus.build()
    assert corpus.entries(word, path, monkeypatch, tools=False) == {(CW1, call)}


@pytest.mark.parametrize("path", PATHS)
def test_an_inline_agent_hit_names_its_session(
    corpus: Corpus, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus.build()
    _reset_caches()
    resp = _search(corpus.store(), "fxcwagent", path, monkeypatch, tools=False)
    (result,) = resp.results
    assert (result.conversation_uuid, result.agent_id) == (CW1, CW_AGENT_CALL)
    assert result.conversation_name == "Fixture Cowork inline subagents"
    assert result.agent_description == "Group the notes by topic"


@pytest.mark.parametrize("path", PATHS)
def test_the_cowork_main_stream_stays_searchable_as_the_session(
    corpus: Corpus, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Guard: the session's own words stay on the session entry."""
    corpus.build()
    assert corpus.entries("fxcwroot", path, monkeypatch) == {(CW1, None)}


@pytest.mark.parametrize("path", PATHS)
def test_a_hit_in_an_inner_transcript_gives_the_agent_locator(
    corpus: Corpus, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _inner_only(corpus)
    corpus.build()
    assert corpus.entries(CW_INNER_ONLY_WORD, path, monkeypatch) == {
        (CW2, CW_INNER_AGENT)
    }


def test_the_session_entry_no_longer_holds_the_agent_rows(corpus: Corpus) -> None:
    """No row of the session's own key holds a word that only subagent rows write."""
    corpus.build()
    for word, call in (("fxcwagent", CW_AGENT_CALL), ("fxcwtask", CW_TASK_CALL)):
        # body_text: the text without tool blocks (the main stream has the word only in a tool_result).
        assert corpus.matched_keys(word, "body_text") == {_index_key(CW1, call)}, word


@contextmanager
def _delete_scans(index: Any) -> Iterator[list[str]]:
    """Collect each ``DELETE FROM messages WHERE ... conv_uuid`` that the index's writer runs."""
    sql: list[str] = []
    index._write_conn.set_trace_callback(sql.append)
    scans: list[str] = []
    try:
        yield scans
    finally:
        index._write_conn.set_trace_callback(None)
        scans.extend(s for s in sql if _DELETE_SCAN.search(s))


def test_a_changed_audit_replaces_every_entry_of_the_file_with_no_orphan(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus.build()
    assert corpus.keys_with_rows(CW1) == {
        CW1,
        _index_key(CW1, CW_AGENT_CALL),
        _index_key(CW1, CW_TASK_CALL),
    }

    # The Task call leaves the file; the Agent's reply changes its word.
    _rewrite_audit(
        corpus.cw_dir(CW_INLINE),
        lambda line: (
            None
            if CW_TASK_CALL in line
            else line.replace("fxcwagent", "cwqchangedword")
        ),
    )
    with _delete_scans(corpus.index) as scans:
        corpus.drift()

    assert corpus.keys_with_rows(CW1) == {CW1, _index_key(CW1, CW_AGENT_CALL)}
    assert corpus.hits("fxcwagent", "fts-snippet", monkeypatch) == set()
    assert corpus.hits("fxcwtask", "fts-snippet", monkeypatch) == set()
    assert corpus.entries(
        "cwqchangedword", "fts-snippet", monkeypatch, tools=False
    ) == {(CW1, CW_AGENT_CALL)}
    assert corpus.entries("fxcwroot", "fts-snippet", monkeypatch) == {(CW1, None)}
    assert scans == []


def test_a_deleted_audit_removes_every_entry_of_the_file(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus.build()
    assert len(corpus.keys_with_rows(CW1)) == 3

    fs_path(corpus.cw_dir(CW_INLINE) / "audit.jsonl").unlink()
    with _delete_scans(corpus.index) as scans:
        corpus.drift()

    assert corpus.keys_with_rows(CW1) == set()
    for word in ("fxcwroot", "fxcwagent", "fxcwtask"):
        assert corpus.hits(word, "fts-snippet", monkeypatch) == set(), word
    assert scans == []
    # The other Cowork session keeps its entries.
    assert corpus.entries("fxcwinnerroot", "fts-snippet", monkeypatch) >= {(CW2, None)}


def test_a_deleted_inner_transcript_removes_only_its_agent_entry(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    _inner_only(corpus)
    corpus.build()
    assert corpus.entries(CW_INNER_ONLY_WORD, "fts-snippet", monkeypatch) == {
        (CW2, CW_INNER_AGENT)
    }

    fs_path(corpus.cw_inner(f"agent-{CW_INNER_AGENT}.jsonl")).unlink()
    with _delete_scans(corpus.index) as scans:
        corpus.drift()

    assert corpus.hits(CW_INNER_ONLY_WORD, "fts-snippet", monkeypatch) == set()
    assert corpus.entries("fxcwinnerroot", "fts-snippet", monkeypatch) >= {(CW2, None)}
    assert scans == []


@pytest.mark.parametrize("path", PATHS)
def test_claude_code_agent_hits_keep_their_locator(
    corpus: Corpus, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Guard: the Cowork change leaves Claude Code agents as they are (#96)."""
    corpus.build()
    _user_agents_are_searched(corpus, path, monkeypatch)
