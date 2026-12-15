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

import hashlib
import json
import logging
import os
import re
import time
from collections.abc import Iterable, Iterator, Sequence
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
    diags: list[SubagentDiagnostic], run_id: str | None = None, *, metas: bool = True, later: Sequence[Path] = (),
) -> AgentFile:
    """The record of one contained transcript; its meta is read only if contained.

    ``later``: the project folders of the session's other copies, for a meta that this one lost.
    """
    meta: dict[str, Any] = {}
    if layout != "legacy" and metas:
        side = listed.with_suffix(".meta.json").relative_to(project_dir)
        for folder in (project_dir, *later):
            meta = _read_sidecar(folder / side, folder, agent_id, diags) or {}
            if meta:
                break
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
    if not _racy(stamp):
        _legacy_owner_cache[str(path)] = (stamp, sid)
    return sid


def _glob(directory: Path, pattern: str) -> list[Path]:
    try:
        return sorted(long_paths.glob(directory, pattern))
    except OSError:
        return []


def _transcripts(
    directory: Path, project_dir: Path, diags: list[SubagentDiagnostic], skip: set[str],
) -> Iterator[tuple[Path, Path, str]]:
    """``(listed, real, agent_id)`` of each contained ``agent-*.jsonl`` in ``directory``, without the ids in ``skip``."""
    for path in _glob(directory, "agent-*.jsonl"):
        agent_id = _any_agent_id(path)
        if agent_id is None or agent_id in skip:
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


def _scan(session_file: Path, *copies: Path, full: bool, metas: bool = True, legacy: bool = True) -> SessionFiles:
    """Every agent and internal run of the session; ``full`` adds journals and unknown layouts.

    ``copies``: the session's other files (archive copies). The first file that has
    an agent, a meta, or a journal wins; a later one gives only what that one lost.
    ``metas`` = False reads no meta; ``legacy`` = False skips the legacy layout.
    """
    project_dirs = [f.parent for f in (session_file, *copies)]
    session_uuid = session_file.stem
    diags: list[SubagentDiagnostic] = []
    found: dict[str, AgentFile] = {}
    runs: dict[str, WorkflowRun] = {}
    #: The legacy files of other sessions: their archive copies need no read.
    foreign: set[str] = set()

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

    for n, project_dir in enumerate(project_dirs):
        known, later = set(found), project_dirs[n + 1:]
        sub = project_dir / session_uuid / "subagents"
        sub_real = None
        if _exists(sub):
            sub_real = _real_path_in(sub, project_dir, is_dir=True)
            if sub_real is None:
                diags.append(_skipped(sub, project_dir))
        if sub_real is not None:
            for listed, real, agent_id in _transcripts(sub, project_dir, diags, known):
                add(_agent(listed, real, agent_id, "current", project_dir, diags, metas=metas, later=later))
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
                for listed, real, agent_id in _transcripts(run_dir, project_dir, diags, known):
                    add(_agent(listed, real, agent_id, "workflow", project_dir, diags, run_id,
                               metas=metas, later=later))
                if run_id in runs and runs[run_id].journal is not None:
                    continue
                journal = run_dir / "journal.jsonl"
                journal_real, rows = None, ()
                if _exists(journal):
                    journal_real = _real_path_in(journal, project_dir)
                    if journal_real is None:
                        diags.append(_skipped(journal, project_dir))
                    elif full:
                        rows = _read_journal(journal_real, project_dir, diags)
                runs[run_id] = WorkflowRun(run_id, journal_real, rows)
            if full:
                for path in _glob(sub, "*/**/agent-*.jsonl"):
                    parts = path.relative_to(sub).parts
                    if not (len(parts) == 3 and parts[0] == "workflows"):
                        diags.append(_diag("unknown_layout", _rel(path, project_dir), _any_agent_id(path)))

        for listed, real, agent_id in _transcripts(project_dir, project_dir, diags, known | foreign) if legacy else ():
            sid = legacy_session_id(real)
            if sid == session_uuid:
                add(_agent(listed, real, agent_id, "legacy", project_dir, diags))
            elif not sid or not _SESSION_STEM_RE.fullmatch(sid):
                diags.append(_diag("unknown_owner", f"{listed.name} names no session", agent_id))
            else:
                foreign.add(agent_id)

    if copies:  # a copy repeats the live folder's problems
        diags = list({d.model_dump_json(): d for d in diags}.values())
    return SessionFiles(sorted(found.values(), key=lambda a: a.agent_id), list(runs.values()), diags)


def discover_session_files(session_file: Path, *copies: Path) -> SessionFiles:
    """Everything of the session file ``<project>/<uuid>.jsonl`` (plan P1-05) and its ``copies``.

    Agents of every layout and the internal runs (tagged), the workflow runs
    with their journals, and the diagnostics: skipped files, parse failures
    (``stale: true`` for a kept meta), trailing bytes, unknown layouts,
    unknown owners in the project, and an id in two layouts.
    """
    return _scan(session_file, *copies, full=True)


