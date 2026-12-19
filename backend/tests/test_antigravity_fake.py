"""The Antigravity fake (``antigravity_fake.py``) has the recorded shapes (issue #170, G0).

The expectations below are written from the recordings of 2026-12-17 (CLI
1.5.30) and 2026-12-18 (``Antigravity.app`` 2.40.0, ``Antigravity IDE.app``
2.10.0), not from the fake. When a new recording shows another shape, change
the expectation here first: the fake then fails until it follows.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from backend.tests import antigravity_fake as af

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
STEP_TIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
ROW_TIME = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(\.\d+)?\+00:00$")
MSG_TIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z$")
RESULT_HEAD = re.compile(
    r"^Created At: \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[-+]\d\d:\d\d\n"
    r"Completed At: \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[-+]\d\d:\d\d\n"
)

# Keys of a transcript line, by type (recorded). "truncated_fields" only in transcript.jsonl.
COMMON_KEYS = {"step_index", "source", "type", "status", "created_at"}
OPTIONAL_KEYS = {
    "USER_INPUT": {"content"},
    "PLANNER_RESPONSE": {"model", "input_tokens", "cache_read_tokens", "output_tokens", "thinking", "content",
                         "tool_calls"},
    "SYSTEM_MESSAGE": {"content"},
    "GENERIC": {"content", "exit_code", "error"},
}
TOOL_ARGS = {
    "run_command": {"CommandLine", "WaitMsBeforeAsync", "toolSummary"},
    "write_file": {"Content", "Overwrite", "Path"},
    "read_file": {"Path"},
    "invoke_subagent": {"Prompt", "Role", "TypeName"},
    "send_message": {"Message", "Recipient"},
}

# (name, declared type, not null, default, pk) of conversation_summaries, as recorded.
SUMMARY_TABLE = [
    ("conversation_id", "text", 0, None, 1),
    ("title", "text", 1, '""', 0),
    ("preview", "text", 1, '""', 0),
    ("step_count", "integer", 1, "0", 0),
    ("last_modified_time", "datetime", 1, None, 0),
    ("workspace_uris", "text", 1, None, 0),
    ("status", "text", 1, '""', 0),
    ("source", "text", 1, '""', 0),
    ("project_id", "text", 1, '""', 0),
    ("agent_name", "text", 1, '""', 0),
    ("parent_conversation_id", "text", 1, '""', 0),
    ("nesting_depth", "integer", 1, "0", 0),
    ("battle_id", "text", 1, '""', 0),
    ("winning_conversation_id", "text", 1, '""', 0),
    ("not_fully_idle", "numeric", 1, "false", 0),
    ("killed", "numeric", 1, "false", 0),
    ("last_user_input_time", "datetime", 1, None, 0),
    ("last_user_input_step_index", "integer", 1, "-1", 0),
    ("app_data_dir", "text", 1, '""', 0),
    ("raw_summary", "blob", 0, None, 0),
    ("group_id", "text", 1, '""', 0),
]
SUMMARY_OBJECTS = {
    ("table", "conversation_summaries"),
    ("index", "idx_conversation_summaries_last_user_input_time"),
    ("index", "idx_conversation_summaries_last_modified_time"),
    ("table", "search_schema_version"),
    ("table", "conversations_fts"),
    ("table", "conversations_fts_data"),
    ("table", "conversations_fts_idx"),
    ("table", "conversations_fts_content"),
    ("table", "conversations_fts_docsize"),
    ("table", "conversations_fts_config"),
    ("table", "conversation_parents"),
}

BRAIN = {
    "cli": set(af.ALL_CLI) - {af.SUMMARY_ONLY},
    "desktop": set(af.ALL_DESKTOP),
}
ROWS_OWN = {
    "cli": set(af.ALL_CLI) - {af.CLEANED},
    "desktop": set(af.ALL_DESKTOP),
}


@pytest.fixture(scope="module")
def gemini(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("gemini")
    af.build_antigravity_home(root, "cli")
    af.build_antigravity_home(root, "desktop")
    return root


def home_of(gemini: Path, kind: str) -> Path:
    return gemini / af.HOME_NAMES[kind]


def read_lines(path: Path) -> list[Any]:
    """Each line parsed; a line that is not JSON stays a str."""
    out: list[Any] = []
    for raw in path.read_bytes().decode("utf-8").splitlines():
        try:
            out.append(json.loads(raw))
        except ValueError:
            out.append(raw)
    return out


def logs(gemini: Path, kind: str, conv: str) -> Path:
    return af.system_dir(home_of(gemini, kind), conv) / "logs"


def full(gemini: Path, kind: str, conv: str) -> list[Any]:
    return read_lines(logs(gemini, kind, conv) / "transcript_full.jsonl")


def short(gemini: Path, kind: str, conv: str) -> list[Any]:
    return read_lines(logs(gemini, kind, conv) / "transcript.jsonl")


def all_steps(gemini: Path) -> list[tuple[str, str, dict[str, Any]]]:
    return [
        (kind, conv, line)
        for kind, convs in BRAIN.items()
        for conv in sorted(convs)
        for line in full(gemini, kind, conv)
        if isinstance(line, dict)
    ]


def rows(home: Path) -> dict[str, dict[str, Any]]:
    conn = sqlite3.connect(f"file:{home / 'conversation_summaries.db'}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return {r["conversation_id"]: dict(r) for r in conn.execute("SELECT * FROM conversation_summaries")}
    finally:
        conn.close()


KIND = pytest.mark.parametrize("kind", ["cli", "desktop"], ids=["cli", "desk"])


# ---------------------------------------------------------------------------
# Ids and layout
# ---------------------------------------------------------------------------


def test_every_case_id_is_a_distinct_uuid() -> None:
    ids = [*af.ALL_CLI, *af.ALL_DESKTOP]
    assert len(set(ids)) == len(ids)
    for conv in ids:
        assert UUID.match(conv), conv


def test_the_homes_have_the_recorded_folder_names(gemini: Path) -> None:
    assert sorted(p.name for p in gemini.iterdir()) == ["antigravity", "antigravity-cli"]


@KIND
def test_each_home_has_the_recorded_layout(gemini: Path, kind: str) -> None:
    home = home_of(gemini, kind)
    assert sorted(p.name for p in home.iterdir()) == ["brain", "conversation_summaries.db", "conversations"]
    assert {p.name for p in (home / "brain").iterdir()} == BRAIN[kind]
    dbs = {p.stem for p in (home / "conversations").iterdir()}
    assert {p.suffix for p in (home / "conversations").iterdir()} == {".db"}
    assert dbs == BRAIN[kind] & ROWS_OWN[kind]
    for conv in BRAIN[kind]:
        system = home / "brain" / conv / ".system_generated"
        assert sorted(p.name for p in (system / "logs").iterdir()) == ["transcript.jsonl", "transcript_full.jsonl"]
        assert {p.name for p in system.iterdir()} <= {"logs", "steps", "messages", "subagents"}


def test_the_cleaned_conversation_has_a_brain_folder_but_no_row_and_no_db(gemini: Path) -> None:
    home = home_of(gemini, "cli")
    assert (home / "brain" / af.CLEANED).is_dir()
    assert not (home / "conversations" / f"{af.CLEANED}.db").exists()
    assert af.CLEANED not in rows(home)


def test_the_summary_only_conversation_has_a_row_and_nothing_else(gemini: Path) -> None:
    home = home_of(gemini, "cli")
    assert af.SUMMARY_ONLY in rows(home)
    assert not (home / "brain" / af.SUMMARY_ONLY).exists()
    assert not (home / "conversations" / f"{af.SUMMARY_ONLY}.db").exists()


def test_the_builder_is_deterministic(tmp_path: Path) -> None:
    def digest(root: Path) -> dict[str, str]:
        out = {}
        for dirpath, _dirs, files in os.walk(root):
            for f in files:
                p = Path(dirpath) / f
                if p.suffix != ".db":  # SQLite pages can differ between runs; rows are compared below
                    # Some texts name the home's own path; compare them with the root taken out.
                    data = p.read_bytes().replace(root.as_posix().encode(), b"<root>")
                    out[p.relative_to(root).as_posix()] = hashlib.sha256(data).hexdigest()
        return out

    for name in ("a", "b"):
        af.build_antigravity_home(tmp_path / name, "cli")
        af.build_antigravity_home(tmp_path / name, "desktop")
    assert digest(tmp_path / "a") == digest(tmp_path / "b")
    assert rows(tmp_path / "a" / "antigravity") == rows(tmp_path / "b" / "antigravity")


# ---------------------------------------------------------------------------
# Transcript lines
# ---------------------------------------------------------------------------


def test_every_step_has_the_recorded_keys_types_and_values(gemini: Path) -> None:
    unknown = []
    for kind, conv, s in all_steps(gemini):
        assert COMMON_KEYS <= s.keys(), (conv, s)
        assert isinstance(s["step_index"], int) and s["step_index"] >= 0
        assert STEP_TIME.match(s["created_at"]), s["created_at"]
        assert s["source"] in af.STEP_SOURCES and s["status"] in af.STEP_STATUSES, s
        if s["type"] not in af.STEP_TYPES:
            unknown.append((conv, s["type"]))
            continue
        assert set(s) - COMMON_KEYS <= OPTIONAL_KEYS[s["type"]], (conv, s)
        for key in ("content", "thinking", "model", "error"):
            assert key not in s or isinstance(s[key], str), (conv, key)
        for key in ("input_tokens", "cache_read_tokens", "output_tokens", "exit_code"):
            assert key not in s or type(s[key]) is int, (conv, key)
    assert unknown == [(af.UNKNOWN_TYPE, af.UNKNOWN_STEP_TYPE)]


def test_sources_follow_the_step_type(gemini: Path) -> None:
    expected = {"USER_INPUT": "USER_EXPLICIT", "PLANNER_RESPONSE": "MODEL", "GENERIC": "MODEL",
                "SYSTEM_MESSAGE": "SYSTEM"}
    for _kind, conv, s in all_steps(gemini):
        if s["type"] in expected:
            assert s["source"] == expected[s["type"]], (conv, s["step_index"])


def test_step_indexes_count_up_from_zero(gemini: Path) -> None:
    for kind, convs in BRAIN.items():
        for conv in convs:
            lines = full(gemini, kind, conv)
            indexes = [x["step_index"] for x in lines if isinstance(x, dict)]
            if conv == af.DAMAGED:
                assert indexes == [0, 1, 3, 4]  # step 2 is the damaged line, 5 the partial one
            else:
                assert indexes == list(range(len(lines))), conv


def test_every_planner_response_names_the_model_and_its_tokens(gemini: Path) -> None:
    for _kind, conv, s in all_steps(gemini):
        if s["type"] == "PLANNER_RESPONSE":
            assert s["model"] == af.MODEL
            assert {"input_tokens", "cache_read_tokens", "output_tokens"} <= s.keys()
            assert "content" in s or "tool_calls" in s or s["status"] == "CANCELED", conv


def test_tool_calls_have_a_name_and_the_recorded_args(gemini: Path) -> None:
    names = set()
    for _kind, conv, s in all_steps(gemini):
        for call in s.get("tool_calls", []):
            assert set(call) == {"name", "args"} and isinstance(call["args"], dict), conv
            names.add(call["name"])
            if call["name"] in TOOL_ARGS:
                assert set(call["args"]) == TOOL_ARGS[call["name"]], (conv, call)
    assert names == {*TOOL_ARGS, af.UNKNOWN_TOOL}
    assert names - {af.UNKNOWN_TOOL} <= set(af.KNOWN_TOOLS)


def test_every_result_step_starts_with_the_two_time_lines(gemini: Path) -> None:
    for _kind, conv, s in all_steps(gemini):
        if s["type"] == "GENERIC":
            assert RESULT_HEAD.match(s["content"]), (conv, s["step_index"])


def test_a_command_result_has_its_exit_code_in_the_field_and_the_text(gemini: Path) -> None:
    seen = set()
    for _kind, conv, s in all_steps(gemini):
        if "exit_code" in s:
            seen.add(s["exit_code"])
            assert f"Command exited with code {s['exit_code']}." in s["content"], conv
    assert seen == {0, 1}


def test_the_failed_read_has_status_error_and_an_error_field(gemini: Path) -> None:
    (err,) = [s for s in full(gemini, "desktop", af.NO_WORKSPACE) if s.get("status") == "ERROR"]
    assert err["type"] == "GENERIC" and isinstance(err["error"], str) and err["error"]
    assert "exit_code" not in err
    assert err["content"].endswith(f"Encountered error in step execution: {err['error']}")


def test_the_canceled_reply_has_thinking_and_no_text(gemini: Path) -> None:
    last = full(gemini, "desktop", af.CANCELED)[-1]
    assert (last["type"], last["status"]) == ("PLANNER_RESPONSE", "CANCELED")
    assert last["thinking"] and "content" not in last and "tool_calls" not in last


def test_a_timeout_and_a_stop_before_the_reply_end_with_a_user_input(gemini: Path) -> None:
    assert [s["type"] for s in full(gemini, "cli", af.TIMEOUT)] == ["USER_INPUT"]
    assert full(gemini, "desktop", af.DESKTOP_PARENT)[-1]["type"] == "USER_INPUT"


# ---------------------------------------------------------------------------
# User input wrappers
# ---------------------------------------------------------------------------


def test_user_input_is_wrapped_in_the_recorded_tags(gemini: Path) -> None:
    for _kind, conv, s in all_steps(gemini):
        if s["type"] != "USER_INPUT":
            continue
        text = s["content"]
        assert text.startswith("<USER_REQUEST>\n"), conv
        assert "\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nThe current local time is: " in text, conv
        tail = "\n</ADDITIONAL_METADATA>"
        settings = f"{tail}\n<USER_SETTINGS_CHANGE>\n{af.SETTINGS_CHANGE}\n</USER_SETTINGS_CHANGE>"
        if s["step_index"] == 0:
            assert text.endswith(settings), conv  # the first turn names the model setting
        else:
            assert text.endswith(tail), conv


def test_a_mention_is_in_the_request_and_explained_in_the_metadata(gemini: Path) -> None:
    text = full(gemini, "desktop", af.NO_WORKSPACE)[0]["content"]
    request = text[: text.index("</USER_REQUEST>")]
    assert f"@[{af.DESKTOP_WORK}]" in request
    meta = text[text.index("<ADDITIONAL_METADATA>"):]
    assert "The user has mentioned some items in the form @[ITEM]." in meta
    assert f"@[{af.DESKTOP_WORK}] is a [File]:\n{af.DESKTOP_WORK}" in meta


def test_a_system_message_wraps_the_sender_and_priority(gemini: Path) -> None:
    pattern = re.compile(
        r"^The following is a <SYSTEM_MESSAGE> not actually sent by the user\. .*\n\n<SYSTEM_MESSAGE>\n"
        r"\[Message\] timestamp=\S+ sender=(\S+) priority=(MESSAGE_PRIORITY_\w+) content=.*\n</SYSTEM_MESSAGE>$",
        re.DOTALL,
    )
    senders = set()
    for _kind, conv, s in all_steps(gemini):
        if s["type"] == "SYSTEM_MESSAGE":
            m = pattern.match(s["content"])
            assert m, (conv, s["step_index"])
            senders.add(m.group(1))
    assert senders == {af.PARENT, af.CHILD, af.DESKTOP_PARENT, af.DESKTOP_CHILD, "system"}


# ---------------------------------------------------------------------------
# transcript.jsonl against transcript_full.jsonl
# ---------------------------------------------------------------------------


def test_the_short_transcript_encodes_each_tool_arg_as_a_json_string(gemini: Path) -> None:
    for kind, convs in BRAIN.items():
        for conv in convs:
            for f, s in zip(full(gemini, kind, conv), short(gemini, kind, conv), strict=True):
                if not isinstance(f, dict):
                    assert f == s
                    continue
                for fc, sc in zip(f.get("tool_calls", []), s.get("tool_calls", []), strict=True):
                    assert fc["name"] == sc["name"]
                    assert all(isinstance(v, str) for v in sc["args"].values())
                    assert {k: json.loads(v) for k, v in sc["args"].items()} == fc["args"]


def test_only_a_long_content_is_cut_and_named_in_truncated_fields(gemini: Path) -> None:
    cut = []
    for kind, convs in BRAIN.items():
        for conv in convs:
            for f, s in zip(full(gemini, kind, conv), short(gemini, kind, conv), strict=True):
                if not isinstance(f, dict):
                    continue
                assert "truncated_fields" not in f
                if "truncated_fields" in s:
                    cut.append(conv)
                    assert s["truncated_fields"] == ["content"]
                    assert f["content"].startswith(s["content"]) and len(f["content"]) > len(s["content"]) >= 4000
                    assert list(s)[-1] == "truncated_fields"
                else:
                    assert s.get("content") == f.get("content")
    assert sorted(cut) == sorted([af.LONG, af.DESKTOP_PARENT])


def test_a_cut_output_points_to_its_output_file_which_holds_it_whole(gemini: Path) -> None:
    for kind, conv, index in (("cli", af.LONG, 2), ("desktop", af.DESKTOP_PARENT, 4)):
        home = home_of(gemini, kind)
        step = next(s for s in full(gemini, kind, conv) if s["step_index"] == index)
        out = af.system_dir(home, conv) / "steps" / str(index) / "output.txt"
        assert f"file://{out.as_posix()}" in step["content"]
        whole = out.read_text(encoding="utf-8")
        assert len(whole) > len(step["content"]) / 2
        assert whole.startswith("Command exited with code 0.\n\nCommand output:\n")


def test_step_outputs_belong_to_result_steps_without_the_time_lines(gemini: Path) -> None:
    for kind, convs in BRAIN.items():
        for conv in convs:
            folder = af.system_dir(home_of(gemini, kind), conv) / "steps"
            by_index = {s["step_index"]: s for s in full(gemini, kind, conv) if isinstance(s, dict)}
            for out in folder.glob("*/output.txt") if folder.exists() else []:
                s = by_index[int(out.parent.name)]
                assert s["type"] == "GENERIC" and s["status"] == "DONE", (conv, out)
                assert "\r\n" not in out.read_text(encoding="utf-8")
                assert "Created At:" not in out.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# A damaged line and a last line with no newline
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["transcript_full.jsonl", "transcript.jsonl"], ids=["full", "short"])
def test_the_damaged_case_has_one_damaged_line_and_no_final_newline(gemini: Path, name: str) -> None:
    raw = (logs(gemini, "cli", af.DAMAGED) / name).read_bytes()
    assert not raw.endswith(b"\n")
    lines = raw.decode().split("\n")
    assert lines[2] == af.DAMAGED_LINE and lines[-1] == af.PARTIAL_LINE
    bad = []
    for line in lines:
        try:
            json.loads(line)
        except ValueError:
            bad.append(line)
    assert bad == [af.DAMAGED_LINE, af.PARTIAL_LINE]


def test_every_other_transcript_ends_with_a_newline_and_parses(gemini: Path) -> None:
    for kind, convs in BRAIN.items():
        for conv in convs - {af.DAMAGED}:
            for name in ("transcript_full.jsonl", "transcript.jsonl"):
                raw = (logs(gemini, kind, conv) / name).read_bytes()
                assert raw.endswith(b"\n"), (conv, name)
                assert all(isinstance(x, dict) for x in read_lines(logs(gemini, kind, conv) / name))


# ---------------------------------------------------------------------------
# Subagents and messages
# ---------------------------------------------------------------------------

PAIRS = [("cli", af.PARENT, af.CHILD, af.CLI_WORK), ("desktop", af.DESKTOP_PARENT, af.DESKTOP_CHILD, af.DESKTOP_WORK)]
PAIR_IDS = ["cli", "desk"]


@pytest.mark.parametrize(("kind", "parent", "child", "work"), PAIRS, ids=PAIR_IDS)
def test_the_parent_names_its_child_in_the_result_and_the_sidecar(
    gemini: Path, kind: str, parent: str, child: str, work: str
) -> None:
    home = home_of(gemini, kind)
    steps = full(gemini, kind, parent)
    (call_step,) = [s for s in steps if any(c["name"] == "invoke_subagent" for c in s.get("tool_calls", []))]
    res = steps[call_step["step_index"] + 1]
    assert res["type"] == "GENERIC"
    body = res["content"].split("Created the following subagent:\n", 1)[1]
    info = json.JSONDecoder().raw_decode(body)[0]
    assert set(info) == {"conversationId", "logAbsoluteUri", "workspaceUris"}
    assert info["conversationId"] == child

    sidecar = json.loads((af.system_dir(home, parent) / "subagents" / f"{child}.json").read_text())
    assert sidecar["conversationId"] == child
    assert sidecar["subagentDescriptor"] == {"typeName": "self", "role": call_step["tool_calls"][0]["args"]["Role"]}
    assert sidecar["state"] == "SUBAGENT_STATE_ALIVE"
    assert sidecar["spawnStepIndex"] == res["step_index"]
    assert sidecar["workspaceUris"] == [f"file://{work}"]


@pytest.mark.parametrize(("kind", "parent", "child", "work"), PAIRS, ids=PAIR_IDS)
def test_the_child_starts_with_the_task_and_reports_with_send_message(
    gemini: Path, kind: str, parent: str, child: str, work: str
) -> None:
    steps = full(gemini, kind, child)
    assert steps[0]["type"] == "SYSTEM_MESSAGE" and f"sender={parent} " in steps[0]["content"]
    sends = [c for s in steps for c in s.get("tool_calls", []) if c["name"] == "send_message"]
    assert [c["args"]["Recipient"] for c in sends] == [parent]
    assert not any(s["type"] == "USER_INPUT" for s in steps)


MSG_KEYS = {"id", "recipient", "sender", "priority", "timestamp", "renderDetails", "content", "sourceMetadata"}


def test_message_files_have_the_recorded_shape_and_read_json_marks_them(gemini: Path) -> None:
    seen = 0
    for kind, convs in BRAIN.items():
        for conv in convs:
            folder = af.system_dir(home_of(gemini, kind), conv) / "messages"
            if not folder.exists():
                continue
            msgs = {p.stem: json.loads(p.read_text()) for p in folder.glob("*.json") if p.name != "read.json"}
            assert json.loads((folder / "read.json").read_text()) == {k: True for k in msgs}
            for mid, m in msgs.items():
                seen += 1
                assert m["id"] == mid and m["recipient"] == conv and MSG_TIME.match(m["timestamp"])
                if m["sender"] == "system":
                    assert set(m) == {"id", "recipient", "sender", "priority", "timestamp", "hideFromUser", "content"}
                    assert m["hideFromUser"] is True and m["priority"] == "MESSAGE_PRIORITY_LOW"
                    continue
                assert set(m) == MSG_KEYS and m["priority"] == "MESSAGE_PRIORITY_HIGH"
                assert set(m["renderDetails"]) == {"messageTitle"}
                meta = m["sourceMetadata"]
                assert set(meta) == {"tool", "conversationId", "stepIndex", "rootConversationId", "contentKind"}
                assert meta["contentKind"] == "CONTENT_KIND_CONVERSATION"
                assert meta["conversationId"] == m["sender"] == meta["tool"]["conversationId"]
                assert set(meta["tool"]["toolCall"]) == {"id", "name", "argumentsJson", "thinkingSignature"}
                assert meta["tool"]["toolCall"]["name"] in {"invoke_subagent", "send_message"}
                assert isinstance(json.loads(meta["tool"]["toolCall"]["argumentsJson"]), dict)
    assert seen == 5


# ---------------------------------------------------------------------------
# conversation_summaries.db
# ---------------------------------------------------------------------------


@KIND
def test_the_summary_schema_is_the_recorded_one(gemini: Path, kind: str) -> None:
    path = home_of(gemini, kind) / "conversation_summaries.db"
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        objects = {(t, n) for t, n in conn.execute("SELECT type, name FROM sqlite_master WHERE sql IS NOT NULL")}
        sqls = [r[0] for r in conn.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY rowid")]
        info = [(r[1], r[2].lower(), r[3], r[4], r[5]) for r in conn.execute("PRAGMA table_info(conversation_summaries)")]
        parents = [(r[1], r[2].lower(), r[3], r[5]) for r in conn.execute("PRAGMA table_info(conversation_parents)")]
    finally:
        conn.close()
    assert objects == SUMMARY_OBJECTS
    assert info == SUMMARY_TABLE
    assert parents == [("conversation_id", "text", 1, 1), ("parent_id", "text", 1, 0)]  # WITHOUT ROWID
    assert sqls == list(af.SUMMARIES_SCHEMA)


@KIND
def test_summary_rows_have_the_recorded_types_and_values(gemini: Path, kind: str) -> None:
    for conv, r in rows(home_of(gemini, kind)).items():
        assert UUID.match(conv)
        assert r["status"] == "CASCADE_RUN_STATUS_IDLE"
        assert r["source"] == r["battle_id"] == r["winning_conversation_id"] == r["group_id"] == ""
        assert r["not_fully_idle"] == 0 and r["killed"] == 0
        assert ROW_TIME.match(r["last_modified_time"]) and ROW_TIME.match(r["last_user_input_time"])
        assert isinstance(r["raw_summary"], bytes) and r["raw_summary"]
        assert r["workspace_uris"] == "" or all(u.startswith("file:///") for u in json.loads(r["workspace_uris"]))
        assert type(r["step_count"]) is int and r["step_count"] > 0
        if r["parent_conversation_id"]:
            assert (r["agent_name"], r["nesting_depth"], r["title"], r["preview"]) == ("self", 1, "", "")
            assert r["last_user_input_time"] == af.ZERO_TIME and r["last_user_input_step_index"] == -1
        else:
            assert (r["agent_name"], r["nesting_depth"]) == ("", 0)


@KIND
def test_step_count_is_the_number_of_steps_of_the_transcript(gemini: Path, kind: str) -> None:
    for conv, r in rows(home_of(gemini, kind)).items():
        if r["app_data_dir"] == af.HOME_NAMES[kind] and conv in BRAIN[kind]:
            steps = [s for s in full(gemini, kind, conv) if isinstance(s, dict)]
            assert r["step_count"] == len(steps), conv


def test_the_cli_rows_have_no_title_and_the_cli_project(gemini: Path) -> None:
    own = rows(home_of(gemini, "cli"))
    assert set(own) == ROWS_OWN["cli"]
    for r in own.values():
        assert r["app_data_dir"] == "antigravity-cli" and r["project_id"] == af.CLI_PROJECT
        assert r["title"] == ""
        assert json.loads(r["workspace_uris"]) == [f"file://{af.CLI_WORK}"]
    assert own[af.PLAIN]["preview"] == "Answer with one word: lantern"
    assert own[af.PARENT]["last_user_input_step_index"] == 6
    assert own[af.PLAIN]["last_user_input_step_index"] == -1


def test_the_desktop_database_also_lists_the_cli_conversations(gemini: Path) -> None:
    desk = rows(home_of(gemini, "desktop"))
    own = {c for c, r in desk.items() if r["app_data_dir"] == "antigravity"}
    cli = {c for c, r in desk.items() if r["app_data_dir"] == "antigravity-cli"}
    assert own == ROWS_OWN["desktop"]
    assert cli == ROWS_OWN["cli"]
    assert not any((home_of(gemini, "desktop") / "brain" / c).exists() for c in cli)
    cli_rows = rows(home_of(gemini, "cli"))
    for c in cli:
        assert desk[c] == cli_rows[c]


def test_desktop_rows_have_titles_and_the_two_workspace_forms(gemini: Path) -> None:
    desk = rows(home_of(gemini, "desktop"))
    for c in (af.NO_WORKSPACE, af.CANCELED, af.DESKTOP_PARENT):
        assert desk[c]["title"] and desk[c]["preview"] == desk[c]["title"]
    for c in (af.NO_WORKSPACE, af.CANCELED):
        assert (desk[c]["workspace_uris"], desk[c]["project_id"]) == ("", af.NO_PROJECT)
    for c in (af.DESKTOP_PARENT, af.DESKTOP_CHILD):
        assert json.loads(desk[c]["workspace_uris"]) == [f"file://{af.DESKTOP_WORK}"]
        assert UUID.match(desk[c]["project_id"])
    assert desk[af.DESKTOP_CHILD]["parent_conversation_id"] == af.DESKTOP_PARENT
    assert desk[af.DESKTOP_PARENT]["last_user_input_step_index"] == 12


def test_the_child_rows_name_their_parents(gemini: Path) -> None:
    assert rows(home_of(gemini, "cli"))[af.CHILD]["parent_conversation_id"] == af.PARENT
    assert rows(home_of(gemini, "desktop"))[af.DESKTOP_CHILD]["parent_conversation_id"] == af.DESKTOP_PARENT
