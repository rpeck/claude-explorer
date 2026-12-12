"""Issue #46 Phase 1, P1-31: the subagent views read the archive copies.

Rule (``CLAUDE.md`` guiding principle 2, "Keep all history"): everything about a
session's agents is the union over all copies of the session, the live files
first, then the archive copies (``machines/<id>/claude-code/...``, Cowork too),
one entry per agent id, and the live file wins. An agent that any copy holds is
never a ghost.

The bug: a live session that lost agent files shows ghosts ("Transcript not on
disk") or nothing, although the badge counts the agents and the agent route
opens them from the archive.

Each test fills the archive with a real copy pass, or puts another machine's
copy there, and then opens a live tree that was written without some agent
files. Most expect what the app showed before the loss. The tests use only the
routes and the store's public methods. Synthetic data only.
"""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from backend.long_paths import fs_path, walk
from backend.tests import test_46_enrich as _enrich
from backend.tests.fixtures import subagents_gen as gen
from backend.tests.test_46_endpoints import (
    AGENT_ID,
    _agent_ok,
    _foreign,
    _graph,
    _graph_ok,
    _nodes,
    _real,
    _steps_ok,
)
from backend.tests.test_46_enrich import (
    CASES,
    CC_FIXTURES,
    CW_CASES,
    CW_FIXTURES,
    Env,
    _case,
    _reset,
    _route,
    _tool_uses,
    _touch_later,
    open_spy,
)

env = _enrich.env


#: Another computer's folder in the archive; its home gives the project another name.
OTHER, THIRD = "0a46a46a-0000-4000-8000-000000000031", "1b46a46a-0000-4000-8000-000000000031"
OTHER_PROJECT = "-Users-other-subagents"

#: The agents of the fixture cases.
CUR = "a4600030000000001"  # current_tool_use_id
PROMPT = "a4600040000000001"  # current_prompt_match: no result names it, so its loss leaves no ghost
PARENT, CHILD = "a4600060000000001", "a4600060000000002"  # nested
READ, WRITE, RUN = "a4600070000000001", "a4600070000000002", "wf_46000007-0a1"  # workflow
MIXED, COMPACT, ASIDE = "a46000b0000000001", "acompact-460000000000000b", "aside_question-460000000000000b"
LEGACY, SPAN = "4601001", "a4600100000000002"  # spanning
KEYS_A, KEYS_B, KEYS_D = "a46001c0000000001", "a46001c0000000002", "a46001c0000000003"  # nesting_keys

Files = dict[str, bytes]


# ---------------------------------------------------------------------------
# The trees
# ---------------------------------------------------------------------------


def _put(root: Path, files: Files) -> Path:
    for rel, data in files.items():
        path = root / rel
        fs_path(path.parent).mkdir(parents=True, exist_ok=True)
        fs_path(path).write_bytes(data)
    return root


def _files(*names: str) -> Files:
    """``{projects/...: bytes}`` of checked-in cases."""
    return {rel: fs_path(CC_FIXTURES / rel).read_bytes() for n in names for rel in CASES[n]["files"]}


def _made(case: gen.CCCase) -> Files:
    case.done("P1-31 synthetic case")
    return {rel.removeprefix("claude/"): data for rel, data in case.out.files.items()}


def _is_agent_file(rel: str) -> bool:
    return "/subagents/" in rel or rel.rsplit("/", 1)[-1].startswith("agent-")


def _named(*needles: str) -> Callable[[str], bool]:
    return lambda rel: any(n in rel for n in needles)


def _without(files: Files, lost: Callable[[str], bool]) -> Files:
    kept = {rel: data for rel, data in files.items() if not lost(rel)}
    assert len(kept) < len(files), "nothing is lost"
    return kept


class World:
    """One archive, and the live Claude Code tree that the app reads."""

    def __init__(self, env: Env, mp: pytest.MonkeyPatch) -> None:
        self.env, self.mp, self.n = env, mp, 0

    def live(self, files: Files) -> None:
        """The app reads a new live tree that holds exactly ``files``."""
        self.n += 1
        root = _put(self.env.tmp / f"live{self.n}", files)
        fs_path(root / "projects").mkdir(parents=True, exist_ok=True)
        self.mp.setenv("CLAUDE_DIR", str(root))
        self.env.claude = root
        _reset()

    def sync(self) -> Path:
        """A real copy pass of the live tree; returns this machine's archive folder."""
        from backend.store import ConversationStore
        from backend.write_gate import run_archive_syncs

        reports = run_archive_syncs(ConversationStore(), "cli", 10)
        assert [r.skipped_reason for r in reports if r.skipped_reason not in (None, "no_home")] == []
        _reset()
        (machine,) = fs_path(self.env.data_dir / "machines").iterdir()
        return self.env.data_dir / "machines" / machine.name / "claude-code"

    def lose(self, files: Files, lost: Callable[[str], bool] = _is_agent_file) -> Path:
        """The live tree holds ``files``, a pass copies them, and then the live tree has lost some."""
        self.live(files)
        archive = self.sync()
        assert all(fs_path(archive / rel).is_file() for rel in files), "the copy is not complete"
        self.live(_without(files, lost))
        return archive

    def other(self, files: Files, machine: str = OTHER, project: str = gen.PROJECT) -> Path:
        """Another machine's copy, in the archive."""
        renamed = {rel.replace(f"/{gen.PROJECT}/", f"/{project}/"): d for rel, d in files.items()}
        return _put(self.env.data_dir / "machines" / machine / "claude-code", renamed)


