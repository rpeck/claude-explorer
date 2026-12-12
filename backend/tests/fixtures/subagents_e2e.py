"""The synthetic sessions of the subagent Playwright specs (issue #46, P1-22).

All of ``subagents_gen``'s cases (no symlinks), plus the cases here, which need
a page to check: an agent block with Markdown, the notification rows, three
invocations of a nested agent, the Tree's groups, a 14,485-call session, and
sessions in two projects with one folder name for the list filters. Made-up
ids, paths, and text only. ``backend/tests/e2e_server.py`` writes them into a
temporary tree; nothing here is checked in as data.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from backend.long_paths import fs_path
from backend.tests.fixtures.subagents_gen import (
    CCCase,
    Out,
    Transcript,
    _internal_runs,
    agent_file,
    aid,
    build,
    meta,
    meta_bytes,
    notification,
    spawn,
    tuid,
)

ROOT_CALLS = 14_485
#: The list specs set the browser clock to 2026-12-01 12:00 UTC.
RECENT = datetime(2026, 12, 1, 11, 0, tzinfo=UTC)
YESTERDAY = datetime(2026, 11, 30, 12, 30, tzinfo=UTC)

MARKDOWN_PROMPT = "# Audit plan\n\nCheck these files:\n\n- src/lexer.py\n- src/parser.py\n"


def blocks_case(out: Out) -> None:
    """H1 and H2: agent 1 has a notification, agent 2 is finished, and the third call has no target."""
    c = CCCase(out, "e2e_blocks", 300)
    c.root.user("Audit the parser (e2eblocks).")
    a, b, t1, t2 = aid(300, 1), aid(300, 2), c.tool_id(), c.tool_id()
    spawn(c.root, "Agent", t1, a, MARKDOWN_PROMPT, "Audit the parser", "background", "")
    c.current(a, MARKDOWN_PROMPT, "The audit found 2 problems.", meta("Audit the parser", tool_use_id=t1), tools=3)
    spawn(c.root, "Task", t2, b, "Count the tokens.", "Count the tokens", "current_finished", "There are 7 tokens.")
    c.current(b, "Count the tokens.", "There are 7 tokens.", meta("Count the tokens", tool_use_id=t2))
    spawn(c.root, "Agent", c.tool_id(), None, "A call with no transcript.", "No transcript", "oldest", "It ended.")
    known = notification(a, t1, "Audit the parser", "The audit found 2 problems.", c.session)
    stranger = notification("a99999999999999999", tuid(300, 900), "Stranger", "e2estranger", c.session)
    c.root.user(known, origin={"kind": "task-notification"}, promptSource="system")
    c.root.user(stranger, origin={"kind": "task-notification"}, promptSource="system")
    c.root.user(known.replace("<status>completed</status>\n", "").replace("Audit the parser", "e2enostatus"))
    c.root.user(known.replace(" finished<", " finished, typed<"))  # no origin: as a user types it
    c.root.user("e2equoted: I saw this row.\n" + known)
    c.root.say("Done.")
    c.done("Agent blocks and task notifications (H1, H2).")


def invocations_case(out: Out) -> None:
    """H3: session > A > B; A starts B and sends it two messages; 2 of B's 3 invocations report usage."""
    c = CCCase(out, "e2e_invocations", 301)
    c.root.user("Plan the release (e2einvocations).")
    a, b, ta, tb = aid(301, 1), aid(301, 2), c.tool_id(), c.tool_id()
    spawn(c.root, "Agent", ta, a, "Write the plan.", "Agent A", "current_finished", "The plan is ready.")
    for k in range(30):
        c.root.say(f"Filler reply {k} of the session.\n\nMore text.\n\nEnd.")
        c.root.user(f"Go on ({k}).")
    caller = Transcript(f"{c.name}/{a}", c.session, c.at(10), agent_id=a)
    caller.user("Write the plan.")
    spawn(caller, "Agent", tb, b, "Check the dates.", "Agent B", "current_finished", "The dates are right.")
    for k, text in enumerate(("Check them again.", "Check the time zones.")):
        m = c.tool_id()
        caller.call(m, "SendMessage", {"to": b, "message": text, "summary": text})
        caller.result(m, [{"type": "text", "text": "Message sent."}], {"success": True, "message": "Message sent."})
        if k == 1:
            caller.user(
                notification(b, m, "Agent B", "The time zones are right.", c.session).replace("completed", "killed"),
                origin={"kind": "task-notification"},
            )
    for k in range(30):
        caller.say(f"Filler reply {k} of agent A.\n\nMore text.\n\nEnd.")
        caller.user(f"Go on ({k}).")
    caller.say("The plan is ready.")
    c.put(c.sub(f"agent-{a}.jsonl"), caller.bytes())
    c.put(c.sub(f"agent-{a}.meta.json"), meta_bytes(meta("Agent A", tool_use_id=ta, spawnDepth=1)))
    sub = agent_file(f"{c.name}/{b}", c.session, b, "Check the dates.", "The dates are right (e2eagentb).", c.at(12))
    c.put(c.sub(f"agent-{b}.jsonl"), sub.bytes())
    c.put(c.sub(f"agent-{b}.meta.json"), meta_bytes(meta("Agent B", tool_use_id=tb, parentAgentId=a, spawnDepth=2)))
    c.agents |= {a: "current", b: "current"}
    c.root.say("Done.")
    c.done("A nested agent with three invocations (H3).")


