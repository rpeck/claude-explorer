"""Issue #46 Phase 1, P1-05: Claude Code membership (discovery part).

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-05, §5 IR1
and WS1, §9 M6/M7, §10; the old test cases A1, A2, A3, A4, A10, and D4
(``ff1a9422:PLANS/2026.10.24-subagent-viewer-test-cases.md``), discovery part.

What P1-05 must add to ``backend/cc_subagents.py``:

* workflows (``subagents/workflows/<runId>/agent-<id>.jsonl``) and their
  ``journal.jsonl``;
* internal runs (``acompact-*``, ``aside_question-*``) tagged with
  ``is_internal`` and their kind, not dropped;
* legacy ownership keyed on ``(inode, mtime_ns, size)``;
* the stale-copy sidecar rule and ``diagnostics``;
* containment of every file before its read, metas and journals too;
* the meta keys ``isFork``, ``parentAgentId``, ``enclosingToolUseId`` (§10);
* ``fullmatch`` for every id: a trailing newline is refused (§9 M7).

The shape these tests assume, where the plan names no Python field (every
read goes through the small accessors below, so a rename touches one place):

* ``discover_session_files(session_file)`` returns an object with
  ``agents`` (every ``AgentFile``, internal runs included), ``journals``
  (paths, or a mapping run id to path) and ``diagnostics`` (objects or dicts
  with ``code``, ``detail``, ``node_id``, and for a kept stale copy
  ``stale`` plus two fields whose names hold ``fingerprint``).
* ``AgentFile`` gains ``layout = "workflow"``, ``workflow_run_id``, ``is_internal``,
  ``internal_kind`` (``compact`` | ``aside_question``, contract
  ``InternalKind``), ``is_fork``, ``parent_agent_id``, ``enclosing_tool_use_id``.
* Diagnostic codes come from the contract (models.md §4.10):
  ``parse_failure``, ``trailing_bytes``, ``unknown_layout``, ``unknown_owner``.

Synthetic data only: the checked-in ``fixtures/subagents`` set (copied to a
temporary folder) and ``subagents_gen.write`` for the symlink cases.

Most of these tests failed before P1-05 (the new discovery); the rest guard what it keeps.
"""

from __future__ import annotations

import builtins
import io
import json
import os
import shutil
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from backend import cc_subagents
from backend.long_paths import display_path
from backend.tests.fixtures import subagents_gen as gen
from backend.tests.test_subagent_discovery import SESSION, _small_agent
from backend.tests.test_subagent_search import (  # noqa: F401  (corpus is a fixture)
    PATHS,
    _agent_dir,
    _drift,
    _locators,
    _search,
    corpus,
)

POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="a newline in a file name needs POSIX")

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "subagents"
CASES = {c["name"]: c for c in json.loads((FIXTURES / "cases.json").read_text())}
T0 = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# Accessors: the one place that knows the assumed field names
# ---------------------------------------------------------------------------


def _f(obj: Any, name: str, default: Any = None) -> Any:
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


def _files(session_file: Path) -> Any:
    return cc_subagents.discover_session_files(session_file)


def _all_agents(session_file: Path) -> dict[str, Any]:
    return {a.agent_id: a for a in _files(session_file).agents}


def _diags(result: Any) -> list[Any]:
    return list(result.diagnostics)


def _journals(result: Any) -> list[Path]:
    # The journals are on the workflow runs (``SessionFiles.workflows``).
    return [Path(w.journal) for w in result.workflows if w.journal is not None]


def _mentions(diag: Any, *needles: str) -> bool:
    text = f"{_f(diag, 'detail') or ''} {_f(diag, 'node_id') or ''}"
    return any(n in text for n in needles)


def _fingerprints(diag: Any) -> list[Any]:
    fields = diag if isinstance(diag, dict) else {
        k: getattr(diag, k) for k in dir(diag) if not k.startswith("_")}
    return [v for k, v in fields.items() if "fingerprint" in k]