@pytest.fixture
def w(env: Env, monkeypatch: pytest.MonkeyPatch) -> World:
    return World(env, monkeypatch)


# ---------------------------------------------------------------------------
# What the app shows
# ---------------------------------------------------------------------------


def _norm(g: dict[str, Any]) -> dict[str, Any]:
    """A graph that two copies can share: no write times, and no list order."""
    def by_json(rows: list[Any]) -> list[str]:
        return sorted(json.dumps(r, sort_keys=True) for r in rows)

    ids = [n["id"] for n in g["agents"]]
    assert len(ids) == len(set(ids)), f"an agent twice: {ids}"
    runs = [r["run_id"] for r in g["workflows"]]
    assert len(runs) == len(set(runs)), f"a workflow run twice: {runs}"
    return {
        "agents": {n["id"]: {k: v for k, v in n.items() if k != "last_write_at"} for n in g["agents"]},
        "workflows": by_json(g["workflows"]), "edges": by_json(g["edges"]), "diagnostics": by_json(g["diagnostics"]),
    }


def _shown(w: World, uuid: str, resolve: str | None = None) -> dict[str, Any]:
    return _norm(_graph_ok(w.env, uuid, resolve))


def _refs(detail: dict[str, Any]) -> dict[str, Any]:
    return {i: b["subagent_ref"] for i, b in _tool_uses(detail).items() if b.get("subagent_ref")}


