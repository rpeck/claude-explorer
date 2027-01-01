"""The links between Antigravity conversations: subagents and messages (issue #170, plan A7).

An ``invoke_subagent`` call starts a conversation of its own (the child), as a
Codex ``spawn_agent`` call starts a thread. So the tree comes from the list
rows, like Codex (``backend.codex.subagents``), and the rows carry the
evidence that :func:`conversation_links` reads at load time:

* ``ag_spawned``: the children that this conversation's ``invoke_subagent``
  results name (``child_conversation_id``, set by the transcript reader);
* ``ag_sidecar_children``: the archived ``subagents/<id>/<child>.json``;
* ``ag_summary_parent``: the summary row's ``parent_conversation_id``;
* ``ag_sent_to`` and ``ag_heard_from``: the conversations that this one sent a
  ``send_message`` to, and the ones whose message it received. A child that
  reported to its parent has the outcome "completed" (G7a).

Messages (#91): a ``send_message`` call, and the task of an ``invoke_subagent``
call, reach the receiver as a ``SYSTEM_MESSAGE`` step and as an archived
``messages/<id>/<msg>.json``. Both sides build the same key from the sender,
the receiver, and the text, so ``backend.cc_peer_messages`` links them.
"""

from __future__ import annotations

import hashlib
import re
import uuid as uuid_mod
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import orjson

from backend import long_paths
from backend.antigravity.copier import ID_RE, MESSAGES_DIR, SUBAGENTS_DIR
from backend.antigravity.transcript import STEP_NOTICE_KINDS
from backend.cc_peer_messages import new_ref
from backend.codex.subagents import SUBAGENT, add_tree_counts, tree_root
from backend.long_paths import fs_path

if TYPE_CHECKING:
    from backend.models import SubagentGraph
    from backend.sources.antigravity import AntigravityAdapter