# ---------------------------------------------------------------------------
# Trees
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def fx(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A read-only copy of the checked-in set; returns its ``claude`` dir."""
    root = tmp_path_factory.mktemp("p105_fx") / "claude"
    shutil.copytree(FIXTURES, root)
    return root


@pytest.fixture
def fx_rw(tmp_path: Path) -> Path:
    root = tmp_path / "claude"
    shutil.copytree(FIXTURES, root)
    return root


@pytest.fixture(scope="module")
def linked(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The generated set with its symlinks to ``outside/``; returns the root."""
    root = tmp_path_factory.mktemp("p105_links")
    if not gen.write(root, big=False, symlinks=True):
        pytest.skip("this OS made no symlinks")
    return root


def _case_session(claude: Path, name: str) -> Path:
    c = CASES[name]
    return claude / "projects" / c["project"] / f"{c['session']}.jsonl"


def _live_session(root: Path) -> Path:
    return root / "claude" / "projects" / gen.LIVE_PROJECT / f"{gen.sid(100)}.jsonl"


class Synth:
    """One synthetic session with a current-layout ``subagents/`` folder."""

    def __init__(self, tmp_path: Path, session: str = gen.sid(900)) -> None:
        self.claude = tmp_path / "claude"
        self.project = self.claude / "projects" / gen.PROJECT
        self.session = session
        self.session_file = self.project / f"{session}.jsonl"
        self.sub = self.project / session / "subagents"
        root = gen.Transcript("synth/root", session, T0)
        root.user("Synthetic root (fxsynthroot).")
        root.say("Done.")
        self.session_file.parent.mkdir(parents=True, exist_ok=True)
        self.session_file.write_bytes(root.bytes())

    def agent(self, agent_id: str, *, rel_dir: str = "", meta: dict[str, Any] | None = None,
              session: str | None = None) -> Path:
        t = gen.agent_file(f"synth/{agent_id}", session or self.session, agent_id,
                           "Synthetic task.", f"Synthetic reply ({agent_id}).", T0)
        path = self.sub / rel_dir / f"agent-{agent_id}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(t.bytes())
        if meta is not None:
            self.meta_path(agent_id, rel_dir).write_bytes(gen.meta_bytes(meta))
        return path

    def meta_path(self, agent_id: str, rel_dir: str = "") -> Path:
        return self.sub / rel_dir / f"agent-{agent_id}.meta.json"

    def legacy(self, agent_id: str, session: str) -> Path:
        t = gen.agent_file(f"synth/legacy/{agent_id}", session, agent_id, "Old task.", "Old reply.", T0)
        path = self.project / f"agent-{agent_id}.jsonl"
        path.write_bytes(t.bytes())
        return path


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

    def spy_os_open(path: Any, *a: Any, **kw: Any) -> Any:
        note(path)
        return real_os_open(path, *a, **kw)

    builtins.open = spy_open
    io.open = spy_open
    os.open = spy_os_open
    try:
        yield seen
    finally:
        builtins.open, io.open, os.open = real_open, real_io_open, real_os_open


def _real(p: Path) -> Path:
    return Path(os.path.realpath(p))


# ---------------------------------------------------------------------------
# A1: every layout gives the right owner
# ---------------------------------------------------------------------------

A1_CASES = ["legacy", "current_tool_use_id", "workflow", "spanning", "nested", "internal_mixed", "malformed"]


@pytest.mark.parametrize("name", A1_CASES)
def test_a1_discovery_gives_exactly_the_cases_agents_with_their_layouts(fx: Path, name: str) -> None:
    case = CASES[name]
    want = {a: layout for a, layout in case["agents"].items() if layout != "unknown"}
    got = {a.agent_id: a.layout for a in _files(_case_session(fx, name)).agents if not a.is_internal}
    assert got == want


def test_a1_workflow_agents_carry_their_run_and_the_run_journal(fx: Path) -> None:
    session = _case_session(fx, "workflow")
    (run,) = CASES["workflow"]["workflow_runs"]
    result = _files(session)
    agents = {a.agent_id: a for a in result.agents}
    for agent_id in CASES["workflow"]["agents"]:
        a = agents[agent_id]
        assert (a.layout, a.workflow_run_id, a.is_internal) == ("workflow", run, False)
        assert _real(a.path) == _real(session.parent / gen.sid(7) / "subagents" / "workflows" / run / f"agent-{agent_id}.jsonl")
    want_journal = _real(session.parent / gen.sid(7) / "subagents" / "workflows" / run / "journal.jsonl")
    assert [_real(j) for j in _journals(result)] == [want_journal]


def test_a1_discover_agents_and_find_agent_add_workflow_agents(fx: Path) -> None:
    session = _case_session(fx, "workflow")
    ids = sorted(CASES["workflow"]["agents"])
    assert [a.agent_id for a in cc_subagents.discover_agents(session)] == ids
    found = cc_subagents.find_agent(session, ids[0])
    assert found is not None and found.layout == "workflow"
    assert [d["agent_id"] for d in cc_subagents.subagents_found(session)] == ids


def test_a1_iter_agent_files_lists_workflow_agents_and_owner_of_knows_them(fx: Path) -> None:
    paths = list(cc_subagents.iter_agent_files(fx))
    names = {p.name for p in paths}
    for agent_id in CASES["workflow"]["agents"]:
        assert f"agent-{agent_id}.jsonl" in names
    wf = next(p for p in paths if p.name == f"agent-{min(CASES['workflow']['agents'])}.jsonl")
    owner = cc_subagents.owner_of(wf)
    assert owner is not None
    session_file, agent = owner
    assert _real(session_file) == _real(_case_session(fx, "workflow"))
    assert (agent.layout, agent.workflow_run_id) == ("workflow", CASES["workflow"]["workflow_runs"][0])


def test_a1_the_spanning_session_has_the_union_once_each(fx: Path) -> None:
    """Passes today for the two old layouts; it guards the union after P1-05."""
    agents = cc_subagents.discover_agents(_case_session(fx, "spanning"))
    assert sorted((a.agent_id, a.layout) for a in agents) == sorted(CASES["spanning"]["agents"].items())


SESSION_CASES = sorted(n for n, c in CASES.items() if c["session"] and c["project"] == gen.PROJECT)


@pytest.mark.parametrize("name", SESSION_CASES)
def test_a1_discovery_opens_no_file_outside_the_session_folders(fx: Path, name: str) -> None:
    """The read spy: only the session's own folder, its file, and legacy heads."""
    session = _case_session(fx, name)
    project = _real(session.parent)
    own_folder = project / session.stem
    with open_spy() as seen:
        _files(session)
    for p in seen:
        legacy_head = p.parent == project and p.name.startswith("agent-") and p.suffix == ".jsonl"
        assert p.is_relative_to(own_folder) or p == _real(session) or legacy_head, p


def test_a1_legacy_ownership_follows_an_atomic_replace_with_the_same_mtime_and_size(tmp_path: Path) -> None:
    s = Synth(tmp_path)
    s1, s2 = gen.sid(901), gen.sid(902)
    for sid in (s1, s2):
        (s.project / f"{sid}.jsonl").write_bytes(s.session_file.read_bytes())
    path = s.legacy("46legacy01", s1)
    st = path.stat()
    assert [a.agent_id for a in cc_subagents.discover_agents(s.project / f"{s1}.jsonl")] == ["46legacy01"]
    # A new file (new inode) with the other owner, the same size, and the same mtime.
    new = path.with_name("replacement.tmp")
    new.write_bytes(path.read_bytes().replace(s1.encode(), s2.encode()))
    assert new.stat().st_size == st.st_size
    os.replace(new, path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert path.stat().st_ino != st.st_ino
    assert cc_subagents.discover_agents(s.project / f"{s1}.jsonl") == []
    assert [a.agent_id for a in cc_subagents.discover_agents(s.project / f"{s2}.jsonl")] == ["46legacy01"]


# ---------------------------------------------------------------------------
# A2: a legacy file without sessionId has no owner
# ---------------------------------------------------------------------------


def test_a2_a_legacy_file_without_session_id_is_an_unknown_owner_diagnostic(fx: Path) -> None:
    orphan = next(iter(CASES["legacy_no_session_id"]["agents"]))
    session = _case_session(fx, "legacy")
    result = _files(session)
    assert orphan not in {a.agent_id for a in result.agents}
    hits = [d for d in _diags(result) if _f(d, "code") == "unknown_owner"]
    assert len(hits) == 1 and _mentions(hits[0], f"agent-{orphan}.jsonl", orphan)
    for name in SESSION_CASES:
        assert orphan not in {a.agent_id for a in _files(_case_session(fx, name)).agents}, name


# ---------------------------------------------------------------------------
# A3: an id in both layouts, the current layout wins
# ---------------------------------------------------------------------------


def test_a3_an_id_in_both_layouts_is_one_current_agent_with_a_diagnostic(fx: Path) -> None:
    (agent_id,) = CASES["both_layouts_same_id"]["agents"]
    session = _case_session(fx, "both_layouts_same_id")
    result = _files(session)
    same = [a for a in result.agents if a.agent_id == agent_id]
    assert len(same) == 1
    assert same[0].layout == "current"
    assert _real(same[0].path) == _real(session.parent / session.stem / "subagents" / f"agent-{agent_id}.jsonl")
    assert any(_mentions(d, agent_id) for d in _diags(result))


# ---------------------------------------------------------------------------
# A4 and IR1: internal runs are discovered and tagged, not dropped
# ---------------------------------------------------------------------------

KINDS = {"acompact-": "compact", "aside_question-": "aside_question"}


def _kind_of(agent_id: str) -> str | None:
    return next((k for prefix, k in KINDS.items() if agent_id.startswith(prefix)), None)


@pytest.mark.parametrize("name", ["internal_mixed", "internal_only"])
def test_a4_internal_runs_are_discovered_with_is_internal_and_their_kind(fx: Path, name: str) -> None:
    agents = _all_agents(_case_session(fx, name))
    internal = {a for a, f in agents.items() if f.is_internal}
    assert internal == set(CASES[name]["internal"])
    for agent_id, f in agents.items():
        assert f.internal_kind == _kind_of(agent_id), agent_id
        assert f.is_internal == (agent_id in internal)
    assert len(agents) - len(internal) == len(CASES[name]["agents"])


def test_a4_internal_mixed_gives_one_agent_and_two_internal_runs(fx: Path) -> None:
    agents = list(_files(_case_session(fx, "internal_mixed")).agents)
    assert (sum(not a.is_internal for a in agents), sum(a.is_internal for a in agents)) == (1, 2)


def test_ir1_internal_runs_stay_out_of_the_agent_lists(fx: Path) -> None:
    """Discovered (the precondition), and absent from subagents_found, discover_agents, iter_agent_files."""
    session = _case_session(fx, "internal_only")
    assert {a.agent_id for a in _files(session).agents if a.is_internal} == set(CASES["internal_only"]["internal"])
    assert cc_subagents.subagents_found(session) == []
    assert cc_subagents.discover_agents(session) == []
    assert not any(_kind_of(p.stem.removeprefix("agent-")) for p in cc_subagents.iter_agent_files(fx))


# ---------------------------------------------------------------------------
# A10: bad files, the stale-copy sidecar rule, diagnostics
# ---------------------------------------------------------------------------


def test_a10_bad_files_keep_the_good_agents_and_name_each_problem(fx: Path) -> None:
    case = CASES["malformed"]
    session = _case_session(fx, "malformed")
    result = _files(session)
    agents = {a.agent_id: a for a in result.agents}
    bad_meta, bad_transcript, unknown, wf_agent = sorted(case["agents"])
    assert {bad_meta, bad_transcript, wf_agent} <= set(agents)
    assert unknown not in agents
    assert agents[bad_meta].description is None
    assert agents[wf_agent].layout == "workflow"
    diags = _diags(result)
    assert any(_f(d, "code") == "unknown_layout" and _mentions(d, "teams", unknown) for d in diags)
    assert any(_f(d, "code") == "parse_failure" and _mentions(d, f"agent-{bad_meta}.meta.json", bad_meta) for d in diags)
    assert any(_f(d, "code") == "parse_failure" and _mentions(d, "journal", case["workflow_runs"][0]) for d in diags)


def test_a10_a_meta_with_trailing_bytes_parses_and_records_them(fx: Path) -> None:
    (agent_id,) = CASES["meta_trailing_bytes"]["agents"]
    result = _files(_case_session(fx, "meta_trailing_bytes"))
    assert {a.agent_id: a for a in result.agents}[agent_id].description == "Read config"
    diags = _diags(result)
    assert [_f(d, "code") for d in diags if _mentions(d, agent_id, f"agent-{agent_id}.meta.json")] == ["trailing_bytes"]


def test_a10_diagnostics_hold_no_absolute_path(fx: Path) -> None:
    for name in ("malformed", "meta_trailing_bytes", "both_layouts_same_id", "legacy"):
        for d in _diags(_files(_case_session(fx, name))):
            assert str(fx) not in str(_f(d, "detail") or ""), d
            assert str(_real(fx)) not in str(_f(d, "detail") or ""), d


def _rewrite(path: Path, data: bytes, *, atomic: bool) -> None:
    before = path.stat().st_mtime_ns if path.exists() else 0
    if atomic:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
    else:
        with open(path, "wb") as f:
            f.write(data)
    # A later mtime, whatever the file system's clock step.
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, max(st.st_mtime_ns, before + 2_000_000_000)))


