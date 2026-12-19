"""#170 G1: unit tests of ``backend/antigravity/transcript.py`` on the synthetic homes.

The tester's acceptance tests live in another file.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from backend.antigravity.transcript import (
    CANCELED_TEXT,
    NO_RESULT,
    NOTICE_KIND,
    StepsRead,
    message_uuid,
    project_conversation,
    read_steps,
)
from backend.model_names import sender_label
from backend.models import Message
from backend.tests import antigravity_fake as fake

T0 = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
CID = "00000000-0000-4000-8000-0000000000c1"


@pytest.fixture(scope="module")
def gemini(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("gemini")
    fake.build_antigravity_home(root, "cli")
    fake.build_antigravity_home(root, "desktop")
    return root


def _logs(gemini: Path, conv: str, kind: str = "cli") -> Path:
    return fake.system_dir(gemini / fake.HOME_NAMES[kind], conv) / "logs"


def _project(gemini: Path, conv: str, kind: str = "cli", *, short: bool = False) -> dict[str, Any]:
    name = "transcript.jsonl" if short else "transcript_full.jsonl"
    return project_conversation(conv, read_steps(_logs(gemini, conv, kind) / name), truncated_source=short)


def _blocks(conv: dict[str, Any], type_: str) -> list[dict[str, Any]]:
    return [b for m in conv["chat_messages"] for b in m["content"] if b["type"] == type_]


def _write(path: Path, lines: list[dict[str, Any] | str], final_newline: bool = True) -> Path:
    path.write_bytes(fake.encode_lines(lines, final_newline=final_newline))
    return path


# ---------------------------------------------------------------------------
# read_steps
# ---------------------------------------------------------------------------


def test_read_skips_damaged_and_partial_lines(gemini: Path) -> None:
    read = read_steps(_logs(gemini, fake.DAMAGED) / "transcript_full.jsonl")
    assert [s["step_index"] for s in read.steps] == [0, 1, 3, 4]
    assert read.damaged_lines == 1
    assert read.partial_last_line is True


def test_missing_file_is_an_empty_read(tmp_path: Path) -> None:
    assert read_steps(tmp_path / "nope.jsonl") == StepsRead(steps=[], damaged_lines=0, partial_last_line=False)


def test_union_of_revisions_newest_file_and_later_line_win(tmp_path: Path) -> None:
    rev = _write(tmp_path / "c.rev-1.jsonl", [
        fake.user_input(0, T0, "old"), fake.planner(1, T0, content="only in the revision"),
        "not json", fake.planner(2, T0, content="old two"),
    ])
    copy = _write(tmp_path / "c.jsonl", [
        fake.user_input(0, T0, "new"), "not json",
        fake.planner(2, T0, content="running", status="RUNNING"), fake.planner(2, T0, content="done"),
        "", "[1, 2]",
    ])
    read = read_steps(copy, [rev])
    assert [s["step_index"] for s in read.steps] == [0, 1, 2]
    assert "new" in read.steps[0]["content"]
    assert read.steps[1]["content"] == "only in the revision"
    assert (read.steps[2]["status"], read.steps[2]["content"]) == ("DONE", "done")
    assert read.damaged_lines == 2  # the shared "not json" once, and the array
    assert read.partial_last_line is False


def test_message_uuid_is_stable_and_distinct() -> None:
    assert message_uuid(CID, 3) == message_uuid(CID, 3, 0)
    assert len({message_uuid(CID, 3), message_uuid(CID, 3, 1), message_uuid(CID, 4), message_uuid("x", 3)}) == 4


# ---------------------------------------------------------------------------
# project_conversation on the fake
# ---------------------------------------------------------------------------


def test_plain_user_and_reply(gemini: Path) -> None:
    conv = _project(gemini, fake.PLAIN)
    user, reply = conv["chat_messages"]
    assert (user["sender"], user["text"]) == ("human", "Answer with one word: lantern")
    assert "<ADDITIONAL_METADATA>" in user["raw"]["content"] and "<USER_SETTINGS_CHANGE>" in user["raw"]["content"]
    assert (reply["sender"], reply["text"], reply["model"]) == ("assistant", "lantern", fake.MODEL)
    assert reply["parent_message_uuid"] == user["uuid"] == message_uuid(fake.PLAIN, 0)
    assert conv["current_leaf_message_uuid"] == reply["uuid"]
    assert (conv["model"], conv["has_turn"], conv["warnings"], conv["incomplete"]) == (fake.MODEL, True, [], False)
    assert conv["created_at"] == conv["updated_at"] == "2026-12-17T09:00:00Z"


def test_tool_calls_pair_with_their_results(gemini: Path) -> None:
    conv = _project(gemini, fake.TOOLS)
    uses, results = _blocks(conv, "tool_use"), _blocks(conv, "tool_result")
    assert [u["name"] for u in uses] == ["write_file", "run_command"]
    assert [r["tool_use_id"] for r in results] == [u["id"] for u in uses]
    assert "Created file." in results[0]["content"][0]["text"]
    assert results[1]["exit_code"] == 0 and results[1]["is_error"] is False
    assert uses[0]["input"]["Path"] == f"{fake.CLI_WORK}/seeds.txt"


def test_failed_command_keeps_its_exit_code(gemini: Path) -> None:
    (result,) = _blocks(_project(gemini, fake.FAILED), "tool_result")
    assert result["exit_code"] == 1


def test_error_result_and_mention(gemini: Path) -> None:
    conv = _project(gemini, fake.NO_WORKSPACE, "desktop")
    assert conv["chat_messages"][0]["text"] == f"@[{fake.DESKTOP_WORK}]"
    first, second = _blocks(conv, "tool_result")
    assert first["is_error"] is True and "path is a directory" in first["content"][0]["text"]
    assert second["is_error"] is False


def test_canceled_reply_says_so(gemini: Path) -> None:
    reply = _project(gemini, fake.CANCELED, "desktop")["chat_messages"][-1]
    assert reply["text"] == CANCELED_TEXT
    assert reply["content"][0]["type"] == "thinking"


def test_subagent_call_records_the_child_and_system_messages_are_notices(gemini: Path) -> None:
    conv = _project(gemini, fake.PARENT)
    (use,) = _blocks(conv, "tool_use")
    assert use["name"] == "invoke_subagent" and use["child_conversation_id"] == fake.CHILD
    notices = [m for m in conv["chat_messages"] if m.get("notice_kind")]
    assert [m["notice_kind"] for m in notices] == ["system-message", "system-message"]
    assert "Regular files: 1" in notices[0]["text"]


def test_unknown_step_type_and_tool_are_labeled_fallbacks(gemini: Path) -> None:
    conv = _project(gemini, fake.UNKNOWN_TYPE)
    (use,) = _blocks(conv, "tool_use")
    assert use["name"] == fake.UNKNOWN_TOOL and fake.UNKNOWN_TOOL in use["unsupported"]
    fallback = next(m for m in conv["chat_messages"] if "raw" in m and m["sender"] == "assistant")
    assert fake.UNKNOWN_STEP_TYPE in fallback["text"] and fallback["raw"]["type"] == fake.UNKNOWN_STEP_TYPE
    assert len(conv["warnings"]) == 2


def test_damaged_line_is_one_notice(gemini: Path) -> None:
    conv = _project(gemini, fake.DAMAGED)
    first = conv["chat_messages"][0]
    assert first["notice_kind"] == NOTICE_KIND and first["text"].startswith("1 line ")
    assert [m["text"] for m in conv["chat_messages"] if m["sender"] == "human"] == [
        "Answer with one word: compost", "And once more?"]


def test_truncated_source_gives_incomplete_notices_and_decodes_args(gemini: Path) -> None:
    conv = _project(gemini, fake.LONG, short=True)
    notes = [m for m in conv["chat_messages"] if m.get("notice_kind")]
    assert len(notes) == 1 and "content" in notes[0]["text"]
    assert notes[0]["uuid"] == message_uuid(fake.LONG, 2, 1)
    assert conv["incomplete"] is True
    assert _blocks(conv, "tool_use")[0]["input"]["CommandLine"] == "cat rows.txt"
    assert not [m for m in _project(gemini, fake.LONG)["chat_messages"] if m.get("notice_kind")]


def test_timeout_has_a_turn(gemini: Path) -> None:
    conv = _project(gemini, fake.TIMEOUT)
    assert conv["has_turn"] is True and [m["sender"] for m in conv["chat_messages"]] == ["human"]


# ---------------------------------------------------------------------------
# Pairing rules on small synthetic transcripts
# ---------------------------------------------------------------------------


def _conv(tmp_path: Path, lines: list[dict[str, Any] | str]) -> dict[str, Any]:
    return project_conversation(CID, read_steps(_write(tmp_path / "t.jsonl", lines)))


def test_missing_and_extra_results(tmp_path: Path) -> None:
    conv = _conv(tmp_path, [
        fake.user_input(0, T0, "go"),
        fake.planner(1, T0, tool_calls=[fake.tool_call("run_command", CommandLine="a"),
                                        fake.tool_call("run_command", CommandLine="b")]),
        fake.result(2, T0, "one", exit_code=0),
        fake.user_input(3, T0, "again"),
        fake.result(4, T0, "stray"),
    ])
    reply, _, stray = conv["chat_messages"][1:]
    results = [b for b in reply["content"] if b["type"] == "tool_result"]
    assert [r["content"][0]["text"].endswith("one") for r in results] == [True, False]
    assert results[1]["content"][0]["text"] == NO_RESULT
    assert stray["content"][0]["type"] == "tool_result" and stray["content"][0]["tool_use_id"] is None


def test_result_never_pairs_with_another_response(tmp_path: Path) -> None:
    conv = _conv(tmp_path, [
        fake.planner(0, T0, tool_calls=[fake.tool_call("read_file", Path="x")]),
        fake.planner(1, T0, content="moved on"),
        fake.system_message(2, T0, "system", "note"),
        fake.result(3, T0, "late"),
    ])
    first = conv["chat_messages"][0]
    assert [b["content"][0]["text"] for b in first["content"] if b["type"] == "tool_result"] == [NO_RESULT]
    assert conv["chat_messages"][-1]["content"][0]["tool_use_id"] is None


def test_system_message_does_not_end_the_pairing_window(tmp_path: Path) -> None:
    conv = _conv(tmp_path, [
        fake.planner(0, T0, tool_calls=[fake.tool_call("run_command", CommandLine="a")]),
        fake.system_message(1, T0, "system", "note"),
        fake.result(2, T0, "done", exit_code=0),
    ])
    (result,) = _blocks(conv, "tool_result")
    assert result["exit_code"] == 0 and result["tool_use_id"] == "step-0-0"


def test_only_system_steps_have_no_turn(tmp_path: Path) -> None:
    lines: list[dict[str, Any] | str] = [fake.system_message(0, T0, "system", "setup"),
                                         fake.step(1, "CHECKPOINT", "SYSTEM", "DONE", T0, content="cp")]
    conv = _conv(tmp_path, lines)
    assert conv["has_turn"] is False
    assert [m["notice_kind"] for m in conv["chat_messages"]] == ["system-message", "checkpoint"]
    # The model accepts both kinds, and the exports and MCP label them.
    assert [sender_label(Message.model_validate(m), "Antigravity") for m in conv["chat_messages"]] == [
        "System message", "Checkpoint"]


def test_unknown_type_from_the_system_still_has_a_turn(tmp_path: Path) -> None:
    conv = _conv(tmp_path, [fake.step(0, "NEW_KIND", "SYSTEM", "DONE", T0)])
    assert conv["has_turn"] is True and conv["chat_messages"]


def test_bad_child_id_is_not_recorded(tmp_path: Path) -> None:
    body = "Created the following subagent:\n" + json.dumps({"conversationId": "../../etc"})
    conv = _conv(tmp_path, [
        fake.planner(0, T0, tool_calls=[fake.tool_call("invoke_subagent", Prompt="p", Role="r", TypeName="self")]),
        fake.result(1, T0, body),
    ])
    assert "child_conversation_id" not in _blocks(conv, "tool_use")[0]
