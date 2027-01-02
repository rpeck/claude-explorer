"""Antigravity: the conversations of Google Antigravity, copied into the Explorer archive.

Issue #170, PLANS/2026.12.16-antigravity-source.md (A1, A5, A6, A13, 4.1).
The copier (``backend.antigravity.copier``) is the only part that reads an
Antigravity home; it never writes there. Every reader reads the archive copy:

    <data_dir>/antigravity/<home_key>/conversations/<id>.json   the summary snapshot (the conversation file)
    <data_dir>/antigravity/<home_key>/transcripts/<id>.jsonl    the step log (+ .rev-<n>.jsonl)
    <data_dir>/antigravity/<home_key>/raw/<id>.pb               a file Explorer cannot read (plan 3.4)

and the same folders of other machines under ``machines/<id>/antigravity/``.
"""

from __future__ import annotations

import functools
import hashlib
import logging
import os
import re
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import orjson

from backend import long_paths
from backend.antigravity.copier import (
    CONVERSATIONS_DIR,
    ID_RE,
    MESSAGES_DIR,
    RAW_DIR,
    RAW_SUFFIX,
    SHORT_TRANSCRIPT,
    SNAPSHOT_VERSION,
    SUBAGENTS_DIR,
    TRANSCRIPTS_DIR,
    sync_home,
)
from backend.antigravity.subagents import (
    conversation_links,
    link_rows,
    sidecar_dirs,
    sidecar_role,
)
from backend.antigravity.summaries import SUMMARY_DB
from backend.antigravity.transcript import project_conversation, read_steps
from backend.archive_sync import (
    MACHINE_ID_RE,
    MACHINES_DIR,
    SyncContext,
    SyncReport,
    home_key,
    machine_fields,
    run_locked_pass,
    this_machine_dir,
)
from backend.long_paths import fs_path

from .base import SourceDescriptor, WatchRoot
from .codex import _display_home

if TYPE_CHECKING:
    from backend.store import ConversationStore

log = logging.getLogger(__name__)

DESCRIPTOR = SourceDescriptor(
    id="ANTIGRAVITY",
    label="Antigravity",
    short_label="Antigravity",
    chronological=True,
    has_projects=True,
    has_archive_state=False,
    has_organizations=False,
    refetchable=False,
    # A RUNNING step becomes DONE in place (plan A8).
    messages_change_in_place=True,
    assistant_label="Antigravity",
    machine_folder="antigravity",
)

#: The search index reindexes the Antigravity rows when this changes (A13).
#: 2 (G8b): the rows of conversations that Explorer cannot read (``raw/<id>.pb``).
#: 3 (G5): received messages, the ``peer_ref`` of send blocks (#91), and the sidecar messages.
ANTIGRAVITY_PROJECTION_VERSION = 3

ARCHIVE_DIR = "antigravity"
WATCH_PATTERNS = ("transcript_full.jsonl", "transcript.jsonl", "*.json", "*.md", "*.pb", "conversation_summaries.db*")
#: The interface of a home, by its folder name (A5). Another name has none.
INTERFACES = {"antigravity-cli": "CLI", "antigravity": "desktop", "antigravity-ide": "desktop"}
NO_STEP_LOG = "The step log of this conversation is not on disk."
UNREADABLE = "Explorer cannot read this conversation's format. Its file is kept in the archive."