@pytest.mark.parametrize("atomic", [False, True], ids=["in-place", "atomic-replace"])
def test_a10_a_malformed_rewrite_keeps_the_last_valid_meta_until_a_valid_one(tmp_path: Path, atomic: bool) -> None:
    s = Synth(tmp_path)
    agent_id = "a46s0000000000001"
    s.agent(agent_id, meta=gen.meta("fxvalidone", tool_use_id="toolu_01SYNTH1"))
    meta = s.meta_path(agent_id)

    assert _all_agents(s.session_file)[agent_id].description == "fxvalidone"

    _rewrite(meta, b'{"agentType": "general-purpose", "description": "fxbroken', atomic=atomic)
    result = _files(s.session_file)
    assert {a.agent_id: a for a in result.agents}[agent_id].description == "fxvalidone"
    stale = [d for d in _diags(result) if _f(d, "stale") is True]
    assert len(stale) == 1 and _mentions(stale[0], agent_id, meta.name)
    fps = _fingerprints(stale[0])
    assert len(fps) == 2 and fps[0] != fps[1]

    _rewrite(meta, gen.meta_bytes(gen.meta("fxvalidtwo")), atomic=atomic)
    result = _files(s.session_file)
    assert {a.agent_id: a for a in result.agents}[agent_id].description == "fxvalidtwo"
    assert [d for d in _diags(result) if _f(d, "stale") is True] == []