SPAWN_TOOL = "invoke_subagent"
SEND_TOOL = "send_message"
SYSTEM_MESSAGE_KIND = STEP_NOTICE_KINDS["SYSTEM_MESSAGE"]
_MESSAGE_RE = re.compile(
    r"\[Message\] timestamp=\S* sender=(\S+) priority=\S* content=(.*?)\n?</SYSTEM_MESSAGE>", re.DOTALL
)
_TITLE_PREFIX = "Message from "
_MESSAGE_NS = uuid_mod.uuid5(uuid_mod.NAMESPACE_URL, "https://github.com/rpeck/claude-explorer/antigravity/message")


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _id(value: Any) -> str | None:
    return value if isinstance(value, str) and ID_RE.fullmatch(value) else None


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = orjson.loads(fs_path(path).read_bytes())
    except (OSError, orjson.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _sidecars(folder: Path) -> list[tuple[str, dict[str, Any]]]:
    """(stem, data) of each ``<uuid>.json`` in ``folder``; a missing folder has none."""
    try:
        paths = sorted(long_paths.iterdir(folder))
    except OSError:
        return []
    out = []
    for p in paths:
        stem = p.name.removesuffix(".json")
        if p.name.endswith(".json") and ID_RE.fullmatch(stem) and (data := _read_json(p)) is not None:
            out.append((stem, data))
    return out


def sidecar_dirs(home_dir: Path, conv_id: str) -> tuple[Path, Path]:
    """The archived ``subagents/<id>`` and ``messages/<id>`` folders of a conversation."""
    return home_dir / SUBAGENTS_DIR / conv_id, home_dir / MESSAGES_DIR / conv_id


def sidecar_role(home_dir: Path, conv_id: str, summary: dict[str, Any]) -> str | None:
    """The role of a child from its parent's ``subagents/<parent>/<child>.json`` in the same home
    archive; the parent comes from the child's summary row. Needs no step log of the parent."""
    parent = _id(summary.get("parent_conversation_id"))
    if parent is None or parent == conv_id or not ID_RE.fullmatch(conv_id):
        return None
    desc = (_read_json(home_dir / SUBAGENTS_DIR / parent / f"{conv_id}.json") or {}).get("subagentDescriptor")
    return _str(desc.get("role")) if isinstance(desc, dict) else None


# --- Load time: the evidence on the row, and the messages ------------------------


def conversation_links(conv: dict[str, Any], conv_id: str, home_dir: Path, summary: dict[str, Any]) -> None:
    """Add the subagent evidence and the message links to a loaded conversation (in place)."""
    subagents_dir, messages_dir = sidecar_dirs(home_dir, conv_id)
    _link_messages(conv, conv_id, [m for _, m in _sidecars(messages_dir)])
    spawned: dict[str, dict[str, Any]] = {}
    unlinked: list[dict[str, Any]] = []  # calls whose result names no child
    for m in conv["chat_messages"]:
        for b in m.get("content") or []:
            if b.get("type") != "tool_use" or b.get("name") != SPAWN_TOOL:
                continue
            child = _id(b.get("child_conversation_id"))
            inp = b.get("input") if isinstance(b.get("input"), dict) else {}
            call = {"tool_use_id": b["id"], "message_uuid": m["uuid"],
                    "role": _str(inp.get("Role")), "type": _str(inp.get("TypeName"))}
            if child is None:
                unlinked.append(call)
            elif child != conv_id and child not in spawned:
                spawned[child] = call
    sidecar_children = {}
    for child, record in _sidecars(subagents_dir):
        desc = record.get("subagentDescriptor")
        desc = desc if isinstance(desc, dict) else {}
        if child != conv_id:
            sidecar_children[child] = {"role": _str(desc.get("role")), "type": _str(desc.get("typeName"))}
    # A call whose result names no child gets the sidecar child of the same role,
    # only when that role belongs to exactly one such call and one such child.
    for child, info in sidecar_children.items():
        role = info["role"]
        calls = [c for c in unlinked if role and c["role"] == role]
        twins = [c for c, i in sidecar_children.items() if c not in spawned and i["role"] == role]
        if child not in spawned and len(calls) == 1 and twins == [child]:
            info["tool_use_id"], info["message_uuid"] = calls[0]["tool_use_id"], calls[0]["message_uuid"]
    conv["ag_spawned"] = spawned
    conv["ag_sidecar_children"] = sidecar_children
    parent = _id(summary.get("parent_conversation_id"))
    conv["ag_summary_parent"] = parent if parent != conv_id else None


def peer_key(sender: str, recipient: str, text: str) -> str:
    """The index key of one message: both ends and the text (``ag|`` keeps it apart from other sources)."""
    return f"ag|{sender}|{recipient}|{hashlib.sha256(text.strip().encode()).hexdigest()[:32]}"


def _sender_name(sidecar: dict[str, Any] | None, sender: str) -> str:
    """The sidecar's title without "Message from ", else the sender id."""
    render = (sidecar or {}).get("renderDetails")
    title = _str(render.get("messageTitle")) if isinstance(render, dict) else None
    title = title.removeprefix(_TITLE_PREFIX).strip() if title else None
    return title or sender


def _received(m: dict[str, Any], key: str, body: str, name: str) -> None:
    m.pop("notice_kind", None)
    m.update(text=body, content=[{"type": "text", "text": body}], peer_ref=new_ref("received", name, msg_id=key))


def _when(value: Any) -> datetime | None:
    try:
        when = datetime.fromisoformat(value) if isinstance(value, str) and value else None
    except ValueError:
        return None
    return when if when is None or when.tzinfo else None  # a naive time cannot be ordered with the others


def _link_messages(conv: dict[str, Any], conv_id: str, sidecars: list[dict[str, Any]]) -> None:
    """Received rows, ``peer_ref`` on the send blocks, and the messages that only a sidecar holds."""
    files: dict[str, dict[str, Any]] = {}
    for s in sidecars:
        sender, body = _str(s.get("sender")), _str(s.get("content"))
        if sender and body and s.get("recipient") == conv_id:
            files.setdefault(peer_key(sender, conv_id, body), s)
    seen: set[str] = set()
    sent: set[str] = set()
    heard: set[str] = set()
    messages = conv["chat_messages"]
    for m in messages:
        match = _MESSAGE_RE.search(m.get("text") or "") if m.get("notice_kind") == SYSTEM_MESSAGE_KIND else None
        if match:
            sender, body = match.group(1), match.group(2).strip()
            key = peer_key(sender, conv_id, body)
            seen.add(key)
            side = files.get(key)
            # A notice from the system (sender "system", or hideFromUser) stays a folded row.
            if _id(sender) and sender != conv_id and not (side or {}).get("hideFromUser"):
                _received(m, key, body, _sender_name(side, sender))
                heard.add(sender)
        for b in m.get("content") or []:
            inp = b.get("input") if b.get("type") == "tool_use" and isinstance(b.get("input"), dict) else None
            if inp is None:
                continue
            if b.get("name") == SEND_TOOL:
                to, text = _id(inp.get("Recipient")), _str(inp.get("Message"))
            elif b.get("name") == SPAWN_TOOL:
                to, text = _id(b.get("child_conversation_id")), _str(inp.get("Prompt"))
            else:
                continue
            if to and text and to != conv_id:
                b["peer_ref"] = new_ref("sent", to, msg_id=peer_key(conv_id, to, text))
                if b.get("name") == SEND_TOOL:
                    sent.add(to)

    extra = []
    for key, s in files.items():
        if key in seen:
            continue
        body = s["content"].strip()
        msg_id = _str(s.get("id")) or key
        m = {"uuid": str(uuid_mod.uuid5(_MESSAGE_NS, f"{conv_id}/{msg_id}")), "sender": "assistant",
             "text": body, "content": [{"type": "text", "text": body}], "created_at": _str(s.get("timestamp")) or "",
             "updated_at": _str(s.get("timestamp")) or "", "truncated": False, "parent_message_uuid": None,
             "model": "", "attachments": [], "files": []}
        if s.get("hideFromUser") or not _id(s.get("sender")) or s.get("sender") == conv_id:
            m["notice_kind"] = SYSTEM_MESSAGE_KIND
        else:
            _received(m, key, body, _sender_name(s, s["sender"]))
            heard.add(s["sender"])
        extra.append(m)
    conv["ag_sent_to"], conv["ag_heard_from"] = sorted(sent), sorted(heard)
    if not extra:
        return
    for m in sorted(extra, key=lambda x: x["created_at"]):
        at = _when(m["created_at"])
        # After the last message that is not later; a message with no usable time goes last.
        pos = len(messages)
        if at is not None:
            pos = next((i for i, x in enumerate(messages) if (w := _when(x.get("created_at"))) is not None and w > at),
                       len(messages))
        messages.insert(pos, m)
    for prev, msg in zip([None, *messages], messages, strict=False):
        msg["parent_message_uuid"] = prev["uuid"] if prev else None
    conv["current_leaf_message_uuid"] = messages[-1]["uuid"]


# --- The tree (list rows only) ---------------------------------------------------


def link_parents(rows: dict[str, dict[str, Any]]) -> dict[str, str]:
    """child -> parent, from the rows' evidence.

    The first kind of evidence that names a parent decides: the call's result,
    then the parent's sidecar, then the child's summary row. Two different
    parents in it, a parent that is no row, a self-link, or a link that closes
    a cycle gives no link (the invalid topology of ``cc_subagent_graph``).
    """
    levels: list[dict[str, set[str]]] = [{}, {}, {}]
    for uuid, row in rows.items():
        for child in row.get("ag_spawned") or {}:
            levels[0].setdefault(child, set()).add(uuid)
        for child in row.get("ag_sidecar_children") or {}:
            levels[1].setdefault(child, set()).add(uuid)
        if row.get("ag_summary_parent"):
            levels[2].setdefault(uuid, set()).add(row["ag_summary_parent"])
    parents: dict[str, str] = {}
    for child in rows:
        found = next((level[child] - {child} for level in levels if level.get(child, set()) - {child}), set())
        if len(found) == 1 and (parent := next(iter(found))) in rows:
            parents[child] = parent
    for child in list(parents):
        seen, at = {child}, parents.get(child)
        while at is not None and at not in seen:
            seen.add(at)
            at = parents.get(at)
        if at == child:  # child is on a cycle: every link of the cycle goes
            node = child
            while node in parents:
                node = parents.pop(node)
    return parents


def link_rows(rows: Iterable[dict[str, Any]]) -> None:
    """Set ``parent_uuid``, ``subagent_parent``, ``subagent_kind``, and the descendant counts on each row.

    A linked child that has only the fallback name (``ag_name_fallback``: no summary
    title, no user text) is named by its role: the parent's call, else its sidecar.
    ``load()`` already used the sidecar's role (for search); when the call's Role
    differs, the list follows the call.
    """
    rows = [r for r in rows if isinstance(r.get("uuid"), str)]
    by_uuid = {r["uuid"]: r for r in rows}
    parents = link_parents(by_uuid)
    for row in rows:
        parent = parents.get(row["uuid"])
        row["parent_uuid"] = row["subagent_parent"] = parent
        row["subagent_kind"] = SUBAGENT if parent else None
        if parent and row.get("ag_name_fallback"):
            p = by_uuid[parent]
            role = next((info.get("role") for info in ((p.get("ag_spawned") or {}).get(row["uuid"]),
                                                       (p.get("ag_sidecar_children") or {}).get(row["uuid"]))
                         if info and info.get("role")), None)
            if role:
                row["name"] = role
    add_tree_counts(rows)


# --- The graph -------------------------------------------------------------------


def build_antigravity_graph(adapter: AntigravityAdapter, uuid: str) -> SubagentGraph | None:
    """The graph of the tree that holds ``uuid``, rooted at its root conversation; None if unknown.

    The shape of ``build_codex_graph``: one ``agent`` node per descendant, a
    ``spawned`` edge from its caller, and the call's ``tool_use_id`` when the
    caller's ``invoke_subagent`` result names the child, or when the caller's
    sidecar names the child and exactly one call without a result has its role
    (an exact link). It
    reads only the list rows.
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
    parents = {u: r["subagent_parent"] for u, r in rows.items() if r.get("subagent_parent") in rows}
    root = tree_root(uuid, parents)
    members = sorted((u for u in rows if u != root and tree_root(u, parents) == root),
                     key=lambda u: (str(rows[u].get("created_at") or ""), u))
    nodes, edges = [], []
    for u in members:
        row, caller = rows[u], parents[u]
        info = ((rows[caller].get("ag_spawned") or {}).get(u)
                or (rows[caller].get("ag_sidecar_children") or {}).get(u) or {})
        call = info if info.get("tool_use_id") else None
        node = SubagentNode(
            id=u, kind="agent", source="ANTIGRAVITY", locator=TranscriptLocator(session_uuid=u),
            title=row.get("name"), model=row.get("model") or None, agent_type=info.get("type"),
            description=info.get("role"), started_at=_when(row.get("created_at")),
            last_write_at=_when(row.get("updated_at")),
            caller_kind="session" if caller == root else "agent", caller_id=caller,
        )
        if call:
            node.tool_use_id, node.link_quality = call["tool_use_id"], "exact"
            # No file says when a child ends; a report to its parent shows that it did its task.
            reported = caller in (row.get("ag_sent_to") or ()) or u in (rows[caller].get("ag_heard_from") or ())
            node.invocations = [Invocation(tool_use_id=call["tool_use_id"], kind="spawn",
                                           outcome="completed" if reported else "launched")]
        nodes.append(node)
        edges.append(SubagentEdge(kind="spawned", source=caller, target=u, tool_use_id=node.tool_use_id,
                                  message_uuid=call["message_uuid"] if call else None))
    return SubagentGraph(session_uuid=root, source="ANTIGRAVITY", agents=nodes, edges=edges)
