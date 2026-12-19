"""G1 (issue #170): the Antigravity transcript reader, ``backend/antigravity/transcript.py``.

The interface is the orchestrator's G1 brief (``_orchestration/170/G1-G2-BRIEF.md``):

* ``read_steps(copy, revisions=()) -> StepsRead`` (frozen: ``steps`` sorted by
  ``step_index``, ``damaged_lines``, ``partial_last_line``). Revisions are read
  oldest first, then the copy; for a ``step_index`` the newest file wins, and
  inside one file a later line wins (plan 4.1, "Readers read the copy and its
  revisions together").
* ``message_uuid(conversation_id, step_index, part=0)``: UUID5 of
  ``f"{conversation_id}/step/{step_index}/{part}"`` in its own namespace.
* ``project_conversation(conversation_id, read, *, truncated_source=False)``:
  the dict shape of Codex ``project_rollout``, plus ``has_turn`` (plan A6),
  with the step mapping and the pairing rules of plan A8.

The data comes from ``backend.tests.antigravity_fake``. Shapes that the fake
does not hold (a RUNNING step that a later line marks DONE, revisions, two
calls with one result, extra results, a CHECKPOINT step) are built here with
the fake's public helpers. No test reads a real ``~/.gemini``.

Every test that needs the coder's module is ``xfail(strict=True)`` until G1
lands, and it must fail with an ImportError (the module does not exist yet).
"""

from __future__ import annotations

import json
import re
import sys
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import FrozenInstanceError, is_dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from backend.store import _parse_message, resolve_active_branch
from backend.tests import antigravity_fake as af
from backend.tests import codex_fake as cf

REPO_ROOT = Path(__file__).resolve().parents[2]
T0 = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)
# The keys of a Codex conversation dict that the store, search, the exports, and
# MCP read (backend/sources/codex.py, backend/store.py). Checked against Codex below.
CONV_KEYS = {
    "uuid", "chat_messages", "current_leaf_message_uuid", "model", "created_at", "updated_at",
    "incomplete", "incomplete_reasons", "warnings",
}
# The marker that the existing step view reads as an error (backend/cc_steps.py:_codex_error).
ERROR_MARK = re.compile(r"\[(status: (failed|declined)|exit code -?[1-9]\d*)\]\s*\Z")


def _cid(n: int) -> str:
    return f"a6000000-0000-4000-8000-{n:012x}"


def _s(n: int) -> datetime:
    return T0 + timedelta(seconds=n)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _tr() -> Any:
    from backend.antigravity import transcript  # the coder's module (170 G1)

    return transcript


def _project(cid: str, copy: Path, revisions: Sequence[Path] = (), *, truncated: bool = False) -> dict[str, Any]:
    t = _tr()
    return t.project_conversation(cid, t.read_steps(copy, revisions), truncated_source=truncated)