def test_a10_a_malformed_meta_with_no_earlier_copy_gives_no_metadata(tmp_path: Path) -> None:
    s = Synth(tmp_path)
    agent_id = "a46s0000000000002"
    s.agent(agent_id)
    s.meta_path(agent_id).write_bytes(b'{"isFork": true, "description": "fxneverValid')
    result = _files(s.session_file)
    agent = {a.agent_id: a for a in result.agents}[agent_id]
    assert (agent.description, agent.is_fork) == (None, False)
    diags = [d for d in _diags(result) if _mentions(d, agent_id, f"agent-{agent_id}.meta.json")]
    assert [(_f(d, "code"), bool(_f(d, "stale"))) for d in diags] == [("parse_failure", False)]


def test_a10_deleting_a_valid_meta_discards_the_kept_values(tmp_path: Path) -> None:
    s = Synth(tmp_path)
    agent_id = "a46s0000000000003"
    s.agent(agent_id, meta=gen.meta("fxkeptdesc"))
    assert _all_agents(s.session_file)[agent_id].description == "fxkeptdesc"
    _rewrite(s.meta_path(agent_id), b"{not json", atomic=False)
    assert _all_agents(s.session_file)[agent_id].description == "fxkeptdesc"
    s.meta_path(agent_id).unlink()
    result = _files(s.session_file)
    assert {a.agent_id: a for a in result.agents}[agent_id].description is None
    assert [d for d in _diags(result) if _f(d, "stale") is True] == []


