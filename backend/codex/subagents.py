"""Codex subagent threads: the parent link and its kind, the counts, and the graph.

Issue #46 Phase 1, plan §3 P1-09 with §10 (the corrected H5 rule) and U-j/U-k.
The contract shapes are in ``PLANS/contracts/46-phase1/models.md``.

#79's ``history.parent_uuid`` merges a fork parent, the top-level
``parent_thread_id``, and the spawn parent; it stays as it is. This module
tells them apart. Only ``session_meta`` counts: a parent known only from the
state database stays unclassified.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from backend.models import SubagentGraph
    from backend.sources.codex import CodexAdapter

SUBAGENT = "subagent"
FORK = "fork"
COMPACT = "compact"
#: Rows in the list that also hang under their parent in the graph (U-j, U-k).
DELEGATE_KINDS = ("review", "guardian_review", "memory_consolidation")
#: Kinds whose parent link puts a thread in its parent's tree. A fork starts its own.
TREE_KINDS = (SUBAGENT, COMPACT, *DELEGATE_KINDS)

# ``source.subagent`` (or ``source.subagent.other``, or ``source.internal``) label -> kind.
_SOURCE_KINDS = {
    "review": "review",
    "compact": COMPACT,
    "memory_consolidation": "memory_consolidation",
    "guardian": "guardian_review",
}


def subagent_parent(meta: dict[str, Any]) -> tuple[str | None, str | None]:
    """(parent thread, kind) from a ``session_meta``; ``(None, None)`` when unclassified.

    1. ``source.subagent.thread_spawn``: a subagent of its ``parent_thread_id``,
       even when ``forked_from_id`` is also set (a spawn with copied history).
    2. A review, guardian review, memory consolidation, or compact thread: that
       kind, under the top-level ``parent_thread_id``, else under ``session_id``
       when it is not the thread's own id.
    3. ``thread_source = "subagent"`` with a top-level ``parent_thread_id`` and
       no ``source.subagent``: a subagent.
    4. ``forked_from_id``: a fork.
    """
    thread_id = meta.get("id")

    def other(value: Any) -> str | None:
        return value if isinstance(value, str) and value and value != thread_id else None

    source = meta.get("source")
    sub = source.get("subagent") if isinstance(source, dict) else None
    spawn = sub.get("thread_spawn") if isinstance(sub, dict) else None
    if isinstance(spawn, dict):
        return other(spawn.get("parent_thread_id")), SUBAGENT
    kind = _delegate_kind(meta.get("thread_source"), source, sub)
    if kind is not None:
        return other(meta.get("parent_thread_id")) or other(meta.get("session_id")), kind
    parent = other(meta.get("parent_thread_id"))
    if sub is None and meta.get("thread_source") == SUBAGENT and parent:
        return parent, SUBAGENT
    fork = other(meta.get("forked_from_id"))
    if fork:
        return fork, FORK
    return None, None


def _delegate_kind(thread_source: Any, source: Any, sub: Any) -> str | None:
    if thread_source in ("guardian_review", "memory_consolidation"):
        return thread_source
    label = sub
    if isinstance(sub, dict):
        label = sub.get("other")
    elif sub is None and isinstance(source, dict):
        label = source.get("internal")
    return _SOURCE_KINDS.get(label) if isinstance(label, str) else None


def spawn_outcome(status: str | None) -> str:
    """The invocation outcome of a stored agent state: ``running`` is ``launched``."""
    if not status:
        return "unknown"
    return "launched" if status == "running" else status


# --- The tree (list rows only) -------------------------------------------------


def tree_parents(rows: dict[str, dict[str, Any]]) -> dict[str, str]:
    """child -> parent, for the tree kinds whose parent is a row."""
    out = {}
    for uuid, row in rows.items():
        parent = row.get("subagent_parent")
        if row.get("subagent_kind") in TREE_KINDS and parent in rows and parent != uuid:
            out[uuid] = parent
    return out


def tree_root(uuid: str, parents: dict[str, str]) -> str:
    seen = {uuid}
    while uuid in parents and parents[uuid] not in seen:
        uuid = parents[uuid]
        seen.add(uuid)
    return uuid


def add_tree_counts(rows: Iterable[dict[str, Any]]) -> None:
    """Set ``subagent_count`` and ``internal_run_count`` on each row: its descendants.

    From the rows only, so a warm list opens no rollout.
    """
    rows = [r for r in rows if isinstance(r.get("uuid"), str)]
    by_uuid = {r["uuid"]: r for r in rows}
    children: dict[str, list[str]] = {}
    for child, parent in tree_parents(by_uuid).items():
        children.setdefault(parent, []).append(child)
    for row in rows:
        agents = internal = 0
        seen = {row["uuid"]}
        stack = list(children.get(row["uuid"], ()))
        while stack:
            uuid = stack.pop()
            if uuid in seen:
                continue
            seen.add(uuid)
            if by_uuid[uuid].get("subagent_kind") == COMPACT:
                internal += 1
            else:
                agents += 1
            stack.extend(children.get(uuid, ()))
        row["subagent_count"] = agents
        row["internal_run_count"] = internal


# --- The graph -------------------------------------------------------------------


def build_codex_graph(adapter: CodexAdapter, uuid: str) -> SubagentGraph | None:
    """The graph of the tree that holds ``uuid``, rooted at its root thread; None if unknown.

    Membership comes from the list rows. Each subagent's call link is read in
    its caller's projected ``spawn_agent`` blocks.
    """
    from backend.models import (
        Invocation,
        SubagentEdge,
        SubagentGraph,
        SubagentNode,
        TranscriptLocator,
    )

    rows = {r["uuid"]: r for r in adapter.list_rows(full_content=False, include_phantom=False)
            if isinstance(r.get("uuid"), str)}
    if uuid not in rows:
        return None
    parents = tree_parents(rows)
    root = tree_root(uuid, parents)
    members = sorted(
        (u for u in rows if u != root and tree_root(u, parents) == root),
        key=lambda u: (str(rows[u].get("created_at") or ""), u),
    )

    paths: dict[str, Path] = {}
    convs: dict[str, dict[str, Any] | None] = {}

    def conv(u: str) -> dict[str, Any] | None:
        if not paths:
            paths.update((p.stem, p) for p in adapter.discover())
        if u not in convs:
            path = paths.get(u)
            convs[u] = adapter.load(path) if path is not None else None
        return convs[u]

    nodes, edges = [], []
    for u in members:
        row, kind, caller = rows[u], rows[u].get("subagent_kind"), parents[u]
        node = SubagentNode(
            id=u, kind="agent", source="CODEX", locator=TranscriptLocator(session_uuid=u),
            title=row.get("name"), model=row.get("model") or None,
            started_at=_when(row.get("created_at")), last_write_at=_when(row.get("updated_at")),
        )
        nodes.append(node)
        if kind == COMPACT:
            # An internal run: no link attempt; the Tree puts it in "Internal runs".
            node.kind, node.internal_kind = "internal", "compact"
            continue
        node.agent_type = _agent_role(row) if kind == SUBAGENT else kind
        node.caller_kind = "session" if caller == root else "agent"
        node.caller_id = caller
        message_uuid = None
        if kind == SUBAGENT:
            caller_conv = conv(caller)
            if caller_conv is None:
                node.evidence = "partial"
            else:
                quality, found = _link(caller_conv, u, lambda u=u: _prompts(conv(u)))
                node.link_quality = quality
                if quality == "ambiguous":
                    node.link_candidates = [b["id"] for _, b in found]
                elif found:
                    message_uuid, block = found[0]
                    node.tool_use_id = block["id"]
                    state = _agent_state(caller_conv, block["id"], u) if quality == "exact" else None
                    node.invocations = [Invocation(tool_use_id=block["id"], kind="spawn", outcome=spawn_outcome(state))]
        edges.append(SubagentEdge(kind="spawned", source=caller, target=u,
                                  tool_use_id=node.tool_use_id, message_uuid=message_uuid))
    graph = SubagentGraph(session_uuid=root, source="CODEX", agents=nodes, edges=edges)
    # P1-27: the forks of the root and of each member, from the same rows.
    from backend.fork_links import LinkIndex, add_link_nodes, codex_evidence

    index = LinkIndex(codex_evidence(r) for r in rows.values())
    return add_link_nodes(graph, index, [root, *members], lambda u: rows[u].get("name"))


def _when(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _agent_role(row: dict[str, Any]) -> str | None:
    source = row.get("session_source")
    sub = source.get("subagent") if isinstance(source, dict) else None
    spawn = sub.get("thread_spawn") if isinstance(sub, dict) else None
    role = spawn.get("agent_role") if isinstance(spawn, dict) else None
    return role if isinstance(role, str) and role else None


def _spawn_blocks(conv: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return [
        (m["uuid"], b)
        for m in conv.get("chat_messages") or []
        for b in m.get("content") or []
        if b.get("type") == "tool_use" and b.get("name") == "spawn_agent" and b.get("id")
    ]


def _input(block: dict[str, Any]) -> dict[str, Any]:
    value = block.get("input")
    return value if isinstance(value, dict) else {}


def _prompt(block: dict[str, Any]) -> str | None:
    inp = _input(block)
    # ``prompt`` on a CollabAgentToolCall item; ``message`` on a legacy function call.
    text = inp.get("prompt") if inp.get("prompt") is not None else inp.get("message")
    return text.strip() or None if isinstance(text, str) else None


def _prompts(conv: dict[str, Any] | None) -> set[str]:
    """The child's user prompts. Copied parent turns count too; they rarely equal a spawn prompt."""
    texts = {(m.get("text") or "").strip() for m in (conv or {}).get("chat_messages") or [] if m.get("sender") == "human"}
    texts.discard("")
    return texts


