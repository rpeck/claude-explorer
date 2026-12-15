#!/usr/bin/env python3
"""Timings of the Conversation List and the subagent views (#46 P1-02, P1-23).

    uv run python scripts/bench_subagents.py [--runs 10] [--scratch DIR] [--json]
        [--repo NAME=DIR ...] [--archive] [--max-load 8]

Each sample runs in a fresh process, so "cold" means a new server process:
- list_cold / list_warm: the first and second ``store.list_conversations(source="CLAUDE_CODE")``
  call, with the summary cache filled on disk.
- list_logic_bump: the first call with an empty summary cache, as after a
  ``LOGIC_VERSION`` change wipes it (a fresh cache folder per run).
- route_cold / route_warm: ``GET /api/conversations`` of every source, the sidebar's request.
- detail_cold / detail_warm: ``store.get_conversation_dict`` of the session
  with the most agent files, in a process that listed nothing before.
- open_cold / open_warm: the same call after one list, as when a user clicks a row.
- agent_*, graph_*, resolve_*, steps_*: the agent page (an agent of median
  size), the graph (graph_build: no cached graph), ``?resolve=`` of that agent,
  and the first steps page of the session. ``lost_*``: ``?resolve=`` of an
  agent that the plain graph does not place, in the session with the most
  agents that has one.
- n_*: counts (rows, refs, nodes), so that a fast but incomplete answer shows.
- peak RSS of the measuring process (not its ProcessPool workers).

``--repo`` (more than once) compares checkouts: each round measures every one
of them, and the order rotates, so the machine's load is the same for all.
``--archive`` measures everything once more with an archive copy of every
session in the data dir, made by the app's own sync. ``--max-load`` waits
before each round until the 1-minute load average is under the number.

The app reads Claude Code sessions from ``CLAUDE_DIR`` (default ~/.claude), as
it does at runtime. Everything else points into the scratch folder: HOME (so
no ~/.claude-explorer file is read or written), the data dir with the summary
cache and search index beside it, an empty CODEX_HOME, and an empty Desktop
app dir. The output holds timings, counts, and sizes only: no ids or paths.
With ``--archive`` the scratch folder holds a copy of the sessions: delete it.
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
from typing import Any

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


def _child(mode: str) -> dict[str, Any]:
    """One sample in this (fresh) process; the env already points at the scratch dirs."""
    sys.path.insert(0, os.environ.get("BENCH_REPO") or str(REPO))
    from backend.store import ConversationStore

    uuid, agent = os.environ.get("BENCH_SESSION", ""), os.environ.get("BENCH_AGENT", "")
    store = ConversationStore()
    out: dict[str, Any] = {}

    def timed(name: str, call: Any) -> Any:
        t0 = time.perf_counter()
        result = call()
        out[name] = (time.perf_counter() - t0) * 1e3
        assert result, f"empty result of {name}: the corpus or the session was not found"
        return result

    if mode == "list":
        rows = timed("list_cold", lambda: store.list_conversations(source="CLAUDE_CODE"))
        timed("list_warm", lambda: store.list_conversations(source="CLAUDE_CODE"))
        out |= {"n_list": len(rows), "rss_list_mb": _peak_rss_mb()}
    elif mode == "route":
        from fastapi.testclient import TestClient

        from backend.main import app

        client = TestClient(app, base_url="http://localhost")  # no lifespan: no watcher, no warm-up
        rows = timed("route_cold", lambda: client.get("/api/conversations").raise_for_status().json())
        timed("route_warm", lambda: client.get("/api/conversations").raise_for_status())
        out |= {"n_route": len(rows), "n_badges": sum(r.get("subagent_count") or 0 for r in rows)}
    elif mode == "detail":
        timed("detail_cold", lambda: store.get_conversation_dict(uuid))
        timed("detail_warm", lambda: store.get_conversation_dict(uuid))
        out["rss_detail_mb"] = _peak_rss_mb()
    elif mode == "archive":
        from backend.write_gate import run_archive_syncs

        reports = timed("archive_first", lambda: run_archive_syncs(store, "watcher", 60.0))
        out["n_warnings"] = sum(len(r.warnings) for r in reports)
        timed("archive_second", lambda: run_archive_syncs(store, "watcher", 60.0))
    elif mode == "pick":
        out["session"] = _pick_lost(store)
    else:
        _views(store, uuid, agent, timed, out)
    return out


def _pick_lost(store: Any) -> tuple[str, str] | None:
    """The session with the most agents that has one with no place in its graph, and that agent."""
    best: tuple[int, str, str] | None = None
    for row in store.list_conversations(source="CLAUDE_CODE"):
        if not row.subagent_count or (best and row.subagent_count <= best[0]):
            continue
        graph = store.subagent_graph(row.uuid)
        placed = {e.target for e in graph.edges if e.kind in ("spawned", "member")}
        lost = [n.id for n in graph.agents if n.kind == "agent" and n.id not in placed]
        if lost:
            best = (row.subagent_count, row.uuid, lost[0])
    return best[1:] if best else None


def _views(store: Any, uuid: str, agent: str, timed: Any, out: dict[str, Any]) -> None:
    store.list_conversations()  # what the sidebar did before the click
    detail = timed("open_cold", lambda: store.get_conversation_dict(uuid))
    timed("open_warm", lambda: store.get_conversation_dict(uuid))
    out["n_found"] = len(detail.get("subagents_found") or ())
    out["n_refs"] = sum("subagent_ref" in b for m in detail["messages"] for b in m.get("content") or ())
    if not hasattr(store, "subagent_graph"):  # before Phase 1: the agent route only
        for name in ("agent_cold", "agent_warm"):
            timed(name, lambda: store.get_agent_conversation(uuid, agent).model_dump(mode="json"))
        return
    from backend import cc_subagents
    from backend.cc_jsonl_io import discover_jsonl_files

    timed("graph_warm", lambda: store.subagent_graph(uuid))  # the summary cache has it, once a run built it
    for name in ("agent_cold", "agent_warm"):
        timed(name, lambda: store.get_agent_conversation_dict(uuid, agent, internal=True))
    timed("steps_cold", lambda: store.steps_page(uuid))
    timed("steps_warm", lambda: store.steps_page(uuid))
    session_file = next(p for p in discover_jsonl_files(store.claude_dir) if p.stem == uuid)
    cc_subagents._cache().put_entries("graph", {str(session_file): ("", b"")})
    graph = timed("graph_build", lambda: store.subagent_graph(uuid))
    out["n_nodes"] = len(graph.agents)
    other = next(n.id for n in graph.agents if n.kind == "agent" and n.id != agent)
    timed("resolve_cold", lambda: store.subagent_graph(uuid, other))
    timed("resolve_warm", lambda: store.subagent_graph(uuid, other))
    lost = os.environ.get("BENCH_LOST")
    if lost:
        lost_session, lost_agent = lost.split()
        store.subagent_graph(lost_session)
        timed("lost_cold", lambda: store.subagent_graph(lost_session, lost_agent))
        timed("lost_warm", lambda: store.subagent_graph(lost_session, lost_agent))


def _corpus(claude_dir: Path) -> tuple[dict[str, int], str, str]:
    """Corpus counts, the session with the most agent files, and its agent of median size."""
    from backend import cc_subagents
    from backend.cc_jsonl_io import discover_jsonl_files

    sessions = list(discover_jsonl_files(claude_dir))
    agents = list(cc_subagents.iter_agent_files(claude_dir))
    total = sum(p.stat().st_size for p in [*sessions, *agents])
    top, session = max(((cc_subagents.discover_agents(s), s) for s in sessions), key=lambda x: len(x[0]),
                       default=([], None))
    by_size = sorted(top, key=lambda a: a.path.stat().st_size)
    corpus = {"sessions": len(sessions), "agent_files": len(agents), "total_bytes": total,
              "top_session_agent_files": len(top), "top_session_agent_bytes": sum(a.path.stat().st_size for a in top),
              "top_session_bytes": session.stat().st_size if session else 0}
    return corpus, session.stem if session else "", by_size[len(by_size) // 2].agent_id if top else ""


def _wait_for_load(limit: float | None) -> None:
    while limit and os.getloadavg()[0] >= limit:
        time.sleep(5)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--scratch", type=Path, help="scratch folder (default: a new temp folder)")
    ap.add_argument("--json", action="store_true", help="print JSON instead of a table")
    ap.add_argument("--repo", action="append", default=[], metavar="NAME=DIR", help="a checkout to measure")
    ap.add_argument("--archive", action="store_true", help="also with an archive copy of every session")
    ap.add_argument("--max-load", type=float, help="wait until the load average is under this")
    ap.add_argument("--child", help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.child:
        print(json.dumps(_child(args.child)))
        return 0

    repos = dict(r.split("=", 1) for r in args.repo) or {"HEAD": str(REPO)}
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
    sys.path.insert(0, str(REPO))
    corpus, env["BENCH_SESSION"], env["BENCH_AGENT"] = _corpus(claude_dir)
    newest = list(repos)[-1]

    def sample(mode: str, data: Path, repo: str) -> dict[str, Any]:
        e = env | {"CLAUDE_EXPLORER_DATA_DIR": str(data / "conversations"), "BENCH_REPO": repos[repo]}
        out = subprocess.run(
            [sys.executable, __file__, "--child", mode], env=e, cwd=repos[repo],
            capture_output=True, text=True, check=False,
        )
        if out.returncode:
            sys.exit(f"{mode} sample of {repo} failed:\n{out.stderr[-2000:]}")
        return json.loads(out.stdout.strip().splitlines()[-1])

    configs = ["live"]
    if args.archive:
        configs.append("archive")
        source = scratch / "data" / "archive-source"
        made = sample("archive", source, newest)
        corpus |= {f"archive_{k}": round(v) for k, v in made.items()}
    for config in configs:
        for repo in repos:
            data = scratch / "data" / f"{config}-{repo}"
            if config == "archive" and not data.exists():
                (data / "conversations").mkdir(parents=True)
                # -c: an APFS clone, which takes no disk space. Each version needs its own cache.
                subprocess.run(["cp", "-cR", str(source / "conversations" / "machines"),
                                str(data / "conversations")], check=True)
            sample("route", data, repo)  # fill the caches once
    lost = sample("pick", scratch / "data" / f"live-{newest}", newest)["session"]
    if lost:
        env["BENCH_LOST"] = " ".join(lost)
    for config in configs:
        for repo in repos:
            sample("views", scratch / "data" / f"{config}-{repo}", repo)

    samples: dict[str, list[float]] = {}
    loads = []
    names = list(repos)
    for i in range(args.runs):
        _wait_for_load(args.max_load)
        loads.append(round(os.getloadavg()[0], 2))
        order = names[i % len(names):] + names[: i % len(names)]
        for config in configs:
            for repo in order:
                data = scratch / "data" / f"{config}-{repo}"
                got: dict[str, float] = {}
                for mode in ("list", "route", *(("detail", "views") if env["BENCH_SESSION"] else ())):
                    got |= sample(mode, data, repo)
                for k, v in got.items():
                    samples.setdefault(f"{config}/{k}/{repo}", []).append(v)
        for repo in order:
            fresh = scratch / "data" / f"fresh-{repo}-{i}"
            samples.setdefault(f"live/list_logic_bump/{repo}", []).append(sample("list", fresh, repo)["list_cold"])
            shutil.rmtree(fresh, ignore_errors=True)
        print(f"round {i + 1}/{args.runs}, load {loads[-1]}", file=sys.stderr)

    stats = {k: {"median": round(median(v), 1), "p90": round(p90(v), 1)} for k, v in sorted(samples.items())}
    result = {"runs": args.runs, "corpus": corpus, "load": loads, "stats": stats}
    if args.json:
        print(json.dumps(result | {"samples": {k: [round(x, 1) for x in v] for k, v in samples.items()}}, indent=2))
    else:
        print(" ".join(f"{k}={v}" for k, v in corpus.items()), f"load={loads}")
        for k, v in stats.items():
            print(f"{k:40} median {v['median']:>9}   p90 {v['p90']:>9}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
