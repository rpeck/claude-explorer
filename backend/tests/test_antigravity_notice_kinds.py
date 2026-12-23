"""#170 G4b: the notice kinds of Antigravity's SYSTEM_MESSAGE and CHECKPOINT steps.

The G4 brief ("G4b"): ``Message.notice_kind`` gets "system-message" and
"checkpoint", with the labels "System message" and "Checkpoint", and G1's
projection uses them for ``SYSTEM_MESSAGE`` and ``CHECKPOINT`` steps instead
of "system-reminder". The store reads each message through
``backend.store._parse_message``, and the exports and MCP name a message with
``backend.model_names.sender_label``.

Synthetic data only: the G0 fake homes, copied into an archive with G3's
copier, then read and projected as G4a's adapter will (``read_steps`` on the
archive copy, ``project_conversation``).
"""

from __future__ import annotations

import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from backend.antigravity.copier import TRANSCRIPTS_DIR, sync_home
from backend.antigravity.transcript import project_conversation, read_steps
from backend.archive_sync import SyncReport
from backend.model_names import NOTICE_LABELS, sender_label
from backend.store import _parse_message
from backend.tests import antigravity_fake as af

CODER = "170 G4b coder"
NEW_KINDS = {"system-message": "System message", "checkpoint": "Checkpoint"}
OLD_LABELS = {
    "task-notification": "Task notification",
    "bash-notification": "Bash notification",
    "scheduled-task": "Scheduled task",
    "system-reminder": "System reminder",
}
#: A conversation of the CLI home with a CHECKPOINT step (the fake has none).
CHECKPOINTED = af._cid(0x4B1)
CHECKPOINT_TEXT = "Checkpoint: the bed plan is saved."
LOADED_TEXT = "The garden plan was loaded."
T0 = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def sys_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The private copies of the summary read go to a temp folder of this test."""
    folder = tmp_path / "systmp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture
def archive(tmp_path: Path) -> Path:
    """The CLI home of the fake, plus one conversation with a CHECKPOINT step,
    copied into an archive folder with G3's copier."""
    home = af.build_antigravity_home(tmp_path / "gemini", "cli")
    logs = af.system_dir(home, CHECKPOINTED) / "logs"
    logs.mkdir(parents=True)
    (logs / "transcript_full.jsonl").write_bytes(af.encode_lines([
        af.user_input(0, T0, "Save the bed plan."),
        af.system_message(1, T0, "system", LOADED_TEXT),
        af.step(2, "CHECKPOINT", "SYSTEM", "DONE", T0, content=CHECKPOINT_TEXT),
        af.planner(3, T0, content="Saved."),
    ]))
    out = tmp_path / "data" / "antigravity" / "abc123def456"
    report = SyncReport()
    sync_home(home, out, report)
    assert report.counts.get("errors", 0) == 0, report.warnings
    return out


def _project(archive: Path, conv: str) -> dict[str, Any]:
    copy = archive / TRANSCRIPTS_DIR / f"{conv}.jsonl"
    assert copy.is_file(), f"the copier did not copy {conv}"
    return project_conversation(conv, read_steps(copy))


def _notices(conv: dict[str, Any]) -> list[dict[str, Any]]:
    return [m for m in conv["chat_messages"] if m.get("notice_kind")]


def _with_text(messages: list[dict[str, Any]], text: str) -> dict[str, Any]:
    (found,) = [m for m in messages if text in m["text"]]
    return found


# ---------------------------------------------------------------------------
# The projection gives the new kinds
# ---------------------------------------------------------------------------


def test_system_message_steps_are_system_message_notices(archive: Path) -> None:
    parent = _notices(_project(archive, af.PARENT))
    report = _with_text(parent, "Regular files: 1")
    stopped = _with_text(parent, "subagents and background tasks have been stopped")
    child_task = _with_text(_notices(_project(archive, af.CHILD)), "Count the files in the garden folder")
    assert [report["notice_kind"], stopped["notice_kind"], child_task["notice_kind"]] == ["system-message"] * 3


def test_checkpoint_step_is_a_checkpoint_notice(archive: Path) -> None:
    notices = _notices(_project(archive, CHECKPOINTED))
    assert _with_text(notices, CHECKPOINT_TEXT)["notice_kind"] == "checkpoint"
    assert _with_text(notices, LOADED_TEXT)["notice_kind"] == "system-message"


def test_the_new_kinds_pass_the_store_parser_unchanged(archive: Path) -> None:
    notices = _notices(_project(archive, CHECKPOINTED)) + _notices(_project(archive, af.PARENT))
    assert {m["notice_kind"] for m in notices} == set(NEW_KINDS)
    for m in notices:
        parsed = _parse_message(m)
        assert parsed.notice_kind == m["notice_kind"]
        assert parsed.model_dump(mode="json")["notice_kind"] == m["notice_kind"]
        assert parsed.text == m["text"]


def test_turns_are_not_notices(archive: Path) -> None:
    conv = _project(archive, CHECKPOINTED)
    turns = [m for m in conv["chat_messages"] if m["text"] in ("Save the bed plan.", "Saved.")]
    assert [m["sender"] for m in turns] == ["human", "assistant"]
    assert all(not m.get("notice_kind") for m in turns)
    assert len(_notices(conv)) == 2


# ---------------------------------------------------------------------------
# The model and the labels (exports, MCP)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", list(NEW_KINDS), ids=["sysmsg", "checkpoint"])
def test_message_model_accepts_the_new_kind(kind: str) -> None:
    raw = {
        "uuid": "m-1", "sender": "assistant", "text": "x", "content": [{"type": "text", "text": "x"}],
        "created_at": "2026-12-17T09:00:00Z", "notice_kind": kind,
    }
    assert _parse_message(raw).notice_kind == kind


@pytest.mark.parametrize("kind", list(NEW_KINDS), ids=["sysmsg", "checkpoint"])
def test_sender_label_names_the_new_kind(kind: str) -> None:
    assert NOTICE_LABELS.get(kind) == NEW_KINDS[kind]
    message = type("M", (), {"notice_kind": kind, "sender": "assistant"})()
    assert sender_label(message, "Antigravity") == NEW_KINDS[kind]


def test_the_old_labels_stay() -> None:
    for kind, label in OLD_LABELS.items():
        assert NOTICE_LABELS[kind] == label


def test_a_reply_names_its_model_with_the_assistant_label(archive: Path) -> None:
    replies = [m for m in _project(archive, af.PARENT)["chat_messages"]
               if m["sender"] == "assistant" and not m.get("notice_kind") and m["text"]]
    assert replies
    for m in replies:
        assert sender_label(_parse_message(m), "Antigravity") == f"Antigravity {af.MODEL}"
