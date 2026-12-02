"""Issue #46 Phase 1, P1-07: the task-notification parser (E3 parser part, E4).

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-07 and the
§2 E3/S4 row: ``Message.task_notification`` is parsed from the RAW row text,
before #76 strips the tags, and #76's notice ``content`` stays as it is today.
Field names: ``PLANS/contracts/46-phase1/models.md`` §4.3 ``TaskNotification``.

The API these tests pin for ``backend/cc_task_notification.py``:

- ``parse_task_notification(text, known_agent_ids) -> TaskNotification | None``:
  ``None`` for anything that is not one whole, well-formed notification for a
  known agent (no partial parse), and it never raises.
- ``MAX_NOTIFICATION_CHARS``: the size cap. A longer text gives ``None``.

The module is imported inside each test, so each test fails on its own while
the module is missing. All data is synthetic.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from backend.claude_code_reader import read_claude_code_conversation
from backend.models import InvocationUsage, TaskNotification
from backend.tests.fixtures import subagents_gen as gen

XFAIL = pytest.mark.xfail(strict=True, reason="46 P1-07")

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SESSION_015 = FIXTURES / "subagents" / "projects" / "-home-fixture-subagents" / "46000000-0000-4000-8000-000000000015.jsonl"
CM_SAMPLE = FIXTURES / "claude" / "projects" / "-home-fixture-cm-sample" / "2339aab4-744c-4556-95b8-5ee5552c1b85.jsonl"

AGENT = "a46000f000000000a"
GHOST = "a46000f00000000ff"  # known from a toolUseResult.agentId, no transcript (C1)
TOOL = "toolu_01FX460015000010"
USAGE = InvocationUsage(total_tokens=1500, tool_uses=2, duration_ms=4200, source="task_notification")

#: #76's notice text for the session-015 notification row, as today.
CONTENT_015 = (
    "a46000f000000000a\n"
    "toolu_01FX460015000010\n"
    "/tmp/claude/-home-fixture-subagents/46000000-0000-4000-8000-000000000015/tasks/a46000f000000000a.output\n"
    "completed\n"
    'Agent "Agent background" finished\n'
    "Check 10 done.\n"
    "150024200"
)

#: E4 time budget for one parse of an input up to ``_BIG`` characters.
BUDGET_S = 0.5
_BIG = 1_000_000


def _parse(text: str, known: Any) -> TaskNotification | None:
    from backend.cc_task_notification import parse_task_notification

    return parse_task_notification(text, known)


def _cap() -> int:
    from backend.cc_task_notification import MAX_NOTIFICATION_CHARS

    return MAX_NOTIFICATION_CHARS


def _raw_notification(path: Path) -> str:
    """The raw ``message.content`` of the one task-notification row in a fixture session."""
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    texts = [
        r["message"]["content"]
        for r in rows
        if r.get("type") == "user"
        and isinstance(r.get("message", {}).get("content"), str)
        and r["message"]["content"].startswith("<task-notification>")
    ]
    assert len(texts) == 1, path
    return texts[0]


def _note(agent: str = AGENT, *, result: str = "Check 10 done.") -> str:
    return gen.notification(agent, TOOL, "Agent background", result, "46000000-0000-4000-8000-000000000015")


def _bare(*lines: str) -> str:
    return "<task-notification>\n" + "\n".join(lines) + "\n</task-notification>"


# --- E3: #76's content stays (passes today, and must keep passing) ----------


def test_76_notice_content_of_the_raw_row_stays_as_today() -> None:
    conv = read_claude_code_conversation(SESSION_015)
    assert conv is not None
    notices = [m for m in conv["chat_messages"] if m.get("notice_kind") == "task-notification"]
    assert len(notices) == 1
    assert notices[0]["text"] == CONTENT_015
    assert notices[0]["content"] == [{"type": "text", "text": CONTENT_015}]


# --- E3: the parser part ----------------------------------------------------


@XFAIL
@pytest.mark.parametrize("known_id", [AGENT, GHOST], ids=["with_transcript", "ghost"])
def test_well_formed_notification_for_a_known_agent_gives_every_field(known_id: str) -> None:
    raw = _raw_notification(SESSION_015) if known_id == AGENT else _note(GHOST)
    got = _parse(raw, {known_id, "a0000000000000001"})
    assert got == TaskNotification(
        task_id=known_id,
        tool_use_id=TOOL,
        status="completed",
        summary='Agent "Agent background" finished',
        result="Check 10 done.",
        usage=USAGE,
    )


@XFAIL
def test_multiline_result_and_note_tag_parse_from_the_raw_row() -> None:
    raw = _raw_notification(CM_SAMPLE)
    got = _parse(raw, frozenset({"a47f122549f03fce6"}))
    assert got is not None
    assert got.model_dump(mode="json") == {
        "task_id": "a47f122549f03fce6",
        "tool_use_id": "toolu_cc_cd56a009ecdf40e2ba726ec194ba437f",
        "status": "completed",
        "summary": 'Agent "List src directory" finished',
        "result": "The `ls src` run (one REPL call) returned two files:\n\n```\napp.py\nutil.py\n```",
        "usage": {"total_tokens": 25938, "tool_uses": 2, "duration_ms": 1497, "source": "task_notification"},
    }
    # The <output-file> path is not kept.
    assert "/tmp/claude/" not in got.model_dump_json()


@XFAIL
@pytest.mark.parametrize("status", ["killed", "failed", "some_new_status"])
def test_minimal_notification_keeps_the_raw_status_and_null_optionals(status: str) -> None:
    raw = _bare(f"<task-id>{AGENT}</task-id>", f"<tool-use-id>{TOOL}</tool-use-id>", f"<status>{status}</status>")
    got = _parse(raw, {AGENT})
    assert got == TaskNotification(task_id=AGENT, tool_use_id=TOOL, status=status)
    assert got.summary is None and got.result is None and got.usage is None


@XFAIL
def test_leading_whitespace_is_still_a_notice_row() -> None:
    # #76's _notice_kind uses lstrip(), so this row is a notice today.
    got = _parse("\n  " + _note(), {AGENT})
    assert got is not None and got.task_id == AGENT


@XFAIL
def test_entities_stay_raw_text() -> None:
    got = _parse(_note(result="a &lt;b&gt; &amp; c &#65;"), {AGENT})
    assert got is not None and got.result == "a &lt;b&gt; &amp; c &#65;"


# Every case that must give None: no partial parse.
_NOT_PARSED = {
    "unknown_task_id": (_note("a99999999999999999"), {AGENT}),
    "empty_known_set": (_note(), set()),
    "known_id_prefix": (_note(AGENT[:-1]), {AGENT}),
    "known_id_superstring": (_note(AGENT + "b"), {AGENT}),
    "missing_close_tag": (_note().removesuffix("</task-notification>"), {AGENT}),
    "unclosed_result": (_note().replace("</result>", ""), {AGENT}),
    "bad_usage_not_a_number": (_note().replace("<subagent_tokens>1500<", "<subagent_tokens>lots<"), {AGENT}),
    "bad_usage_unclosed": (_note().replace("</usage>", ""), {AGENT}),
    "no_task_id": (_bare(f"<tool-use-id>{TOOL}</tool-use-id>", "<status>completed</status>"), {AGENT}),
    "empty_task_id": (_bare("<task-id></task-id>", "<status>completed</status>"), {""}),
    "no_status": (_bare(f"<task-id>{AGENT}</task-id>", f"<tool-use-id>{TOOL}</tool-use-id>"), {AGENT}),
    "text_before_opening_tag": ("Note: " + _note(), {AGENT}),
    "only_mentions_the_tag": (f"Why did <task-notification> fire for {AGENT}?", {AGENT}),
    "nested_notification": (
        _bare(f"<task-id>{AGENT}</task-id>", "<status>completed</status>", _note()),
        {AGENT},
    ),
    "empty": ("", {AGENT}),
    "open_tag_only": ("<task-notification>", {AGENT}),
    "empty_body": ("<task-notification></task-notification>", {AGENT}),
    "nul_and_unicode": ("<task-notification>\x00\ud7ff\u00e9<task-id>\x00</task-id>", {AGENT, "\x00"}),
}


@XFAIL
@pytest.mark.parametrize("case", sorted(_NOT_PARSED))
def test_malformed_or_unknown_gives_none_and_never_raises(case: str) -> None:
    text, known = _NOT_PARSED[case]
    assert _parse(text, known) is None


# --- E4: bounded ------------------------------------------------------------


@XFAIL
def test_the_size_cap_is_a_sane_number_and_a_longer_text_gives_none() -> None:
    cap = _cap()
    assert isinstance(cap, int) and 64 * 1024 <= cap <= 16 * 1024 * 1024
    # A well-formed notification for a known agent, just over the cap.
    over = _note(result="x" * cap)
    assert len(over) > cap
    assert _parse(over, {AGENT}) is None
    # The same notification just under the cap still parses.
    under = _note(result="x" * (cap - len(_note(result="")) - 1))
    assert len(under) < cap
    got = _parse(under, {AGENT})
    assert got is not None and got.result is not None and len(got.result) == len(under) - len(_note(result=""))


def _pathological(size: int) -> dict[str, str]:
    """Near-match inputs that make a naive ``<tag>(.*?)</tag>`` search quadratic."""
    head = f"<task-notification>\n<task-id>{AGENT}</task-id>\n<status>completed</status>\n"
    tail = "\n</task-notification>"
    room = size - len(head) - len(tail)
    return {
        "nested_open_tags_200k": ("<task-notification>" * (200_000 // 19))[:200_000],
        "nested_open_tags": ("<task-notification>" * (size // 19 + 1))[:size],
        "unclosed_results": head + ("<result>" * (room // 8 + 1))[:room] + tail,
        "unclosed_task_ids": head + ("<task-id>" * (room // 9 + 1))[:room] + tail,
        "lone_angle_brackets": head + "<result>" + "<" * (room - 8) + tail,
        "close_tags_no_opens": head + ("</result></usage>" * (room // 17 + 1))[:room] + tail,
        "unclosed_usage_numbers": head + "<usage>" + ("<subagent_tokens>1" * (room // 18 + 1))[: room - 7] + tail,
        "no_close_tag_at_all": head + "<result>" + "a" * (room - 8),
    }


@XFAIL
def test_pathological_inputs_parse_in_linear_time_and_give_none() -> None:
    size = min(_cap(), _BIG)
    for name, text in _pathological(size).items():
        assert len(text) <= size, name
        start = time.perf_counter()
        got = _parse(text, {AGENT})
        elapsed = time.perf_counter() - start
        assert got is None, name
        assert elapsed < BUDGET_S, f"{name}: {elapsed:.3f}s for {len(text)} chars"


@XFAIL
def test_a_multi_megabyte_input_is_refused_within_the_budget() -> None:
    text = _pathological(_BIG)["unclosed_results"] * 8
    start = time.perf_counter()
    got = _parse(text, {AGENT})
    elapsed = time.perf_counter() - start
    assert got is None
    assert elapsed < BUDGET_S, f"{elapsed:.3f}s for {len(text)} chars"
