"""Synthetic subagent and Codex fixtures for issue #46 Phase 1 (node P1-03).

Every id, time, path, and text here is made up, so the output can be public.
Nothing reads a real ``~/.claude``, ``~/.codex``, or ``~/.claude-explorer``.
The record shapes come from the repo's readers and fixtures and from the
plan (``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-03, §5,
§9 H5/M6/M7/L1; the old test cases FX1-FX3 and the step 1.0 list). P1-00's
audit of real Claude Code records can change them (P1-03b adds the Claude
Code fork and ``continued-in`` cases after it).

The output has three trees:

* ``claude/``: a ``CLAUDE_DIR`` (``projects/<project>/...``) with the
  legacy, current, and workflow layouts, nested agents, ghosts, internal
  runs, the five old result shapes under ``Task`` and ``Agent``, bad files,
  and a live tree for the archive cases;
* ``codex/``: a ``CODEX_HOME`` (``sessions/YYYY/MM/DD/rollout-*.jsonl``) with
  a spawn tree, forks, an old-format subagent, review and compact threads;
* ``outside/``: targets of the symlinks that point out of the project
  (only with links on).

Each tree has a ``cases.json`` that names every case and its files.

Run:
    uv run python backend/tests/fixtures/subagents_gen.py --out <new folder>
        # the full set (big cases and symlinks too), e.g. for real-backend e2e:
        # CLAUDE_DIR=<folder>/claude CODEX_HOME=<folder>/codex
    uv run python backend/tests/fixtures/subagents_gen.py --fixtures
        # rewrite the checked-in small set: fixtures/subagents/ (claude/)
        # and fixtures/codex_subagents/ (codex/); no big cases, no links

Standard library only (``codex_fake`` is too).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from backend.tests import codex_fake as cf

FIXTURES = Path(__file__).resolve().parent
CHECKED_IN = {
    "claude": FIXTURES / "subagents", "codex": FIXTURES / "codex_subagents", "cowork": FIXTURES / "cowork_subagents",
}
GITATTRIBUTES = b"# Byte-exact generator output: no CRLF conversion on a Windows checkout.\n* -text\n"

PROJECT = "-home-fixture-subagents"
CWD = "/home/fixture/subagents"
LIVE_PROJECT = "-home-fixture-live"
LIVE_CWD = "/home/fixture/live"
VERSION = "2.1.331"
MODEL = "claude-sonnet-5-5"
T0 = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)

BIG_AGENTS = 295
LONG_CALLS = 426

# The five toolUseResult shapes of an agent call (old plan §8.1).
SHAPES = ("older_finished", "current_finished", "oldest", "oldest_interrupted", "background")


def _uuid(seed: str) -> str:
    h = hashlib.sha256(seed.encode()).hexdigest()
    return f"{h[:8]}-{h[8:12]}-4{h[13:16]}-8{h[17:20]}-{h[20:32]}"


def sid(n: int) -> str:
    return f"46000000-0000-4000-8000-{n:012d}"


def aid(n: int, k: int = 0) -> str:
    """A current-layout agent id: ``a`` and 16 hex digits, as Claude Code writes."""
    return f"a46{n:04x}{k:010x}"


def tuid(n: int, k: int) -> str:
    return f"toolu_01FX46{n:04d}{k:06d}"


def _ts(when: datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%S.") + f"{when.microsecond // 1000:03d}Z"


def _dumps(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False)


def jsonl(rows: list[dict[str, Any] | str]) -> bytes:
    return "".join((r if isinstance(r, str) else _dumps(r)) + "\n" for r in rows).encode()


def meta_bytes(obj: dict[str, Any], trailing: str = "") -> bytes:
    return (json.dumps(obj, sort_keys=True, indent=2) + "\n" + trailing).encode()


# ---------------------------------------------------------------------------
# Claude Code rows
# ---------------------------------------------------------------------------


class Transcript:
    """The rows of one Claude Code JSONL file (a session or an agent)."""

    def __init__(
        self, seed: str, session_id: str | None, start: datetime, *,
        agent_id: str | None = None, cwd: str = CWD, version: str = VERSION,
    ) -> None:
        self.seed, self.session_id, self.start = seed, session_id, start
        self.agent_id, self.cwd, self.version = agent_id, cwd, version
        self.rows: list[dict[str, Any] | str] = []
        self.last: str | None = None
        self.n = 0

    def tick(self) -> datetime:
        self.n += 1
        return self.start + timedelta(seconds=self.n)

    def row(self, type_: str, message: dict[str, Any] | None, **extra: Any) -> dict[str, Any]:
        when = self.tick()
        uuid = _uuid(f"{self.seed}/{self.n}")
        row: dict[str, Any] = {
            "cwd": self.cwd,
            "isSidechain": self.agent_id is not None,
            "parentUuid": self.last,
            "timestamp": _ts(when),
            "type": type_,
            "uuid": uuid,
            "version": self.version,
        }
        if message is not None:
            row["message"] = message
        if self.session_id is not None:
            row["sessionId"] = self.session_id
        if self.agent_id is not None:
            row["agentId"] = self.agent_id
        row.update(extra)
        self.last = uuid
        self.rows.append(row)
        return row

    def user(self, content: Any, **extra: Any) -> dict[str, Any]:
        return self.row("user", {"content": content, "role": "user"}, **extra)

    def assistant(self, *blocks: dict[str, Any], msg: str | None = None, **extra: Any) -> dict[str, Any]:
        message = {
            "content": list(blocks),
            "id": msg or f"msg_{_uuid(f'{self.seed}/msg/{self.n + 1}')[:23].replace('-', '')}",
            "model": MODEL,
            "role": "assistant",
            "stop_reason": "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn",
            "type": "message",
            "usage": {"input_tokens": 120, "output_tokens": 30, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0},
        }
        return self.row("assistant", message, **extra)

    def say(self, text: str, **extra: Any) -> dict[str, Any]:
        return self.assistant({"type": "text", "text": text}, **extra)

    def call(self, tool_id: str, name: str, input_: dict[str, Any], *, msg: str | None = None) -> dict[str, Any]:
        return self.assistant({"type": "tool_use", "id": tool_id, "name": name, "input": input_}, msg=msg)

    def result(self, tool_id: str, content: Any, tool_use_result: Any = None, *, is_error: bool = False) -> dict[str, Any]:
        block = {"type": "tool_result", "tool_use_id": tool_id, "content": content, "is_error": is_error}
        extra = {"toolUseResult": tool_use_result} if tool_use_result is not None else {}
        return self.user([block], **extra)

    def bash(self, tool_id: str, command: str, output: str, *, msg: str | None = None) -> None:
        self.call(tool_id, "Bash", {"command": command, "description": f"Run {command}"}, msg=msg)
        self.result(tool_id, output, {"stdout": output, "stderr": "", "interrupted": False})

    def branch_from(self, src: Transcript, upto: int) -> str:
        """Copy ``src``'s first ``upto`` records as ``/branch`` does (audit §3.2):
        new uuid and sessionId, parentUuid re-chained, isSidechain false, and
        ``forkedFrom`` naming the source record. Returns the fork point."""
        for r in src.rows[:upto]:
            assert isinstance(r, dict) and r.get("uuid"), r
            self.n += 1
            uuid = _uuid(f"{self.seed}/{self.n}")
            self.rows.append({**r, "sessionId": self.session_id, "parentUuid": self.last, "isSidechain": False,
                              "uuid": uuid, "forkedFrom": {"sessionId": src.session_id, "messageUuid": r["uuid"]}})
            self.last = uuid
        return src.rows[upto - 1]["uuid"]  # type: ignore[index]

    def bytes(self) -> bytes:
        return jsonl(self.rows)


def agent_input(prompt: str, description: str, *, background: bool = False) -> dict[str, Any]:
    out = {"description": description, "prompt": prompt, "subagent_type": "general-purpose"}
    if background:
        out["run_in_background"] = True
    return out


def output_file(project: str, session: str, agent: str) -> str:
    return f"/tmp/claude/{project}/{session}/tasks/{agent}.output"


def tool_use_result(
    shape: str, *, agent_id: str | None, prompt: str, text: str, description: str,
    session: str, project: str = PROJECT,
) -> dict[str, Any]:
    """One of the five ``toolUseResult`` shapes (old plan §8.1)."""
    usage = {"input_tokens": 1200, "output_tokens": 300, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
    base = {
        "content": [{"type": "text", "text": text}],
        "totalDurationMs": 4200,
        "totalTokens": 1500,
        "totalToolUseCount": 2,
        "usage": usage,
    }
    if shape == "oldest":
        return base
    if shape == "oldest_interrupted":
        return {**base, "wasInterrupted": True}
    if shape == "older_finished":
        return {**base, "agentId": agent_id, "prompt": prompt, "status": "completed"}
    if shape == "current_finished":
        return {
            **base, "agentId": agent_id, "prompt": prompt, "status": "completed",
            "agentType": "general-purpose", "toolStats": {"Bash": 1, "Read": 1},
        }
    if shape == "background":
        return {
            "agentId": agent_id,
            "canReadOutputFile": True,
            "description": description,
            "isAsync": True,
            "outputFile": output_file(project, session, agent_id or ""),
            "prompt": prompt,
            "resolvedModel": MODEL,
            "status": "async_launched",
        }
    raise ValueError(shape)


def result_text(shape: str, agent_id: str | None, text: str) -> list[dict[str, Any]]:
    if shape == "background":
        text = f"Async agent launched successfully.\nagentId: {agent_id} (internal ID)\nThe agent is working in the background."
    return [{"type": "text", "text": text}]


def notification(agent_id: str, tool_id: str, description: str, result: str, session: str, project: str = PROJECT) -> str:
    return (
        "<task-notification>\n"
        f"<task-id>{agent_id}</task-id>\n"
        f"<tool-use-id>{tool_id}</tool-use-id>\n"
        f"<output-file>{output_file(project, session, agent_id)}</output-file>\n"
        "<status>completed</status>\n"
        f'<summary>Agent "{description}" finished</summary>\n'
        f"<result>{result}</result>\n"
        "<usage><subagent_tokens>1500</subagent_tokens><tool_uses>2</tool_uses><duration_ms>4200</duration_ms></usage>\n"
        "</task-notification>"
    )


def spawn(
    parent: Transcript, tool: str, tool_id: str, agent_id: str | None, prompt: str, description: str,
    shape: str, reply: str, *, project: str = PROJECT,
) -> None:
    """An agent call in ``parent`` and its paired result."""
    parent.call(tool_id, tool, agent_input(prompt, description, background=shape == "background"))
    tur = tool_use_result(
        shape, agent_id=agent_id, prompt=prompt, text=reply, description=description,
        session=parent.session_id or "", project=project,
    )
    parent.result(tool_id, result_text(shape, agent_id, reply), tur)


def agent_file(
    seed: str, session: str | None, agent_id: str, prompt: str, reply: str, start: datetime, *,
    cwd: str = CWD, tools: int = 1, prompt_id: str | None = None,
) -> Transcript:
    """An agent transcript: the prompt, ``tools`` Bash calls, and a reply."""
    t = Transcript(seed, session, start, agent_id=agent_id, cwd=cwd)
    t.user(prompt, promptId=prompt_id or _uuid(f"{seed}/prompt"))
    for k in range(tools):
        t.bash(f"toolu_01FXAG{hash_int(seed) % 10**6:06d}{k:06d}", f"ls src/part{k}", f"part{k}.py\n")
    t.say(reply)
    return t


def hash_int(seed: str) -> int:
    return int(hashlib.sha256(seed.encode()).hexdigest()[:12], 16)


def meta(description: str | None = None, *, tool_use_id: str | None = None, agent_type: str = "general-purpose", **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"agentType": agent_type}
    if description is not None:
        out["description"] = description
    if tool_use_id is not None:
        out["toolUseId"] = tool_use_id
    out.update(extra)
    return out


# ---------------------------------------------------------------------------
# The case registry
# ---------------------------------------------------------------------------


class Out:
    """The generated files: ``{relative path: bytes}``, links, and the case index."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.links: dict[str, str] = {}  # link path -> target, relative to the link's folder
        self.cases: dict[str, list[dict[str, Any]]] = {"claude": [], "codex": [], "cowork": []}

    def put(self, rel: str, data: bytes) -> str:
        assert rel not in self.files, rel
        self.files[rel] = data
        return rel

    def link(self, rel: str, target_rel: str) -> str:
        self.links[rel] = os.path.relpath(target_rel, os.path.dirname(rel)).replace(os.sep, "/")
        return rel

    def case(self, tree: str, name: str, files: list[str], **facts: Any) -> None:
        prefix = f"{tree}/"
        entry = {"name": name, "files": sorted(f.removeprefix(prefix) for f in files)}
        for key, value in facts.items():
            if key in ("malformed", "symlinks", "unknown_layouts"):
                value = sorted(v.removeprefix(prefix) for v in value)
            entry[key] = value
        self.cases[tree].append(entry)


