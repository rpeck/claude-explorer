"""Issue #46 Phase 1, P1-03: the synthetic subagent and Codex fixtures.

``backend/tests/fixtures/subagents_gen.py`` writes them. These tests check
the fixtures, not the feature: the generator is deterministic, every named
case exists, every file parses (with today's readers where they exist), and
the checked-in copies under ``fixtures/subagents/`` and
``fixtures/codex_subagents/`` equal a fresh generation.

Today's readers do not know workflows, journals, or internal runs (later
nodes add them), so those files are only checked as JSON lines.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from backend import cc_subagents
from backend.cc_jsonl_io import discover_jsonl_files
from backend.claude_code_reader import read_claude_code_conversation
from backend.codex.history import parent_uuid
from backend.codex.home import find_rollouts
from backend.codex.projection import project_rollout
from backend.codex.rollout import read_rollout
from backend.tests.fixtures import subagents_gen as gen

CLAUDE_CASES = {
    "legacy", "legacy_no_session_id", "current_tool_use_id", "current_prompt_match",
    "equal_prompt_other_session", "nested", "workflow", "send_message", "same_prompt",
    "internal_only", "internal_mixed", "ghost", "progress_2026_03", "meta_trailing_bytes",
    "old_shapes", "spanning", "both_layouts_same_id", "dangling_tool_use_id", "chat_only",
    "tools_only", "malformed", "live", "many_agents_295", "long_agent_426",
}
CODEX_CASES = {
    "cx_root", "cx_child", "cx_grandchild", "cx_fork", "cx_fork_of_fork", "cx_fork_and_spawn",
    "cx_old_format", "cx_review", "cx_compact", "cx_no_spawn_call",
}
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
    for tree in ("claude", "codex"):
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
