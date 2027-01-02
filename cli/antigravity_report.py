"""The Antigravity shape report: counts only, for a verification issue (#170, G0).

It reads the Antigravity homes and writes nothing. It reads
``conversation_summaries.db`` only through the checked private copy of
``backend.antigravity.summaries`` (version 2): SQLite never gets a path in a
home. Version 3 (G8b) counts the raw-only conversations: a
``conversations/<id>.pb`` of an older IDE with no step log (plan 3.4).
Version 4 (G7a) counts the conversations with the chunk copies of the step
log that agy 1.6 writes (``logs/chunks/<log name>/*.jsonl``). The reader does
not read them; the counts show when a version depends on them.
The output holds no message text, no path, no title, and no id, so a tester
can paste it into a public issue. Every key is a fixed name; a value from a
file becomes a key only when it is one of the known values, else "other".
A home is named by its index in ``Settings.antigravity_homes``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import orjson

from backend.antigravity.summaries import is_own_row, read_summaries
from backend.long_paths import fs_path, glob, iterdir, open_file

REPORT_VERSION = 4

KNOWN_TYPES = ("USER_INPUT", "PLANNER_RESPONSE", "SYSTEM_MESSAGE", "GENERIC", "CHECKPOINT")
KNOWN_SOURCES = ("USER_EXPLICIT", "MODEL", "SYSTEM")
KNOWN_STATUSES = ("DONE", "RUNNING", "CANCELED", "ERROR")
KNOWN_TOOLS = (
    "run_command", "write_file", "read_file", "call_mcp_tool",
    "ask_question", "invoke_subagent", "send_message", "manage_subagents",
)
OTHER = "other"
TRANSCRIPTS = ("transcript_full.jsonl", "transcript.jsonl")
CHUNK_KEYS = ("conversations", "more_than_one_chunk", "more_lines_than_whole_log", "no_whole_log")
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
        "raw_only_conversations": 0,
        "summary_db": {"exists": False, "size_mib": 0.0},
        "unreadable_folders": 0,
        "transcripts": {name: _file_stats() for name in TRANSCRIPTS},
        "step_types": _zero(KNOWN_TYPES),
        "step_sources": _zero(KNOWN_SOURCES),
        "step_statuses": _zero(KNOWN_STATUSES),
        "tools": _zero(KNOWN_TOOLS),
        "subagent_files": 0,
        "message_files": 0,
        "chunks": dict.fromkeys(CHUNK_KEYS, 0),
        "summary_rows": {
            "own_home": 0, "other_homes": 0, "without_brain": 0,
            "brain_without_row": 0, "with_parent": 0, "fell_back": False,
        },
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


def _count_lines(path: Path) -> int:
    """The lines that are not blank; an unreadable file has none."""
    try:
        with open_file(path, "rb") as f:
            return sum(1 for line in f if line.strip())
    except OSError:
        return 0


def _count_chunks(chunks: dict[str, int], logs: Path) -> None:
    """Count one conversation's ``logs/chunks/<log name>/*.jsonl`` against its whole logs.

    Each key counts the conversation once, though both logs have chunks."""
    hit: set[str] = set()
    for name in TRANSCRIPTS:
        try:
            files = [p for p in glob(logs / "chunks" / name.removesuffix(".jsonl"), "*.jsonl")
                     if fs_path(p).is_file()]
        except OSError:
            continue
        if not files:
            continue
        hit.add("conversations")
        if len(files) > 1:
            hit.add("more_than_one_chunk")
        whole = logs / name
        if fs_path(whole).is_file() and sum(map(_count_lines, files)) > _count_lines(whole):
            hit.add("more_lines_than_whole_log")
    if hit and not any(fs_path(logs / n).is_file() for n in TRANSCRIPTS):
        hit.add("no_whole_log")
    for key in hit:
        chunks[key] += 1


def _count_step(home: dict[str, Any], step: dict[str, Any]) -> None:
    home["step_types"][_known(step.get("type"), KNOWN_TYPES)] += 1
    home["step_sources"][_known(step.get("source"), KNOWN_SOURCES)] += 1
    home["step_statuses"][_known(step.get("status"), KNOWN_STATUSES)] += 1
    calls = step.get("tool_calls")
    for call in calls if isinstance(calls, list) else ():
        name = call.get("name") if isinstance(call, dict) else None
        home["tools"][_known(name, KNOWN_TOOLS)] += 1


def _count_summaries(counts: dict[str, Any], root: Path, brain_names: set[str]) -> None:
    """Count the summary rows against the ``brain/`` folders (A5: only this home's rows match)."""
    read = read_summaries(root, all_homes=True)
    if read.rows is None:
        counts["fell_back"] = True
        return
    own = {conv: row for conv, row in read.rows.items() if is_own_row(row, root)}
    counts["own_home"] = len(own)
    counts["other_homes"] = len(read.rows) - len(own)
    counts["without_brain"] = len(own.keys() - brain_names)
    counts["brain_without_row"] = len(brain_names - own.keys())
    counts["with_parent"] = sum(1 for row in own.values() if row["parent_conversation_id"])


def _count_raw_only(root: Path) -> int:
    """``conversations/*.pb`` files whose conversation has no transcript in ``brain/``."""
    try:
        pbs = [p for p in glob(root / "conversations", "*.pb") if fs_path(p).is_file()]
    except OSError:
        return 0
    logs = root / "brain"
    return sum(
        1 for p in pbs
        if not any(fs_path(logs / p.stem / ".system_generated" / "logs" / name).is_file() for name in TRANSCRIPTS)
    )


def _report_home(index: int, root: Path) -> dict[str, Any]:
    home = _empty_home(index, fs_path(root).is_dir())
    if home["state"] == "missing":
        return home
    home["conversation_dbs"] = _count_glob(root / "conversations", "*.db")
    home["raw_only_conversations"] = _count_raw_only(root)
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
            _count_chunks(home["chunks"], generated / "logs")
        except OSError:
            home["unreadable_folders"] += 1
    if home["summary_db"]["exists"]:
        _count_summaries(home["summary_rows"], root, {folder.name for folder in folders})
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
            f"  raw-only conversations (.pb, no step log): {home['raw_only_conversations']}",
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
        ch = home["chunks"]
        lines += [
            f"  conversations with log chunks: {ch['conversations']}",
            (f"    with more than one chunk: {ch['more_than_one_chunk']}, "
             f"with more lines than the whole log: {ch['more_lines_than_whole_log']}, "
             f"with no whole log: {ch['no_whole_log']}"),
        ]
        sm = home["summary_rows"]
        if sm["fell_back"]:
            lines.append("  summary rows: not read (the summary database could not be read)")
        elif db["exists"]:
            lines += [
                f"  summary rows: {sm['own_home']} of this home, {sm['other_homes']} of other homes",
                f"    without a brain folder: {sm['without_brain']}, with a parent: {sm['with_parent']}",
                f"  brain folders without a summary row: {sm['brain_without_row']}",
            ]
    return "\n".join(lines)
