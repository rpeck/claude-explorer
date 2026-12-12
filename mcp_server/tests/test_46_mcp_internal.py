"""P1-28b: internal runs in the MCP tools follow the one toggle (issue #46).

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §0 U-f, §3 P1-28,
§5 IR6, §8.1, §9 H2, H4, Q1; contract ``PLANS/contracts/46-phase1/sources.md``.

The toggle is ``includeInternalRuns`` in ``preferences.json``, read at every
tool call, off by default. Internal runs are ``acompact-*`` (``compact``) and
``aside_question-*`` (``aside_question``) runs, also inside a Cowork session.

* **On:** ``get_session_outline`` of a session adds ``internal_runs``, a list
  of ``{agent_id, internal_kind, ...}``; ``get_messages``,
  ``get_session_outline``, and ``export_session`` take a run's ``agent_id``; a
  search hit of ``list_sessions`` has the session's ``uuid`` and the run's
  ``agent_id``. Nothing else changes: no new row, and an id that is not an
  internal run answers as before.
* **Off:** no ``internal_runs`` key, and a run's ``agent_id`` is not found.
* **A flip in one process** takes effect at the next call, in both directions.
  The outline cache (``cache.v2.db``) never serves the other state's answer.

Synthetic data only: the checked-in sets of
``backend/tests/fixtures/subagents_gen.py``.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from backend.long_paths import fs_path
from backend.tests._platform_home import patch_home
from backend.tests.fixtures import subagents_gen as sg
from backend.tests.test_search_all_sources import use_path
from mcp_server.tests.conftest import McpFixture

CASES = {
    tree: {c["name"]: c for c in json.loads((folder / "cases.json").read_text(encoding="utf-8"))}
    for tree, folder in sg.CHECKED_IN.items()
}
ONLY, MIXED, GHOST = (CASES["claude"][n] for n in ("internal_only", "internal_mixed", "ghost"))
COWORK = CASES["cowork"]["cw_inner_transcripts"]
CODEX_COMPACT_WORD = "fxcxcompact"


@dataclass(frozen=True)
class Run:
    """An internal run, and a word that only its own answer holds."""

    session: str
    agent_id: str
    kind: str
    word: str


def _run(case: dict[str, Any], prefix: str, kind: str, word: str) -> Run:
    (agent_id,) = [a for a in case["internal"] if a.startswith(prefix)]
    return Run(case["session"], agent_id, kind, word)


CC_COMPACT = _run(MIXED, "acompact-", "compact", "fxcompact11")
CC_ASIDE = _run(MIXED, "aside_question-", "aside_question", "fxaside11")
CW_COMPACT = _run(COWORK, "acompact-", "compact", "fxcwcompact")
CC_RUNS = [pytest.param(CC_COMPACT, id="cc-compact"), pytest.param(CC_ASIDE, id="cc-aside")]
CW_RUN = pytest.param(CW_COMPACT, id="cowork-compact")

#: A regular agent of the mixed session.
(AGENT,) = MIXED["agents"]
READERS = ("get_session_outline", "get_messages", "export_session")

# ---------------------------------------------------------------------------
# The environment
# ---------------------------------------------------------------------------


def _prefs(value: Any) -> bytes:
    return json.dumps({"version": 1, "data": {"theme": "dark", "includeInternalRuns": value}}).encode()


class Corpus:
    def __init__(self, root: Path, desktop: str) -> None:
        self.root, self.desktop = root, desktop

    @property
    def project(self) -> Path:
        return self.root / "claude" / "projects" / sg.PROJECT

    def set_toggle(self, on: bool) -> None:
        """As the preferences route writes it. No cache is cleared: a running server clears none."""
        self.write_prefs(_prefs(on))

    def write_prefs(self, raw: bytes) -> None:
        (self.root / "preferences.json").write_bytes(raw)

    def drift(self) -> None:
        """The watcher's drift pass: MCP runs none."""
        from backend import search_index as si
        from backend.store import ConversationStore

        call("list_projects")  # the archive copy that Codex is read from
        index = si.get_search_index()
        assert index is not None
        if not index.is_ready():
            si.build_full_index(ConversationStore(), index=index)
        si.update_drifted_files(ConversationStore(), index=index)

    def write_run(self, session: str, agent_id: str, rows: list[dict[str, Any]]) -> None:
        path = self.project / session / "subagents" / f"agent-{agent_id}.jsonl"
        fs_path(path).write_bytes(sg.jsonl(rows))

    def rows(self, session: str, agent_id: str | None = None) -> list[dict[str, Any]]:
        path = self.project / f"{session}.jsonl"
        if agent_id:
            path = self.project / session / "subagents" / f"agent-{agent_id}.jsonl"
        return [json.loads(line) for line in fs_path(path).read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def corpus(mcp_data: McpFixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Corpus]:
    from backend import config
    from backend import search_index as si
    from backend import summary_cache as sc
    from mcp_server import server

    patch_home(monkeypatch, tmp_path / "home").mkdir()
    for source, dest in (
        (sg.CHECKED_IN["claude"] / "projects", tmp_path / "claude" / "projects"),
        (sg.CHECKED_IN["codex"] / "sessions", tmp_path / "codex" / "sessions"),
        (sg.CHECKED_IN["cowork"], tmp_path / "desktop_app" / "local-agent-mode-sessions"),
    ):
        shutil.copytree(fs_path(source), fs_path(dest), dirs_exist_ok=True)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setattr(sc, "default_index_path", si.default_index_path)
    config.get_settings.cache_clear()
    server.reset_archive_sync_for_tests()
    try:
        yield Corpus(tmp_path, mcp_data.add_desktop_session("desktop-chat"))
    finally:
        server.reset_archive_sync_for_tests()


def call(name: str, **kwargs: Any) -> Any:
    from mcp_server import server

    fn = getattr(server, name)
    return getattr(fn, "fn", fn)(**kwargs)


def outline(session: str, agent_id: str | None = None) -> dict[str, Any]:
    return call("get_session_outline", conversation_id=session, agent_id=agent_id)


def listed(session: str) -> list[tuple[str, str]]:
    runs = outline(session)["internal_runs"]
    assert isinstance(runs, list)
    return sorted((r["agent_id"], r["internal_kind"]) for r in runs)


def hits(word: str) -> list[tuple[str, str | None]]:
    return [(s["uuid"], s["agent_id"]) for s in call("list_sessions", query=word)["sessions"]]


def kinds_of(case: dict[str, Any]) -> list[tuple[str, str]]:
    return sorted((a, "compact" if a.startswith("acompact-") else "aside_question") for a in case["internal"])


# ---------------------------------------------------------------------------
# Off
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [None, _prefs(False), _prefs("true"), _prefs(1), b"{not json"],
    ids=["missing", "false", "string", "int", "bad-json"],
)
def test_off_the_outline_is_as_before(corpus: Corpus, raw: bytes | None) -> None:
    if raw is not None:
        corpus.write_prefs(raw)
    assert set(outline(MIXED["session"])) == {
        "conversation_id", "session_id", "agent_id", "agent_description", "name", "model", "source", "project",
        "message_count", "created_at", "updated_at", "start_position", "next_position", "messages",
    }
    for session in (COWORK["session"], CASES["codex"]["cx_root"]["thread"], corpus.desktop):
        assert "internal_runs" not in outline(session), session
    assert "internal_runs" not in outline(MIXED["session"], AGENT)


