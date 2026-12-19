"""The Antigravity shape report: counts only, for a verification issue (#170, G0).

It reads the Antigravity homes and writes nothing. It never opens a SQLite
file: it only checks that ``conversation_summaries.db`` exists and its size.
The output holds no message text, no path, no title, and no id, so a tester
can paste it into a public issue. Every key is a fixed name; a value from a
file becomes a key only when it is one of the known values, else "other".
A home is named by its index in ``Settings.antigravity_homes``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import orjson

from backend.long_paths import fs_path, glob, iterdir, open_file

REPORT_VERSION = 1

KNOWN_TYPES = ("USER_INPUT", "PLANNER_RESPONSE", "SYSTEM_MESSAGE", "GENERIC", "CHECKPOINT")
KNOWN_SOURCES = ("USER_EXPLICIT", "MODEL", "SYSTEM")
KNOWN_STATUSES = ("DONE", "RUNNING", "CANCELED", "ERROR")
KNOWN_TOOLS = (
    "run_command", "write_file", "read_file", "call_mcp_tool",
    "ask_question", "invoke_subagent", "send_message",
)
OTHER = "other"
TRANSCRIPTS = ("transcript_full.jsonl", "transcript.jsonl")
SUMMARY_DB = "conversation_summaries.db"


def _zero(keys: tuple[str, ...]) -> dict[str, int]:
    return dict.fromkeys((*keys, OTHER), 0)


def _file_stats() -> dict[str, int]:
    return {
        "files": 0, "unreadable": 0, "lines": 0, "damaged_lines": 0,
        "no_final_newline": 0, "truncated_lines": 0,
    }


def _empty_home(index: int, found: bool) -> dict[str, Any]:
    return {
        "index": index,
        "state": "found" if found else "missing",
        "brain_folders": 0,
        "conversation_dbs": 0,
        "summary_db": {"exists": False, "size_mib": 0.0},
        "unreadable_folders": 0,
        "transcripts": {name: _file_stats() for name in TRANSCRIPTS},
        "step_types": _zero(KNOWN_TYPES),
        "step_sources": _zero(KNOWN_SOURCES),
        "step_statuses": _zero(KNOWN_STATUSES),
        "tools": _zero(KNOWN_TOOLS),
        "subagent_files": 0,
        "message_files": 0,
    }


def _known(value: object, known: tuple[str, ...]) -> str:
    return value if isinstance(value, str) and value in known else OTHER


def _count_glob(folder: Path, pattern: str) -> int:
    try:
        return sum(1 for p in glob(folder, pattern) if fs_path(p).is_file())
    except OSError:
        return 0


def _read_transcript(path: Path, stats: dict[str, int], home: dict[str, Any] | None) -> None:
    """Count one transcript line by line; count its step values in ``home`` when it is not None."""
    if not fs_path(path).is_file():
        return
    stats["files"] += 1
    try:
        with open_file(path, "rb") as f:
            for line in f:
                if not line.strip():
                    continue  # a blank line is no step
                stats["lines"] += 1
                if not line.endswith(b"\n"):
                    # Only the last line can lack it; Antigravity may still be writing it (plan 4.1).
                    stats["no_final_newline"] += 1
                    continue
                try:
                    step = orjson.loads(line)
                except orjson.JSONDecodeError:
                    step = None
                if not isinstance(step, dict):
                    stats["damaged_lines"] += 1
                    continue
                if step.get("truncated_fields"):
                    stats["truncated_lines"] += 1
                if home is not None:
                    _count_step(home, step)
    except OSError:
        stats["unreadable"] += 1


def _count_step(home: dict[str, Any], step: dict[str, Any]) -> None:
    home["step_types"][_known(step.get("type"), KNOWN_TYPES)] += 1
    home["step_sources"][_known(step.get("source"), KNOWN_SOURCES)] += 1
    home["step_statuses"][_known(step.get("status"), KNOWN_STATUSES)] += 1
    calls = step.get("tool_calls")
    for call in calls if isinstance(calls, list) else ():
        name = call.get("name") if isinstance(call, dict) else None
        home["tools"][_known(name, KNOWN_TOOLS)] += 1


def _report_home(index: int, root: Path) -> dict[str, Any]:
    home = _empty_home(index, fs_path(root).is_dir())
    if home["state"] == "missing":
        return home
    home["conversation_dbs"] = _count_glob(root / "conversations", "*.db")
    try:
        size = fs_path(root / SUMMARY_DB).stat().st_size
        home["summary_db"] = {"exists": True, "size_mib": round(size / 2**20, 1)}
    except OSError:
        pass
    try:
        folders = sorted(p for p in iterdir(root / "brain") if fs_path(p).is_dir())
    except OSError:
        folders = []  # no brain/ folder, or it cannot be listed
    home["brain_folders"] = len(folders)
    for folder in folders:
        generated = folder / ".system_generated"
        try:
            # From Python 3.14, is_file() returns False on a PermissionError
            # instead of raising it, so open the folder itself to find out.
            next(iter(iterdir(generated)), None)
        except FileNotFoundError:
            continue  # no step log in this folder: nothing to count
        except OSError:
            home["unreadable_folders"] += 1
            continue
        try:
            # Both transcripts hold the same steps: count the values from the
            # full one, and from the short one only when the full one is missing.
            full = generated / "logs" / TRANSCRIPTS[0]
            has_full = fs_path(full).is_file()
            _read_transcript(full, home["transcripts"][TRANSCRIPTS[0]], home)
            _read_transcript(
                generated / "logs" / TRANSCRIPTS[1], home["transcripts"][TRANSCRIPTS[1]],
                None if has_full else home,
            )
            home["subagent_files"] += _count_glob(generated / "subagents", "*.json")
            home["message_files"] += _count_glob(generated / "messages", "*.json")
        except OSError:
            home["unreadable_folders"] += 1
    return home


def build_report(homes: list[Path]) -> dict[str, Any]:
    """Count the shape of each Antigravity home, in order. JSON-safe; reads only."""
    return {
        "report_version": REPORT_VERSION,
        "homes": [_report_home(i, Path(root)) for i, root in enumerate(homes)],
    }


def _counts(title: str, counts: dict[str, int]) -> list[str]:
    shown = {k: v for k, v in counts.items() if v}
    if not shown:
        return [f"  {title}: none"]
    return [f"  {title}:"] + [f"    {k}: {v}" for k, v in shown.items()]


def format_report(report: dict[str, Any]) -> str:
    """The text form for an issue. It holds no message text, path, title, or id."""
    lines = [
        f"Antigravity shape report v{report['report_version']} (counts only: no message text, path, title, or id)",
    ]
    if not report["homes"]:
        return "\n".join([*lines, "", "No Antigravity home is set."])
    for home in report["homes"]:
        lines += ["", f"Home {home['index']}: {home['state']}"]
        if home["state"] == "missing":
            continue
        db = home["summary_db"]
        lines += [
            f"  brain folders: {home['brain_folders']} ({home['unreadable_folders']} unreadable)",
            f"  conversation databases: {home['conversation_dbs']}",
            f"  summary database: {'yes' if db['exists'] else 'no'}"
            + (f" ({db['size_mib']} MiB)" if db["exists"] else ""),
        ]
        for name, s in home["transcripts"].items():
            lines.append(
                f"  {name}: {s['files']} files, {s['lines']} lines, {s['damaged_lines']} damaged, "
                f"{s['no_final_newline']} without a final newline, {s['truncated_lines']} truncated, "
                f"{s['unreadable']} unreadable"
            )
        lines += _counts("step types", home["step_types"])
        lines += _counts("step sources", home["step_sources"])
        lines += _counts("step statuses", home["step_statuses"])
        lines += _counts("tools", home["tools"])
        lines += [
            f"  subagent files: {home['subagent_files']}",
            f"  message files: {home['message_files']}",
        ]
    return "\n".join(lines)
