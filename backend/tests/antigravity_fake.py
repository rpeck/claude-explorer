"""Builder for synthetic Google Antigravity homes (issue #170, plan §3 and §7).

Tests never read a real ``~/.gemini`` (plan A12). This module writes small
fake homes instead. The shapes (keys, types, enum values, wrappers, and file
layout) follow the recordings of the real CLI 1.5.30 (2026-12-17) and of
``Antigravity.app`` 2.40.0 and ``Antigravity IDE.app`` 2.10.0 (2026-12-18).
All text is new and synthetic.

``build_antigravity_home(root, kind)`` writes the CLI home
(``root/antigravity-cli``) or the desktop home (``root/antigravity``), so
``root`` plays ``~/.gemini``. The constants below name each case's
conversation id; ``ALL_CLI`` and ``ALL_DESKTOP`` list them per home. The
record helpers (``user_input``, ``planner``, ``result``, ...) and the writers
(``write_conversation``, ``write_summaries_db``, ...) let a test build extra
conversations.

A home, as recorded::

    conversation_summaries.db                 one row per conversation
    conversations/<id>.db                     steps as protobuf blobs (never parsed)
    conversations/<id>.pb                     an older IDE's conversation, no step log (G8b)
    brain/<id>/.system_generated/
        logs/transcript_full.jsonl            one JSON object per step
        logs/transcript.jsonl                 the same steps; long content cut,
                                              tool-call args JSON-encoded as strings
        steps/<n>/output.txt                  the output of a tool step
        subagents/<child id>.json             the parent's record of a subagent
        messages/<message id>.json            a message to this conversation
        messages/read.json                    {message id: true}
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

Kind = Literal["cli", "desktop"]

#: The folder name of each home under ``~/.gemini``. A summary row's
#: ``app_data_dir`` is the name of the home that wrote it.
HOME_NAMES: dict[str, str] = {"cli": "antigravity-cli", "desktop": "antigravity"}

STEP_TYPES = ("USER_INPUT", "PLANNER_RESPONSE", "SYSTEM_MESSAGE", "GENERIC", "CHECKPOINT")
STEP_SOURCES = ("USER_EXPLICIT", "MODEL", "SYSTEM")
STEP_STATUSES = ("DONE", "RUNNING", "CANCELED", "ERROR")
KNOWN_TOOLS = (
    "run_command", "write_file", "read_file", "call_mcp_tool",
    "ask_question", "invoke_subagent", "send_message", "manage_subagents",
)

MODEL = "gemini-4-neon-high"
#: ``transcript.jsonl`` cuts a longer ``content`` to about this many characters.
TRUNCATE_AT = 4000
#: A synthetic stand-in for the protobuf blob that Explorer never parses.
RAW_SUMMARY = b"\x0a\x08fake-row\x12\x04\x08\x01\x10\x02"
ZERO_TIME = "0001-01-01 00:00:00+00:00"
CLI_PROJECT = "default-cli-project"
NO_PROJECT = "outside-of-project"


def _cid(n: int) -> str:
    return f"a6000000-0000-4000-8000-{n:012x}"


# ---------------------------------------------------------------------------
# The cases. CLI home first.
# ---------------------------------------------------------------------------

#: One user input and one reply.
PLAIN = _cid(0x101)
#: ``write_file`` and ``run_command``, each with its result step.
TOOLS = _cid(0x102)
#: ``run_command`` that exits with code 1.
FAILED = _cid(0x103)
#: A long command output: ``transcript.jsonl`` cuts it and sets
#: ``truncated_fields``; ``steps/2/output.txt`` holds it whole.
LONG = _cid(0x104)
#: Starts ``CHILD`` with ``invoke_subagent``, gets its message, then a second turn.
PARENT = _cid(0x105)
#: A subagent of ``PARENT``: starts with a ``SYSTEM_MESSAGE``, reports with ``send_message``.
CHILD = _cid(0x106)
#: The model never answered: only the ``USER_INPUT`` step.
TIMEOUT = _cid(0x107)
#: Removed with ``agy conversations clean``: ``brain/`` stays, the summary row
#: and ``conversations/<id>.db`` are gone.
CLEANED = _cid(0x108)
#: A damaged line (not JSON) in the middle, and a last line with no newline,
#: in both transcripts.
DAMAGED = _cid(0x109)
#: A step whose ``type`` is not one of ``STEP_TYPES``, and a tool name that is
#: not one of ``KNOWN_TOOLS``.
UNKNOWN_TYPE = _cid(0x10A)
#: Only the summary database names it: no ``brain/`` folder, no ``.db``.
SUMMARY_ONLY = _cid(0x10B)

# The desktop home (``~/.gemini/antigravity``, shared by both desktop apps).

#: ``Antigravity.app``: no workspace (``project_id`` "outside-of-project"), the
#: folder only as an ``@[<path>]`` mention; a ``read_file`` that fails (status
#: ``ERROR`` with ``error``).
NO_WORKSPACE = _cid(0x201)
#: Stop during the reply: a ``PLANNER_RESPONSE`` with status ``CANCELED``,
#: thinking, and no text.
CANCELED = _cid(0x202)
#: ``Antigravity IDE.app``: a workspace and a project UUID; a cut long output;
#: a subagent; and a last ``USER_INPUT`` with no reply (Stop before the reply).
DESKTOP_PARENT = _cid(0x203)
#: The subagent of ``DESKTOP_PARENT``.
DESKTOP_CHILD = _cid(0x204)

ALL_CLI = (PLAIN, TOOLS, FAILED, LONG, PARENT, CHILD, TIMEOUT, CLEANED, DAMAGED, UNKNOWN_TYPE, SUMMARY_ONLY)
ALL_DESKTOP = (NO_WORKSPACE, CANCELED, DESKTOP_PARENT, DESKTOP_CHILD)

#: The ``project_id`` of the IDE conversations.
DESKTOP_PROJECT = _cid(0x2FF)

UNKNOWN_STEP_TYPE = "FUTURE_STEP_KIND"
UNKNOWN_TOOL = "open_browser_tab"

# Message ids (``messages/<id>.json``).
MSG_TO_CHILD = _cid(0x301)
MSG_TO_PARENT = _cid(0x302)
MSG_NOTICE = _cid(0x303)
MSG_TO_DESKTOP_CHILD = _cid(0x304)
MSG_TO_DESKTOP_PARENT = _cid(0x305)

CLI_WORK = "/home/fixture/garden"
DESKTOP_WORK = "/home/fixture/orchard"
SETTINGS_CHANGE = (
    "The user changed setting `Model Selection` from None to Gemini 4 Neon (High). "
    "No need to comment on this change if the user doesn't ask about it. If reporting "
    "what model you are, please use a human readable name instead of the exact string."
)
SYSTEM_PREAMBLE = (
    "The following is a <SYSTEM_MESSAGE> not actually sent by the user. It is provided "
    "by the system as important information to pay attention to."
)
SANDBOX_NOTE = (
    "There were sandbox errors that may or may not be related to the failure. If you "
    "think the failure is because of running in the sandbox, you can run the command "
    "again with `BypassSandbox` set to true to request explicit user permission."
)
#: A damaged line: a step cut in the middle.
DAMAGED_LINE = '{"step_index":2,"source":"MODEL","type":"PLANNER_RES'
#: The last line with no newline: Antigravity is still writing it.
PARTIAL_LINE = '{"step_index":5,"source":"MODEL","type":"PLANNER_RESPONSE","status":"DO'


# ---------------------------------------------------------------------------
# Time formats
# ---------------------------------------------------------------------------

_LOCAL = timedelta(hours=-8)


def step_time(when: datetime) -> str:
    """``created_at`` of a step: whole seconds, UTC, ``Z``."""
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_time(when: datetime) -> str:
    """The local times in a result header and in ``<ADDITIONAL_METADATA>``."""
    return (when.astimezone(UTC) + _LOCAL).strftime("%Y-%m-%dT%H:%M:%S") + "-08:00"


def message_time(when: datetime) -> str:
    """``timestamp`` of a message file: microseconds, UTC, ``Z``."""
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def row_time(when: datetime) -> str:
    """A datetime column of the summary database."""
    return when.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f+00:00")


# ---------------------------------------------------------------------------
# Steps (one transcript line each)
# ---------------------------------------------------------------------------


def step(index: int, type_: str, source: str, status: str, at: datetime, **fields: Any) -> dict[str, Any]:
    """A transcript line, with the keys in the recorded order."""
    out: dict[str, Any] = {"step_index": index, "source": source, "type": type_, "status": status}
    for key in ("error", "exit_code"):
        if key in fields:
            out[key] = fields.pop(key)
    out["created_at"] = step_time(at)
    out.update(fields)
    return out


def user_request(request: str, at: datetime, *, settings_change: bool = False, mentions: tuple[str, ...] = ()) -> str:
    """The wrapped text of a ``USER_INPUT`` step."""
    meta = f"The current local time is: {local_time(at)}."
    if mentions:
        meta += (
            "\n\nThe user has mentioned some items in the form @[ITEM]. Here is extra information "
            "about the items that were mentioned by the user, in the order that they appear:\n"
        )
        meta += "".join(f"\n@[{m}] is a [File]:\n{m}" for m in mentions)
    text = f"<USER_REQUEST>\n{request}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\n{meta}\n</ADDITIONAL_METADATA>"
    if settings_change:
        text += f"\n<USER_SETTINGS_CHANGE>\n{SETTINGS_CHANGE}\n</USER_SETTINGS_CHANGE>"
    return text


def user_input(index: int, at: datetime, request: str, **wrap: Any) -> dict[str, Any]:
    return step(index, "USER_INPUT", "USER_EXPLICIT", "DONE", at, content=user_request(request, at, **wrap))


def tool_call(name: str, **args: Any) -> dict[str, Any]:
    return {"name": name, "args": args}


def planner(
    index: int,
    at: datetime,
    *,
    content: str | None = None,
    thinking: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    status: str = "DONE",
    tokens: tuple[int, int, int] = (2400, 8300, 60),
) -> dict[str, Any]:
    """A ``PLANNER_RESPONSE``: tokens are (input, cache read, output)."""
    fields: dict[str, Any] = {
        "model": MODEL, "input_tokens": tokens[0], "cache_read_tokens": tokens[1], "output_tokens": tokens[2],
    }
    if thinking is not None:
        fields["thinking"] = thinking
    if content is not None:
        fields["content"] = content
    if tool_calls is not None:
        fields["tool_calls"] = tool_calls
    return step(index, "PLANNER_RESPONSE", "MODEL", status, at, **fields)


def result(
    index: int,
    at: datetime,
    body: str,
    *,
    exit_code: int | None = None,
    error: str | None = None,
    seconds: int = 1,
) -> dict[str, Any]:
    """A ``GENERIC`` tool-result step; the content starts with the two time lines."""
    head = f"Created At: {local_time(at)}\nCompleted At: {local_time(at + timedelta(seconds=seconds))}\n"
    fields: dict[str, Any] = {"content": head + body}
    if exit_code is not None:
        fields["exit_code"] = exit_code
    if error is not None:
        fields["error"] = error
    return step(index, "GENERIC", "MODEL", "ERROR" if error is not None else "DONE", at, **fields)


def command_body(exit_code: int, output: str, *, sandbox: bool = False) -> str:
    note = f"\n\n{SANDBOX_NOTE}" if sandbox else ""
    return f"Command exited with code {exit_code}.{note}\n\nCommand output:\n{output}"


def system_message(index: int, at: datetime, sender: str, text: str, priority: str = "MESSAGE_PRIORITY_HIGH") -> dict[str, Any]:
    body = f"[Message] timestamp={step_time(at)} sender={sender} priority={priority} content={text}"
    return step(
        index, "SYSTEM_MESSAGE", "SYSTEM", "DONE", at,
        content=f"{SYSTEM_PREAMBLE}\n\n<SYSTEM_MESSAGE>\n{body}\n</SYSTEM_MESSAGE>",
    )


def subagent_created(home: Path, child: str, workspace: str | None) -> str:
    """The body of the result of ``invoke_subagent``."""
    info: dict[str, Any] = {
        "conversationId": child,
        "logAbsoluteUri": f"file://{home.as_posix()}/brain/{child}/.system_generated/logs/transcript.jsonl",
    }
    if workspace:
        info["workspaceUris"] = [f"file://{workspace}"]
    return (
        "Created the following subagent:\n" + json.dumps(info, indent=2)
        + "\nThe subagent will send you a message when it has completed its task or requires "
        "guidance. There is no need to poll for its response."
    )


# ---------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------


def system_dir(home: Path, conv: str) -> Path:
    return home / "brain" / conv / ".system_generated"


def encode_lines(lines: list[dict[str, Any] | str], *, final_newline: bool = True) -> bytes:
    """One JSON object per line. A ``str`` is written as is (a damaged line)."""
    text = "\n".join(
        line if isinstance(line, str) else json.dumps(line, separators=(",", ":"), ensure_ascii=False)
        for line in lines
    )
    return (text + ("\n" if final_newline else "")).encode("utf-8")


def short_form(line: dict[str, Any] | str) -> dict[str, Any] | str:
    """The ``transcript.jsonl`` form of a step: args as JSON strings, long content cut."""
    if isinstance(line, str):
        return line
    out = dict(line)
    if "tool_calls" in out:
        out["tool_calls"] = [
            {**c, "args": {k: json.dumps(v, ensure_ascii=False) for k, v in c.get("args", {}).items()}}
            for c in out["tool_calls"]
        ]
    if isinstance(out.get("content"), str) and len(out["content"]) > TRUNCATE_AT:
        out["content"] = out["content"][:TRUNCATE_AT]
        out["truncated_fields"] = ["content"]
    return out


def write_conversation(
    home: Path,
    conv: str,
    lines: list[dict[str, Any] | str],
    *,
    outputs: dict[int, str] | None = None,
    final_newline: bool = True,
    db: bool = True,
) -> Path:
    """Write both transcripts, the step outputs, and ``conversations/<id>.db``.

    ``outputs`` maps a step index to its ``steps/<n>/output.txt``. With
    ``final_newline=False`` the last line of both transcripts has no newline.
    """
    logs = system_dir(home, conv) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "transcript_full.jsonl").write_bytes(encode_lines(lines, final_newline=final_newline))
    (logs / "transcript.jsonl").write_bytes(
        encode_lines([short_form(x) for x in lines], final_newline=final_newline)
    )
    for n, text in (outputs or {}).items():
        out = system_dir(home, conv) / "steps" / str(n) / "output.txt"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(text.encode("utf-8"))
    if db:
        write_steps_db(home, conv, [x for x in lines if isinstance(x, dict)])
    return logs


def write_steps_db(home: Path, conv: str, steps: list[dict[str, Any]]) -> Path:
    """``conversations/<id>.db``: one opaque blob per step (Explorer never parses it, A2)."""
    path = home / "conversations" / f"{conv}.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE steps (step_index INTEGER PRIMARY KEY, step_payload BLOB)")
        conn.executemany(
            "INSERT INTO steps VALUES (?, ?)",
            [(s["step_index"], b"\x0a\x02" + str(s["step_index"]).encode()) for s in steps],
        )
        conn.commit()
    finally:
        conn.close()
    return path


def write_subagent(home: Path, parent: str, child: str, role: str, spawn_step: int, workspace: str | None) -> Path:
    record: dict[str, Any] = {
        "conversationId": child,
        "subagentDescriptor": {"typeName": "self", "role": role},
        "state": "SUBAGENT_STATE_ALIVE",
        "spawnStepIndex": spawn_step,
    }
    if workspace:
        record["workspaceUris"] = [f"file://{workspace}"]
    path = system_dir(home, parent) / "subagents" / f"{child}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(json.dumps(record, separators=(",", ":")).encode())
    return path


def agent_message(
    msg_id: str, *, sender: str, recipient: str, at: datetime, title: str, content: str,
    tool: str, args: dict[str, Any], step_index: int, root: str,
) -> dict[str, Any]:
    """A message that a tool call sent (``invoke_subagent`` or ``send_message``)."""
    return {
        "id": msg_id,
        "recipient": recipient,
        "sender": sender,
        "priority": "MESSAGE_PRIORITY_HIGH",
        "timestamp": message_time(at),
        "renderDetails": {"messageTitle": title},
        "content": content,
        "sourceMetadata": {
            "tool": {
                "conversationId": sender,
                "stepIndex": step_index,
                "toolCall": {
                    "id": f"call_{msg_id[-6:]}",
                    "name": tool,
                    "argumentsJson": json.dumps(args, separators=(",", ":")),
                    "thinkingSignature": "c3ludGhldGljLXNpZ25hdHVyZQ==",
                },
            },
            "conversationId": sender,
            "stepIndex": step_index,
            "rootConversationId": root,
            "contentKind": "CONTENT_KIND_CONVERSATION",
        },
    }


def notice_message(msg_id: str, *, recipient: str, at: datetime, content: str) -> dict[str, Any]:
    """A system notice: hidden from the user, no render details."""
    return {
        "id": msg_id, "recipient": recipient, "sender": "system", "priority": "MESSAGE_PRIORITY_LOW",
        "timestamp": message_time(at), "hideFromUser": True, "content": content,
    }


def write_messages(home: Path, conv: str, messages: list[dict[str, Any]]) -> Path:
    """``messages/<id>.json`` for each message to ``conv``, and ``read.json``."""
    folder = system_dir(home, conv) / "messages"
    folder.mkdir(parents=True, exist_ok=True)
    for m in messages:
        (folder / f"{m['id']}.json").write_bytes(json.dumps(m, separators=(",", ":")).encode())
    (folder / "read.json").write_bytes(json.dumps({m["id"]: True for m in messages}, separators=(",", ":")).encode())
    return folder


# ---------------------------------------------------------------------------
# conversation_summaries.db
# ---------------------------------------------------------------------------

#: The schema as recorded (``sqlite_master.sql``, in order). The CLI and the
#: desktop recordings gave the same text. The ``conversations_fts_*`` shadow
#: tables are listed for the shape tests; FTS5 creates them itself.
SUMMARIES_SCHEMA: tuple[str, ...] = (
    ('CREATE TABLE `conversation_summaries` (`conversation_id` text,`title` text NOT NULL DEFAULT "",'
     '`preview` text NOT NULL DEFAULT "",`step_count` integer NOT NULL DEFAULT 0,'
     '`last_modified_time` datetime NOT NULL,`workspace_uris` text NOT NULL,'
     '`status` text NOT NULL DEFAULT "",`source` text NOT NULL DEFAULT "",'
     '`project_id` text NOT NULL DEFAULT "",`agent_name` text NOT NULL DEFAULT "",'
     '`parent_conversation_id` text NOT NULL DEFAULT "",`nesting_depth` integer NOT NULL DEFAULT 0,'
     '`battle_id` text NOT NULL DEFAULT "",`winning_conversation_id` text NOT NULL DEFAULT "",'
     '`not_fully_idle` numeric NOT NULL DEFAULT false,`killed` numeric NOT NULL DEFAULT false,'
     '`last_user_input_time` datetime NOT NULL,`last_user_input_step_index` integer NOT NULL DEFAULT -1,'
     '`app_data_dir` text NOT NULL DEFAULT "",`raw_summary` blob,`group_id` text NOT NULL DEFAULT "",'
     "PRIMARY KEY (`conversation_id`))"),
    ("CREATE INDEX `idx_conversation_summaries_last_user_input_time` ON "
     "`conversation_summaries`(`last_user_input_time`)"),
    ("CREATE INDEX `idx_conversation_summaries_last_modified_time` ON "
     "`conversation_summaries`(`last_modified_time`)"),
    "CREATE TABLE search_schema_version (\n\t\t\tversion INTEGER PRIMARY KEY\n\t\t)",
    ("CREATE VIRTUAL TABLE conversations_fts USING fts5(\n"
     "\t\t\tconversation_id UNINDEXED,\n\t\t\tchunk_index UNINDEXED,\n\t\t\tchunk_first_step UNINDEXED,\n"
     "\t\t\tchunk_last_step UNINDEXED,\n\t\t\tlast_modified_time UNINDEXED,\n\t\t\tstep_count UNINDEXED,\n"
     "\t\t\tlast_step_created_at UNINDEXED,\n\t\t\tarchived UNINDEXED,\n"
     "\t\t\tuser_step_byte_offsets UNINDEXED,\n\t\t\tagent_step_byte_offsets UNINDEXED,\n"
     "\t\t\ttitle,\n\t\t\tworkspace,\n\t\t\tproject,\n\t\t\tuser_body,\n\t\t\tagent_body,\n"
     "\t\t\ttokenize = 'unicode61 remove_diacritics 2',\n\t\t\tprefix = '1 2 3'\n\t\t)"),
    "CREATE TABLE 'conversations_fts_data'(id INTEGER PRIMARY KEY, block BLOB)",
    "CREATE TABLE 'conversations_fts_idx'(segid, term, pgno, PRIMARY KEY(segid, term)) WITHOUT ROWID",
    ("CREATE TABLE 'conversations_fts_content'(id INTEGER PRIMARY KEY, c0, c1, c2, c3, c4, c5, c6, c7, "
     "c8, c9, c10, c11, c12, c13, c14)"),
    "CREATE TABLE 'conversations_fts_docsize'(id INTEGER PRIMARY KEY, sz BLOB)",
    "CREATE TABLE 'conversations_fts_config'(k PRIMARY KEY, v) WITHOUT ROWID",
    "CREATE TABLE conversation_parents (conversation_id TEXT PRIMARY KEY, parent_id TEXT NOT NULL) WITHOUT ROWID",
)

SUMMARY_COLUMNS = (
    "conversation_id", "title", "preview", "step_count", "last_modified_time", "workspace_uris",
    "status", "source", "project_id", "agent_name", "parent_conversation_id", "nesting_depth",
    "battle_id", "winning_conversation_id", "not_fully_idle", "killed", "last_user_input_time",
    "last_user_input_step_index", "app_data_dir", "raw_summary", "group_id",
)


def summary_row(
    conv: str,
    lines: list[dict[str, Any] | str],
    *,
    app_data_dir: str,
    workspace: str | None,
    project_id: str,
    title: str = "",
    preview: str | None = None,
    parent: str = "",
) -> dict[str, Any]:
    """A summary row whose counts and times come from the conversation's steps."""
    steps = [x for x in lines if isinstance(x, dict)]
    inputs = [s for s in steps if s.get("type") == "USER_INPUT"]
    first_request = ""
    if inputs:
        text = inputs[0]["content"]
        first_request = text[len("<USER_REQUEST>\n"): text.index("\n</USER_REQUEST>")]
    last = max(datetime.strptime(s["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) for s in steps)
    last_input = inputs[-1] if inputs else None
    return {
        "conversation_id": conv,
        "title": title,
        "preview": (title or first_request) if preview is None else preview,
        "step_count": len(steps),
        "last_modified_time": row_time(last + timedelta(seconds=3, microseconds=512000)),
        "workspace_uris": json.dumps([f"file://{workspace}"]) if workspace else "",
        "status": "CASCADE_RUN_STATUS_IDLE",
        "source": "",
        "project_id": project_id,
        "agent_name": "self" if parent else "",
        "parent_conversation_id": parent,
        "nesting_depth": 1 if parent else 0,
        "battle_id": "",
        "winning_conversation_id": "",
        "not_fully_idle": 0,
        "killed": 0,
        "last_user_input_time": (
            row_time(datetime.strptime(last_input["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC))
            if last_input else ZERO_TIME
        ),
        "last_user_input_step_index": last_input["step_index"] if last_input and last_input["step_index"] else -1,
        "app_data_dir": app_data_dir,
        "raw_summary": RAW_SUMMARY,
        "group_id": "",
    }


def write_summaries_db(home: Path, rows: list[dict[str, Any]]) -> Path:
    path = home / "conversation_summaries.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        for sql in SUMMARIES_SCHEMA:
            if not sql.startswith("CREATE TABLE 'conversations_fts_"):
                conn.execute(sql)
        conn.executemany(
            f"INSERT INTO conversation_summaries ({', '.join(SUMMARY_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in SUMMARY_COLUMNS)})",
            [tuple(r[c] for c in SUMMARY_COLUMNS) for r in rows],
        )
        conn.commit()
    finally:
        conn.close()
    return path


# ---------------------------------------------------------------------------
# The CLI home
# ---------------------------------------------------------------------------


def _t(day: str, hms: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{hms}+00:00")


def _s(base: datetime, seconds: int) -> datetime:
    return base + timedelta(seconds=seconds)


def _cli_conversations(home: Path) -> dict[str, dict[str, Any]]:
    """Each CLI case: its lines and how to write it."""
    out: dict[str, dict[str, Any]] = {}
    w = CLI_WORK

    t = _t("2026-12-17", "09:00:00")
    out[PLAIN] = {"lines": [
        user_input(0, t, "Answer with one word: lantern", settings_change=True),
        planner(1, t, content="lantern", tokens=(10500, 0, 20)),
    ]}

    t = _t("2026-12-17", "09:05:00")
    out[TOOLS] = {
        "lines": [
            user_input(0, t, "Make a file seeds.txt with the line 'kale chard'. Then count its words with wc -w.",
                       settings_change=True),
            planner(1, t, tool_calls=[tool_call("write_file", Content="kale chard\n", Overwrite=True,
                                                Path=f"{w}/seeds.txt")], tokens=(10530, 0, 250)),
            result(2, _s(t, 5), "Created file."),
            planner(3, _s(t, 5), tool_calls=[tool_call("run_command", CommandLine="wc -w seeds.txt",
                                                       WaitMsBeforeAsync=5000, toolSummary="Count words")]),
            result(4, _s(t, 11), command_body(0, "       2 seeds.txt\r\n"), exit_code=0),
            planner(5, _s(t, 11), content=f"Wrote [seeds.txt](file://{w}/seeds.txt). It has **2** words."),
        ],
        "outputs": {2: "Created file.", 4: command_body(0, "       2 seeds.txt\n")},
    }

    t = _t("2026-12-17", "09:10:00")
    out[FAILED] = {
        "lines": [
            user_input(0, t, "Run 'ls /no/such/shed' and tell me the exit code.", settings_change=True),
            planner(1, t, tool_calls=[tool_call("run_command", CommandLine="ls /no/such/shed",
                                                WaitMsBeforeAsync=5000, toolSummary="List a missing folder")]),
            result(2, _s(t, 5), command_body(1, "ls: /no/such/shed: No such file or directory\r\n", sandbox=True),
                   exit_code=1, seconds=3),
            planner(3, _s(t, 8), content="The command exited with code **1**."),
        ],
        "outputs": {2: command_body(1, "ls: /no/such/shed: No such file or directory\n", sandbox=True)},
    }

    t = _t("2026-12-17", "09:15:00")
    rows = "".join(f"tomato row {n}\r\n" for n in range(1, 1201))
    out[LONG] = {
        "lines": [
            user_input(0, t, "Run 'cat rows.txt' and tell me the last row.", settings_change=True),
            planner(1, t, tool_calls=[tool_call("run_command", CommandLine="cat rows.txt",
                                                WaitMsBeforeAsync=5000, toolSummary="Print rows.txt")]),
            result(2, _s(t, 6),
                   "The tool's output was truncated due to being too long. You can find the full output in a "
                   f"file at file://{home.as_posix()}/brain/{LONG}/.system_generated/steps/2/output.txt.\n\n"
                   "Here is a preview with the middle of the output truncated:\n" + command_body(0, rows),
                   exit_code=0),
            planner(3, _s(t, 7), content="The last row is **tomato row 1200**."),
        ],
        "outputs": {2: command_body(0, rows.replace("\r\n", "\n") + "".join(
            f"tomato row {n}\n" for n in range(1201, 3001)))},
    }

    t = _t("2026-12-17", "09:20:00")
    task = "Count the files in the garden folder and report the number to me."
    report_text = "Garden folder:\n- Regular files: 1 (`seeds.txt`)\n- Hidden files: 0"
    notice = "[Notice] All your subagents and background tasks have been stopped due to server restart."
    out[PARENT] = {
        "lines": [
            user_input(0, t, "Start a subagent that counts the files here. Wait for it, then tell me the number.",
                       settings_change=True),
            planner(1, t, thinking="A subagent with shell access can count the files.\n\n",
                    tool_calls=[tool_call("invoke_subagent", Prompt=task, Role="Seed Counter", TypeName="self")],
                    tokens=(10530, 0, 600)),
            result(2, _s(t, 9), subagent_created(home, CHILD, w)),
            planner(3, _s(t, 9), content="Started a subagent to count the files. Waiting for its result."),
            system_message(4, _s(t, 23), CHILD, report_text),
            planner(5, _s(t, 23), content="The subagent counted **1** file."),
            user_input(6, _s(t, 32), "Which number did the subagent give?"),
            system_message(7, _s(t, 32), "system", notice, priority="MESSAGE_PRIORITY_LOW"),
            planner(8, _s(t, 32), content="It reported **1**."),
        ],
        "outputs": {2: subagent_created(home, CHILD, w)},
        "subagent": (CHILD, "Seed Counter", 2, w),
        "messages": [
            agent_message(MSG_TO_PARENT, sender=CHILD, recipient=PARENT, at=_s(t, 23),
                          title="Message from Seed Counter (self)", content=report_text, tool="send_message",
                          args={"Message": report_text, "Recipient": PARENT}, step_index=4, root=PARENT),
            notice_message(MSG_NOTICE, recipient=PARENT, at=_s(t, 32), content=notice),
        ],
    }
    out[CHILD] = {
        "lines": [
            system_message(0, _s(t, 9), PARENT, task),
            planner(1, _s(t, 9), thinking="List the folder first.\n\n", tool_calls=[
                tool_call("run_command", CommandLine=f"ls -la {w}", WaitMsBeforeAsync=5000,
                          toolSummary="List the folder")], tokens=(9600, 0, 240)),
            result(2, _s(t, 16), command_body(0, "total 8\r\n-rw-r--r--  1 fixture  staff  11 seeds.txt\r\n"),
                   exit_code=0),
            planner(3, _s(t, 16), tool_calls=[tool_call("send_message", Message=report_text, Recipient=PARENT)]),
            result(4, _s(t, 23), f'Message sent to "{PARENT}".'),
            planner(5, _s(t, 23), content="Sent the count to the caller."),
        ],
        "outputs": {
            2: command_body(0, "total 8\n-rw-r--r--  1 fixture  staff  11 seeds.txt\n"),
            4: f'Message sent to "{PARENT}".',
        },
        "messages": [
            agent_message(MSG_TO_CHILD, sender=PARENT, recipient=CHILD, at=_s(t, 9), title="Message from Parent Agent",
                          content=task, tool="invoke_subagent",
                          args={"Prompt": task, "Role": "Seed Counter", "TypeName": "self"}, step_index=2,
                          root=PARENT),
        ],
        "parent": PARENT,
    }

    t = _t("2026-12-17", "09:30:00")
    out[TIMEOUT] = {"lines": [
        user_input(0, t, "Write a long poem about every vegetable in the garden.", settings_change=True),
    ]}

    t = _t("2026-12-17", "09:35:00")
    out[CLEANED] = {
        "lines": [
            user_input(0, t, "Run 'pwd' and tell me the folder.", settings_change=True),
            planner(1, t, tool_calls=[tool_call("run_command", CommandLine="pwd", WaitMsBeforeAsync=5000,
                                                toolSummary="Print the folder")]),
            result(2, _s(t, 4), command_body(0, f"{w}\r\n"), exit_code=0),
            planner(3, _s(t, 4), content=f"The folder is `{w}`."),
        ],
        "outputs": {2: command_body(0, f"{w}\n")},
        "row": False,
    }

    t = _t("2026-12-17", "09:40:00")
    out[DAMAGED] = {
        "lines": [
            user_input(0, t, "Answer with one word: compost", settings_change=True),
            planner(1, t, content="compost"),
            DAMAGED_LINE,
            user_input(3, _s(t, 20), "And once more?"),
            planner(4, _s(t, 20), content="compost"),
            PARTIAL_LINE,
        ],
        "final_newline": False,
    }

    t = _t("2026-12-17", "09:45:00")
    out[UNKNOWN_TYPE] = {"lines": [
        user_input(0, t, "Open the seed catalog in a browser tab.", settings_change=True),
        planner(1, t, tool_calls=[tool_call(UNKNOWN_TOOL, Url="https://example.com/seeds")]),
        result(2, _s(t, 3), "Opened the tab."),
        step(3, UNKNOWN_STEP_TYPE, "MODEL", "DONE", _s(t, 3), content="A step of a kind that Explorer does not know."),
        planner(4, _s(t, 4), content="The catalog is open."),
    ]}
    return out


def _desktop_conversations(home: Path) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    w = DESKTOP_WORK

    t = _t("2026-12-18", "10:00:00")
    out[NO_WORKSPACE] = {
        "lines": [
            user_input(0, t, f"@[{w}] ", settings_change=True, mentions=(w,)),
            planner(1, t, tool_calls=[tool_call("read_file", Path=w)], tokens=(10400, 0, 90)),
            result(2, _s(t, 6), "Encountered error in step execution: path is a directory, not a file",
                   error="path is a directory, not a file", seconds=40),
            planner(3, _s(t, 46), tool_calls=[tool_call("run_command", CommandLine=f"ls -la {w}",
                                                        WaitMsBeforeAsync=5000, toolSummary="List the folder")]),
            result(4, _s(t, 52), command_body(0, "total 0\r\n"), exit_code=0, seconds=2),
            planner(5, _s(t, 54), content=f"[orchard](file://{w}) is an empty folder. What should I do with it?"),
        ],
        "outputs": {4: command_body(0, "total 0\n")},
        "workspace": None, "project": NO_PROJECT, "title": "Empty Orchard Folder",
    }

    t = _t("2026-12-18", "10:10:00")
    out[CANCELED] = {
        "lines": [
            user_input(0, t, "Write a 3000-word history of apple grafting.", settings_change=True),
            planner(1, t, status="CANCELED", thinking="A long history needs sections by century.\n\n",
                    tokens=(2100, 25000, 170)),
        ],
        "workspace": None, "project": NO_PROJECT, "title": "Apple Grafting History",
    }

    t = _t("2026-12-18", "11:00:00")
    task = "Count the files in the orchard folder and report the number to me."
    report_text = "Orchard folder: 1 regular file (`trees.txt`)."
    rows = "".join(f"pear tree {n}\r\n" for n in range(1, 1201))
    out[DESKTOP_PARENT] = {
        "lines": [
            user_input(0, t, "Answer with one word: ripe", settings_change=True),
            planner(1, t, content="ripe", tokens=(10400, 0, 20)),
            user_input(2, _s(t, 30), "Run 'cat trees.txt' and tell me the last line."),
            planner(3, _s(t, 30), tool_calls=[tool_call("run_command", CommandLine="cat trees.txt",
                                                        WaitMsBeforeAsync=5000, toolSummary="Print trees.txt")]),
            result(4, _s(t, 36),
                   "The tool's output was truncated due to being too long. You can find the full output in a "
                   f"file at file://{home.as_posix()}/brain/{DESKTOP_PARENT}/.system_generated/steps/4/output.txt."
                   "\n\nHere is a preview with the middle of the output truncated:\n" + command_body(0, rows),
                   exit_code=0),
            planner(5, _s(t, 37), content="The last line is **pear tree 1200**."),
            user_input(6, _s(t, 60), "Start a subagent that counts the files here, and tell me its number."),
            planner(7, _s(t, 60), thinking="Delegate the count.\n\n", tool_calls=[
                tool_call("invoke_subagent", Prompt=task, Role="Tree Counter", TypeName="self")]),
            result(8, _s(t, 66), subagent_created(home, DESKTOP_CHILD, w)),
            planner(9, _s(t, 67), content="Started a subagent. Waiting for its result."),
            system_message(10, _s(t, 80), DESKTOP_CHILD, report_text),
            planner(11, _s(t, 80), content="The subagent counted **1** file."),
            user_input(12, _s(t, 120), "Now list every tree in the orchard."),
        ],
        "outputs": {
            4: command_body(0, rows.replace("\r\n", "\n")),
            8: subagent_created(home, DESKTOP_CHILD, w),
        },
        "workspace": w, "project": DESKTOP_PROJECT, "title": "Orchard Tree Count",
        "subagent": (DESKTOP_CHILD, "Tree Counter", 8, w),
        "messages": [
            agent_message(MSG_TO_DESKTOP_PARENT, sender=DESKTOP_CHILD, recipient=DESKTOP_PARENT, at=_s(t, 80),
                          title="Message from Tree Counter (self)", content=report_text, tool="send_message",
                          args={"Message": report_text, "Recipient": DESKTOP_PARENT}, step_index=4,
                          root=DESKTOP_PARENT),
        ],
    }
    out[DESKTOP_CHILD] = {
        "lines": [
            system_message(0, _s(t, 66), DESKTOP_PARENT, task),
            planner(1, _s(t, 66), thinking="List the folder.\n\n", tool_calls=[
                tool_call("run_command", CommandLine=f"ls -la {w}", WaitMsBeforeAsync=5000,
                          toolSummary="List the folder")]),
            result(2, _s(t, 72), command_body(0, "total 8\r\n-rw-r--r--  1 fixture  staff  9 trees.txt\r\n"),
                   exit_code=0),
            planner(3, _s(t, 72), tool_calls=[tool_call("send_message", Message=report_text,
                                                        Recipient=DESKTOP_PARENT)]),
            result(4, _s(t, 79), f'Message sent to "{DESKTOP_PARENT}".'),
            planner(5, _s(t, 80), content="Sent the count back to the parent agent."),
        ],
        "outputs": {
            2: command_body(0, "total 8\n-rw-r--r--  1 fixture  staff  9 trees.txt\n"),
            4: f'Message sent to "{DESKTOP_PARENT}".',
        },
        "workspace": w, "project": DESKTOP_PROJECT, "parent": DESKTOP_PARENT,
        "messages": [
            agent_message(MSG_TO_DESKTOP_CHILD, sender=DESKTOP_PARENT, recipient=DESKTOP_CHILD, at=_s(t, 66),
                          title="Message from Parent Agent", content=task, tool="invoke_subagent",
                          args={"Prompt": task, "Role": "Tree Counter", "TypeName": "self"}, step_index=8,
                          root=DESKTOP_PARENT),
        ],
    }
    return out


def _write_cases(home: Path, cases: dict[str, dict[str, Any]]) -> None:
    for conv, case in cases.items():
        has_row = case.get("row", True)
        write_conversation(
            home, conv, case["lines"], outputs=case.get("outputs"),
            final_newline=case.get("final_newline", True), db=has_row,
        )
        if "subagent" in case:
            child, role, spawn, workspace = case["subagent"]
            write_subagent(home, conv, child, role, spawn, workspace)
        if "messages" in case:
            write_messages(home, conv, case["messages"])


def _rows(cases: dict[str, dict[str, Any]], app_data_dir: str, *, default_workspace: str | None,
          default_project: str) -> list[dict[str, Any]]:
    rows = []
    for conv, case in cases.items():
        if not case.get("row", True):
            continue
        parent = case.get("parent", "")
        rows.append(summary_row(
            conv, case["lines"], app_data_dir=app_data_dir,
            workspace=case.get("workspace", default_workspace),
            project_id=case.get("project", default_project),
            title="" if parent else case.get("title", ""),
            preview="" if parent else None,
            parent=parent,
        ))
    return rows


def summary_only_row() -> dict[str, Any]:
    """The row of ``SUMMARY_ONLY``: no transcript exists for it."""
    at = _t("2026-12-17", "09:50:00")
    lines: list[dict[str, Any] | str] = [user_input(0, at, "Plan the spring beds.", settings_change=True),
                                         planner(1, at, content="Beds planned.")]
    return summary_row(SUMMARY_ONLY, lines, app_data_dir=HOME_NAMES["cli"], workspace=CLI_WORK,
                       project_id=CLI_PROJECT)


def cli_rows(home: Path) -> list[dict[str, Any]]:
    """The CLI home's summary rows (``CLEANED`` has none, ``SUMMARY_ONLY`` has only a row)."""
    rows = _rows(_cli_conversations(home), HOME_NAMES["cli"], default_workspace=CLI_WORK, default_project=CLI_PROJECT)
    return [*rows, summary_only_row()]


def build_antigravity_home(root: Path, kind: Kind) -> Path:
    """Write the CLI home (``root/antigravity-cli``) or the desktop home
    (``root/antigravity``) and return it.

    The desktop summary database also lists the CLI's conversations, with
    ``app_data_dir`` "antigravity-cli" (§3.4); their transcripts stay in the
    CLI home. The rows use the CLI home's path under the same ``root``.
    """
    home = root / HOME_NAMES[kind]
    home.mkdir(parents=True, exist_ok=True)
    if kind == "cli":
        _write_cases(home, _cli_conversations(home))
        write_summaries_db(home, cli_rows(home))
    elif kind == "desktop":
        cases = _desktop_conversations(home)
        _write_cases(home, cases)
        own = _rows(cases, HOME_NAMES["desktop"], default_workspace=None, default_project=NO_PROJECT)
        write_summaries_db(home, [*own, *cli_rows(root / HOME_NAMES["cli"])])
    else:
        raise ValueError(f"unknown kind: {kind!r}")
    return home


# ---------------------------------------------------------------------------
# Extra summary-database cases (G2): the WAL, an older schema, parent links
# ---------------------------------------------------------------------------


def add_summary_rows(conn_or_home: sqlite3.Connection | Path, rows: list[dict[str, Any]]) -> None:
    """Insert more rows into a home's ``conversation_summaries`` (or through an open writer)."""
    conn = conn_or_home if isinstance(conn_or_home, sqlite3.Connection) else sqlite3.connect(
        conn_or_home / "conversation_summaries.db"
    )
    try:
        conn.executemany(
            f"INSERT INTO conversation_summaries ({', '.join(SUMMARY_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in SUMMARY_COLUMNS)})",
            [tuple(r[c] for c in SUMMARY_COLUMNS) for r in rows],
        )
        conn.commit()
    finally:
        if conn is not conn_or_home:
            conn.close()


def write_parent_links(conn_or_home: sqlite3.Connection | Path, links: dict[str, str]) -> None:
    """Rows of ``conversation_parents``: child conversation id -> parent id.

    The table is created when it is missing (the recording found it only in
    the ``-wal`` file of a fresh home, §3.3).
    """
    conn = conn_or_home if isinstance(conn_or_home, sqlite3.Connection) else sqlite3.connect(
        conn_or_home / "conversation_summaries.db"
    )
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS conversation_parents "
            "(conversation_id TEXT PRIMARY KEY, parent_id TEXT NOT NULL) WITHOUT ROWID"
        )
        conn.executemany("INSERT INTO conversation_parents VALUES (?, ?)", list(links.items()))
        conn.commit()
    finally:
        if conn is not conn_or_home:
            conn.close()


def wal_writer(home: Path) -> sqlite3.Connection:
    """Switch the summary database to WAL and return an open writer that never checkpoints.

    What the writer commits stays only in ``conversation_summaries.db-wal``
    while the connection is open, as with a running Antigravity. The caller
    closes it.
    """
    conn = sqlite3.connect(home / "conversation_summaries.db", isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    return conn


def write_summaries_db_with_columns(home: Path, rows: list[dict[str, Any]], columns: tuple[str, ...]) -> Path:
    """A summary database whose table has only ``columns`` (an older or newer schema)."""
    path = home / "conversation_summaries.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            f"CREATE TABLE conversation_summaries ({', '.join(columns)}, PRIMARY KEY (conversation_id))"
        )
        conn.executemany(
            f"INSERT INTO conversation_summaries ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
            [tuple(r[c] for c in columns) for r in rows],
        )
        conn.commit()
    finally:
        conn.close()
    return path


# ---------------------------------------------------------------------------
# Extra cases for the copier (G3): brain artifacts and the row of a cleaned case
# ---------------------------------------------------------------------------


def write_artifact(home: Path, conv: str, name: str, body: str) -> tuple[Path, Path]:
    """``brain/<id>/<name>`` (a Markdown artifact) and its ``<name>.metadata.json``."""
    folder = home / "brain" / conv
    folder.mkdir(parents=True, exist_ok=True)
    doc = folder / name
    doc.write_bytes(body.encode("utf-8"))
    meta = folder / f"{name}.metadata.json"
    info = {"artifactType": "ARTIFACT_TYPE_OTHER", "summary": f"Synthetic artifact {name}", "version": "1"}
    meta.write_bytes(json.dumps(info, separators=(",", ":")).encode())
    return doc, meta


def case_lines(home: Path, conv: str) -> list[dict[str, Any] | str]:
    """The transcript lines of a case of either home (``home`` only fills the ``file://`` links)."""
    return {**_cli_conversations(home), **_desktop_conversations(home)}[conv]["lines"]


def cleaned_row(home: Path) -> dict[str, Any]:
    """The summary row that ``CLEANED`` had before ``agy conversations clean``."""
    return summary_row(CLEANED, case_lines(home, CLEANED), app_data_dir=HOME_NAMES["cli"],
                       workspace=CLI_WORK, project_id=CLI_PROJECT)


# ---------------------------------------------------------------------------
# Conversations that Explorer cannot read (G8b, plan 3.4): older IDE versions
# keep only ``conversations/<id>.pb``, maybe encrypted, with no ``brain/`` step log
# ---------------------------------------------------------------------------

#: A ``.pb`` file and a summary row with a title.
RAW_WITH_ROW = _cid(0x401)
#: A ``.pb`` file only: no summary row, no ``brain/`` folder.
RAW_ONLY = _cid(0x402)
RAW_TITLE = "Prune the pear trees"
#: The folder name of the older IDE home (A5); it can hold only raw files.
IDE_HOME_NAME = "antigravity-ide"
#: A word that is only inside the raw files, so a test can see that nothing read it.
RAW_WORD = "kohlrabiquill"


def raw_pb(text: str = RAW_WORD) -> bytes:
    """A synthetic stand-in for an older IDE's ``.pb`` file: a protobuf-like
    header, ``text`` as a plain field, and bytes that look encrypted."""
    body = text.encode("utf-8")[:120]
    return b"\x08\x01\x12" + bytes([len(body)]) + body + bytes((i * 37 + 11) % 256 for i in range(64))


#: The default raw bytes (Explorer never parses them); they hold ``RAW_WORD``.
RAW_PB = raw_pb()


def write_raw_conversation(home: Path, conv: str, data: bytes | None = None) -> Path:
    """``conversations/<id>.pb`` of an older IDE version (``RAW_PB`` when ``data`` is None)."""
    path = home / "conversations" / f"{conv}.pb"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(RAW_PB if data is None else data)
    return path


def raw_row(conv: str, *, app_data_dir: str, title: str = "", preview: str = "") -> dict[str, Any]:
    """A summary row of a ``.pb``-only conversation (two steps, no workspace, no title by default)."""
    at = _t("2026-12-10", "08:00:00")
    lines: list[dict[str, Any] | str] = [user_input(0, at, "Prune the pears."), planner(1, _s(at, 5), content="Pruned.")]
    return summary_row(conv, lines, app_data_dir=app_data_dir, workspace=None, project_id=NO_PROJECT,
                       title=title, preview=preview)


def write_raw_cases(home: Path) -> tuple[Path, Path]:
    """Add ``RAW_WITH_ROW`` (a ``.pb`` and a summary row) and ``RAW_ONLY`` (a ``.pb`` only) to ``home``.

    The row goes into the home's summary database, which is created when missing.
    """
    row = raw_row(RAW_WITH_ROW, app_data_dir=home.name, title=RAW_TITLE)
    if (home / "conversation_summaries.db").is_file():
        add_summary_rows(home, [row])
    else:
        write_summaries_db(home, [row])
    return write_raw_conversation(home, RAW_WITH_ROW), write_raw_conversation(home, RAW_ONLY)


# ---------------------------------------------------------------------------
# A nested case (G5): a child of a child, nesting_depth 2
# ---------------------------------------------------------------------------

#: Starts ``NEST_CHILD``.
NEST_ROOT = _cid(0x501)
#: A subagent of ``NEST_ROOT`` that starts ``NEST_GRANDCHILD``.
NEST_CHILD = _cid(0x502)
#: A subagent of ``NEST_CHILD`` (``nesting_depth`` 2); it reports to ``NEST_CHILD``.
NEST_GRANDCHILD = _cid(0x503)
MSG_TO_NEST_CHILD = _cid(0x511)
MSG_TO_NEST_GRANDCHILD = _cid(0x512)
MSG_TO_NEST_CHILD_REPORT = _cid(0x513)


def write_nested_case(home: Path) -> tuple[str, str, str]:
    """Add ``NEST_ROOT`` > ``NEST_CHILD`` > ``NEST_GRANDCHILD`` to a CLI home built by
    ``build_antigravity_home`` (transcripts, the subagent and message files, and the
    summary rows). Returns the three ids, root first."""
    w = CLI_WORK
    t = _t("2026-12-17", "10:00:00")
    task = "Ask a helper to count the beds, and report the count to me."
    sub_task = "Count the beds in the garden folder and report the number to me."
    report = "Beds: 3."
    cases: dict[str, dict[str, Any]] = {
        NEST_ROOT: {"lines": [
            user_input(0, t, "Start a subagent that gets the bed count from a helper.", settings_change=True),
            planner(1, t, tool_calls=[tool_call("invoke_subagent", Prompt=task, Role="Bed Lead", TypeName="self")]),
            result(2, _s(t, 5), subagent_created(home, NEST_CHILD, w)),
            planner(3, _s(t, 5), content="Started a subagent. Waiting for its result."),
        ]},
        NEST_CHILD: {"lines": [
            system_message(0, _s(t, 5), NEST_ROOT, task),
            planner(1, _s(t, 5), tool_calls=[
                tool_call("invoke_subagent", Prompt=sub_task, Role="Bed Counter", TypeName="self")]),
            result(2, _s(t, 9), subagent_created(home, NEST_GRANDCHILD, w)),
            system_message(3, _s(t, 20), NEST_GRANDCHILD, report),
            planner(4, _s(t, 20), content="The helper counted 3 beds."),
        ], "parent": NEST_ROOT, "depth": 1},
        NEST_GRANDCHILD: {"lines": [
            system_message(0, _s(t, 9), NEST_CHILD, sub_task),
            planner(1, _s(t, 9), tool_calls=[tool_call("send_message", Message=report, Recipient=NEST_CHILD)]),
            result(2, _s(t, 20), f'Message sent to "{NEST_CHILD}".'),
            planner(3, _s(t, 20), content="Sent the count."),
        ], "parent": NEST_CHILD, "depth": 2},
    }
    for conv, case in cases.items():
        write_conversation(home, conv, case["lines"])
    write_subagent(home, NEST_ROOT, NEST_CHILD, "Bed Lead", 2, w)
    write_subagent(home, NEST_CHILD, NEST_GRANDCHILD, "Bed Counter", 2, w)
    write_messages(home, NEST_CHILD, [
        agent_message(MSG_TO_NEST_CHILD, sender=NEST_ROOT, recipient=NEST_CHILD, at=_s(t, 5),
                      title="Message from Parent Agent", content=task, tool="invoke_subagent",
                      args={"Prompt": task, "Role": "Bed Lead", "TypeName": "self"}, step_index=2, root=NEST_ROOT),
        agent_message(MSG_TO_NEST_CHILD_REPORT, sender=NEST_GRANDCHILD, recipient=NEST_CHILD, at=_s(t, 20),
                      title="Message from Bed Counter (self)", content=report, tool="send_message",
                      args={"Message": report, "Recipient": NEST_CHILD}, step_index=2, root=NEST_ROOT),
    ])
    write_messages(home, NEST_GRANDCHILD, [
        agent_message(MSG_TO_NEST_GRANDCHILD, sender=NEST_CHILD, recipient=NEST_GRANDCHILD, at=_s(t, 9),
                      title="Message from Parent Agent", content=sub_task, tool="invoke_subagent",
                      args={"Prompt": sub_task, "Role": "Bed Counter", "TypeName": "self"}, step_index=2,
                      root=NEST_ROOT),
    ])
    rows = []
    for conv, case in cases.items():
        parent = case.get("parent", "")
        row = summary_row(conv, case["lines"], app_data_dir=HOME_NAMES["cli"], workspace=w, project_id=CLI_PROJECT,
                          preview="" if parent else None, parent=parent)
        row["nesting_depth"] = case.get("depth", 0)
        rows.append(row)
    add_summary_rows(home, rows)
    return NEST_ROOT, NEST_CHILD, NEST_GRANDCHILD
