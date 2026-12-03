"""Issue #46 P1-06: the coder's own checks of the archive copy of subagent files.

The tester's suite is ``test_46_archive_fix.py``; these are small guards for
the rules the coder relies on: every subagent file kind is copied (workflow
transcripts and metas, journals, internal runs, isFork side files), nothing
that escapes its project is copied, the copies serve the agent routes after
the live files are gone, and machine sharing lists the same files.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from backend.tests.fixtures import subagents_gen as gen
from backend.tests.test_cc_archive_copy import Env, _fs, env  # noqa: F401  (the fixture)


def _cases(e: Env) -> dict[str, dict[str, Any]]:
    gen.write(e.claude_dir.parent, big=False)  # claude/, codex/, outside/ next to the env's dirs
    return {c["name"]: c for c in json.loads((e.claude_dir / "cases.json").read_text(encoding="utf-8"))}


def _mirror(e: Env) -> Path:
    return e.machine() / "claude-code"


def test_every_subagent_file_kind_is_copied_once_and_grows(env: Env) -> None:  # noqa: F811
    cases = _cases(env)
    env.adapter_sync("CLAUDE_CODE")
    for name in ("live", "is_fork_agent"):
        for rel in cases[name]["files"]:
            live = env.claude_dir / rel
            assert _fs(_mirror(env) / rel).read_bytes() == live.read_bytes(), rel

    before = env.archive_files()
    env.adapter_sync("CLAUDE_CODE")
    assert env.archive_files() == before, "a second pass wrote bytes"

    journal = next(r for r in cases["live"]["files"] if r.endswith("journal.jsonl"))
    with open(env.claude_dir / journal, "ab") as fh:
        fh.write(b'{"type": "result", "agentId": "a460064000000000a"}\n')
    env.adapter_sync("CLAUDE_CODE")
    assert _fs(_mirror(env) / journal).read_bytes() == (env.claude_dir / journal).read_bytes()


def test_files_that_resolve_outside_their_project_are_not_copied(env: Env) -> None:  # noqa: F811
    cases = _cases(env)
    links = cases["live"]["symlinks"]
    if not links:
        return  # this OS made no symlinks
    env.adapter_sync("CLAUDE_CODE")
    copied = "\n".join(env.archive_files())
    for agent_id in cases["live"]["escaped_agents"]:
        assert agent_id not in copied
    outside = {f.read_bytes() for f in (env.claude_dir.parent / "outside").rglob("*") if f.is_file()}
    assert outside and not outside & set(env.archive_files().values())


def test_archive_copies_serve_workflow_agents_after_the_live_files_are_gone(env: Env) -> None:  # noqa: F811
    from backend.cc_subagents import discover_session_files

    live = _cases(env)["live"]
    env.adapter_sync("CLAUDE_CODE")
    shutil.rmtree(env.claude_dir / "projects" / live["project"])

    store = env.store()
    for agent_id in live["agents"]:
        found = store.find_agent(live["session"], agent_id)
        assert found is not None and found[0].is_relative_to(env.data_dir), agent_id
        assert store.get_agent_conversation(live["session"], agent_id) is not None
    session_file = found[0]
    files = discover_session_files(session_file)
    assert {a.agent_id for a in files.agents if a.is_internal} == set(live["internal"])
    assert next(w for w in files.workflows if w.run_id == live["workflow_runs"][0]).journal is not None
    keys = {p for p in store._cc_agent_files() if p.is_relative_to(env.data_dir)}
    assert {p.stem.removeprefix("agent-") for p in keys} >= set(live["agents"])


def test_agent_key_keeps_workflow_runs_and_sessions_apart() -> None:
    from backend.store import _agent_key

    base = Path("/p/proj/s1/subagents")
    a = _agent_key(base / "workflows" / "r1" / "agent-x.jsonl")
    b = _agent_key(base / "workflows" / "r2" / "agent-x.jsonl")
    c = _agent_key(Path("/p/proj/s2/subagents/workflows/r1/agent-x.jsonl"))
    assert len({a, b, c, _agent_key(base / "agent-x.jsonl")}) == 4
    assert a[0] == "s1"


def test_machine_sharing_lists_the_new_files(env: Env) -> None:  # noqa: F811
    from backend.machines import _cc_sessions

    cases = _cases(env)
    sessions = _cc_sessions(env.claude_dir, None)
    listed = {b for s in sessions for b, _ in s.files}
    for name in ("live", "is_fork_agent"):
        for rel in cases[name]["files"]:
            assert f"claude-code/{rel}" in listed, rel
