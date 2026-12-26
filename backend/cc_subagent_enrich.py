"""Enrich a detail with subagent links and task notifications (issue #46, P1-12).

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-12; old plan
(``ff1a9422``) §4.6 and Step 1.3; the shapes: ``PLANS/contracts/46-phase1/models.md``
§3.1, §3.2, §4.5.

* ``subagent_ref`` on each ``Agent``, ``Task``, and ``Workflow`` block, on a
  ``SendMessage`` block to an agent of this session (a cross-session send keeps
  only its ``peer_ref``), and on a Codex ``spawn_agent`` block. The target is
  set only for a verified link (exact, or a unique prompt match); a call
  without one keeps its invocation facts.
* ``task_notification`` on a notice row whose raw text (read before #76's tag
  strip, by the graph build) names a known agent.

The facts come from the session's graph build, as ``{"refs": {tool_use_id:
SubagentRef JSON}, "notes": {message uuid: TaskNotification JSON}}``.
:func:`apply` copies only what it changes: the detail dict that the store's
dict cache shares stays as it was.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .cc_subagent_graph import AGENT_TOOLS, _build, _Call, _str, invocation
from .cc_subagent_graph import content_text as _text
from .cc_subagents import _fingerprint, _stamp, evidence_revision
from .cc_task_notification import parse_task_notification
from .models import Invocation, SubagentRef

if TYPE_CHECKING:
    from .models import SubagentGraph

Facts = dict[str, Any]
_VERIFIED = ("exact", "prompt_match")


def _dump(ref: SubagentRef) -> dict[str, Any]:
    return ref.model_dump(mode="json")


def cc_facts(session_file: Path, agent_id: str | None = None, copies: Sequence[Path] = ()) -> Facts:
    """The facts of the session's own transcript, or of the agent ``agent_id``'s."""
    built = _build(session_file, agent_id, copies)
    t = built.loaded.get(agent_id or session_file.stem)
    if t is None:  # an internal run or a ghost: no transcript of its own was read
        return {"refs": {}, "notes": {}}
    nodes = {n.id: n for n in built.graph.agents}
    target = {c.tool_use_id: i for i, c in built.links.items()}  # verified links only (exact, prompt match)
    runs = {w.tool_use_id: w.run_id for w in built.graph.workflows if w.tool_use_id}
    known = {i for i, n in nodes.items() if n.kind != "internal"}

    notes = {uuid: note for uuid, text in t.notes
             if isinstance(uuid, str) and (note := parse_task_notification(text, known)) is not None}
    by_call = {n.tool_use_id: n for n in notes.values() if n.tool_use_id}  # the newest, as the graph's

    def ref(c: _Call, agent: str | None, inv: Invocation, **kw: Any) -> dict[str, Any]:
        n = nodes.get(agent) if agent else None
        tur = built.results.get(c.tool_use_id, (None, False))[0]
        tur = tur if isinstance(tur, dict) else {}
        # The final report: the notification's, else the result's unless the call only launched.
        note = by_call.get(c.tool_use_id)
        report = (note.result if note else None) or (None if inv.outcome == "launched" else _text(tur.get("content")))
        return _dump(SubagentRef(
            agent_type=_str(c.input.get("subagent_type")) or _str(tur.get("agentType")) or (n.agent_type if n else None),
            description=_str(c.input.get("description")),
            invocation=inv, agent_id=agent,
            is_fork=True if agent in built.files and built.files[agent].is_fork else None,
            transcript_state="missing" if n is not None and n.kind == "ghost" else None,
            result=report, **kw,
        ))

    def own(agent: str | None, tool_use_id: str) -> Invocation | None:
        n = nodes.get(agent) if agent else None
        return next((v for v in (n.invocations if n else ()) if v.tool_use_id == tool_use_id), None)

    refs: dict[str, dict[str, Any]] = {}
    for c in t.calls:
        result, note = built.results.get(c.tool_use_id), by_call.get(c.tool_use_id)
        if c.name in AGENT_TOOLS:
            agent = target.get(c.tool_use_id)
            refs[c.tool_use_id] = ref(c, agent, own(agent, c.tool_use_id) or invocation(c, result, note))
        elif c.name == "Workflow":
            refs[c.tool_use_id] = ref(c, None, invocation(c, result, note), run_id=runs.get(c.tool_use_id))
        elif c.name == "SendMessage" and c.input.get("to") in known:
            to = c.input["to"]
            refs[c.tool_use_id] = ref(c, to, own(to, c.tool_use_id) or invocation(c, result, note, "message"))
    return {"refs": refs, "notes": {u: n.model_dump(mode="json") for u, n in notes.items()}}


def graph_facts(graph: SubagentGraph | None, *, codex: bool = False, caller: str | None = None) -> Facts:
    """The refs of a Codex, Antigravity, or Cowork graph: each linked node's call gets its target.

    ``codex``: a node is a conversation (Codex, Antigravity). ``caller``: only
    the calls of that conversation (Antigravity call ids repeat across them).

    shortcut: a Codex ``spawn_agent`` call whose child thread is not found gets no
    ref (Cowork has a node for every call); add one if such calls matter.
    """
    refs: dict[str, dict[str, Any]] = {}
    for n in graph.agents if graph is not None else ():
        if not n.tool_use_id or n.link_quality not in _VERIFIED or n.tool_use_id in refs:
            continue
        if caller is not None and n.caller_id != caller:
            continue
        refs[n.tool_use_id] = _dump(SubagentRef(
            agent_type=n.agent_type, description=n.description,
            invocation=next((v for v in n.invocations if v.tool_use_id == n.tool_use_id), None),
            **({"conversation_uuid": n.id} if codex else {"agent_id": n.id}),
            transcript_state="missing" if n.kind == "ghost" else None,
        ))
    # A Cowork call's paired tool result in the detail is the agent's report; a Codex one lists states.
    return {"refs": refs, "notes": {}, "paired_result": not codex}


def cowork_revision(session_dir: Path, *copies: Path) -> str:
    """The audit file and the evidence of every inner session, in every copy."""
    from .cowork_subagents import inner_sessions

    audit = session_dir / "audit.jsonl"
    return _stamp([("audit.jsonl", _fingerprint(audit))]) + "".join(
        evidence_revision(*files) for files in inner_sessions(session_dir, *copies))


def apply(detail: dict[str, Any], facts: Facts) -> dict[str, Any]:
    """A copy of ``detail`` with the facts; ``detail`` and its parts are not changed.

    A tool block gets ``subagent_ref`` only when its name is an agent tool
    (``Agent``, ``Task``, ``Workflow``, ``SendMessage``, ``spawn_agent``); a
    block with a ``peer_ref`` keeps only that. With ``paired_result`` (Cowork),
    a ref gets the text of the paired tool result in the detail as its
    ``result``, unless the call only launched.
    """
    refs, notes = facts.get("refs") or {}, facts.get("notes") or {}
    if not refs and not notes:
        return detail
    paired: dict[str, Any] = {}
    for m in detail.get("messages") or [] if facts.get("paired_result") else ():
        for b in m.get("content") or []:
            if b.get("type") == "tool_result" and b.get("tool_use_id") in refs:
                paired.setdefault(b["tool_use_id"], b.get("content"))
    out, changed = [], False
    for m in detail.get("messages") or []:
        new = m
        note = notes.get(m.get("uuid"))
        if note is not None and m.get("notice_kind") == "task-notification":
            new = {**m, "task_notification": note}
        blocks = m.get("content") or []
        if any(_wants_ref(b, refs) for b in blocks):
            new = {**new, "content": [
                {**b, "subagent_ref": _with_result(refs[b["id"]], paired.get(b["id"]))} if _wants_ref(b, refs) else b
                for b in blocks]}
        changed |= new is not m
        out.append(new)
    return {**detail, "messages": out} if changed else detail


_REF_TOOLS = frozenset({*AGENT_TOOLS, "Workflow", "SendMessage", "spawn_agent", "invoke_subagent"})
#: An Antigravity spawn is also a message to the child (#170 G5): it keeps both refs.
_BOTH_REFS = frozenset({"invoke_subagent"})


def _wants_ref(block: dict[str, Any], refs: dict[str, Any]) -> bool:
    return (block.get("type") == "tool_use" and block.get("name") in _REF_TOOLS and block.get("id") in refs
            and (not block.get("peer_ref") or block.get("name") in _BOTH_REFS))


def _with_result(ref: dict[str, Any], content: Any) -> dict[str, Any]:
    inv = ref.get("invocation") or {}
    if "result" in ref or content is None or inv.get("outcome") == "launched":
        return ref
    text = _text([c if isinstance(c, dict) else {"type": "text", "text": c} for c in content]
                 if isinstance(content, list) else content)
    return {**ref, "result": text} if text else ref