def proj(rel: str, project: str = PROJECT) -> str:
    return f"claude/projects/{project}/{rel}"


class CCCase:
    """Collects the files of one Claude Code case."""

    def __init__(self, out: Out, name: str, n: int, *, project: str = PROJECT, cwd: str = CWD, start: datetime | None = None) -> None:
        self.out, self.name, self.n, self.project, self.cwd = out, name, n, project, cwd
        self.session = sid(n)
        self.start = start or T0 + timedelta(hours=n)
        self.root = Transcript(f"{name}/root", self.session, self.start, cwd=cwd)
        self.files: list[str] = []
        self.agents: dict[str, str] = {}
        self.internal: list[str] = []
        self.ghosts: list[str] = []
        self.malformed: list[str] = []
        self.symlinks: list[str] = []
        self.k = 0

    def at(self, minutes: int) -> datetime:
        return self.start + timedelta(minutes=minutes)

    def put(self, rel: str, data: bytes) -> str:
        path = self.out.put(proj(rel, self.project), data)
        self.files.append(path)
        return path

    def sub(self, rel: str) -> str:
        return f"{self.session}/subagents/{rel}"

    def current(self, agent_id: str, prompt: str, reply: str, m: dict[str, Any] | None, *, rel_dir: str = "", meta_trailing: str = "", **kw: Any) -> Transcript:
        t = agent_file(f"{self.name}/{agent_id}", self.session, agent_id, prompt, reply, self.at(10 + len(self.agents)), cwd=self.cwd, **kw)
        self.put(self.sub(f"{rel_dir}agent-{agent_id}.jsonl"), t.bytes())
        if m is not None:
            self.put(self.sub(f"{rel_dir}agent-{agent_id}.meta.json"), meta_bytes(m, meta_trailing))
        layout = "workflow" if rel_dir.startswith("workflows/") else "unknown" if rel_dir else "current"
        if agent_id.startswith(("acompact-", "aside_question-")):
            self.internal.append(agent_id)
        else:
            self.agents[agent_id] = layout
        return t

    def legacy(self, agent_id: str, prompt: str, reply: str, *, owner: str | None = "self") -> None:
        session = self.session if owner == "self" else owner
        t = agent_file(f"{self.name}/{agent_id}", session, agent_id, prompt, reply, self.at(10 + len(self.agents)), cwd=self.cwd)
        self.put(f"agent-{agent_id}.jsonl", t.bytes())
        self.agents[agent_id] = "legacy"

    def tool_id(self) -> str:
        self.k += 1
        return tuid(self.n, self.k)

    def done(self, notes: str, *, root: bool = True, **facts: Any) -> None:
        if root:
            self.put(f"{self.session}.jsonl", self.root.bytes())
        self.out.case(
            "claude", self.name, self.files, project=self.project,
            session=self.session if root else None, agents=dict(sorted(self.agents.items())),
            internal=sorted(self.internal), ghosts=sorted(self.ghosts), malformed=self.malformed,
            symlinks=self.symlinks, notes=notes, **facts,
        )


# ---------------------------------------------------------------------------
# Claude Code cases
# ---------------------------------------------------------------------------


def _internal_runs(c: CCCase, tag: int) -> None:
    c.current(
        f"acompact-46{tag:014x}",
        "Your task is to create a detailed summary of the conversation so far.",
        f"<summary>The user asked for a parser refactor (fxcompact{tag}).</summary>", None, tools=0,
    )
    c.current(
        f"aside_question-46{tag:014x}",
        "Which file holds the lexer?",
        f"The lexer is in src/lexer.py (fxaside{tag}).", None, tools=0,
    )


