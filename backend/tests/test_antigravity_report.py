"""G0 and G2: the Antigravity shape report (``claude-explorer antigravity-report``, issue #170).

Plan §5 (G0, G2) and §6. The report runs on users' machines, so it holds counts
and fixed names only: no message text, no path, no title, and no id. It is
read-only. Version 2 (G2) reads ``conversation_summaries.db`` only through the
shared private-copy reader: ``sqlite3.connect`` never gets a path in a home.

The layout (``build_report(homes)``), fixed by the orchestrator on 2026-12-18::

    {"report_version": 4,
     "homes": [                                  # in the order of the homes given
       {"index": 0,                              # never the path
        "state": "found" | "missing",            # a path that is a file is missing
        "brain_folders": int,                    # every subfolder of brain/
        "conversation_dbs": int,                 # conversations/*.db files
        "raw_only_conversations": int,           # version 3 (G8b): conversations/*.pb with no transcript
        "summary_db": {"exists": bool, "size_mib": float},   # rounded to 0.1
        "unreadable_folders": int,
        "transcripts": {"transcript_full.jsonl": S, "transcript.jsonl": S},
        "step_types": {...}, "step_sources": {...}, "step_statuses": {...},
        "tools": {...},
        "subagent_files": int,                   # subagents/*.json
        "message_files": int,                    # messages/*.json, read.json too
        "summary_rows": R,                       # version 2 (G2)
        "chunks": C}]}                           # version 4 (G7a)

    S = {"files", "unreadable", "lines", "damaged_lines", "no_final_newline", "truncated_lines"}
    C = {"conversations", "more_than_one_chunk", "more_lines_than_whole_log", "no_whole_log"}  # logs/chunks/
    R = {"own_home": int,           # rows that read_summaries keeps (A5)
         "other_homes": int,        # rows with another home's app_data_dir
         "without_brain": int,      # own rows with no brain/<id>/ folder
         "brain_without_row": int,  # brain/ subfolders that name no own row
         "with_parent": int,        # own rows with a parent (conversation_parents included)
         "fell_back": bool}         # the summary read fell back (then the counts are 0)

  The names of R were chosen by the G2 tester (the brief named the counts only).
  A missing home has R at 0 and ``fell_back`` False.

- The four counters always hold every known value and "other", from 0. A
  missing home has the same keys, all 0.
- ``lines`` counts every line, also a last line with no newline. That line
  counts in ``no_final_newline`` only: it is not damaged (Antigravity may
  still be writing it), and it adds no step. Blank lines are skipped and not
  counted.
- ``damaged_lines``: complete lines that are not a JSON object (valid JSON
  that is not an object is damaged too).
- Truncated: ``truncated_fields`` is present and not empty.
- The step and tool totals come from ``transcript_full.jsonl``, else from
  ``transcript.jsonl``: one file per conversation, as the reader (plan A2).
- A missing, non-string, or unknown type, source, status, or tool name
  counts only as "other".
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from click.testing import CliRunner

from backend.tests import antigravity_fake as af
from backend.tests._platform_home import patch_home

VAR = "CLAUDE_EXPLORER_ANTIGRAVITY_HOMES"

_HOOKS: list[Any] = []
_HOOKED = False


def _dispatch(event: str, args: tuple[Any, ...]) -> None:
    for hook in _HOOKS:
        hook(event, args)


def _add_hook(hook: Any) -> None:
    """Audit hooks cannot be removed: one dispatcher, and a list the tests change."""
    global _HOOKED
    if not _HOOKED:
        sys.addaudithook(_dispatch)
        _HOOKED = True
    _HOOKS.append(hook)
FILES = ("transcript_full.jsonl", "transcript.jsonl")
S_KEYS = ("files", "unreadable", "lines", "damaged_lines", "no_final_newline", "truncated_lines")
COUNTERS = {
    "step_types": af.STEP_TYPES,
    "step_sources": af.STEP_SOURCES,
    "step_statuses": af.STEP_STATUSES,
    "tools": af.KNOWN_TOOLS,
}
V2_KEY = "summary_rows"
#: Version 3 (G8b): conversations/*.pb files with no transcript in brain/.
V3_KEY = "raw_only_conversations"
#: Version 4 (G7a): the chunk copies of the step log (agy 1.6).
V4_KEY = "chunks"
R_KEYS = ("own_home", "other_homes", "without_brain", "brain_without_row", "with_parent", "fell_back")
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}")


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """A fake user home, the two fake homes, a missing third home, and an empty temp folder."""
    from backend import config

    root = tmp_path / "root"
    user = patch_home(monkeypatch, root / "user")
    user.mkdir(parents=True)
    gemini = user / ".gemini"
    cli = af.build_antigravity_home(gemini, "cli")
    desktop = af.build_antigravity_home(gemini, "desktop")
    missing = gemini / "antigravity-ide"
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp))
    homes = [cli, desktop, missing]
    monkeypatch.setenv(VAR, os.pathsep.join(str(h) for h in homes))
    config.get_settings.cache_clear()
    yield SimpleNamespace(root=root, cli=cli, desktop=desktop, missing=missing, homes=homes, tmp=tmp)
    config.get_settings.cache_clear()


def v1(home: dict[str, Any]) -> dict[str, Any]:
    """The version-1 part of a home's report (G0's keys)."""
    return {k: v for k, v in home.items() if k not in (V2_KEY, V3_KEY, V4_KEY)}


def r_counts(own: int, other: int, no_brain: int, brain_only: int, parents: int, fell_back: bool) -> dict[str, Any]:
    return dict(zip(R_KEYS, (own, other, no_brain, brain_only, parents, fell_back), strict=True))


def build(homes: list[Path]) -> dict[str, Any]:
    from cli.antigravity_report import build_report

    return build_report(homes)


def text(report: dict[str, Any]) -> str:
    from cli.antigravity_report import format_report

    return format_report(report)


def run_cli(*args: str) -> Any:
    from cli.main import main

    return CliRunner().invoke(main, ["antigravity-report", *args], catch_exceptions=False)


def bucket(value: Any, known: tuple[str, ...]) -> str:
    return value if isinstance(value, str) and value in known else "other"


def zero_home(index: int, state: str = "missing") -> dict[str, Any]:
    return {
        "index": index,
        "state": state,
        "brain_folders": 0,
        "conversation_dbs": 0,
        "summary_db": {"exists": False, "size_mib": 0.0},
        "unreadable_folders": 0,
        "transcripts": {name: dict.fromkeys(S_KEYS, 0) for name in FILES},
        **{key: dict.fromkeys((*known, "other"), 0) for key, known in COUNTERS.items()},
        "subagent_files": 0,
        "message_files": 0,
    }


def expected_home(home: Path, index: int) -> dict[str, Any]:
    """The report of one readable home, counted here straight from the files (the test oracle)."""
    if not home.is_dir():
        return zero_home(index)
    out = zero_home(index, "found")
    brain = sorted(p for p in (home / "brain").iterdir() if p.is_dir()) if (home / "brain").is_dir() else []
    summary = home / "conversation_summaries.db"
    out["brain_folders"] = len(brain)
    out["conversation_dbs"] = len(list((home / "conversations").glob("*.db")))
    if summary.is_file():
        out["summary_db"] = {"exists": True, "size_mib": round(summary.stat().st_size / 2**20, 1)}
    for folder in brain:
        system = folder / ".system_generated"
        out["subagent_files"] += len(list((system / "subagents").glob("*.json")))
        out["message_files"] += len(list((system / "messages").glob("*.json")))
        chosen: list[dict[str, Any]] | None = None
        for name in FILES:
            path = system / "logs" / name
            if not path.is_file():
                continue
            parts = path.read_bytes().split(b"\n")
            complete, tail = parts[:-1], parts[-1]
            t = out["transcripts"][name]
            t["files"] += 1
            if tail.strip():
                t["lines"] += 1
                t["no_final_newline"] += 1
            steps = []
            for raw in complete:
                if not raw.strip():
                    continue
                t["lines"] += 1
                try:
                    obj = json.loads(raw)
                except ValueError:
                    obj = None
                if not isinstance(obj, dict):
                    t["damaged_lines"] += 1
                    continue
                t["truncated_lines"] += 1 if obj.get("truncated_fields") else 0
                steps.append(obj)
            if chosen is None:
                chosen = steps
        for s in chosen or []:
            out["step_types"][bucket(s.get("type"), af.STEP_TYPES)] += 1
            out["step_sources"][bucket(s.get("source"), af.STEP_SOURCES)] += 1
            out["step_statuses"][bucket(s.get("status"), af.STEP_STATUSES)] += 1
            for call in s.get("tool_calls") or []:
                out["tools"][bucket(call.get("name"), af.KNOWN_TOOLS)] += 1
    return out


def snapshot(root: Path) -> dict[str, Any]:
    """Every folder and file under root, with size, mtime, and content hash."""
    out: dict[str, Any] = {}
    for dirpath, dirs, files in os.walk(root):
        for d in dirs:
            out[os.path.relpath(os.path.join(dirpath, d), root)] = "dir"
        for f in files:
            p = Path(dirpath) / f
            st = p.stat()
            out[os.path.relpath(p, root)] = (st.st_size, st.st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
    return out


# ---------------------------------------------------------------------------
# The oracle itself (no coder code): it must see what the fake holds
# ---------------------------------------------------------------------------


def test_the_oracle_counts_the_cases_of_the_fake(env: SimpleNamespace) -> None:
    cli = expected_home(env.cli, 0)
    assert (cli["brain_folders"], cli["conversation_dbs"]) == (10, 9)
    assert cli["summary_db"] == {"exists": True, "size_mib": 0.0}
    full, short = cli["transcripts"]["transcript_full.jsonl"], cli["transcripts"]["transcript.jsonl"]
    assert (full["files"], full["damaged_lines"], full["no_final_newline"], full["truncated_lines"]) == (10, 1, 1, 0)
    assert (short["files"], short["damaged_lines"], short["no_final_newline"], short["truncated_lines"]) == (10, 1, 1, 1)
    assert cli["step_types"]["other"] == 1 and cli["tools"]["other"] == 1
    assert (cli["subagent_files"], cli["message_files"]) == (1, 5)
    desk = expected_home(env.desktop, 1)
    assert (desk["brain_folders"], desk["conversation_dbs"], desk["subagent_files"], desk["message_files"]) == (4, 4, 1, 4)
    assert desk["step_statuses"]["ERROR"] == 1 and desk["step_statuses"]["CANCELED"] == 1
    assert desk["tools"]["read_file"] == 1
    assert expected_home(env.missing, 2) == zero_home(2)


# ---------------------------------------------------------------------------
# Counts
# ---------------------------------------------------------------------------


def test_report_version_is_4_and_the_homes_keep_their_order(env: SimpleNamespace) -> None:
    from cli.antigravity_report import REPORT_VERSION

    report = build(env.homes)
    assert set(report) == {"report_version", "homes"}
    assert REPORT_VERSION == 4
    assert report["report_version"] == 4
    assert [(h["index"], h["state"]) for h in report["homes"]] == [(0, "found"), (1, "found"), (2, "missing")]


def test_the_report_is_json_safe(env: SimpleNamespace) -> None:
    report = build(env.homes)
    assert json.loads(json.dumps(report)) == report


@pytest.mark.parametrize("index", [0, 1], ids=["cli", "desk"])
def test_a_found_home_gives_the_counts_of_its_files(env: SimpleNamespace, index: int) -> None:
    assert v1(build(env.homes)["homes"][index]) == expected_home(env.homes[index], index)


def test_every_counter_holds_every_known_value_and_other(env: SimpleNamespace) -> None:
    for home in build(env.homes)["homes"]:
        for key, known in COUNTERS.items():
            assert set(home[key]) == {*known, "other"}, (home["index"], key)
        for name in FILES:
            assert set(home["transcripts"][name]) == set(S_KEYS)


def test_a_missing_home_and_a_file_have_every_key_at_zero(env: SimpleNamespace) -> None:
    a_file = env.root / "not-a-home"
    a_file.write_text("x", encoding="utf-8")
    report = build([env.missing, a_file])
    assert [v1(h) for h in report["homes"]] == [zero_home(0), zero_home(1)]
    assert not env.missing.exists()


def test_an_empty_home_is_found_with_zero_counts(tmp_path: Path) -> None:
    empty = tmp_path / "empty-home"
    empty.mkdir()
    assert [v1(h) for h in build([empty])["homes"]] == [zero_home(0, "found")]


def test_blank_lines_are_skipped_and_a_json_line_that_is_not_an_object_is_damaged(env: SimpleNamespace) -> None:
    base = expected_home(env.cli, 0)["transcripts"]["transcript_full.jsonl"]
    at = af._t("2026-12-17", "12:30:00")
    af.write_conversation(env.cli, af._cid(0x9002), [
        af.user_input(0, at, "One more."), "", "[1, 2]", "42", af.planner(1, at, content="Done."), "",
    ])
    home = build(env.homes)["homes"][0]
    full = home["transcripts"]["transcript_full.jsonl"]
    assert full["lines"] == base["lines"] + 4  # the two blank lines are not counted
    assert full["damaged_lines"] == base["damaged_lines"] + 2
    assert v1(home) == expected_home(env.cli, 0)


def test_unknown_missing_and_non_string_values_count_only_as_other(env: SimpleNamespace) -> None:
    at = af._t("2026-12-17", "12:00:00")
    odd = {"step_index": 2, "type": 7, "source": None, "created_at": af.step_time(at),
           "tool_calls": [{"name": ["run_command"], "args": {}}, {"args": {}}]}
    af.write_conversation(env.cli, af._cid(0x9001), [
        af.step(0, "NEW_KIND", "NEW_SOURCE", "NEW_STATUS", at, content="x"),
        af.planner(1, at, tool_calls=[af.tool_call("new_tool"), af.tool_call("run_command")]),
        odd,
    ])
    home = build(env.homes)["homes"][0]
    assert home["step_types"]["other"] == 3  # UNKNOWN_TYPE's step, NEW_KIND, and 7
    assert home["step_sources"]["other"] == 2  # NEW_SOURCE and null
    assert home["step_statuses"]["other"] == 2  # NEW_STATUS and missing
    assert home["tools"]["other"] == 4  # UNKNOWN_TOOL, new_tool, a list, and missing
    assert v1(home) == expected_home(env.cli, 0)


def test_a_conversation_with_only_the_short_transcript_counts_its_steps_from_it(env: SimpleNamespace) -> None:
    logs = af.system_dir(env.cli, af.LONG) / "logs"
    (logs / "transcript_full.jsonl").unlink()
    home = build(env.homes)["homes"][0]
    assert home["transcripts"]["transcript_full.jsonl"]["files"] == 9
    assert home["transcripts"]["transcript.jsonl"]["files"] == 10
    assert v1(home) == expected_home(env.cli, 0)


def test_brain_folders_count_every_subfolder(env: SimpleNamespace) -> None:
    (env.cli / "brain" / "not-a-conversation").mkdir()
    (env.cli / "brain" / "stray-file.txt").write_text("x", encoding="utf-8")
    assert build(env.homes)["homes"][0]["brain_folders"] == 11


NO_CHMOD = pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="chmod 000 does not block reading on Windows or for root",
)


@NO_CHMOD
def test_a_file_it_cannot_read_is_counted_and_the_report_goes_on(env: SimpleNamespace) -> None:
    path = af.system_dir(env.cli, af.PLAIN) / "logs" / "transcript_full.jsonl"
    path.chmod(0)
    try:
        home = build(env.homes)["homes"][0]
    finally:
        path.chmod(0o644)
    assert home["transcripts"]["transcript_full.jsonl"]["unreadable"] == 1
    assert home["transcripts"]["transcript.jsonl"]["unreadable"] == 0
    assert home["brain_folders"] == 10
    assert home["transcripts"]["transcript.jsonl"]["files"] == 10


@NO_CHMOD
def test_a_folder_it_cannot_read_is_counted_and_the_report_goes_on(env: SimpleNamespace) -> None:
    folder = af.system_dir(env.cli, af.TOOLS)
    folder.chmod(0)
    try:
        home = build(env.homes)["homes"][0]
    finally:
        folder.chmod(0o755)
    unreadable = home["unreadable_folders"] + sum(home["transcripts"][n]["unreadable"] for n in FILES)
    assert unreadable >= 1
    assert home["brain_folders"] == 10
    assert home["transcripts"]["transcript.jsonl"]["files"] >= 9


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------


def test_the_json_output_is_the_report_of_the_configured_homes(env: SimpleNamespace) -> None:
    want = build(env.homes)
    result = run_cli("--json")
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == want


def test_the_text_output_is_format_report(env: SimpleNamespace) -> None:
    report = build(env.homes)
    result = run_cli()
    assert result.exit_code == 0, result.output
    assert result.output.strip() == text(report).strip()
    assert "found" in result.output and "missing" in result.output
    with pytest.raises(ValueError):
        json.loads(result.output)


def test_the_command_succeeds_when_no_home_exists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend import config

    monkeypatch.setenv(VAR, str(tmp_path / "nothing-here"))
    config.get_settings.cache_clear()
    build([])  # the coder's module exists
    result = run_cli("--json")
    assert result.exit_code == 0, result.output
    assert [h["state"] for h in json.loads(result.output)["homes"]] == ["missing"]
    assert not (tmp_path / "nothing-here").exists()


# ---------------------------------------------------------------------------
# Read-only, and no database
# ---------------------------------------------------------------------------


def test_the_report_changes_no_file_in_the_homes_and_leaves_no_temp_file(env: SimpleNamespace) -> None:
    before = snapshot(env.root)
    text(build(env.homes))
    assert run_cli().exit_code == 0
    assert run_cli("--json").exit_code == 0
    assert snapshot(env.root) == before
    assert not env.missing.exists()
    assert list(env.tmp.iterdir()) == []


def test_the_report_gives_sqlite3_connect_no_path_in_a_home(env: SimpleNamespace) -> None:
    """Plan §6: a summary read goes through a private copy; the home never reaches SQLite."""
    build([])  # the coder's module exists
    seen: list[str] = []
    homes = [os.path.realpath(h) for h in env.homes]

    def hook(event: str, args: tuple[Any, ...]) -> None:
        if event == "sqlite3.connect" and recording:
            db = os.fsdecode(args[0])
            if db.startswith("file:"):
                db = urllib.request.url2pathname(urllib.parse.urlparse(db).path)
            seen.append(os.path.realpath(db) if db != ":memory:" else db)

    recording = False
    _add_hook(hook)
    before = snapshot(env.root)
    recording = True
    try:
        report = build(env.homes)
        text(report)
        assert run_cli("--json").exit_code == 0
    finally:
        recording = False
        _HOOKS.remove(hook)
    inside = [os.path.basename(db) for db in seen if any(db == h or db.startswith(h + os.sep) for h in homes)]
    assert inside == [], f"sqlite3.connect got a path in a home: {inside}"
    assert report["homes"][0]["summary_db"]["exists"] is True
    assert snapshot(env.root) == before
    assert list(env.tmp.iterdir()) == []


# ---------------------------------------------------------------------------
# Version 2 (G2): the summary rows, counts only
# ---------------------------------------------------------------------------


def test_v2_counts_the_summary_rows_of_each_home(env: SimpleNamespace) -> None:
    homes = build(env.homes)["homes"]
    for home in homes:
        assert set(home) == set(zero_home(0)) | {V2_KEY, V3_KEY, V4_KEY}
    # CLI: ten own rows; SUMMARY_ONLY has no brain/ folder, CLEANED has no row, CHILD has a parent.
    assert homes[0][V2_KEY] == r_counts(10, 0, 1, 1, 1, False)
    # Desktop: four own rows, and the CLI's ten rows that its database lists too.
    assert homes[1][V2_KEY] == r_counts(4, 10, 0, 0, 1, False)
    assert homes[2][V2_KEY] == r_counts(0, 0, 0, 0, 0, False)


def test_v2_counts_a_parent_link_an_empty_app_data_dir_and_another_home(env: SimpleNamespace) -> None:
    at = af._t("2026-12-17", "13:00:00")
    lines: list[dict[str, Any] | str] = [af.user_input(0, at, "Name a herb."), af.planner(1, at, content="Dill.")]
    one, two, three = af._cid(0x9101), af._cid(0x9102), af._cid(0x9103)
    af.write_conversation(env.cli, one, lines)
    af.add_summary_rows(env.cli, [
        af.summary_row(one, lines, app_data_dir="", workspace=None, project_id=af.CLI_PROJECT),
        af.summary_row(two, lines, app_data_dir="antigravity-cli", workspace=None, project_id=af.CLI_PROJECT),
        af.summary_row(three, lines, app_data_dir="antigravity", workspace=None, project_id=af.CLI_PROJECT),
    ])
    af.write_parent_links(env.cli, {one: af.PLAIN, two: af.PLAIN, three: af.PLAIN})
    # Own: the ten, one (empty app_data_dir), and two. Two has no brain/ folder. One and two got a parent.
    assert build(env.homes)["homes"][0][V2_KEY] == r_counts(12, 1, 2, 1, 3, False)


def test_v2_a_damaged_summary_db_is_a_fallback(env: SimpleNamespace) -> None:
    (env.cli / "conversation_summaries.db").write_bytes(b"not a database " * 300)
    home = build(env.homes)["homes"][0]
    assert home[V2_KEY]["fell_back"] is True
    assert (home[V2_KEY]["own_home"], home[V2_KEY]["other_homes"]) == (0, 0)
    assert v1(home)["brain_folders"] == 10


def test_v2_the_marker_home_rows_are_read(marker_env: SimpleNamespace) -> None:
    """Guards the privacy tests of version 2: the summary rows with markers were really read."""
    report = build(marker_env.homes)
    assert report["homes"][0][V2_KEY] == r_counts(2, 1, 0, 0, 1, False)
    assert_private(json.dumps(report), marker_env.homes)
    assert_private(text(report), marker_env.homes)


# ---------------------------------------------------------------------------
# Privacy (plan §6): no message text, no path, no title, no id
# ---------------------------------------------------------------------------

M_IDS = ("7e110000-0000-4000-8000-0000000000a1", "7e110000-0000-4000-8000-0000000000b2")


def build_marker_home(home: Path) -> None:
    """A home whose texts, paths, titles, ids, and odd values are all marker strings (MRK...)."""
    t = af._t("2026-12-17", "08:00:00")
    parent, child = M_IDS
    lines: list[dict[str, Any] | str] = [
        af.user_input(0, t, "MRKTEXTUSER @[/home/MRKPATHUSER/MRKPROJ]", settings_change=True,
                      mentions=("/home/MRKPATHUSER/MRKPROJ",)),
        af.planner(1, t, thinking="MRKTEXTTHINK", tool_calls=[
            af.tool_call("run_command", CommandLine="cat /home/MRKPATHUSER/MRKFILE", toolSummary="MRKSUMMARY"),
            af.tool_call("MRKTOOL /home/MRKPATHUSER secret-key-MRK", Url="https://example.com/MRKURL"),
            af.tool_call("invoke_subagent", Prompt="MRKTEXTTASK", Role="MRKROLE", TypeName="self"),
        ]),
        af.result(2, t, af.command_body(0, "MRKTEXTOUTPUT " + "MRKLONG" * 900), exit_code=0),
        af.step(3, "MRKTYPE: the user's secret plan", "MRKSOURCE /home/MRKPATHUSER", "MRKSTATUS-7e110000",
                t, content="MRKTEXTODD"),
        '{"step_index":4,"content":"MRKTEXTDAMAGED /home/MRKPATHUSER"',
        af.planner(5, t, content="MRKTEXTREPLY " + parent, status="CANCELED"),
        '{"step_index":6,"content":"MRKTEXTPARTIAL',
    ]
    af.write_conversation(home, parent, lines, outputs={2: "MRKTEXTOUTPUTFILE"}, final_newline=False)
    af.write_conversation(home, child, [af.system_message(0, t, parent, "MRKTEXTTASK")])
    af.write_subagent(home, parent, child, "MRKROLE", 2, "/home/MRKPATHUSER/MRKPROJ")
    af.write_messages(home, child, [af.agent_message(
        af._cid(0x7E11), sender=parent, recipient=child, at=t, title="MRKTITLEMSG", content="MRKTEXTMSG",
        tool="invoke_subagent", args={"Prompt": "MRKTEXTTASK"}, step_index=2, root=parent,
    )])
    row = af.summary_row(parent, lines, app_data_dir=home.name, workspace="/home/MRKPATHUSER/MRKPROJ",
                         project_id="MRKPROJECTID", title="MRKTITLEROW")
    child_lines: list[dict[str, Any] | str] = [af.system_message(0, t, parent, "MRKTEXTTASK")]
    child_row = af.summary_row(child, child_lines, app_data_dir="", workspace="/home/MRKPATHUSER/MRKPROJ",
                               project_id="MRKPROJECTID", title="MRKTITLECHILD")
    other = af.summary_row("7e110000-0000-4000-8000-0000000000c3", lines, app_data_dir="MRKAPPDIR",
                           workspace="/home/MRKPATHUSER/MRKOTHER", project_id="MRKPROJECTOTHER",
                           title="MRKTITLEOTHER", parent=parent)
    af.write_summaries_db(home, [row, child_row, other])
    af.write_parent_links(home, {child: parent})
    (home / "history.jsonl").write_text('{"text":"MRKTEXTHISTORY /home/MRKPATHUSER"}\n', encoding="utf-8")
    (home / "brain" / parent / "implementation_plan.md").write_text("MRKTEXTARTIFACT", encoding="utf-8")


@pytest.fixture
def marker_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Like ``env``, but every folder name is a marker too."""
    from backend import config

    root = tmp_path / "MRKROOT"
    user = patch_home(monkeypatch, root / "MRKUSERHOME")
    user.mkdir(parents=True)
    homes = [user / ".gemini" / "MRKHOMEONE", user / ".gemini" / "MRKHOMETWO", user / "MRKMISSING"]
    build_marker_home(homes[0])
    build_marker_home(homes[1])
    monkeypatch.setenv(VAR, os.pathsep.join(str(h) for h in homes))
    config.get_settings.cache_clear()
    yield SimpleNamespace(root=root, homes=homes)
    config.get_settings.cache_clear()


