"""Issue #46 Phase 1, P1-10: the cache and the list path.

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-10, §5 IR1
and CX4, §9 H8, §10; the old test cases C1, C2, C4, C5, D6, and A4 (count
part) (``ff1a9422:PLANS/2026.10.24-subagent-viewer-test-cases.md``); the
contract ``PLANS/contracts/46-phase1/models.md`` §3.3.

What P1-10 must do:

* ``subagent_count`` and ``internal_run_count`` on every Claude Code and Codex
  list row (``0`` is in the JSON; absent means unknown). ``subagent_count``
  counts current, legacy, and workflow transcripts; ``internal_run_count``
  counts ``acompact-*`` and ``aside_question-*`` (Codex: compact threads).
* A membership and evidence cache in ``summary_cache``: a warm list opens no
  agent file (no transcript, meta, or journal), and every kind of change shows
  on the next read (C2).
* No per-request legacy scan (today ``build_agent_index_with_summaries``
  opens every legacy ``agent-*.jsonl`` on every list).
* A ``LOGIC_VERSION`` bump, so an old cache is wiped at startup (C5).
* ``include_subagents=true`` from the new discovery: current, legacy, and
  workflow agents in the old ``SubagentSummary`` shape; never internal runs.

Read spies and counters only, no timings. Synthetic data only: the checked-in
``fixtures/subagents`` and ``fixtures/codex_subagents`` sets, copied to a
temporary folder. Every assumed name is in the accessor block below, so the
combine adapts one place.

Not covered here: the cold path's "legacy discovery reads only file heads"
byte count (C4), and C2's "caller transcript read lazily" case (it needs the
``?resolve=`` route, P1-13).
"""

from __future__ import annotations

import builtins
import io
import json
import os
import shutil
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import orjson
import pytest
from fastapi.testclient import TestClient

from backend.long_paths import display_path, fs_path
from backend.tests._platform_home import patch_home
from backend.tests.fixtures import subagents_gen as gen

CC_FIXTURES = gen.CHECKED_IN["claude"]
CX_FIXTURES = gen.CHECKED_IN["codex"]
CASES = {c["name"]: c for c in json.loads((CC_FIXTURES / "cases.json").read_text())}
AGENT_LAYOUTS = {"current", "legacy", "workflow"}
T0 = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)

CX = "019ac460-0000-7000-8000-0000000046a"
CX_ROOT, CX_CHILD, CX_FORK = f"{CX}0", f"{CX}1", f"{CX}3"


# ---------------------------------------------------------------------------
# Accessors: the one place that knows the assumed names
# ---------------------------------------------------------------------------

#: The wire names of the two counts (models.md §3.3).
COUNT_KEYS = ("subagent_count", "internal_run_count")

#: ``claude_code_reader.LOGIC_VERSION`` on ``main`` before P1-10 (c9dc372b).
#: P1-10 must bump it, so an old cache is wiped at startup.
OLD_LOGIC_VERSION = "9da550936c11d95e"


def _list(client: TestClient, **params: Any) -> dict[str, dict[str, Any]]:
    """``GET /api/conversations``: ``{uuid: row JSON}``."""
    r = client.get("/api/conversations", params=params)
    assert r.status_code == 200, r.text
    return {row["uuid"]: row for row in r.json()}


def _counts(row: dict[str, Any]) -> tuple[Any, Any]:
    return tuple(row.get(k) for k in COUNT_KEYS)  # type: ignore[return-value]


def _agent_ids(row: dict[str, Any]) -> list[str]:
    """The ``include_subagents`` ids, sorted, duplicates kept."""
    return sorted(a["agent_id"] for a in row.get("subagents") or [])


def _agent_name(row: dict[str, Any], agent_id: str) -> str:
    # Old shape (main's read_agent_summary_fast): the first user message.
    return next(a["name"] for a in row["subagents"] if a["agent_id"] == agent_id)