def _found(detail: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted(detail["subagents_found"], key=lambda a: a["agent_id"])


def _peer_keys(w: World, uuid: str) -> set[str]:
    r = w.env.client.get(f"/api/conversations/{uuid}/peers", params={"hops": "1", "subagents": "true"})
    assert r.status_code == 200, r.text
    return {s["key"] for s in r.json()["sessions"]}


def _age(*roots: Path) -> None:
    """Every file and folder is an hour old, so that no cache stamp is "racy"."""
    for root in roots:
        for folder, _dirs, names in walk(root):
            for p in (Path(folder), *(Path(folder) / n for n in names)):
                when = os.stat(fs_path(p)).st_mtime - 3600
                os.utime(fs_path(p), (when, when))


def _sid(name: str) -> str:
    return CASES[name]["session"]


# ---------------------------------------------------------------------------
# The graph
# ---------------------------------------------------------------------------

LOST_ALL = ["legacy", "current_tool_use_id", "current_prompt_match", "nested", "workflow", "send_message",
            "same_prompt", "internal_only", "internal_mixed", "old_shapes", "spanning", "is_fork_agent",
            "nesting_keys", "live"]


@pytest.mark.parametrize("name", LOST_ALL)
def test_graph_all_lost(w: World, name: str) -> None:
    """The live tree lost every agent file: the graph stays, and it agrees with the badge."""
    files, s = _files(name), _sid(name)
    w.live(files)
    before = _shown(w, s)
    w.lose(files)
    after = _shown(w, s)
    assert [i for i, n in after["agents"].items() if n["kind"] == "ghost"] == []
    assert after == before
    (row,) = [r for r in w.env.client.get("/api/conversations").json() if r["uuid"] == s]
    kinds = [n["kind"] for n in after["agents"].values()]
    assert (row["subagent_count"], row["internal_run_count"]) == (
        len(kinds) - kinds.count("internal"), kinds.count("internal"))


#: case, the live files that are lost
LOST_ONE = [
    pytest.param("nested", PARENT, id="nested-parent"),
    pytest.param("nested", CHILD, id="nested-child"),
    pytest.param("workflow", WRITE, id="workflow-member"),
    pytest.param("spanning", LEGACY, id="legacy-of-two-layouts"),
    pytest.param("spanning", SPAN, id="current-of-two-layouts"),
    pytest.param("internal_mixed", COMPACT, id="internal-run"),
    pytest.param("same_prompt", "a4600090000000002", id="one-of-two-equal-prompts"),
]


@pytest.mark.parametrize(("name", "lost"), LOST_ONE)
def test_graph_one_lost(w: World, name: str, lost: str) -> None:
    files, s = _files(name), _sid(name)
    w.live(files)
    before = _shown(w, s)
    w.lose(files, _named(f"agent-{lost}."))
    assert _shown(w, s) == before


#: case, ``?resolve=``, the lost files
RESOLVE = [
    pytest.param("nested", CHILD, _is_agent_file, id="nested-child"),
    pytest.param("nested", CHILD, _named(PARENT), id="nested-child-only-its-caller-lost"),
    pytest.param("nested", CHILD, _named(CHILD), id="nested-child-only-it-lost"),
    pytest.param("nesting_keys", KEYS_B, _is_agent_file, id="parent-agent-id"),
    pytest.param("nesting_keys", KEYS_B, _named(KEYS_A), id="parent-agent-id-only-its-caller-lost"),
    pytest.param("nesting_keys", KEYS_D, _is_agent_file, id="enclosing-call"),
    pytest.param("nesting_keys", KEYS_D, _named(KEYS_A), id="enclosing-call-only-its-caller-lost"),
    pytest.param("workflow", READ, _is_agent_file, id="workflow-member"),
    pytest.param("workflow", RUN, _is_agent_file, id="workflow-run"),
    pytest.param("internal_mixed", COMPACT, _is_agent_file, id="internal-run"),
    pytest.param("current_tool_use_id", CUR, _is_agent_file, id="plain-agent"),
]


@pytest.mark.parametrize(("name", "agent", "lost"), RESOLVE)
def test_resolve(w: World, name: str, agent: str, lost: Callable[[str], bool]) -> None:
    files, s = _files(name), _sid(name)
    w.live(files)
    before = _shown(w, s, agent)
    w.lose(files, lost)
    assert _graph(w.env, s, agent).status_code == 200
    assert _shown(w, s, agent) == before


def _journal_case(n: int) -> tuple[Files, str, str, list[str]]:
    """A workflow whose labels and phases are only in its journal: files, session, run, members."""
    c, run = _case("p131_journal", n), f"wf_4600{n:04d}-0a1"
    c.root.user("Run it.")
    t = c.tool_id()
    c.root.call(t, "Workflow", {"description": "A run", "workflow": "fixture-review"})
    c.root.result(t, [{"type": "text", "text": "Finished."}], {"runId": run, "status": "completed", "agentCount": 2})
    members = [gen.aid(n, 1), gen.aid(n, 2)]
    for a in members:
        c.current(a, f"Step {a}.", "Done.", gen.meta(f"meta {a}"), rel_dir=f"workflows/{run}/")
    c.put(c.sub(f"workflows/{run}/journal.jsonl"), _journal(members, "journal"))
    return _made(c), c.session, run, members


def _journal(members: list[str], word: str) -> bytes:
    return gen.jsonl([{"type": "started", "agentId": a, "label": f"{word} {a}", "phase": word} for a in members])


def _labels(w: World, s: str) -> dict[str, tuple[Any, Any]]:
    return {i: (n["description"], n["workflow_phase"]) for i, n in _nodes(_graph_ok(w.env, s)).items()}


def test_graph_journal_lost(w: World) -> None:
    """The live run folder has its agents and no journal: the archive's journal still labels them."""
    files, s, _run, members = _journal_case(1311)
    w.live(files)
    assert _labels(w, s) == {a: (f"journal {a}", "journal") for a in members}
    w.lose(files, _named("journal.jsonl"))
    assert _labels(w, s) == {a: (f"journal {a}", "journal") for a in members}


def test_graph_split_copies(w: World) -> None:
    """The archive holds the caller only (copied first), the live tree its child only (written later)."""
    files, s = _files("nested"), _sid("nested")
    w.live(files)
    before, refs = _shown(w, s, CHILD), _refs(_agent_ok(w.env, s, PARENT))
    assert refs
    w.live(_without(files, _named(CHILD)))
    w.sync()
    w.live(_without(files, _named(PARENT)))
    assert _shown(w, s, CHILD) == before
    assert _refs(_agent_ok(w.env, s, PARENT)) == refs


@pytest.mark.parametrize("project", [gen.PROJECT, OTHER_PROJECT], ids=["same-project", "other-project"])
def test_graph_other_machine(w: World, project: str) -> None:
    """Only another machine's copy of the session holds the agents."""
    files, s = _files("nested"), _sid("nested")
    w.live(files)
    before = _shown(w, s, CHILD)
    w.other(files, project=project)
    w.live(_without(files, _is_agent_file))
    assert _shown(w, s, CHILD) == before


def test_graph_two_archives_no_live(w: World) -> None:
    """No live session: each of two machines' copies holds one of the two agents."""
    files, s = _files("nested"), _sid("nested")
    w.live(files)
    before = _shown(w, s, CHILD)
    w.other(_without(files, _named(CHILD)))
    w.other(_without(files, _named(PARENT)), machine=THIRD)
    w.live({})
    assert _shown(w, s, CHILD) == before


def test_real_ghosts_stay(w: World) -> None:
    """Guard: an agent that no copy holds is still a ghost, on each route."""
    files, s = _files("ghost"), _sid("ghost")
    w.live(files)
    before = _shown(w, s)
    w.sync()
    assert _shown(w, s) == before
    for i in CASES["ghost"]["ghosts"]:
        assert _nodes(_graph_ok(w.env, s, i))[i]["kind"] == "ghost"
        d = _agent_ok(w.env, s, i)
        assert (d["transcript_state"], d["messages"]) == ("missing", [])
        assert _steps_ok(w.env, s, **{AGENT_ID: i})["total_count"] == 0


# ---------------------------------------------------------------------------
# The steps
# ---------------------------------------------------------------------------

STEPS = [
    # A result in the live session names the agent: the live copy alone makes it a ghost.
    pytest.param("current_tool_use_id", CUR, _is_agent_file, id="plain-agent"),
    pytest.param("spanning", LEGACY, _is_agent_file, id="legacy"),
    pytest.param("nested", PARENT, _is_agent_file, id="nested-parent"),
    # The live caller's calls name agents that only the archive holds.
    pytest.param("nesting_keys", KEYS_A, _named(KEYS_B, KEYS_D), id="the-calls-of-a-live-caller"),
    # The session's own calls.
    pytest.param("current_prompt_match", None, _is_agent_file, id="the-sessions-prompt-matched-call"),
    pytest.param("workflow", None, _is_agent_file, id="the-sessions-workflow-call"),
    # Guards: these come from the archive today.
    pytest.param("nested", CHILD, _is_agent_file, id="guard-nested-child"),
    pytest.param("current_prompt_match", PROMPT, _is_agent_file, id="guard-no-result-names-it"),
    pytest.param("workflow", WRITE, _is_agent_file, id="guard-workflow-member"),
    pytest.param("internal_mixed", ASIDE, _is_agent_file, id="guard-internal-run"),
]


@pytest.mark.parametrize(("name", "agent", "lost"), STEPS)
def test_steps(w: World, name: str, agent: str | None, lost: Callable[[str], bool]) -> None:
    files, s = _files(name), _sid(name)
    w.live(files)
    before = _steps_ok(w.env, s, **{AGENT_ID: agent})
    w.lose(files, lost)
    assert _steps_ok(w.env, s, **{AGENT_ID: agent}) == before


# ---------------------------------------------------------------------------
# The detail and the agent route
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["current_tool_use_id", "current_prompt_match", "nested", "workflow", "send_message",
                                  "old_shapes", "spanning", "nesting_keys", "live"])