def cc_cases(out: Out, *, big: bool, symlinks: bool) -> None:
    n = 0

    def case(name: str, **kw: Any) -> CCCase:
        nonlocal n
        n += 1
        return CCCase(out, name, n, **kw)

    # Legacy layout, with sessionId; a Task call with the older finished shape.
    c = case("legacy")
    c.root.user("Find the parser callers (fxlegacyroot).")
    a = f"46{c.n:03x}01"
    spawn(c.root, "Task", c.tool_id(), a, "List the callers of parse().", "Callers of parse", "older_finished", "parse() has 3 callers.")
    c.legacy(a, "List the callers of parse().", "parse() has 3 callers (fxlegacyagent).")
    c.root.say("Done.")
    c.done("Legacy layout <project>/agent-<id>.jsonl; sessionId names the owner (A1).")

    # A legacy file without sessionId: no owner (A2).
    c = case("legacy_no_session_id")
    c.legacy(f"46{c.n:03x}01", "Orphan task.", "Orphan reply (fxnoowner).", owner=None)
    c.done("Legacy agent file with no sessionId on any row: unknown owner (A2). No session file.", root=False)

    # Current layout, meta toolUseId; current finished shape under Agent.
    c = case("current_tool_use_id")
    c.root.user("Survey the tests (fxcurrentroot).")
    a, t = aid(c.n, 1), c.tool_id()
    spawn(c.root, "Agent", t, a, "Count the tests in tests/.", "Count tests", "current_finished", "There are 12 tests.")
    c.current(a, "Count the tests in tests/.", "There are 12 tests (fxcurrentagent).", meta("Count tests", tool_use_id=t))
    c.root.say("Done.")
    c.done("Current layout; exact link by meta toolUseId and by the result's agentId (A1, A5).")

    # Current layout, no toolUseId, result without agentId: prompt match only.
    c = case("current_prompt_match")
    c.root.user("Read the docs (fxpromptroot).")
    a = aid(c.n, 1)
    prompt_a6 = "Summarize docs/intro.md."
    spawn(c.root, "Agent", c.tool_id(), None, prompt_a6, "Summarize intro", "oldest", "The intro explains setup.")
    c.current(a, prompt_a6, "The intro explains setup (fxpromptagent).", meta("Summarize intro"))
    c.root.say("Done.")
    c.done("No exact evidence: the first user message equals one call's input.prompt (A5 prompt_match).")

    # A6: another session has a call with the same prompt and owns no agent.
    c = case("equal_prompt_other_session")
    c.root.user("Read the docs again (fxotherroot).")
    spawn(c.root, "Agent", c.tool_id(), None, prompt_a6, "Summarize intro", "oldest", "The intro explains setup.")
    c.root.say("Done.")
    c.done("Same prompt as current_prompt_match; this session owns no agent (A6).")

    # Nested: agent A spawns agent B (parentAgentId, spawnDepth 2).
    c = case("nested")
    c.root.user("Plan the migration (fxnestedroot).")
    a, b = aid(c.n, 1), aid(c.n, 2)
    ta = c.tool_id()
    spawn(c.root, "Agent", ta, a, "Plan the schema migration.", "Plan migration", "current_finished", "The plan has 3 steps.")
    tb = c.tool_id()
    ta_t = Transcript(f"{c.name}/{a}", c.session, c.at(10), agent_id=a)
    ta_t.user("Plan the schema migration.", promptId=_uuid(f"{c.name}/{a}/prompt"))
    spawn(ta_t, "Agent", tb, b, "Check the old schema.", "Check schema", "current_finished", "The schema has 4 tables.")
    ta_t.say("The plan has 3 steps (fxnestedparent).")
    c.put(c.sub(f"agent-{a}.jsonl"), ta_t.bytes())
    c.put(c.sub(f"agent-{a}.meta.json"), meta_bytes(meta("Plan migration", tool_use_id=ta, spawnDepth=1)))
    c.agents[a] = "current"
    c.current(b, "Check the old schema.", "The schema has 4 tables (fxnestedchild).",
              meta("Check schema", tool_use_id=tb, parentAgentId=a, spawnDepth=2))
    c.root.say("Done.")
    c.done("Nested agent: the call is in the caller agent's transcript (A7, A14, D2).")

    # Workflow: a Workflow call, its run folder, metas, and journal.jsonl.
    c = case("workflow")
    c.root.user("Run the review workflow (fxworkflowroot).")
    run = f"wf_4600{c.n:04d}-0a1"
    wt = c.tool_id()
    c.root.call(wt, "Workflow", {"description": "Review the parser", "workflow": "fixture-review"})
    members = [(aid(c.n, 1), "Read the parser", "read"), (aid(c.n, 2), "Write the review", "write")]
    c.root.result(wt, [{"type": "text", "text": f"Workflow {run} finished."}],
                  {"runId": run, "status": "completed", "agentCount": len(members)})
    journal = []
    for i, (agent, label, phase) in enumerate(members):
        c.current(agent, f"Workflow step: {label}.", f"{label} done (fxworkflow{phase}).",
                  meta(label, agent_type="workflow-step", workflowPhase=phase), rel_dir=f"workflows/{run}/")
        journal.append({"type": "started", "agentId": agent, "label": label, "phase": phase,
                        "timestamp": _ts(c.at(10 + i))})
    c.put(c.sub(f"workflows/{run}/journal.jsonl"), jsonl(journal))
    c.root.say("Done.")
    c.done("Workflow layout subagents/workflows/<runId>/; members from journal started rows (A8, WS1).", workflow_runs=[run])

    # SendMessage continues a completed agent (two promptIds in its file).
    c = case("send_message")
    c.root.user("Draft and then shorten the notes (fxsendroot).")
    a, t = aid(c.n, 1), c.tool_id()
    spawn(c.root, "Agent", t, a, "Draft release notes.", "Draft notes", "current_finished", "Drafted.")
    st = c.tool_id()
    c.root.call(st, "SendMessage", {"to": a, "message": "Make them shorter.", "summary": "Shorten the notes"})
    c.root.result(st, [{"type": "text", "text": "Message sent."}], {"success": True, "message": "Message sent."})
    at = agent_file(f"{c.name}/{a}", c.session, a, "Draft release notes.", "Drafted (fxsenddraft).", c.at(10))
    at.user("Make them shorter.", promptId=_uuid(f"{c.name}/{a}/prompt2"))
    at.say("Shortened (fxsendshort).")
    c.put(c.sub(f"agent-{a}.jsonl"), at.bytes())
    c.put(c.sub(f"agent-{a}.meta.json"), meta_bytes(meta("Draft notes", tool_use_id=t)))
    c.agents[a] = "current"
    c.root.say("Done.")
    c.done("SendMessage input.to an agent id: a continue invocation (A9, B4).")

    # Two calls with the same prompt, no exact evidence: ambiguous.
    c = case("same_prompt")
    c.root.user("Check twice (fxsameroot).")
    for k in (1, 2):
        spawn(c.root, "Agent", c.tool_id(), None, "Check the build.", "Check build", "oldest", "The build passes.")
        c.current(aid(c.n, k), "Check the build.", f"The build passes (fxsame{k}).", meta("Check build"))
    c.root.say("Done.")
    c.done("Two calls with one prompt and two agents without exact evidence: ambiguous (A5).")

    # Only internal runs.
    c = case("internal_only")
    c.root.user("Keep going (fxinternalroot).")
    c.root.say("Continuing.")
    _internal_runs(c, c.n)
    c.done("Only acompact-* and aside_question-* runs (IR1, IR5; the folded group opens).")

    # One agent and two internal runs (A4: counts 1 and 2).
    c = case("internal_mixed")
    c.root.user("Lint the code (fxmixedroot).")
    a, t = aid(c.n, 1), c.tool_id()
    spawn(c.root, "Agent", t, a, "Run the linter.", "Run linter", "current_finished", "No lint errors.")
    c.current(a, "Run the linter.", "No lint errors (fxmixedagent).", meta("Run linter", tool_use_id=t))
    _internal_runs(c, c.n)
    c.root.say("Done.")
    c.done("subagent_count 1, internal_run_count 2 (A4, IR1).")

    # Ghosts: a Task and an Agent result with an agentId and no transcript.
    c = case("ghost")
    c.root.user("Two quick checks (fxghostroot).")
    for k, tool in ((1, "Task"), (2, "Agent")):
        g = aid(c.n, k)
        spawn(c.root, tool, c.tool_id(), g, f"Quick check {k}.", f"Quick check {k}", "older_finished" if tool == "Task" else "current_finished", f"Check {k} passed.")
        c.ghosts.append(g)
    c.root.say("Done.")
    c.done("agentId in a paired result, no transcript on disk; a ghost-only session (A11, C1).")

    # A 2026-03 session with agent_progress rows and a transcript (C2).
    c = case("progress_2026_03", start=datetime(2026, 3, 10, 9, 0, tzinfo=UTC))
    c.root.version = "2.1.60"
    c.root.user("Index the repo (fxprogressroot).")
    a, t = aid(c.n, 1), c.tool_id()
    c.root.call(t, "Task", agent_input("Index the repo files.", "Index repo"))
    for k in range(2):
        inner = tuid(c.n, 100 + k)
        c.root.row("progress", None, toolUseID=f"agent_msg_{_uuid(f'{c.name}/p{k}')[:8]}", parentToolUseID=t, data={
            "type": "agent_progress", "agentId": a, "prompt": "Index the repo files.", "normalizedMessages": [],
            "message": {"type": "assistant", "timestamp": _ts(c.at(5 + k)), "uuid": _uuid(f"{c.name}/pm{k}"),
                        "message": {"role": "assistant", "id": f"msg_fxprogress{k}", "model": MODEL,
                                    "content": [{"type": "tool_use", "id": inner, "name": "Bash", "input": {"command": f"ls dir{k}"}}]}},
        })
    c.root.result(t, [{"type": "text", "text": "Indexed 40 files."}],
                  tool_use_result("older_finished", agent_id=a, prompt="Index the repo files.", text="Indexed 40 files.", description="Index repo", session=c.session))
    c.current(a, "Index the repo files.", "Indexed 40 files (fxprogressagent).", meta("Index repo", tool_use_id=t), tools=2)
    c.root.say("Done.")
    c.done("progress rows (data.type agent_progress) plus the transcript: no double count (A12, C2).")

    # A meta file with trailing bytes after its JSON object (C3).
    c = case("meta_trailing_bytes")
    c.root.user("Check the config (fxtrailroot).")
    a, t = aid(c.n, 1), c.tool_id()
    spawn(c.root, "Agent", t, a, "Read the config.", "Read config", "current_finished", "Config OK.")
    c.current(a, "Read the config.", "Config OK (fxtrailagent).", meta("Read config", tool_use_id=t), meta_trailing='{"agentType": "stale"}\n')
    c.root.say("Done.")
    c.done("Meta with a second object after the first: first-object parsing keeps it (A10, C3).")

    # The five old result shapes under Task and under Agent (B1, B5).
    c = case("old_shapes")
    c.root.user("Run the shape checks (fxshapesroot).")
    k = 0
    for tool in ("Task", "Agent"):
        for shape in SHAPES:
            k += 1
            t = c.tool_id()
            has_id = shape in ("older_finished", "current_finished", "background")
            a = aid(c.n, k) if has_id else None
            prompt, desc = f"Shape check {k}: {tool} {shape}.", f"{tool} {shape}"
            spawn(c.root, tool, t, a, prompt, desc, shape, f"Check {k} done.")
            if a:
                c.current(a, prompt, f"Check {k} done (fxshape{k}).", meta(desc, tool_use_id=t))
            if shape == "background" and tool == "Agent":
                c.root.user(notification(a, t, desc, f"Check {k} done.", c.session),
                            origin={"kind": "task-notification"}, promptSource="system")
    c.root.say("Done.")
    c.done("All five toolUseResult shapes under Task and Agent; the Agent background call gets a "
           "task-notification, the Task one none (launched) (B1, B5, E3).", shapes=list(SHAPES))

    # A session that spans both layouts (A1).
    c = case("spanning")
    c.root.user("Old and new agents (fxspanroot).")
    la, ca = f"46{c.n:03x}01", aid(c.n, 2)
    spawn(c.root, "Task", c.tool_id(), la, "Old-style task.", "Old task", "older_finished", "Old done.")
    c.legacy(la, "Old-style task.", "Old done (fxspanlegacy).")
    t = c.tool_id()
    spawn(c.root, "Agent", t, ca, "New-style task.", "New task", "current_finished", "New done.")
    c.current(ca, "New-style task.", "New done (fxspancurrent).", meta("New task", tool_use_id=t))
    c.root.say("Done.")
    c.done("Legacy and current agents in one session: the union, once each (A1).")

    # One id in both layouts: the current layout wins (A3).
    c = case("both_layouts_same_id")
    c.root.user("Duplicate id (fxdupid).")
    d, t = f"46{c.n:03x}01", c.tool_id()
    spawn(c.root, "Agent", t, d, "Twin task.", "Twin task", "current_finished", "Twin done.")
    c.legacy(d, "Twin task.", "Twin done, legacy copy (fxduplegacy).")
    c.current(d, "Twin task.", "Twin done, current copy (fxdupcurrent).", meta("Twin task", tool_use_id=t))
    c.root.say("Done.")
    c.done("The same agent id as a legacy file and a current file of one session (A3).")

    # A dangling toolUseId beside a unique prompt match (A5).
    c = case("dangling_tool_use_id")
    c.root.user("Dangling link (fxdangleroot).")
    a = aid(c.n, 1)
    spawn(c.root, "Agent", c.tool_id(), None, "Find dead code.", "Dead code", "oldest", "None found.")
    c.current(a, "Find dead code.", "None found (fxdangleagent).", meta("Dead code", tool_use_id=tuid(c.n, 999)))
    c.root.say("Done.")
    c.done("Meta toolUseId names no call; a prompt match exists but must not win (A5, V3).")

    # Chat only, and tools only (Subagents tab entry cases).
    c = case("chat_only")
    c.root.user("Hello (fxchatonly).")
    c.root.say("Hi, how can I help?")
    c.done("No tool calls and no agents.")
    c = case("tools_only")
    c.root.user("List the files (fxtoolsonly).")
    c.root.bash(c.tool_id(), "ls", "a.py\nb.py\n")
    c.root.say("Two files.")
    c.done("Tool calls, no agents.")

    # Bad files (A10).
    c = case("malformed")
    c.root.user("Bad files (fxbadroot).")
    bm, bt, uk, wa = aid(c.n, 1), aid(c.n, 2), aid(c.n, 3), aid(c.n, 4)
    tm, tt = c.tool_id(), c.tool_id()
    spawn(c.root, "Agent", tm, bm, "Bad meta task.", "Bad meta", "current_finished", "OK.")
    spawn(c.root, "Agent", tt, bt, "Bad transcript task.", "Bad transcript", "current_finished", "OK.")
    c.current(bm, "Bad meta task.", "OK (fxbadmeta).", None)
    c.malformed.append(c.put(c.sub(f"agent-{bm}.meta.json"), b'{"agentType": "general-purpose", "descr'))
    c.malformed.append(c.put(c.sub(f"agent-{bt}.jsonl"), b'{"broken\nnot json at all\n'))
    c.put(c.sub(f"agent-{bt}.meta.json"), meta_bytes(meta("Bad transcript", tool_use_id=tt)))
    c.agents[bt] = "current"
    c.current(uk, "Unknown layout task.", "OK (fxunknownlayout).", None, rel_dir="teams/t1/")
    run = f"wf_4600{c.n:04d}-0b1"
    wt = c.tool_id()
    c.root.call(wt, "Workflow", {"description": "Bad journal run", "workflow": "fixture-review"})
    c.root.result(wt, [{"type": "text", "text": f"Workflow {run} finished."}], {"runId": run, "status": "completed", "agentCount": 1})
    c.current(wa, "Workflow step: check.", "OK (fxbadjournal).", meta("Check", agent_type="workflow-step", workflowPhase="check"), rel_dir=f"workflows/{run}/")
    c.malformed.append(c.put(c.sub(f"workflows/{run}/journal.jsonl"), b'{"type": "started", "agentId": \nnot json\n'))
    c.root.say("Done.")
    c.done("Bad meta, bad transcript, bad journal, and an unknown layout (subagents/teams/...) (A10).",
           unknown_layouts=[proj(c.sub(f"teams/t1/agent-{uk}.jsonl"))], workflow_runs=[run])

    # P1-03b: /branch forks (audit §3.2). The source goes on after the branch point.
    src = case("branch_source")
    src.root.user("Design the cache (fxbranchsrc1).")
    src.root.say("Use an LRU cache.")
    src.root.user("How big should it be (fxbranchsrc2)?")
    src.root.say("1000 entries.")
    src.root.user("Write it (fxbranchsrc3).")
    src.root.say("Written.")
    src.done("A session that /branch copied after its 4th record; it goes on afterwards (FK2).")
    fork = case("branch_fork")
    point = fork.root.branch_from(src.root, 4)
    fork.root.user("Try a TTL cache instead (fxbranchfork).")
    fork.root.say("A TTL cache needs a clock.")
    fork.done("/branch fork: the first 4 records are copies with forkedFrom {sessionId, messageUuid}; "
              "the fork point is the last messageUuid (FK2).", forked_from=src.session, fork_point=point, copied=4)
    fof = case("branch_fork_of_fork")
    point = fof.root.branch_from(fork.root, 6)
    fof.root.user("Now try no cache at all (fxbranchfof).")
    fof.root.say("Then every read hits the disk.")
    fof.done("A /branch of branch_fork after its 6th record: forkedFrom names branch_fork, not branch_source (FK4).",
             forked_from=fork.session, fork_point=point, copied=6)

    # continued-in (audit §3.3): the record and its target session.
    target = sid(n + 2)
    c = case("continued_in")
    c.root.user("Start the long job (fxcontsrc).")
    c.root.say("Moving this to a background session.")
    c.root.rows.append({"type": "continued-in", "sessionId": c.session, "timestamp": _ts(c.root.tick()),
                        "continuedInSessionId": target})
    c.done("Ends with {type, sessionId, timestamp, continuedInSessionId}: a continued link (FK7).", continued_in=target)
    c = case("continued_in_target")
    assert c.session == target
    c.root.user("Start the long job (fxcontsrc).")
    c.root.say("The long job is running (fxconttarget).")
    c.done("The session that continued_in names; it has no record that points back.", continued_from=sid(n - 1))

    # isFork agents and the side files (audit §3.4, U-m).
    c = case("is_fork_agent")
    c.root.user("Fork a background helper (fxforkroot).")
    c.root.say("A forked agent is working on it.")
    fa, sa, pa = aid(c.n, 1), aid(c.n, 2), aid(c.n, 3)
    c.current(fa, "Fork a background helper (fxforkroot).", "The helper finished (fxforkagent).",
              meta("Background helper", isFork=True))
    st = c.tool_id()
    spawn(c.root, "Agent", st, sa, "Run the release skill.", "Release skill", "current_finished", "Released.")
    c.current(sa, "Run the release skill.", "Released (fxforkskill).", meta("Release skill", tool_use_id=st))
    c.put(c.sub(f"agent-{sa}.forked-skill.json"), meta_bytes({"attributionName": "release", "effort": "medium", "skillName": "release"}))
    c.put(c.sub(f"agent-{sa}.forked-skill.marker.json"), meta_bytes({"forkedSkill": True, "skillName": "release"}))
    pt = c.tool_id()
    spawn(c.root, "Agent", pt, pa, "Outline the docs.", "Outline docs", "current_finished", "Outlined.")
    c.current(pa, "Outline the docs.", "Outlined (fxforkprefix).", meta("Outline docs", tool_use_id=pt))
    c.put(c.sub(f"agent-{pa}.prefix.json"), meta_bytes({"by": "fixture", "outlines": [], "state": "done", "v": 1}))
    c.root.say("Done.")
    c.done("An isFork agent (no call, started with the conversation), an agent with .forked-skill.json and "
           ".forked-skill.marker.json, and one with .prefix.json (U-m, AR5).",
           is_fork=[fa], side_files={sa: ["forked-skill.json", "forked-skill.marker.json"], pa: ["prefix.json"]})

    # Exact nesting keys in metas: parentAgentId, enclosingToolUseId (audit §3.4).
    c = case("nesting_keys")
    c.root.user("Audit the modules (fxnestkeysroot).")
    a, b, d = aid(c.n, 1), aid(c.n, 2), aid(c.n, 3)
    ta, tb, td = c.tool_id(), c.tool_id(), c.tool_id()
    spawn(c.root, "Agent", ta, a, "Audit src/.", "Audit src", "current_finished", "Two modules audited.")
    caller = Transcript(f"{c.name}/{a}", c.session, c.at(10), agent_id=a)
    caller.user("Audit src/.", promptId=_uuid(f"{c.name}/{a}/prompt"))
    spawn(caller, "Agent", tb, b, "Audit src/a.py.", "Audit a", "oldest", "a.py is fine.")
    spawn(caller, "Agent", td, d, "Audit src/b.py.", "Audit b", "oldest", "b.py is fine.")
    caller.say("Two modules audited (fxnestkeyscaller).")
    c.put(c.sub(f"agent-{a}.jsonl"), caller.bytes())
    c.put(c.sub(f"agent-{a}.meta.json"), meta_bytes(meta("Audit src", tool_use_id=ta)))
    c.agents[a] = "current"
    c.current(b, "Audit src/a.py.", "a.py is fine (fxnestkeysb).", meta("Audit a", parentAgentId=a))
    c.current(d, "Audit src/b.py.", "b.py is fine (fxnestkeysd).", meta("Audit b", enclosingToolUseId=td))
    c.root.say("Done.")
    c.done("Nested agents whose only exact evidence is parentAgentId, or enclosingToolUseId (the call in the "
           "caller's transcript); no toolUseId, and the results carry no agentId (§10 P1-05).",
           parents={b: a, d: a})

    live_cases(out, symlinks=symlinks, n=100)
    if big:
        big_cases(out, n=200)


