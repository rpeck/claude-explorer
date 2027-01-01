"""Antigravity transcript steps to Explorer's conversation dict (issue #170, plan A2, A6, A8, 4.1).

A transcript (``transcript_full.jsonl``, else ``transcript.jsonl``) holds one
JSON step per line. ``read_steps`` reads the archive copy and its older
revisions together; ``project_conversation`` builds the same dict shape as
Codex ``project_rollout``, so the store, search, the exports, and MCP need no
new shape.
"""

from __future__ import annotations

import json
import re
import uuid as uuid_mod
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import orjson

from backend.long_paths import fs_path

# Fixed, so a message id never changes between processes or versions.
_NAMESPACE = uuid_mod.uuid5(uuid_mod.NAMESPACE_URL, "https://github.com/rpeck/claude-explorer/antigravity")

KNOWN_STEP_TYPES = frozenset({"USER_INPUT", "PLANNER_RESPONSE", "SYSTEM_MESSAGE", "GENERIC", "CHECKPOINT"})
KNOWN_TOOLS = frozenset({
    "run_command", "write_file", "read_file", "call_mcp_tool", "ask_question", "invoke_subagent", "send_message",
    "manage_subagents",  # agy 1.6 (G9): a plain tool block; its arguments are not recorded
})
_TURN_SOURCES = {"USER_EXPLICIT", "MODEL"}
# The folded notice kind that the viewer, the exports, and MCP already know.
NOTICE_KIND = "system-reminder"
# SYSTEM_MESSAGE and CHECKPOINT steps get their own kinds (#170 G4b).
STEP_NOTICE_KINDS = {"SYSTEM_MESSAGE": "system-message", "CHECKPOINT": "checkpoint"}
NO_RESULT = "No result recorded"
CANCELED_TEXT = "The reply was canceled."

# A raw type, tool, or field name can hold anything; only a plain name reaches a notice.
_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
_USER_REQUEST_RE = re.compile(r"<USER_REQUEST>(.*?)</USER_REQUEST>", re.DOTALL)
_HIDDEN_PARTS_RE = re.compile(r"<(ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>.*?</\1>", re.DOTALL)
_SUBAGENT_CREATED = "Created the following subagent:"


@dataclass(frozen=True)
class StepsRead:
    steps: list[dict[str, Any]]  # sorted by step_index
    damaged_lines: int
    partial_last_line: bool


def message_uuid(conversation_id: str, step_index: int, part: int = 0) -> str:
    """UUID5 of ``<conversation id>/step/<step index>/<part>``. ``part`` numbers the
    messages that one step makes, so an id stays stable when the step changes."""
    return str(uuid_mod.uuid5(_NAMESPACE, f"{conversation_id}/step/{step_index}/{part}"))


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def _read_file(path: Path) -> tuple[dict[int, dict[str, Any]], Counter[bytes], bool]:
    """(steps by index, damaged lines by their bytes, a partial last line). A missing file is empty."""
    steps: dict[int, dict[str, Any]] = {}
    damaged: Counter[bytes] = Counter()
    try:
        with open(fs_path(path), "rb") as stream:
            for line in stream:
                if not line.endswith(b"\n"):
                    return steps, damaged, bool(line.strip())  # Antigravity can still be writing it.
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = orjson.loads(line)
                except orjson.JSONDecodeError:
                    obj = None
                index = obj.get("step_index") if isinstance(obj, dict) else None
                if not isinstance(index, int) or isinstance(index, bool):
                    damaged[line] += 1
                    continue
                steps[index] = obj  # a later line wins (RUNNING becomes DONE)
    except FileNotFoundError:
        pass
    return steps, damaged, False


def read_steps(copy: Path, revisions: Sequence[Path] = ()) -> StepsRead:
    """The union of the steps of ``revisions`` (oldest first) and ``copy``; for a
    step that several files hold, the newest file wins (plan 4.1)."""
    by_index: dict[int, dict[str, Any]] = {}
    damaged: Counter[bytes] = Counter()
    partial = False
    for path in (*revisions, copy):
        steps, file_damaged, file_partial = _read_file(path)
        by_index.update(steps)
        # A revision and the copy share their old lines: count a damaged line once.
        for line, n in file_damaged.items():
            damaged[line] = max(damaged[line], n)
        partial = partial or file_partial
    return StepsRead(
        steps=[by_index[i] for i in sorted(by_index)],
        damaged_lines=sum(damaged.values()),
        partial_last_line=partial,
    )