# ---------------------------------------------------------------------------
# D4 (discovery part): symlinks cannot escape the project
# ---------------------------------------------------------------------------


def _outside(root: Path) -> Path:
    return _real(root / "outside")


def test_d4_a_symlinked_run_folder_journal_and_meta_are_not_read(linked: Path) -> None:
    case = json.loads((linked / "claude" / "cases.json").read_text())
    live = next(c for c in case if c["name"] == "live")
    session = _live_session(linked)
    escaped = set(live["escaped_agents"])
    # The in-project agents of the linked runs: ja (its journal escapes), ma (its meta escapes).
    ja, ma = gen.aid(100, 21), gen.aid(100, 22)
    with open_spy() as seen:
        result = _files(session)
    agents = {a.agent_id: a for a in result.agents}
    assert escaped and not (escaped & set(agents))
    assert agents[ja].layout == "workflow"
    assert agents[ma].description is None
    outside = _outside(linked)
    assert [p for p in seen if p.is_relative_to(outside)] == []
    project = _real(session.parent)
    assert all(_real(j).is_relative_to(project) for j in _journals(result))
    assert all(_real(a.path).is_relative_to(project) for a in result.agents)


def test_d4_iter_agent_files_and_owner_of_never_read_outside(linked: Path) -> None:
    claude = linked / "claude"
    ja, ma = gen.aid(100, 21), gen.aid(100, 22)
    escaped = gen.aid(100, 20)
    with open_spy() as seen:
        paths = list(cc_subagents.iter_agent_files(claude))
        owners = [cc_subagents.owner_of(p) for p in paths]
    names = {p.name for p in paths}
    assert {f"agent-{ja}.jsonl", f"agent-{ma}.jsonl"} <= names
    assert f"agent-{escaped}.jsonl" not in names
    by_id = {o[1].agent_id: o[1] for o in owners if o is not None}
    assert by_id[ma].description is None
    assert [p for p in seen if p.is_relative_to(_outside(linked))] == []


