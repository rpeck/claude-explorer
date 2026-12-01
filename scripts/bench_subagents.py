#!/usr/bin/env python3
"""Baseline timings of the Conversation List and the subagent detail paths (#46 P1-02).

    uv run python scripts/bench_subagents.py [--runs 10] [--scratch DIR] [--json]

Each sample runs in a fresh process, so "cold" means a new server process:
- list_cold: the first ``store.list_conversations(source="CLAUDE_CODE")`` call
  (the /api/conversations store call), with the summary cache filled on disk.
- list_warm: the second call in the same process.
- list_logic_bump: the first call with an empty summary cache, as after a
  ``LOGIC_VERSION`` change wipes it (a fresh cache folder per run).
- detail_cold / detail_warm: ``store.get_conversation_dict`` of the session
  with the most agent files, first and second call.
- peak RSS of the measuring process (not its ProcessPool workers).

The app reads Claude Code sessions from ``CLAUDE_DIR`` (default ~/.claude), as
it does at runtime. Everything else points into the scratch folder: HOME (so
no ~/.claude-explorer file is read or written), the data dir with the summary
cache and search index beside it, an empty CODEX_HOME, and an empty Desktop
app dir. The output holds timings, counts, and sizes only: no ids or paths.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def median(xs: list[float]) -> float:
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def p90(xs: list[float]) -> float:
    """Nearest-rank 90th percentile: the 9th of 10 samples."""
    s = sorted(xs)
    return s[max(0, -(-9 * len(s) // 10) - 1)]


def _peak_rss_mb() -> float:
    import resource

    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss / 2**20 if sys.platform == "darwin" else rss / 2**10  # bytes vs KiB


def _child(mode: str, uuid: str | None) -> dict[str, float]:
    """One sample in this (fresh) process; the env already points at the scratch dirs."""
    sys.path.insert(0, str(REPO))
    from backend.store import ConversationStore

    store = ConversationStore()
    if mode == "list":
        call = lambda: store.list_conversations(source="CLAUDE_CODE")
    else:
        call = lambda: store.get_conversation_dict(uuid)
    t0 = time.perf_counter()
    first = call()
    t1 = time.perf_counter()
    call()
    t2 = time.perf_counter()
    assert first, "empty result: the corpus or the session was not found"
    return {"cold_ms": (t1 - t0) * 1e3, "warm_ms": (t2 - t1) * 1e3, "rss_mb": _peak_rss_mb()}


def _corpus(claude_dir: Path) -> tuple[dict[str, int], str | None, int]:
    """Corpus counts, and the session with the most agent files (id kept in memory only)."""
    from backend import cc_subagents
    from backend.cc_jsonl_io import discover_jsonl_files

    sessions = list(discover_jsonl_files(claude_dir))
    agents = list(cc_subagents.iter_agent_files(claude_dir))
    total = sum(p.stat().st_size for p in [*sessions, *agents])
    top, session = max(((len(cc_subagents.discover_agents(s)), s.stem) for s in sessions), default=(0, None))
    corpus = {"sessions": len(sessions), "agent_files": len(agents), "total_bytes": total}
    return corpus, session, top


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--scratch", type=Path, help="scratch folder (default: a new temp folder)")
    ap.add_argument("--json", action="store_true", help="print JSON instead of a table")
    ap.add_argument("--child", choices=["list", "detail"], help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.child:
        print(json.dumps(_child(args.child, os.environ.get("BENCH_SESSION"))))
        return 0

    claude_dir = Path(os.environ.get("CLAUDE_DIR") or Path.home() / ".claude")
    scratch = (args.scratch or Path(tempfile.mkdtemp(prefix="bench-subagents-"))).resolve()
    for d in ("home", "empty-codex", "empty-desktop", "data"):
        (scratch / d).mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_EXPLORER_", "CLAUDE_EXPORTER_"))}
    env |= {
        "HOME": str(scratch / "home"),
        "CLAUDE_DIR": str(claude_dir),
        "CODEX_HOME": str(scratch / "empty-codex"),
        "CLAUDE_DESKTOP_APP_DIR": str(scratch / "empty-desktop"),
        "CLAUDE_EXPLORER_SKIP_DATA_DIR_MIGRATION": "1",
    }
    os.environ.update(env)  # the corpus scan below imports the app in this process
    corpus, session, top_agents = _corpus(claude_dir)
    corpus["top_session_agent_files"] = top_agents

    def sample(mode: str, data: Path) -> dict[str, float]:
        e = env | {"CLAUDE_EXPLORER_DATA_DIR": str(data / "conversations"), "BENCH_SESSION": session or ""}
        out = subprocess.run(
            [sys.executable, __file__, "--child", mode], env=e, cwd=REPO,
            capture_output=True, text=True, check=False,
        )
        if out.returncode:
            sys.exit(f"{mode} sample failed:\n{out.stderr[-2000:]}")
        return json.loads(out.stdout.strip().splitlines()[-1])

    warm_data = scratch / "data" / "shared"
    sample("list", warm_data)  # fill the summary cache once
    samples: dict[str, list[float]] = {k: [] for k in
        ("list_cold", "list_warm", "list_logic_bump", "detail_cold", "detail_warm", "rss_list_mb", "rss_detail_mb")}
    for i in range(args.runs):
        r = sample("list", warm_data)
        samples["list_cold"].append(r["cold_ms"])
        samples["list_warm"].append(r["warm_ms"])
        samples["rss_list_mb"].append(r["rss_mb"])
        fresh = scratch / "data" / f"fresh-{i}"
        samples["list_logic_bump"].append(sample("list", fresh)["cold_ms"])
        shutil.rmtree(fresh, ignore_errors=True)
        if session:
            r = sample("detail", warm_data)
            samples["detail_cold"].append(r["cold_ms"])
            samples["detail_warm"].append(r["warm_ms"])
            samples["rss_detail_mb"].append(r["rss_mb"])

    stats = {k: {"median": round(median(v), 1), "p90": round(p90(v), 1)} for k, v in samples.items() if v}
    result = {"runs": args.runs, "corpus": corpus, "stats": stats}
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(" ".join(f"{k}={v}" for k, v in corpus.items()))
        for k, v in stats.items():
            unit = "MB" if k.startswith("rss") else "ms"
            print(f"{k:18} median {v['median']:>9} {unit}   p90 {v['p90']:>9} {unit}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
