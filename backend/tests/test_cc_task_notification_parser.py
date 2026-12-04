"""Coder's checks for the P1-07 task-notification parser (synthetic rows only)."""

import time

import pytest

from backend.cc_task_notification import MAX_NOTIFICATION_CHARS, parse_task_notification
from backend.models import InvocationUsage

AID = "a46000f000000000a"
ROW = (
    "<task-notification>\n"
    f"<task-id>{AID}</task-id>\n"
    "<tool-use-id>toolu_01FX460015000010</tool-use-id>\n"
    "<output-file>/tmp/x.output</output-file>\n"
    "<status>completed</status>\n"
    '<summary>Agent "Agent background" finished</summary>\n'
    "<note>may notify more than once</note>\n"
    "<result>Check <b>10</b> done. <status>x</status></result>\n"
    "<usage><subagent_tokens>1500</subagent_tokens><tool_uses>2</tool_uses>"
    "<duration_ms>4200</duration_ms></usage>\n"
    "</task-notification>"
)


def test_well_formed_known_agent():
    n = parse_task_notification(ROW, {AID})
    assert n is not None
    assert (n.task_id, n.tool_use_id, n.status) == (AID, "toolu_01FX460015000010", "completed")
    assert n.summary == 'Agent "Agent background" finished'
    assert n.result == "Check <b>10</b> done. <status>x</status>"
    assert n.usage == InvocationUsage(total_tokens=1500, tool_uses=2, duration_ms=4200, source="task_notification")


def test_minimal_row_has_no_usage():
    n = parse_task_notification(f"  <task-notification><task-id>{AID}</task-id><status>killed</status></task-notification>\n", [AID])
    assert n is not None and n.usage is None and n.summary is None and n.tool_use_id is None


@pytest.mark.parametrize(
    "text, known",
    [
        (ROW, {"a46000f000000000b"}),  # unknown agent
        (ROW, {AID[:-1]}),  # prefix of the id is not a match
        (ROW.replace(AID, f" {AID}"), {AID}),  # exact match, no strip
        (ROW.removesuffix("</task-notification>"), {AID}),  # missing close tag
        (ROW.replace("<tool_uses>2<", "<tool_uses>two<"), {AID}),  # bad usage
        (ROW.replace("<tool_uses>2<", "<tool_uses>" + "9" * 5000 + "<"), {AID}),  # huge number
        (ROW.replace("<tool_uses>2<", "<tool_uses>²<"), {AID}),  # non-ASCII digit
        (ROW.replace(f"<task-id>{AID}</task-id>", ""), {AID}),  # no task id
        (ROW.replace("<status>completed</status>", "<status></status>"), {AID}),  # empty status
        ("hi " + ROW, {AID}),  # text before the opening tag
        (ROW + " bye", {AID}),  # text after the closing tag
        (ROW.replace("<summary>", "stray <summary>"), {AID}),  # text between children
        (ROW.replace("<note>", "<status>dup</status><note>"), {AID}),  # repeated child
        (ROW.replace("</result>", ""), {AID}),  # unclosed child
        (ROW + " " * MAX_NOTIFICATION_CHARS, {AID}),  # over the size cap
        (None, {AID}),
        (b"<task-notification>", {AID}),
        ("", {AID}),
    ],
    # Short ids: pytest puts the id in PYTEST_CURRENT_TEST, and Windows refuses an environment
    # variable over 32,767 characters, so the 1 MB case errored there and hung the CI job.
    ids=[
        "unknown-agent", "id-prefix", "id-not-stripped", "no-close-tag", "bad-usage", "huge-number",
        "non-ascii-digit", "no-task-id", "empty-status", "text-before", "text-after", "text-between",
        "repeated-child", "unclosed-child", "over-size-cap", "none", "bytes", "empty",
    ],
)
def test_malformed_or_unknown_gives_none(text, known):
    assert parse_task_notification(text, known) is None


def test_bounded_on_many_near_matches():
    inputs = [
        # 50,000 distinct children, malformed only at the end: a full scan.
        "<task-notification>" + "".join(f"<a{i}>x</a{i}>" for i in range(50_000)) + "stray</task-notification>",
        "<task-notification>" + "<a>" * 300_000 + "</task-notification>",  # no child closes
        "<task-notification><a>" + "</a" * 300_000 + "</task-notification>",
    ]
    assert all(len(t) < MAX_NOTIFICATION_CHARS for t in inputs)
    start = time.perf_counter()
    assert all(parse_task_notification(t, {AID}) is None for t in inputs)
    # About 0.1 s here; backtracking would take minutes. The wide budget absorbs a loaded CI box.
    assert time.perf_counter() - start < 5.0