def test_detail_refs(w: World, name: str) -> None:
    """The session's Agent, Task, Workflow, and SendMessage calls keep their targets."""
    files, s = _files(name), _sid(name)
    w.live(files)
    before = _refs(_route(w.env, s))
    assert before
    w.lose(files)
    after = _refs(_route(w.env, s))
    assert [i for i, r in after.items() if r.get("transcript_state") == "missing"] == []
    assert after == before


@pytest.mark.parametrize("path", ["route", "store"])
@pytest.mark.parametrize(("name", "lost"), [
    pytest.param("spanning", _is_agent_file, id="all"),
    pytest.param("spanning", _named(SPAN), id="one"),
    pytest.param("workflow", _is_agent_file, id="workflow"),
    pytest.param("is_fork_agent", _is_agent_file, id="isfork"),
])
def test_subagents_found(w: World, name: str, lost: Callable[[str], bool], path: str) -> None:
    files, s = _files(name), _sid(name)
    w.live(files)
    before = _found(_enrich._detail(w.env, s, path))
    assert before
    w.lose(files, lost)
    assert _found(_enrich._detail(w.env, s, path)) == before


def test_internal_runs_stay_out_of_subagents_found(w: World) -> None:
    """Guard: an archived internal run is no subagent of the detail."""
    w.lose(_files("internal_only"))
    assert _found(_route(w.env, _sid("internal_only"))) == []


def test_agent_detail_refs(w: World) -> None:
    """A live agent's own call names a child that only the archive holds."""
    files, s = _files("nested"), _sid("nested")
    w.live(files)
    before = _refs(_agent_ok(w.env, s, PARENT))
    assert [r["agent_id"] for r in before.values()] == [CHILD]
    w.lose(files, _named(CHILD))
    assert _refs(_agent_ok(w.env, s, PARENT)) == before


