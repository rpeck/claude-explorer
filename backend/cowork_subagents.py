"""Cowork subagents: membership, the graph, and agent transcripts (issue #46, P1-30).

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §10 (U-l); the
shapes are in ``PLANS/contracts/46-phase1/models.md``. Two kinds of evidence,
both exact:

* **Inline rows** in ``audit.jsonl``: a row whose ``parent_tool_use_id`` is the
  id of an ``Agent`` or ``Task`` tool_use in the same file is that agent's row.
  It leaves the main stream (``cowork_reader``) and is the agent's transcript.
  A ``parent_tool_use_id`` that names another tool (a progress row) stays.
* **Inner Claude Code transcripts** under ``local_<id>/.claude/projects/<project>/``,
  found by ``cc_subagents`` with its containment per project. The meta
  ``toolUseId``, else a paired ``toolUseResult.agentId`` in the inner session,
  links an inner agent to its call.

An inline agent has no agent id: its node id is its call id, unless an inner
transcript links to the same call, which gives the inner agent id.
"""

from __future__ import annotations

import dataclasses
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import orjson

from .long_paths import fs_path

if TYPE_CHECKING:
    from backend.cc_subagents import AgentFile
    from backend.models import Invocation, SubagentDiagnostic, SubagentGraph
    from backend.sources.cowork import CoworkAdapter

#: The tool calls that start a subagent.
AGENT_CALL_NAMES = frozenset({"Agent", "Task"})


def _blocks(entry: dict[str, Any]) -> list[dict[str, Any]]:
    msg = entry.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def agent_calls(entries: list[dict[str, Any]]) -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
    """``tool_use id -> (row, block)`` of each ``Agent`` or ``Task`` call, in file order."""
    out: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for entry in entries:
        if entry.get("type") != "assistant":
            continue
        for block in _blocks(entry):
            call_id = block.get("id")
            if block.get("type") == "tool_use" and block.get("name") in AGENT_CALL_NAMES \
                    and isinstance(call_id, str) and call_id:
                out.setdefault(call_id, (entry, block))
    return out


