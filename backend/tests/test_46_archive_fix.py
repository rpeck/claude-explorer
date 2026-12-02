"""Issue #46 Phase 1, P1-06: the archive copy keeps every file the subagent views read.

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §1 "The archive
bug", §3 P1-06, §5 AR1-AR4, §9 M6 and L1, §10 (AR5). AGENTS.md "Keep all
history": Claude Code deletes old session folders, so the archive must hold
everything a session's Tree, Graph, and agent routes read.

``ClaudeCodeAdapter.archive_sync`` and ``machines._cc_sessions`` (machine
sharing) copy the session files, the agent transcripts that
``iter_agent_files`` lists, and their ``.meta.json``. P1-06 adds:

* ``journal.jsonl`` of each workflow run, and the internal runs
  (``agent-acompact-*``, ``agent-aside_question-*``), at their relative paths;
* the ``.forked-skill.json``, ``.forked-skill.marker.json``, and ``.prefix.json``
  side files of an agent (AR5, U-m), from the live tree and from the archive;
* containment per project (§9 L1): a run folder, journal, meta, or internal
  run whose real path is outside its own project is not copied or shared,
  even when it stays inside ``~/.claude/projects``;
* the same files whatever the internal-runs toggle (U-f) says.

The internal run is checked through discovery of the archived session file,
not ``store.find_agent``: the agent route for internal runs is P1-13 (IR3).

Synthetic data only: the ``live`` and ``is_fork_agent`` cases of the
checked-in ``fixtures/subagents`` set, ``subagents_gen.write`` for the
links to ``outside/``, and small hand-made links between two projects.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from backend.tests import test_cc_archive_copy as cc
from backend.tests.fixtures import subagents_gen as gen
from backend.tests.test_cc_archive_copy import Env, _fs

env = cc.env  # the archive test's isolated home, data dir, and Claude folder

XFAIL = pytest.mark.xfail(strict=True, reason="46 P1-06")

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "subagents"
CASES = {c["name"]: c for c in json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))}
LIVE = CASES["live"]
FORK = CASES["is_fork_agent"]
LIVE_SESSION: str = LIVE["session"]
FORK_SESSION: str = FORK["session"]
RUN: str = LIVE["workflow_runs"][0]
WF_AGENT = "a460064000000000a"
COMPACT = "acompact-4600000000000064"
ASIDE = "aside_question-4600000000000064"
OTHER_PROJECT = "-home-fixture-other"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _install(env: Env, case: dict[str, Any]) -> list[Path]:
    """Copy one case's files into the live Claude Code folder; returns the live paths."""
    out = []
    for rel in case["files"]:
        dest = env.claude_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(FIXTURES / rel, dest)
        out.append(dest)
    return out


def _live(env: Env, case: dict[str, Any]) -> Path:
    return env.claude_dir / "projects" / case["project"]


def _sub(env: Env, case: dict[str, Any]) -> Path:
    return _live(env, case) / case["session"] / "subagents"


def _new_kinds(env: Env) -> list[Path]:
    """The live files of the ``live`` case that main's copy leaves out (or that P1-06 must keep)."""
    sub = _sub(env, LIVE)
    run = sub / "workflows" / RUN
    return [
        run / f"agent-{WF_AGENT}.jsonl",
        run / f"agent-{WF_AGENT}.meta.json",
        run / "journal.jsonl",
        sub / f"agent-{COMPACT}.jsonl",
        sub / f"agent-{ASIDE}.jsonl",
    ]


def _copied(env: Env, live: Path) -> bytes | None:
    copy = _fs(env.archived(live))
    return copy.read_bytes() if copy.is_file() else None


def _not_copied(env: Env, live: Path) -> bool:
    if not env.machine_dirs():
        return True
    return not os.path.lexists(_fs(env.archived(live)))


def _projects_files(env: Env) -> dict[str, bytes]:
    """The archive's ``projects`` tree (the copier's ``sync/`` folder left out)."""
    return {k: v for k, v in env.archive_files().items() if "/claude-code/projects/" in k}


def _append(path: Path, row: dict[str, Any]) -> None:
    with open(path, "ab") as fh:
        fh.write((json.dumps(row) + "\n").encode("utf-8"))