# ---------------------------------------------------------------------------
# Projection
# ---------------------------------------------------------------------------


def project_conversation(conversation_id: str, read: StepsRead, *, truncated_source: bool = False) -> dict[str, Any]:
    """Build the conversation dict. ``truncated_source``: the copy came from
    ``transcript.jsonl``, so a step with ``truncated_fields`` gets an "incomplete" notice."""
    cid = conversation_id
    messages: list[dict[str, Any]] = []
    warnings: list[str] = []
    reasons: list[str] = []
    if read.damaged_lines:
        n = read.damaged_lines
        text = f"{n} line{'s' if n != 1 else ''} of this transcript could not be read."
        warnings.append(text)
        messages.append(_notice(message_uuid(cid, -1), text, ""))

    # The open reply: its message and its calls' result blocks that no step filled yet (plan A8).
    owner: dict[str, Any] | None = None
    open_results: list[tuple[dict[str, Any], dict[str, Any]]] = []  # (tool_use, tool_result)
    model = ""
    for step in read.steps:
        kind = step.get("type")
        index = step["step_index"]
        at = _str(step.get("created_at"))
        if kind == "USER_INPUT":
            owner, open_results = None, []
            messages.append(_user_message(cid, step, at))
        elif kind == "PLANNER_RESPONSE":
            owner, open_results = _planner_message(cid, step, at, truncated_source, warnings)
            model = _str(step.get("model")) or model
            if owner["content"]:
                messages.append(owner)
        elif kind == "GENERIC":
            result_block = _result_block(step)
            if open_results:
                use, slot = open_results.pop(0)
                slot.clear()
                slot.update(result_block, tool_use_id=use["id"])
                if use["name"] == "invoke_subagent":
                    child = _child_conversation_id(result_block["content"][0]["text"])
                    if child:
                        use["child_conversation_id"] = child  # G5 links it
                assert owner is not None
                owner["updated_at"] = at or owner["updated_at"]
            else:
                # An extra result, or one after no reply: its own result block.
                messages.append(_message(message_uuid(cid, index), "assistant", [result_block], at, ""))
        elif kind in ("SYSTEM_MESSAGE", "CHECKPOINT"):
            text = _str(step.get("content")) or ("Checkpoint" if kind == "CHECKPOINT" else "System message")
            messages.append(_notice(message_uuid(cid, index), text, at, STEP_NOTICE_KINDS[kind]))
        else:
            label = kind if isinstance(kind, str) and _NAME_RE.fullmatch(kind) else "unknown"
            warnings.append(f"unsupported Antigravity step: {label}")
            raw = orjson.dumps(step, option=orjson.OPT_INDENT_2).decode()
            msg = _message(message_uuid(cid, index), "assistant",
                           [_text(f"Unsupported Antigravity step: {label}\n\n{raw}")], at, "")
            msg["raw"] = step
            messages.append(msg)
        fields = step.get("truncated_fields")
        if truncated_source and fields:
            names = [f for f in fields if isinstance(f, str) and _NAME_RE.fullmatch(f)] if isinstance(fields, list) else []
            text = f"Incomplete: transcript.jsonl cut {', '.join(names) or 'a field'} of this step."
            messages.append(_notice(message_uuid(cid, index, 1), text, at))
            if "truncated transcript" not in reasons:
                reasons.append("truncated transcript")

    for prev, msg in zip([None, *messages], messages, strict=False):
        msg["parent_message_uuid"] = prev["uuid"] if prev else None
    stamps = [s for s in (_str(st.get("created_at")) for st in read.steps) if s]
    return {
        "uuid": cid,
        "chat_messages": messages,
        "compact_markers": [],
        "current_leaf_message_uuid": messages[-1]["uuid"] if messages else "",
        "model": model,
        "project_path": "",  # a transcript has no working folder; the summary row has it
        "created_at": stamps[0] if stamps else "",
        "updated_at": stamps[-1] if stamps else "",
        "incomplete": bool(reasons),
        "incomplete_reasons": reasons,
        "warnings": warnings,
        # Plan A6: a step from the user or the model, or of a type that Explorer does not know.
        "has_turn": any(
            st.get("source") in _TURN_SOURCES or st.get("type") not in KNOWN_STEP_TYPES for st in read.steps
        ),
    }