def test_agent_route_takes_the_invocation_from_the_live_session(w: World) -> None:
    """The archive's session file stops before the agent's result; the live one has it."""
    c = _case("p131_newer", 1312)
    c.root.user("Do it.")
    a, t = gen.aid(1312, 1), c.tool_id()
    gen.spawn(c.root, "Agent", t, a, "The task.", "Task", "current_finished", "Finished.")
    c.current(a, "The task.", "Finished.", gen.meta("Task", tool_use_id=t))
    c.root.say("Done.")
    files = _made(c)
    root = f"projects/{gen.PROJECT}/{c.session}.jsonl"
    w.live({**files, root: b"".join(files[root].splitlines(keepends=True)[:2])})
    w.sync()
    w.live(_without(files, _is_agent_file))
    d = _agent_ok(w.env, c.session, a)
    assert d["transcript_state"] == "present"
    assert [(i["tool_use_id"], i["outcome"]) for i in d["invocations"]] == [(t, "completed")]


@pytest.mark.parametrize("name", ["nested", "workflow", "internal_mixed", "spanning"])
def test_agent_route_opens_each_archived_agent(w: World, name: str) -> None:
    """Guard: today's agent route, whatever the graph says."""
    case, files = CASES[name], _files(name)
    w.live(files)
    ids = [*case["agents"], *case["internal"]]
    before = {i: _agent_ok(w.env, case["session"], i)["messages"] for i in ids}
    w.lose(files)
    for i in ids:
        d = _agent_ok(w.env, case["session"], i)
        assert (d["agent_id"], d["transcript_state"]) == (i, "present")
        assert [m["uuid"] for m in d["messages"]] == [m["uuid"] for m in before[i]] != []


# ---------------------------------------------------------------------------
# The peer graph
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("name", "lost"), [
    pytest.param("workflow", _is_agent_file, id="all"), pytest.param("spanning", _named(SPAN), id="one"),
    pytest.param("internal_mixed", _is_agent_file, id="not-the-internal-runs")])
def test_peer_graph(w: World, name: str, lost: Callable[[str], bool]) -> None:
    files, s = _files(name), _sid(name)
    w.live(files)
    before = _peer_keys(w, s)
    assert before == {s, *(f"{s}::agent::{a}" for a in CASES[name]["agents"])}
    w.lose(files, lost)
    assert _peer_keys(w, s) == before


# ---------------------------------------------------------------------------
# The live file wins; a full copy changes nothing
# ---------------------------------------------------------------------------


def _one_agent(calls: int, description: str, *, legacy: bool = False) -> tuple[Files, str, str]:
    """One agent with ``calls`` Bash calls: files, session, agent id."""
    c, a = _case("p131_wins", 1313), gen.aid(1313, 1)
    c.root.user("Do it.")
    t = c.tool_id()
    gen.spawn(c.root, "Agent", t, a, "The task.", "Task", "current_finished", "Finished.")
    if legacy:
        c.legacy(a, "The task.", "Finished.")
    else:
        c.current(a, "The task.", "Finished.", gen.meta(description, tool_use_id=t), tools=calls)
    c.root.say("Done.")
    return _made(c), c.session, a


@pytest.mark.parametrize(("archived", "live"), [
    pytest.param((1, "old"), (3, "new"), id="live-newer"),
    pytest.param((3, "new"), (2, "old"), id="archive-longer"),
])
def test_the_live_file_wins(w: World, archived: tuple[int, str], live: tuple[int, str]) -> None:
    """Guard: an agent that both copies hold is one node, with the live transcript and meta."""
    w.live(_one_agent(*archived)[0])
    w.sync()
    files, s, a = _one_agent(*live)
    w.live(files)
    for resolve in (None, a):
        g = _graph_ok(w.env, s, resolve)
        assert [(n["id"], n["description"], n["link_quality"]) for n in g["agents"]] == [(a, live[1], "exact")]
        assert g["diagnostics"] == []
    assert _steps_ok(w.env, s, **{AGENT_ID: a})["total_count"] == live[0]
    assert len([b for b in _tool_uses(_agent_ok(w.env, s, a)).values() if b["name"] == "Bash"]) == live[0]
    assert _found(_route(w.env, s)) == [{"agent_id": a, "agent_description": live[1]}]


def test_the_live_file_wins_in_another_layout(w: World) -> None:
    """Guard: the live legacy file wins over an archived file of the current layout."""
    w.live(_one_agent(3, "archived")[0])
    w.sync()
    files, s, a = _one_agent(0, "", legacy=True)
    w.live(files)
    assert [(n["id"], n["kind"], n["description"]) for n in _graph_ok(w.env, s)["agents"]] == [(a, "agent", None)]
    assert _steps_ok(w.env, s, **{AGENT_ID: a})["total_count"] == 1
    assert [f["agent_id"] for f in _found(_route(w.env, s))] == [a]


