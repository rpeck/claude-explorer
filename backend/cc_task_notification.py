"""Parse a Claude Code ``<task-notification>`` row (issue #46, P1-07).

Claude Code writes a user row when a background agent stops::

    <task-notification>
    <task-id>a47f122549f03fce6</task-id>
    <tool-use-id>toolu_...</tool-use-id>
    <output-file>...</output-file>
    <status>completed</status>
    <summary>Agent "..." finished</summary>
    <result>...</result>
    <usage><subagent_tokens>25938</subagent_tokens><tool_uses>2</tool_uses><duration_ms>1497</duration_ms></usage>
    </task-notification>

``parse_task_notification`` reads the RAW row text, before #76's tag strip in
``cc_message_transforms``, and returns a ``TaskNotification`` only when the
whole row is well formed and ``<task-id>`` is exactly a known agent id of the
session. Anything else gives ``None``, and the row stays a plain notice: no
partial parse. Rules:

- The text, without leading and trailing whitespace, starts with
  ``<task-notification>`` and ends with ``</task-notification>``.
- The body is a run of ``<name>value</name>`` children with only whitespace
  between them. A value ends at the first ``</name>``. Unknown children (for
  example ``<note>``) are skipped; ``<output-file>`` is never kept or used.
- ``<task-id>`` and ``<status>`` are required and non-empty; a child appears
  at most once; ``<usage>`` numbers are ASCII digits.
- Values are kept raw: no entity decoding, no XML parser.

Bounded: input over ``MAX_NOTIFICATION_CHARS`` gives ``None``, and the scan uses only
``str.find`` and slicing, so it is linear in the input. It never raises.
"""

from __future__ import annotations

from collections.abc import Collection

from .models import InvocationUsage, TaskNotification

#: Rows longer than this are not parsed (they stay plain notices).
MAX_NOTIFICATION_CHARS = 1_048_576

_OPEN = "<task-notification>"
_CLOSE = "</task-notification>"
_MAX_TAG_NAME = 64
# int() refuses more than 4300 digits; no real count needs more than 18.
_MAX_DIGITS = 18
_USAGE_FIELDS = {"subagent_tokens": "total_tokens", "tool_uses": "tool_uses", "duration_ms": "duration_ms"}


def _children(body: str) -> dict[str, str] | None:
    """The ``<name>value</name>`` children of ``body``, or None if malformed or repeated."""
    out: dict[str, str] = {}
    pos, n = 0, len(body)
    while True:
        while pos < n and body[pos].isspace():
            pos += 1
        if pos == n:
            return out
        if body[pos] != "<":
            return None
        end = body.find(">", pos + 1, pos + 2 + _MAX_TAG_NAME)
        if end == -1:
            return None
        name = body[pos + 1 : end]
        if not name or not (name[0].isascii() and name[0].isalpha()):
            return None
        if not all(c.isascii() and (c.isalnum() or c in "_-") for c in name):
            return None
        close = f"</{name}>"
        stop = body.find(close, end + 1)
        if stop == -1 or name in out:
            return None
        out[name] = body[end + 1 : stop]
        pos = stop + len(close)


def _usage(text: str) -> InvocationUsage | None | bool:
    """The ``<usage>`` numbers; None when it names none; False when malformed."""
    kids = _children(text)
    if kids is None:
        return False
    values: dict[str, int] = {}
    for tag, field in _USAGE_FIELDS.items():
        raw = kids.get(tag)
        if raw is None:
            continue
        if not (0 < len(raw) <= _MAX_DIGITS and raw.isascii() and raw.isdigit()):
            return False
        values[field] = int(raw)
    if not values:
        return None
    return InvocationUsage(**values, source="task_notification")


def parse_task_notification(raw_text: object, known_agent_ids: Collection[str]) -> TaskNotification | None:
    """The ``TaskNotification`` of a raw row whose ``<task-id>`` is in ``known_agent_ids``, else None."""
    if not isinstance(raw_text, str) or len(raw_text) > MAX_NOTIFICATION_CHARS:
        return None
    text = raw_text.strip()
    if not (text.startswith(_OPEN) and text.endswith(_CLOSE)) or len(text) < len(_OPEN) + len(_CLOSE):
        return None
    body = text[len(_OPEN) : len(text) - len(_CLOSE)]
    if _OPEN in body:  # a nested notification is malformed: which agent does it name?
        return None
    kids = _children(body)
    if kids is None:
        return None
    task_id = kids.get("task-id")
    status = kids.get("status")
    if not task_id or not status:
        return None
    if task_id not in known_agent_ids:  # exact match only
        return None
    usage = _usage(kids["usage"]) if "usage" in kids else None
    if usage is False:
        return None
    return TaskNotification(
        task_id=task_id,
        tool_use_id=kids.get("tool-use-id"),
        status=status,
        summary=kids.get("summary"),
        result=kids.get("result"),
        usage=usage,
    )