def _write(path: Path, lines: list[dict[str, Any] | str], *, final_newline: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(af.encode_lines(lines, final_newline=final_newline))
    return path


def _logs(root: Path, kind: af.Kind, cid: str) -> Path:
    return af.system_dir(root / af.HOME_NAMES[kind], cid) / "logs"


def _full(root: Path, kind: af.Kind, cid: str) -> Path:
    return _logs(root, kind, cid) / "transcript_full.jsonl"


def _blocks(conv: dict[str, Any], type_: str | None = None) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    for m in conv["chat_messages"]:
        for b in m.get("content") or []:
            if isinstance(b, dict) and (type_ is None or b.get("type") == type_):
                yield m, b


def _texts(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(_texts(c.get("text") if isinstance(c, dict) else c) for c in content)
    return ""


def _dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _call(conv: dict[str, Any], needle: str) -> dict[str, Any]:
    """The one tool_use block whose data holds ``needle`` (an argument value)."""
    found = [b for _, b in _blocks(conv, "tool_use") if needle in _dump(b)]
    assert len(found) == 1, f"tool_use blocks holding {needle!r}: {found}"
    return found[0]


def _results(conv: dict[str, Any], call_id: Any) -> list[dict[str, Any]]:
    return [b for _, b in _blocks(conv, "tool_result") if b.get("tool_use_id") == call_id]


def _result_text(conv: dict[str, Any], call_id: Any) -> str:
    return "\n".join(_texts(b.get("content")) for b in _results(conv, call_id))


def _is_error(result: dict[str, Any]) -> bool:
    return result.get("is_error") is True or bool(ERROR_MARK.search(_texts(result.get("content"))))


def _strings(obj: Any) -> Iterator[str]:
    """Every string value (never a key) in ``obj``."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list | tuple):
        for v in obj:
            yield from _strings(v)


def _messages_with(conv: dict[str, Any], needle: str) -> list[dict[str, Any]]:
    return [m for m in conv["chat_messages"] if needle in _dump(m)]


def _when(text: str) -> datetime:
    return datetime.fromisoformat(text)


def _request(home_root: Path, kind: af.Kind, cid: str, index: int) -> str:
    """The text inside ``<USER_REQUEST>`` of a fake step, written independently of the reader."""
    for line in _full(home_root, kind, cid).read_text(encoding="utf-8").splitlines():
        step = json.loads(line)
        if step["step_index"] == index:
            return step["content"].split("<USER_REQUEST>\n", 1)[1].split("\n</USER_REQUEST>", 1)[0]
    raise AssertionError(f"no step {index}")


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def gemini(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """``~/.gemini`` with the fake CLI and desktop homes (read only in this module)."""
    root = tmp_path_factory.mktemp("gem")
    af.build_antigravity_home(root, "cli")
    af.build_antigravity_home(root, "desktop")
    return root


#: Every fake conversation that has a transcript, with its home.
TRANSCRIPTS = [("cli", c) for c in af.ALL_CLI if c != af.SUMMARY_ONLY] + [("desktop", c) for c in af.ALL_DESKTOP]

PAIRING = _cid(0x901)


def pairing_lines() -> list[dict[str, Any] | str]:
    """Two calls and one result; results after a response with no calls and after a user
    input; one call with two results."""
    return [
        af.user_input(0, _s(0), "Check the kale and the chard files."),
        af.planner(1, _s(0), tool_calls=[
            af.tool_call("run_command", CommandLine="cat kale.txt", WaitMsBeforeAsync=5000, toolSummary="kale"),
            af.tool_call("run_command", CommandLine="cat chard.txt", WaitMsBeforeAsync=5000, toolSummary="chard"),
        ]),
        af.result(2, _s(5), af.command_body(0, "kale leaves\r\n"), exit_code=0),
        af.planner(3, _s(6), content="Only the kale file answered."),
        af.result(4, _s(7), "Late output that belongs to no call."),
        af.user_input(5, _s(8), "Write the beet file."),
        af.result(6, _s(9), "Output after the user spoke."),
        af.planner(7, _s(10), tool_calls=[af.tool_call("write_file", Content="beet\n", Overwrite=True,
                                                       Path="/home/fixture/garden/beet.txt")]),
        af.result(8, _s(11), "Created file."),
        af.result(9, _s(12), "A second result for the same call."),
        af.planner(10, _s(13), content="Wrote the beet file."),
    ]


# ---------------------------------------------------------------------------
# Oracles: checked without the coder's module (bidirectional, TESTING.md §2)
# ---------------------------------------------------------------------------


def _codex_conversation(tmp_path: Path) -> dict[str, Any]:
    """A Codex legacy rollout with a user message, a call, its output, and a reply."""
    from backend.codex.projection import project_rollout
    from backend.codex.rollout import read_rollout

    tid, cwd = "019a9000-0000-7000-8000-0000000000aa", "/home/fixture/proj"
    path = cf.write_rollout(tmp_path / "rollout.jsonl", [
        cf.session_meta(T0, tid, cwd=cwd, history_mode="legacy"),
        cf.turn_context(_s(1), "turn-1", cwd=cwd, model="gpt-5.4-codex"),
        cf.response_item(_s(2), cf.message("user", cf.input_text("Count the seeds."))),
        cf.response_item(_s(3), cf.function_call("call_1", "shell", {"command": ["wc", "-w", "seeds.txt"]})),
        cf.response_item(_s(4), cf.function_call_output("call_1", "2 seeds.txt")),
        cf.response_item(_s(5), cf.message("assistant", cf.output_text("Two."))),
    ])
    return project_rollout(read_rollout(path).records, thread_id=tid)


def test_the_codex_oracle_has_the_shape_this_module_compares_against(tmp_path: Path) -> None:
    codex = _codex_conversation(tmp_path)
    assert CONV_KEYS <= set(codex)
    assert {m["sender"] for m in codex["chat_messages"]} == {"human", "assistant"}
    assert {b["type"] for _, b in _blocks(codex)} >= {"text", "tool_use", "tool_result"}
    for m in codex["chat_messages"]:
        _parse_message(m)  # the store reads Codex messages through this


def test_the_extra_cases_hold_the_shapes_they_claim(tmp_path: Path) -> None:
    lines = pairing_lines()
    types = [x["type"] for x in lines if isinstance(x, dict)]
    assert types == ["USER_INPUT", "PLANNER_RESPONSE", "GENERIC", "PLANNER_RESPONSE", "GENERIC", "USER_INPUT",
                     "GENERIC", "PLANNER_RESPONSE", "GENERIC", "GENERIC", "PLANNER_RESPONSE"]
    assert len(lines[1]["tool_calls"]) == 2  # type: ignore[index]
    partial = _write(tmp_path / "p.jsonl", [af.user_input(0, T0, "x")], final_newline=False)
    assert not partial.read_bytes().endswith(b"\n")
    whole = _write(tmp_path / "w.jsonl", [af.user_input(0, T0, "x")])
    assert whole.read_bytes().endswith(b"\n")
    # The fake's DAMAGED case: one damaged line in the middle, and a last line without a newline.
    root = tmp_path / "gem"
    af.build_antigravity_home(root, "cli")
    raw = _full(root, "cli", af.DAMAGED).read_bytes()
    assert af.DAMAGED_LINE.encode() in raw and raw.endswith(af.PARTIAL_LINE.encode())
    # transcript.jsonl of LONG cuts one step and names the field.
    short = [json.loads(x) for x in (_logs(root, "cli", af.LONG) / "transcript.jsonl").read_text().splitlines()]
    assert [s["step_index"] for s in short if s.get("truncated_fields")] == [2]


# ---------------------------------------------------------------------------
# read_steps
# ---------------------------------------------------------------------------


def test_steps_read_is_a_frozen_dataclass_with_the_three_fields(tmp_path: Path) -> None:
    read = _tr().read_steps(_write(tmp_path / "c.jsonl", [af.user_input(0, T0, "Hello beds.")]))
    assert is_dataclass(read)
    assert (len(read.steps), read.damaged_lines, read.partial_last_line) == (1, 0, False)
    with pytest.raises(FrozenInstanceError):
        read.damaged_lines = 5  # type: ignore[misc]


def test_a_missing_file_and_an_empty_file_are_empty_reads(tmp_path: Path) -> None:
    t = _tr()
    for read in (t.read_steps(tmp_path / "none.jsonl"), t.read_steps(_write(tmp_path / "e.jsonl", []))):
        assert (read.steps, read.damaged_lines, read.partial_last_line) == ([], 0, False)


def test_steps_are_sorted_by_step_index(tmp_path: Path) -> None:
    copy = _write(tmp_path / "c.jsonl", [
        af.planner(3, _s(3), content="three"), af.user_input(1, _s(1), "one"), af.planner(2, _s(2), content="two"),
    ])
    assert [s["step_index"] for s in _tr().read_steps(copy).steps] == [1, 2, 3]


def test_the_fake_damaged_transcript_counts_one_damaged_line_and_ignores_the_partial_last_line(gemini: Path) -> None:
    read = _tr().read_steps(_full(gemini, "cli", af.DAMAGED))
    assert [s["step_index"] for s in read.steps] == [0, 1, 3, 4]
    assert read.damaged_lines == 1
    assert read.partial_last_line is True


def test_a_complete_json_last_line_without_a_newline_is_still_ignored(tmp_path: Path) -> None:
    copy = _write(tmp_path / "c.jsonl", [af.user_input(0, T0, "q"), af.planner(1, T0, content="a")],
                  final_newline=False)
    read = _tr().read_steps(copy)
    assert [s["step_index"] for s in read.steps] == [0]
    assert (read.partial_last_line, read.damaged_lines) == (True, 0)


def test_lines_that_are_not_json_objects_are_damaged_and_blank_lines_are_skipped(tmp_path: Path) -> None:
    copy = _write(tmp_path / "c.jsonl", [
        af.user_input(0, T0, "q"), "", "[1, 2]", '"a string"', "42", "null", "",
        af.planner(1, T0, content="a"),
    ])
    read = _tr().read_steps(copy)
    assert [s["step_index"] for s in read.steps] == [0, 1]
    assert read.damaged_lines == 4
    assert read.partial_last_line is False


def test_a_later_line_of_one_file_wins_so_a_running_step_becomes_done(tmp_path: Path) -> None:
    copy = _write(tmp_path / "c.jsonl", [
        af.user_input(0, _s(0), "Name a winter crop."),
        af.planner(1, _s(1), content="Half a rep", status="RUNNING"),
        af.planner(1, _s(2), content="Whole reply: garlic.", status="DONE"),
    ])
    steps = _tr().read_steps(copy).steps
    assert [s["step_index"] for s in steps] == [0, 1]
    assert (steps[1]["status"], steps[1]["content"]) == ("DONE", "Whole reply: garlic.")


def _revisions(tmp_path: Path) -> tuple[Path, Path, Path]:
    """rev-1 (oldest), rev-2, and the copy (newest); step 2 is only in rev-1."""
    rev1 = _write(tmp_path / "c.rev-1.jsonl", [
        af.user_input(0, _s(0), "First question, old wording."),
        af.planner(1, _s(1), content="Old answer."),
        af.planner(2, _s(2), content="Only in the oldest revision."),
    ])
    rev2 = _write(tmp_path / "c.rev-2.jsonl", [
        af.user_input(0, _s(0), "First question."),
        af.planner(1, _s(1), content="Middle answer."),
    ])
    copy = _write(tmp_path / "c.jsonl", [
        af.planner(1, _s(1), content="New answer."),
        af.user_input(3, _s(3), "Second question."),
        af.planner(4, _s(4), content="Reply four."),
    ])
    return rev1, rev2, copy


def test_the_newest_file_wins_and_a_step_only_a_revision_holds_stays(tmp_path: Path) -> None:
    rev1, rev2, copy = _revisions(tmp_path)
    steps = {s["step_index"]: s for s in _tr().read_steps(copy, [rev1, rev2]).steps}
    assert sorted(steps) == [0, 1, 2, 3, 4]
    assert "First question.\n" in steps[0]["content"]  # rev-2 is newer than rev-1
    assert steps[1]["content"] == "New answer."  # the copy is newest
    assert steps[2]["content"] == "Only in the oldest revision."


def test_the_order_of_the_revisions_argument_says_which_is_older(tmp_path: Path) -> None:
    rev1, rev2, copy = _revisions(tmp_path)
    steps = {s["step_index"]: s for s in _tr().read_steps(copy, [rev2, rev1]).steps}
    assert "old wording" in steps[0]["content"]
    assert steps[1]["content"] == "New answer."


def test_a_missing_copy_still_reads_its_revisions(tmp_path: Path) -> None:
    rev1, _, _ = _revisions(tmp_path)
    steps = _tr().read_steps(tmp_path / "gone.jsonl", [rev1]).steps
    assert [s["step_index"] for s in steps] == [0, 1, 2]


def test_a_projection_of_revisions_shows_each_step_once_with_its_newest_text(tmp_path: Path) -> None:
    rev1, rev2, copy = _revisions(tmp_path)
    conv = _project(_cid(0x902), copy, [rev1, rev2])
    values = list(_strings(conv["chat_messages"]))
    assert not any("Old answer." in v or "Middle answer." in v for v in values)
    assert len(_messages_with(conv, "New answer.")) == 1
    assert len(_messages_with(conv, "Only in the oldest revision.")) == 1


# ---------------------------------------------------------------------------
# message_uuid
# ---------------------------------------------------------------------------


def test_message_uuid_is_a_stable_uuid5_of_conversation_step_and_part() -> None:
    mu = _tr().message_uuid
    cid = af.PLAIN
    value = mu(cid, 3, 1)
    assert uuid.UUID(value).version == 5 and str(uuid.UUID(value)) == value
    assert value == mu(cid, 3, 1)
    assert mu(cid, 3) == mu(cid, 3, 0)
    assert len({mu(cid, 3, 0), mu(cid, 3, 1), mu(cid, 4, 0), mu(af.TOOLS, 3, 0)}) == 4


def test_message_uuid_uses_its_own_namespace() -> None:
    name = f"{af.PLAIN}/step/3/0"
    codex_ns = uuid.uuid5(uuid.NAMESPACE_URL, "https://github.com/rpeck/claude-explorer/codex")
    shared = {str(uuid.uuid5(ns, name)) for ns in
              (uuid.NAMESPACE_URL, uuid.NAMESPACE_DNS, uuid.NAMESPACE_OID, uuid.NAMESPACE_X500, codex_ns)}
    assert _tr().message_uuid(af.PLAIN, 3, 0) not in shared


def test_message_ids_come_from_message_uuid_and_a_user_step_uses_part_0(gemini: Path) -> None:
    t = _tr()
    read = t.read_steps(_full(gemini, "cli", af.PARENT))
    conv = t.project_conversation(af.PARENT, read)
    ids = [m["uuid"] for m in conv["chat_messages"]]
    assert len(ids) == len(set(ids))
    allowed = {t.message_uuid(af.PARENT, s["step_index"], p) for s in read.steps for p in range(16)}
    assert set(ids) <= allowed
    users = [s for s in read.steps if s["type"] == "USER_INPUT"]
    assert [s["step_index"] for s in users] == [0, 6]
    for s in users:
        request = _request(gemini, "cli", af.PARENT, s["step_index"])
        (m,) = [m for m in conv["chat_messages"] if m["sender"] == "human" and m["text"].strip() == request]
        assert m["uuid"] == t.message_uuid(af.PARENT, s["step_index"], 0)


def test_a_step_keeps_its_message_id_when_running_becomes_done(tmp_path: Path) -> None:
    cid = _cid(0x903)
    head = [af.user_input(0, _s(0), "Name a winter crop."), af.planner(1, _s(1), content="Half a rep", status="RUNNING")]
    before = _project(cid, _write(tmp_path / "a.jsonl", head))
    after = _project(cid, _write(tmp_path / "b.jsonl", [*head, af.planner(1, _s(2), content="Whole reply: garlic.")]))
    assert [m["uuid"] for m in before["chat_messages"]] == [m["uuid"] for m in after["chat_messages"]]
    assert not any("Half a rep" in v for v in _strings(after["chat_messages"]))
    assert len(_messages_with(after, "Whole reply: garlic.")) == 1


# ---------------------------------------------------------------------------
# The shape the store reads (Codex project_rollout)
# ---------------------------------------------------------------------------


def test_the_dict_has_the_codex_conversation_keys_and_types(gemini: Path, tmp_path: Path) -> None:
    codex = _codex_conversation(tmp_path)
    conv = _project(af.TOOLS, _full(gemini, "cli", af.TOOLS))
    for key in CONV_KEYS:
        assert key in conv, key
        assert type(conv[key]) is type(codex[key]), (key, conv[key], codex[key])
    assert conv["uuid"] == af.TOOLS
    assert conv["has_turn"] is True


def test_messages_and_tool_blocks_have_the_codex_fields(gemini: Path, tmp_path: Path) -> None:
    codex = _codex_conversation(tmp_path)
    conv = _project(af.TOOLS, _full(gemini, "cli", af.TOOLS))
    codex_msg = codex["chat_messages"][0]
    for m in conv["chat_messages"]:
        assert set(codex_msg) <= set(m), set(codex_msg) - set(m)
        for key, value in codex_msg.items():
            if value is not None and m[key] is not None:
                assert type(m[key]) is type(value), (key, m[key])
        assert m["sender"] in ("human", "assistant")
    for type_ in ("tool_use", "tool_result"):
        codex_keys = {k for _, b in _blocks(codex, type_) for k in b}
        ours = [b for _, b in _blocks(conv, type_)]
        assert ours, type_
        for b in ours:
            assert codex_keys <= set(b), (type_, codex_keys - set(b))
    for _, b in _blocks(conv, "tool_use"):
        assert isinstance(b["input"], dict) and isinstance(b["id"], str) and b["id"]
    for _, b in _blocks(conv, "tool_result"):
        assert isinstance(b["content"], list)
        assert all(isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str)
                   for c in b["content"])


@pytest.mark.parametrize("name", ["transcript_full.jsonl", "transcript.jsonl"], ids=["full", "short"])
@pytest.mark.parametrize(("kind", "cid"), TRANSCRIPTS, ids=[c[-3:] for _, c in TRANSCRIPTS])
def test_the_store_parses_every_message_and_the_leaf_reaches_all_of_them(
    gemini: Path, kind: af.Kind, cid: str, name: str
) -> None:
    conv = _project(cid, _logs(gemini, kind, cid) / name, truncated=name == "transcript.jsonl")
    msgs = conv["chat_messages"]
    assert msgs, "every fake conversation has a turn"
    json.dumps(conv)  # the caches and MCP serialize it
    for m in msgs:
        _parse_message(m)
    assert conv["current_leaf_message_uuid"] == msgs[-1]["uuid"]
    assert resolve_active_branch(msgs, conv["current_leaf_message_uuid"]) == msgs
    ids = [b["id"] for _, b in _blocks(conv, "tool_use")]
    assert len(ids) == len(set(ids)), "tool ids are unique in a conversation"
    for call_id in ids:
        assert len(_results(conv, call_id)) <= 1, "a result pairs with one call, a call with one result"


# ---------------------------------------------------------------------------
# USER_INPUT
# ---------------------------------------------------------------------------


def test_user_input_shows_only_the_request_and_keeps_the_metadata_in_the_raw_data(gemini: Path) -> None:
    conv = _project(af.TOOLS, _full(gemini, "cli", af.TOOLS))
    user = [m for m in conv["chat_messages"] if m["sender"] == "human"]
    assert len(user) == 1
    m = user[0]
    assert m["text"].strip() == _request(gemini, "cli", af.TOOLS, 0)
    visible = m["text"] + "\n" + "\n".join(b.get("text") or "" for b in m["content"] if b.get("type") == "text")
    for hidden in ("USER_REQUEST", "ADDITIONAL_METADATA", "USER_SETTINGS_CHANGE", "The current local time is",
                   "Model Selection"):
        assert hidden not in visible, hidden
    raw = _dump(m)
    assert "The current local time is" in raw
    assert "Model Selection" in raw
    assert _when(m["created_at"]) == datetime(2026, 12, 17, 9, 5, 0, tzinfo=UTC)


def test_user_input_without_the_tag_shows_its_whole_content(tmp_path: Path) -> None:
    text = "Plant the beds by the gate. Grüße 🌱"
    copy = _write(tmp_path / "c.jsonl", [af.step(0, "USER_INPUT", "USER_EXPLICIT", "DONE", T0, content=text)])
    conv = _project(_cid(0x904), copy)
    (m,) = conv["chat_messages"]
    assert (m["sender"], m["text"].strip()) == ("human", text)


def test_an_at_mention_stays_in_the_user_text(gemini: Path) -> None:
    conv = _project(af.NO_WORKSPACE, _full(gemini, "desktop", af.NO_WORKSPACE))
    (m,) = [m for m in conv["chat_messages"] if m["sender"] == "human"]
    assert m["text"].strip() == f"@[{af.DESKTOP_WORK}]"


# ---------------------------------------------------------------------------
# PLANNER_RESPONSE
# ---------------------------------------------------------------------------


def test_a_reply_has_its_text_and_its_model(gemini: Path) -> None:
    conv = _project(af.PLAIN, _full(gemini, "cli", af.PLAIN))
    (reply,) = [m for m in conv["chat_messages"] if m["sender"] == "assistant"]
    assert reply["text"].strip() == "lantern"
    assert reply["model"] == af.MODEL


def test_a_reply_keeps_its_thinking_as_a_thinking_block(gemini: Path) -> None:
    conv = _project(af.PARENT, _full(gemini, "cli", af.PARENT))
    thinking = [b["thinking"].strip() for _, b in _blocks(conv, "thinking")]
    assert "A subagent with shell access can count the files." in thinking


def test_each_tool_call_gets_a_tool_block_paired_with_its_result(gemini: Path) -> None:
    conv = _project(af.TOOLS, _full(gemini, "cli", af.TOOLS))
    write = _call(conv, "kale chard")
    count = _call(conv, "wc -w seeds.txt")
    assert "Created file." in _result_text(conv, write["id"])
    assert "2 seeds.txt" in _result_text(conv, count["id"])
    assert "Created file." not in _result_text(conv, count["id"])
    assert not any(_is_error(r) for _, r in _blocks(conv, "tool_result"))


def test_a_canceled_reply_with_no_text_says_it_was_canceled(gemini: Path) -> None:
    conv = _project(af.CANCELED, _full(gemini, "desktop", af.CANCELED))
    replies = [m for m in conv["chat_messages"] if m["sender"] == "assistant"]
    assert any("cancel" in m["text"].lower() for m in replies), [m["text"] for m in replies]


# ---------------------------------------------------------------------------
# GENERIC: the pairing rules (plan A8, Council C3)
# ---------------------------------------------------------------------------


def test_two_calls_and_one_result_the_second_call_says_no_result_recorded(tmp_path: Path) -> None:
    conv = _project(PAIRING, _write(tmp_path / "c.jsonl", pairing_lines()))
    kale, chard = _call(conv, "cat kale.txt"), _call(conv, "cat chard.txt")
    assert "kale leaves" in _result_text(conv, kale["id"])
    assert "No result recorded" not in _result_text(conv, kale["id"])
    assert "No result recorded" in _result_text(conv, chard["id"]) + _dump(chard)


def test_a_result_never_pairs_with_a_call_of_another_response_or_across_a_user_input(tmp_path: Path) -> None:
    conv = _project(PAIRING, _write(tmp_path / "c.jsonl", pairing_lines()))
    call_ids = {b["id"] for _, b in _blocks(conv, "tool_use")}
    for text in ("Late output that belongs to no call.", "Output after the user spoke."):
        holders = [b for _, b in _blocks(conv, "tool_result") if text in _texts(b.get("content"))]
        assert len(holders) == 1, text  # its own result block
        assert holders[0].get("tool_use_id") not in call_ids, text
    chard = _call(conv, "cat chard.txt")
    assert "Late output" not in _result_text(conv, chard["id"])


def test_a_user_input_closes_the_open_calls_so_a_later_result_does_not_pair(tmp_path: Path) -> None:
    copy = _write(tmp_path / "c.jsonl", [
        af.user_input(0, _s(0), "Print the radish file."),
        af.planner(1, _s(1), tool_calls=[af.tool_call("run_command", CommandLine="cat radish.txt")]),
        af.user_input(2, _s(2), "Stop, print the turnip file instead."),
        af.result(3, _s(3), "radish output that came too late"),
    ])
    conv = _project(_cid(0x90B), copy)
    radish = _call(conv, "cat radish.txt")
    assert "too late" not in _result_text(conv, radish["id"])
    assert "No result recorded" in _result_text(conv, radish["id"]) + _dump(radish)
    (late,) = [b for _, b in _blocks(conv, "tool_result") if "too late" in _texts(b.get("content"))]
    assert late.get("tool_use_id") != radish["id"]


def test_an_extra_result_after_a_paired_one_is_its_own_result_block(tmp_path: Path) -> None:
    conv = _project(PAIRING, _write(tmp_path / "c.jsonl", pairing_lines()))
    beet = _call(conv, "beet.txt")
    assert "Created file." in _result_text(conv, beet["id"])
    assert "A second result" not in _result_text(conv, beet["id"])
    extra = [b for _, b in _blocks(conv, "tool_result") if "A second result for the same call." in _texts(b.get("content"))]
    assert len(extra) == 1 and extra[0].get("tool_use_id") != beet["id"]


def test_an_error_step_gives_an_error_result_with_its_error_text(gemini: Path) -> None:
    conv = _project(af.NO_WORKSPACE, _full(gemini, "desktop", af.NO_WORKSPACE))
    read = _call(conv, f'"{af.DESKTOP_WORK}"')  # the read_file call: its Path is the whole value
    (result,) = _results(conv, read["id"])
    assert _is_error(result)
    assert "path is a directory, not a file" in _texts(result.get("content"))
    listing = _call(conv, f"ls -la {af.DESKTOP_WORK}")
    assert not any(_is_error(r) for r in _results(conv, listing["id"]))


def test_the_exit_code_goes_into_the_result(tmp_path: Path) -> None:
    copy = _write(tmp_path / "c.jsonl", [
        af.user_input(0, _s(0), "Run the check."),
        af.planner(1, _s(0), tool_calls=[af.tool_call("run_command", CommandLine="./check-soil")]),
        af.result(2, _s(3), "Nothing printed.", exit_code=7),
        af.planner(3, _s(4), content="It stopped."),
    ])
    conv = _project(_cid(0x905), copy)
    (result,) = _results(conv, _call(conv, "check-soil")["id"])
    assert result.get("exit_code") == 7 or re.search(r"\b7\b", _texts(result.get("content"))), result


@pytest.mark.parametrize(("kind", "parent", "child", "role"), [
    ("cli", af.PARENT, af.CHILD, "Seed Counter"),
    ("desktop", af.DESKTOP_PARENT, af.DESKTOP_CHILD, "Tree Counter"),
], ids=["cli", "desktop"])
def test_invoke_subagent_records_the_child_conversation_id(
    gemini: Path, kind: af.Kind, parent: str, child: str, role: str
) -> None:
    conv = _project(parent, _full(gemini, kind, parent))
    call = _call(conv, role)
    assert child in _dump(call), call
    assert "Created the following subagent" in _result_text(conv, call["id"])


# ---------------------------------------------------------------------------
# Notices and fallbacks
# ---------------------------------------------------------------------------


def test_system_messages_are_folded_notices_with_their_text(gemini: Path) -> None:
    conv = _project(af.PARENT, _full(gemini, "cli", af.PARENT))
    notices = [m for m in conv["chat_messages"] if m.get("notice_kind")]
    report = [m for m in notices if "Regular files: 1" in m["text"]]
    stopped = [m for m in notices if "subagents and background tasks have been stopped" in m["text"]]
    assert len(report) == 1 and len(stopped) == 1
    for m in notices:
        assert _parse_message(m).notice_kind == m["notice_kind"]


def test_a_checkpoint_is_a_folded_notice_and_system_steps_alone_are_not_a_turn(tmp_path: Path) -> None:
    # CHECKPOINT is a known type that no recording holds yet; its text is assumed to be in "content".
    copy = _write(tmp_path / "c.jsonl", [
        af.system_message(0, _s(0), "system", "The garden plan was loaded."),
        af.step(1, "CHECKPOINT", "SYSTEM", "DONE", _s(1), content="Checkpoint: the bed plan is saved."),
    ])
    conv = _project(_cid(0x906), copy)
    notices = [m for m in conv["chat_messages"] if m.get("notice_kind")]
    assert any("the bed plan is saved" in m["text"] for m in notices)
    assert any("The garden plan was loaded." in m["text"] for m in notices)
    assert conv["has_turn"] is False


def test_a_damaged_line_gives_one_notice_with_the_count(tmp_path: Path) -> None:
    copy = _write(tmp_path / "c.jsonl", [
        af.user_input(0, _s(0), "Answer with one word: mulch"), "{broken", af.planner(1, _s(1), content="mulch"),
        '{"step_index":', "not json at all",
    ])
    conv = _project(_cid(0x907), copy)
    counted = [v for v in _strings(conv) if re.search(r"\b3\b", v) and re.search(r"(?i)\bline", v)]
    # One sentence with the count. A message repeats its text in its content
    # block, and a warning may repeat it too, so count distinct sentences.
    assert len(set(counted)) == 1, counted
    # At most one message holds it: never one notice per damaged line.
    holders = [m for m in conv["chat_messages"] if any(v in counted for v in _strings(m))]
    assert len(holders) <= 1, holders
    assert any("mulch" in m["text"] for m in conv["chat_messages"] if m["sender"] == "assistant")


def test_a_clean_conversation_has_no_notices(gemini: Path) -> None:
    conv = _project(af.PLAIN, _full(gemini, "cli", af.PLAIN))
    assert not [m for m in conv["chat_messages"] if m.get("notice_kind")]
    assert not conv["warnings"] and not conv["incomplete_reasons"] and not conv.get("notices")


def test_a_truncated_source_gives_an_incomplete_notice_per_cut_step(tmp_path: Path) -> None:
    home, cid = tmp_path / "antigravity-cli", _cid(0x908)
    long_a, long_b = "row a\n" * 900, "row b\n" * 900
    logs = af.write_conversation(home, cid, [
        af.user_input(0, _s(0), "Print both lists."),
        af.planner(1, _s(0), tool_calls=[af.tool_call("run_command", CommandLine="cat a"),
                                         af.tool_call("run_command", CommandLine="cat b")]),
        af.result(2, _s(2), af.command_body(0, long_a), exit_code=0),
        af.result(3, _s(3), af.command_body(0, long_b), exit_code=0),
        af.planner(4, _s(4), content="Both lists are long."),
    ], db=False)

    def incomplete(conv: dict[str, Any]) -> list[str]:
        return [v for v in _strings(conv) if "incomplete" in v.lower()]

    assert len(incomplete(_project(cid, logs / "transcript.jsonl", truncated=True))) >= 2
    assert incomplete(_project(cid, logs / "transcript.jsonl", truncated=False)) == []
    assert incomplete(_project(cid, logs / "transcript_full.jsonl", truncated=True)) == []


def test_the_fake_long_output_from_transcript_jsonl_is_marked_incomplete(gemini: Path) -> None:
    conv = _project(af.LONG, _logs(gemini, "cli", af.LONG) / "transcript.jsonl", truncated=True)
    assert [v for v in _strings(conv) if "incomplete" in v.lower()]


def test_an_unknown_step_type_is_a_labeled_block_with_the_raw_step(gemini: Path) -> None:
    conv = _project(af.UNKNOWN_TYPE, _full(gemini, "cli", af.UNKNOWN_TYPE))
    (m,) = _messages_with(conv, "A step of a kind that Explorer does not know.")
    assert af.UNKNOWN_STEP_TYPE in _dump(m["content"])
    assert af.UNKNOWN_STEP_TYPE in _dump(_parse_message(m).model_dump(mode="json"))


def test_an_unknown_tool_still_shows_with_its_arguments_and_result(gemini: Path) -> None:
    conv = _project(af.UNKNOWN_TYPE, _full(gemini, "cli", af.UNKNOWN_TYPE))
    shown = _dump([_parse_message(m).model_dump(mode="json") for m in conv["chat_messages"]])
    assert af.UNKNOWN_TOOL in shown
    assert "https://example.com/seeds" in shown
    assert "Opened the tab." in shown
    assert "The catalog is open." in shown


# ---------------------------------------------------------------------------
# has_turn (plan A6)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("kind", "cid"), [
    ("cli", af.PLAIN), ("cli", af.TIMEOUT), ("cli", af.CHILD), ("desktop", af.CANCELED),
], ids=["plain", "timeout", "child", "canceled"])
def test_a_conversation_with_a_user_or_model_step_has_a_turn(gemini: Path, kind: af.Kind, cid: str) -> None:
    assert _project(cid, _full(gemini, kind, cid))["has_turn"] is True


def test_an_unknown_step_type_alone_is_a_turn(tmp_path: Path) -> None:
    copy = _write(tmp_path / "c.jsonl", [af.step(0, af.UNKNOWN_STEP_TYPE, "SYSTEM", "DONE", T0, content="?")])
    conv = _project(_cid(0x909), copy)
    assert conv["has_turn"] is True
    assert conv["chat_messages"], "a step of an unknown type never shows as nothing"


def test_an_empty_read_has_no_turn_and_no_messages(tmp_path: Path) -> None:
    conv = _project(_cid(0x90A), tmp_path / "none.jsonl")
    assert conv["has_turn"] is False
    assert conv["chat_messages"] == []


# ---------------------------------------------------------------------------
# The MCP closure (brief: "the new modules import only the standard library,
# orjson, and backend modules that the MCP bundle already has")
# ---------------------------------------------------------------------------


def test_the_module_imports_only_what_the_mcp_bundle_already_has() -> None:
    _tr()  # the analyzer returns empty sets for a missing module, so check it exists first
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    try:
        import mcpb_import_closure  # type: ignore[import-not-found]
    finally:
        sys.path.pop(0)
    packages = {"mcp_server", "backend", "cli", "fetcher"}
    internal, external = mcpb_import_closure.compute_closure(
        entry_module="backend.antigravity.transcript", project_root=REPO_ROOT, project_packages=packages)
    mcp_internal, mcp_external = mcpb_import_closure.compute_closure(
        entry_module="mcp_server.server", project_root=REPO_ROOT, project_packages=packages)
    assert "backend.antigravity.transcript" in internal
    assert external <= mcp_external | {"orjson"}, external - mcp_external
    new = {m for m in internal if m == "backend.antigravity" or m.startswith("backend.antigravity.")}
    assert internal - new <= mcp_internal, (internal - new) - mcp_internal