def live_cases(out: Out, *, symlinks: bool, n: int) -> None:
    """The archive cases (AR1-AR4, §9 M7, L1): a live project with every new file kind."""
    c = CCCase(out, "live", n, project=LIVE_PROJECT, cwd=LIVE_CWD)
    c.root.user("Live work (fxliveroot).")
    a, t = aid(n, 1), c.tool_id()
    spawn(c.root, "Agent", t, a, "Live task.", "Live task", "current_finished", "Live done.")
    c.current(a, "Live task.", "Live done (fxliveagent).", meta("Live task", tool_use_id=t))
    run = f"wf_4600{n:04d}-0c1"
    wt = c.tool_id()
    c.root.call(wt, "Workflow", {"description": "Live workflow", "workflow": "fixture-review"})
    c.root.result(wt, [{"type": "text", "text": f"Workflow {run} finished."}], {"runId": run, "status": "completed", "agentCount": 2})
    journal = []
    for i, phase in enumerate(("read", "write")):
        w = aid(n, 10 + i)
        c.current(w, f"Live step {phase}.", f"Live {phase} done (fxlive{phase}).",
                  meta(f"Live {phase}", agent_type="workflow-step", workflowPhase=phase), rel_dir=f"workflows/{run}/")
        journal.append({"type": "started", "agentId": w, "label": f"Live {phase}", "phase": phase, "timestamp": _ts(c.at(20 + i))})
    c.put(c.sub(f"workflows/{run}/journal.jsonl"), jsonl(journal))
    _internal_runs(c, n)
    runs, escaped = [run], []
    if symlinks:
        # A run folder, a journal, and a meta file that resolve outside the project.
        linked_run, journal_run = f"wf_4600{n:04d}-0c2", f"wf_4600{n:04d}-0c3"
        la, ja, ma = aid(n, 20), aid(n, 21), aid(n, 22)
        ot = agent_file(f"live/{la}", c.session, la, "Escaped step.", "Escaped (fxescapedrun).", c.at(30), cwd=LIVE_CWD)
        out.put(f"outside/{linked_run}/agent-{la}.jsonl", ot.bytes())
        out.put(f"outside/{linked_run}/journal.jsonl", jsonl([{"type": "started", "agentId": la, "label": "Escaped", "phase": "x", "timestamp": _ts(c.at(30))}]))
        c.symlinks.append(out.link(proj(c.sub(f"workflows/{linked_run}"), LIVE_PROJECT), f"outside/{linked_run}"))
        c.current(ja, "Step with an escaped journal.", "Done (fxescapedjournalrun).", meta("Journal step", agent_type="workflow-step", workflowPhase="y"), rel_dir=f"workflows/{journal_run}/")
        out.put("outside/journal-escape.jsonl", jsonl([{"type": "started", "agentId": ja, "label": "fxescapedjournal", "phase": "y", "timestamp": _ts(c.at(31))}]))
        c.symlinks.append(out.link(proj(c.sub(f"workflows/{journal_run}/journal.jsonl"), LIVE_PROJECT), "outside/journal-escape.jsonl"))
        c.current(ma, "Task with an escaped meta.", "Done (fxescapedmetaagent).", None)
        out.put("outside/meta-escape.meta.json", meta_bytes(meta("fxescapedmeta")))
        c.symlinks.append(out.link(proj(c.sub(f"agent-{ma}.meta.json"), LIVE_PROJECT), "outside/meta-escape.meta.json"))
        runs += [linked_run, journal_run]
        escaped = [la]
    c.root.say("Done.")
    c.done("Live tree for the archive: current agent, workflow run and journal, internal runs; with links, "
           "a symlinked run folder, journal, and meta that resolve to outside/ (AR1-AR4, M7, L1).",
           workflow_runs=runs, escaped_agents=escaped)


