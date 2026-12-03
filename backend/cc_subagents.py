"""Subagent transcripts of a Claude Code session: membership (issues #96, #46).

Plan: ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-05, §9 M7,
§10; the data model of the old plan (``ff1a9422``, §4.1, Step 1.1). Layouts:

* current: ``<project>/<session>/subagents/agent-<id>.jsonl``; the directory
  name is the session's file stem. An optional ``agent-<id>.meta.json``
  next to it holds the ``description`` and the link keys.
* workflow: ``<project>/<session>/subagents/workflows/<runId>/agent-<id>.jsonl``,
  with metas, and one ``journal.jsonl`` per run.
* legacy: ``<project>/agent-<id>.jsonl``; the first row that has a
  ``sessionId`` names the session.

Internal runs of Claude Code (``acompact-*``, ``aside_question-*``) are not
agents that the user launched. :func:`discover_session_files` returns them,
tagged ``is_internal`` with their kind; :func:`discover_agents` and
:func:`iter_agent_files` leave them out by default, so ``subagents_found``
and the peer graph do not show them. :func:`owner_of` gives the owner of an
internal run too (tagged), so the index reads it as an agent of its session,
never as a session; the internal-runs toggle decides whether search lists it
(plan P1-28a, §9 H4).

Containment (decision R12, §9 M7): every file, metas and journals too, must
resolve to a real path under the session's project directory, checked before
the read. A symlink that points outside is skipped with a diagnostic.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import orjson

from . import long_paths
from .long_paths import fs_path
from .models import InternalKind, SubagentDiagnostic

logger = logging.getLogger(__name__)

#: Every real agent id matches this (plan §2.1); the routes check it (R17).
AGENT_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
_AGENT_ID_RE = re.compile(AGENT_ID_PATTERN)
#: Compaction runs and side questions (plan §2.1), with their kind.
INTERNAL_RUN_PREFIXES = ("acompact-", "aside_question-")
_INTERNAL_KINDS: dict[str, InternalKind] = {"acompact-": "compact", "aside_question-": "aside_question"}
_SESSION_STEM_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")
_RUN_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")

Layout = Literal["current", "legacy", "workflow"]
#: ``(st_ino, st_mtime_ns, st_size)``: the inode catches an atomic replace.
Fingerprint = tuple[int, int, int]

#: Legacy ownership by file: ``{path: (fingerprint, sessionId)}``.
_legacy_owner_cache: dict[str, tuple[Fingerprint, str | None]] = {}


@dataclass(frozen=True)
class _Sidecar:
    seen: Fingerprint
    #: The last object that decoded, and its fingerprint (the stale-copy rule).
    kept: dict[str, Any] | None
    kept_fp: Fingerprint | None
    diagnostics: tuple[SubagentDiagnostic, ...]


#: Single-object sidecars (``.meta.json``) by listed path.
_sidecar_cache: dict[str, _Sidecar] = {}


@dataclass(frozen=True)
class AgentFile:
    """One agent transcript (or internal run) that belongs to a session."""

    agent_id: str
    #: The real path (symlinks resolved).
    path: Path
    layout: Layout
    description: str | None = None
    is_internal: bool = False
    internal_kind: InternalKind | None = None
    workflow_run_id: str | None = None
    workflow_phase: str | None = None
    agent_type: str | None = None
    model: str | None = None
    #: Exact link evidence from the meta (plan §10).
    tool_use_id: str | None = None
    parent_agent_id: str | None = None
    enclosing_tool_use_id: str | None = None
    is_fork: bool = False


@dataclass(frozen=True)
class WorkflowRun:
    """One ``subagents/workflows/<runId>/`` folder."""

    run_id: str
    #: The real path of ``journal.jsonl``, or None.
    journal: Path | None = None
    #: The journal's records (only from :func:`discover_session_files`).
    journal_rows: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class SessionFiles:
    """Everything :func:`discover_session_files` found for one session."""

    #: Every agent (current, legacy, workflow) and internal run, by ``agent_id``.
    agents: list[AgentFile] = field(default_factory=list)
    workflows: list[WorkflowRun] = field(default_factory=list)
    diagnostics: list[SubagentDiagnostic] = field(default_factory=list)


def is_valid_agent_id(agent_id: str) -> bool:
    return bool(_AGENT_ID_RE.fullmatch(agent_id))


def _internal_kind(agent_id: str) -> InternalKind | None:
    return next((k for p, k in _INTERNAL_KINDS.items() if agent_id.startswith(p)), None)


def _any_agent_id(path: Path) -> str | None:
    """The id in ``agent-<id>.jsonl`` (internal runs too), or None for an invalid id."""
    if not (path.name.startswith("agent-") and path.suffix == ".jsonl"):
        return None
    agent_id = path.stem[len("agent-"):]
    return agent_id if is_valid_agent_id(agent_id) else None


def _agent_id_of(path: Path) -> str | None:
    """The id in ``agent-<id>.jsonl``, or None for an invalid or internal id."""
    agent_id = _any_agent_id(path)
    return None if agent_id is None or _internal_kind(agent_id) else agent_id


def _real_path_in(path: Path, project_dir: Path, *, is_dir: bool = False) -> Path | None:
    """The real path of a regular file (or folder) under the real ``project_dir``, else None."""
    try:
        real = Path(long_paths.real_path(path))
        if real.is_relative_to(long_paths.real_path(project_dir)):
            p = fs_path(real)
            if p.is_dir() if is_dir else p.is_file():
                return real
    except OSError:
        return None
    logger.debug("cc_subagents: %s is not inside its project; skipped", path)
    return None


def _exists(path: Path) -> bool:
    return os.path.lexists(fs_path(path))


def _rel(path: Path, project_dir: Path) -> str:
    """A path for a diagnostic: relative to the project, never absolute."""
    try:
        return path.relative_to(project_dir).as_posix()
    except ValueError:
        return path.name


def _diag(code: str, detail: str, node_id: str | None = None) -> SubagentDiagnostic:
    return SubagentDiagnostic(code=code, detail=detail, node_id=node_id)


def _skipped(path: Path, project_dir: Path, node_id: str | None = None) -> SubagentDiagnostic:
    return _diag("skipped_file", f"{_rel(path, project_dir)} is not inside its project", node_id)


def _fingerprint(path: Path) -> Fingerprint | None:
    try:
        st = os.stat(fs_path(path))
    except OSError:
        return None
    return (st.st_ino, st.st_mtime_ns, st.st_size)


def _first_object(path: Path) -> tuple[dict[str, Any] | None, bool]:
    """The first JSON object of a single-object sidecar, and whether bytes trail it.

    First-object parsing (plan C3): trailing bytes do not lose the metadata.
    """
    try:
        text = fs_path(path).read_text(encoding="utf-8").lstrip()
        obj, end = json.JSONDecoder().raw_decode(text)
    except (OSError, ValueError):
        return None, False
    if not isinstance(obj, dict):
        return None, False
    return obj, bool(text[end:].strip())


def _read_sidecar(
    path: Path, project_dir: Path, node_id: str | None, diags: list[SubagentDiagnostic]
) -> dict[str, Any] | None:
    """A ``.meta.json`` object, contained, with the stale-copy rule (plan T1').

    A changed file that fails to parse keeps the last valid object of the
    same file, with a ``stale: true`` diagnostic. A deleted or escaped file
    discards it. The cache also saves the read of an unchanged file.
    """
    key = str(path)
    if not _exists(path):
        _sidecar_cache.pop(key, None)
        return None
    real = _real_path_in(path, project_dir)
    fp = _fingerprint(real) if real is not None else None
    if real is None or fp is None:
        _sidecar_cache.pop(key, None)
        diags.append(_skipped(path, project_dir, node_id))
        return None
    hit = _sidecar_cache.get(key)
    if hit is None or hit.seen != fp:
        obj, trailing = _first_object(real)
        name = path.name
        if obj is not None:
            notes = (_diag("trailing_bytes", f"{name} has bytes after its JSON object", node_id),) if trailing else ()
            hit = _Sidecar(fp, obj, fp, notes)
        elif hit is not None and hit.kept is not None:
            stale = SubagentDiagnostic(
                code="parse_failure", detail=f"{name} does not parse; its last valid copy is kept", node_id=node_id,
                stale=True, kept_fingerprint=str(list(hit.kept_fp or ())), current_fingerprint=str(list(fp)),
            )
            hit = _Sidecar(fp, hit.kept, hit.kept_fp, (stale,))
        else:
            hit = _Sidecar(fp, None, None, (_diag("parse_failure", f"{name} does not parse", node_id),))
        _sidecar_cache[key] = hit
    diags.extend(hit.diagnostics)
    return hit.kept


def _str(obj: dict[str, Any], key: str) -> str | None:
    value = obj.get(key)
    return (value.strip() or None) if isinstance(value, str) else None


def _raw_id(obj: dict[str, Any], key: str) -> str | None:
    """An id as written, never stripped: ``"a1\\n"`` must fail ``fullmatch`` (plan §9 M7)."""
    value = obj.get(key)
    return (value or None) if isinstance(value, str) else None


def _agent(
    listed: Path, real: Path, agent_id: str, layout: Layout, project_dir: Path,
    diags: list[SubagentDiagnostic], run_id: str | None = None,
) -> AgentFile:
    """The record of one contained transcript; its meta is read only if contained."""
    meta = {} if layout == "legacy" else (
        _read_sidecar(listed.with_suffix(".meta.json"), project_dir, agent_id, diags) or {}
    )
    parent = _raw_id(meta, "parentAgentId")
    kind = _internal_kind(agent_id)
    return AgentFile(
        agent_id, real, layout,
        description=_str(meta, "description"),
        is_internal=kind is not None,
        internal_kind=kind,
        workflow_run_id=run_id,
        workflow_phase=_str(meta, "workflowPhase"),
        agent_type=_str(meta, "agentType"),
        model=_str(meta, "model"),
        tool_use_id=_raw_id(meta, "toolUseId"),
        parent_agent_id=parent if parent and is_valid_agent_id(parent) else None,
        enclosing_tool_use_id=_raw_id(meta, "enclosingToolUseId"),
        is_fork=meta.get("isFork") is True,
    )


def _first_session_id(path: Path) -> str | None:
    try:
        with open(fs_path(path), "rb") as f:
            for line in f:
                try:
                    entry = orjson.loads(line)
                except orjson.JSONDecodeError:
                    continue
                sid = entry.get("sessionId") if isinstance(entry, dict) else None
                if isinstance(sid, str) and sid:
                    return sid
    except OSError:
        return None
    return None


def legacy_session_id(path: Path) -> str | None:
    """The ``sessionId`` of the first row that has one, cached by ``(inode, mtime_ns, size)``."""
    stamp = _fingerprint(path)
    if stamp is None:
        return None
    hit = _legacy_owner_cache.get(str(path))
    if hit is not None and hit[0] == stamp:
        return hit[1]
    sid = _first_session_id(path)
    _legacy_owner_cache[str(path)] = (stamp, sid)
    return sid


def _glob(directory: Path, pattern: str) -> list[Path]:
    try:
        return sorted(long_paths.glob(directory, pattern))
    except OSError:
        return []


def _transcripts(
    directory: Path, project_dir: Path, diags: list[SubagentDiagnostic]
) -> Iterator[tuple[Path, Path, str]]:
    """``(listed, real, agent_id)`` of each contained ``agent-*.jsonl`` in ``directory``."""
    for path in _glob(directory, "agent-*.jsonl"):
        agent_id = _any_agent_id(path)
        if agent_id is None:
            continue
        real = _real_path_in(path, project_dir)
        if real is None:
            diags.append(_skipped(path, project_dir, agent_id))
        else:
            yield path, real, agent_id


def _read_journal(path: Path, project_dir: Path, diags: list[SubagentDiagnostic]) -> tuple[dict[str, Any], ...]:
    """The records of a contained ``journal.jsonl``; bad lines give one diagnostic."""
    rows, bad = [], 0
    try:
        with open(fs_path(path), "rb") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    entry = orjson.loads(line)
                except orjson.JSONDecodeError:
                    bad += 1
                    continue
                if isinstance(entry, dict):
                    rows.append(entry)
                else:
                    bad += 1
    except OSError:
        diags.append(_diag("parse_failure", f"{_rel(path, project_dir)} cannot be read"))
        return ()
    if bad:
        diags.append(_diag("parse_failure", f"{_rel(path, project_dir)} has {bad} bad line(s)"))
    return tuple(rows)


def _scan(session_file: Path, *, full: bool) -> SessionFiles:
    """Every agent and internal run of the session; ``full`` adds journals and unknown layouts."""
    project_dir = session_file.parent
    session_uuid = session_file.stem
    diags: list[SubagentDiagnostic] = []
    found: dict[str, AgentFile] = {}
    workflows: list[WorkflowRun] = []

    def add(agent: AgentFile) -> None:
        if agent.agent_id in found:
            # The first layout wins: current, then workflow, then legacy.
            diags.append(_diag(
                "duplicate_agent_id",
                f"{agent.agent_id} is in two layouts; the {found[agent.agent_id].layout} one wins",
                agent.agent_id,
            ))
        else:
            found[agent.agent_id] = agent

    sub = project_dir / session_uuid / "subagents"
    sub_real = None
    if _exists(sub):
        sub_real = _real_path_in(sub, project_dir, is_dir=True)
        if sub_real is None:
            diags.append(_skipped(sub, project_dir))
    if sub_real is not None:
        for listed, real, agent_id in _transcripts(sub, project_dir, diags):
            add(_agent(listed, real, agent_id, "current", project_dir, diags))
        for run_dir in _glob(sub / "workflows", "*"):
            run_id = run_dir.name
            if not _RUN_ID_RE.fullmatch(run_id):
                continue
            # A run folder that resolves outside the project is never listed. A link
            # (even a broken one) gets a diagnostic; a plain file is skipped silently.
            if _real_path_in(run_dir, project_dir, is_dir=True) is None:
                if fs_path(run_dir).is_symlink() or fs_path(run_dir).is_dir():
                    diags.append(_skipped(run_dir, project_dir))
                continue
            for listed, real, agent_id in _transcripts(run_dir, project_dir, diags):
                add(_agent(listed, real, agent_id, "workflow", project_dir, diags, run_id))
            journal = run_dir / "journal.jsonl"
            journal_real, rows = None, ()
            if _exists(journal):
                journal_real = _real_path_in(journal, project_dir)
                if journal_real is None:
                    diags.append(_skipped(journal, project_dir))
                elif full:
                    rows = _read_journal(journal_real, project_dir, diags)
            workflows.append(WorkflowRun(run_id, journal_real, rows))
        if full:
            for path in _glob(sub, "*/**/agent-*.jsonl"):
                parts = path.relative_to(sub).parts
                if not (len(parts) == 3 and parts[0] == "workflows"):
                    diags.append(_diag("unknown_layout", _rel(path, project_dir), _any_agent_id(path)))

    for listed, real, agent_id in _transcripts(project_dir, project_dir, diags):
        sid = legacy_session_id(real)
        if sid == session_uuid:
            add(_agent(listed, real, agent_id, "legacy", project_dir, diags))
        elif not sid or not _SESSION_STEM_RE.fullmatch(sid):
            diags.append(_diag("unknown_owner", f"{listed.name} names no session", agent_id))

    return SessionFiles(sorted(found.values(), key=lambda a: a.agent_id), workflows, diags)


def discover_session_files(session_file: Path) -> SessionFiles:
    """Everything of the session file ``<project>/<uuid>.jsonl`` (plan P1-05).

    Agents of every layout and the internal runs (tagged), the workflow runs
    with their journals, and the diagnostics: skipped files, parse failures
    (``stale: true`` for a kept meta), trailing bytes, unknown layouts,
    unknown owners in the project, and an id in two layouts.
    """
    return _scan(session_file, full=True)


def discover_agents(session_file: Path, *, include_internal: bool = False) -> list[AgentFile]:
    """The agent transcripts of the session file ``<project>/<uuid>.jsonl``.

    Sorted by ``agent_id``. An id in two layouts is listed once; the current
    layout wins, then the workflow layout. Internal runs only on request.
    """
    # shortcut: lists the directories on every call (legacy heads and metas
    # are cached by fingerprint); P1-10 caches membership in summary_cache.
    agents = _scan(session_file, full=False).agents
    return agents if include_internal else [a for a in agents if not a.is_internal]


def find_agent(session_file: Path, agent_id: str) -> AgentFile | None:
    """The agent of the session, found only through discovery (never a built path)."""
    if not is_valid_agent_id(agent_id):
        return None
    return next((a for a in discover_agents(session_file) if a.agent_id == agent_id), None)


def iter_agent_files(claude_dir: Path, *, include_internal: bool = False) -> Iterator[Path]:
    """Every candidate agent transcript under ``claude_dir/projects``, all layouts.

    Lists the files without reading them; :func:`owner_of` gives the owning
    session when the file is read. The paths are as listed, not resolved,
    so that the search index keys them like the watcher sees them.
    """
    pick = _any_agent_id if include_internal else _agent_id_of
    for project_dir in _project_dirs(claude_dir):
        for path in _in_agent_dirs(project_dir, "agent-*.jsonl"):
            if pick(path) and _real_path_in(path, project_dir):
                yield path


#: The folders of a project that hold agent files: legacy, current, workflow.
_AGENT_DIRS = ("", "*/subagents/", "*/subagents/workflows/*/")
#: ``agent-<id>.<kind>.json``: the meta, and the isFork ``.forked-skill*.json`` and ``.prefix.json``.
_SIDE_FILE_RE = re.compile(r"agent-[A-Za-z0-9_-]{1,64}\.[A-Za-z0-9_.-]{1,64}\.json")


def _project_dirs(claude_dir: Path) -> list[Path]:
    try:
        return sorted(p for p in long_paths.iterdir(claude_dir / "projects") if fs_path(p).is_dir())
    except OSError:
        return []


def _in_agent_dirs(project_dir: Path, pattern: str) -> list[Path]:
    return [p for d in _AGENT_DIRS for p in _glob(project_dir, d + pattern)]


def iter_archive_files(claude_dir: Path) -> Iterator[Path]:
    """Every subagent file that the archive keeps (plan P1-06, §9 L1, §10 U-m).

    The agent transcripts of every layout, the internal runs (whatever the
    toggle), each workflow run's ``journal.jsonl``, and each agent's
    ``agent-<id>.<kind>.json`` side files. Each file must resolve inside its
    own project, not only inside ``projects``. The paths are as listed.
    """
    for project_dir in _project_dirs(claude_dir):
        paths = [
            *(p for p in _in_agent_dirs(project_dir, "agent-*.jsonl") if _any_agent_id(p)),
            *_glob(project_dir, "*/subagents/workflows/*/journal.jsonl"),
            *(p for p in _in_agent_dirs(project_dir, "agent-*.json") if _SIDE_FILE_RE.fullmatch(p.name)),
        ]
        yield from (p for p in paths if _real_path_in(p, project_dir))


def owner_of(path: Path) -> tuple[Path, AgentFile] | None:
    """``(session file, agent)`` of one agent file, or None with no known session.

    The transcript's containment is checked before any read, and the meta's
    before the meta's read (§9 M7). An internal run gets its owner too, with
    ``is_internal`` set (§9 H4).
    """
    agent_id = _any_agent_id(path)
    if agent_id is None:
        return None
    run_id: str | None = None
    stem: str | None
    layout: Layout
    if path.parent.name == "subagents":
        project_dir, stem, layout = path.parents[2], path.parents[1].name, "current"
    elif path.parent.parent.name == "workflows" and path.parents[2].name == "subagents":
        project_dir, stem, layout, run_id = path.parents[4], path.parents[3].name, "workflow", path.parent.name
        if not _RUN_ID_RE.fullmatch(run_id):
            return None
    else:
        project_dir, stem, layout = path.parent, None, "legacy"
    real = _real_path_in(path, project_dir)
    if real is None:
        return None
    if stem is None:
        stem = legacy_session_id(real)
    # The id names a file: refuse anything but a plain stem.
    if not stem or not _SESSION_STEM_RE.fullmatch(stem):
        return None
    session_file = project_dir / f"{stem}.jsonl"
    if not fs_path(session_file).is_file():
        return None
    return session_file, _agent(path, real, agent_id, layout, project_dir, [], run_id)


def agent_display_name(agent: AgentFile) -> str:
    return agent.description or f"Agent {agent.agent_id}"


def _session_cwd(session_file: Path) -> str:
    """The ``cwd`` of the session's first turn, as the list reader picks it."""
    first_other = None
    try:
        with open(fs_path(session_file), "rb") as f:
            for line in f:
                try:
                    entry = orjson.loads(line)
                except orjson.JSONDecodeError:
                    continue
                if not isinstance(entry, dict):
                    continue
                kind = entry.get("type")
                if kind == "user":
                    return entry.get("cwd") or ""
                if first_other is None and (
                    kind == "assistant"
                    or (kind == "system" and entry.get("subtype") == "local_command")
                ):
                    first_other = entry
    except OSError:
        return ""
    return (first_other or {}).get("cwd") or ""


def as_agent_conversation(
    data: dict[str, Any], session_file: Path, agent: AgentFile
) -> dict[str, Any]:
    """A reader dict of an agent transcript, in the session's identity (plan §4.5).

    A shallow copy: ``data`` can be the shared FileCache entry.
    """
    return {
        **data,
        "uuid": session_file.stem,
        "agent_id": agent.agent_id,
        "agent_description": agent.description,
        "name": agent_display_name(agent),
        "project_path": _session_cwd(session_file) or data.get("project_path"),
    }


def read_agent_conversation(
    session_file: Path, agent: AgentFile, *, cached: bool = True
) -> dict[str, Any] | None:
    """The agent transcript, read like a session (Code Mode runs fold the same way)."""
    from .claude_code_reader import (
        _load_conversation_cached,
        read_claude_code_conversation,
    )

    read = _load_conversation_cached if cached else read_claude_code_conversation
    data = read(agent.path)
    return as_agent_conversation(data, session_file, agent) if data else None


def subagents_found(session_file: Path) -> list[dict[str, Any]]:
    """The ``subagents_found`` of a session detail (contract item 3)."""
    return [
        {"agent_id": a.agent_id, "agent_description": a.description}
        for a in discover_agents(session_file)
    ]
