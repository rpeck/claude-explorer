"""One page of the tool calls of an agent or a thread: the steps (issue #46, P1-11).

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-11 and §5
CX7; the old plan (``ff1a9422``) §4.7 and decision R2 (a page of short
lines, never a full transcript). Shapes: ``Step`` and ``StepsPage`` in
``PLANS/contracts/46-phase1/models.md`` §4.12 to §4.14.

* **Claude Code** (:func:`cc_steps`): the raw rows of the agent transcript, or
  of the session for its own calls. A ghost has no transcript: its steps come
  from its verified legacy progress records
  (:func:`backend.cc_subagent_graph.ghost_progress`), else the page is empty
  with the ``ghost_agent`` diagnostic ("Steps unavailable").
* **Cowork** (:func:`cowork_steps`): the same reader on the agent's rows, the
  inline ``audit.jsonl`` rows first, else its inner transcript (the order of
  ``cowork_subagents.read_cowork_agent``).
* **Codex** (:func:`codex_steps`): the projected tool blocks of the thread.
  ``parallel_group`` is always None, and ``is_error`` is None unless a status
  in the block says otherwise.

The active branch is the whole file, as in the transcript route: these
sources are chronological (``store._is_chronological``).

**Paging.** Steps keep transcript order (``position`` 0, 1, ...). A batch is
a run of consecutive steps with the same non-null ``parallel_group``. A page
holds whole batches, up to ``limit`` items; a batch larger than ``limit`` is
one summary item (its first call, with ``batch_size``), and ``batch=<its
parallel_group>`` pages through its calls. A cursor is ``after:<position>``
or ``before:<position>`` at a batch boundary; ``from_end`` gives the last
page first. Aggregates and token totals always cover the whole transcript.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from .cc_subagent_graph import GHOST_DETAIL, _build, _rows, ghost_progress
from .cc_subagents import discover_agents, is_valid_agent_id
from .models import (
    Step,
    StepAggregates,
    StepsCoverage,
    StepsPage,
    SubagentDiagnostic,
    TokenTotals,
    TranscriptLocator,
)
from .parsing import _parse_iso_opt

DEFAULT_LIMIT = 50
MAX_LIMIT = 200
_CURSOR_RE = re.compile(r"(after|before):(\d{1,9})")
_TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
#: Input keys that name what a call works on, in order (the "short input").
_SUMMARY_KEYS = ("command", "file_path", "notebook_path", "url", "query", "pattern", "path",
                 "description", "prompt", "cmd", "code")
_SUMMARY_MAX = 120
#: User rows that the harness wrote, not the user: they start no turn.
_NOT_PROMPTS = ("<task-notification>", "<local-command-caveat>", "<local-command-stdout>", "<system-reminder>")


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _when(value: Any) -> datetime | None:
    return _parse_iso_opt(value) if isinstance(value, str) else None


def _elapsed(start: datetime | None, end: datetime | None) -> int | None:
    return round((end - start).total_seconds() * 1000) if start and end else None


def _summary(inp: Any) -> str | None:
    if not isinstance(inp, dict):
        return None
    for key in _SUMMARY_KEYS:
        value = inp.get(key)
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            value = " ".join(value)
        if isinstance(value, str) and value.strip():
            text = " ".join(value.split())
            return text if len(text) <= _SUMMARY_MAX else text[:_SUMMARY_MAX - 1] + "…"
    changes = inp.get("changes")  # a Codex apply_patch: the first file
    return _summary({"path": next(iter(changes))}) if isinstance(changes, dict) and changes else None


def _content(row: dict[str, Any]) -> Any:
    message = row.get("message")
    return message.get("content") if isinstance(message, dict) else None


def _is_prompt(row: dict[str, Any]) -> bool:
    """A real user prompt: not a tool result, a notification, or a harness row."""
    if row.get("type") != "user" or row.get("isMeta") or row.get("isCompactSummary"):
        return False
    content = _content(row)
    if isinstance(content, str):
        text = content
    elif isinstance(content, list) and content:
        if any(not isinstance(b, dict) or b.get("type") == "tool_result" for b in content):
            return False
        text = "".join(b.get("text") or "" for b in content if b.get("type") == "text")
    else:
        return False
    return not text.lstrip().startswith(_NOT_PROMPTS)


def _tokens(rows: list[dict[str, Any]]) -> tuple[TokenTotals, StepsCoverage]:
    """The token formula of models.md §4.13: the last valid usage per ``message.id``."""
    groups: dict[Any, dict[str, Any] | None] = {}
    for i, row in enumerate(rows):
        message = row.get("message")
        if row.get("type") != "assistant" or not isinstance(message, dict):
            continue
        mid = message.get("id")
        key = ("id", mid) if isinstance(mid, str) and mid else ("row", i)  # never grouped under a null id
        usage = message.get("usage")
        valid = isinstance(usage, dict) and any(_int(usage.get(k)) is not None for k in _TOKEN_KEYS)
        if valid:
            groups[key] = usage
        else:
            groups.setdefault(key, None)
    used = [u for u in groups.values() if u is not None]
    parts: dict[str, int | None] = {}
    for k in _TOKEN_KEYS:
        values = [v for v in (_int(u.get(k)) for u in used) if v is not None]
        parts[k] = sum(values) if values else None
    known = [v for v in parts.values() if v is not None]
    totals = TokenTotals(**parts, total_tokens=sum(known) if known else None)
    return totals, StepsCoverage(records=len(groups), records_with_usage=len(used))


def _cc_rows_steps(
    rows: list[dict[str, Any]], base: TranscriptLocator, targets: dict[str, str]
) -> list[Step]:
    """The steps of Claude Code shaped rows. A row may carry its own ``_locator``."""
    results: dict[str, tuple[bool | None, Any]] = {}
    for row in rows:
        content = _content(row)
        if row.get("type") != "user" or not isinstance(content, list):
            continue
        for b in content:
            tid = b.get("tool_use_id") if isinstance(b, dict) and b.get("type") == "tool_result" else None
            if isinstance(tid, str) and tid:
                flag = b.get("is_error")
                results.setdefault(tid, (flag if isinstance(flag, bool) else None, _when(row.get("timestamp") or row.get("_audit_timestamp"))))

    steps: list[Step] = []
    seen: set[str] = set()
    first_uuid: dict[str, Any] = {}  # message.id -> the uuid of its first row (the merged message)
    turn = 0
    for row in rows:
        if row.get("type") == "user":
            turn += _is_prompt(row)
            continue
        content, message = _content(row), row.get("message")
        if row.get("type") != "assistant" or not isinstance(content, list) or not isinstance(message, dict):
            continue
        mid = message["id"] if isinstance(message.get("id"), str) and message["id"] else None
        if mid:
            first_uuid.setdefault(mid, row.get("uuid"))
        for b in content:
            tid = b.get("id") if isinstance(b, dict) and b.get("type") == "tool_use" else None
            if not isinstance(tid, str) or not tid or tid in seen:
                continue
            seen.add(tid)
            started = _when(row.get("timestamp") or row.get("_audit_timestamp"))
            is_error, ended = results.get(tid, (None, None))
            message_uuid = first_uuid.get(mid) if mid else row.get("uuid")
            steps.append(Step(
                locator=row.get("_locator") or base.model_copy(update={"message_uuid": message_uuid}),
                tool_use_id=tid, position=len(steps),
                prompt_id=row["promptId"] if isinstance(row.get("promptId"), str) else None,
                name=str(b.get("name") or ""), input_summary=_summary(b.get("input")),
                target=targets.get(tid), parallel_group=mid,
                result_state="present" if tid in results else "missing", is_error=is_error,
                started_at=started, ended_at=ended, elapsed_ms=_elapsed(started, ended),
                turn_index=turn or None,
            ))
    return steps


def _units(steps: list[Step], *, grouped: bool) -> list[tuple[int, int]]:
    """``(start, end)`` of each batch: consecutive steps with the same non-null ``parallel_group``."""
    out: list[list[int]] = []
    for i, s in enumerate(steps):
        if grouped and out and s.parallel_group is not None and steps[i - 1].parallel_group == s.parallel_group:
            out[-1][1] = i + 1
        else:
            out.append([i, i + 1])
    return [(a, b) for a, b in out]


def _page(
    steps: list[Step], cursor: str | None, limit: int, from_end: bool, *, grouped: bool = True
) -> tuple[list[Step], str | None, str | None]:
    n = len(steps)
    units = _units(steps, grouped=grouped)
    if cursor is None:
        direction, pos = ("before", n) if from_end else ("after", 0)
    else:
        m = _CURSOR_RE.fullmatch(cursor)
        if m is None:
            raise ValueError(f"bad steps cursor: {cursor!r}")
        direction, pos = m.group(1), min(int(m.group(2)), n)
    # The batch boundary at or before ``pos``: a cursor never splits a batch.
    b = next((i for i, (start, end) in enumerate(units) if pos < end), len(units))

    def size(u: tuple[int, int]) -> int:
        return 1 if u[1] - u[0] > limit else u[1] - u[0]

    lo = hi = b
    used = 0
    if direction == "after":
        while hi < len(units) and (hi == lo or used + size(units[hi]) <= limit):
            used += size(units[hi])
            hi += 1
    else:
        while lo > 0 and (lo == hi or used + size(units[lo - 1]) <= limit):
            used += size(units[lo - 1])
            lo -= 1
    items: list[Step] = []
    for start, end in units[lo:hi]:
        if end - start > limit:
            items.append(steps[start].model_copy(update={"batch_size": end - start}))
        else:
            items.extend(steps[start:end])
    start = units[lo][0] if lo < len(units) else n
    end = units[hi - 1][1] if hi > lo else start
    return items, (f"before:{start}" if start > 0 else None), (f"after:{end}" if end < n else None)


def _steps_page(
    steps: list[Step], tokens: tuple[TokenTotals, StepsCoverage], diags: list[SubagentDiagnostic],
    cursor: str | None, limit: int, from_end: bool, batch: str | None,
) -> StepsPage:
    limit = max(1, min(int(limit), MAX_LIMIT))
    if batch is None:
        items, before, after = _page(steps, cursor, limit, from_end)
    else:  # the detail of one oversized batch, paged by count
        items, before, after = _page([s for s in steps if s.parallel_group == batch], cursor, limit, from_end,
                                     grouped=False)
    calls: dict[str, int] = {}
    for s in steps:
        calls[s.name] = calls.get(s.name, 0) + 1
    totals, coverage = tokens
    return StepsPage(
        items=items, cursor_before=before, cursor_after=after, total_count=len(steps),
        aggregates=StepAggregates(calls_by_tool=calls, error_count=sum(s.is_error is True for s in steps),
                                  tokens=totals),
        coverage=coverage, diagnostics=diags,
    )


def _ghost_diag(agent_id: str) -> SubagentDiagnostic:
    return SubagentDiagnostic(code="ghost_agent", detail=GHOST_DETAIL, node_id=agent_id)


def _rows_page(
    rows: list[dict[str, Any]], base: TranscriptLocator, targets: dict[str, str],
    diags: list[SubagentDiagnostic], cursor: str | None, limit: int, from_end: bool, batch: str | None,
) -> StepsPage:
    return _steps_page(_cc_rows_steps(rows, base, targets), _tokens(rows), diags, cursor, limit, from_end, batch)


def cc_steps(
    session_file: Path, agent_id: str | None = None, *, cursor: str | None = None,
    limit: int = DEFAULT_LIMIT, from_end: bool = True, batch: str | None = None, copies: Sequence[Path] = (),
) -> StepsPage | None:
    """One page of the calls of ``agent_id`` (None = the session's own calls) of ``<project>/<uuid>.jsonl``.

    ``copies``: the session's archive copies, for the agents that this one lost.

    None for an id that is neither a discovered agent (internal runs too)
    nor a ghost of the graph. Raises ValueError on a bad cursor.
    """
    root = session_file.stem
    # shortcut: reads the session twice (the graph, then the rows); P1-13 caches the page by locator.
    if agent_id is None:
        built = _build(session_file, copies=copies)
        path: Path | None = session_file
    else:
        if not is_valid_agent_id(agent_id):
            return None
        agent = next((a for a in discover_agents(session_file, *copies, include_internal=True)
                      if a.agent_id == agent_id), None)
        built = _build(session_file, agent_id, copies)
        path = agent.path if agent is not None else None
        if path is None and not any(n.id == agent_id and n.kind == "ghost" for n in built.graph.agents):
            return None
    graph = built.graph
    # Only a verified link names a target (exact, or a unique prompt match in the caller).
    targets = {n.tool_use_id: n.id for n in graph.agents
               if n.tool_use_id and n.link_quality in ("exact", "prompt_match")}
    targets.update({w.tool_use_id: w.run_id for w in graph.workflows if w.tool_use_id})
    base = TranscriptLocator(session_uuid=root, agent_id=agent_id)
    diags: list[SubagentDiagnostic] = []
    if path is None:  # a ghost: its progress records, with their parent locators (C2)
        assert agent_id is not None
        rows = [{"type": p["message"].get("type"), "uuid": p["message"].get("uuid"),
                 "timestamp": p["message"].get("timestamp"), "message": p["message"].get("message"),
                 "_locator": p["locator"]}
                for p in ghost_progress(session_file, agent_id, built)]
        diags.append(_ghost_diag(agent_id))
    else:
        rows = list(_rows(path, diags, path.name))
    return _rows_page(rows, base, targets, diags, cursor, limit, from_end, batch)


def cowork_steps(
    session_dir: Path, agent_id: str | None = None, *, cursor: str | None = None,
    limit: int = DEFAULT_LIMIT, from_end: bool = True, batch: str | None = None, copies: Sequence[Path] = (),
) -> StepsPage | None:
    """One page of the calls of a Cowork agent (None = the main agent's own calls) of ``local_<id>/``.

    None for an unknown agent id. Raises ValueError on a bad cursor.
    """
    from . import cowork_reader
    from .cowork_subagents import discover_cowork_subagents, split_subagent_rows

    uuid = cowork_reader.session_uuid(session_dir, cowork_reader.read_session_sidecar(session_dir))
    found = discover_cowork_subagents(session_dir, *copies)
    targets = {a.tool_use_id: a.agent_id for a in found.agents if a.tool_use_id and not a.is_internal}
    diags: list[SubagentDiagnostic] = []
    if agent_id is None:
        rows = split_subagent_rows(found.entries)[0]
    else:
        agent = next((a for a in found.agents if a.agent_id == agent_id), None)
        if agent is None:
            return None
        if agent.rows:
            rows = list(agent.rows)
        elif agent.inner is not None:
            rows = list(_rows(agent.inner.path, diags, agent.inner.path.name))
        else:
            rows = []
            diags.append(_ghost_diag(agent_id))
    return _rows_page(rows, TranscriptLocator(session_uuid=uuid, agent_id=agent_id), targets, diags,
                      cursor, limit, from_end, batch)


def _codex_error(result: dict[str, Any] | None, block: dict[str, Any]) -> bool | None:
    """True or False only when a status says so; else None ("no error reported")."""
    if block.get("type") == "code_run":
        status = (block.get("code_run") or {}).get("status")
        return True if status == "failed" else False if status == "completed" else None
    if result is None:
        return None
    if isinstance(result.get("is_error"), bool):
        return result["is_error"]
    content = result.get("content")
    text = "\n".join(c.get("text") or "" for c in content if isinstance(c, dict)) if isinstance(content, list) else ""
    # The projection appends these markers: the item status when it failed or was declined
    # (_file_change), and a nonzero exit code (_command).
    return True if re.search(r"\[(status: (failed|declined)|exit code -?[1-9]\d*)\]\s*\Z", text) else None


def _codex_steps(messages: Iterable[dict[str, Any]], session_uuid: str) -> list[Step]:
    messages = [m for m in messages if isinstance(m, dict)]
    results: dict[str, tuple[dict[str, Any], Any]] = {}
    for m in messages:
        for b in m.get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_result" and isinstance(b.get("tool_use_id"), str):
                results.setdefault(b["tool_use_id"], (b, _when(m.get("updated_at") or m.get("created_at"))))
    steps: list[Step] = []
    seen: set[str] = set()
    turn = 0
    for m in messages:
        if m.get("sender") == "human":
            turn += 1
            continue
        for b in m.get("content") or []:
            tid = b.get("id") if isinstance(b, dict) and b.get("type") in ("tool_use", "code_run") else None
            if not isinstance(tid, str) or not tid or tid in seen:
                continue
            seen.add(tid)
            inp = b.get("input") if b.get("type") == "tool_use" else b.get("code_run")
            receivers = inp.get("receiver_thread_ids") if isinstance(inp, dict) else None
            target = receivers[0] if b.get("name") == "spawn_agent" and isinstance(receivers, list) \
                and len(receivers) == 1 and isinstance(receivers[0], str) else None
            if b.get("name") == "invoke_subagent" and isinstance(b.get("child_conversation_id"), str):
                target = b["child_conversation_id"]  # Antigravity (#170 G5)
            result, ended = results.get(tid, (None, None))
            started = _when(m.get("created_at"))
            done = b.get("type") == "code_run" and (inp or {}).get("status") not in (None, "unknown", "running")
            if done:  # a Code Mode cell holds its own result; its message ends with it
                ended = _when(m.get("updated_at"))
            steps.append(Step(
                locator=TranscriptLocator(session_uuid=session_uuid, message_uuid=m.get("uuid")),
                tool_use_id=tid, position=len(steps), name=str(b.get("name") or ""),
                input_summary=_summary(inp), target=target, parallel_group=None,
                result_state="present" if result is not None or done else "missing",
                is_error=_codex_error(result, b), started_at=started, ended_at=ended,
                elapsed_ms=_elapsed(started, ended), turn_index=turn or None,
            ))
    return steps


def codex_steps(
    conv: dict[str, Any], *, cursor: str | None = None, limit: int = DEFAULT_LIMIT,
    from_end: bool = True, batch: str | None = None,
) -> StepsPage:
    """One page of the calls of a Codex thread, from its projected conversation (``adapter.load``).

    The projection keeps no token usage, so the totals stay unknown (null)
    and the coverage counts the assistant messages, none with usage.
    """
    messages = conv.get("chat_messages") or []
    steps = _codex_steps(messages, str(conv.get("uuid") or ""))
    records = sum(1 for m in messages if isinstance(m, dict) and m.get("sender") == "assistant")
    return _steps_page(steps, (TokenTotals(), StepsCoverage(records=records)), [], cursor, limit, from_end, batch)