def discover_agents(session_file: Path, *copies: Path, include_internal: bool = False) -> list[AgentFile]:
    """The agent transcripts of the session file ``<project>/<uuid>.jsonl`` and its ``copies``.

    Sorted by ``agent_id``. An id in two layouts is listed once; the current
    layout wins, then the workflow layout. Internal runs only on request.
    """
    agents = _scan(session_file, *copies, full=False).agents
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


def owner_of(path: Path, archive_roots: Sequence[Path] = ()) -> tuple[Path, AgentFile] | None:
    """``(session file, agent)`` of one agent file, or None with no known session.

    ``archive_roots``: where a copy of the session can hold a meta that its folder lost.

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
    folders = [r / "projects" / project_dir.name for r in archive_roots]
    later = [d for d in folders if fs_path(d / session_file.name).is_file()]
    return session_file, _agent(path, real, agent_id, layout, project_dir, [], run_id, later=later)


def agent_display_name(agent: AgentFile) -> str:
    return agent.description or f"Agent {agent.agent_id}"


#: A session's ``cwd``, by file: ``{path: (fingerprint, cwd)}``.
_cwd_cache: dict[str, tuple[Fingerprint, str]] = {}


def _session_cwd(session_file: Path) -> str:
    """The ``cwd`` of the session's first turn, as the list reader picks it. Cached per file."""
    fp = stable_fingerprint(session_file)
    hit = _cwd_cache.get(str(session_file))
    if hit is not None and hit[0] == fp:
        return hit[1]

    def rows() -> Iterator[dict[str, Any]]:
        with open(fs_path(session_file), "rb") as f:
            for line in f:
                try:
                    entry = orjson.loads(line)
                except orjson.JSONDecodeError:
                    continue
                if isinstance(entry, dict):
                    yield entry

    try:
        return keep_session_cwd(session_file, fp, rows())
    except OSError:
        return ""


def keep_session_cwd(session_file: Path, fp: Fingerprint | None, rows: Iterable[dict[str, Any]]) -> str:
    """:func:`_session_cwd` from the session's rows. ``fp``: :func:`stable_fingerprint` before the read."""
    first_other = None
    for entry in rows:
        kind = entry.get("type")
        if kind == "user":
            first_other = entry
            break
        if first_other is None and (
            kind == "assistant"
            or (kind == "system" and entry.get("subtype") == "local_command")
        ):
            first_other = entry
    cwd = (first_other or {}).get("cwd") or ""
    if fp is not None:
        _cwd_cache[str(session_file)] = (fp, cwd)
    return cwd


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


def subagents_found(session_file: Path, *copies: Path) -> list[dict[str, Any]]:
    """The ``subagents_found`` of a session detail (contract item 3)."""
    return [
        {"agent_id": a.agent_id, "agent_description": a.description}
        for a in discover_agents(session_file, *copies)
    ]


# --- The membership and evidence cache (plan P1-10) -------------------------

#: A file or folder changed this recently gives a stamp that never matches:
#: a second change in the same clock tick keeps its mtime. Ticks are coarse:
#: up to 10 ms on Linux, about 16 ms on Windows. Git calls such entries "racy".
_RACY_NS = 20_000_000


def _racy(fp: Fingerprint) -> bool:
    return time.time_ns() - fp[1] < _RACY_NS


def stable_fingerprint(path: Path) -> Fingerprint | None:
    """The fingerprint to take before a read whose result is cached; None (do not cache) for a racy file."""
    fp = _fingerprint(path)
    return None if fp is None or _racy(fp) else fp


def _stamp(parts: list[tuple[str, Fingerprint | None]]) -> str:
    """A digest of named fingerprints; unique (never cached in effect) while one is racy."""
    text = orjson.dumps(parts)
    if any(fp is not None and _racy(fp) for _, fp in parts):
        text += b"/racy/%d" % time.time_ns()
    return hashlib.sha256(text).hexdigest()[:32]


def _cache() -> Any:
    # Lazy: the SQLite cache, behind the cloud-sync gate.
    from .summary_cache import get_summary_cache

    return get_summary_cache()


def _members_stamp(session_file: Path) -> str | None:
    """The stats of the folders whose listings decide the current and workflow members.

    A file added, removed, or renamed in ``subagents/``, ``workflows/``, or a
    run folder changes that folder's mtime. None: no ``subagents/`` folder.
    """
    sub = session_file.parent / session_file.stem / "subagents"
    parts = [("subagents", _fingerprint(sub)), ("workflows", _fingerprint(sub / "workflows"))]
    if parts[0][1] is None:
        return None
    if parts[1][1] is not None:
        parts += [(run.name, _fingerprint(run)) for run in _glob(sub / "workflows", "*")]
    return _stamp(parts)