def big_cases(out: Out, *, n: int) -> None:
    """Generated at test time, never checked in (FX3)."""
    c = CCCase(out, "many_agents_295", n)
    c.root.user("Fan out (fxbigroot).")
    for k in range(1, BIG_AGENTS + 1):
        t = tuid(n, k)
        # Five calls per assistant message: a parallel batch shares message.id.
        c.root.call(t, "Agent", agent_input(f"Big task {k}.", f"Big {k}"), msg=f"msg_fxbig{(k - 1) // 5:04d}")
    for k in range(1, BIG_AGENTS + 1):
        a, t = aid(n, k), tuid(n, k)
        c.root.result(t, result_text("current_finished", a, f"Big {k} done."),
                      tool_use_result("current_finished", agent_id=a, prompt=f"Big task {k}.", text=f"Big {k} done.", description=f"Big {k}", session=c.session))
        c.current(a, f"Big task {k}.", f"Big {k} done.", meta(f"Big {k}", tool_use_id=t), tools=0)
    c.root.say("Done.")
    c.done(f"{BIG_AGENTS} agents in one session, in batches of 5 calls per message (P2, C4, H9).", generated=True)

    c = CCCase(out, "long_agent_426", n + 1)
    c.root.user("One long agent (fxlongroot).")
    a, t = aid(n + 1, 1), c.tool_id()
    spawn(c.root, "Agent", t, a, "Walk every file.", "Walk files", "current_finished", "Walked.")
    c.current(a, "Walk every file.", "Walked (fxlongagent).", meta("Walk files", tool_use_id=t), tools=LONG_CALLS)
    c.root.say("Done.")
    c.done(f"One agent with {LONG_CALLS} tool calls (F4, F5, P).", generated=True, tool_calls=LONG_CALLS)