def test_a_full_copy_changes_nothing(env: Env, w: World) -> None:
    """Guard: with every file live, the archive copies add no node, step, ref, or diagnostic."""
    names = [*LOST_ALL, "ghost", "malformed", "both_layouts_same_id", "chat_only", "dangling_tool_use_id"]

    def everything() -> dict[str, Any]:
        out = {}
        for name in names:
            s = _sid(name)
            g, d = _shown(w, s), _route(env, s)
            agents = [a for a, layout in CASES[name]["agents"].items() if layout != "unknown"]
            out[name] = (g, _found(d), _refs(d), [_steps_ok(env, s, **{AGENT_ID: a}) for a in [None, *agents]])
        return out

    before = everything()
    w.sync()
    after = everything()
    for name in names:
        assert after[name] == before[name], name


def test_the_live_session_gone_too(w: World) -> None:
    """Guard: with no live file of the session, the archive gives everything."""
    names = ["nested", "workflow", "internal_mixed"]
    files = {k: v for n in names for k, v in _files(n).items()}

    def everything() -> list[Any]:
        return [(_shown(w, _sid(n)), _refs(_route(w.env, _sid(n))), _found(_route(w.env, _sid(n))),
                 [_steps_ok(w.env, _sid(n), **{AGENT_ID: a}) for a in [None, *CASES[n]["agents"]]],
                 _peer_keys(w, _sid(n))) for n in names]

    w.live(files)
    before = everything()
    w.sync()
    w.live({})
    assert everything() == before


# ---------------------------------------------------------------------------
# The caches see a change in any copy (no reset between the two looks)
# ---------------------------------------------------------------------------

LOOKS: dict[str, Callable[[World, str], Any]] = {
    "graph": lambda w, s: _shown(w, s),
    "resolve": lambda w, s: _shown(w, s, CUR),
    "steps": lambda w, s: _steps_ok(w.env, s, **{AGENT_ID: CUR}),
    "refs": lambda w, s: _refs(_route(w.env, s)),
    "found": lambda w, s: _found(_route(w.env, s)),
}


@pytest.mark.parametrize("look", list(LOOKS))
def test_cache_live_file_disappears(w: World, look: str) -> None:
    files, s = _files("current_tool_use_id"), _sid("current_tool_use_id")
    w.live(files)
    archive = w.sync()
    _age(w.env.claude, archive)
    before = LOOKS[look](w, s)
    assert LOOKS[look](w, s) == before
    for rel in filter(_is_agent_file, files):
        fs_path(w.env.claude / rel).unlink()
    assert LOOKS[look](w, s) == before


@pytest.mark.parametrize("look", list(LOOKS))
@pytest.mark.parametrize("start", ["no-copy", "copy-without-the-agent"])
def test_cache_archive_copy_arrives(w: World, start: str, look: str) -> None:
    files, s = _files("current_tool_use_id"), _sid("current_tool_use_id")
    w.live(files)
    want = LOOKS[look](w, s)
    thin = _without(files, _is_agent_file)
    w.live(thin)
    _age(w.env.claude)
    if start != "no-copy":
        _age(w.other(thin))
    ghost = LOOKS[look](w, s)
    assert LOOKS[look](w, s) == ghost != want
    w.other(files)
    assert LOOKS[look](w, s) == want


def test_cache_archive_copy_arrives_on_the_agent_route(w: World) -> None:
    """Guard: a ghost's page becomes the transcript."""
    files, s = _files("current_tool_use_id"), _sid("current_tool_use_id")
    w.live(_without(files, _is_agent_file))
    _age(w.env.claude)
    assert _agent_ok(w.env, s, CUR)["transcript_state"] == "missing"
    w.other(files)
    d = _agent_ok(w.env, s, CUR)
    assert d["transcript_state"] == "present" and d["messages"]


@pytest.mark.parametrize(("name", "agent"), [
    pytest.param("current_tool_use_id", CUR, id="named-by-a-result"),
    pytest.param("current_prompt_match", PROMPT, id="guard-no-result-names-it"),
])
def test_cache_archived_transcript_grows(w: World, name: str, agent: str) -> None:
    """The archive copy of a lost agent gets more rows (another machine's copy can): its page shows them."""
    files, s = _files(name), _sid(name)
    archive = w.lose(files)
    _age(w.env.claude, archive)
    first = _steps_ok(w.env, s, **{AGENT_ID: agent})
    assert first["total_count"] == 1
    (rel,) = [r for r in files if r.endswith(f"agent-{agent}.jsonl")]
    more = gen.Transcript("p131/more", s, gen.T0, agent_id=agent)
    more.bash(gen.tuid(1314, 1), "ls more", "more.py\n")
    with open(fs_path(archive / rel), "ab") as fh:
        fh.write(more.bytes())
    _touch_later(archive / rel)
    page = _steps_ok(w.env, s, **{AGENT_ID: agent})
    assert [x["input_summary"] for x in page["items"]] == [first["items"][0]["input_summary"], "ls more"]