def _logic_version() -> str:
    from backend.claude_code_reader import LOGIC_VERSION

    return LOGIC_VERSION


def _cache_db() -> Path:
    from backend import summary_cache

    return summary_cache.default_index_path()


def _startup_wipe() -> None:
    """What the lifespan does at startup (``backend/main.py``)."""
    from backend.summary_cache import get_summary_cache

    cache = get_summary_cache()
    assert cache is not None
    cache.clear_on_logic_mismatch(_logic_version())


def _stored_logic_version() -> str | None:
    from backend.summary_cache import get_summary_cache

    cache = get_summary_cache()
    assert cache is not None
    return cache.get_logic_version()


def _drop_in_process_caches() -> None:
    """A process restart, as far as the known in-memory caches go."""
    from backend import cc_subagents
    from backend import summary_cache as sc
    from backend.cache import get_conversation_cache

    sc.reset_summary_cache_for_tests()
    getattr(cc_subagents, "_legacy_owner_cache", {}).clear()
    get_conversation_cache().clear()


def _graph(session_file: Path) -> Any:
    from backend.cc_subagent_graph import build_graph

    return build_graph(session_file)


def _deliver_event(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A watchdog event for ``path``; the debounced drift pass runs inline."""
    from backend import cc_watcher

    monkeypatch.setattr(cc_watcher, "_schedule_drift", lambda _p: cc_watcher._event_drift_pass())
    cc_watcher._build_projects_event_handler().on_modified(
        SimpleNamespace(is_directory=False, src_path=str(path))
    )


def _backstop() -> None:
    from backend import cc_watcher

    cc_watcher.scan_once()


# ---------------------------------------------------------------------------
# Environments
# ---------------------------------------------------------------------------


@pytest.fixture
def cc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    """A copy of the Claude Code fixture set as ``CLAUDE_DIR``; ``.client`` lists it."""
    from backend import config
    from backend.cache import get_conversation_cache
    from backend.main import app

    patch_home(monkeypatch, tmp_path / "home")
    claude = tmp_path / "claude"
    shutil.copytree(fs_path(CC_FIXTURES), fs_path(claude))
    data_dir = tmp_path / "explorer" / "conversations"
    data_dir.mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLAUDE_DIR", str(claude))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "no-codex"))
    config.get_settings.cache_clear()
    get_conversation_cache().clear()
    try:
        yield SimpleNamespace(claude=claude, data_dir=data_dir, client=TestClient(app))
    finally:
        get_conversation_cache().clear()
        config.get_settings.cache_clear()


def _session_file(claude: Path, name: str) -> Path:
    c = CASES[name]
    return claude / "projects" / c["project"] / f"{c['session']}.jsonl"


def _uuid(name: str) -> str:
    return CASES[name]["session"]


def _expected(case: dict[str, Any]) -> tuple[int, int]:
    """The manifest's counts: agent transcripts (no ghosts, no unknown layout), internal runs."""
    return (sum(v in AGENT_LAYOUTS for v in case["agents"].values()), len(case["internal"]))


def _cc_list(cc: SimpleNamespace, **params: Any) -> dict[str, dict[str, Any]]:
    return _list(cc.client, source="CLAUDE_CODE", **params)


@contextmanager
def open_spy() -> Iterator[list[Path]]:
    """Record the real path of every file opened through ``open``/``io.open``/``os.open``."""
    seen: list[Path] = []
    real_open, real_io_open, real_os_open = builtins.open, io.open, os.open

    def note(target: Any) -> None:
        if isinstance(target, (str, bytes, os.PathLike)):
            # Windows opens through fs_path (``\\?\C:\...``): compare the normal form.
            seen.append(Path(os.path.realpath(display_path(os.fsdecode(target)))))

    def spy_open(file: Any, *a: Any, **kw: Any) -> Any:
        note(file)
        return real_open(file, *a, **kw)

    def spy_io_open(file: Any, *a: Any, **kw: Any) -> Any:
        note(file)
        return real_io_open(file, *a, **kw)

    def spy_os_open(path: Any, *a: Any, **kw: Any) -> Any:
        note(path)
        return real_os_open(path, *a, **kw)

    mp = pytest.MonkeyPatch()
    mp.setattr(builtins, "open", spy_open)
    mp.setattr(io, "open", spy_io_open)
    mp.setattr(os, "open", spy_os_open)
    try:
        yield seen
    finally:
        mp.undo()


def _agent_opens(seen: list[Path], claude: Path) -> list[Path]:
    """Opens of agent files: transcripts, metas, side files, journals, anything under ``subagents/``."""
    root = Path(os.path.realpath(claude))
    return [
        p for p in seen
        if root in p.parents and (p.name.startswith("agent-") or "subagents" in p.parts
                                  or p.name == "journal.jsonl")
    ]


def _write_agent(path: Path, session: str, agent_id: str, prompt: str) -> None:
    t = gen.agent_file(f"p110/{agent_id}", session, agent_id, prompt, f"Reply ({agent_id}).", T0)
    fs_path(path.parent).mkdir(parents=True, exist_ok=True)
    fs_path(path).write_bytes(t.bytes())


def _replace_same_stat(path: Path, old: bytes, new: bytes) -> None:
    """Atomically replace ``path`` with ``old`` -> ``new`` (same length): only the inode changes."""
    assert len(old) == len(new)
    st, dst = os.stat(fs_path(path)), os.stat(fs_path(path.parent))
    data = fs_path(path).read_bytes()
    assert old in data
    tmp = path.with_name(path.name + ".tmp")
    fs_path(tmp).write_bytes(data.replace(old, new))
    os.replace(fs_path(tmp), fs_path(path))
    os.utime(fs_path(path), ns=(st.st_atime_ns, st.st_mtime_ns))
    os.utime(fs_path(path.parent), ns=(dst.st_atime_ns, dst.st_mtime_ns))
    after = os.stat(fs_path(path))
    assert (after.st_size, after.st_mtime_ns) == (st.st_size, st.st_mtime_ns)


# ---------------------------------------------------------------------------
# C1, A4, IR1: the counts on the wire
# ---------------------------------------------------------------------------


def test_c1_list_route_gives_the_manifest_counts(cc: SimpleNamespace) -> None:
    rows = _cc_list(cc)
    want = {c["session"]: _expected(c) for c in CASES.values() if c["session"]}
    assert {u: _counts(rows[u]) for u in want} == want


def test_c1_a_zero_count_is_in_the_json(cc: SimpleNamespace) -> None:
    """models.md §3.3: ``0`` means "no subagents" and is sent; only unknown is absent."""
    row = _cc_list(cc)[_uuid("chat_only")]
    assert {k: row.get(k, "absent") for k in COUNT_KEYS} == {k: 0 for k in COUNT_KEYS}


def test_a4_internal_runs_count_only_in_internal_run_count(cc: SimpleNamespace) -> None:
    """Two internal runs and one agent: ``internal_run_count`` 2, ``subagent_count`` 1."""
    assert _counts(_cc_list(cc)[_uuid("internal_mixed")]) == (1, 2)


@pytest.mark.parametrize(
    ("name", "counts", "agents"),
    [
        ("internal_only", (0, 2), []),
        ("internal_mixed", (1, 2), ["a46000b0000000001"]),
        ("live", (3, 2), ["a4600640000000001", "a460064000000000a", "a460064000000000b"]),
    ],
)
def test_ir1_internal_runs_are_counted_apart_and_never_listed_as_subagents(
    cc: SimpleNamespace, name: str, counts: tuple[int, int], agents: list[str]
) -> None:
    row = _cc_list(cc, include_subagents="true")[_uuid(name)]
    assert _counts(row) == counts
    assert _agent_ids(row) == agents
    assert not any(i.startswith(("acompact-", "aside_question-")) for i in _agent_ids(row))


# ---------------------------------------------------------------------------
# D6: include_subagents=true from the new discovery
# ---------------------------------------------------------------------------

OLD_SHAPE = {"uuid", "agent_id", "name", "model", "created_at", "updated_at", "message_count"}


def test_d6_include_subagents_lists_current_legacy_and_workflow_agents(cc: SimpleNamespace) -> None:
    rows = _cc_list(cc, include_subagents="true")
    # A transcript with no valid row has no turn, so the list leaves it out (project rule 1);
    # it still counts in subagent_count (membership).
    want = {
        c["session"]: sorted(
            a for a, layout in c["agents"].items()
            if layout in AGENT_LAYOUTS and not any(m.endswith(f"/agent-{a}.jsonl") for m in c.get("malformed", ()))
        )
        for c in CASES.values() if c["session"]
    }
    assert {u: _agent_ids(rows[u]) for u in want} == want


def test_d6_include_subagents_keeps_the_old_shape(cc: SimpleNamespace) -> None:
    """Guard: 200, and each entry has exactly the old ``SubagentSummary`` keys."""
    rows = _cc_list(cc, include_subagents="true")
    entries = [a for r in rows.values() for a in r.get("subagents") or []]
    assert entries, "no session listed any subagent"
    assert all(set(a) == OLD_SHAPE for a in entries)


def test_d6_a_default_list_builds_no_graph(cc: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """Guard: the list never builds a subagent graph (either source)."""
    from backend import cc_subagent_graph
    from backend.codex import subagents as codex_subagents

    def boom(*_a: Any, **_k: Any) -> Any:
        pytest.fail("the list built a subagent graph")

    for mod, name in ((cc_subagent_graph, "build_graph"), (cc_subagent_graph, "resolve"),
                      (codex_subagents, "build_codex_graph")):
        monkeypatch.setattr(mod, name, boom)
    assert _list(cc.client)


# ---------------------------------------------------------------------------
# C4: the warm list opens no agent file
# ---------------------------------------------------------------------------


def test_c4_the_warm_list_opens_no_agent_file(cc: SimpleNamespace) -> None:
    want = {c["session"]: _expected(c) for c in CASES.values() if c["session"]}
    with open_spy() as seen:
        rows = _cc_list(cc)  # cold
    assert _agent_opens(seen, cc.claude), "the spy saw no agent file on the cold list"
    with open_spy() as seen:
        rows = _cc_list(cc)  # warm
    assert _agent_opens(seen, cc.claude) == []
    assert {u: _counts(rows[u]) for u in want} == want


def test_c4_the_warm_list_reads_no_legacy_agent_file(cc: SimpleNamespace) -> None:
    """The per-request legacy scan is gone: a warm list opens no ``<project>/agent-*.jsonl``."""
    _cc_list(cc)
    with open_spy() as seen:
        _cc_list(cc)
    project = Path(os.path.realpath(cc.claude / "projects" / gen.PROJECT))
    assert [p for p in seen if p.parent == project and p.name.startswith("agent-")] == []


def test_c4_the_cache_persists_across_a_restart(cc: SimpleNamespace) -> None:
    """Membership lives in ``summary_cache`` (SQLite), not only in process memory."""
    _cc_list(cc)
    _drop_in_process_caches()
    with open_spy() as seen:
        rows = _cc_list(cc)
    assert _agent_opens(seen, cc.claude) == []
    assert _counts(rows[_uuid("live")]) == (3, 2)


# ---------------------------------------------------------------------------
# C2: each kind of change shows on the next read
# ---------------------------------------------------------------------------


def _create(cc: SimpleNamespace) -> None:
    s = _uuid("current_tool_use_id")
    _write_agent(_session_file(cc.claude, "current_tool_use_id").parent / s / "subagents"
                 / "agent-a4600030000000002.jsonl", s, "a4600030000000002", "A new task (fxp110new).")


def _delete(cc: SimpleNamespace) -> None:
    sub = _session_file(cc.claude, "nested").parent / _uuid("nested") / "subagents"
    for name in ("agent-a4600060000000002.jsonl", "agent-a4600060000000002.meta.json"):
        fs_path(sub / name).unlink()


def _appear(cc: SimpleNamespace) -> None:
    s = _uuid("chat_only")
    assert not fs_path(_session_file(cc.claude, "chat_only").parent / s).exists()
    _write_agent(_session_file(cc.claude, "chat_only").parent / s / "subagents"
                 / "agent-a4600130000000009.jsonl", s, "a4600130000000009", "A first agent (fxp110dir).")


def _new_run(cc: SimpleNamespace) -> None:
    s = _uuid("workflow")
    run = _session_file(cc.claude, "workflow").parent / s / "subagents" / "workflows" / "wf_46000007-0a2"
    _write_agent(run / "agent-a4600070000000003.jsonl", s, "a4600070000000003", "A second run (fxp110run).")


@pytest.mark.parametrize(
    ("change", "case", "before", "after"),
    [
        (_create, "current_tool_use_id", ["a4600030000000001"],
         ["a4600030000000001", "a4600030000000002"]),
        (_delete, "nested", ["a4600060000000001", "a4600060000000002"], ["a4600060000000001"]),
        (_appear, "chat_only", [], ["a4600130000000009"]),
        (_new_run, "workflow", ["a4600070000000001", "a4600070000000002"],
         ["a4600070000000001", "a4600070000000002", "a4600070000000003"]),
    ],
    ids=["create", "delete", "subagents_dir_appears", "new_workflow_run"],
)
def test_c2_a_membership_change_shows_on_the_next_list(
    cc: SimpleNamespace, change: Callable[[SimpleNamespace], None], case: str,
    before: list[str], after: list[str],
) -> None:
    u = _uuid(case)
    row = _cc_list(cc, include_subagents="true")[u]
    assert (_agent_ids(row), _counts(row)) == (before, (len(before), 0))
    _cc_list(cc)  # warm both list forms
    change(cc)
    for params in ({}, {"include_subagents": "true"}):
        row = _cc_list(cc, **params)[u]
        assert _counts(row) == (len(after), 0), params
    assert _agent_ids(row) == after


def test_c2_a_transcript_replaced_with_the_same_size_and_mtime_shows(cc: SimpleNamespace) -> None:
    """Only the inode changes; the next list shows the new transcript."""
    u = _uuid("current_tool_use_id")
    path = (_session_file(cc.claude, "current_tool_use_id").parent / u / "subagents"
            / "agent-a4600030000000001.jsonl")
    row = _cc_list(cc, include_subagents="true")[u]
    assert _agent_name(row, "a4600030000000001").startswith("Count the tests")
    _replace_same_stat(path, b"Count the tests in tests/.", b"Count the specs in tests/.")
    row = _cc_list(cc, include_subagents="true")[u]
    assert _agent_name(row, "a4600030000000001").startswith("Count the specs")
    assert _counts(row) == (1, 0)


def _legacy_owner_moves(cc: SimpleNamespace) -> Path:
    """Change the legacy agent's ``sessionId`` in place: owner ``legacy`` -> ``current_tool_use_id``.

    Same size; the file's mtime moves, the project directory's mtime does not.
    """
    path = cc.claude / "projects" / gen.PROJECT / "agent-4600101.jsonl"
    old, new = _uuid("legacy").encode(), _uuid("current_tool_use_id").encode()
    dst = os.stat(fs_path(path.parent))
    data = fs_path(path).read_bytes()
    assert old in data and len(old) == len(new)
    with open(fs_path(path), "r+b") as f:
        f.write(data.replace(old, new))
    st = os.stat(fs_path(path))
    os.utime(fs_path(path), ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
    os.utime(fs_path(path.parent), ns=(dst.st_atime_ns, dst.st_mtime_ns))
    return path


@pytest.mark.parametrize("deliver", ["watchdog_event", "backstop_scan"])
def test_c2_a_legacy_session_id_change_moves_the_agent_to_its_new_owner(
    cc: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, deliver: str
) -> None:
    old_owner, new_owner = _uuid("legacy"), _uuid("current_tool_use_id")
    rows = _cc_list(cc, include_subagents="true")
    assert (_agent_ids(rows[old_owner]), _counts(rows[old_owner])) == (["4600101"], (1, 0))
    assert _counts(rows[new_owner]) == (1, 0)
    _cc_list(cc)
    path = _legacy_owner_moves(cc)
    if deliver == "watchdog_event":
        _deliver_event(path, monkeypatch)
    else:
        _backstop()
    rows = _cc_list(cc, include_subagents="true")
    assert (_agent_ids(rows[old_owner]), _counts(rows[old_owner])) == ([], (0, 0))
    assert (_agent_ids(rows[new_owner]), _counts(rows[new_owner])) == (
        ["4600101", "a4600030000000001"], (2, 0))


def _node(graph: Any, agent_id: str) -> Any:
    return next(n for n in graph.agents if n.id == agent_id)


@pytest.mark.parametrize("atomic", [False, True], ids=["in_place", "atomic_same_size_and_mtime"])
def test_c2_a_meta_only_change_shows_in_the_graph(cc: SimpleNamespace, atomic: bool) -> None:
    """Guard on the evidence cache: a changed meta is seen, also when only its inode changes."""
    sf = _session_file(cc.claude, "current_tool_use_id")
    meta = sf.parent / sf.stem / "subagents" / "agent-a4600030000000001.meta.json"
    assert _node(_graph(sf), "a4600030000000001").description == "Count tests"
    if atomic:
        _replace_same_stat(meta, b"Count tests", b"Count specs")
    else:
        data = fs_path(meta).read_bytes()
        fs_path(meta).write_bytes(data.replace(b"Count tests", b"Count specs"))
    assert _node(_graph(sf), "a4600030000000001").description == "Count specs"


def test_c2_a_journal_only_change_shows_in_the_graph(cc: SimpleNamespace) -> None:
    """Guard on the evidence cache: a journal label change is seen with nothing else changed."""
    sf = _session_file(cc.claude, "workflow")
    journal = sf.parent / sf.stem / "subagents" / "workflows" / "wf_46000007-0a1" / "journal.jsonl"
    assert _node(_graph(sf), "a4600070000000001").description == "Read the parser"
    _replace_same_stat(journal, b"Read the parser", b"Read the lexers")
    assert _node(_graph(sf), "a4600070000000001").description == "Read the lexers"


# ---------------------------------------------------------------------------
# C5: backfill after a LOGIC_VERSION bump
# ---------------------------------------------------------------------------

STALE = "OLD-FORMAT ROW (fxp110stale)"


def _write_old_format_cache(claude: Path) -> int:
    """A real SQLite cache in main's format, stamped with the old version, every row fresh by stat."""
    from backend.cc_jsonl_io import discover_jsonl_files, read_conversation_summary_fast

    db = _cache_db()
    fs_path(db.parent).mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    try:
        with conn:
            conn.execute("CREATE TABLE conversation_summaries (path TEXT PRIMARY KEY, mtime REAL NOT NULL, "
                         "size INTEGER NOT NULL, summary_json BLOB NOT NULL, cached_at REAL NOT NULL)")
            conn.execute("CREATE TABLE conversation_summaries_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            conn.execute("INSERT INTO conversation_summaries_meta VALUES ('logic_version', ?)",
                         (OLD_LOGIC_VERSION,))
            n = 0
            for p in discover_jsonl_files(claude):
                summary = read_conversation_summary_fast(p)
                if summary is None:
                    continue
                for k in COUNT_KEYS:
                    summary.pop(k, None)
                summary["name"] = STALE
                st = os.stat(fs_path(p))
                conn.execute("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)",
                             (str(p), float(st.st_mtime), int(st.st_size), orjson.dumps(summary), time.time()))
                n += 1
    finally:
        conn.close()
    return n


def test_c5_logic_version_is_bumped() -> None:
    assert _logic_version() != OLD_LOGIC_VERSION


def test_c5_an_old_cache_is_wiped_at_startup_and_the_next_list_backfills(cc: SimpleNamespace) -> None:
    assert _write_old_format_cache(cc.claude) == len([c for c in CASES.values() if c["session"]])
    _startup_wipe()
    rows = _cc_list(cc)
    assert not [u for u, r in rows.items() if r["name"] == STALE]
    want = {c["session"]: _expected(c) for c in CASES.values() if c["session"]}
    assert {u: _counts(rows[u]) for u in want} == want
    assert _stored_logic_version() == _logic_version()


# ---------------------------------------------------------------------------
# CX4: Codex rows on the wire
# ---------------------------------------------------------------------------


@pytest.fixture
def cx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    """The Codex fixture set as ``CODEX_HOME``, copied into the archive (as the app does)."""
    from backend import config
    from backend.archive_sync import SyncContext
    from backend.main import app
    from backend.sources.codex import clear_codex_caches
    from backend.sources.registry import get_adapter
    from backend.store import ConversationStore

    home = patch_home(monkeypatch, tmp_path / "home")
    codex = home / ".codex"
    shutil.copytree(fs_path(CX_FIXTURES / "sessions"), fs_path(codex / "sessions"))
    data_dir = tmp_path / "explorer" / "conversations"
    data_dir.mkdir(parents=True)
    (tmp_path / "claude").mkdir()
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLAUDE_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(codex))
    config.get_settings.cache_clear()
    clear_codex_caches()
    adapter = get_adapter("CODEX", ConversationStore(data_dir=data_dir, claude_dir=tmp_path / "claude"))
    adapter.archive_sync(SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=10))
    try:
        yield SimpleNamespace(adapter=adapter, data_dir=data_dir, client=TestClient(app))
    finally:
        clear_codex_caches()
        config.get_settings.cache_clear()


def test_cx4_codex_rows_carry_both_counts_on_the_wire(cx: SimpleNamespace) -> None:
    adapter_rows = {r["uuid"]: r for r in cx.adapter.list_rows(full_content=False, include_phantom=False)}
    rows = _list(cx.client, source="CODEX")
    assert set(rows) == set(adapter_rows)
    assert {u: _counts(r) for u, r in rows.items()} == {
        u: tuple(r[k] for k in COUNT_KEYS) for u, r in adapter_rows.items()
    }
    assert all(None not in _counts(r) for r in rows.values())
    # Descendants of the root: CHILD, GRANDCHILD, FORK_AND_SPAWN, OLD_FORMAT, NO_SPAWN_CALL.
    assert (_counts(rows[CX_ROOT]), _counts(rows[CX_CHILD]), _counts(rows[CX_FORK])) == (
        (5, 0), (1, 0), (0, 0))


def test_cx4_the_warm_list_opens_no_rollout(cx: SimpleNamespace) -> None:
    """Guard: a warm list over the route reads no Codex rollout (live or archive copy)."""
    roots = [Path(os.path.realpath(cx.data_dir)), Path(os.path.realpath(os.environ["CODEX_HOME"]))]
    with open_spy() as seen:
        _list(cx.client, source="CODEX")
    assert any(r in p.parents for p in seen for r in roots), "the spy saw no rollout on the cold list"
    with open_spy() as seen:
        rows = _list(cx.client, source="CODEX")
    assert [p for p in seen if p.suffix in (".jsonl", ".zst") and any(r in p.parents for r in roots)] == []
    assert CX_ROOT in rows