# ---------------------------------------------------------------------------
# Cowork cases (audit §5, U-l)
# ---------------------------------------------------------------------------

CW_T0 = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
# Short names: the inner Claude Code transcripts nest deeply, and a checked-in
# path must stay under 200 characters, or a Windows checkout fails (MAX_PATH).
CW_CWD = "/w"
CW_PROJECT = "-w"
CW_ORG = "cowork/d_f/o_f"


def cw(n: int) -> str:
    return f"46c0e000-0000-4000-8000-{n:012d}"


class Audit:
    """The rows of one Cowork ``audit.jsonl`` (shape of ``fixtures/cowork/``)."""

    def __init__(self, session: str, start: datetime) -> None:
        self.session, self.start, self.n = session, start, 0
        self.rows: list[dict[str, Any]] = []

    def add(self, type_: str, message: dict[str, Any] | None, parent: str | None, **extra: Any) -> None:
        self.n += 1
        row = {"type": type_, "uuid": _uuid(f"cw/{self.session}/{self.n}"), "session_id": self.session,
               "parent_tool_use_id": parent, "message": message,
               "_audit_timestamp": _ts(self.start + timedelta(seconds=self.n)), "_audit_hmac": f"{hash_int(f'{self.session}/{self.n}'):012x}"}
        if message is None:
            del row["message"], row["parent_tool_use_id"]
        if type_ == "user":
            row["client_platform"] = "desktop_app"
        self.rows.append(row | extra)

    def user(self, content: Any, parent: str | None = None) -> None:
        self.add("user", {"role": "user", "content": content}, parent)

    def assistant(self, *blocks: dict[str, Any], parent: str | None = None) -> None:
        self.add("assistant", {"model": MODEL, "id": f"msg_cw{hash_int(f'{self.session}/{self.n + 1}'):016x}",
                               "type": "message", "role": "assistant", "content": list(blocks),
                               "stop_reason": "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn",
                               "usage": {"input_tokens": 50, "output_tokens": 20}}, parent)

    def result(self, tool_id: str, text: str, parent: str | None = None) -> None:
        self.user([{"type": "tool_result", "tool_use_id": tool_id, "content": text, "is_error": False}], parent)

    def subagent(self, tool: str, tool_id: str, prompt: str, reply: str, bash_id: str) -> None:
        """An Agent or Task call, the subagent's rows inline (parent_tool_use_id = the call), and its result."""
        self.assistant({"type": "tool_use", "id": tool_id, "name": tool,
                        "input": agent_input(prompt, prompt.rstrip("."))})
        self.user([{"type": "text", "text": prompt}], tool_id)
        self.assistant({"type": "tool_use", "id": bash_id, "name": "Bash", "input": {"command": "ls docs"}}, parent=tool_id)
        self.result(bash_id, "notes.md\n", tool_id)
        self.assistant({"type": "text", "text": reply}, parent=tool_id)
        self.result(tool_id, reply)


def cowork_cases(out: Out) -> None:
    def session(name: str, k: int, title: str, notes: str, audit: Audit,
                inner: tuple[tuple[str, bytes], ...] = (), **facts: Any) -> None:
        uuid = audit.session
        base = f"{CW_ORG}/local_{uuid}"
        files = [out.put(f"{base}/audit.jsonl", jsonl(audit.rows))]
        sidecar = {"sessionId": f"local_{uuid}", "cliSessionId": cw(100 + k), "cwd": CW_CWD, "processName": "fixture-vm",
                   "createdAt": int(audit.start.timestamp() * 1000), "lastActivityAt": int(audit.start.timestamp() * 1000) + audit.n * 1000,
                   "model": MODEL, "isArchived": False, "title": title}
        files.append(out.put(f"{base}.json", meta_bytes(sidecar)))
        files += [out.put(f"{base}/.claude/projects/{CW_PROJECT}/{rel}", data) for rel, data in inner]
        out.case("cowork", name, files, session=uuid, cli_session=cw(100 + k), notes=notes, **facts)

    # Inline only: an Agent and a Task subagent in audit.jsonl.
    a = Audit(cw(1), CW_T0)
    a.add("system", None, None, subtype="init", cwd=CW_CWD, tools=[], model=MODEL)
    a.user("Sort my notes (fxcwroot).")
    a.subagent("Agent", "toolu_01FXCW000001000001", "Group the notes by topic.", "Three topics (fxcwagent).", "toolu_01FXCW000001000101")
    a.subagent("Task", "toolu_01FXCW000001000002", "Date every note.", "All dated (fxcwtask).", "toolu_01FXCW000001000102")
    a.assistant({"type": "text", "text": "Your notes are sorted."})
    session("cw_inline_subagents", 1, "Fixture Cowork inline subagents",
            "Subagent rows inline in audit.jsonl: parent_tool_use_id names an Agent call and a Task call "
            "in the same file; the main agent's rows have null (CW1, CW2).", a,
            subagents={"toolu_01FXCW000001000001": "Agent", "toolu_01FXCW000001000002": "Task"})

    # Inline rows plus the inner Claude Code transcripts under local_<id>/.claude/projects/.
    a = Audit(cw(2), CW_T0 + timedelta(hours=1))
    call = "toolu_01FXCW000002000001"
    a.user("Draft the newsletter (fxcwinnerroot).")
    a.subagent("Agent", call, "Collect this week's links.", "Five links (fxcwinneragent).", "toolu_01FXCW000002000101")
    a.assistant({"type": "text", "text": "The draft is ready."})
    inner_sid, agent = cw(102), aid(0xC02, 1)
    root = Transcript("cw2/root", inner_sid, CW_T0 + timedelta(hours=1), cwd=CW_CWD)
    root.user("Draft the newsletter (fxcwinnerroot).")
    spawn(root, "Agent", call, agent, "Collect this week's links.", "Collect this week's links", "current_finished",
          "Five links (fxcwinneragent).", project=CW_PROJECT)
    root.say("The draft is ready.")
    sub = agent_file(f"cw2/{agent}", inner_sid, agent, "Collect this week's links.", "Five links (fxcwinneragent).",
                     CW_T0 + timedelta(hours=1, minutes=1), cwd=CW_CWD)
    compact = agent_file("cw2/compact", inner_sid, "acompact-46c0e00000000002",
                         "Your task is to create a detailed summary of the conversation so far.",
                         "<summary>Newsletter draft (fxcwcompact).</summary>", CW_T0 + timedelta(hours=1, minutes=2), cwd=CW_CWD, tools=0)
    session("cw_inner_transcripts", 2, "Fixture Cowork inner transcripts",
            "The same Agent call inline in audit.jsonl and as an inner Claude Code session with a subagent "
            "(meta toolUseId = the call) and an internal run without a meta (CW1, CW3, CW4).", a, (
                (f"{inner_sid}.jsonl", root.bytes()),
                (f"{inner_sid}/subagents/agent-{agent}.jsonl", sub.bytes()),
                (f"{inner_sid}/subagents/agent-{agent}.meta.json", meta_bytes(meta("Collect this week's links", tool_use_id=call))),
                (f"{inner_sid}/subagents/agent-acompact-46c0e00000000002.jsonl", compact.bytes()),
            ), subagents={call: "Agent"}, inner_agents={agent: call}, internal=["acompact-46c0e00000000002"])