def test_cache_archived_journal_changes(w: World) -> None:
    files, s, run, members = _journal_case(1315)
    archive = w.lose(files)
    _age(w.env.claude, archive)
    assert _labels(w, s) == {a: (f"journal {a}", "journal") for a in members}
    journal = archive / f"projects/{gen.PROJECT}/{s}/subagents/workflows/{run}/journal.jsonl"
    fs_path(journal).write_bytes(_journal(members, "changed"))
    _touch_later(journal)
    assert _labels(w, s) == {a: (f"changed {a}", "changed") for a in members}


def test_a_second_graph_request_reads_no_transcript(w: World) -> None:
    """Guard: the cached graph of a session with archive copies opens no transcript in any copy."""
    files, s = _files("nested"), _sid("nested")
    archive = w.lose(files)
    _age(w.env.claude, archive)
    first = _graph_ok(w.env, s)
    with open_spy() as seen:
        second = _graph_ok(w.env, s)
    assert second == first
    assert [p for p in seen if p.suffix == ".jsonl"] == []


# ---------------------------------------------------------------------------
# What is read
# ---------------------------------------------------------------------------


def test_no_file_of_another_session_is_read(env: Env, w: World) -> None:
    """Guard: neither in the live tree nor in an archive folder that holds every session."""
    files = {rel: d for n, c in CASES.items() if c["session"] and n != "malformed" for rel, d in _files(n).items()}
    archive = w.lose(files)
    s = _sid("nested")
    with open_spy() as seen:
        _graph_ok(env, s)
        _graph_ok(env, s, PARENT)
        for a in (None, PARENT, CHILD):
            _steps_ok(env, s, **{AGENT_ID: a})
        _agent_ok(env, s, PARENT)
    assert any(p.is_relative_to(_real(archive)) for p in seen)
    # Live sibling sessions can give fork evidence (P1-27); archived ones give nothing.
    assert _foreign(seen, env, s, siblings_ok=True) == []
    assert _foreign(seen, dataclasses.replace(env, claude=archive), s) == []


def test_the_warm_list_opens_no_transcript(w: World) -> None:
    """Guard: the badge of a session with archive copies opens no transcript in any copy."""
    archive = w.lose(_files("nested", "workflow", "internal_mixed"))
    _age(w.env.claude, archive, w.env.cowork_root)
    first = w.env.client.get("/api/conversations").json()
    with open_spy() as seen:
        second = w.env.client.get("/api/conversations").json()
    assert second == first
    assert {r["uuid"]: r.get("subagent_count") for r in first}.items() >= {_sid("nested"): 2, _sid("workflow"): 2}.items()
    assert [p for p in seen if p.suffix == ".jsonl"] == []


def test_a_session_with_no_copy_costs_the_same(w: World) -> None:
    """Guard: the copies of other sessions add no read to the pages of a session that has none."""
    s, agent = _sid("nested"), CHILD

    def cold() -> list[Path]:
        w.live(files)
        _age(w.env.claude)
        for name in ("search-index.sqlite", "search-index.sqlite-wal", "search-index.sqlite-shm"):
            fs_path(w.env.tmp / "explorer" / name).unlink(missing_ok=True)
        with open_spy() as seen:
            _graph_ok(w.env, s)
            _graph_ok(w.env, s, agent)
            _steps_ok(w.env, s, **{AGENT_ID: agent})
            _agent_ok(w.env, s, agent)
        return sorted(p.relative_to(_real(w.env.claude)) for p in seen if p.suffix == ".jsonl")

    files = _files("nested")
    before = cold()
    assert before
    w.other(_files("workflow", "spanning", "internal_mixed"))
    assert cold() == before  # relative to the live folder: no read in the archive


# ---------------------------------------------------------------------------
# Containment: a link in an archive copy cannot escape its project (§9 M7)
# ---------------------------------------------------------------------------

SECRET = "fxp131escapedsecret"


def _link(path: Path, target: Path) -> None:
    fs_path(path.parent).mkdir(parents=True, exist_ok=True)
    try:
        fs_path(path).symlink_to(fs_path(target), target_is_directory=fs_path(target).is_dir())
    except (OSError, NotImplementedError):
        pytest.skip("this OS made no symlink")


@pytest.mark.parametrize("what", ["transcript", "transcript-in-another-project", "folder", "meta", "run-folder",
                                  "journal"])