def _shared(env: Env, session: str) -> dict[str, Path]:
    """``{bundle path: source}`` that machine sharing plans for one Claude Code session."""
    from backend import machines

    own = machines._own_folder(env.data_dir)
    for s in machines._cc_sessions(env.claude_dir, own):
        if any(b.endswith(f"/{session}.jsonl") for b, _ in s.files):
            return dict(s.files)
    raise AssertionError(f"machine sharing has no session {session}")


def _bundle(live: Path, env: Env) -> str:
    return f"claude-code/{live.relative_to(env.claude_dir).as_posix()}"


def _under(path: Path, root: Path) -> bool:
    """``path`` is under ``root``, both resolved (macOS ``/var`` is ``/private/var``)."""
    return Path(os.path.realpath(path)).is_relative_to(os.path.realpath(root))


def _link(path: Path, target: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(path):
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    try:
        path.symlink_to(target, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError):
        pytest.skip("this OS made no symlink")


@pytest.fixture
def live(env: Env) -> Env:
    _install(env, LIVE)
    return env


@pytest.fixture
def fork(env: Env) -> Env:
    _install(env, FORK)
    return env


# ---------------------------------------------------------------------------
# AR1: one pass copies every file kind; a second pass writes nothing; appends grow
# ---------------------------------------------------------------------------


@XFAIL
def test_one_pass_copies_workflow_files_journals_and_internal_runs(live: Env) -> None:
    live.sync()

    for path in _new_kinds(live):
        assert _copied(live, path) == path.read_bytes(), f"{path.name} is not in the archive at its relative path"


@XFAIL
def test_one_pass_copies_every_file_of_the_live_session(live: Env) -> None:
    live.sync()

    projects = live.machine() / "claude-code"
    want = {rel: (FIXTURES / rel).read_bytes() for rel in LIVE["files"]}
    got = {rel: _fs(projects / rel).read_bytes() for rel in want if _fs(projects / rel).is_file()}
    assert sorted(set(want) - set(got)) == []
    assert got == want


@XFAIL
def test_a_second_pass_writes_zero_bytes(live: Env) -> None:
    live.sync()
    before = _projects_files(live)
    assert all(_copied(live, p) is not None for p in _new_kinds(live))

    report = live.adapter_sync("CLAUDE_CODE")

    assert report is None or not report.wrote_any
    assert _projects_files(live) == before


@XFAIL
def test_appends_to_a_workflow_transcript_a_journal_and_an_internal_run_grow_the_copy(live: Env) -> None:
    live.sync()
    sub = _sub(live, LIVE)
    grown = [
        sub / "workflows" / RUN / f"agent-{WF_AGENT}.jsonl",
        sub / "workflows" / RUN / "journal.jsonl",
        sub / f"agent-{COMPACT}.jsonl",
    ]
    sizes = {p: len(_copied(live, p) or b"") for p in grown}
    for p in grown:
        _append(p, {"type": "progress", "sessionId": LIVE_SESSION, "note": "fxappended"})

    live.sync()

    for p in grown:
        copy = _copied(live, p)
        assert copy == p.read_bytes(), f"{p.name} did not grow in the archive"
        assert len(copy) > sizes[p] > 0


# ---------------------------------------------------------------------------
# AR2: the archive serves the session after the live folder is gone
# ---------------------------------------------------------------------------


def _archived_session(env: Env) -> Path:
    paths = env.store()._claude_code_session_paths(LIVE_SESSION)
    assert paths, "the archive has no copy of the session file"
    return paths[0]


@XFAIL
def test_after_the_live_folder_is_gone_the_archive_serves_the_workflow_agent_and_the_internal_run(live: Env) -> None:
    from backend.cc_subagents import discover_session_files, read_agent_conversation

    live.sync()
    before = live.store().get_agent_conversation(LIVE_SESSION, WF_AGENT)
    assert before is not None
    shutil.rmtree(_live(live, LIVE))

    store = live.store()
    found = store.find_agent(LIVE_SESSION, WF_AGENT)
    assert found is not None
    assert found[1].layout == "workflow" and found[1].workflow_run_id == RUN
    after = store.get_agent_conversation(LIVE_SESSION, WF_AGENT)
    assert after is not None
    assert after.model_dump(exclude={"file_path"}) == before.model_dump(exclude={"file_path"})

    session_file = _archived_session(live)
    assert _under(session_file, live.data_dir)
    files = discover_session_files(session_file)
    agents = {a.agent_id: a for a in files.agents}
    for run_id, kind in ((COMPACT, "compact"), (ASIDE, "aside_question")):
        assert run_id in agents, f"the archive lost the internal run {run_id}"
        assert agents[run_id].is_internal and agents[run_id].internal_kind == kind
    data = read_agent_conversation(session_file, agents[COMPACT], cached=False)
    assert data is not None and "fxcompact100" in json.dumps(data, default=str)

    runs = {w.run_id: w for w in files.workflows}
    assert runs[RUN].journal is not None, "the archive lost the workflow journal"
    assert [r.get("agentId") for r in runs[RUN].journal_rows] == [WF_AGENT, "a460064000000000b"]


def test_agent_key_keeps_two_workflow_runs_of_one_session_apart(live: Env) -> None:
    """Guard (§9 M6): the same agent file name in two runs is two agents across roots."""
    live.sync()
    run_a = _sub(live, LIVE) / "workflows" / RUN
    run_b = run_a.parent / "wf_46000100-0c9"
    run_b.mkdir()
    shutil.copyfile(run_a / f"agent-{WF_AGENT}.jsonl", run_b / f"agent-{WF_AGENT}.jsonl")
    live.sync()
    shutil.rmtree(run_b)

    names = [
        (p.parent.name, p.name) for p in live.store()._cc_agent_files() if p.name == f"agent-{WF_AGENT}.jsonl"
    ]
    assert sorted(names) == [(RUN, f"agent-{WF_AGENT}.jsonl"), ("wf_46000100-0c9", f"agent-{WF_AGENT}.jsonl")]


# ---------------------------------------------------------------------------
# AR3: containment per project (§9 L1, M7)
# ---------------------------------------------------------------------------


@pytest.fixture
def two_projects(live: Env) -> Env:
    """The live case plus a second project whose files the live project links to."""
    other = live.claude_dir / "projects" / OTHER_PROJECT
    stash = other / "stash"
    stash.mkdir(parents=True)
    (stash / "meta.meta.json").write_text(json.dumps({"description": "fxothermeta"}), encoding="utf-8")
    (stash / "journal.jsonl").write_text(json.dumps({"type": "started", "agentId": "fxotherjournal"}) + "\n", encoding="utf-8")
    (stash / "compact.jsonl").write_text(json.dumps({"type": "user", "note": "fxotherinternal"}) + "\n", encoding="utf-8")
    run = stash / "run"
    run.mkdir()
    src = _sub(live, LIVE) / "workflows" / RUN
    shutil.copyfile(src / f"agent-{WF_AGENT}.jsonl", run / "agent-a46006400000000f1.jsonl")
    shutil.copyfile(src / f"agent-{WF_AGENT}.meta.json", run / "agent-a46006400000000f1.meta.json")
    (run / "journal.jsonl").write_text('{"type": "started"}\n', encoding="utf-8")
    return live


@XFAIL
def test_a_meta_linked_into_another_project_is_not_copied(two_projects: Env) -> None:
    env = two_projects
    agent = "a4600640000000001"
    meta = _sub(env, LIVE) / f"agent-{agent}.meta.json"
    _link(meta, env.claude_dir / "projects" / OTHER_PROJECT / "stash" / "meta.meta.json")

    env.sync()

    assert _copied(env, _sub(env, LIVE) / f"agent-{agent}.jsonl") is not None
    assert _not_copied(env, meta), "a meta whose real path is in another project was copied"
    assert _copied(env, _sub(env, LIVE) / "workflows" / RUN / "journal.jsonl") is not None


@XFAIL
def test_a_journal_linked_into_another_project_is_not_copied(two_projects: Env) -> None:
    env = two_projects
    run = _sub(env, LIVE) / "workflows" / RUN
    _link(run / "journal.jsonl", env.claude_dir / "projects" / OTHER_PROJECT / "stash" / "journal.jsonl")

    env.sync()

    assert _not_copied(env, run / "journal.jsonl")
    assert _copied(env, run / f"agent-{WF_AGENT}.jsonl") is not None
    assert _copied(env, _sub(env, LIVE) / f"agent-{COMPACT}.jsonl") is not None


@XFAIL
def test_an_internal_run_linked_into_another_project_is_not_copied(two_projects: Env) -> None:
    env = two_projects
    linked = _sub(env, LIVE) / f"agent-{ASIDE}.jsonl"
    _link(linked, env.claude_dir / "projects" / OTHER_PROJECT / "stash" / "compact.jsonl")

    env.sync()

    assert _not_copied(env, linked)
    assert _copied(env, _sub(env, LIVE) / f"agent-{COMPACT}.jsonl") is not None


@XFAIL
def test_a_run_folder_linked_into_another_project_is_not_copied(two_projects: Env) -> None:
    env = two_projects
    linked = _sub(env, LIVE) / "workflows" / "wf_46000100-0c7"
    _link(linked, env.claude_dir / "projects" / OTHER_PROJECT / "stash" / "run")

    env.sync()

    copied = [k for k in _projects_files(env) if "wf_46000100-0c7" in k]
    assert copied == [], f"files of a run folder in another project were copied: {copied}"
    assert _copied(env, _sub(env, LIVE) / "workflows" / RUN / "journal.jsonl") is not None


@XFAIL
def test_machine_sharing_leaves_out_files_linked_into_another_project(two_projects: Env) -> None:
    env = two_projects
    sub = _sub(env, LIVE)
    stash = env.claude_dir / "projects" / OTHER_PROJECT / "stash"
    meta = sub / "agent-a4600640000000001.meta.json"
    journal = sub / "workflows" / RUN / "journal.jsonl"
    internal = sub / f"agent-{ASIDE}.jsonl"
    _link(meta, stash / "meta.meta.json")
    _link(journal, stash / "journal.jsonl")
    _link(internal, stash / "compact.jsonl")
    _link(sub / "workflows" / "wf_46000100-0c7", stash / "run")
    env.sync()  # this machine's id

    shared = _shared(env, LIVE_SESSION)

    for escaped in (meta, journal, internal):
        assert _bundle(escaped, env) not in shared, f"{escaped.name} (another project's file) is shared"
    assert not [b for b in shared if "wf_46000100-0c7" in b]
    assert _bundle(sub / f"agent-{COMPACT}.jsonl", env) in shared


@pytest.fixture
def outside(env: Env) -> Env:
    """The generated set with its links to ``outside/`` (beside ``claude/``)."""
    if not gen.write(env.claude_dir.parent, big=False, symlinks=True):
        pytest.skip("this OS made no symlinks")
    return env


@XFAIL
def test_files_linked_outside_the_claude_folder_are_neither_copied_nor_shared(outside: Env) -> None:
    env = outside
    sub = _sub(env, LIVE)
    linked_run, journal_run = "wf_46000100-0c2", "wf_46000100-0c3"
    escaped_meta = sub / "agent-a4600640000000016.meta.json"
    assert escaped_meta.is_symlink(), "the generator changed the escaped-meta agent id"

    env.sync()

    archived = _projects_files(env)
    assert not [k for k in archived if f"/{linked_run}/" in k]
    assert _not_copied(env, sub / "workflows" / journal_run / "journal.jsonl")
    assert _not_copied(env, escaped_meta)
    assert _copied(env, sub / "workflows" / journal_run / "agent-a4600640000000015.jsonl") is not None
    assert _copied(env, sub / "workflows" / RUN / "journal.jsonl") is not None

    shared = _shared(env, LIVE_SESSION)
    assert not [b for b in shared if f"/{linked_run}/" in b]
    assert _bundle(sub / "workflows" / journal_run / "journal.jsonl", env) not in shared
    assert _bundle(escaped_meta, env) not in shared
    assert _bundle(sub / "workflows" / RUN / "journal.jsonl", env) in shared


# ---------------------------------------------------------------------------
# AR4: machine sharing includes the new files, live and from the archive
# ---------------------------------------------------------------------------


@XFAIL
def test_machine_sharing_includes_every_file_of_the_live_session(live: Env) -> None:
    live.sync()  # this machine's id

    shared = _shared(live, LIVE_SESSION)

    want = {f"claude-code/{rel}" for rel in LIVE["files"]}
    assert sorted(want - set(shared)) == []
    for bpath in want:
        assert _under(shared[bpath], live.claude_dir), f"{bpath} is not read from the live file"


@XFAIL
def test_machine_sharing_includes_every_file_from_the_archive_after_the_live_folder_is_gone(live: Env) -> None:
    live.sync()
    shutil.rmtree(_live(live, LIVE))

    shared = _shared(live, LIVE_SESSION)

    want = {f"claude-code/{rel}" for rel in LIVE["files"]}
    assert sorted(want - set(shared)) == []
    for bpath in want:
        src = shared[bpath]
        assert _under(src, live.data_dir), f"{bpath} is not read from the archive"
        assert _fs(src).read_bytes() == (FIXTURES / bpath.removeprefix("claude-code/")).read_bytes()


# ---------------------------------------------------------------------------
# AR5: the .forked-skill*.json and .prefix.json side files (U-m)
# ---------------------------------------------------------------------------


def _side_files(env: Env) -> list[Path]:
    sub = _sub(env, FORK)
    return [sub / f"agent-{agent}.{suffix}" for agent, suffixes in FORK["side_files"].items() for suffix in suffixes]


@XFAIL
def test_the_side_files_of_an_agent_are_copied_byte_for_byte(fork: Env) -> None:
    side = _side_files(fork)
    assert {p.name.split(".", 1)[1] for p in side} == {"forked-skill.json", "forked-skill.marker.json", "prefix.json"}

    fork.sync()

    for p in side:
        assert _copied(fork, p) == p.read_bytes(), f"{p.name} is not in the archive"


@XFAIL
def test_a_changed_side_file_updates_its_copy_and_a_deleted_one_keeps_it(fork: Env) -> None:
    fork.sync()
    prefix = next(p for p in _side_files(fork) if p.name.endswith(".prefix.json"))
    marker = next(p for p in _side_files(fork) if p.name.endswith(".forked-skill.marker.json"))
    kept = marker.read_bytes()
    prefix.write_text(json.dumps({"by": "fixture", "outlines": ["one"], "state": "done", "v": 2}), encoding="utf-8")
    marker.unlink()

    fork.sync()

    assert _copied(fork, prefix) == prefix.read_bytes()
    assert _copied(fork, marker) == kept


@XFAIL
def test_machine_sharing_includes_the_side_files_live_and_from_the_archive(fork: Env) -> None:
    fork.sync()
    side = _side_files(fork)
    bundles = [_bundle(p, fork) for p in side]

    shared = _shared(fork, FORK_SESSION)
    for b in bundles:
        assert b in shared and _under(shared[b], fork.claude_dir)

    shutil.rmtree(_live(fork, FORK))
    shared = _shared(fork, FORK_SESSION)
    for b in bundles:
        assert b in shared and _under(shared[b], fork.data_dir), f"{b} is not shared from the archive"


# ---------------------------------------------------------------------------
# What the archive copies never depends on the internal-runs toggle (§9 L1)
# ---------------------------------------------------------------------------

# The setting's key is P1-28a's; every likely spelling is set, so any reader sees it.
_TOGGLE_KEYS = (
    "includeInternalRuns", "include_internal_runs", "internalRunsInSearch", "includeInternalRunsInSearch",
    "searchInternalRuns", "internal_runs",
)


def _set_toggle(env: Env, value: bool | None) -> None:
    from backend import config

    prefs = env.data_dir.parent / "preferences.json"
    if value is None:
        prefs.unlink(missing_ok=True)
    else:
        prefs.write_text(json.dumps({"version": 1, "data": dict.fromkeys(_TOGGLE_KEYS, value)}), encoding="utf-8")
    config.get_settings.cache_clear()


@XFAIL
@pytest.mark.parametrize("toggle", [None, False, True], ids=["no-setting", "off", "on"])
def test_the_archive_copies_internal_runs_whatever_the_toggle_says(live: Env, toggle: bool | None) -> None:
    _set_toggle(live, toggle)

    live.sync()

    for name in (COMPACT, ASIDE):
        path = _sub(live, LIVE) / f"agent-{name}.jsonl"
        assert _copied(live, path) == path.read_bytes(), f"toggle {toggle}: {name} is not in the archive"
    shared = _shared(live, LIVE_SESSION)
    assert _bundle(_sub(live, LIVE) / f"agent-{COMPACT}.jsonl", live) in shared


def test_the_archive_holds_the_same_files_with_the_toggle_on_and_off(env: Env) -> None:
    """Guard: the copy is the same file set in both states (a toggle-aware copy would differ)."""
    trees = []
    for toggle in (False, True):
        for p in list(env.claude_dir.joinpath("projects").glob("*")):
            shutil.rmtree(p)
        if env.machines.exists():
            shutil.rmtree(env.machines)
        _install(env, LIVE)
        _set_toggle(env, toggle)
        env.sync()
        trees.append(sorted(k.split("/", 1)[1] for k in _projects_files(env)))
    assert trees[0] == trees[1]
