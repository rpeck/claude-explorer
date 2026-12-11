"""The subagent graph of a Claude Code session: call linkage and invocations (issue #46).

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-08, §9 M1,
§10; the old plan (``ff1a9422``) §4.1-§4.3 and Step 1.1 (ghosts, progress
rows, order independence) and §8.1 (the five result shapes under ``Task``
and ``Agent``). Shapes: ``PLANS/contracts/46-phase1/models.md``.

Membership comes from :func:`backend.cc_subagents.discover_session_files`.
Call linkage is a second fact, and needs evidence inside the verified
immediate caller (the root session, or the agent that ``parentAgentId``
names). In this order:

1. Exact: the meta ``toolUseId`` or ``enclosingToolUseId``, or an Agent/Task
   result whose ``toolUseResult.agentId`` names the agent (paired with its
   call by ``tool_use_id``). The call's transcript is the caller. Two
   different calls, or a caller other than ``parentAgentId``, give
   ``conflicting_evidence`` and no linked call.
2. A named call that is not in a loaded caller: ``dangling_tool_use_id``,
   and no prompt match runs. While the caller is not read: ``partial``.
3. With no exact evidence: the agent's first user message equals the
   ``input.prompt`` of exactly one unclaimed Agent/Task call of the caller
   (``prompt_match``); several give ``ambiguous``; none ``unresolved``.

Never by time, position, nearest call, or display name. Internal runs get
no link attempt. Nested callers load lazily: :func:`build_graph` reads the
root session, and an agent transcript only up to its first user row (for
the prompt rule); :func:`resolve` also reads the transcripts of one agent
and its callers.

An agent whose ``parentAgentId`` names an agent of the session always sits
under it: a ``spawned`` edge, without a ``tool_use_id`` while no call is
linked. :func:`resolve` adds links; it moves or drops none of
:func:`build_graph`'s.

A transcript is read once while its file stays the same (P1-34): its compact
facts (:func:`_extract`) stay in a cache bounded by bytes. The message reader's
own read of the file fills it (:func:`read_rows`).
"""

from __future__ import annotations

import hashlib
import re
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import orjson

from . import cc_subagents, cc_task_notification, fork_links, models
from .cc_subagents import (
    AgentFile,
    Fingerprint,
    discover_session_files,
    evidence_revision,
    is_valid_agent_id,
    stable_fingerprint,
)
from .cc_task_notification import parse_task_notification
from .long_paths import fs_path
from .models import (
    Invocation,
    InvocationUsage,
    SubagentDiagnostic,
    SubagentEdge,
    SubagentGraph,
    SubagentNode,
    TaskNotification,
    TranscriptLocator,
    WorkflowNode,
)

#: Both tool names start an agent (old plan §8.1).
AGENT_TOOLS = ("Agent", "Task")
GHOST_DETAIL = "Transcript not on disk"


@dataclass(frozen=True)
class _Call:
    tool_use_id: str
    name: str
    input: dict[str, Any]
    #: The transcript that holds the call: the session uuid or an agent id.
    owner: str
    message_uuid: str | None


@dataclass
class _Transcript:
    owner: str
    calls: list[_Call] = field(default_factory=list)
    #: ``tool_use_id -> (the kept keys of its toolUseResult, is_error)``.
    results: dict[str, tuple[Any, bool]] = field(default_factory=dict)
    #: ``(row uuid, raw text)`` of user rows that may be ``<task-notification>`` rows, in order.
    notes: list[tuple[Any, str]] = field(default_factory=list)


@dataclass
class _Built:
    graph: SubagentGraph
    #: What the enrichment reads (``cc_subagent_enrich``): the read transcripts by owner,
    #: the paired results, the node id -> linked call, and the discovered agents.
    loaded: dict[str, _Transcript] = field(default_factory=dict)
    results: dict[str, tuple[Any, bool]] = field(default_factory=dict)
    links: dict[str, _Call] = field(default_factory=dict)
    files: dict[str, AgentFile] = field(default_factory=dict)


def _diag(code: str, detail: str, node_id: str | None = None) -> SubagentDiagnostic:
    return SubagentDiagnostic(code=code, detail=detail, node_id=node_id)


_UNREADABLE = " cannot be read"