def test_d4_owner_of_does_not_read_a_meta_that_resolves_outside(linked: Path) -> None:
    """Containment of the meta before its read (§9 M7), for one known path."""
    ma = gen.aid(100, 22)
    path = _live_session(linked).parent / gen.sid(100) / "subagents" / f"agent-{ma}.jsonl"
    with open_spy() as seen:
        owner = cc_subagents.owner_of(path)
    assert owner is not None
    assert owner[1].description is None
    assert [p for p in seen if p.is_relative_to(_outside(linked))] == []


def test_d4_a_symlinked_subagents_folder_lists_nothing(tmp_path: Path) -> None:
    """A guard that passes today: a whole ``subagents/`` link to outside."""
    s = Synth(tmp_path)
    outside = tmp_path / "outside" / "subagents"
    outside.mkdir(parents=True)
    t = gen.agent_file("synth/out", s.session, "aoutside000000001", "x", "y", T0)
    (outside / "agent-aoutside000000001.jsonl").write_bytes(t.bytes())
    s.sub.parent.mkdir(parents=True, exist_ok=True)
    try:
        s.sub.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("no symlinks")
    assert cc_subagents.discover_agents(s.session_file) == []


# ---------------------------------------------------------------------------
# §10: isFork, parentAgentId, enclosingToolUseId
# ---------------------------------------------------------------------------


def test_isfork_metas_are_read_and_the_agent_stays_an_agent(tmp_path: Path) -> None:
    s = Synth(tmp_path)
    fork, plain = "a46s0000000000f01", "a46s0000000000f02"
    s.agent(fork, meta=gen.meta("Forked helper", isFork=True))
    s.agent(plain, meta=gen.meta("Plain helper"))
    # The side files of a forked skill and a prefix are not agents.
    (s.sub / f"agent-{fork}.forked-skill.json").write_text('{"skillName": "x", "attributionName": "x", "effort": "low"}')
    (s.sub / f"agent-{fork}.forked-skill.marker.json").write_text('{"skillName": "x", "forkedSkill": true}')
    (s.sub / f"agent-{fork}.prefix.json").write_text('{"v": 1, "by": "x", "state": "x", "outlines": []}')
    agents = _all_agents(s.session_file)
    assert set(agents) == {fork, plain}
    assert (agents[fork].is_fork, agents[fork].is_internal, agents[fork].layout) == (True, False, "current")
    assert agents[plain].is_fork is False
    assert [a.agent_id for a in cc_subagents.discover_agents(s.session_file)] == sorted([fork, plain])


def test_parent_agent_id_is_read_as_nesting_evidence(fx: Path) -> None:
    parent, child = sorted(CASES["nested"]["agents"])
    agents = _all_agents(_case_session(fx, "nested"))
    assert agents[child].parent_agent_id == parent
    assert agents[parent].parent_agent_id is None