# ---------------------------------------------------------------------------
# Codex cases
# ---------------------------------------------------------------------------

CX_T0 = datetime(2026, 11, 26, 10, 0, tzinfo=UTC)
CX_CWD = "/home/fixture/codex-tree"
CX_MODEL = "gpt-5.5-codex"


def cx(n: int) -> str:
    return f"019ac460-0000-7000-8000-0000000046{n:02x}"


CX_ROOT, CX_CHILD, CX_GRANDCHILD = cx(0xA0), cx(0xA1), cx(0xA2)
CX_FORK, CX_FORK_OF_FORK, CX_FORK_AND_SPAWN = cx(0xA3), cx(0xA4), cx(0xA5)
CX_OLD_FORMAT, CX_REVIEW, CX_COMPACT, CX_NO_SPAWN_CALL = cx(0xA6), cx(0xA7), cx(0xA8), cx(0xA9)
CX_ROOT_170, CX_SPAWN_COPIED, CX_REVIEW_170 = cx(0xB0), cx(0xB1), cx(0xB2)
CX_GUARDIAN, CX_GUARDIAN_INTERNAL, CX_MEMORY, CX_MEMORY_INTERNAL = cx(0xB3), cx(0xB4), cx(0xB5), cx(0xB6)


def thread_spawn(parent: str, depth: int, path: str, nickname: str) -> dict[str, Any]:
    return {"subagent": {"thread_spawn": {
        "parent_thread_id": parent, "depth": depth, "agent_path": path,
        "agent_nickname": nickname, "agent_role": "explorer",
    }}}


def spawn_item(item_id: str, sender: str, receivers: list[str], prompt: str, states: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "CollabAgentToolCall", "id": item_id, "tool": "spawn_agent", "status": "completed",
        "sender_thread_id": sender, "receiver_thread_ids": receivers, "receiver_agents": [],
        "prompt": prompt, "model": CX_MODEL, "agents_states": states,
    }


def cx_rollout(tid: str, started: datetime, user: str, reply: str, *, items: tuple[dict[str, Any], ...] = (),
               forked_from: str | None = None, **meta_kw: Any) -> list[dict[str, Any] | str]:
    s = lambda k: started + timedelta(seconds=k)
    turn = f"turn-{tid[-4:]}"
    first = cf.session_meta(started, tid, cwd=CX_CWD, history_mode="paginated", **meta_kw)
    if forked_from is not None:
        first["payload"]["forked_from_id"] = forked_from
    lines: list[dict[str, Any] | str] = [
        first,
        cf.turn_context(s(1), turn, cwd=CX_CWD, model=CX_MODEL),
        cf.item_completed(s(2), tid, turn, cf.user_message_item(f"item-{tid[-4:]}-user", user)),
    ]
    lines += [cf.item_completed(s(3 + i), tid, turn, item) for i, item in enumerate(items)]
    lines.append(cf.item_completed(s(3 + len(items)), tid, turn, cf.agent_message_item(f"item-{tid[-4:]}-reply", reply)))
    return lines