def _rows(path: Path, diags: list[SubagentDiagnostic], name: str, *, until_user: bool = False):
    """The JSON object rows of a JSONL file; bad lines give one diagnostic."""
    bad = 0
    try:
        with open(fs_path(path), "rb") as f:
            while line := f.readline():
                if not line.strip():
                    continue
                try:
                    row = orjson.loads(line)
                except orjson.JSONDecodeError:
                    bad += 1
                    continue
                if not isinstance(row, dict):
                    bad += 1
                    continue
                yield row
                if until_user and row.get("type") == "user":
                    return
    except OSError:
        diags.append(_diag("parse_failure", name + _UNREADABLE))
        return
    finally:
        if bad:
            diags.append(_diag("parse_failure", f"{name} has {bad} bad line(s)"))


def _user_text(row: dict[str, Any]) -> str | None:
    message = row.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list) and content and all(
        isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str) for b in content
    ):
        return "".join(b["text"] for b in content)
    return None


def content_text(content: Any) -> str | None:
    """The joined text blocks of a result's ``content``."""
    if isinstance(content, str):
        return content.strip() or None
    if not isinstance(content, list):
        return None
    texts = [b["text"] for b in content if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)]
    return "\n".join(texts).strip() or None


#: The calls whose input and report the views read. Any other call can only be linked
#: (a meta names it): its id and how it ended are enough.
_LINK_TOOLS = (*AGENT_TOOLS, "Workflow", "SendMessage")
_INPUT_KEYS = ("prompt", "subagent_type", "description", "run_in_background", "to", "workflow")
_RESULT_KEYS = ("status", "isAsync", "wasInterrupted", "totalTokens", "totalToolUseCount", "totalDurationMs",
                "agentId", "runId", "agentType")


def _scalars(obj: Any, keys: Sequence[str]) -> dict[str, Any]:
    return {k: obj[k] for k in keys if isinstance(obj.get(k), (str, int, float))} if isinstance(obj, dict) else {}


