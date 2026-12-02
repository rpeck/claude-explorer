"""Issue #46 Phase 1, P1-03: the synthetic subagent and Codex fixtures.

``backend/tests/fixtures/subagents_gen.py`` writes them. These tests check
the fixtures, not the feature: the generator is deterministic, every named
case exists, every file parses (with today's readers where they exist), and
the checked-in copies under ``fixtures/subagents/``,
``fixtures/codex_subagents/``, and ``fixtures/cowork_subagents/`` equal a
fresh generation. P1-03b added the shapes of the P1-00 audit
(``PLANS/contracts/46-phase1/audit.md``): Claude Code ``/branch`` forks,
``continued-in``, ``isFork`` agents and side files, the meta nesting keys,
Cowork subagents, and the Codex 0.170.0 review, guardian, and memory threads.

Today's readers do not know workflows, journals, or internal runs (later
nodes add them), so those files are only checked as JSON lines.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from backend import cc_subagents, session_state
from backend.cc_jsonl_io import discover_jsonl_files
from backend.claude_code_reader import read_claude_code_conversation
from backend.codex.history import parent_uuid
from backend.codex.home import find_rollouts
from backend.codex.projection import _own_start, project_rollout
from backend.codex.rollout import read_rollout
from backend.cowork_reader import iter_cowork_session_dirs, read_cowork_conversation
from backend.tests.fixtures import subagents_gen as gen

CLAUDE_CASES = {
    "legacy", "legacy_no_session_id", "current_tool_use_id", "current_prompt_match",
    "equal_prompt_other_session", "nested", "workflow", "send_message", "same_prompt",
    "internal_only", "internal_mixed", "ghost", "progress_2026_03", "meta_trailing_bytes",
    "old_shapes", "spanning", "both_layouts_same_id", "dangling_tool_use_id", "chat_only",
    "tools_only", "malformed", "live", "many_agents_295", "long_agent_426",
    "branch_source", "branch_fork", "branch_fork_of_fork", "continued_in", "continued_in_target",
    "is_fork_agent", "nesting_keys",
}
CODEX_CASES = {
    "cx_root", "cx_child", "cx_grandchild", "cx_fork", "cx_fork_of_fork", "cx_fork_and_spawn",
    "cx_old_format", "cx_review", "cx_compact", "cx_no_spawn_call",
    "cx_root_170", "cx_spawn_copied_history", "cx_review_170", "cx_guardian_review", "cx_guardian_internal",
    "cx_memory_consolidation", "cx_memory_internal",
}
COWORK_CASES = {"cw_inline_subagents", "cw_inner_transcripts"}
BIG = {"many_agents_295", "long_agent_426"}


@pytest.fixture(scope="module")
def full(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, bool]:
    """The full set on disk (big cases and symlinks), and whether the links were made."""
    root = tmp_path_factory.mktemp("subagents_full")
    return root, gen.write(root)


def _cases(root: Path, tree: str) -> list[dict[str, Any]]:
    return json.loads((root / tree / "cases.json").read_text())


def _by_name(root: Path, tree: str) -> dict[str, dict[str, Any]]:
    return {c["name"]: c for c in _cases(root, tree)}


def test_generation_is_deterministic() -> None:
    for kw in ({}, {"big": False, "symlinks": False}):
        a, b = gen.build(**kw), gen.build(**kw)
        assert a.files == b.files
        assert a.links == b.links


def test_checked_in_files_equal_a_fresh_generation() -> None:
    out = gen.build(big=False, symlinks=False)
    for tree, folder in gen.CHECKED_IN.items():
        expected = {rel.removeprefix(f"{tree}/"): data for rel, data in out.files.items() if rel.startswith(f"{tree}/")}
        on_disk = {
            p.relative_to(folder).as_posix(): p.read_bytes()
            for p in folder.rglob("*") if p.is_file() and p.name != ".gitattributes"
        }
        assert sorted(on_disk) == sorted(expected), f"run: uv run python {Path(gen.__file__).relative_to(gen.REPO)} --fixtures"
        assert [r for r in expected if on_disk[r] != expected[r]] == []
        assert (folder / ".gitattributes").read_bytes() == gen.GITATTRIBUTES


def test_checked_in_set_has_no_big_case_and_no_link() -> None:
    names = {c["name"] for c in json.loads((gen.CHECKED_IN["claude"] / "cases.json").read_text())}
    assert names == CLAUDE_CASES - BIG
    assert not any(p.is_symlink() for folder in gen.CHECKED_IN.values() for p in folder.rglob("*"))


def test_every_named_case_exists(full: tuple[Path, bool]) -> None:
    root, made = full
    assert set(_by_name(root, "claude")) == CLAUDE_CASES
    assert set(_by_name(root, "codex")) == CODEX_CASES
    assert set(_by_name(root, "cowork")) == COWORK_CASES
    for tree in ("claude", "codex", "cowork"):
        for case in _cases(root, tree):
            assert case["files"], case["name"]
            for rel in case["files"]:
                assert (root / tree / rel).is_file(), rel
            if made:
                for rel in case.get("symlinks", []):
                    assert (root / tree / rel).is_symlink(), rel


def _jsonl_rows(path: Path) -> list[Any]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _first_object(path: Path) -> Any:
    return json.JSONDecoder().raw_decode(path.read_text(encoding="utf-8").lstrip())[0]


def test_every_file_parses(full: tuple[Path, bool]) -> None:
    root, _ = full
    malformed = {f"claude/{rel}" for c in _cases(root, "claude") for rel in c["malformed"]}
    assert len(malformed) == 3
    for rel in gen.build().files:
        path = root / rel
        parse = _first_object if rel.endswith(".meta.json") else _jsonl_rows if rel.endswith(".jsonl") else lambda p: json.loads(p.read_text())
        if rel in malformed:
            with pytest.raises(ValueError):
                parse(path)
            continue
        value = parse(path)
        rows = value if rel.endswith(".jsonl") else [value]
        assert rows and all(isinstance(r, (dict, list)) for r in rows), rel


def test_claude_code_sessions_read_with_todays_reader(full: tuple[Path, bool]) -> None:
    root, _ = full
    claude = root / "claude"
    sessions = {c["session"]: c for c in _cases(root, "claude") if c["session"]}
    found = {p.stem: p for p in discover_jsonl_files(claude)}
    assert set(found) == set(sessions)
    for uuid, path in found.items():
        conv = read_claude_code_conversation(path)
        assert conv is not None and conv["chat_messages"], uuid
        assert conv["uuid"] == uuid


def test_discovery_lists_the_current_legacy_and_workflow_agents(full: tuple[Path, bool]) -> None:
    """P1-05 lists workflow agents too; unknown-layout files and internal runs stay out of ``discover_agents``."""
    root, _ = full
    project_root = root / "claude" / "projects"
    for case in _cases(root, "claude"):
        project = project_root / case["project"]
        expected = {a for a, layout in case["agents"].items() if layout in ("current", "legacy", "workflow")}
        if case["session"] is None:
            # legacy_no_session_id: a file with no owner.
            assert [cc_subagents.legacy_session_id(project / f"agent-{a}.jsonl") for a in expected] == [None]
            continue
        session_file = project / f"{case['session']}.jsonl"
        agents = cc_subagents.discover_agents(session_file)
        assert {a.agent_id for a in agents} == expected, case["name"]
        bad = {Path(m).name for m in case["malformed"]}
        for agent in agents:
            if agent.layout == "legacy":
                assert cc_subagents.legacy_session_id(agent.path) == case["session"]
            if agent.path.name in bad:
                continue
            conv = cc_subagents.read_agent_conversation(session_file, agent, cached=False)
            assert conv is not None and conv["chat_messages"], (case["name"], agent.agent_id)


def test_the_big_cases_have_their_size(full: tuple[Path, bool]) -> None:
    root, _ = full
    cases = _by_name(root, "claude")
    project = root / "claude" / "projects" / gen.PROJECT
    many = cases["many_agents_295"]
    assert len(cc_subagents.discover_agents(project / f"{many['session']}.jsonl")) == gen.BIG_AGENTS == 295
    (agent_id,) = cases["long_agent_426"]["agents"]
    rows = _jsonl_rows(project / cases["long_agent_426"]["session"] / "subagents" / f"agent-{agent_id}.jsonl")
    calls = [b for r in rows if r["type"] == "assistant" for b in r["message"]["content"] if b["type"] == "tool_use"]
    assert len(calls) == gen.LONG_CALLS == 426


def test_codex_rollouts_read_with_todays_reader(full: tuple[Path, bool]) -> None:
    root, _ = full
    home = root / "codex"
    cases = _cases(root, "codex")
    assert {r.thread_id for r in find_rollouts(home)} == {c["thread"] for c in cases}
    for case in cases:
        (rel,) = case["files"]
        read = read_rollout(home / rel)
        assert read.damaged_lines == 0, case["name"]
        meta = next(r.payload for r in read.records if r.type == "session_meta")
        assert meta["id"] == case["thread"]
        assert project_rollout(read.records, thread_id=case["thread"])["chat_messages"], case["name"]
        # Today's merged parent (fork, else old-format, else spawn) names the expected thread.
        assert parent_uuid(meta, case["thread"]) == case.get("parent"), case["name"]


def test_codex_fork_and_spawn_evidence_is_where_h5_reads_it(full: tuple[Path, bool]) -> None:
    """§9 H5: a fork has forked_from_id and nothing else; a subagent has thread_spawn,
    or thread_source subagent plus a top-level parent_thread_id."""
    root, _ = full
    metas = {}
    for case in _cases(root, "codex"):
        read = read_rollout(root / "codex" / case["files"][0])
        metas[case["name"]] = next(r.payload for r in read.records if r.type == "session_meta")
    spawn = lambda m: m["source"]["subagent"]["thread_spawn"]["parent_thread_id"] if isinstance(m["source"], dict) else None
    assert metas["cx_fork"]["forked_from_id"] == gen.CX_ROOT and metas["cx_fork"]["source"] == "cli"
    assert "parent_thread_id" not in metas["cx_fork"]
    assert metas["cx_fork_of_fork"]["forked_from_id"] == gen.CX_FORK
    both = metas["cx_fork_and_spawn"]
    assert both["forked_from_id"] == gen.CX_ROOT and spawn(both) == gen.CX_ROOT
    old = metas["cx_old_format"]
    assert old["thread_source"] == "subagent" and old["parent_thread_id"] == gen.CX_ROOT and old["source"] == "cli"
    assert spawn(metas["cx_grandchild"]) == gen.CX_CHILD
    assert metas["cx_review"]["source"] == {"subagent": "review"}
    assert metas["cx_compact"]["source"] == {"subagent": "compact"}
    # Only the receiver_thread_ids of a spawn_agent item link a child exactly (CX2).
    named = set()
    for name in ("cx_root", "cx_child"):
        read = read_rollout(root / "codex" / _by_name(root, "codex")[name]["files"][0])
        named |= {t for r in read.records if r.type == "event_msg"
                  for item in [r.payload.get("item") or {}] if item.get("type") == "CollabAgentToolCall"
                  for t in item["receiver_thread_ids"]}
    assert named == {gen.CX_CHILD, gen.CX_GRANDCHILD, gen.CX_FORK_AND_SPAWN, gen.CX_OLD_FORMAT}


def test_the_symlinks_resolve_outside_the_project(full: tuple[Path, bool]) -> None:
    root, made = full
    if not made:
        pytest.skip("this OS cannot make symlinks here")
    live = _by_name(root, "claude")["live"]
    assert len(live["symlinks"]) == 3
    project = os.path.realpath(root / "claude" / "projects" / gen.LIVE_PROJECT)
    for rel in live["symlinks"]:
        real = os.path.realpath(root / "claude" / rel)
        assert os.path.exists(real) and not real.startswith(project + os.sep), rel
        assert Path(real).is_relative_to(os.path.realpath(root / "outside"))


def test_the_cli_refuses_a_folder_that_is_not_empty(tmp_path: Path) -> None:
    (tmp_path / "keep.txt").write_text("x")
    with pytest.raises(SystemExit):
        gen.main(["--out", str(tmp_path)])
    assert [p.name for p in tmp_path.iterdir()] == ["keep.txt"]


# ---------------------------------------------------------------------------
# P1-03b: the audit's shapes
# ---------------------------------------------------------------------------


def _session_rows(root: Path, case: dict[str, Any]) -> list[dict[str, Any]]:
    return _jsonl_rows(root / "claude" / "projects" / case["project"] / f"{case['session']}.jsonl")


def test_branch_forks_copy_records_with_forked_from(full: tuple[Path, bool]) -> None:
    """Audit §3.2: every copied record gets a new uuid and sessionId, a re-chained parentUuid,
    isSidechain false, and forkedFrom {sessionId, messageUuid}; the fork point is the last one."""
    root, _ = full
    cases = _by_name(root, "claude")
    for name in ("branch_fork", "branch_fork_of_fork"):
        case = cases[name]
        rows, source = _session_rows(root, case), _session_rows(root, _by_session(cases)[case["forked_from"]])
        copied, new = rows[: case["copied"]], rows[case["copied"]:]
        assert new and len(source) >= case["copied"], name
        for i, (r, s) in enumerate(zip(copied, source, strict=False)):
            assert r["forkedFrom"] == {"sessionId": case["forked_from"], "messageUuid": s["uuid"]}, name
            assert r["sessionId"] == case["session"] and r["uuid"] != s["uuid"] and r["isSidechain"] is False
            assert r["message"] == s["message"] and r["timestamp"] == s["timestamp"]
            assert r["parentUuid"] == (rows[i - 1]["uuid"] if i else None)
        assert copied[-1]["forkedFrom"]["messageUuid"] == case["fork_point"]
        assert all("forkedFrom" not in r for r in new)
        assert new[0]["parentUuid"] == copied[-1]["uuid"]
    assert cases["branch_fork_of_fork"]["forked_from"] == cases["branch_fork"]["session"]
    # The source went on after the branch point.
    assert len(_session_rows(root, cases["branch_source"])) > cases["branch_fork"]["copied"]
    assert all("forkedFrom" not in r for r in _session_rows(root, cases["branch_source"]))


def _by_session(cases: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {c["session"]: c for c in cases.values() if c["session"]}


def test_continued_in_names_an_existing_target(full: tuple[Path, bool]) -> None:
    root, _ = full
    cases = _by_name(root, "claude")
    case, target = cases["continued_in"], cases["continued_in_target"]
    rows = _session_rows(root, case)
    last = rows[-1]
    assert set(last) == {"type", "sessionId", "timestamp", "continuedInSessionId"}
    assert last == {**last, "type": "continued-in", "sessionId": case["session"], "continuedInSessionId": target["session"]}
    assert case["continued_in"] == target["session"] and target["continued_from"] == case["session"]
    assert session_state.cc_end_after_last_turn(rows)
    assert not any(r.get("type") == "continued-in" for r in _session_rows(root, target))


def test_is_fork_agent_and_side_files(full: tuple[Path, bool]) -> None:
    """Audit §3.4: isFork metas, and the side-file key sets."""
    root, _ = full
    case = _by_name(root, "claude")["is_fork_agent"]
    sub = root / "claude" / "projects" / case["project"] / case["session"] / "subagents"
    (fork,) = case["is_fork"]
    fork_meta = _first_object(sub / f"agent-{fork}.meta.json")
    assert fork_meta["isFork"] is True and "toolUseId" not in fork_meta
    keys = {
        "forked-skill.json": {"skillName", "attributionName", "effort"},
        "forked-skill.marker.json": {"skillName", "forkedSkill"},
        "prefix.json": {"v", "by", "state", "outlines"},
    }
    seen = set()
    for agent, kinds in case["side_files"].items():
        assert (sub / f"agent-{agent}.jsonl").is_file() and agent in case["agents"]
        for kind in kinds:
            assert set(json.loads((sub / f"agent-{agent}.{kind}").read_text())) == keys[kind]
            seen.add(kind)
    assert seen == set(keys)
    assert {a.agent_id for a in cc_subagents.discover_agents(sub.parent.parent / f"{case['session']}.jsonl")} == set(case["agents"])


def test_nesting_keys_are_the_only_exact_evidence(full: tuple[Path, bool]) -> None:
    root, _ = full
    case = _by_name(root, "claude")["nesting_keys"]
    sub = root / "claude" / "projects" / case["project"] / case["session"] / "subagents"
    keys = set()
    for child, caller in case["parents"].items():
        m = _first_object(sub / f"agent-{child}.meta.json")
        assert "toolUseId" not in m
        caller_rows = _jsonl_rows(sub / f"agent-{caller}.jsonl")
        calls = {b["id"] for r in caller_rows if r["type"] == "assistant" for b in r["message"]["content"] if b["type"] == "tool_use"}
        if "parentAgentId" in m:
            assert m["parentAgentId"] == caller and "enclosingToolUseId" not in m
        else:
            assert m["enclosingToolUseId"] in calls
        keys |= {"parentAgentId", "enclosingToolUseId"} & set(m)
        # No result names the child: the meta key is the only exact link.
        assert not any(isinstance(r.get("toolUseResult"), dict) and r["toolUseResult"].get("agentId") == child for r in caller_rows)
    assert keys == {"parentAgentId", "enclosingToolUseId"}


def test_cowork_subagents(full: tuple[Path, bool]) -> None:
    """Audit §5: inline rows whose parent_tool_use_id is an Agent or Task call in the same
    file, and inner Claude Code transcripts under local_<id>/.claude/projects/."""
    root, _ = full
    cowork = root / "cowork"
    cases = _cases(root, "cowork")
    dirs = {d.name: d for d in iter_cowork_session_dirs(cowork)}
    assert set(dirs) == {f"local_{c['session']}" for c in cases}
    for case in cases:
        d = dirs[f"local_{case['session']}"]
        conv = read_cowork_conversation(d)
        assert conv is not None and conv["chat_messages"] and conv["uuid"] == case["session"]
        rows = _jsonl_rows(d / "audit.jsonl")
        calls = {b["id"]: b["name"] for r in rows if r["type"] == "assistant" for b in r["message"]["content"] if b["type"] == "tool_use"}
        parents = {r["parent_tool_use_id"] for r in rows if r.get("parent_tool_use_id")}
        assert {p: calls[p] for p in parents} == case["subagents"]
        # Each subagent has a prompt, an assistant turn, and a tool result of its own; the main stream has null.
        for call in parents:
            inner = [r for r in rows if r.get("parent_tool_use_id") == call]
            assert {r["type"] for r in inner} == {"user", "assistant"} and len(inner) >= 3
        assert any(r.get("parent_tool_use_id", "x") is None and r["type"] == "user" for r in rows)
        inner_agents = case.get("inner_agents", {})
        claude = d / ".claude"
        if not inner_agents:
            assert not claude.exists()
            continue
        sidecar = json.loads(d.with_suffix(".json").read_text())
        (session_file,) = discover_jsonl_files(claude)
        assert session_file.stem == sidecar["cliSessionId"] == case["cli_session"]
        assert read_claude_code_conversation(session_file)["chat_messages"]
        agents = cc_subagents.discover_agents(session_file)
        assert {a.agent_id for a in agents} == set(inner_agents)
        for agent in agents:
            assert _first_object(agent.path.with_suffix(".meta.json"))["toolUseId"] == inner_agents[agent.agent_id] in calls
        for run in case["internal"]:
            assert (session_file.parent / session_file.stem / "subagents" / f"agent-{run}.jsonl").is_file()


def test_codex_0170_threads(full: tuple[Path, bool]) -> None:
    """Audit §2: review, guardian, and memory threads name their spawning thread
    (parent_thread_id) and their root (session_id); a spawned child with copied history
    has forked_from_id and thread_spawn."""
    root, _ = full
    cases = _by_name(root, "codex")
    reads = {name: read_rollout(root / "codex" / c["files"][0]) for name, c in cases.items()}
    metas = {name: next(r.payload for r in read.records if r.type == "session_meta") for name, read in reads.items()}
    expected = {
        "cx_review_170": ({"subagent": "review"}, "subagent", gen.CX_ROOT_170),
        "cx_guardian_review": ({"subagent": {"other": "guardian"}}, "guardian_review", gen.CX_SPAWN_COPIED),
        "cx_guardian_internal": ({"internal": "guardian"}, "guardian_review", gen.CX_ROOT_170),
        "cx_memory_consolidation": ({"subagent": "memory_consolidation"}, "memory_consolidation", gen.CX_ROOT_170),
        "cx_memory_internal": ({"internal": "memory_consolidation"}, "memory_consolidation", gen.CX_ROOT_170),
    }
    for name, (source, thread_source, parent) in expected.items():
        m = metas[name]
        assert (m["source"], m["thread_source"], m["parent_thread_id"]) == (source, thread_source, parent), name
        assert m["session_id"] == gen.CX_ROOT_170 != m["id"] and "forked_from_id" not in m
        assert cases[name]["parent"] == parent and cases[name]["root"] == gen.CX_ROOT_170

    copied = metas["cx_spawn_copied_history"]
    assert copied["forked_from_id"] == gen.CX_ROOT_170 == copied["source"]["subagent"]["thread_spawn"]["parent_thread_id"]
    assert copied["session_id"] == gen.CX_ROOT_170 and "parent_thread_id" not in copied
    records = reads["cx_spawn_copied_history"].records
    foreign = [i for i, r in enumerate(records) if r.type == "session_meta" and r.payload["id"] == gen.CX_ROOT_170]
    assert foreign == [1]
    start = _own_start(records, gen.CX_SPAWN_COPIED)
    assert start - 1 == cases["cx_spawn_copied_history"]["copied_records"] == copied["forked_from_ordinal_exclusive"]
    assert records[start].payload["turn_attribution"]["parent_turn_id"]
    root_read = reads["cx_root_170"]
    named = {t for r in root_read.records if r.type == "event_msg"
             for item in [r.payload.get("item") or {}] if item.get("type") == "CollabAgentToolCall"
             for t in item["receiver_thread_ids"]}
    assert named == {gen.CX_SPAWN_COPIED}