_HOME_DIR_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_REV_RE = re.compile(r"\.rev-([0-9]+)\.jsonl")
_MENTION_RE = re.compile(r"@\[([^\]\n]+)\]")
#: The archive folders that ``tree_token`` stamps, and the names in them that ``_row_key`` reads.
_STAMPED = (
    (CONVERSATIONS_DIR, re.compile(ID_RE.pattern + r"\.json")),
    (TRANSCRIPTS_DIR, re.compile(ID_RE.pattern + r"\.jsonl")),
    (SUBAGENTS_DIR, ID_RE),
    (MESSAGES_DIR, ID_RE),
)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = orjson.loads(fs_path(path).read_bytes())
    except (OSError, orjson.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _iso(value: Any) -> str | None:
    """A summary time ("2026-12-17 18:43:06.773977+00:00") as ISO 8601; None when unset."""
    try:
        when = datetime.fromisoformat(value) if isinstance(value, str) and value else None
    except ValueError:
        return None
    return when.isoformat() if when is not None and when.year > 1 else None  # year 1: Antigravity's zero time


def _stat_key(path: Path) -> tuple[int, int] | None:
    try:
        st = fs_path(path).stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _dir_key(path: Path) -> tuple[int, int] | None:
    """A folder's stamp: its time only. Windows gives a folder size 4096 from ``os.stat``
    and 0 from ``os.scandir``, so the size would make ``_stamps`` and ``_row_key`` differ."""
    key = _stat_key(path)
    return None if key is None else (key[0], 0)


@functools.lru_cache(maxsize=8)
def _homes_by_key(homes: tuple[str, ...]) -> dict[str, str]:
    return {home_key(Path(h)): os.path.abspath(h) for h in homes}


def _configured_home(key: str) -> str | None:
    """The absolute path of this machine's configured home with ``home_key`` ``key``."""
    from backend.config import get_settings

    return _homes_by_key(tuple(str(h) for h in get_settings().antigravity_homes)).get(key)


# --- The reader ------------------------------------------------------------------

# Snapshot -> ((mtime_ns, size), snapshot); list row cache -> (key, row).
_snapshot_cache: dict[Path, tuple[tuple[int, int], dict[str, Any] | None]] = {}
_row_cache: dict[Path, tuple[tuple[Any, ...], dict[str, Any] | None]] = {}
_cache_lock = threading.Lock()


def clear_antigravity_caches() -> None:
    """Forget every cached snapshot and list row (tests)."""
    with _cache_lock:
        _snapshot_cache.clear()
        _row_cache.clear()


def _load_snapshot(path: Path) -> dict[str, Any] | None:
    data = _read_json(path)
    if data is None:
        return None
    version = data.get("version")
    if not isinstance(version, int) or version > SNAPSHOT_VERSION:
        log.warning("Antigravity snapshot %s skipped: version %r is newer than %d",
                    path.name, version, SNAPSHOT_VERSION)
        return None
    return data if data.get("conversation_id") == path.stem else None


def _snapshot(path: Path) -> dict[str, Any] | None:
    key = _stat_key(path)
    if key is None:
        return None
    with _cache_lock:
        hit = _snapshot_cache.get(path)
    if hit is not None and hit[0] == key:
        return hit[1]
    value = _load_snapshot(path)
    with _cache_lock:
        _snapshot_cache[path] = (key, value)
    return value


def _summary(snapshot: dict[str, Any]) -> dict[str, Any]:
    summary = snapshot.get("summary")
    return summary if isinstance(summary, dict) else {}


def transcript_of(snapshot_path: Path) -> Path:
    """The step log copy of a snapshot (the search index's sidecar of the conversation file)."""
    return snapshot_path.parent.parent / TRANSCRIPTS_DIR / f"{snapshot_path.stem}.jsonl"


def raw_of(snapshot_path: Path) -> Path:
    """The archived ``.pb`` file of a conversation with no step log (it may not exist)."""
    return snapshot_path.parent.parent / RAW_DIR / f"{snapshot_path.stem}{RAW_SUFFIX}"


def _row_key(snapshot_path: Path) -> tuple[Any, ...]:
    """The stamps that a row reads: the snapshot, the transcript copy, and the sidecar folders
    (the copier replaces a sidecar with a rename, so its folder's stamp changes)."""
    folders = sidecar_dirs(snapshot_path.parent.parent, snapshot_path.stem)
    return (_stat_key(snapshot_path), _stat_key(transcript_of(snapshot_path)), *map(_dir_key, folders))


def _row_key_from(stamps: dict[tuple[str, str, str], tuple[int, int]], snapshot_path: Path) -> tuple[Any, ...]:
    """``_row_key`` from the stamps of one directory scan (``AntigravityAdapter._stamps``)."""
    home, conv = str(snapshot_path.parent.parent), snapshot_path.stem
    return (stamps.get((home, CONVERSATIONS_DIR, snapshot_path.name)),
            stamps.get((home, TRANSCRIPTS_DIR, f"{conv}.jsonl")),
            stamps.get((home, SUBAGENTS_DIR, conv)), stamps.get((home, MESSAGES_DIR, conv)))


def _revisions(snapshot_path: Path) -> list[Path]:
    """The older copies of a transcript, oldest first."""
    stem = snapshot_path.stem
    found = []
    for p in long_paths.glob(snapshot_path.parent.parent / TRANSCRIPTS_DIR, f"{stem}.rev-*.jsonl"):
        m = _REV_RE.fullmatch(p.name[len(stem):])
        if m:
            found.append((int(m.group(1)), p))
    return [p for _, p in sorted(found)]


def _notices(conv: dict[str, Any]) -> list[str]:
    """The header notices, as Codex words them."""
    out: list[str] = []
    warnings = len(conv.get("warnings") or [])
    if warnings:
        out.append(f"{warnings} warning{'s' if warnings != 1 else ''} while reading this conversation")
    out.extend(f"incomplete: {r}" for r in conv.get("incomplete_reasons") or [])
    return out


def _first_user_text(conv: dict[str, Any]) -> str:
    return next((_text(m.get("text")) for m in conv["chat_messages"]
                 if m.get("sender") == "human" and _text(m.get("text"))), "")


class AntigravityAdapter:
    def __init__(self, store: ConversationStore) -> None:
        self._store = store

    @property
    def _root(self) -> Path:
        return self._store.data_dir / ARCHIVE_DIR

    def descriptor(self) -> SourceDescriptor:
        return DESCRIPTOR

    def watch_roots(self) -> list[WatchRoot]:
        # The store has no Antigravity root, so the homes come from the settings.
        from backend.config import get_settings

        return [WatchRoot(Path(h), WATCH_PATTERNS, create=False) for h in get_settings().antigravity_homes]

    # The copy -------------------------------------------------------------

    def archive_sync(self, ctx: SyncContext) -> SyncReport | None:
        """One locked pass per home; one report for all of them.

        A missing home is skipped, and so is a home with nothing to copy yet
        (no ``brain/``, no summary database, and no ``conversations/*.pb`` of an
        older IDE): it would warn on every pass.
        """
        out = SyncReport()
        ran = False
        for home in map(Path, ctx.settings.antigravity_homes):
            if not (any(_stat_key(home / name) for name in ("brain", SUMMARY_DB))
                    or long_paths.glob(home / "conversations", f"*{RAW_SUFFIX}")):
                continue
            archive = self._root / home_key(home)
            report = run_locked_pass(
                ctx, source_home=home, archive_dir=archive,
                body=lambda r, h=home, a=archive: sync_home(h, a, r),
            )
            if report.skipped_reason == "no_home":
                continue
            ran = True
            out.wrote_any = out.wrote_any or report.wrote_any
            out.warnings.extend(report.warnings)
            for key, n in report.counts.items():
                out.counts[key] = out.counts.get(key, 0) + n
            # A busy home makes the caller copy again (write_gate.sync_busy).
            out.skipped_reason = out.skipped_reason or report.skipped_reason
        if not ran:
            out.skipped_reason = "no_home"
        # #92: a machine with only Antigravity conversations also gets its id, as for Codex.
        elif out.wrote_any and this_machine_dir(self._store.data_dir) is None:
            out.warn("Antigravity: this machine has no id; its rows name no machine")
        return out

    # The readers ------------------------------------------------------------

    def _home_dirs(self) -> list[Path]:
        """This machine's homes (``antigravity/<home_key>``), then those of other machines (#92)."""
        roots = [self._root]
        try:
            roots += [m / ARCHIVE_DIR for m in sorted(long_paths.iterdir(self._store.data_dir / MACHINES_DIR))
                      if MACHINE_ID_RE.fullmatch(m.name)]
        except OSError:
            pass
        out = []
        for root in roots:
            try:
                out += sorted(p for p in long_paths.iterdir(root) if _HOME_DIR_RE.fullmatch(p.name) and fs_path(p).is_dir())
            except OSError:
                continue
        return out

    @staticmethod
    def _is_mine(home_dir: Path) -> bool:
        return not (home_dir.parent.name == ARCHIVE_DIR and home_dir.parent.parent.parent.name == MACHINES_DIR)

    def _snapshot_files(self) -> list[Path]:
        out = []
        for home_dir in self._home_dirs():
            try:
                names = sorted(os.listdir(fs_path(home_dir / CONVERSATIONS_DIR)))
            except OSError:
                continue
            out.extend(home_dir / CONVERSATIONS_DIR / n for n in names
                       if n.endswith(".json") and ID_RE.fullmatch(n[:-5]))
        return out

    def _newest(self, paths: list[Path]) -> Path | None:
        """The newest copy of one conversation id across homes (A5).

        This machine's copies win over another machine's; then the latest
        summary time, then the longest step log; a tie goes to the first home.
        """
        copies = [p for p in paths if _snapshot(p) is not None]
        if len(copies) == 1:
            return copies[0]  # one copy: nothing to rank (G7a: it saves stats and path work per row)
        mine = [p for p in copies if self._is_mine(p.parent.parent)]

        def rank(p: Path) -> tuple[str, int]:
            size = (_stat_key(transcript_of(p)) or (0, 0))[1]
            return (_iso(_summary(_snapshot(p) or {}).get("last_modified_time")) or "", size)

        pool = mine or copies
        return max(pool, key=rank) if pool else None  # max keeps the first of equal ranks

    def discover(self) -> list[Path]:
        """The snapshot of each conversation (one per id): the index's conversation file."""
        by_id: dict[str, list[Path]] = {}
        for p in self._snapshot_files():
            by_id.setdefault(p.stem, []).append(p)
        out = []
        for paths in by_id.values():
            best = self._newest(paths)
            if best is not None:
                out.append(best)
        return out

    def cache_token(self, path: Path) -> str:
        """Changes when the snapshot, the transcript copy, a revision, or a sidecar folder of this
        conversation changes, or any conversation of the tree (its ``parent_uuid`` and
        ``child_uuids``, G5). Raises ``OSError`` like ``stat``."""
        return f"{fs_path(path).stat().st_mtime_ns};{_row_key(path)};{[p.name for p in _revisions(path)]};{self.tree_token()}"

    def tree_token(self) -> str:
        """Changes when the row of any conversation can change: the key of the subagent graph cache.

        It stamps what ``_row_key`` stamps for every conversation: the snapshots, the transcript
        copies, and the sidecar folders. One ``scandir`` per archive folder stats only the entries
        that exist (G7a: four ``Path`` stats per conversation took 62 ms for 2,000 conversations).
        """
        return hashlib.sha256(repr(sorted(self._stamps().items())).encode()).hexdigest()

    def _stamps(self) -> dict[tuple[str, str, str], tuple[int, int]]:
        """``(home_dir, folder, name) -> (mtime_ns, size)`` of every entry that ``_row_key`` reads."""
        out: dict[tuple[str, str, str], tuple[int, int]] = {}
        for home_dir in self._home_dirs():
            for folder, name_re in _STAMPED:
                try:
                    with os.scandir(fs_path(home_dir / folder)) as it:
                        entries = [e for e in it if name_re.fullmatch(e.name)]
                except OSError:
                    continue
                for entry in entries:
                    try:
                        st = entry.stat()
                    except OSError:
                        continue
                    size = 0 if entry.is_dir() else st.st_size  # as _dir_key: a folder's size differs by API on Windows
                    out[(str(home_dir), folder, entry.name)] = (st.st_mtime_ns, size)
        return out

    def load(self, path: Path) -> dict[str, Any] | None:
        """The conversation dict of one snapshot; ``None`` when it has nothing to show (A6)."""
        snapshot = _snapshot(path)
        if snapshot is None:
            return None
        conv_id = path.stem
        transcript, revisions = transcript_of(path), _revisions(path)
        read = read_steps(transcript, revisions)
        conv = project_conversation(
            conv_id, read, truncated_source=snapshot.get("source_file") == SHORT_TRANSCRIPT,
        )
        summary = _summary(snapshot)
        has_log = _stat_key(transcript) is not None or bool(revisions)
        raw = None if has_log else _stat_key(raw_of(path))  # only a raw file: nothing to read
        if conv["has_turn"]:
            notices = _notices(conv)
            name = _text(summary.get("title")) or _first_user_text(conv)
        elif raw is not None:
            # Shown, never hidden (A6): the file is kept, but its format is not one Explorer reads.
            notices = [UNREADABLE]
            name = _text(summary.get("title")) or _text(summary.get("preview"))
        elif not has_log and isinstance(summary.get("step_count"), int) and summary["step_count"] > 0:
            notices = [NO_STEP_LOG]
            name = _text(summary.get("title")) or _text(summary.get("preview"))
        else:
            return None

        workspaces = summary.get("workspaces")
        project = workspaces[0] if isinstance(workspaces, list) and workspaces and isinstance(workspaces[0], str) else None
        if not project:
            mention = _MENTION_RE.search(next((m["text"] for m in conv["chat_messages"] if m.get("sender") == "human"), ""))
            project = mention.group(1) if mention else None
        modified = _iso(summary.get("last_modified_time"))
        if modified is None and raw is not None:
            # The copier gave the raw copy the source's modification time.
            modified = datetime.fromtimestamp(raw[0] / 1e9, UTC).isoformat()
        home_dir = path.parent.parent
        conversation_links(conv, conv_id, home_dir, summary)  # G5: subagents and messages
        home_name = snapshot.get("home_name") if isinstance(snapshot.get("home_name"), str) else ""
        home_abs = _configured_home(home_dir.name) if self._is_mine(home_dir) else None
        conv.update(
            uuid=conv_id,
            # G5: a child with no title and no user text is named by its role from the parent's
            # sidecar, here, so the search index gets the name too. link_rows then applies the
            # parent call's Role, which wins in the rare case that the call and the sidecar differ.
            name=name or sidecar_role(home_dir, conv_id, summary) or f"Antigravity conversation {conv_id[:8]}",
            ag_name_fallback=not name,
            summary="",
            source=DESCRIPTOR.id,
            project_path=project,
            created_at=conv["created_at"] or modified,
            updated_at=conv["updated_at"] or modified,
            source_name=_text(summary.get("title")) or None,
            source_home=_display_home(home_abs) if home_abs else (f"~/.gemini/{home_name}" if home_name else None),
            source_home_abs=home_abs,
            source_interface=INTERFACES.get(home_name),
            notices=notices,
            **machine_fields(path),
        )
        return conv

    def _row(self, path: Path, key: tuple[Any, ...]) -> dict[str, Any] | None:
        """The cached list row: it changes when the snapshot, the transcript copy, or a sidecar
        folder changes (a new revision always rewrites the copy). ``key`` is ``_row_key(path)``,
        from one directory scan (``_row_key_from``)."""
        with _cache_lock:
            hit = _row_cache.get(path)
        if hit is not None and hit[0] == key:
            return hit[1]
        conv = self.load(path)
        if conv is not None:
            messages = conv.pop("chat_messages")
            conv.pop("compact_markers", None)
            conv["message_count"] = len(messages)
            conv["human_message_count"] = sum(1 for m in messages if m.get("sender") == "human")
        with _cache_lock:
            _row_cache[path] = (key, conv)
        return conv

    def list_rows(self, *, full_content: bool, include_phantom: bool) -> list[dict[str, Any]]:
        out = []
        stamps = None if full_content else self._stamps()
        for path in self.discover():
            if stamps is None:
                row = self.load(path)
            else:
                row = self._row(path, _row_key_from(stamps, path))
                row = dict(row) if row is not None else None  # callers must not change the cache
            if row is not None:
                out.append(row)
        link_rows(out)  # G5: the tree and the badge counts, from the rows only
        return out

    def find(self, uuid: str) -> tuple[dict[str, Any], Path] | None:
        if not isinstance(uuid, str) or not ID_RE.fullmatch(uuid):
            return None
        best = self._newest([p for p in self._snapshot_files() if p.stem == uuid])
        data = self.load(best) if best is not None else None
        if data is None:
            return None
        # Only here, not in load(): every list row would scan the list again (as Codex).
        rows = self.list_rows(full_content=False, include_phantom=False)
        own = next((r for r in rows if r["uuid"] == uuid), {})
        data["parent_uuid"] = own.get("parent_uuid")
        data["name"] = own.get("name") or data["name"]  # a child's role name (link_rows)
        children = [r for r in rows if r.get("parent_uuid") == uuid]
        data["child_uuids"] = [r["uuid"] for r in sorted(children, key=lambda r: (str(r.get("created_at") or ""), r["uuid"]))]
        return data, best

    def load_for_index(self, path: Path) -> dict[str, Any] | None:
        return self.load(path)

    def branch_flag(self, data: dict[str, Any], chat_messages: list[dict[str, Any]]) -> bool:
        return False  # one chronological stream