def split_subagent_rows(
    entries: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """``(main rows, {call id: that agent's rows})``. Nested agents' rows go to their own call."""
    calls = agent_calls(entries)
    main: list[dict[str, Any]] = []
    rows: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        parent = entry.get("parent_tool_use_id")
        if isinstance(parent, str) and parent in calls:
            rows.setdefault(parent, []).append(entry)
        else:
            main.append(entry)
    return main, rows


def _has_agent_call(conv: dict[str, Any]) -> bool:
    return any(
        b.get("type") == "tool_use" and b.get("name") in AGENT_CALL_NAMES
        for m in conv.get("chat_messages") or [] for b in m.get("content") or [] if isinstance(b, dict)
    )


def with_index_entries(session_dir: Path, conv: dict[str, Any] | None, *copies: Path) -> dict[str, Any] | None:
    """The search index's copy of ``audit.jsonl``: the main stream, plus one entry
    per agent whose rows are inline (``extra_index_entries``, issue #46 P1-28a).

    An agent without inline rows gets its entry from its inner transcript file
    (:func:`read_inner_agent_for_index`). Reads ``audit.jsonl`` again only when
    the main stream has an Agent or Task call.
    """
    if not conv or not _has_agent_call(conv):
        return conv
    from . import cowork_reader

    found = discover_cowork_subagents(session_dir, *copies)
    sidecar = cowork_reader.read_session_sidecar(session_dir)
    extra = [e for a in found.agents if a.rows for e in [_agent_conversation(session_dir, a, sidecar)] if e]
    return {**conv, "extra_index_entries": extra} if extra else conv


@dataclass(frozen=True)
class CoworkAgent:
    """One subagent (or internal run) of a Cowork session."""

    #: The node id: the inner agent id when a transcript links, else the call id.
    agent_id: str
    tool_use_id: str | None
    #: The ``Agent`` or ``Task`` block in ``audit.jsonl``; None for an inner-only agent.
    call: dict[str, Any] | None = None
    #: The row that holds the call.
    call_row: dict[str, Any] | None = None
    #: The calling agent's node id; None = the session.
    caller_id: str | None = None
    #: The inline rows in ``audit.jsonl``.
    rows: tuple[dict[str, Any], ...] = ()
    inner: AgentFile | None = None
    #: The inner session file that owns ``inner``.
    inner_session: Path | None = None

    @property
    def is_internal(self) -> bool:
        return self.inner is not None and self.inner.is_internal


@dataclass
class CoworkSubagents:
    """Everything :func:`discover_cowork_subagents` found for one session."""

    entries: list[dict[str, Any]]
    agents: list[CoworkAgent]
    #: ``toolUseResult`` of the inner sessions, by call id.
    results: dict[str, dict[str, Any]]
    diagnostics: list[SubagentDiagnostic]


def inner_session_files(session_dir: Path) -> list[Path]:
    """The inner Claude Code session files, each inside its project inside ``.claude/projects``."""
    from .cc_jsonl_io import discover_jsonl_files
    from .cc_subagents import _real_path_in

    projects = session_dir / ".claude" / "projects"
    if not os.path.lexists(fs_path(projects)) or _real_path_in(projects, session_dir, is_dir=True) is None:
        return []
    return sorted(
        p for p in discover_jsonl_files(session_dir / ".claude")
        if _real_path_in(p.parent, projects, is_dir=True) and _real_path_in(p, p.parent)
    )


def inner_sessions(*session_dirs: Path) -> list[list[Path]]:
    """Each inner session's files, one per copy of the Cowork session folder, in the folders' order."""
    by_name: dict[tuple[str, str], list[Path]] = {}
    for d in session_dirs:
        for p in inner_session_files(d):
            by_name.setdefault((p.parent.name, p.name), []).append(p)
    return list(by_name.values())


def inner_agent_files(session_dir: Path, *, include_internal: bool = True) -> list[Path]:
    """The inner agent transcripts (internal runs on request), as listed, each in its project."""
    from .cc_subagents import _real_path_in, iter_agent_files

    if not inner_session_files(session_dir):
        return []
    projects = session_dir / ".claude" / "projects"
    return [
        p for p in iter_agent_files(session_dir / ".claude", include_internal=include_internal)
        if _real_path_in(projects / p.relative_to(projects).parts[0], projects, is_dir=True)
    ]


def inner_transcript_files(session_dir: Path) -> list[Path]:
    """Every inner transcript (sessions, agents, internal runs), as listed, for the archive copy."""
    sessions = inner_session_files(session_dir)
    return [*sessions, *inner_agent_files(session_dir)] if sessions else []


def _agent_results(session_file: Path) -> dict[str, tuple[str, dict[str, Any]]]:
    """``agentId -> (call id, toolUseResult)`` from the result rows of an inner session."""
    out: dict[str, tuple[str, dict[str, Any]]] = {}
    try:
        with open(fs_path(session_file), "rb") as f:
            for line in f:
                if b'"toolUseResult"' not in line:
                    continue
                try:
                    entry = orjson.loads(line)
                except orjson.JSONDecodeError:
                    continue
                result = entry.get("toolUseResult") if isinstance(entry, dict) else None
                agent_id = result.get("agentId") if isinstance(result, dict) else None
                if not isinstance(agent_id, str):
                    continue
                for block in _blocks(entry):
                    call_id = block.get("tool_use_id")
                    if block.get("type") == "tool_result" and isinstance(call_id, str) and call_id:
                        out.setdefault(agent_id, (call_id, result))
    except OSError:
        pass
    return out


def _inner_agents(
    *session_dirs: Path,
) -> tuple[list[tuple[Path, AgentFile]], dict[str, dict[str, Any]], list[SubagentDiagnostic]]:
    from .cc_subagents import discover_session_files

    found: list[tuple[Path, AgentFile]] = []
    results: dict[str, dict[str, Any]] = {}
    diags: list[SubagentDiagnostic] = []
    for session_file, *copies in inner_sessions(*session_dirs):
        files = discover_session_files(session_file, *copies)
        diags.extend(files.diagnostics)
        paired = _agent_results(session_file)
        for call_id, result in paired.values():
            results.setdefault(call_id, result)
        for agent in files.agents:
            # The meta's toolUseId wins; else the paired result names the call.
            if agent.tool_use_id is None and agent.agent_id in paired and not agent.is_internal:
                agent = dataclasses.replace(agent, tool_use_id=paired[agent.agent_id][0])
            found.append((session_file, agent))
    return found, results, diags


def discover_cowork_subagents(session_dir: Path, *copies: Path) -> CoworkSubagents:
    """The subagents and internal runs of the session folder ``local_<id>/`` (or ``remote_<id>/``).

    ``copies``: its archive copies, for the inner transcripts that this folder lost.
    """
    from .agent_session_io import parse_jsonl_file

    entries = parse_jsonl_file(session_dir / "audit.jsonl")
    _, rows = split_subagent_rows(entries)
    calls = agent_calls(entries)
    inner, results, diags = _inner_agents(session_dir, *copies)
    by_call = {a.tool_use_id: (sf, a) for sf, a in inner if a.tool_use_id in calls and not a.is_internal}
    node_of = {c: by_call[c][1].agent_id if c in by_call else c for c in calls}

    agents: list[CoworkAgent] = []
    for call_id, (row, block) in calls.items():
        parent = row.get("parent_tool_use_id")
        session_file, agent = by_call.get(call_id, (None, None))
        agents.append(CoworkAgent(
            node_of[call_id], call_id, block, row,
            caller_id=node_of.get(parent) if isinstance(parent, str) else None,
            rows=tuple(rows.get(call_id, ())), inner=agent, inner_session=session_file,
        ))
    linked = {a.inner.agent_id for a in agents if a.inner is not None}
    known = set(node_of.values()) | {a.agent_id for _, a in inner}
    for session_file, agent in inner:
        if agent.agent_id in linked:
            continue
        caller = agent.parent_agent_id if agent.parent_agent_id in known else None
        agents.append(CoworkAgent(agent.agent_id, agent.tool_use_id, caller_id=caller,
                                  inner=agent, inner_session=session_file))
    return CoworkSubagents(entries, agents, results, diags)


def find_cowork_agent(session_dir: Path, agent_id: str, *copies: Path) -> CoworkAgent | None:
    """The agent with this node id, found only through discovery."""
    return next((a for a in discover_cowork_subagents(session_dir, *copies).agents if a.agent_id == agent_id), None)


def read_cowork_agent(session_dir: Path, agent_id: str, *copies: Path) -> dict[str, Any] | None:
    """The agent's transcript, in the session's identity (``uuid`` = the session's).

    The inline rows when ``audit.jsonl`` has them, else the inner transcript.
    """
    from . import cowork_reader

    agent = find_cowork_agent(session_dir, agent_id, *copies)
    if agent is None:
        return None
    return _agent_conversation(session_dir, agent, cowork_reader.read_session_sidecar(session_dir))


def agent_conversations(session_dir: Path, *copies: Path, include_internal: bool) -> list[dict[str, Any]]:
    """Every agent transcript of the session (internal runs on request), for the linear search."""
    from . import cowork_reader

    if not fs_path(session_dir / "audit.jsonl").is_file():
        return []
    found = discover_cowork_subagents(session_dir, *copies)
    sidecar = cowork_reader.read_session_sidecar(session_dir)
    return [e for a in found.agents if include_internal or not a.is_internal
            for e in [_agent_conversation(session_dir, a, sidecar)] if e]


def read_inner_agent_for_index(path: Path) -> dict[str, Any] | None:
    """The index entry of one inner agent file, or None.

    None when the agent's rows are inline in ``audit.jsonl``: that file's entry
    holds them (the route shows the inline rows first), so one agent has one entry.
    """
    from . import cowork_reader
    from .long_paths import real_path

    session_dir = next((p.parent for p in path.parents if p.name == ".claude"), None)
    if session_dir is None:
        return None
    real = Path(real_path(path))
    agent = next((a for a in discover_cowork_subagents(session_dir).agents
                  if a.inner is not None and a.inner.path == real), None)
    if agent is None or agent.rows:
        return None
    conv = _agent_conversation(session_dir, agent, cowork_reader.read_session_sidecar(session_dir))
    if conv is not None and agent.is_internal:
        conv["internal_kind"] = agent.inner.internal_kind if agent.inner else None
    return conv


def _agent_conversation(session_dir: Path, agent: CoworkAgent, sidecar: dict[str, Any]) -> dict[str, Any] | None:
    from . import cowork_reader
    from .archive_sync import machine_fields
    from .claude_code_reader import read_claude_code_conversation

    if agent.rows:
        data = cowork_reader.conversation_from_entries(session_dir, list(agent.rows))
    elif agent.inner is not None:
        data = read_claude_code_conversation(agent.inner.path)
    else:
        return None
    if not data:
        return None
    messages = data.get("chat_messages") or []
    description = _description(agent)
    cwd = sidecar.get("cwd", "")
    return {
        **data,
        "uuid": cowork_reader.session_uuid(session_dir, sidecar),
        "source": "CLAUDE_COWORK",
        "agent_id": agent.agent_id,
        "agent_description": description,
        "name": description or f"Agent {agent.agent_id}",
        "created_at": messages[0]["created_at"] if messages else data.get("created_at"),
        "updated_at": messages[-1]["updated_at"] if messages else data.get("updated_at"),
        "project_path": cwd,
        "sandbox_path": cwd,
        **machine_fields(session_dir),
    }


# --- The graph -------------------------------------------------------------------


def _input(agent: CoworkAgent) -> dict[str, Any]:
    value = (agent.call or {}).get("input")
    return value if isinstance(value, dict) else {}


def _text(value: Any) -> str | None:
    return (value.strip() or None) if isinstance(value, str) else None


def _description(agent: CoworkAgent) -> str | None:
    return _text(_input(agent).get("description")) or (agent.inner.description if agent.inner else None)


def _when(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _invocation(agent: CoworkAgent, found: CoworkSubagents, errors: dict[str, bool]) -> Invocation:
    """Outcome: the inner result's status, else the call's result in ``audit.jsonl``."""
    from backend.models import Invocation, InvocationUsage

    call_id = agent.tool_use_id or ""
    result = found.results.get(call_id) or {}
    status = result.get("status")
    if isinstance(status, str) and status:
        outcome = status
    elif call_id in errors:
        outcome = "failed" if errors[call_id] else "completed"
    else:
        outcome = "unknown"
    usage = InvocationUsage(
        total_tokens=_int(result.get("totalTokens")), tool_uses=_int(result.get("totalToolUseCount")),
        duration_ms=_int(result.get("totalDurationMs")), source="tool_result",
    )
    has_usage = any(v is not None for v in (usage.total_tokens, usage.tool_uses, usage.duration_ms))
    return Invocation(tool_use_id=call_id, kind="spawn", outcome=outcome, usage=usage if has_usage else None)


def _forms_cycle(node: str, callers: dict[str, str | None]) -> bool:
    seen: set[str] = set()
    caller = callers.get(node)
    while caller and caller not in seen:
        if caller == node:
            return True
        seen.add(caller)
        caller = callers.get(caller)
    return False


def graph_of_session_dir(session_dir: Path, uuid: str, *copies: Path) -> SubagentGraph:
    """The ``SubagentGraph`` of one Cowork session folder; ``uuid`` is the conversation's."""
    from .agent_session_io import _get_message_key
    from .models import (
        SubagentDiagnostic,
        SubagentEdge,
        SubagentGraph,
        SubagentNode,
        TranscriptLocator,
    )

    found = discover_cowork_subagents(session_dir, *copies)
    # A merged message takes the uuid of its first row (agent_session_io).
    first_uuid: dict[str, Any] = {}
    errors: dict[str, bool] = {}
    for entry in found.entries:
        key = _get_message_key(entry)
        if key:
            first_uuid.setdefault(key, entry.get("uuid"))
        for block in _blocks(entry):
            if block.get("type") == "tool_result" and isinstance(block.get("tool_use_id"), str):
                errors.setdefault(block["tool_use_id"], block.get("is_error") is True)

    callers = {a.agent_id: a.caller_id for a in found.agents}
    nodes, edges, diags = [], [], list(found.diagnostics)
    for agent in found.agents:
        inner = agent.inner
        node = SubagentNode(
            id=agent.agent_id, kind="agent", source="CLAUDE_COWORK",
            locator=TranscriptLocator(session_uuid=uuid, agent_id=agent.agent_id),
            agent_type=_text(_input(agent).get("subagent_type")) or (inner.agent_type if inner else None),
            description=_description(agent),
            model=(inner.model if inner else None) or next(
                (_text(r["message"].get("model")) for r in agent.rows
                 if r.get("type") == "assistant" and isinstance(r.get("message"), dict)), None),
            started_at=_when(agent.rows[0].get("_audit_timestamp")) if agent.rows else None,
            last_write_at=_when(agent.rows[-1].get("_audit_timestamp")) if agent.rows else None,
        )
        nodes.append(node)
        if agent.is_internal:
            # No link attempt: the Tree puts it in "Internal runs".
            node.kind, node.internal_kind = "internal", inner.internal_kind if inner else None
            continue
        if not agent.rows and inner is None:
            node.kind, node.transcript_state = "ghost", "missing"
        node.caller_kind = "agent" if agent.caller_id else "session"
        node.caller_id = agent.caller_id or uuid
        if agent.tool_use_id:
            node.tool_use_id, node.link_quality = agent.tool_use_id, "exact"
            node.invocations = [_invocation(agent, found, errors)]
        if _forms_cycle(agent.agent_id, callers):
            diags.append(SubagentDiagnostic(
                code="invalid_topology", detail=f"{agent.agent_id} is its own caller", node_id=agent.agent_id,
            ))
            continue
        row = agent.call_row
        key = _get_message_key(row) if row is not None else None
        edges.append(SubagentEdge(
            kind="spawned", source=node.caller_id, target=agent.agent_id,
            tool_use_id=node.tool_use_id, message_uuid=first_uuid.get(key) if key else None,
        ))
    return SubagentGraph(session_uuid=uuid, source="CLAUDE_COWORK", agents=nodes, edges=edges, diagnostics=diags)


def build_cowork_graph(adapter: CoworkAdapter, uuid: str) -> SubagentGraph | None:
    """The graph of the Cowork conversation ``uuid`` (the copy that the list shows); None if unknown."""
    hit = adapter.find(uuid)
    if hit is None:
        return None
    session_dir = hit[1].parent
    return graph_of_session_dir(session_dir, uuid, *adapter._store._cowork_copies(session_dir))