def test_a_link_in_an_archive_copy_cannot_escape(w: World, what: str) -> None:
    """Guard: the target of the link is never read, and nothing of it is shown."""
    name = "workflow" if what in ("run-folder", "journal") else "current_tool_use_id"
    files, s, agent = _files(name), _sid(name), READ if name == "workflow" else CUR
    sub = f"projects/{gen.PROJECT}/{s}/subagents"
    run = f"{sub}/workflows/{RUN}"
    leaf, lost = {
        "folder": (sub, _is_agent_file), "run-folder": (run, _named("/workflows/")),
        "journal": (f"{run}/journal.jsonl", _named("journal.jsonl")),
        "meta": (f"{sub}/agent-{CUR}.meta.json", _named(".meta.json")),
    }.get(what, (f"{sub}/agent-{CUR}.jsonl", _named(f"agent-{CUR}.jsonl")))
    archive = w.other(_without(files, lost))

    escaped = gen.agent_file("p131/escaped", s, agent, SECRET, SECRET, gen.T0).bytes()
    away = w.env.tmp / "outside"
    if what == "transcript-in-another-project":
        away = archive / "projects" / "-other" / gen.sid(1316) / "subagents"
    secret_files: Files = {
        f"agent-{agent}.jsonl": escaped,
        f"agent-{agent}.meta.json": gen.meta_bytes(gen.meta(SECRET, agent_type=SECRET)),
        "journal.jsonl": gen.jsonl([{"type": "started", "agentId": READ, "label": SECRET, "phase": SECRET}]),
    }
    _put(away, secret_files)
    target = {"folder": away, "run-folder": away, "meta": away / f"agent-{agent}.meta.json",
              "journal": away / "journal.jsonl"}.get(what, away / f"agent-{agent}.jsonl")
    _link(archive / leaf, target)
    w.live(_without(files, _is_agent_file))

    with open_spy() as seen:
        bodies = [w.env.client.get(f"/api/conversations/{s}{tail}") for tail in (
            "/subagents", f"/subagents?resolve={agent}", f"/steps?agent_id={agent}", "/steps",
            f"/subagents/{agent}", "", "/peers?hops=1&subagents=true")]
    assert bodies[0].status_code == 200
    assert [str(r.url) for r in bodies if SECRET in r.text] == []
    assert [p for p in seen if p.is_relative_to(_real(away))] == []
    if what in ("transcript", "transcript-in-another-project", "folder"):
        assert _nodes(bodies[0].json())[CUR]["kind"] == "ghost"


# ---------------------------------------------------------------------------
# Cowork: the inner transcripts of local_<id>/.claude
# ---------------------------------------------------------------------------

CW = CW_CASES["cw_inner_transcripts"]
CW_SID: str = CW["session"]
(CW_AGENT,), (CW_COMPACT,) = CW["inner_agents"], CW["internal"]


def _cowork(w: World, *, inline: bool) -> Files:
    """The Cowork session's files; without ``inline``, its ``audit.jsonl`` has no agent rows."""
    files = {rel: fs_path(CW_FIXTURES / rel).read_bytes() for rel in CW["files"]}
    if not inline:
        (audit,) = [rel for rel in files if rel.endswith("audit.jsonl")]
        rows = [line for line in files[audit].splitlines(keepends=True)
                if not json.loads(line).get("parent_tool_use_id")]
        assert len(rows) < len(files[audit].splitlines())
        files[audit] = b"".join(rows)
    return files


def _cowork_live(w: World, files: Files) -> None:
    w.n += 1
    app = w.env.tmp / f"desktop{w.n}"
    _put(app / "local-agent-mode-sessions", files)
    w.mp.setenv("CLAUDE_DESKTOP_APP_DIR", str(app))
    w.env.cowork_root = app / "local-agent-mode-sessions"
    _reset()


@pytest.mark.parametrize("look", ["graph", "agent", "internal-run", "steps", "refs", "cache"])
@pytest.mark.parametrize("inline", [True, False], ids=["inline", "inner-only"])
def test_cowork_inner_files_lost(w: World, inline: bool, look: str) -> None:
    """The live session folder lost its inner Claude Code files; the archive keeps them."""
    files = _cowork(w, inline=inline)
    w.live({})
    _cowork_live(w, files)

    def shown() -> Any:
        if look in ("graph", "cache"):
            return _shown(w, CW_SID)
        if look == "refs":
            return _refs(_route(w.env, CW_SID))
        agent = CW_COMPACT if look == "internal-run" else CW_AGENT
        if look == "steps":
            return _steps_ok(w.env, CW_SID, **{AGENT_ID: agent})
        d = _agent_ok(w.env, CW_SID, agent)
        return d["agent_id"], d["transcript_state"], d["name"], [m["uuid"] for m in d["messages"]]

    before = shown()
    w.sync()
    if look == "cache":
        assert shown() == before
        for rel in (r for r in files if "/.claude/" in r):
            fs_path(w.env.cowork_root / rel).unlink()
    else:
        _cowork_live(w, _without(files, _named("/.claude/")))
    assert shown() == before


def test_cowork_full_copy_changes_nothing(w: World) -> None:
    """Guard: one node per agent, also when the archive holds the same files."""
    w.live({})
    before = _shown(w, CW_SID)
    assert set(before["agents"]) == {CW_AGENT, CW_COMPACT}
    w.sync()
    assert _shown(w, CW_SID) == before
