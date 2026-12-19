"""#170 G0: unit tests of ``cli/antigravity_report.py`` on a tiny synthetic home.

The tester's acceptance tests (``test_antigravity_report.py``) use the full fake.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from backend import config
from backend.config import ANTIGRAVITY_HOMES_ENV
from cli.antigravity_report import build_report, format_report

CID = "00000000-0000-4000-8000-0000000000aa"
SECRET = "zz-private-text"


def _step(**kw: object) -> bytes:
    return json.dumps(kw).encode() + b"\n"


def _home(root: Path) -> Path:
    gen = root / "brain" / CID / ".system_generated"
    (gen / "logs").mkdir(parents=True)
    (gen / "subagents").mkdir()
    (gen / "messages").mkdir()
    (gen / "subagents" / "a.json").write_text("{}")
    (gen / "messages" / "m.json").write_text("{}")
    (gen / "logs" / "transcript_full.jsonl").write_bytes(
        _step(type="USER_INPUT", source="USER_EXPLICIT", status="DONE", content=SECRET)
        + _step(type="PLANNER_RESPONSE", source="MODEL", status="DONE",
                tool_calls=[{"name": "run_command", "args": {}}, {"name": SECRET, "args": {}}])
        + b"not json\n"
        + _step(type=SECRET, source=SECRET, status=SECRET)
        # A last line with no newline is not parsed: Antigravity may still be writing it.
        + _step(type="GENERIC", source="MODEL", status="DONE", truncated_fields=["content"]).rstrip(b"\n")
    )
    (gen / "logs" / "transcript.jsonl").write_bytes(
        _step(type="GENERIC", source="MODEL", status="DONE", truncated_fields=["content"])
    )
    # A folder with only the short transcript: its steps count.
    other = root / "brain" / "00000000-0000-4000-8000-0000000000bb" / ".system_generated" / "logs"
    other.mkdir(parents=True)
    (other / "transcript.jsonl").write_bytes(
        _step(type="CHECKPOINT", source="SYSTEM", status="RUNNING") + b'{"type": "USER_INP'
    )
    (root / "conversations").mkdir()
    (root / "conversations" / f"{CID}.db").write_bytes(b"x")
    (root / "conversation_summaries.db").write_bytes(b"\0" * 1024)
    return root


def test_counts(tmp_path: Path) -> None:
    report = build_report([_home(tmp_path / "h"), tmp_path / "missing"])
    one, two = report["homes"]
    assert (one["index"], one["state"], two["index"], two["state"]) == (0, "found", 1, "missing")
    assert one["brain_folders"] == 2
    assert one["conversation_dbs"] == 1
    assert one["summary_db"] == {"exists": True, "size_mib": 0.0}
    assert one["transcripts"]["transcript_full.jsonl"] == {
        "files": 1, "unreadable": 0, "lines": 5, "damaged_lines": 1, "no_final_newline": 1, "truncated_lines": 0,
    }
    assert one["transcripts"]["transcript.jsonl"] == {
        "files": 2, "unreadable": 0, "lines": 3, "damaged_lines": 0, "no_final_newline": 1, "truncated_lines": 1,
    }
    # No GENERIC: one is in the short transcript of a folder that has the full one,
    # and one is a last line with no newline.
    assert {k: v for k, v in one["step_types"].items() if v} == {
        "USER_INPUT": 1, "PLANNER_RESPONSE": 1, "CHECKPOINT": 1, "other": 1,
    }
    assert one["step_sources"]["other"] == 1 and one["step_statuses"]["RUNNING"] == 1
    assert {k: v for k, v in one["tools"].items() if v} == {"run_command": 1, "other": 1}
    assert (one["subagent_files"], one["message_files"]) == (1, 1)
    assert two["brain_folders"] == 0


def test_output_holds_no_text_path_or_id(tmp_path: Path) -> None:
    report = build_report([_home(tmp_path / "h")])
    for out in (json.dumps(report), format_report(report)):
        assert SECRET not in out and CID not in out and str(tmp_path) not in out


def test_empty_and_missing_homes(tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()
    (tmp_path / "file").write_text("x")
    report = build_report([tmp_path / "empty", tmp_path / "file"])
    assert [h["state"] for h in report["homes"]] == ["found", "missing"]
    assert report["homes"][0]["summary_db"]["exists"] is False
    assert "Home 1: missing" in format_report(report)
    assert "No Antigravity home is set." in format_report(build_report([]))


@pytest.mark.skipif(sys.platform == "win32", reason="chmod 000 does not block reads on Windows")
def test_unreadable_transcript_is_counted(tmp_path: Path) -> None:
    root = _home(tmp_path / "h")
    path = root / "brain" / CID / ".system_generated" / "logs" / "transcript_full.jsonl"
    path.chmod(0)
    try:
        report = build_report([root])
    finally:
        path.chmod(0o600)
    assert report["homes"][0]["transcripts"]["transcript_full.jsonl"]["unreadable"] == 1


def test_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from cli.main import main

    monkeypatch.setenv(ANTIGRAVITY_HOMES_ENV, str(_home(tmp_path / "h")))
    config.get_settings.cache_clear()
    try:
        out = CliRunner().invoke(main, ["antigravity-report", "--json"])
        text = CliRunner().invoke(main, ["antigravity-report"])
    finally:
        config.get_settings.cache_clear()
    assert out.exit_code == 0 and text.exit_code == 0
    assert json.loads(out.output)["homes"][0]["brain_folders"] == 2
    assert "Home 0: found" in text.output