def _user_message(cid: str, step: dict[str, Any], at: str) -> dict[str, Any]:
    content = _str(step.get("content"))
    m = _USER_REQUEST_RE.search(content)
    text = m.group(1).strip() if m else _HIDDEN_PARTS_RE.sub("", content).strip()
    msg = _message(message_uuid(cid, step["step_index"]), "human", [_text(text)], at, "")
    msg["raw"] = step  # <ADDITIONAL_METADATA> and <USER_SETTINGS_CHANGE> stay here
    return msg


def _planner_message(
    cid: str, step: dict[str, Any], at: str, truncated_source: bool, warnings: list[str]
) -> tuple[dict[str, Any], list[tuple[dict[str, Any], dict[str, Any]]]]:
    index = step["step_index"]
    blocks: list[dict[str, Any]] = []
    thinking = _str(step.get("thinking")).strip()
    if thinking:
        blocks.append({"type": "thinking", "thinking": thinking, "text": thinking})
    content = _str(step.get("content"))
    if content:
        blocks.append(_text(content))
    elif step.get("status") == "CANCELED":
        blocks.append(_text(CANCELED_TEXT))
    calls = step.get("tool_calls")
    calls = calls if isinstance(calls, list) else []
    open_results = []
    for k, call in enumerate(c for c in calls if isinstance(c, dict)):
        name = _str(call.get("name")) or "tool"
        use: dict[str, Any] = {"type": "tool_use", "id": f"step-{index}-{k}", "name": name,
                               "input": _args(call.get("args"), truncated_source)}
        if name not in KNOWN_TOOLS:
            label = name if _NAME_RE.fullmatch(name) else "unknown"
            use["unsupported"] = f"Unsupported Antigravity tool: {label}"
            warnings.append(f"unsupported Antigravity tool: {label}")
        result = {"type": "tool_result", "tool_use_id": use["id"], "content": [_text(NO_RESULT)], "is_error": False}
        blocks += [use, result]
        open_results.append((use, result))
    return _message(message_uuid(cid, index), "assistant", blocks, at, _str(step.get("model"))), open_results


def _args(args: Any, truncated_source: bool) -> dict[str, Any]:
    if not isinstance(args, dict):
        return {} if args is None else {"input": args}
    if not truncated_source:
        return args
    # transcript.jsonl writes each argument as JSON text; a cut one stays text.
    out = {}
    for key, value in args.items():
        try:
            out[key] = orjson.loads(value) if isinstance(value, str) else value
        except orjson.JSONDecodeError:
            out[key] = value
    return out


def _result_block(step: dict[str, Any]) -> dict[str, Any]:
    text = _str(step.get("content"))
    error = step.get("error")
    is_error = step.get("status") == "ERROR" and bool(error)
    if is_error and isinstance(error, str) and error not in text:
        text = f"{text}\n{error}" if text else error
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": None, "content": [_text(text)], "is_error": is_error}
    exit_code = step.get("exit_code")
    if isinstance(exit_code, int) and not isinstance(exit_code, bool):
        block["exit_code"] = exit_code
    return block


def _child_conversation_id(text: str) -> str | None:
    """The ``conversationId`` of an ``invoke_subagent`` result, when it is a UUID."""
    at = text.find(_SUBAGENT_CREATED)
    brace = text.find("{", at) if at >= 0 else -1
    if brace < 0:
        return None
    try:
        info, _ = json.JSONDecoder().raw_decode(text, brace)
        return str(uuid_mod.UUID(info["conversationId"]))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def _notice(msg_uuid: str, text: str, at: str, kind: str = NOTICE_KIND) -> dict[str, Any]:
    msg = _message(msg_uuid, "assistant", [_text(text)], at, "")
    msg["notice_kind"] = kind
    return msg


def _str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _text(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def _message(msg_uuid: str, sender: str, blocks: list[dict[str, Any]], at: str, model: str) -> dict[str, Any]:
    """The Codex message shape (``backend/codex/projection.py:_message``)."""
    return {
        "uuid": msg_uuid,
        "sender": sender,
        "text": "\n".join(b["text"] for b in blocks if b["type"] == "text"),
        "content": blocks,
        "created_at": at,
        "updated_at": at,
        "truncated": False,
        "parent_message_uuid": None,
        "model": model,
        "attachments": [],
        "files": [],
    }