def codex_cases(out: Out) -> None:
    def write(name: str, tid: str, minutes: int, notes: str, lines: list[dict[str, Any] | str], **facts: Any) -> None:
        started = CX_T0 + timedelta(minutes=minutes)
        rel = cf.rollout_path(Path("codex"), started, tid).as_posix()
        out.put(rel, jsonl(lines))
        out.case("codex", name, [rel], thread=tid, notes=notes, **facts)

    p_child, p_grand, p_both, p_old = (
        "Find every caller of parse() (fxcxchild).", "Read src/parse.py (fxcxgrand).",
        "Review the lexer (fxcxboth).", "List the tests (fxcxold).",
    )
    write("cx_root", CX_ROOT, 0, "Root thread; spawn_agent items name CHILD, FORK_AND_SPAWN (stored running), OLD_FORMAT (CX1, CX2, CX5).",
          cx_rollout(CX_ROOT, CX_T0, "Refactor the parser (fxcxroot).", "The refactor is planned.", items=(
              spawn_item("item-a0-spawn1", CX_ROOT, [CX_CHILD], p_child, {CX_CHILD: {"completed": "parse() has 3 callers."}}),
              spawn_item("item-a0-spawn2", CX_ROOT, [CX_FORK_AND_SPAWN], p_both, {CX_FORK_AND_SPAWN: "running"}),
              spawn_item("item-a0-spawn3", CX_ROOT, [CX_OLD_FORMAT], p_old, {CX_OLD_FORMAT: {"completed": "12 tests."}}),
          )), kind="root")
    write("cx_child", CX_CHILD, 1, "thread_spawn child of ROOT; spawns GRANDCHILD (CX1, CX2).",
          cx_rollout(CX_CHILD, CX_T0 + timedelta(minutes=1), p_child, "parse() has 3 callers.", items=(
              spawn_item("item-a1-spawn1", CX_CHILD, [CX_GRANDCHILD], p_grand, {CX_GRANDCHILD: {"completed": "Read it."}}),
          ), source=thread_spawn(CX_ROOT, 1, "/root/scout", "Scout"), thread_source="subagent", agent_nickname="Scout"),
          kind="subagent", parent=CX_ROOT)
    write("cx_grandchild", CX_GRANDCHILD, 2, "thread_spawn child of CHILD: its caller is CHILD, not ROOT (CX2).",
          cx_rollout(CX_GRANDCHILD, CX_T0 + timedelta(minutes=2), p_grand, "Read it.",
                     source=thread_spawn(CX_CHILD, 2, "/root/scout/digger", "Digger"), thread_source="subagent", agent_nickname="Digger"),
          kind="subagent", parent=CX_CHILD)
    write("cx_fork", CX_FORK, 3, "forked_from_id ROOT and nothing else: a fork, never a subagent (FK1, H5).",
          cx_rollout(CX_FORK, CX_T0 + timedelta(minutes=3), "Try another approach (fxcxfork).", "Tried it.", forked_from=CX_ROOT),
          kind="fork", parent=CX_ROOT)
    write("cx_fork_of_fork", CX_FORK_OF_FORK, 4, "forked_from_id FORK: a fork chain (FK4).",
          cx_rollout(CX_FORK_OF_FORK, CX_T0 + timedelta(minutes=4), "Try a third approach (fxcxforkfork).", "Tried it too.", forked_from=CX_FORK),
          kind="fork", parent=CX_FORK)
    write("cx_fork_and_spawn", CX_FORK_AND_SPAWN, 5, "Both forked_from_id and thread_spawn (ROOT): spawn evidence present, so a subagent under H5; stored state running (H5, CX5).",
          cx_rollout(CX_FORK_AND_SPAWN, CX_T0 + timedelta(minutes=5), p_both, "Reviewing.", forked_from=CX_ROOT,
                     source=thread_spawn(CX_ROOT, 1, "/root/reviewer", "Reviewer"), thread_source="subagent", agent_nickname="Reviewer"),
          kind="subagent", parent=CX_ROOT)
    write("cx_old_format", CX_OLD_FORMAT, 6, "Old format: thread_source subagent plus a top-level parent_thread_id, no thread_spawn (H5).",
          cx_rollout(CX_OLD_FORMAT, CX_T0 + timedelta(minutes=6), p_old, "12 tests.", thread_source="subagent", parent_thread_id=CX_ROOT),
          kind="subagent", parent=CX_ROOT)
    write("cx_review", CX_REVIEW, 7, "source.subagent review: a list row, searchable as on main (Q3).",
          cx_rollout(CX_REVIEW, CX_T0 + timedelta(minutes=7), "Review the uncommitted changes (fxcxreview).", "Two findings.",
                     source={"subagent": "review"}, thread_source="subagent"), kind="review")
    write("cx_compact", CX_COMPACT, 8, "source.subagent compact: an internal run (U-d, U-f).",
          cx_rollout(CX_COMPACT, CX_T0 + timedelta(minutes=8), "Summarize the thread so far (fxcxcompact).", "Summary: parser refactor.",
                     source={"subagent": "compact"}, thread_source="subagent"), kind="compact")
    write("cx_no_spawn_call", CX_NO_SPAWN_CALL, 9, "thread_spawn child of ROOT that no spawn_agent item names, and no prompt matches: unresolved (CX2).",
          cx_rollout(CX_NO_SPAWN_CALL, CX_T0 + timedelta(minutes=9), "An unannounced task (fxcxnospawn).", "Done.",
                     source=thread_spawn(CX_ROOT, 1, "/root/ghost", "Ghost"), thread_source="subagent", agent_nickname="Ghost"),
          kind="subagent", parent=CX_ROOT)

    # P1-03b: the v0.170.0 shapes (audit §2.1-§2.3, plan §10): a second root, a spawned child
    # with copied history, and review, guardian, and memory-consolidation threads that name
    # their spawning thread (parent_thread_id) and their root (session_id).
    t = lambda m: CX_T0 + timedelta(minutes=m)
    p_copied = "Audit the error paths (fxcxcopied)."
    root_lines = cx_rollout(CX_ROOT_170, t(10), "Harden the parser (fxcxroot170).", "Hardening is planned.", items=(
        spawn_item("item-b0-spawn1", CX_ROOT_170, [CX_SPAWN_COPIED], p_copied, {CX_SPAWN_COPIED: {"completed": "Two error paths."}}),
    ))
    write("cx_root_170", CX_ROOT_170, 10, "Root of the v0.170.0 threads; one spawn_agent item names SPAWN_COPIED.",
          root_lines, kind="root")

    root_turn, own_turn = f"turn-{CX_ROOT_170[-4:]}", f"turn-{CX_SPAWN_COPIED[-4:]}"

    def started(when: datetime, turn: str, parent: str | None) -> dict[str, Any]:
        return cf.rollout_line(when, "event_msg", {"type": "task_started", "turn_id": turn, "turn_attribution": {
            "turn_id": turn, "turn_trigger": "exec", "parent_turn_id": parent,
            "initiating_agent_path": "/root" if parent else None, "root_turn_id": root_turn}})

    own = cx_rollout(CX_SPAWN_COPIED, t(11), p_copied, "Two error paths.", forked_from=CX_ROOT_170,
                     source=thread_spawn(CX_ROOT_170, 1, "/root/auditor", "Auditor"), thread_source="subagent", agent_nickname="Auditor")
    copied = [root_lines[0], started(t(10), root_turn, None), *root_lines[1:3]]
    own[0]["payload"] |= {"forked_from_ordinal_exclusive": len(copied), "session_id": CX_ROOT_170}  # type: ignore[index]
    write("cx_spawn_copied_history", CX_SPAWN_COPIED, 11,
          "thread_spawn child of ROOT_170 whose file starts with a copy of the root's meta and first turn: "
          "forked_from_id too, so a subagent, not a fork (plan §10 H5); its own turn starts at the "
          "task_started with parent_turn_id.",
          [own[0], *copied, started(t(11), own_turn, root_turn), *own[1:]],
          kind="subagent", parent=CX_ROOT_170, copied_records=len(copied))

    def linked(name: str, tid: str, minutes: int, notes: str, user: str, reply: str, source: Any,
               thread_source: str, parent: str) -> None:
        lines = cx_rollout(tid, t(minutes), user, reply, source=source, thread_source=thread_source, parent_thread_id=parent)
        lines[0]["payload"]["session_id"] = CX_ROOT_170  # type: ignore[index]
        kind = "review" if source == {"subagent": "review"} else thread_source
        write(name, tid, minutes, notes, lines, kind=kind, parent=parent, root=CX_ROOT_170)

    linked("cx_review_170", CX_REVIEW_170, 12, "/review: source subagent review, thread_source subagent, parent_thread_id "
           "and session_id ROOT_170: a row that also shows under its parent (U-k).",
           "Review the parser changes (fxcxreview170).", "One finding.", {"subagent": "review"}, "subagent", CX_ROOT_170)
    linked("cx_guardian_review", CX_GUARDIAN, 13, "Guardian reviewer spawned by SPAWN_COPIED: source subagent other guardian, "
           "thread_source guardian_review; parent SPAWN_COPIED, root ROOT_170 (U-j, U-k).",
           "Check the command make clean (fxcxguardian).", "Approved.", {"subagent": {"other": "guardian"}},
           "guardian_review", CX_SPAWN_COPIED)
    linked("cx_guardian_internal", CX_GUARDIAN_INTERNAL, 14, "Guardian with source internal guardian, the other form (U-j).",
           "Check the command git push (fxcxguardianint).", "Denied.", {"internal": "guardian"}, "guardian_review", CX_ROOT_170)
    linked("cx_memory_consolidation", CX_MEMORY, 15, "Memories: source subagent memory_consolidation, thread_source "
           "memory_consolidation, parent ROOT_170 (U-j, U-k).", "Consolidate the memories (fxcxmemory).", "Stored 3 facts.",
           {"subagent": "memory_consolidation"}, "memory_consolidation", CX_ROOT_170)
    linked("cx_memory_internal", CX_MEMORY_INTERNAL, 16, "Memories with source internal memory_consolidation, the other form (U-j).",
           "Consolidate the memories again (fxcxmemoryint).", "Stored 1 fact.", {"internal": "memory_consolidation"},
           "memory_consolidation", CX_ROOT_170)


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def build(*, big: bool = True, symlinks: bool = True) -> Out:
    """Every file in memory. The same arguments give the same bytes."""
    out = Out()
    cc_cases(out, big=big, symlinks=symlinks)
    codex_cases(out)
    cowork_cases(out)
    for tree, cases in out.cases.items():
        out.put(f"{tree}/cases.json", (json.dumps(cases, indent=2, sort_keys=True) + "\n").encode())
    return out


def write(dest: Path, *, big: bool = True, symlinks: bool = True) -> bool:
    """Write the trees under ``dest``; False when the OS could not make a link."""
    out = build(big=big, symlinks=symlinks)
    for rel, data in out.files.items():
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    made = True
    for rel, target in out.links.items():
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            # Path() gives the OS's separators: a "/" target may not resolve on Windows.
            path.symlink_to(Path(target), target_is_directory=(path.parent / target).is_dir())
        except (OSError, NotImplementedError):
            made = False  # e.g. Windows without the symlink privilege
    return made


def write_checked_in() -> None:
    out = build(big=False, symlinks=False)
    for tree, folder in CHECKED_IN.items():
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        (folder / ".gitattributes").write_bytes(GITATTRIBUTES)
        for rel, data in out.files.items():
            if rel.startswith(f"{tree}/"):
                path = folder / rel.removeprefix(f"{tree}/")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--out", type=Path, help="a new or empty folder for claude/, codex/, outside/")
    group.add_argument("--fixtures", action="store_true", help="rewrite the checked-in small set")
    args = parser.parse_args(argv)
    if args.fixtures:
        write_checked_in()
        print(f"wrote {', '.join(str(p) for p in CHECKED_IN.values())}")
        return 0
    dest: Path = args.out
    if dest.exists() and any(dest.iterdir()):
        parser.error(f"{dest} is not empty")
    made = write(dest)
    print(f"CLAUDE_DIR={dest / 'claude'}\nCODEX_HOME={dest / 'codex'}")
    if not made:
        print("warning: this OS made no symlinks; the symlink cases are missing", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