@pytest.mark.parametrize("tool", READERS)
@pytest.mark.parametrize("run", [
    *CC_RUNS,
    # Today a Cowork run opens whatever the toggle says: ``read_cowork_agent`` ignores ``is_internal``.
    pytest.param(CW_COMPACT, id="cowork-compact"),
])
def test_off_an_internal_run_is_not_found(corpus: Corpus, tool: str, run: Run) -> None:
    call(tool, conversation_id=run.session)  # the session itself opens
    with pytest.raises(ValueError, match="not found"):
        call(tool, conversation_id=run.session, agent_id=run.agent_id)


@pytest.mark.parametrize("path", ["fts-snippet", "linear"])
def test_off_the_search_finds_no_internal_run_before_any_drift_pass(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """The index still holds the runs' rows: MCP runs no drift pass (plan §9 H2)."""
    words = [r.word for r in (CC_COMPACT, CC_ASIDE, CW_COMPACT)] + [CODEX_COMPACT_WORD]
    corpus.set_toggle(True)
    corpus.drift()
    use_path(path, monkeypatch)
    assert all(hits(w) for w in words)
    corpus.set_toggle(False)
    assert {w: hits(w) for w in words} == {w: [] for w in words}


# ---------------------------------------------------------------------------
# On: the listing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("case", [ONLY, MIXED, COWORK], ids=["internal-only", "mixed", "cowork"])
def test_on_the_outline_lists_the_internal_runs_of_the_session(corpus: Corpus, case: dict[str, Any]) -> None:
    corpus.set_toggle(True)
    assert listed(case["session"]) == kinds_of(case)


@pytest.mark.parametrize("case", [MIXED, COWORK], ids=["claude-code", "cowork"])
def test_on_the_outline_changes_in_nothing_else(corpus: Corpus, case: dict[str, Any]) -> None:
    off = outline(case["session"])
    corpus.set_toggle(True)
    on = outline(case["session"])
    on.pop("internal_runs")
    assert on == off


def test_on_a_session_without_internal_runs_lists_none(corpus: Corpus) -> None:
    """Codex review, guardian, and memory threads are rows, never internal runs (Q3, U-j)."""
    corpus.set_toggle(True)
    sessions = [c["thread"] for c in CASES["codex"].values()]
    sessions += [GHOST["session"], CASES["cowork"]["cw_inline_subagents"]["session"], corpus.desktop]
    assert {s: outline(s).get("internal_runs", []) for s in sessions} == {s: [] for s in sessions}


def test_on_a_run_that_starts_later_is_listed(corpus: Corpus) -> None:
    """The session file does not change, so its cached outline stays fresh: the list must not."""
    session = MIXED["session"]
    corpus.set_toggle(True)
    assert listed(session) == kinds_of(MIXED)
    late = "aside_question-46000000000000ff"
    rows = [{**r, "agentId": late} for r in corpus.rows(session, CC_ASIDE.agent_id)]
    corpus.write_run(session, late, rows)
    assert listed(session) == sorted([*kinds_of(MIXED), (late, "aside_question")])


# ---------------------------------------------------------------------------
# On: reading a run
# ---------------------------------------------------------------------------

#: Today a Cowork run opens whatever the toggle says, so its case has no mark here.
READ_CASES = [*CC_RUNS, CW_RUN]


@pytest.mark.parametrize("run", READ_CASES)
def test_on_the_outline_of_a_run_leads_to_its_messages(corpus: Corpus, run: Run) -> None:
    corpus.set_toggle(True)
    out = outline(run.session, run.agent_id)
    assert (out["conversation_id"], out["agent_id"]) == (run.session, run.agent_id)
    assert out["message_count"] == len(out["messages"]) == 2
    (entry,) = [m for m in out["messages"] if run.word in m["summary"]]
    for key in ({"positions": [entry["position"]]}, {"message_uuids": [entry["message_uuid"]]}):
        (msg,) = call("get_messages", conversation_id=run.session, agent_id=run.agent_id, **key)
        assert msg["uuid"] == entry["message_uuid"] and run.word in msg["text"], key


@pytest.mark.parametrize("run", READ_CASES)
def test_on_get_messages_gives_the_run_and_not_the_session(corpus: Corpus, run: Run) -> None:
    corpus.set_toggle(True)
    msgs = call("get_messages", conversation_id=run.session, agent_id=run.agent_id)
    assert len(msgs) == 2 and run.word in msgs[-1]["text"]
    assert run.word not in str(call("get_messages", conversation_id=run.session))


@pytest.mark.parametrize("run", READ_CASES)
def test_on_export_session_gives_the_run_and_not_the_session(corpus: Corpus, run: Run) -> None:
    corpus.set_toggle(True)
    assert run.word in call("export_session", conversation_id=run.session, agent_id=run.agent_id)
    assert run.word not in call("export_session", conversation_id=run.session)


def test_on_the_archive_serves_the_runs_without_the_live_files(corpus: Corpus, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend import config
    from backend.store import ConversationStore
    from backend.write_gate import run_archive_syncs
    from mcp_server import server

    run_archive_syncs(ConversationStore(), "cli", 10)  # MCP itself copies no Claude Code files
    # The live files are gone: a new process with an empty Claude Code folder.
    (corpus.root / "claude-empty" / "projects").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_DIR", str(corpus.root / "claude-empty"))
    config.get_settings.cache_clear()
    server._settings = server._store = None
    corpus.set_toggle(True)
    assert outline(MIXED["session"])["message_count"] == 4  # the archive serves the session itself
    assert listed(MIXED["session"]) == kinds_of(MIXED)
    assert CC_COMPACT.word in str(
        call("get_messages", conversation_id=MIXED["session"], agent_id=CC_COMPACT.agent_id))


# ---------------------------------------------------------------------------
# On: the search (IR6)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["fts-snippet", "linear"])
@pytest.mark.parametrize("run", [*CC_RUNS, CW_RUN])
def test_on_a_search_hit_names_the_session_and_the_run(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch, run: Run, path: str
) -> None:
    corpus.set_toggle(True)
    corpus.drift()
    use_path(path, monkeypatch)
    (entry,) = call("list_sessions", query=run.word)["sessions"]
    assert (entry["uuid"], entry["agent_id"], entry["match_count"]) == (run.session, run.agent_id, 1)


@pytest.mark.parametrize("run", READ_CASES)
def test_on_a_search_hit_opens_in_get_messages(corpus: Corpus, run: Run) -> None:
    """IR6: one drift pass, then a word in a compaction summary leads to the run."""
    corpus.set_toggle(True)
    corpus.drift()
    (entry,) = call("list_sessions", query=run.word)["sessions"]
    msgs = call("get_messages", conversation_id=entry["uuid"], agent_id=entry["agent_id"])
    assert run.word in str(msgs)


# ---------------------------------------------------------------------------
# On: what must not change
# ---------------------------------------------------------------------------


def test_the_lists_without_a_query_gain_only_the_codex_compact_thread(corpus: Corpus) -> None:
    """A Claude Code or Cowork run is never a row of its own. A Codex compact thread
    is an internal run with its own thread, so the toggle decides its row (Q1)."""
    thread = CASES["codex"]["cx_compact"]["thread"]

    def lists() -> tuple[Any, int]:
        return call("list_sessions", limit=100), sum(p["session_count"] for p in call("list_projects"))

    off, off_count = lists()
    corpus.set_toggle(True)
    on, on_count = lists()
    assert thread not in {s["uuid"] for s in off["sessions"]}
    assert [s for s in on["sessions"] if s["uuid"] != thread] == off["sessions"]
    assert (on["total"], on_count) == (off["total"] + 1, off_count + 1)
    assert on["total"] == len(on["sessions"])  # the page holds every row


@pytest.mark.parametrize("tool", READERS)
def test_on_a_regular_agent_reads_as_before(corpus: Corpus, tool: str) -> None:
    off = call(tool, conversation_id=MIXED["session"], agent_id=AGENT)
    corpus.set_toggle(True)
    on = call(tool, conversation_id=MIXED["session"], agent_id=AGENT)
    if tool == "get_session_outline":
        on.pop("internal_runs", None)  # the contract fixes the key only for a session
    assert on == off


@pytest.mark.parametrize("tool", READERS)
@pytest.mark.parametrize(
    ("session", "agent_id"),
    [
        (GHOST["session"], GHOST["ghosts"][0]),  # the agent route opens a ghost; MCP does not
        (GHOST["session"], CC_COMPACT.agent_id),
        (MIXED["session"], "acompact-46ffffffffffffff"),
        (MIXED["session"], f"../subagents/agent-{CC_COMPACT.agent_id}"),
    ],
    ids=["ghost", "run-of-another-session", "unknown-run", "path"],
)
def test_on_any_other_id_stays_an_error(corpus: Corpus, tool: str, session: str, agent_id: str) -> None:
    corpus.set_toggle(True)
    call(tool, conversation_id=session)
    with pytest.raises(ValueError):
        call(tool, conversation_id=session, agent_id=agent_id)


# ---------------------------------------------------------------------------
# A flip in one process, and the outline cache
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("flips", [(False, True, False, True), (True, False, True, False)],
                         ids=["off-first", "on-first"])
@pytest.mark.parametrize("run", [CC_RUNS[0], CW_RUN])
def test_a_flip_takes_effect_at_the_next_call_of_every_tool(
    corpus: Corpus, run: Run, flips: tuple[bool, ...]
) -> None:
    corpus.set_toggle(True)
    corpus.drift()  # the only pass: the query follows the toggle without one

    def opens(tool: str) -> bool:
        try:
            return run.word in str(call(tool, conversation_id=run.session, agent_id=run.agent_id))
        except ValueError:
            return False

    sessions = []
    for on in flips:
        corpus.set_toggle(on)
        for _ in range(2):  # the second answer comes from cache.v2.db
            out = outline(run.session)
            got = {tool: opens(tool) for tool in READERS}
            got["internal_runs"] = run.agent_id in [r["agent_id"] for r in out.pop("internal_runs")] \
                if "internal_runs" in out else False
            got["list_sessions"] = (run.session, run.agent_id) in hits(run.word)
            assert got == dict.fromkeys(got, on), on
            sessions.append(out)
    assert (corpus.root / "cache.v2.db").exists()
    assert sessions == [sessions[0]] * len(sessions)


def test_the_outline_of_a_run_that_copies_session_rows_leaves_the_session_outline_whole(corpus: Corpus) -> None:
    """A compaction starts from a copy of the conversation, so both files can hold
    one message uuid, which is the primary key of ``message_summaries``. The outline
    of the run (toggle on) must not take rows out of the session's (toggle off)."""
    session, run = MIXED["session"], CC_COMPACT.agent_id
    copied = [{**r, "isSidechain": True, "agentId": run} for r in corpus.rows(session)]
    corpus.write_run(session, run, copied + corpus.rows(session, run))
    before = outline(session)
    corpus.set_toggle(True)
    of_run = outline(session, run)
    assert {m["message_uuid"] for m in before["messages"]} < {m["message_uuid"] for m in of_run["messages"]}
    assert len(of_run["messages"]) == of_run["message_count"]
    corpus.set_toggle(False)
    assert outline(session) == before
    corpus.set_toggle(True)
    assert outline(session, run) == of_run