def _extract(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """What the graph and the enrichment read of a transcript, as plain JSON.

    Compact: a ``toolUseResult`` can hold a whole file. Only the keys that a
    view reads stay, and of an agent call's result also the report text.
    """
    calls: list[tuple[str, str, dict[str, Any], Any]] = []
    results: dict[str, tuple[dict[str, Any] | None, bool]] = {}
    notes: list[tuple[Any, str]] = []
    names: dict[str, str] = {}
    for row in rows:
        if row.get("forkedFrom"):
            continue  # a record that /branch copied: its agents live in the source (P1-27)
        kind = row.get("type")
        message = row.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if kind == "assistant" and isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_use" and isinstance(b.get("id"), str) and b["id"]:
                    name = names[b["id"]] = str(b.get("name") or "")
                    keys = _INPUT_KEYS if name in _LINK_TOOLS else ("run_in_background",)
                    calls.append((b["id"], name, _scalars(b.get("input"), keys), row.get("uuid")))
        elif kind == "user":
            found = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"] \
                if isinstance(content, list) else []
            for b in found:
                tid = b.get("tool_use_id")
                if isinstance(tid, str) and tid:
                    # One toolUseResult per row: it belongs to a row's only result.
                    tur = row.get("toolUseResult") if len(found) == 1 else None
                    kept = _scalars(tur, _RESULT_KEYS)
                    # A result with no call before it (its name is not known) keeps its text.
                    if isinstance(tur, dict) and names.get(tid, "Agent") in _LINK_TOOLS:
                        kept["content"] = content_text(tur.get("content"))
                    results[tid] = (kept or None, b.get("is_error") is True)
            text = None if found else _user_text(row)
            if text is not None and len(text) <= cc_task_notification.MAX_NOTIFICATION_CHARS \
                    and text.lstrip().startswith("<task-notification>"):
                notes.append((row.get("uuid"), text))
    return {"calls": calls, "results": results, "notes": notes}


#: ``path -> (stamp, the JSON of its facts)``; over the bound, the least recently used go first.
_FACTS: OrderedDict[str, tuple[str, bytes]] = OrderedDict()
_FACTS_MAX_BYTES = 32 * 1024 * 1024
_FACTS_LOCK = threading.Lock()
#: Also in the summary cache, for a new process: the facts of a file that is slow to read and
#: probably not a live session (a live one changes again at once).
_STORE_MIN_BYTES = 4 * 1024 * 1024
_STORE_MIN_AGE_NS = 600 * 1_000_000_000
#: One reader of a file at a time, so concurrent requests share its read. The files share a few locks.
_READ_LOCKS = [threading.RLock() for _ in range(32)]


def read_lock(path: Path) -> threading.RLock:
    return _READ_LOCKS[hash(str(path)) % len(_READ_LOCKS)]


def _remember(path: Path, stamp: str, facts: bytes) -> None:
    with _FACTS_LOCK:
        _FACTS.pop(str(path), None)
        _FACTS[str(path)] = (stamp, facts)
        size = sum(len(f) for _, f in _FACTS.values())
        while size > _FACTS_MAX_BYTES:
            size -= len(_FACTS.popitem(last=False)[1][1])


def _kept_facts(path: Path, fp: Fingerprint | None) -> bytes | None:
    """The facts of the file as ``fp`` saw it: from memory, else from the summary cache."""
    if fp is None:
        return None
    stamp = f"{_CODE}:{fp}"
    with _FACTS_LOCK:
        hit = _FACTS.get(str(path))
        if hit is not None and hit[0] == stamp:
            _FACTS.move_to_end(str(path))
            return hit[1]
    cache = cc_subagents._cache() if fp[2] >= _STORE_MIN_BYTES else None
    stored = cache.get_entries("facts", [str(path)]).get(str(path)) if cache is not None else None
    if stored is None or stored[0] != stamp:
        return None
    _remember(path, stamp, stored[1])
    return stored[1]


def _keep_facts(path: Path, fp: Fingerprint | None, rows: Iterable[dict[str, Any]],
                problems: list[SubagentDiagnostic]) -> bytes:
    """The facts of ``rows``, kept under ``fp`` (:func:`stable_fingerprint` before the read).

    ``problems``: what :func:`_rows` says of the read, complete when ``rows`` ends.
    """
    extracted = _extract(rows)
    details = [d.detail for d in problems]
    facts = orjson.dumps({**extracted, "problems": details})
    if fp is not None and _UNREADABLE not in details:
        stamp = f"{_CODE}:{fp}"
        _remember(path, stamp, facts)
        if fp[2] >= _STORE_MIN_BYTES and time.time_ns() - fp[1] > _STORE_MIN_AGE_NS:
            cache = cc_subagents._cache()
            if cache is not None:
                cache.put_entries("facts", {str(path): (stamp, facts)})
    return facts


def read_rows(path: Path) -> list[dict[str, Any]]:
    """The rows of a transcript for the message reader. What the subagent views read of the
    same rows is kept, so that they do not read the file again."""
    fp = stable_fingerprint(path)
    problems: list[SubagentDiagnostic] = []
    rows = list(_rows(path, problems, ""))
    if fp is None:
        return rows
    if _kept_facts(path, fp) is None:
        _keep_facts(path, fp, rows, problems)
    if not path.name.startswith("agent-"):
        fork_links.keep_evidence(path, fp, rows)
        cc_subagents.keep_session_cwd(path, fp, rows)
    return rows


def _load(path: Path, owner: str, diags: list[SubagentDiagnostic], name: str) -> _Transcript:
    """The facts of one transcript."""
    with read_lock(path):
        fp = stable_fingerprint(path)
        kept = _kept_facts(path, fp)
        if kept is None:
            problems: list[SubagentDiagnostic] = []
            kept = _keep_facts(path, fp, _rows(path, problems, ""), problems)
    facts = orjson.loads(kept)
    diags += [_diag("parse_failure", name + p) for p in facts["problems"]]
    return _Transcript(owner, [_Call(i, n, inp, owner, uuid) for i, n, inp, uuid in facts["calls"]],
                       {i: (tur, err) for i, (tur, err) in facts["results"].items()},
                       [(uuid, text) for uuid, text in facts["notes"]])


def _first_prompt(agent: AgentFile, diags: list[SubagentDiagnostic]) -> str | None:
    """The first user message of a transcript; the read stops at that row (A1, A7)."""
    for row in _rows(agent.path, diags, f"agent-{agent.agent_id}.jsonl", until_user=True):
        if row.get("type") == "user":
            text = _user_text(row)
            return text.strip() if text is not None else None
    return None


def _call_prompt(call: _Call) -> str | None:
    prompt = call.input.get("prompt")
    return prompt.strip() if isinstance(prompt, str) else None


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _result_usage(tur: Any) -> InvocationUsage | None:
    if not isinstance(tur, dict):
        return None
    usage = InvocationUsage(total_tokens=_int(tur.get("totalTokens")), tool_uses=_int(tur.get("totalToolUseCount")),
                            duration_ms=_int(tur.get("totalDurationMs")))
    if usage.total_tokens is None and usage.tool_uses is None and usage.duration_ms is None:
        return None
    usage.source = "tool_result"
    return usage


def invocation(call: _Call, result: tuple[Any, bool] | None, note: TaskNotification | None,
               kind: str = "spawn") -> Invocation:
    """One invocation; the outcome from evidence only (old plan §4.3).

    A notification for this call; else a non-async result (``wasInterrupted``
    is ``interrupted``; a status passes through raw; an error flag without a
    status is ``failed``); else ``launched`` for an async call or a
    SendMessage; else ``unknown``. Usage comes from the same one source.
    """
    if note is not None:
        return Invocation(tool_use_id=call.tool_use_id, kind=kind, outcome=note.status, usage=note.usage)
    tur, is_error = result or (None, False)
    outcome, usage = "unknown", _result_usage(tur)
    status = tur.get("status") if isinstance(tur, dict) else None
    if kind == "message" or (isinstance(tur, dict) and (tur.get("isAsync") is True or status == "async_launched")):
        outcome, usage = "launched", None
    elif isinstance(tur, dict) and tur.get("wasInterrupted") is True:
        outcome = "interrupted"
    elif isinstance(status, str) and status:
        outcome = status
    elif result is not None and is_error:
        outcome = "failed"
    elif result is None and call.input.get("run_in_background") is True:
        outcome = "launched"
    return Invocation(tool_use_id=call.tool_use_id, kind=kind, outcome=outcome, usage=usage)


def _mtime(path: Path) -> datetime | None:
    try:
        return datetime.fromtimestamp(fs_path(path).stat().st_mtime, UTC)
    except OSError:
        return None


def _cycle_nodes(parent: dict[str, str]) -> set[str]:
    """The nodes on a cycle (a self-link too) of a child -> parent map."""
    on_cycle: set[str] = set()
    for start in sorted(parent):
        path, node = [], start
        while node in parent and node not in path:
            path.append(node)
            node = parent[node]
        if node in path:
            on_cycle.update(path[path.index(node):])
    return on_cycle


def _holders(users: dict[str, AgentFile], agent: AgentFile) -> list[str]:
    """The other agents whose transcript holds the call of ``agent``: a byte search, with no parse.

    It looks for the call that the meta names, else for a result that names the agent.
    """
    tool_id = agent.tool_use_id or agent.enclosing_tool_use_id
    needle = (tool_id or agent.agent_id).encode()
    field_of = re.compile(rb'"%s"\s*:\s*"%s"' % (b"id" if tool_id else b"agentId", re.escape(needle)))
    hits = []
    for agent_id, a in sorted(users.items()):
        if agent_id == agent.agent_id:
            continue
        try:
            data = fs_path(a.path).read_bytes()
        except OSError:
            continue
        if needle in data and field_of.search(data):
            hits.append(agent_id)
    return hits


def _build(session_file: Path, focus: str | None = None, copies: Sequence[Path] = (),
           placed: Collection[str] | None = None) -> _Built:
    """``placed`` (:func:`resolve` only): the nodes with a place in the plain graph. The callers
    of the others on the way up from ``focus`` are searched for."""
    root = session_file.stem
    files = discover_session_files(session_file, *copies)
    diags = list(files.diagnostics)
    by_id = {a.agent_id: a for a in files.agents}
    users = {i: a for i, a in by_id.items() if not a.is_internal}
    meta_parent = {i: a.parent_agent_id for i, a in users.items() if a.parent_agent_id}

    # The transcripts to read: the root; with a focus, it and its callers.
    load: set[str] = set()
    searched: set[str] = set()
    todo = [focus] if focus else []
    while todo:
        node = todo.pop()
        if node not in users or node in load:
            continue
        load.add(node)
        if node in meta_parent:
            todo.append(meta_parent[node])
        elif placed is not None and node not in placed and users[node].layout != "workflow":
            searched.add(node)
            todo += _holders(users, users[node])
    loaded = {root: _load(session_file, root, diags, session_file.name)}
    for agent_id in sorted(load):
        loaded[agent_id] = _load(users[agent_id].path, agent_id, diags, f"agent-{agent_id}.jsonl")

    calls: dict[str, _Call] = {}
    results: dict[str, tuple[Any, bool]] = {}
    for t in loaded.values():
        for c in t.calls:
            calls.setdefault(c.tool_use_id, c)
        for tid, r in t.results.items():
            results.setdefault(tid, r)
    #: agent id -> the Agent/Task calls whose paired result names it.
    claims: dict[str, list[str]] = {}
    def result_of(c: _Call) -> dict[str, Any]:
        tur = results.get(c.tool_use_id, (None, False))[0]
        return tur if isinstance(tur, dict) else {}

    for c in calls.values():
        named = result_of(c).get("agentId") if c.name in AGENT_TOOLS else None
        if isinstance(named, str) and is_valid_agent_id(named) and not (named in by_id and by_id[named].is_internal):
            claims.setdefault(named, []).append(c.tool_use_id)
    ghosts = sorted(i for i in claims if i not in by_id)
    claimed = {t for ts in claims.values() for t in ts} | {
        t for a in users.values() for t in (a.tool_use_id, a.enclosing_tool_use_id) if t}

    nodes: dict[str, SubagentNode] = {}
    link: dict[str, _Call] = {}  # node id -> its linked call
    under: dict[str, str] = {}  # agent id -> the parent that its meta names

    def new_node(agent_id: str, kind: str, **kw: Any) -> SubagentNode:
        n = SubagentNode(id=agent_id, kind=kind, source="CLAUDE_CODE",
                         locator=TranscriptLocator(session_uuid=root, agent_id=agent_id), **kw)
        nodes[agent_id] = n
        return n

    def set_caller(n: SubagentNode, owner: str | None) -> None:
        if owner:
            n.caller_kind, n.caller_id = ("session" if owner == root else "agent"), owner

    def exact(n: SubagentNode, call: _Call, quality: str = "exact") -> None:
        n.link_quality, n.tool_use_id = quality, call.tool_use_id
        set_caller(n, call.owner)
        link[n.id] = call

    bad_parent = _cycle_nodes(meta_parent)
    for agent_id, a in sorted(by_id.items()):
        n = new_node(agent_id, "internal" if a.is_internal else "workflow" if a.layout == "workflow" else "agent",
                     agent_type=a.agent_type, description=a.description, model=a.model,
                     internal_kind=a.internal_kind, last_write_at=_mtime(a.path),
                     workflow_run_id=a.workflow_run_id, workflow_phase=a.workflow_phase)
        if a.is_internal:
            continue  # no link attempt: the "Internal runs" group (IR2)
        sources = [("meta toolUseId", a.tool_use_id), ("meta enclosingToolUseId", a.enclosing_tool_use_id),
                   *(("toolUseResult.agentId", t) for t in claims.get(agent_id, ()))]
        sources = [(s, t) for s, t in sources if t]
        named = sorted({t for _, t in sources})
        parent = a.parent_agent_id
        if a.layout == "workflow":
            if named:
                diags.append(_diag("invalid_topology", f"a workflow member also has call evidence ({', '.join(named)})", agent_id))
                n.workflow_run_id = None  # two topology parents: no member edge either
            else:
                n.link_quality, n.caller_kind, n.caller_id = "exact", "workflow", a.workflow_run_id
            continue
        if agent_id in bad_parent:
            diags.append(_diag("invalid_topology", f"parentAgentId {parent} forms a cycle", agent_id))
            continue
        if parent and parent not in users:
            diags.append(_diag("unknown_caller", f"parentAgentId {parent} is not an agent of this session", agent_id))
            continue
        set_caller(n, parent)
        if parent:
            under[agent_id] = parent
        if len(named) > 1:
            diags.append(_diag("conflicting_evidence", "; ".join(f"{s} names {t}" for s, t in sources), agent_id))
            continue
        if named:
            call = calls.get(named[0])
            if call is not None and parent and call.owner != parent:
                diags.append(_diag("conflicting_evidence",
                                   f"{named[0]} is in {call.owner}, but parentAgentId names {parent}", agent_id))
            elif call is not None:
                exact(n, call)
            else:
                # Without parentAgentId the caller is the root; an enclosingToolUseId alone names none.
                expected = parent or (None if sources[0][0] == "meta enclosingToolUseId" else root)
                if expected in loaded or agent_id in searched:
                    diags.append(_diag("dangling_tool_use_id", f"{named[0]} is not in the caller's transcript", agent_id))
                else:
                    n.evidence = "partial"
            continue
        caller = parent or root
        if caller not in loaded:
            n.evidence = "partial"
            continue
        prompt = _first_prompt(a, diags)
        found = [c for c in loaded[caller].calls if c.name in AGENT_TOOLS and c.tool_use_id not in claimed
                 and prompt and _call_prompt(c) == prompt]
        if len(found) == 1:
            exact(n, found[0], "prompt_match")
        elif found:
            n.link_quality, n.link_candidates = "ambiguous", [c.tool_use_id for c in found]

    for g in ghosts:
        ids = claims[g]
        call = calls[ids[0]]
        n = new_node(g, "ghost", transcript_state="missing", agent_type=_str(call.input.get("subagent_type")),
                     description=_str(call.input.get("description")))
        diags.append(_diag("ghost_agent", GHOST_DETAIL, g))
        if len(set(ids)) > 1:
            diags.append(_diag("conflicting_evidence", f"results of {', '.join(ids)} all name {g}", g))
        else:
            exact(n, call)

    # Invalid topology (old plan §4.2): a self-link or a cycle through the linked calls. The metas
    # alone make no cycle here (bad_parent), so a node with a parentAgentId keeps its place.
    loops = _cycle_nodes({**under, **{i: c.owner for i, c in link.items() if c.owner != root}})
    for i in sorted(loops - set(under)):
        diags.append(_diag("invalid_topology", f"the call {link[i].tool_use_id} closes a cycle", i))
        n = nodes[i]
        n.link_quality, n.tool_use_id, n.caller_kind, n.caller_id = "unresolved", None, "unknown", None
        del link[i]

    # Invocations: the spawn, then each SendMessage whose input.to is a node of this graph.
    linkable = {i for i, n in nodes.items() if n.kind != "internal"}
    edges: list[SubagentEdge] = []
    invs: dict[str, list[tuple[_Call, str]]] = {i: [(c, "spawn")] for i, c in link.items()}
    for t in loaded.values():
        for c in t.calls:
            to = c.input.get("to")
            if c.name == "SendMessage" and isinstance(to, str) and to in linkable:
                invs.setdefault(to, []).append((c, "message"))
                edges.append(SubagentEdge(kind="messaged", source=c.owner, target=to,
                                          tool_use_id=c.tool_use_id, message_uuid=c.message_uuid))
    notes: dict[str, TaskNotification] = {}  # tool_use_id -> the newest notification
    for t in loaded.values():
        for _, text in t.notes:
            note = parse_task_notification(text, linkable)
            if note is None:
                continue
            mine = [c.tool_use_id for c, _ in invs.get(note.task_id, ())]
            # Only an explicit correlator picks the invocation; a bare task id picks only a sole one.
            target = note.tool_use_id if note.tool_use_id in mine else (mine[0] if len(mine) == 1 and not note.tool_use_id else None)
            if target:
                notes[target] = note
    for i, pairs in invs.items():
        nodes[i].invocations = [invocation(c, results.get(c.tool_use_id), notes.get(c.tool_use_id), k) for c, k in pairs]

    # Workflow runs: the Workflow call whose result names the run, and the journal's labels.
    workflows = []
    for run in files.workflows:
        call = next((c for c in calls.values() if c.name == "Workflow" and result_of(c).get("runId") == run.run_id), None)
        started = {r["agentId"]: r for r in run.journal_rows
                   if r.get("type") == "started" and isinstance(r.get("agentId"), str)}
        members = sorted(i for i, n in nodes.items() if n.workflow_run_id == run.run_id)
        for i in members:
            row = started.get(i, {})
            nodes[i].description = _str(row.get("label")) or nodes[i].description
            nodes[i].workflow_phase = _str(row.get("phase")) or nodes[i].workflow_phase
        workflows.append(WorkflowNode(
            run_id=run.run_id, name=_str(call.input.get("workflow")) if call else None,
            summary=_str(call.input.get("description")) if call else None,
            tool_use_id=call.tool_use_id if call else None, agent_ids=members))
        if call is not None:
            edges.append(SubagentEdge(kind="spawned", source=call.owner, target=run.run_id,
                                      tool_use_id=call.tool_use_id, message_uuid=call.message_uuid))
        edges.extend(SubagentEdge(kind="member", source=run.run_id, target=i) for i in members)
    edges[:0] = [SubagentEdge(kind="spawned", source=c.owner, target=i, tool_use_id=c.tool_use_id,
                              message_uuid=c.message_uuid) if (c := link.get(i)) else
                 SubagentEdge(kind="spawned", source=under[i], target=i) for i in sorted({*link, *under})]

    graph = SubagentGraph(session_uuid=root, source="CLAUDE_CODE", agents=list(nodes.values()),
                          workflows=workflows, edges=edges, diagnostics=diags)
    return _Built(graph, loaded, results, link, by_id)


def _str(value: Any) -> str | None:
    return (value.strip() or None) if isinstance(value, str) else None


#: The code that shapes a graph: a cached graph of other code is never served.
_CODE = hashlib.sha256(b"".join(
    Path(m.__file__).read_bytes() for m in (sys.modules[__name__], cc_subagents, cc_task_notification, models)
)).hexdigest()[:16]


def _with_links(graph: SubagentGraph, session_file: Path, links: fork_links.LinkIndex | None,
                title_of: fork_links.TitleOf | None) -> SubagentGraph:
    """Add the session's fork and continuation nodes (P1-27). Not in the cached graph:
    they come from the other session files, which the evidence revision does not stamp."""
    index = links if links is not None else fork_links.LinkIndex(fork_links.project_evidence(session_file))
    return fork_links.add_link_nodes(graph, index, [session_file.stem], title_of)


def build_graph(session_file: Path, links: fork_links.LinkIndex | None = None,
                title_of: fork_links.TitleOf | None = None, copies: Sequence[Path] = ()) -> SubagentGraph:
    """The subagent graph of ``<project>/<uuid>.jsonl``, with the agents of its archive ``copies``.

    Reads the root session, the metas and journals, and an agent transcript
    only up to its first user row. A nested agent stays ``partial`` until
    :func:`resolve` reads its caller. Cached in ``summary_cache`` under the
    evidence revision (plan P1-10). Fork and continuation nodes come from
    ``links``, else from the session files of the project folder.
    """
    return _with_links(_plain(session_file, copies), session_file, links, title_of)


def _plain(session_file: Path, copies: Sequence[Path]) -> SubagentGraph:
    """:func:`build_graph`'s graph without the fork and continuation nodes (cached)."""
    cache = cc_subagents._cache()
    stamp = f"{_CODE}:{evidence_revision(session_file, *copies)}"  # before the build: a change during it misses
    graph = None
    if cache is not None:
        hit = cache.get_entries("graph", [str(session_file)]).get(str(session_file))
        if hit is not None and hit[0] == stamp:
            graph = SubagentGraph.model_validate_json(hit[1])
    if graph is None:
        graph = _build(session_file, copies=copies).graph
        if cache is not None:
            cache.put_entries("graph", {str(session_file): (stamp, graph.model_dump_json().encode())})
    return graph


_PLACES = ("spawned", "member")  # the topology edges (models.md §4.9)


def _keep_places(graph: SubagentGraph, plain: SubagentGraph) -> SubagentGraph:
    """``graph``, with each node that ``plain`` places left where it is.

    A caller's transcript can hold evidence against a link of the plain graph
    (two calls, another caller). The diagnostic says so; the node stays, so the
    tree does not depend on which agents were opened.
    """
    here = {e.target: e.source for e in graph.edges if e.kind in _PLACES}
    kept = {e.target: e for e in plain.edges if e.kind in _PLACES and here.get(e.target) != e.source}
    if not kept:
        return graph
    before = {n.id: n for n in plain.agents if n.id in kept}
    facts = ("caller_kind", "caller_id", "tool_use_id", "link_quality", "link_candidates")
    agents = [n if (p := before.get(n.id)) is None else n.model_copy(update={
        **{f: getattr(p, f) for f in facts}, "invocations": p.invocations or n.invocations}) for n in graph.agents]
    edges = [*kept.values(), *(e for e in graph.edges if e.kind not in _PLACES or e.target not in kept)]
    return graph.model_copy(update={"agents": agents, "edges": edges})


def resolve(session_file: Path, agent_id: str, links: fork_links.LinkIndex | None = None,
            title_of: fork_links.TitleOf | None = None, copies: Sequence[Path] = ()) -> SubagentGraph:
    """The graph with the evidence of ``agent_id`` and its callers read (``?resolve=``).

    Reads the transcripts of the agent and of its callers: the ``parentAgentId``
    ancestors, and for an agent that the plain graph does not place (older
    Claude Code), the agent whose transcript holds its call. An unknown id
    gives :func:`build_graph`'s graph.
    """
    if not is_valid_agent_id(agent_id):
        return build_graph(session_file, links, title_of, copies)
    key = (str(session_file), agent_id)
    stamp = f"{_CODE}:{evidence_revision(session_file, *copies)}"  # before the build: a change during it misses
    with _RESOLVED_LOCK:
        hit = _RESOLVED.get(key)
        if hit is not None:
            _RESOLVED.move_to_end(key)
    if hit is not None and hit[0] == stamp:
        graph = hit[1]
    else:
        plain = _plain(session_file, copies)
        placed = {e.target for e in plain.edges if e.kind in _PLACES}
        graph = _keep_places(_build(session_file, agent_id, copies, placed).graph, plain)
        with _RESOLVED_LOCK:
            _RESOLVED[key] = (stamp, graph)
            while len(_RESOLVED) > _RESOLVED_MAX:
                _RESOLVED.popitem(last=False)
    # The link nodes are appended to the lists: the cached graph keeps its own.
    graph = graph.model_copy(update={"agents": list(graph.agents), "edges": list(graph.edges)})
    return _with_links(graph, session_file, links, title_of)


#: :func:`resolve`'s graphs, per (session file, agent), under the evidence revision.
#: In memory: one session has a graph per agent, too many for the summary cache.
_RESOLVED: OrderedDict[tuple[str, str], tuple[str, SubagentGraph]] = OrderedDict()
_RESOLVED_MAX = 32
_RESOLVED_LOCK = threading.Lock()


def ghost_progress(session_file: Path, agent_id: str, built: _Built | None = None) -> list[dict[str, Any]]:
    """A ghost's legacy ``agent_progress`` records, deduplicated, with their parent locators.

    Empty for an agent with a transcript: its own file is the source (C2).
    Each item: ``{"locator": TranscriptLocator, "message": <the progress message>}``.
    ``built``: the :func:`_build` with this focus, if the caller has it. The records can
    be large and only a ghost needs them, so this reads the caller's transcript for them.
    """
    if not is_valid_agent_id(agent_id):
        return []
    built = built or _build(session_file, agent_id)
    call = built.links.get(agent_id)
    if call is None or agent_id in built.files:
        return []
    in_root = call.owner == session_file.stem
    path = session_file if in_root else built.files[call.owner].path
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in _rows(path, [], path.name):
        data = row.get("data")
        if row.get("forkedFrom") or row.get("type") != "progress" or not isinstance(data, dict):
            continue
        # A record counts only with the ghost's identity and its call (C2).
        if data.get("type") != "agent_progress" or data.get("agentId") != agent_id \
                or row.get("parentToolUseID") != call.tool_use_id:
            continue
        msg = data.get("message") if isinstance(data.get("message"), dict) else {}
        key = msg.get("uuid") or row.get("toolUseID") or row.get("uuid")
        if not isinstance(key, str) or key in seen:
            continue
        seen.add(key)
        out.append({
            "locator": TranscriptLocator(session_uuid=session_file.stem, agent_id=None if in_root else call.owner,
                                         message_uuid=row.get("uuid")),
            "message": msg,
        })
    return out