def test_enclosing_tool_use_id_is_read_as_nesting_evidence(tmp_path: Path) -> None:
    s = Synth(tmp_path)
    outer, inner = "a46s0000000000e01", "a46s0000000000e02"
    s.agent(outer, meta=gen.meta("Outer"))
    s.agent(inner, meta=gen.meta("Inner", parentAgentId=outer, enclosingToolUseId="toolu_01SYNTHENCL01"))
    agents = _all_agents(s.session_file)
    assert (agents[inner].parent_agent_id, agents[inner].enclosing_tool_use_id) == (outer, "toolu_01SYNTHENCL01")
    assert agents[outer].enclosing_tool_use_id is None


# ---------------------------------------------------------------------------
# §9 M7: every id is checked with fullmatch
# ---------------------------------------------------------------------------


def test_an_agent_id_with_a_trailing_newline_is_invalid() -> None:
    assert cc_subagents.is_valid_agent_id("a46s0000000000001")
    assert not cc_subagents.is_valid_agent_id("a46s0000000000001\n")


def test_a_parent_agent_id_with_a_trailing_newline_is_refused(tmp_path: Path) -> None:
    s = Synth(tmp_path)
    outer, inner = "a46s0000000000n01", "a46s0000000000n02"
    s.agent(outer, meta=gen.meta("Outer"))
    s.agent(inner, meta=gen.meta("Inner", parentAgentId=f"{outer}\n"))
    assert _all_agents(s.session_file)[inner].parent_agent_id is None


@POSIX_ONLY
def test_a_transcript_name_with_a_trailing_newline_is_not_discovered(tmp_path: Path) -> None:
    s = Synth(tmp_path)
    good = "a46s0000000000n03"
    s.agent(good)
    s.agent("a46s0000000000n04\n")
    assert [a.agent_id for a in cc_subagents.discover_agents(s.session_file)] == [good]
    assert set(_all_agents(s.session_file)) == {good}


@POSIX_ONLY
def test_a_run_folder_with_a_trailing_newline_is_not_a_workflow_run(tmp_path: Path) -> None:
    s = Synth(tmp_path)
    good, bad = "a46s0000000000w01", "a46s0000000000w02"
    s.agent(good, rel_dir="workflows/wf_46s-good/")
    s.agent(bad, rel_dir="workflows/wf_46s-bad\n/")
    agents = _all_agents(s.session_file)
    assert agents[good].workflow_run_id == "wf_46s-good"
    assert bad not in agents
    assert all("\n" not in (a.workflow_run_id or "") for a in agents.values())


@POSIX_ONLY
def test_a_legacy_session_id_with_a_trailing_newline_names_no_session(tmp_path: Path) -> None:
    s = Synth(tmp_path)
    # A session file whose name ends with the newline, so only fullmatch refuses it.
    (s.project / f"{s.session}\n.jsonl").write_bytes(s.session_file.read_bytes())
    path = s.legacy("46legacynl", f"{s.session}\n")
    assert cc_subagents.owner_of(path) is None


# ---------------------------------------------------------------------------
# WS1: after one drift pass, a workflow agent's text is searchable
# ---------------------------------------------------------------------------

WF_AGENT = "awf5a6e00000096"
WF_RUN = "wf_5a6e0096-0a1"
WF_WORD = "saworkflowagentword"


@pytest.mark.parametrize("path", PATHS)
def test_ws1_a_workflow_agent_is_searchable_after_one_drift_pass(
    corpus: Any, tmp_path: Path, path: str, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    from backend.tests import cc_code_mode_fake as fake

    run = _agent_dir(tmp_path) / "workflows" / WF_RUN
    assert _locators(_search(corpus, WF_WORD, "fts-snippet", monkeypatch)) == set()
    fake.write_lines(run / f"agent-{WF_AGENT}.jsonl", _small_agent("sv", WF_WORD, SESSION, WF_AGENT))
    (run / f"agent-{WF_AGENT}.meta.json").write_text(json.dumps({"agentType": "workflow-step", "workflowPhase": "read"}))
    (run / "journal.jsonl").write_text(json.dumps({"type": "started", "agentId": WF_AGENT, "label": "Read", "phase": "read"}) + "\n")
    _drift(corpus)
    assert _locators(_search(corpus, WF_WORD, path, monkeypatch)) == {(SESSION, WF_AGENT, "sv-t1")}