def groups_case(out: Out) -> None:
    """H8: one linked agent, two unlinked ones, and four internal runs."""
    c = CCCase(out, "e2e_groups", 302)
    c.root.user("Sort the work (e2egroups).")
    a, t = aid(302, 1), c.tool_id()
    spawn(c.root, "Agent", t, a, "Sort it.", "Linked agent", "current_finished", "Sorted.")
    c.current(a, "Sort it.", "Sorted.", meta("Linked agent", tool_use_id=t))
    for k in (2, 3):
        c.current(aid(302, k), f"Nobody asked for this ({k}).", "Done.", meta(f"Stray agent {k}"))
    _internal_runs(c, 302)
    _internal_runs(c, 303)
    c.root.say("Done.")
    c.done("The Unlinked and Internal runs groups (H8).")


def long_root_case(out: Out) -> None:
    """H9: 14,485 tool calls in the session itself."""
    c = CCCase(out, "e2e_long_root", 303)
    c.root.user("Walk every folder (e2elongroot).")
    for k in range(ROOT_CALLS):
        c.root.bash(tuid(303, k + 1), f"ls step{k + 1}", "ok\n")
    c.root.say("Done.")
    c.done("A long session (H9).")


def list_cases(out: Out) -> None:
    """H11: two folders named "parser", one session each; at 12:00 they are 1 and 23.5 hours old."""
    for n, name, project, cwd, start in (
        (304, "e2e_list_recent", "-home-fixture-e2e-parser", "/home/fixture/e2e/parser", RECENT),
        (305, "e2e_list_yesterday", "-home-fixture-old-parser", "/home/fixture/old/parser", YESTERDAY),
    ):
        c = CCCase(out, name, n, project=project, cwd=cwd, start=start)
        c.root.user(f"Work in {cwd} ({name.replace('_', '')}).")
        a, t = aid(n, 1), c.tool_id()
        spawn(c.root, "Agent", t, a, "Look around.", "Look around", "current_finished", "Looked.", project=project)
        c.current(a, "Look around.", "Looked.", meta("Look around", tool_use_id=t))
        c.root.say("Done.")
        c.done("A session for the list scope (H11).")


def write(sandbox: Path) -> None:
    """Write ``claude/``, ``codex/``, and ``desktop-app/`` (Cowork) under ``sandbox``."""
    out = build(symlinks=False)
    for case in (blocks_case, invocations_case, groups_case, long_root_case, list_cases):
        case(out)
    for rel, data in out.files.items():
        tree, rest = rel.split("/", 1)
        base = sandbox / "desktop-app" / "local-agent-mode-sessions" if tree == "cowork" else sandbox / tree
        path = fs_path(base / rest)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
