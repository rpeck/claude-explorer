"""Copy one Antigravity home into the Explorer archive (issue #170, plan 4.1).

The copier is the only part of Explorer that reads an Antigravity home, and it
never writes there (A1). It uses the generic copy code of
``backend.archive_sync``, as the Codex copier does. The caller runs
:func:`sync_home` inside ``run_locked_pass`` with
``archive_dir = <data_dir>/antigravity/<home_key(home)>``::

    transcripts/<id>.jsonl          the copy of transcript_full.jsonl, else transcript.jsonl
    transcripts/<id>.meta.json      the copy state (sync_stream)
    transcripts/<id>.rev-<n>.jsonl  an older copy, after the source diverged
    conversations/<id>.json         the summary snapshot
    subagents/<id>/<child>.json     .system_generated/subagents/*.json
    messages/<id>/<msg>.json        .system_generated/messages/*.json (and read.json)
    artifacts/<id>/<name>           brain/<id>/*.md and *.md.metadata.json
    raw/<id>.pb                     conversations/<id>.pb of a conversation with no step log
                                    (older IDE versions, maybe encrypted; never parsed, plan 3.4)
    .sync/raw/<id>.rev-<n>.pb       the old bytes of raw/<id>.pb, before a changed source replaced them

Nothing in the archive is ever deleted, also when the source is gone.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import orjson

from backend import long_paths
from backend.antigravity.summaries import read_summaries
from backend.archive_sync import SyncReport, sync_small_file, sync_stream
from backend.long_paths import error_text, fs_path, is_inside
from fetcher.atomic import atomic_write_bytes

TRANSCRIPTS_DIR = "transcripts"
CONVERSATIONS_DIR = "conversations"
SUBAGENTS_DIR = "subagents"
MESSAGES_DIR = "messages"
ARTIFACTS_DIR = "artifacts"
RAW_DIR = "raw"
SIDE_DIR = ".sync"  # no reader lists it, and valid_relpath refuses it: it never leaves the machine
RAW_SUFFIX = ".pb"

SNAPSHOT_VERSION = 1
FULL_TRANSCRIPT = "transcript_full.jsonl"
SHORT_TRANSCRIPT = "transcript.jsonl"
READ_MARKER = "read"  # messages/read.json

#: A conversation id, or a sidecar stem, before it is used in a path (A15).
ID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_CHUNK = 1 << 20


def _count(report: SyncReport, key: str) -> None:
    report.counts[key] = report.counts.get(key, 0) + 1


def _plain(path: Path) -> Iterator[bytes]:
    with open(fs_path(path), "rb") as stream:
        while chunk := stream.read(_CHUNK):
            yield chunk


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = orjson.loads(fs_path(path).read_bytes())
    except (OSError, orjson.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _write_if_changed(path: Path, data: dict[str, Any]) -> bool:
    payload = orjson.dumps(data, option=orjson.OPT_INDENT_2) + b"\n"
    try:
        if fs_path(path).read_bytes() == payload:
            return False
    except OSError:
        pass
    fs_path(path.parent).mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(fs_path(path), payload)
    return True


def _children(folder: Path) -> list[Path]:
    """The entries of ``folder``; a missing folder has none."""
    try:
        return sorted(long_paths.iterdir(folder))
    except FileNotFoundError:
        return []


def _is_dir(path: Path) -> bool:
    try:
        return fs_path(path).is_dir()
    except OSError:
        return False


def _transcript_name(logs: Path) -> str | None:
    """``transcript_full.jsonl`` when it exists, else ``transcript.jsonl`` (A2)."""
    for name in (FULL_TRANSCRIPT, SHORT_TRANSCRIPT):
        try:
            os.stat(fs_path(logs / name))
        except FileNotFoundError:
            continue
        except OSError:
            # It exists but cannot be read now: never fall back to the short file
            # for that (a switch makes a revision); sync_stream warns.
            return name
        return name
    return None


def sync_home(home: Path, archive_dir: Path, report: SyncReport) -> None:
    """One copy pass over one Antigravity home. Writes only under ``archive_dir``.

    A read error of one conversation is counted (``errors``) and does not stop
    the pass.
    """
    for key in ("skipped_ids", "skipped_links", "errors"):
        report.counts.setdefault(key, 0)
    brain = home / "brain"
    ids: set[str] = set()
    try:
        entries = _children(brain)
    except OSError as exc:
        _count(report, "errors")
        report.warn(f"Antigravity: cannot list the conversations of {home.name}: {error_text(exc)}")
        entries = []
    for entry in entries:
        if not _is_dir(entry):
            continue
        if ID_RE.fullmatch(entry.name):
            ids.add(entry.name)
        else:
            _count(report, "skipped_ids")
    in_brain = set(ids)

    # An older IDE keeps a conversation only as conversations/<id>.pb (plan 3.4).
    raw_ids: set[str] = set()
    try:
        raw_entries = _children(home / "conversations")
    except OSError as exc:
        _count(report, "errors")
        report.warn(f"Antigravity: cannot list the conversation files of {home.name}: {error_text(exc)}")
        raw_entries = []
    for entry in raw_entries:
        if not entry.name.endswith(RAW_SUFFIX):
            continue
        if ID_RE.fullmatch(entry.name.removesuffix(RAW_SUFFIX)):
            raw_ids.add(entry.name.removesuffix(RAW_SUFFIX))
        else:
            _count(report, "skipped_ids")
    ids |= raw_ids

    summaries = read_summaries(home)
    report.warnings.extend(summaries.warnings)
    rows = summaries.rows
    for conv in rows or {}:
        if ID_RE.fullmatch(conv):
            ids.add(conv)
        else:
            _count(report, "skipped_ids")

    now = datetime.now(UTC).isoformat()
    for conv in sorted(ids):
        try:
            source_file = _sync_brain(home, archive_dir, conv, report) if conv in in_brain else None
            if conv in raw_ids:
                _sync_raw(home, archive_dir, conv, report)
            if _write_snapshot(home, archive_dir, conv, source_file, rows, now):
                report.wrote_any = True
        except Exception as exc:  # noqa: BLE001 - one bad conversation must not stop the others
            _count(report, "errors")
            report.warn(f"Antigravity conversation {conv} not updated: {type(exc).__name__}: {error_text(exc)}")


def _archived_full(archive: Path, conv: str) -> bool:
    """True when the archive copy of ``conv`` came from ``transcript_full.jsonl``
    (the snapshot, or the copy state that ``sync_stream`` wrote just before it)."""
    for path in (archive / CONVERSATIONS_DIR / f"{conv}.json", archive / TRANSCRIPTS_DIR / f"{conv}.meta.json"):
        if (_read_json(path) or {}).get("source_file") == FULL_TRANSCRIPT:
            return True
    return False


def _sync_brain(home: Path, archive: Path, conv: str, report: SyncReport) -> str | None:
    """Copy the transcript, the sidecars, and the artifacts of one conversation.

    Returns the name of the transcript file that was copied, or None.
    """
    folder = home / "brain" / conv
    if not is_inside(home, folder):
        _count(report, "skipped_links")
        return None
    system = folder / ".system_generated"

    logs = system / "logs"
    name = _transcript_name(logs)
    if name != FULL_TRANSCRIPT and _archived_full(archive, conv):
        # Never switch back to the cut file: the archive must not get worse.
        report.counts["unchanged"] += 1
        name = None
    if name is not None:
        source = logs / name
        if is_inside(home, source):
            sync_stream(
                report, dest_dir=archive / TRANSCRIPTS_DIR, stem=conv, source_path=source,
                decode=_plain, meta_extra={"conversation_id": conv, "source_file": name},
            )
        else:
            _count(report, "skipped_links")
            name = None

    for part, extra in ((SUBAGENTS_DIR, ()), (MESSAGES_DIR, (READ_MARKER,))):
        for path in _children(system / part):
            if not path.name.endswith(".json"):
                continue
            stem = path.name.removesuffix(".json")
            if not (ID_RE.fullmatch(stem) or stem in extra):
                _count(report, "skipped_ids")
            elif not is_inside(home, path):
                _count(report, "skipped_links")
            else:
                sync_small_file(report, source_path=path, dest_path=archive / part / conv / path.name)

    for path in _children(folder):
        if not path.name.endswith((".md", ".md.metadata.json")):
            continue
        if not is_inside(home, path):
            _count(report, "skipped_links")
        else:
            sync_small_file(report, source_path=path, dest_path=archive / ARTIFACTS_DIR / conv / path.name)
    return name


def _sync_raw(home: Path, archive: Path, conv: str, report: SyncReport) -> None:
    """Copy ``conversations/<id>.pb`` to ``raw/<id>.pb`` when the archive has no step log of ``conv``.

    The copy gets the source's modification time: the reader shows it as the
    conversation's time when no summary row gives one. A ``.pb`` holds the
    whole conversation, so the old bytes go to ``.sync/raw/<id>.rev-<n>.pb``
    before a changed source replaces them (principle 2).
    """
    try:
        os.stat(fs_path(archive / TRANSCRIPTS_DIR / f"{conv}.jsonl"))
        return  # the step log is the conversation; the .pb adds nothing Explorer can read
    except OSError:
        pass
    source = home / "conversations" / f"{conv}{RAW_SUFFIX}"
    if not is_inside(home, source):
        _count(report, "skipped_links")
        return
    dest = archive / RAW_DIR / f"{conv}{RAW_SUFFIX}"
    sync_small_file(report, source_path=source, dest_path=dest, side_dir=archive / SIDE_DIR / RAW_DIR)
    try:
        src, copy = os.stat(fs_path(source)), os.stat(fs_path(dest))
        if copy.st_mtime_ns != src.st_mtime_ns and copy.st_size == src.st_size:
            os.utime(fs_path(dest), ns=(copy.st_atime_ns, src.st_mtime_ns))
    except OSError:
        pass  # no copy, or the source went away: the copy (if any) stays


def _write_snapshot(
    home: Path,
    archive: Path,
    conv: str,
    source_file: str | None,
    rows: dict[str, dict[str, Any]] | None,
    now: str,
) -> bool:
    """Write ``conversations/<id>.json`` when its content changes.

    The archived summary stays when the read fell back or the row is gone.
    ``summary_seen_at`` is the time of the pass that took the current summary
    from the source, so a pass with the same row writes nothing.
    """
    path = archive / CONVERSATIONS_DIR / f"{conv}.json"
    prev = _read_json(path)
    if prev is not None and (not isinstance(prev.get("version"), int) or prev["version"] > SNAPSHOT_VERSION):
        return False  # a newer Explorer wrote it
    prev = prev or {}
    row = rows.get(conv) if rows is not None else None
    if row is None:
        summary, seen = prev.get("summary"), prev.get("summary_seen_at")
    elif prev.get("summary") == row:
        summary, seen = row, prev.get("summary_seen_at")
    else:
        summary, seen = row, now
    if source_file is None:
        source_file = prev.get("source_file")
    data = {
        "version": SNAPSHOT_VERSION,
        "conversation_id": conv,
        "home_name": home.name,
        "source_file": source_file,
        "summary": summary,
        "summary_seen_at": seen,
    }
    # Only when there is one, so the snapshots of other conversations stay as they are;
    # the snapshot changes when the raw copy appears, and the readers see it.
    raw = f"{conv}{RAW_SUFFIX}"
    try:
        os.stat(fs_path(archive / RAW_DIR / raw))
        data["raw_file"] = raw
    except OSError:
        pass
    return _write_if_changed(path, data)