def _legacy_files(project_dir: Path) -> Iterator[tuple[Path, str]]:
    """``(real path, agent_id)`` of each contained legacy file, as :func:`_transcripts` finds them.

    Faster: a plain file in the folder is inside it, so only a link needs ``realpath``.
    """
    try:
        real_dir = Path(long_paths.real_path(project_dir))
        entries = list(os.scandir(fs_path(project_dir)))
    except OSError:
        return
    for entry in sorted(entries, key=lambda e: e.name):
        agent_id = _any_agent_id(Path(entry.name))
        if agent_id is None:
            continue
        if entry.is_symlink():
            real = _real_path_in(project_dir / entry.name, project_dir)
        else:
            real = real_dir / entry.name if entry.is_file() else None
        if real is not None:
            yield real, agent_id


def _legacy_members(project_dirs: set[Path], cache: Any) -> dict[tuple[Path, str], dict[str, bool]]:
    """``{(project folder, session id): {agent_id: is_internal}}`` of the legacy files.

    Each owner is cached under its file's fingerprint, so an in-place change of
    the ``sessionId`` (the folder's mtime stays) is seen; a miss reads the head.
    """
    files = [(d, real, agent_id) for d in sorted(project_dirs) for real, agent_id in _legacy_files(d)]
    stored = cache.get_entries("legacy", [str(real) for _, real, _ in files]) if cache else {}
    fresh: dict[str, tuple[str, bytes]] = {}
    out: dict[tuple[Path, str], dict[str, bool]] = {}
    for project_dir, real, agent_id in files:
        fp = _fingerprint(real)
        if fp is None:
            continue
        stamp, hit = _stamp([("", fp)]), stored.get(str(real))
        if hit is not None and hit[0] == stamp:
            sid = hit[1].decode() or None
        else:
            sid = legacy_session_id(real)
            fresh[str(real)] = (stamp, (sid or "").encode())
        if sid and _SESSION_STEM_RE.fullmatch(sid):
            out.setdefault((project_dir, sid), {})[agent_id] = _internal_kind(agent_id) is not None
    if cache:
        cache.put_entries("legacy", fresh)
    return out


def session_members(session_files: list[Path]) -> dict[Path, dict[str, bool]]:
    """``{session file: {agent_id: is_internal}}``, every layout, for the list's counts.

    On a warm cache no transcript or meta is opened: the current and workflow
    members are cached in ``summary_cache`` under :func:`_members_stamp`, the
    legacy owners under each file's fingerprint. An id in two layouts counts once.
    """
    cache = _cache()
    legacy = _legacy_members({f.parent for f in session_files}, cache)
    # Stat before the scan: a change during the scan then misses the next time.
    stamps = {f: _members_stamp(f) for f in session_files}
    stored = cache.get_entries("members", [str(f) for f, s in stamps.items() if s]) if cache else {}
    fresh: dict[str, tuple[str, bytes]] = {}
    out: dict[Path, dict[str, bool]] = {}
    for f, stamp in stamps.items():
        found: dict[str, bool] = {}
        if stamp is not None:
            hit = stored.get(str(f))
            if hit is not None and hit[0] == stamp:
                found = orjson.loads(hit[1])
            else:
                agents = _scan(f, full=False, metas=False, legacy=False).agents
                found = {a.agent_id: a.is_internal for a in agents}
                fresh[str(f)] = (stamp, orjson.dumps(found))
        out[f] = {**legacy.get((f.parent, f.stem), {}), **found}
    if cache:
        cache.put_entries("members", fresh)
    return out


def evidence_revision(session_file: Path, *copies: Path) -> str:
    """The evidence revision of the session's graph (plan P1-10, old plan Step 1.1).

    A digest of the ``(inode, mtime_ns, size)`` of every file that the graph
    can read: the session, and for it and each of its ``copies`` everything
    under the ``subagents/`` folder (transcripts, metas, journals, run
    folders) and the project's legacy agent files. The inode catches an
    atomic replace with the same size and mtime. The graph, the enriched
    detail, and the steps share it.
    """
    parts = [(session_file.name, _fingerprint(session_file))]
    for f in (session_file, *copies):
        sub = f.parent / f.stem / "subagents"
        # shortcut: a symlinked folder under subagents/ is stamped, not walked;
        # walk it too if such layouts ever show up.
        for root, dirs, names in long_paths.walk(sub):
            dirs.sort()
            rel = Path(root).relative_to(sub).as_posix()
            parts += [(f"{rel}/{n}", _fingerprint(Path(root) / n)) for n in sorted([*dirs, *names])]
        parts += [(p.name, _fingerprint(p)) for p in _glob(f.parent, "agent-*.jsonl")]
    return _stamp(parts)
