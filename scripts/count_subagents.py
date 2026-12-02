#!/usr/bin/env python3
"""Independent subagent counts for issue #46 Phase 1 (node P1-04).

    uv run python scripts/count_subagents.py [--claude-dir DIR] [--codex-home DIR]
                                             [--cowork-root DIR] [--json]

The check that the app's totals are compared against (plan
``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §7.2). So it imports
nothing from the app (``backend.*``) and reads the files with its own rules.
Standard library only.

Defaults: ``CLAUDE_DIR`` (else ``~/.claude``) and ``CODEX_HOME`` (else
``~/.codex``); Cowork only with ``--cowork-root``. The output holds counts
only: never a path, title, id, or text.

Rules:
- Claude Code, per ``<CLAUDE_DIR>/projects/<project>/``:
  - legacy: ``agent-<id>.jsonl`` at the project top, once per file; a file
    whose id the owner session also has in the current layout counts only as
    current. Unknown owner: no ``sessionId`` on any row, or the named session
    file is missing (a subset of legacy).
  - current: ``<session>/subagents/agent-<id>.jsonl``; workflow:
    ``<session>/subagents/workflows/<runId>/agent-<id>.jsonl``.
  - internal runs: ``agent-acompact-*`` and ``agent-aside_question-*``.
  - forks: session files with a ``forkedFrom`` record; continued: session
    files with a ``continued-in`` record; unknown layout: any other folder
    under ``subagents/`` (for example ``subagents/teams/``), not an agent row; isFork agents: current or workflow
    agents whose ``.meta.json`` (first object) has ``isFork: true``.
- Codex, per rollout in ``sessions/`` and ``archived_sessions/`` (one per
  stem), from its ``session_meta`` (plan §10, thread_spawn first):
  ``thread_spawn`` is a subagent even with ``forked_from_id``; ``compact`` is
  internal; then review (``source.subagent = review``), guardian review
  (``thread_source = guardian_review`` or a ``guardian`` source), and memory
  consolidation, each its own row; ``thread_source = subagent`` with a ``parent_thread_id`` is
  an old-format subagent; else ``forked_from_id`` is a fork.
- Cowork, per ``<root>/<deployment>/<org>/local_<id>/``: subagents = Agent or
  Task calls in ``audit.jsonl`` that inline rows name in
  ``parent_tool_use_id``; inner transcripts as in the Claude Code rules.
- Containment: a file or folder counts only when its real path is inside its
  project (Codex: inside ``CODEX_HOME``; Cowork: inside its ``local_<id>``).
  A symlink out is counted once under "skipped (outside the project)" and
  never read or entered.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

ROWS = (
    ("legacy", "Claude Code legacy agents"),
    ("current", "Claude Code current agents"),
    ("workflow", "Claude Code workflow agents"),
    ("internal_compact", "Claude Code internal runs: compact"),
    ("internal_aside_question", "Claude Code internal runs: aside_question"),
    ("unknown_owner", "Claude Code unknown owner (legacy)"),
    ("forks", "Claude Code forks (forkedFrom)"),
    ("continued", "Claude Code continued (continued-in)"),
    ("is_fork_agents", "Claude Code isFork agents"),
    ("codex_subagents", "Codex subagent threads"),
    ("codex_internal", "Codex internal (compact)"),
    ("codex_forks", "Codex forks (forked_from_id, no spawn)"),
    ("codex_review", "Codex review threads"),
    ("codex_guardian_review", "Codex guardian review threads"),
    ("codex_memory_consolidation", "Codex memory-consolidation threads"),
    ("cowork_subagents", "Cowork subagents (inline calls)"),
    ("cowork_inner_agents", "Cowork inner agent transcripts"),
    ("cowork_inner_internal", "Cowork inner internal runs"),
    ("unknown_layout", "unknown layout (not counted as agents)"),
    ("skipped_outside", "skipped (outside the project)"),
)
COWORK_ROWS = {"cowork_subagents", "cowork_inner_agents", "cowork_inner_internal"}

ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
SESSION_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")
INTERNAL = {"acompact-": "internal_compact", "aside_question-": "internal_aside_question"}


def _inside(path: str, container: str) -> bool:
    real = os.path.realpath(path)
    return real == container or real.startswith(container.rstrip(os.sep) + os.sep)


def _walk(base: Path, container: str, n: Counter) -> list[Path]:
    """Files under ``base`` whose real path is inside ``container``; a link out adds to skipped."""
    out: list[Path] = []
    if not base.is_dir():
        return out
    if not _inside(str(base), container):
        n["skipped_outside"] += 1
        return out
    seen: set[str] = set()
    for root, dirs, files in os.walk(base, followlinks=True):
        real = os.path.realpath(root)
        if real in seen:  # a link cycle inside the project
            dirs[:] = []
            continue
        seen.add(real)
        keep = []
        for d in sorted(dirs):
            if _inside(os.path.join(root, d), container):
                keep.append(d)
            else:
                n["skipped_outside"] += 1
        dirs[:] = keep
        for f in sorted(files):
            p = os.path.join(root, f)
            if _inside(p, container):
                out.append(Path(p))
            else:
                n["skipped_outside"] += 1
    return out


def _rows(path: Path, needle: bytes):
    """The JSON objects of the lines that contain ``needle``; bad lines are skipped."""
    try:
        with open(path, "rb") as f:
            for line in f:
                if needle in line:
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(obj, dict):
                        yield obj
    except OSError:
        return


def _agent_id(name: str) -> str | None:
    if not (name.startswith("agent-") and name.endswith(".jsonl")):
        return None
    aid = name[len("agent-"):-len(".jsonl")]
    return aid if ID_RE.fullmatch(aid) else None


def _is_fork_meta(transcript: Path, contained: set[Path]) -> bool:
    meta = transcript.with_name(transcript.name[: -len(".jsonl")] + ".meta.json")
    if meta not in contained:
        return False
    try:
        obj, _ = json.JSONDecoder().raw_decode(meta.read_text(encoding="utf-8", errors="replace").lstrip())
    except (OSError, ValueError):
        return False
    return isinstance(obj, dict) and obj.get("isFork") is True


def count_project(project: Path, n: Counter, prefix: str = "") -> None:
    """Claude Code rows of one project folder; ``prefix`` renames the agent rows (Cowork)."""
    container = os.path.realpath(project)
    files = _walk(project, container, n)
    contained = set(files)
    current_ids: dict[str, set[str]] = {}  # session -> ids in the current layout
    legacy: list[tuple[Path, str]] = []
    for p in files:
        rel = p.relative_to(project).parts
        aid = _agent_id(p.name)
        if len(rel) == 1:
            if aid is None and p.suffix == ".jsonl" and not prefix:
                _session_links(p, n)
            elif aid is not None:
                kind = next((k for pre, k in INTERNAL.items() if aid.startswith(pre)), None)
                if kind:
                    n[prefix + kind] += 1
                else:
                    legacy.append((p, aid))
            continue
        if aid is None or len(rel) < 3 or rel[1] != "subagents":
            continue
        kind = next((k for pre, k in INTERNAL.items() if aid.startswith(pre)), None)
        if kind:
            n[prefix + kind] += 1
        elif len(rel) == 3:
            n[prefix + "current"] += 1
            current_ids.setdefault(rel[0], set()).add(aid)
        elif len(rel) == 5 and rel[2] == "workflows":
            n[prefix + "workflow"] += 1
        else:
            n[prefix + "unknown_layout"] += 1  # e.g. subagents/teams/...: not an agent row
            continue
        if not kind and _is_fork_meta(p, contained):
            n[prefix + "is_fork_agents"] += 1
    for p, aid in legacy:
        sid = next((r["sessionId"] for r in _rows(p, b'"sessionId"')
                    if isinstance(r.get("sessionId"), str) and r["sessionId"]), None)
        if sid and aid in current_ids.get(sid, ()):
            continue  # the current copy wins
        n[prefix + "legacy"] += 1
        if not (sid and SESSION_RE.fullmatch(sid) and (project / f"{sid}.jsonl") in contained):
            n[prefix + "unknown_owner"] += 1


def _session_links(session: Path, n: Counter) -> None:
    if any(isinstance(r.get("forkedFrom"), dict) for r in _rows(session, b'"forkedFrom"')):
        n["forks"] += 1
    if any(r.get("type") == "continued-in" for r in _rows(session, b'continued-in')):
        n["continued"] += 1


def count_claude(claude_dir: Path, n: Counter) -> None:
    projects = claude_dir / "projects"
    if projects.is_dir():
        for project in sorted(projects.iterdir()):
            if project.is_dir():
                count_project(project, n)


def codex_kind(meta: dict) -> str | None:
    src, ts = meta.get("source"), meta.get("thread_source")
    sub = src.get("subagent") if isinstance(src, dict) else None
    internal = src.get("internal") if isinstance(src, dict) else None
    if isinstance(sub, dict) and "thread_spawn" in sub:
        return "codex_subagents"
    if "compact" in (sub, internal):
        return "codex_internal"
    if sub == "review":
        return "codex_review"
    if ts == "guardian_review" or "guardian" in (internal, sub.get("other") if isinstance(sub, dict) else None):
        return "codex_guardian_review"
    if ts == "memory_consolidation" or "memory_consolidation" in (sub, internal):
        return "codex_memory_consolidation"
    if sub is not None or internal is not None:
        return None  # another internal or subagent kind
    if ts == "subagent" and meta.get("parent_thread_id"):
        return "codex_subagents"
    if meta.get("forked_from_id"):
        return "codex_forks"
    return None


def count_codex(codex_home: Path, n: Counter) -> None:
    container = os.path.realpath(codex_home)
    by_stem: dict[str, Path] = {}
    for sub in ("sessions", "archived_sessions"):  # archived last: the newer place wins
        for p in _walk(codex_home / sub, container, n):
            if p.name.startswith("rollout-") and p.suffix == ".jsonl":
                by_stem[p.stem] = p
    for p in by_stem.values():
        try:
            with open(p, "rb") as f:
                first = json.loads(f.readline())
        except (OSError, ValueError):
            continue
        payload = first.get("payload") if isinstance(first, dict) and first.get("type") == "session_meta" else None
        kind = codex_kind(payload) if isinstance(payload, dict) else None
        if kind:
            n[kind] += 1


def count_cowork(root: Path, n: Counter) -> None:
    for session in sorted(root.glob("*/*/local_*")):
        if not session.is_dir() or not _inside(str(session), os.path.realpath(root)):
            continue
        container = os.path.realpath(session)
        audit = session / "audit.jsonl"
        if audit.is_file() and _inside(str(audit), container):
            calls: set[str] = set()
            named: set[str] = set()
            for r in _rows(audit, b""):
                if isinstance(r.get("parent_tool_use_id"), str):
                    named.add(r["parent_tool_use_id"])
                content = r.get("message", {}).get("content") if isinstance(r.get("message"), dict) else None
                for b in content if isinstance(content, list) else ():
                    if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in ("Agent", "Task"):
                        calls.add(b.get("id"))
            n["cowork_subagents"] += len(calls & named)
        elif audit.is_symlink():
            n["skipped_outside"] += 1
        inner = session / ".claude" / "projects"
        if inner.is_dir() and _inside(str(inner), container):
            inner_n: Counter = Counter()
            for project in sorted(inner.iterdir()):
                if project.is_dir():
                    count_project(project, inner_n, prefix="cw_")
            n["cowork_inner_agents"] += sum(inner_n[f"cw_{k}"] for k in ("current", "workflow", "legacy"))
            n["cowork_inner_internal"] += sum(inner_n[f"cw_{k}"] for k in INTERNAL.values())
            n["skipped_outside"] += inner_n["skipped_outside"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--claude-dir", type=Path, default=Path(os.environ.get("CLAUDE_DIR") or Path.home() / ".claude"))
    parser.add_argument("--codex-home", type=Path, default=Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"))
    parser.add_argument("--cowork-root", type=Path, default=None)
    parser.add_argument("--json", action="store_true", help="print one JSON object")
    args = parser.parse_args(argv)
    n: Counter = Counter()
    count_claude(args.claude_dir, n)
    count_codex(args.codex_home, n)
    if args.cowork_root is not None:
        count_cowork(args.cowork_root, n)
    rows = [(k, label) for k, label in ROWS if args.cowork_root is not None or k not in COWORK_ROWS]
    if args.json:
        print(json.dumps({k: n[k] for k, _ in rows}, indent=2))
    else:
        width = max(len(label) for _, label in rows)
        for k, label in rows:
            print(f"{label:<{width}}  {n[k]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