def assert_private(output: str, homes: list[Path]) -> None:
    assert "MRK" not in output, output
    assert not UUID_RE.search(output), output
    assert "7e110000" not in output
    for home in homes:
        assert str(home) not in output and home.as_posix() not in output
    for word in ("secret", "example.com", "/home/", "file://"):
        assert word not in output, word


def test_the_json_report_holds_no_text_path_title_or_id(marker_env: SimpleNamespace) -> None:
    report = build(marker_env.homes)
    assert_private(json.dumps(report), marker_env.homes)
    # The odd values were counted, as "other".
    home = report["homes"][0]
    assert home["step_types"]["other"] == 1
    assert home["step_sources"]["other"] == 1
    assert home["step_statuses"]["other"] == 1
    assert home["tools"]["other"] == 1


def test_the_text_report_holds_no_text_path_title_or_id(marker_env: SimpleNamespace) -> None:
    assert_private(text(build(marker_env.homes)), marker_env.homes)


def test_the_command_output_holds_no_text_path_title_or_id(marker_env: SimpleNamespace) -> None:
    build([])  # the coder's module exists
    for args in ((), ("--json",)):
        result = run_cli(*args)
        assert result.exit_code == 0, result.output
        assert_private(result.output, marker_env.homes)


def test_the_marker_home_really_holds_the_markers(marker_env: SimpleNamespace) -> None:
    """Guards the privacy tests: they prove nothing if the markers are not in the files."""
    home = marker_env.homes[0]
    raw = b"".join(p.read_bytes() for p in home.rglob("*") if p.is_file())
    for marker in (b"MRKTEXTUSER", b"MRKTOOL /home/MRKPATHUSER", b"MRKTYPE", b"MRKSOURCE", b"MRKSTATUS",
                   b"MRKTEXTDAMAGED", b"MRKTITLEROW", b"MRKTEXTMSG", b"MRKROLE", M_IDS[0].encode(),
                   b"MRKTITLECHILD", b"MRKTITLEOTHER", b"MRKAPPDIR"):
        assert marker in raw, marker
