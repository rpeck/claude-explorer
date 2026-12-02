"""K4 (fixture part), P1-04: scripts/count_subagents.py on the synthetic fixtures.

Each row must equal the number that the generator's cases.json files imply,
and the output must hold counts only: no path, id, or title. Synthetic data
only; the script gets explicit folders and a HOME inside tmp_path, so it
never reads a real ~/.claude or ~/.codex.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "count_subagents.py"
GEN = REPO / "backend" / "tests" / "fixtures" / "subagents_gen.py"


@pytest.fixture(scope="module")
def fx(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("count") / "fx"
    subprocess.run([sys.executable, str(GEN), "--out", str(out)], check=True, capture_output=True)
    return out


def _run(fx: Path, *extra: str) -> str:
    env = {**os.environ, "HOME": str(fx), "USERPROFILE": str(fx),
           "CLAUDE_DIR": str(fx / "claude"), "CODEX_HOME": str(fx / "codex")}
    args = ["--claude-dir", str(fx / "claude"), "--codex-home", str(fx / "codex"), "--cowork-root", str(fx / "cowork")]
    res = subprocess.run([sys.executable, str(SCRIPT), *args, *extra], env=env, capture_output=True, text=True, check=True)
    assert res.stderr == ""
    return res.stdout


def _cases(fx: Path, tree: str) -> list[dict]:
    return json.loads((fx / tree / "cases.json").read_text(encoding="utf-8"))


def _expected(fx: Path) -> dict[str, int]:
    cc, cx, cw = _cases(fx, "claude"), _cases(fx, "codex"), _cases(fx, "cowork")
    layouts = [v for c in cc for v in c["agents"].values()]
    internal = [i for c in cc for i in c["internal"]]
    links = [s for c in cc for s in c["symlinks"]]
    return {
        "legacy": layouts.count("legacy"),
        "current": layouts.count("current"),
        "workflow": layouts.count("workflow"),
        "internal_compact": sum(i.startswith("acompact-") for i in internal),
        "internal_aside_question": sum(i.startswith("aside_question-") for i in internal),
        "unknown_owner": sum(list(c["agents"].values()).count("legacy") for c in cc if c["session"] is None),
        "forks": sum("forked_from" in c for c in cc),
        "continued": sum("continued_in" in c for c in cc),
        "is_fork_agents": sum(len(c.get("is_fork", [])) for c in cc),
        "codex_subagents": sum(c["kind"] == "subagent" for c in cx),
        "codex_internal": sum(c["kind"] == "compact" for c in cx),
        "codex_forks": sum(c["kind"] == "fork" for c in cx),
        "codex_review": sum(c["kind"] == "review" for c in cx),
        "codex_guardian_review": sum(c["kind"] == "guardian_review" for c in cx),
        "codex_memory_consolidation": sum(c["kind"] == "memory_consolidation" for c in cx),
        "cowork_subagents": sum(len(c["subagents"]) for c in cw),
        "cowork_inner_agents": sum(len(c.get("inner_agents", {})) for c in cw),
        "cowork_inner_internal": sum(len(c.get("internal", [])) for c in cw),
        "unknown_layout": sum(len(c.get("unknown_layouts", [])) for c in cc),
        # Windows without the symlink privilege makes no links (the generator warns).
        "skipped_outside": sum(os.path.islink(fx / "claude" / s) for s in links),
    }


def test_rows_match_cases(fx: Path) -> None:
    got = json.loads(_run(fx, "--json"))
    want = _expected(fx)
    assert got == want
    # The fixtures exercise every row (a zero would hide a broken rule).
    assert all(v > 0 for k, v in want.items() if k != "skipped_outside")


def test_text_rows_equal_json(fx: Path) -> None:
    got = json.loads(_run(fx, "--json"))
    numbers = [int(line.rsplit(None, 1)[1]) for line in _run(fx).splitlines()]
    assert numbers == list(got.values())


def test_output_has_no_path_id_or_title(fx: Path) -> None:
    out = _run(fx) + _run(fx, "--json")
    secrets = {str(fx), "fixture", "/home/", "fx"}
    for tree in ("claude", "codex", "cowork"):
        for c in _cases(fx, tree):
            secrets |= set(c["files"])
            secrets |= {v for k in ("session", "thread", "parent", "root", "forked_from", "fork_point",
                                    "continued_in", "continued_from", "cli_session") if isinstance(v := c.get(k), str)}
            for k in ("agents", "subagents", "inner_agents", "parents", "side_files"):
                secrets |= set(c.get(k, {}))
            for k in ("internal", "ghosts", "is_fork", "workflow_runs", "escaped_agents"):
                secrets |= set(c.get(k, []))
    leaked = sorted(s for s in secrets if s.lower() in out.lower())
    assert leaked == []