def _link(
    caller: dict[str, Any], child: str, prompts: Callable[[], set[str]]
) -> tuple[str, list[tuple[str, dict[str, Any]]]]:
    """(link quality, the matching blocks with their message uuids)."""
    blocks = _spawn_blocks(caller)
    for message_uuid, block in blocks:
        ids = _input(block).get("receiver_thread_ids")
        if isinstance(ids, list) and child in ids:
            return "exact", [(message_uuid, block)]
    # The prompt rule: only calls that name no receiver, inside the verified caller.
    open_calls = [(m, b) for m, b in blocks if not _input(b).get("receiver_thread_ids")]
    if not open_calls:
        return "unresolved", []
    wanted = prompts()
    found = [(m, b) for m, b in open_calls if _prompt(b) in wanted]
    if len(found) == 1:
        return "prompt_match", found
    return ("ambiguous", found) if found else ("unresolved", [])


def _agent_state(conv: dict[str, Any], tool_use_id: str, child: str) -> str | None:
    """The stored state of ``child`` in a spawn call's result.

    The projection writes one ``<thread id>: <state>[: <detail>]`` line per
    agent (``projection._collab_agent_tool_call``).
    """
    for m in conv.get("chat_messages") or []:
        for b in m.get("content") or []:
            if b.get("type") != "tool_result" or b.get("tool_use_id") != tool_use_id:
                continue
            text = "\n".join(c.get("text") or "" for c in b.get("content") or [] if isinstance(c, dict))
            for line in text.splitlines():
                if line.startswith(f"{child}: "):
                    return line[len(child) + 2:].split(": ", 1)[0] or None
    return None
