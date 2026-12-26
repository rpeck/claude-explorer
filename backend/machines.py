"""Machines: labels, export rules, bundles, and the shared sync folder (issue #92).

One archive can hold the sessions of several machines. Each machine has a
random id (``~/.claude-explorer/machine.json``) and writes only its own
folder, ``machines/<id>/``. Two transports carry a machine's sessions to
another machine, on the same layout:

- **Bundles:** ``archive export`` writes a zip (optionally encrypted with a
  passphrase); ``archive import`` adds its files under ``machines/<id>/``.
- **The shared sync folder** (``shared_archive_dir``): the watcher writes
  this machine's allowed files to ``<shared>/machines/<own id>/`` and copies
  every other machine's folder into ``<data_dir>/machines/<id>/``.

Nothing leaves a machine by default: the export rules
(``~/.claude-explorer/export-rules.json``) start in mode "off". An import
and a pull only add and append (CLAUDE.md principle 2).

Both transports are signed (D2): a bundle carries ``signature.json``, and
a push writes one signed ``signed-manifest.json``. Unsigned data is
refused, and older signed data never rolls a newer copy back.
``backend.machine_keys`` holds the key and the trust rule.

The MCP closure imports this module through ``backend.write_gate``, so the
heavy imports (``cryptography``, the store, the readers) stay inside the
functions.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import sys
import tempfile
import time
import unicodedata
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import IO, TYPE_CHECKING, Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend import archive_sync as _archive
from backend import long_paths, machine_keys
from backend.archive_sync import (
    LOCK_FILE_NAME,
    MACHINE_FILE,
    MACHINE_ID_RE,
    MACHINES_DIR,
    ArchiveLock,
    SyncReason,
    SyncReport,
    _read_meta,
    own_machine_id,
    read_identity,
    sync_small_file,
    sync_stream,
    write_machine_marker,
)
from backend.config import canonical_home_dir, get_settings
from backend.long_paths import error_text, fs_path, is_inside, real_path
from fetcher.atomic import atomic_write_bytes

if TYPE_CHECKING:
    from backend.config import Settings

log = logging.getLogger(__name__)

# Size limits on input from another machine (S3). Module constants, so tests can lower them.
#: manifest.json and machine.json of a bundle.
MAX_MANIFEST_BYTES = 1 << 20
#: A .json member of a bundle, or a .json file in the shared folder.
MAX_JSON_BYTES = 8 << 20
#: The total uncompressed size of a bundle, and the upload limit of the import route (413).
MAX_BUNDLE_BYTES = 4 << 30
#: A bundle must leave this much free space in the data folder.
FREE_SPACE_MARGIN_BYTES = 1 << 30
#: A .jsonl member or file. The cap is the lower of this and the
#: backend.archive_sync global, both read at call time.
MAX_DECODED_BYTES = 1 << 30
#: An Antigravity ``raw/<id>.pb`` (#170 G6b). Each copy step reads the whole file into
#: memory (the copier, the export, the import's compare with the old copy), so 128 MiB
#: keeps one import under a few hundred MB; one IDE conversation is far smaller. A file
#: over it is skipped with a warning and never refuses the rest of a bundle.
MAX_RAW_BYTES = 128 << 20


def _jsonl_cap() -> int:
    return min(MAX_DECODED_BYTES, _archive.MAX_DECODED_BYTES)

RULES_FILE = "export-rules.json"
STATE_FILE = "export-state.json"
LABELS_FILE = "machine-labels.json"
MANIFEST_FILE = "manifest.json"
#: The signature of a bundle (S2), next to its manifest.json.
SIGNATURE_FILE = "signature.json"
#: The signed list of a machine folder in the shared folder (S3, amendment A1: one file,
#: the list and its signature together, so a sync client cannot deliver one without the other).
SHARED_MANIFEST = "signed-manifest.json"
SHARED_MANIFEST_VERSION = 2
_BUNDLE_SIG_PREFIX = b"CEXB-SIG1\n"
_SHARED_SIG_PREFIX = b"CESF-SIG2\n"
#: B6: the size limit of ``signed-manifest.json`` (MAX_MANIFEST_BYTES stays for bundle manifests).
MAX_SIGNED_LIST_BYTES = 16 << 20
#: An encrypted bundle starts with this. Then format 2: the marker b"\x00KDF", log2(N), r, p
#: of scrypt, the salt, the nonce prefix, the frames. Format 1 (before the
#: parameters were recorded, N=2^15, r=8, p=1): the salt right after the magic.
BUNDLE_MAGIC = b"CEXB1"
_FORMAT_2 = b"\x00KDF"  # 4 bytes: a format 1 salt starts with them only by a 2^-32 chance
# The scrypt parameters that decryption accepts; others are refused before scrypt runs.
_KDF_LOG2_N = range(15, 19)
_KDF_R = range(1, 9)
_KDF_P = range(1, 17)
BUNDLE_SUFFIX = ".cebundle"
MAX_LABEL = 64
#: The folders of a machine that a bundle or the shared folder carries: the
#: ``machine_folder`` of each source descriptor, in registry order (a test checks it).
PARTS = ("claude-code", "cowork", "codex", "antigravity")
#: Under this machine's folder: the copy metadata of the push to the shared folder.
PUSH_STATE_DIR = "shared-push"
#: In PUSH_STATE_DIR: (size, mtime_ns, sha256) of each pushed file, and the last signed list.
PUSH_HASHES_FILE = "signed-hashes.json"
#: In ~/.claude-explorer: one file per other machine, the hashes that a pull checked.
PULL_STATE_DIR = "shared-pull"

Source = Literal["claude-code", "cowork", "codex", "antigravity"]
BundleReason = Literal[
    "export_off", "not_a_bundle", "bad_hash", "passphrase_required",
    "bad_passphrase", "own_machine", "missing_base", "not_encrypted", "too_large", "bad_kdf",
    "unsigned", "bad_signature", "key_refused", "no_key", "bad_time",
]

_CHUNK = 1 << 20
_SALT = 16
_NONCE_PREFIX = 8
_FRAME_MAX = _CHUNK + 16
_SCRYPT_LOG2_N, _SCRYPT_R, _SCRYPT_P = 17, 8, 1
_LEGACY_SCRYPT = (15, 8, 1)
_HOME_DIR_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_STEM_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,199}")
_SHA_RE = re.compile(r"[0-9a-f]{64}")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
# A pass that a person waits for stops after this time (as in archive_sync).
_PASS_BUDGET_S: dict[str, float] = {"refresh": 20.0, "cli": 20.0}


class BundleError(Exception):
    """A refused export or import. ``reason`` is a stable code; nothing was written."""

    MESSAGES: ClassVar[dict[str, str]] = {
        "export_off": "Export is off. Set the export mode to \"Export\" first.",
        "not_a_bundle": "This file is not a Claude Explorer bundle.",
        "bad_hash": "The bundle is damaged: a file does not match its hash.",
        "passphrase_required": "This bundle is encrypted. Give its passphrase.",
        "bad_passphrase": "The passphrase is wrong.",
        "own_machine": "This bundle comes from this machine.",
        "missing_base": "The bundle continues files that this archive does not have.",
        "not_encrypted": "You gave a passphrase, but this bundle is not encrypted.",
        "too_large": "The bundle is over a size limit.",
        "bad_kdf": "The encryption parameters of this bundle are out of range.",
        "unsigned": "This bundle has no valid signature. Claude Explorer imports only signed bundles.",
        "bad_signature": "The signature of this bundle does not match its contents: it was changed after the export.",
        "key_refused": "This bundle has another signing key than the one you require for its machine.",
        "no_key": "This machine has no signing key, and none can be made.",
        "bad_time": "This bundle was made more than 24 hours after this machine's time: its clock is wrong, "
                    "or someone else made it.",
    }

    def __init__(self, reason: BundleReason, detail: str | None = None) -> None:
        self.reason = reason
        super().__init__(detail or self.MESSAGES[reason])


# --- Export rules -----------------------------------------------------------


class AllowRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: A missing field matches every source.
    source: Source | None = None
    #: A glob on the project folder; "~" expands, "**" crosses "/".
    project: str | None = None


class ExportRules(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = 1
    mode: Literal["off", "export", "receive-only"] = "off"
    allow: list[AllowRule] = Field(default_factory=list)
    deny: list[str] = Field(default_factory=list)
    #: "YYYY-MM-DD": only sessions whose last record is on or after this day.
    since: str | None = None

    @field_validator("since")
    @classmethod
    def _check_since(cls, value: str | None) -> str | None:
        if value in (None, ""):
            return None
        if not _DATE_RE.fullmatch(value):
            raise ValueError("since must be YYYY-MM-DD")
        date.fromisoformat(value)
        return value


def _rules_path() -> Path:
    return canonical_home_dir() / RULES_FILE


def load_export_rules() -> ExportRules:
    """The export rules; defaults (mode "off") for a missing or bad file. Never raises."""
    path = _rules_path()
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return ExportRules()
    except OSError as exc:
        log.warning("cannot read %s: %s; nothing is exported", path, exc)
        return ExportRules()
    try:
        return ExportRules.model_validate_json(raw)
    except ValueError as exc:
        log.warning("%s is not valid: %s; nothing is exported", path, exc)
        return ExportRules()


def save_export_rules(rules: ExportRules) -> None:
    path = _rules_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(path, (rules.model_dump_json(indent=2) + "\n").encode("utf-8"))


def _fold(text: str) -> str:
    return text.casefold() if sys.platform in ("darwin", "win32") else text


def _glob_re(pattern: str) -> re.Pattern[str]:
    """A glob as a regex: "*" and "?" stay inside one folder, "**" crosses "/"."""
    p = pattern.strip().replace("\\", "/")
    if p == "~" or p.startswith("~/"):
        p = Path.home().as_posix() + p[1:]
    out, i = [], 0
    while i < len(p):
        if p.startswith("/**", i) and (i + 3 == len(p) or p[i + 3] == "/"):
            out.append("(?:/.*)?")
            i += 3
        elif p.startswith("**", i):
            out.append(".*")
            i += 2
        else:
            c = p[i]
            out.append("[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c))
            i += 1
    return re.compile(_fold("".join(out)))


_WILDCARD = re.compile(r"[*?\[]")


def _norm(path: str) -> str:
    """``~`` expanded, ``os.path.normpath``, forward slashes, no trailing slash."""
    p = path.strip()
    if p == "~" or p.startswith(("~/", "~\\")):
        p = str(Path.home()) + p[1:]
    p = os.path.normpath(p).replace("\\", "/")
    return p.rstrip("/") or "/"


def _real(path: str) -> str | None:
    """The ``realpath`` form of an existing path, else None."""
    try:
        return _norm(real_path(path)) if os.path.exists(fs_path(path)) else None
    except (OSError, ValueError):
        return None


def _glob_match(pattern: str, project: str | None) -> bool:
    """An allow match: both sides in their normpath form."""
    if not project:
        return False
    return _glob_re(_norm(pattern)).fullmatch(_fold(_norm(project))) is not None


def _deny_patterns(pattern: str) -> list[str]:
    """A deny glob in every form it must match: normpath, and realpath of its literal folder.

    A glob with no wildcard also covers everything under it ("X" = "X" and "X/**").
    """
    p = _norm(pattern)
    out = [p]
    parts = p.split("/")
    cut = next((i for i, part in enumerate(parts) if _WILDCARD.search(part)), len(parts))
    literal = "/".join(parts[:cut]) or "/"
    real = _real(literal)
    if real is not None:
        out.append(_norm(real + "/" + "/".join(parts[cut:])) if cut < len(parts) else real)
    if cut == len(parts):  # no wildcard: the folder and everything under it
        out += [f"{x.rstrip('/')}/**" for x in list(out)]
    return out


def _deny_match(pattern: str, path: str) -> bool:
    forms = {_norm(path)}
    real = _real(path)
    if real is not None:
        forms.add(real)
    regexes = [_glob_re(p) for p in _deny_patterns(pattern)]
    return any(rx.fullmatch(_fold(f)) for rx in regexes for f in forms)


def session_allowed(
    rules: ExportRules, source: str, project: str | None, last: datetime | None,
    deny_paths: list[str] | None = None,
) -> bool:
    """True when the rules let this session leave the machine (deny wins).

    The deny rules check ``deny_paths`` (default: the project). They fail
    closed: with any deny rule, a session with no path to check stays here.
    """
    if rules.mode != "export":
        return False
    if not any(
        (r.source is None or r.source == source) and (r.project is None or _glob_match(r.project, project))
        for r in rules.allow
    ):
        return False
    paths = [p for p in (deny_paths if deny_paths is not None else [project]) if p]
    if rules.deny and not paths:
        return False
    if any(_deny_match(d, p) for d in rules.deny for p in paths):
        return False
    if rules.since:
        if last is None:
            return False
        last = last if last.tzinfo else last.replace(tzinfo=UTC)
        if last.astimezone(UTC).date() < date.fromisoformat(rules.since):
            return False
    return True


# --- The sessions of this machine ---------------------------------------------


@dataclass
class _Session:
    source: Source
    project: str | None
    last: datetime | None
    #: (bundle path under machines/<id>/, the file to read)
    files: list[tuple[str, Path]]
    #: The paths that the deny rules check; None = the project.
    deny_paths: list[str] | None = None


def _parse_time(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


# (kind, path) -> ((size, mtime_ns), (project, last)); the rules read every session.
_info_memo: dict[tuple[str, Path], tuple[tuple[int, int], tuple[str | None, datetime | None] | None]] = {}


def _info(kind: str, path: Path, stat_path: Path, read: Any) -> tuple[str | None, datetime | None] | None:
    try:
        st = fs_path(stat_path).stat()
    except OSError:
        return None
    key = (st.st_size, st.st_mtime_ns)
    hit = _info_memo.get((kind, path))
    if hit is not None and hit[0] == key:
        return hit[1]
    try:
        data = read(path)
    except Exception:  # one bad session must not stop an export
        log.exception("export: cannot read %s", path)
        data = None
    value = (data.get("project_path") or None, _parse_time(data.get("updated_at"))) if data else None
    _info_memo[(kind, path)] = (key, value)
    return value


def _own_folder(data_dir: Path) -> Path | None:
    mid = own_machine_id()
    return data_dir / MACHINES_DIR / mid if mid else None


def _cc_sessions(claude_dir: Path, own: Path | None) -> list[_Session]:
    from backend.cc_jsonl_io import discover_jsonl_files, read_conversation_summary_fast
    from backend.cc_subagents import iter_archive_files, legacy_session_id

    roots = [claude_dir, *([own / "claude-code"] if own else [])]
    mains: dict[str, Path] = {}
    agents: dict[str, dict[str, Path]] = {}
    for root in roots:
        projects = root / "projects"
        for p in discover_jsonl_files(root):
            mains.setdefault(p.relative_to(projects).as_posix(), p)
        # The same files as the archive copy: every layout, internal runs, journals, side files.
        for a in iter_archive_files(root):
            parts = a.relative_to(projects).parts
            if len(parts) > 2:  # <project>/<session>/subagents/...
                owner = f"{parts[0]}/{parts[1]}.jsonl"
            elif a.suffix == ".jsonl" and (sid := legacy_session_id(a)):
                owner = f"{parts[0]}/{sid}.jsonl"
            else:
                continue
            agents.setdefault(owner, {}).setdefault("/".join(parts), a)
    out = []
    for rel, path in sorted(mains.items()):
        info = _info("cc", path, path, read_conversation_summary_fast)
        if info is None:
            continue
        files = [(f"claude-code/projects/{rel}", path)]
        files += [(f"claude-code/projects/{arel}", apath) for arel, apath in sorted(agents.get(rel, {}).items())]
        out.append(_Session("claude-code", info[0], info[1], files))
    return out


def _cowork_sessions(cowork_root: Path | None, own: Path | None) -> list[_Session]:
    from backend.cowork_reader import iter_cowork_session_dirs, read_cowork_conversation

    dirs: dict[str, Path] = {}
    for root in (cowork_root, *([own / "cowork"] if own else [])):
        if root is None:
            continue
        for d in iter_cowork_session_dirs(root):
            dirs.setdefault(d.relative_to(root).as_posix(), d)
    out = []
    for rel, d in sorted(dirs.items()):
        audit = d / "audit.jsonl"
        info = _info("cowork", d, audit, read_cowork_conversation)
        if info is None:
            continue
        files = [(f"cowork/{rel}/audit.jsonl", audit)]
        sidecar = d.with_suffix(".json")
        if fs_path(sidecar).is_file():
            files.append((f"cowork/{rel}.json", sidecar))
        out.append(_Session("cowork", info[0], info[1], files, _cowork_host_folders(sidecar)))
    return out


def _cowork_host_folders(sidecar: Path) -> list[str]:
    """The host folders of a local Cowork session: the deny rules check these (S2).

    The sandbox ``cwd`` (``/sessions/<vm>``) says nothing about where the
    files came from, so the deny rules check the folders in
    ``userSelectedFolders``: strings, or objects with a string ``path``.
    """
    data = _read_json_capped(sidecar) or {}
    items = data.get("userSelectedFolders")
    found = []
    for item in items if isinstance(items, list) else []:
        path = item.get("path") if isinstance(item, dict) else item  # remote Cowork: {"path": ...}
        if isinstance(path, str) and path:
            found.append(path)
    return found


def _read_json_capped(path: Path) -> dict[str, Any] | None:
    """A JSON object from a file of at most MAX_JSON_BYTES; else None."""
    try:
        if fs_path(path).stat().st_size > MAX_JSON_BYTES:
            return None
        data = json.loads(fs_path(path).read_bytes())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _codex_sessions(data_dir: Path) -> list[_Session]:
    from backend.sources.codex import ARCHIVE_DIR, HOME_FILE, ROLLOUTS_DIR, THREADS_DIR

    root = data_dir / ARCHIVE_DIR
    try:
        homes = sorted(p for p in long_paths.iterdir(root) if _HOME_DIR_RE.fullmatch(p.name) and fs_path(p).is_dir())
    except OSError:
        return []
    out = []
    for home in homes:
        home_file = home / HOME_FILE
        try:
            threads = sorted(long_paths.glob(home / THREADS_DIR, "*.json"))
        except OSError:
            continue
        for t in threads:
            data = _read_meta(t)
            if data is None:
                continue
            files = [(f"codex/{home.name}/{HOME_FILE}", home_file)] if fs_path(home_file).is_file() else []
            files.append((f"codex/{home.name}/{THREADS_DIR}/{t.name}", t))
            for r in data.get("rollouts") or []:
                stem = r.get("stem") if isinstance(r, dict) else None
                rollout = home / ROLLOUTS_DIR / f"{stem}.jsonl"
                if isinstance(stem, str) and _STEM_RE.fullmatch(stem) and fs_path(rollout).is_file():
                    files.append((f"codex/{home.name}/{ROLLOUTS_DIR}/{stem}.jsonl", rollout))
            ms = data.get("updated_at_ms")
            last = datetime.fromtimestamp(ms / 1000, UTC) if isinstance(ms, int) and not isinstance(ms, bool) else None
            cwd = data.get("cwd") if isinstance(data.get("cwd"), str) else None
            out.append(_Session("codex", cwd, last, files))
    return out


def _antigravity_sessions(data_dir: Path) -> list[_Session]:
    """This machine's Antigravity copies (``antigravity/<home_key>/``), one session per conversation.

    A conversation is its snapshot, its step log with its revisions, its
    subagent and message sidecars, and its ``raw/<id>.pb`` (an older IDE's
    file, #170 G6b). A ``.pb`` with no snapshot goes as its own session, with
    no project. With no summary time, the ``.pb`` file's modification time
    counts for "since". The copy state (``<id>.meta.json``, with
    this machine's absolute ``source_path``) and the artifacts stay here
    (UX.md "Machines"). The project is the
    first workspace, and the deny rules check every workspace (fail closed).
    """
    from backend.antigravity.copier import (
        CONVERSATIONS_DIR,
        MESSAGES_DIR,
        RAW_DIR,
        RAW_SUFFIX,
        SUBAGENTS_DIR,
        TRANSCRIPTS_DIR,
    )
    from backend.sources.antigravity import ARCHIVE_DIR

    root = data_dir / ARCHIVE_DIR
    try:
        homes = sorted(p for p in long_paths.iterdir(root) if _HOME_DIR_RE.fullmatch(p.name) and fs_path(p).is_dir())
    except OSError:
        return []
    out = []
    for home in homes:
        pre = f"{ARCHIVE_DIR}/{home.name}"
        try:
            snapshots = sorted(long_paths.glob(home / CONVERSATIONS_DIR, "*.json"))
        except OSError:
            continue
        raws = {}
        with contextlib.suppress(OSError):
            for f in long_paths.glob(home / RAW_DIR, f"*{RAW_SUFFIX}"):
                if valid_relpath(p := f"{pre}/{RAW_DIR}/{f.name}"):
                    raws[f.name[:-len(RAW_SUFFIX)]] = (p, f)
        for snap in snapshots:
            conv = snap.name[:-5]
            bpath = f"{pre}/{CONVERSATIONS_DIR}/{snap.name}"
            data = _read_meta(snap) if valid_relpath(bpath) else None
            if data is None:
                continue
            files = [(bpath, snap)]
            raw = raws.pop(conv, None)
            for folder, pattern in ((TRANSCRIPTS_DIR, f"{conv}.*"), (f"{SUBAGENTS_DIR}/{conv}", "*.json"),
                                    (f"{MESSAGES_DIR}/{conv}", "*.json")):
                try:
                    found = sorted(long_paths.glob(home / folder, pattern))
                except OSError:
                    continue
                # Only names that the other machine accepts: one bad name refuses a whole bundle.
                files += [(p, f) for f in found if valid_relpath(p := f"{pre}/{folder}/{f.name}")]
            summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
            spaces = summary.get("workspaces")
            workspaces = [w for w in spaces if isinstance(w, str) and w] if isinstance(spaces, list) else []
            # shortcut: "since" reads the summary time; a conversation with no summary row stays when "since" is set.
            last = _parse_time(summary.get("last_modified_time"))
            if raw is not None and (raw_time := _raw_time(*raw)) is not None:
                files.append(raw)
                last = last or raw_time
            out.append(_Session("antigravity", workspaces[0] if workspaces else None, last, files, workspaces or None))
        for raw in raws.values():  # no snapshot: no workspace, so any deny rule keeps it here (fail closed)
            if (raw_time := _raw_time(*raw)) is not None:
                out.append(_Session("antigravity", None, raw_time, [raw], None))
    return out


def _raw_time(bpath: str, path: Path) -> datetime | None:
    """The modification time of a ``.pb`` that may leave; None when it cannot (gone, or over MAX_RAW_BYTES)."""
    try:
        st = fs_path(path).stat()
    except OSError:
        return None
    if st.st_size > MAX_RAW_BYTES:
        log.warning("export: skipped %s: over MAX_RAW_BYTES (%d bytes)", bpath, MAX_RAW_BYTES)
        return None
    return datetime.fromtimestamp(st.st_mtime_ns / 1e9, UTC)


def _sessions() -> list[_Session]:
    from backend.store import ConversationStore

    store = ConversationStore()
    own = _own_folder(store.data_dir)
    return [
        *_cc_sessions(store.claude_dir, own),
        *_cowork_sessions(store.cowork_root, own),
        *_codex_sessions(store.data_dir),
        *_antigravity_sessions(store.data_dir),
    ]


def _allowed_files(rules: ExportRules) -> list[tuple[str, Path, _Session]]:
    """Every file that leaves this machine, once each, in session order."""
    out, seen = [], set()
    for s in _sessions():
        if not session_allowed(rules, s.source, s.project, s.last, s.deny_paths):
            continue
        for bpath, src in s.files:
            if bpath not in seen:
                seen.add(bpath)
                out.append((bpath, src, s))
    return out


# --- The export plan ----------------------------------------------------------


class PreviewFile(BaseModel):
    path: str
    bytes: int
    source: Source
    project: str | None = None


class ExportPreview(BaseModel):
    files: list[PreviewFile]
    file_count: int
    total_bytes: int


class ExportResult(BaseModel):
    path: str
    file_count: int
    total_bytes: int
    encrypted: bool


@dataclass
class _Part:
    path: str
    src: Path
    session: _Session
    offset: int
    length: int
    size: int
    mtime_ns: int
    hasher: Any  # hashlib sha256 of the bytes before offset
    data: bytes | None = None  # a small file, read whole


def _state_path() -> Path:
    return canonical_home_dir() / STATE_FILE


def _load_state(mid: str) -> dict[str, dict[str, Any]]:
    data = _read_meta(_state_path())
    if not data or data.get("machine_id") != mid or not isinstance(data.get("files"), dict):
        return {}
    return {k: v for k, v in data["files"].items() if isinstance(v, dict)}


def _complete_length(path: Path, size: int) -> int:
    """The byte count up to the last newline: a last line without one can still grow."""
    with open(fs_path(path), "rb") as fh:
        end = size
        while end > 0:
            start = max(0, end - 65536)
            fh.seek(start)
            block = fh.read(end - start)
            cut = block.rfind(b"\n")
            if cut != -1:
                return start + cut + 1
            end = start
    return 0


def _hash_prefix(path: Path, length: int) -> Any:
    h = hashlib.sha256()
    with open(fs_path(path), "rb") as fh:
        left = length
        while left > 0:
            block = fh.read(min(left, _CHUNK))
            if not block:
                break
            h.update(block)
            left -= len(block)
    return h


def _plan_file(bpath: str, src: Path, session: _Session, entry: dict[str, Any] | None) -> _Part | None:
    try:
        st = fs_path(src).stat()
    except OSError:
        return None
    if not bpath.endswith(".jsonl"):
        try:
            data = fs_path(src).read_bytes()
        except OSError:
            return None
        if entry and entry.get("sha256") == hashlib.sha256(data).hexdigest() and entry.get("bytes") == len(data):
            return None
        return _Part(bpath, src, session, 0, len(data), st.st_size, st.st_mtime_ns, hashlib.sha256(), data)
    if entry and entry.get("size") == st.st_size and entry.get("mtime_ns") == st.st_mtime_ns:
        return None
    try:
        complete = _complete_length(src, st.st_size)
    except OSError:
        return None
    done = entry.get("bytes") if entry else None
    if isinstance(done, int) and 0 < done <= complete:
        h = _hash_prefix(src, done)
        if h.hexdigest() == entry.get("sha256"):
            if done == complete:
                return None
            return _Part(bpath, src, session, done, complete - done, st.st_size, st.st_mtime_ns, h)
    if complete == 0:
        return None
    return _Part(bpath, src, session, 0, complete, st.st_size, st.st_mtime_ns, hashlib.sha256())


def _plan(full: bool) -> tuple[str | None, list[_Part]]:
    rules = load_export_rules()
    if rules.mode != "export":
        return None, []
    mid = own_machine_id(create=True)
    if mid is None:
        return None, []
    state = {} if full else _load_state(mid)
    parts = []
    for bpath, src, session in _allowed_files(rules):
        part = _plan_file(bpath, src, session, state.get(bpath))
        if part is not None:
            parts.append(part)
    return mid, parts


def preview_export(*, full: bool = False) -> ExportPreview:
    """What :func:`export_bundle` would write now; empty unless the mode is "export"."""
    _, parts = _plan(full)
    files = [PreviewFile(path=p.path, bytes=p.length, source=p.session.source, project=p.session.project)
             for p in parts]
    return ExportPreview(files=files, file_count=len(files), total_bytes=sum(f.bytes for f in files))


def default_bundle_name(now: datetime | None = None) -> str:
    """``claude-explorer-<label or id8>-<YYYYMMDD>.cebundle``, safe as a file name."""
    mid, label = read_identity()
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", label or "").strip("-.") or (mid or "machine")[:8]
    return f"claude-explorer-{name}-{(now or datetime.now(UTC)).strftime('%Y%m%d')}{BUNDLE_SUFFIX}"


def _write_part(zf: zipfile.ZipFile, name: str, part: _Part) -> str:
    h = hashlib.sha256()
    with zf.open(name, "w", force_zip64=True) as out:
        if part.data is not None:
            out.write(part.data)
            h.update(part.data)
            return h.hexdigest()
        with open(fs_path(part.src), "rb") as fh:
            fh.seek(part.offset)
            left = part.length
            while left > 0:
                block = fh.read(min(left, _CHUNK))
                if not block:
                    raise OSError(f"{part.src} became shorter during the export")
                out.write(block)
                h.update(block)
                part.hasher.update(block)
                left -= len(block)
    return h.hexdigest()


def _bundle_message(manifest: bytes, machine: bytes) -> bytes:
    """What a bundle signature signs (S2): manifest.json lists the hash of every file."""
    return _BUNDLE_SIG_PREFIX + hashlib.sha256(manifest).digest() + hashlib.sha256(machine).digest()


def export_bundle(dest: Path, *, passphrase: str | None = None, full: bool = False) -> ExportResult:
    """Write a bundle of this machine's allowed sessions to ``dest`` (a file or a folder).

    Incremental by default: a file that an earlier export carried gets only
    its new bytes (``export-state.json``). ``full`` carries everything.
    The bundle is signed with this machine's key (S2), made on first need.
    """
    if load_export_rules().mode != "export":
        raise BundleError("export_off")
    mid, parts = _plan(full)
    if mid is None:
        raise BundleError("export_off", "This machine has no id yet.")
    try:
        machine_keys.signing_key(create=True)
    except OSError as exc:
        raise BundleError("no_key", f"Cannot make this machine's signing key: {error_text(exc)}") from exc
    dest = Path(dest)
    if dest.is_dir():
        dest = dest / default_bundle_name()
    label = read_identity()[1]
    # A2: a later bundle always has a later "created", also after the clock was set back.
    created = _created_after((_read_meta(_state_path()) or {}).get("created"))
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".bundle-", dir=dest.parent)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        entries = []
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            base = f"{MACHINES_DIR}/{mid}"
            machine_bytes = json.dumps({"version": 1, "machine_id": mid, "label": label},
                                       indent=2, ensure_ascii=False).encode("utf-8")
            zf.writestr(f"{base}/{MACHINE_FILE}", machine_bytes)
            for part in parts:
                sha = _write_part(zf, f"{base}/{part.path}", part)
                entries.append({"path": part.path, "sha256": sha, "bytes": part.length, "offset": part.offset,
                                **({"mtime_ns": part.mtime_ns} if part.path.endswith(".pb") else {})})
            manifest = {
                "version": 1, "machine_id": mid, "label": label,
                "exported_at": created, "created": created,
                "encrypted": bool(passphrase), "files": entries,
            }
            manifest_bytes = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")
            zf.writestr(f"{base}/{MANIFEST_FILE}", manifest_bytes)
            public, signature = machine_keys.sign(_bundle_message(manifest_bytes, machine_bytes))
            zf.writestr(f"{base}/{SIGNATURE_FILE}", json.dumps({
                "version": machine_keys.SIGNATURE_VERSION, "algorithm": machine_keys.ALGORITHM,
                "public_key": machine_keys.b64(public), "signature": machine_keys.b64(signature),
            }, indent=2))
        if passphrase:
            enc = tmp.with_name(tmp.name + ".enc")
            try:
                with open(tmp, "rb") as src, open(enc, "wb") as out:
                    _encrypt(src, out, passphrase)
                os.replace(enc, dest)
            finally:
                enc.unlink(missing_ok=True)
        else:
            os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    _save_state(mid, parts, full, created)
    return ExportResult(path=str(dest), file_count=len(parts), total_bytes=sum(p.length for p in parts),
                        encrypted=bool(passphrase))


def _save_state(mid: str, parts: list[_Part], full: bool, created: str) -> None:
    files = {} if full else _load_state(mid)
    for p in parts:
        if p.data is not None:
            files[p.path] = {"bytes": p.length, "sha256": hashlib.sha256(p.data).hexdigest()}
        else:
            files[p.path] = {"bytes": p.offset + p.length, "sha256": p.hasher.hexdigest(),
                             "size": p.size, "mtime_ns": p.mtime_ns}
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"version": 1, "machine_id": mid, "created": created, "files": files}
    atomic_write_bytes(path, json.dumps(body).encode("utf-8"))


# --- Encryption: scrypt key, AES-GCM frames ---------------------------------------


def _key(passphrase: str, salt: bytes, log2_n: int, r: int, p: int) -> bytes:
    n = 1 << log2_n
    maxmem = max(256 << 20, 128 * r * (n + p)) + (32 << 20)
    return hashlib.scrypt(passphrase.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=maxmem, dklen=32)


def _aad(header: bytes, index: int, final: bool) -> bytes:
    return header + index.to_bytes(4, "big") + (b"\x01" if final else b"\x00")


def _encrypt(src: IO[bytes], out: IO[bytes], passphrase: str) -> None:
    """``MAGIC, salt, nonce prefix``, then frames of ``length, AES-GCM(chunk)``.

    The last frame is marked in its associated data, so a cut file fails.
    """
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt, prefix = os.urandom(_SALT), os.urandom(_NONCE_PREFIX)
    params = _FORMAT_2 + bytes((_SCRYPT_LOG2_N, _SCRYPT_R, _SCRYPT_P))
    header = BUNDLE_MAGIC + params + salt + prefix
    aes = AESGCM(_key(passphrase, salt, _SCRYPT_LOG2_N, _SCRYPT_R, _SCRYPT_P))
    out.write(header)
    index, chunk = 0, src.read(_CHUNK)
    while True:
        following = src.read(_CHUNK) if chunk else b""
        final = not following
        sealed = aes.encrypt(prefix + index.to_bytes(4, "big"), chunk, _aad(header, index, final))
        out.write(len(sealed).to_bytes(4, "big") + sealed)
        if final:
            return
        chunk, index = following, index + 1


def _decrypt(src: IO[bytes], out: IO[bytes], passphrase: str) -> None:
    """Decrypt a bundle; the scrypt parameters come from its header, within bounds.

    Parameters out of range are refused (``bad_kdf``) before scrypt runs.
    """
    start = src.tell()
    k = len(BUNDLE_MAGIC) + len(_FORMAT_2)
    head = src.read(k + 3)
    if head[: len(BUNDLE_MAGIC)] != BUNDLE_MAGIC:
        raise BundleError("not_a_bundle")
    format_2 = len(head) == k + 3 and head[len(BUNDLE_MAGIC):k] == _FORMAT_2
    if format_2:
        log2_n, r, p = head[k:]
        # scrypt also needs N < 2^(16·r) (RFC 7914), so log2(N) < 16·r.
        if log2_n not in _KDF_LOG2_N or r not in _KDF_R or p not in _KDF_P or log2_n >= 16 * r:
            raise BundleError("bad_kdf")
        layouts = [(len(head), (log2_n, r, p))]
    else:
        layouts = [(len(BUNDLE_MAGIC), _LEGACY_SCRYPT)]
    for offset, params in layouts:
        src.seek(start)
        out.seek(0)
        out.truncate()
        try:
            _decrypt_frames(src, out, passphrase, offset, params)
            return
        except BundleError as exc:
            if exc.reason != "bad_passphrase":
                raise
    raise BundleError("bad_passphrase")


def _decrypt_frames(src: IO[bytes], out: IO[bytes], passphrase: str, offset: int,
                    params: tuple[int, int, int]) -> None:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    header = src.read(offset + _SALT + _NONCE_PREFIX)
    if len(header) != offset + _SALT + _NONCE_PREFIX:
        raise BundleError("not_a_bundle")
    salt, prefix = header[offset:offset + _SALT], header[offset + _SALT:]
    try:
        key = _key(passphrase, salt, *params)
    except ValueError as exc:  # parameters that scrypt cannot run
        raise BundleError("bad_kdf") from exc
    aes = AESGCM(key)
    index = written = 0
    size = src.read(4)
    while True:
        if len(size) != 4:
            raise BundleError("bad_hash", "The encrypted bundle is cut short.")
        n = int.from_bytes(size, "big")
        if n > _FRAME_MAX:
            raise BundleError("bad_passphrase" if index == 0 else "bad_hash")
        sealed = src.read(n)
        size = src.read(4)
        final = size == b""
        try:
            plain = aes.decrypt(prefix + index.to_bytes(4, "big"), sealed, _aad(header, index, final))
        except InvalidTag:
            raise BundleError("bad_passphrase" if index == 0 else "bad_hash") from None
        written += len(plain)
        if written > MAX_BUNDLE_BYTES + 2 * MAX_MANIFEST_BYTES:
            raise BundleError("too_large", f"The bundle is over MAX_BUNDLE_BYTES ({MAX_BUNDLE_BYTES} bytes).")
        out.write(plain)
        if final:
            return
        index += 1


# --- Import -----------------------------------------------------------------------


class ImportResult(BaseModel):
    machine_id: str
    label: str | None = None
    counts: dict[str, int]
    warnings: list[str] = Field(default_factory=list)
    #: The fingerprint of the key that signed the bundle (S2).
    fingerprint: str
    #: The key-change warning of the trust rule (S4), else None.
    key_warning: str | None = None
    #: A2: .json files of an older bundle that went to a revision; the archive kept its newer copy.
    older_revisions: int = 0


def valid_relpath(rel: str) -> bool:
    """True for a path that a machine folder may hold (a bundle entry or a shared file).

    The path comes from another machine, so it must stay inside the
    folder and match the layout; the copier's own files never travel.
    """
    if not isinstance(rel, str) or "\\" in rel or ":" in rel or rel.startswith("/"):
        return False
    parts = rel.split("/")
    if any(p in ("", ".", "..") or p.startswith(".") for p in parts) or parts[0] not in PARTS:
        return False
    if parts[0] == "antigravity":  # it carries transcript revisions (#170 G6)
        return _valid_antigravity(parts)
    name = parts[-1]
    if not name.endswith((".jsonl", ".json")) or ".rev-" in name:
        return False
    if name.endswith(".jsonl") and not _STEM_RE.fullmatch(name[:-6]):
        return False
    if parts[0] == "claude-code":
        if len(parts) < 4 or parts[1] != "projects":
            return False
        return not name.endswith(".meta.json") or name.startswith("agent-")
    if parts[0] == "cowork":
        return len(parts) >= 3 and parts[1] != "sync" and not name.endswith(".meta.json")
    # codex/<home>/home.json, codex/<home>/threads/<id>.json, codex/<home>/rollouts/<stem>.jsonl
    if not _HOME_DIR_RE.fullmatch(parts[1]):
        return False
    if len(parts) == 3:
        return name == "home.json"
    return len(parts) == 4 and (
        (parts[2] == "threads" and name.endswith(".json") and not name.endswith(".meta.json"))
        or (parts[2] == "rollouts" and name.endswith(".jsonl"))
    )


_AG_TRANSCRIPT_EXT = re.compile(r"jsonl|rev-[1-9][0-9]{0,8}\.jsonl")


def _valid_antigravity(parts: list[str]) -> bool:
    """The copier's layout (``backend.antigravity.copier``), with its id rule (A15)::

        antigravity/<home>/transcripts/<id>.jsonl, <id>.rev-<n>.jsonl
        antigravity/<home>/conversations/<id>.json
        antigravity/<home>/subagents/<id>/<child>.json
        antigravity/<home>/messages/<id>/<msg or read>.json
        antigravity/<home>/raw/<id>.pb

    The copy state (``<id>.meta.json``: it holds the absolute ``source_path``,
    a home path with the user name) and the artifacts stay on this machine
    (UX.md "Machines").
    """
    from backend.antigravity.copier import ID_RE, RAW_DIR, READ_MARKER

    if len(parts) < 4 or not _HOME_DIR_RE.fullmatch(parts[1]):
        return False
    stem, _, ext = parts[-1].partition(".")
    if len(parts) == 4:
        if parts[2] == "transcripts":
            return bool(ID_RE.fullmatch(stem)) and bool(_AG_TRANSCRIPT_EXT.fullmatch(ext))
        return (parts[2], ext) in (("conversations", "json"), (RAW_DIR, "pb")) and bool(ID_RE.fullmatch(stem))
    return (len(parts) == 5 and parts[2] in ("subagents", "messages") and ext == "json"
            and bool(ID_RE.fullmatch(parts[3]))
            and (bool(ID_RE.fullmatch(stem)) or (parts[2] == "messages" and stem == READ_MARKER)))


def _side_dir(machine: Path, rel: PurePosixPath) -> Path:
    """Where the copy metadata and revisions of ``rel`` go (outside the mirrors)."""
    if rel.parts[0] == "claude-code":
        return machine.joinpath("claude-code", "sync", *rel.parts[2:-1])
    if rel.parts[0] == "cowork":
        return machine.joinpath("cowork", "sync", *rel.parts[1:-1])
    if rel.parts[0] == "antigravity":
        # The sender's <id>.meta.json and <id>.rev-<n>.jsonl travel to the mirror, so this
        # archive's own copy state and revisions must not share their names (no reader looks in ".sync").
        return machine.joinpath(*rel.parts[:2], ".sync", *rel.parts[2:-1])
    return machine.joinpath(*rel.parts[:-1])


def _inside(root: Path, path: Path) -> bool:
    return is_inside(root, path)


def _clean_label(value: object) -> str | None:
    try:
        return _sanitize_label(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _read_bundle(zf: zipfile.ZipFile) -> tuple[str, dict[str, Any], list[dict[str, Any]], bytes]:
    """``(machine id, manifest, entries, signed message)`` of a bundle, checked; else ``not_a_bundle``.

    The signed message (S2) comes from the very bytes that were parsed.
    """
    found = [m for n in zf.namelist()
             if (m := re.fullmatch(rf"{MACHINES_DIR}/([0-9a-f-]{{36}})/{MANIFEST_FILE}", n))]
    if len(found) != 1 or not MACHINE_ID_RE.fullmatch(found[0].group(1)):
        raise BundleError("not_a_bundle")
    mid = found[0].group(1)
    names = (found[0].group(0), f"{MACHINES_DIR}/{mid}/{MACHINE_FILE}")
    try:
        for name in names:  # the size from the zip directory, before any read
            if zf.getinfo(name).file_size > MAX_MANIFEST_BYTES:
                raise BundleError("too_large", f"{name.rsplit('/', 1)[-1]} is over MAX_MANIFEST_BYTES "
                                               f"({MAX_MANIFEST_BYTES} bytes).")
        manifest_bytes = _read_member(zf, names[0], MAX_MANIFEST_BYTES, "MAX_MANIFEST_BYTES")
        machine_bytes = _read_member(zf, names[1], MAX_MANIFEST_BYTES, "MAX_MANIFEST_BYTES")
        manifest = json.loads(manifest_bytes)
        machine = json.loads(machine_bytes)
    except (KeyError, ValueError, zipfile.BadZipFile) as exc:
        raise BundleError("not_a_bundle") from exc
    if (not isinstance(manifest, dict) or not isinstance(machine, dict)
            or manifest.get("version") != 1 or manifest.get("machine_id") != mid
            or machine.get("machine_id") != mid or not isinstance(manifest.get("files"), list)
            or _parse_created(manifest.get("created")) is None):
        raise BundleError("not_a_bundle")
    entries, seen = [], set()
    for e in manifest["files"]:
        ok = (isinstance(e, dict) and valid_relpath(e.get("path"))
              and isinstance(e.get("sha256"), str) and _SHA_RE.fullmatch(e["sha256"])
              and all(isinstance(e.get(k), int) and not isinstance(e.get(k), bool) and e[k] >= 0
                      for k in ("bytes", "offset"))
              and (e["offset"] == 0 or e["path"].endswith(".jsonl"))
              and e["path"] not in seen)
        if not ok:
            raise BundleError("not_a_bundle")
        seen.add(e["path"])
        entries.append(e)
    message = _bundle_message(manifest_bytes, machine_bytes)
    return mid, {**manifest, "label": _clean_label(machine.get("label"))}, entries, message


def _check_signature(zf: zipfile.ZipFile, mid: str, message: bytes) -> bytes:
    """S2: the public key that signed the bundle; else ``unsigned`` or ``bad_signature``."""
    name = f"{MACHINES_DIR}/{mid}/{SIGNATURE_FILE}"
    try:
        if zf.getinfo(name).file_size > MAX_MANIFEST_BYTES:
            raise BundleError("unsigned", f"{SIGNATURE_FILE} is over MAX_MANIFEST_BYTES ({MAX_MANIFEST_BYTES} bytes).")
        data = json.loads(_read_member(zf, name, MAX_MANIFEST_BYTES, "MAX_MANIFEST_BYTES"))
    except BundleError as exc:
        if exc.reason == "unsigned":
            raise
        raise BundleError("unsigned", str(exc)) from exc  # over the cap on the read
    except (KeyError, ValueError, zipfile.BadZipFile, OSError, EOFError) as exc:
        raise BundleError("unsigned") from exc
    if (not isinstance(data, dict) or data.get("version") != machine_keys.SIGNATURE_VERSION
            or data.get("algorithm") != machine_keys.ALGORITHM):
        raise BundleError("unsigned")
    public = machine_keys.unb64(data.get("public_key"), machine_keys.PUBLIC_KEY_BYTES)
    signature = machine_keys.unb64(data.get("signature"), machine_keys.SIGNATURE_BYTES)
    if public is None or signature is None or not machine_keys.verify(public, signature, message):
        raise BundleError("bad_signature")
    return public


def _label_for(mid: str, claimed: object) -> str:
    """The label of another machine in a message: the local name, its own label, or "Machine <id8>"."""
    return _local_labels().get(mid) or _clean_label(claimed) or f"Machine {mid[:8]}"


def _too_large(name: str, cap: int, limit: str) -> BundleError:
    return BundleError("too_large", f"{name.rsplit('/', 1)[-1]} is over {limit} ({cap} bytes).")


def _member_chunks(zf: zipfile.ZipFile, name: str, cap: int | None = None, limit: str = "") -> Iterator[bytes]:
    """The bytes of a member. The declared size can lie, so the read counts and stops at ``cap``."""
    seen = 0
    with zf.open(name) as fh:
        while block := fh.read(_CHUNK):
            seen += len(block)
            if cap is not None and seen > cap:
                raise _too_large(name, cap, limit)
            yield block


def _read_member(zf: zipfile.ZipFile, name: str, cap: int, limit: str) -> bytes:
    with zf.open(name) as fh:
        data = fh.read(cap + 1)
    if len(data) > cap:
        raise _too_large(name, cap, limit)
    return data


def _member_cap(path: str) -> tuple[int, str]:
    if path.endswith(".json"):
        return MAX_JSON_BYTES, "MAX_JSON_BYTES"
    if path.endswith(".pb"):
        return MAX_RAW_BYTES, "MAX_RAW_BYTES"
    return _jsonl_cap(), "MAX_DECODED_BYTES"


def _existing(folder: Path) -> Path:
    """``folder``, or its nearest parent that exists."""
    path = Path(os.path.abspath(folder))
    while not fs_path(path).exists() and path.parent != path:
        path = path.parent
    return path


def _free_bytes(folder: Path) -> int:
    """The free space of the volume of ``folder`` (or of its nearest existing parent)."""
    return shutil.disk_usage(fs_path(_existing(folder))).free


def _same_volume(a: Path, b: Path) -> bool:
    """True when ``a`` and ``b`` (or their nearest existing parents) are on one volume."""
    try:
        return os.stat(fs_path(_existing(a))).st_dev == os.stat(fs_path(_existing(b))).st_dev
    except OSError:
        return True  # Unknown: count the temp file, the safe side.


def _check_sizes(zf: zipfile.ZipFile, mid: str, entries: list[dict[str, Any]], data_dir: Path,
                 temp_bytes: int = 0, data_free: int | None = None) -> None:
    """S3: every member and the total within the limits, from the zip directory (no read).

    R130 S4: ``temp_bytes`` is the decrypted temp file when it is on the
    volume of ``data_dir``. It stays there while the files are written, so
    the free space must hold both. ``data_free`` is the free space measured
    before that temp file was written (else it is measured now).
    """
    total = 0
    for e in entries:
        try:
            size = zf.getinfo(f"{MACHINES_DIR}/{mid}/{e['path']}").file_size
        except KeyError as exc:
            raise BundleError("bad_hash") from exc
        cap, name = _member_cap(e["path"])
        if size > cap:
            raise BundleError("too_large", f"{e['path']} is over {name} ({cap} bytes).")
        total += size
    if total > MAX_BUNDLE_BYTES:
        raise BundleError("too_large", f"The bundle holds {total} bytes, over MAX_BUNDLE_BYTES "
                                       f"({MAX_BUNDLE_BYTES} bytes).")
    _check_free(total + temp_bytes, data_dir, free=data_free)


def _drop_big_raw(zf: zipfile.ZipFile, mid: str,
                  entries: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """The entries without each ``.pb`` over MAX_RAW_BYTES, and the paths of those (skipped, not refused)."""
    keep, big = [], []
    for e in entries:
        try:
            size = zf.getinfo(f"{MACHINES_DIR}/{mid}/{e['path']}").file_size
        except KeyError:
            size = 0  # _check_sizes refuses the missing member
        (big if e["path"].endswith(".pb") and max(size, e["bytes"]) > MAX_RAW_BYTES else keep).append(e)
    return keep, big


def _check_free(size: int, folder: Path, what: str = "the data folder", free: int | None = None) -> None:
    """Refuse when ``size`` bytes would leave less than the margin free on the volume of ``folder``.

    ``what`` names the folder in the message, which holds no absolute path.
    ``free`` is a free space measured earlier (else it is measured now).
    """
    free = _free_bytes(folder) if free is None else free
    if size >= free - FREE_SPACE_MARGIN_BYTES:
        raise BundleError("too_large", f"The bundle needs {size} bytes, but {what} has {free} bytes "
                                       f"free, and FREE_SPACE_MARGIN_BYTES ({FREE_SPACE_MARGIN_BYTES}) must stay free.")


def _verify(zf: zipfile.ZipFile, mid: str, entries: list[dict[str, Any]]) -> None:
    total = 0
    for e in entries:
        h, n = hashlib.sha256(), 0
        cap, limit = _member_cap(e["path"])
        try:
            for block in _member_chunks(zf, f"{MACHINES_DIR}/{mid}/{e['path']}", cap, limit):
                h.update(block)
                n += len(block)
                total += len(block)
                if total > MAX_BUNDLE_BYTES:
                    raise BundleError("too_large", f"The bundle is over MAX_BUNDLE_BYTES ({MAX_BUNDLE_BYTES} bytes).")
        except (KeyError, zipfile.BadZipFile, OSError, EOFError) as exc:
            raise BundleError("bad_hash") from exc
        if n != e["bytes"] or h.hexdigest() != e["sha256"]:
            raise BundleError("bad_hash")


def _counts() -> dict[str, int]:
    return {"copied": 0, "appended": 0, "unchanged": 0, "revisions": 0, "skipped": 0}


def _apply(zf: zipfile.ZipFile, bundle: Path, data_dir: Path, mid: str,
           manifest: dict[str, Any], entries: list[dict[str, Any]], fingerprint: str,
           older: bool) -> ImportResult:
    machine = data_dir / MACHINES_DIR / mid
    lock = ArchiveLock(machine / LOCK_FILE_NAME)
    if not lock.acquire(60.0):
        raise TimeoutError("another copy of this machine's folder is running; try again")
    counts, warnings = _counts(), []
    report = SyncReport()
    older_revisions = 0
    try:
        # A2: a bundle older than the newest imported one never rolls a .json copy back.
        for e in entries:
            rel = PurePosixPath(e["path"])
            dest = machine.joinpath(*rel.parts)
            name = f"{MACHINES_DIR}/{mid}/{e['path']}"
            if not _inside(machine, dest.parent if fs_path(dest.parent).exists() else machine):
                counts["skipped"] += 1
                warnings.append(f"skipped {e['path']}: it leaves the machine folder")
                continue
            if rel.suffix in (".json", ".pb"):  # whole files: the newest bytes replace the copy
                data = _read_member(zf, name, *_member_cap(e["path"]))
                try:
                    old = fs_path(dest).read_bytes()
                except OSError:
                    old = None
                if old == data:
                    counts["unchanged"] += 1
                    continue
                if old is not None and older:
                    # The archive keeps its newer copy; the older bytes go to a revision.
                    if _add_revision(dest, _side_dir(machine, rel), data):
                        counts["revisions"] += 1
                        older_revisions += 1
                    else:
                        counts["unchanged"] += 1
                    continue
                # S5: the old copy stays, as a revision.
                kept = _replace_whole(dest, _side_dir(machine, rel), data, old)
                _set_mtime(dest, e.get("mtime_ns"))
                counts["revisions" if kept else "copied"] += 1
            elif e["offset"] == 0 and _is_revision(rel):
                before = report.counts.get("copied", 0)
                _write_once(report, dest, _member_chunks(zf, name, _jsonl_cap(), "MAX_DECODED_BYTES"))
                counts["copied" if report.counts.get("copied", 0) > before else "unchanged"] += 1
            elif e["offset"] == 0:
                before = dict(report.counts)
                sync_stream(report, dest_dir=dest.parent, stem=rel.name[:-6], source_path=bundle,
                            decode=lambda _p, n=name: _member_chunks(zf, n, _jsonl_cap(), "MAX_DECODED_BYTES"),
                            side_dir=_side_dir(machine, rel))
                for k in ("copied", "appended", "unchanged", "revisions"):
                    counts[k] += report.counts[k] - before[k]
                if report.counts["decode_errors"] > before["decode_errors"]:
                    counts["skipped"] += 1
            else:
                _apply_part(zf, name, dest, e, counts, warnings)
        if not older:  # an older bundle does not roll the label or the manifest copy back either
            write_machine_marker(machine, mid, manifest.get("label"))
            atomic_write_bytes(fs_path(machine / MANIFEST_FILE),
                               json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8"))
    finally:
        lock.release()
    if older_revisions:
        warnings.append(f"This bundle is older than one already imported from this machine: "
                        f"{older_revisions} .json or .pb file(s) went to a revision, and the archive kept its newer copy.")
    warnings.extend(report.warnings)
    return ImportResult(machine_id=mid, label=manifest.get("label"), counts=counts, warnings=warnings,
                        fingerprint=fingerprint, older_revisions=older_revisions)


def _add_revision(dest: Path, side: Path, data: bytes) -> bool:
    """Write ``data`` as the next ``<stem>.rev-<n><suffix>`` in ``side`` (a ``.json`` or a ``.pb``);
    False when a revision holds it already."""
    stem, suffix = dest.name[:-len(dest.suffix)], dest.suffix
    fs_path(side).mkdir(parents=True, exist_ok=True)
    taken = []
    for n in os.listdir(fs_path(side)):
        m = re.fullmatch(rf"\.rev-([0-9]+){re.escape(suffix)}", n[len(stem):]) if n.startswith(stem) else None
        if m is None:
            continue
        taken.append(int(m.group(1)))
        with contextlib.suppress(OSError):
            if fs_path(side / n).read_bytes() == data:
                return False
    atomic_write_bytes(fs_path(side / f"{stem}.rev-{max(taken, default=0) + 1}{suffix}"), data)
    return True


def _replace_whole(dest: Path, side: Path, data: bytes, old: bytes | None) -> bool:
    """Write ``data`` to ``dest``; the old bytes first go to a revision (S5, B4). True when one was kept.

    The one helper of the bundle import and the pull: a whole-file copy (a
    ``.json``, or an Antigravity ``.pb``) is never replaced without its old
    bytes in ``<side>/<stem>.rev-<n><suffix>``.
    """
    kept = False
    if old is not None:
        _add_revision(dest, side, old)
        kept = True
    fs_path(dest.parent).mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(fs_path(dest), data)
    return kept


def _set_mtime(dest: Path, mtime_ns: object) -> None:
    """Give a received ``.pb`` the sender's modification time (signed in its entry): the reader
    shows it as the conversation's time when no summary gives one."""
    if isinstance(mtime_ns, int) and not isinstance(mtime_ns, bool) and mtime_ns > 0:
        with contextlib.suppress(OSError, OverflowError, ValueError):
            os.utime(fs_path(dest), ns=(time.time_ns(), mtime_ns))


def _apply_part(zf: zipfile.ZipFile, name: str, dest: Path, e: dict[str, Any],
                counts: dict[str, int], warnings: list[str]) -> None:
    """An incremental part: append it when the copy ends at its offset."""
    try:
        size = fs_path(dest).stat().st_size
    except OSError:
        size = 0
    try:
        if size == e["offset"]:
            fs_path(dest.parent).mkdir(parents=True, exist_ok=True)
            try:
                with open(fs_path(dest), "ab") as out:
                    out.writelines(_member_chunks(zf, name))
                    out.flush()
                    os.fsync(out.fileno())
            except OSError:
                # A half-written part would make every later part miss its offset.
                with contextlib.suppress(OSError):
                    os.truncate(fs_path(dest), size)
                raise
            counts["appended"] += 1
            return
        if size >= e["offset"] + e["bytes"]:
            with open(fs_path(dest), "rb") as fh:
                fh.seek(e["offset"])
                if all(fh.read(len(block)) == block for block in _member_chunks(zf, name)):
                    counts["unchanged"] += 1
                    return
    except OSError as exc:
        # A read-only or locked copy: this file waits, and the other files still import.
        counts["skipped"] += 1
        warnings.append(f"cannot write the archive copy of {e['path']}: {error_text(exc)}")
        return
    counts["skipped"] += 1
    warnings.append(f"missing_base: {e['path']} continues at byte {e['offset']}, "
                    f"but this archive has {size} bytes of it; import the earlier bundle first")


def import_bundle(src: Path, *, passphrase: str | None = None) -> ImportResult:
    """Add the files of a bundle under ``machines/<its id>/``, append-only.

    Every check runs before the first write, so a refused bundle
    (:class:`BundleError`) writes nothing. The last checks are the
    signature (S2) and the trust rule (S4); the trust file records the key.
    """
    src = Path(src)
    data_dir = get_settings().data_dir
    temp_bytes = 0
    data_free: int | None = None
    with tempfile.TemporaryDirectory(prefix="claude-explorer-import-") as tmp:
        try:
            with open(src, "rb") as fh:
                head = fh.read(len(BUNDLE_MAGIC))
                if head == BUNDLE_MAGIC:
                    if not passphrase:
                        raise BundleError("passphrase_required")
                    # R130 S4: the decrypted file goes to the temp folder, so
                    # its volume needs the space. On the volume of the data
                    # folder, the files need room next to that temp file.
                    size = os.fstat(fh.fileno()).st_size
                    _check_free(size, Path(tmp), "the temp folder")
                    one_volume = _same_volume(Path(tmp), data_dir)
                    if one_volume:
                        data_free = _free_bytes(data_dir)
                    fh.seek(0)
                    zpath = Path(tmp) / "bundle.zip"
                    with open(zpath, "wb") as out:
                        _decrypt(fh, out, passphrase)
                    if one_volume:
                        temp_bytes = os.stat(zpath).st_size
                elif passphrase and zipfile.is_zipfile(src):
                    raise BundleError("not_encrypted")
                else:
                    # B5: verify and apply one copy, so that a change of the file
                    # during the import cannot get bytes past the signature.
                    size = os.fstat(fh.fileno()).st_size
                    if size > MAX_BUNDLE_BYTES + 2 * MAX_MANIFEST_BYTES:
                        raise BundleError("too_large", f"The bundle is over MAX_BUNDLE_BYTES ({MAX_BUNDLE_BYTES} bytes).")
                    _check_free(size, Path(tmp), "the temp folder")
                    one_volume = _same_volume(Path(tmp), data_dir)
                    if one_volume:
                        data_free = _free_bytes(data_dir)
                    zpath = Path(tmp) / "bundle.zip"
                    shutil.copyfile(src, zpath)
                    if one_volume:
                        temp_bytes = os.stat(zpath).st_size
        except OSError as exc:
            raise BundleError("not_a_bundle", f"Cannot read the bundle: {error_text(exc)}") from exc
        try:
            zf = zipfile.ZipFile(zpath)
        except (zipfile.BadZipFile, OSError) as exc:
            raise BundleError("not_a_bundle") from exc
        with zf:
            mid, manifest, entries, message = _read_bundle(zf)
            if mid == own_machine_id():
                raise BundleError("own_machine")
            entries, big_raw = _drop_big_raw(zf, mid, entries)
            _check_sizes(zf, mid, entries, data_dir, temp_bytes, data_free)
            _verify(zf, mid, entries)
            public = _check_signature(zf, mid, message)
            label = _label_for(mid, manifest.get("label"))
            created = _parse_created(manifest["created"])
            assert created is not None  # _read_bundle checked it
            # B2, B3: the time rule first, so that an older bundle never changes the recorded key.
            when = machine_keys.time_check(mid, "bundle", public, created)
            if when == "future":
                raise BundleError("bad_time")
            older = when in ("older", "older_key")
            check = (machine_keys.older_key_check if when == "older_key" else machine_keys.check_key)(
                mid, public, label)
            if not check.accepted:
                raise BundleError("key_refused", check.refusal)
            result = _apply(zf, src, data_dir, mid, manifest, entries, check.fingerprint, older)
            result.counts["skipped"] += len(big_raw)
            result.warnings[:0] = [f"skipped {path}: over MAX_RAW_BYTES ({MAX_RAW_BYTES} bytes)" for path in big_raw]
            if when != "older":  # a rollback records nothing; older data of another key advances that key
                machine_keys.record_time(mid, "bundle", public, created)
            result.key_warning = check.warning
            return result


# --- Labels -----------------------------------------------------------------------


class KeyChanged(BaseModel):
    """S4: the other key of a machine: the old one (accepted change) or the refused one."""

    fingerprint: str
    seen: str | None = None


class MachineInfo(BaseModel):
    machine_id: str
    label: str
    is_this_machine: bool
    session_count: int = 0
    #: This machine: its own fingerprint. Another machine: the recorded key (S4), None before signed data.
    fingerprint: str | None = None
    require_key: bool = False
    key_changed: KeyChanged | None = None


def _sanitize_label(label: str | None) -> str | None:
    if label is None:
        return None
    text = label.strip()
    if not text:
        return None
    if len(text) > MAX_LABEL:
        raise ValueError(f"a label has at most {MAX_LABEL} characters")
    if any(unicodedata.category(c).startswith("C") for c in text):
        raise ValueError("a label cannot hold control characters")
    return text


def _labels_path() -> Path:
    return canonical_home_dir() / LABELS_FILE


def _local_labels() -> dict[str, str]:
    labels = _read_meta(_labels_path()) or {}  # {machine_id: label}
    return {k: v for k, v in labels.items() if MACHINE_ID_RE.fullmatch(k) and isinstance(v, str) and v}


# data_dir -> (time, {id: shown label}); every row asks. The store clears it at
# the start of each list and viewer request, so a request never shows an old label.
_label_memo: dict[str, tuple[float, dict[str, str]]] = {}


def _machine_ids(data_dir: Path) -> list[str]:
    try:
        return sorted(n for n in os.listdir(fs_path(data_dir / MACHINES_DIR)) if MACHINE_ID_RE.fullmatch(n))
    except OSError:
        return []


def shown_labels(data_dir: Path) -> dict[str, str]:
    """The shown label of each known machine: the local name, its own label, or "Machine <id8>"."""
    hit = _label_memo.get(str(data_dir))
    if hit is not None and time.monotonic() - hit[0] < 1.0:
        return hit[1]
    own, own_label = read_identity()
    local = _local_labels()
    out = {}
    for mid in {*_machine_ids(data_dir), *([own] if own else []), *local}:
        if mid == own:
            label = own_label
        else:
            label = _clean_label((_read_meta(data_dir / MACHINES_DIR / mid / MACHINE_FILE) or {}).get("label"))
        out[mid] = local.get(mid) if mid != own and local.get(mid) else (label or f"Machine {mid[:8]}")
    _label_memo[str(data_dir)] = (time.monotonic(), out)
    return out


def shown_label(data_dir: Path, mid: str) -> str:
    return shown_labels(data_dir).get(mid) or f"Machine {mid[:8]}"


def clear_label_memo() -> None:
    _label_memo.clear()


class WriteBlocked(Exception):
    """A write that the cloud-sync gate (D13) refuses; the message names the folder."""


def set_machine_label(label: str | None) -> MachineInfo:
    """Set this machine's own label (the identity file and ``machines/<own id>/machine.json``).

    While the cloud-sync gate of the data folder is closed, the identity file
    still changes, but ``machine.json`` in the data folder does not, and
    :class:`WriteBlocked` tells the caller (HTTP 409).
    """
    from backend.write_gate import cloud_sync_block, cloud_sync_message

    clean = _sanitize_label(label)
    mid = own_machine_id(create=True)
    if mid is None:
        raise OSError("cannot write the machine identity file")
    ident = canonical_home_dir() / MACHINE_FILE
    body = {**(_read_meta(ident) or {}), "version": 1, "machine_id": mid, "label": clean}
    atomic_write_bytes(ident, json.dumps(body, indent=2, ensure_ascii=False).encode("utf-8"))
    clear_label_memo()
    # D13: the identity file is outside the data folder; only the marker is gated.
    settings = get_settings()
    block = cloud_sync_block(settings)
    if block is not None:
        raise WriteBlocked(cloud_sync_message(block))
    write_machine_marker(settings.data_dir / MACHINES_DIR / mid, mid, clean)
    clear_label_memo()
    return _info_of(mid)


def set_local_label(machine_id: str, label: str | None) -> MachineInfo:
    """A local name for another machine; it never leaves this machine."""
    if not MACHINE_ID_RE.fullmatch(machine_id or ""):
        raise ValueError("not a machine id")
    if machine_id == own_machine_id():
        raise ValueError("use the own label for this machine")
    clean = _sanitize_label(label)
    labels = _local_labels()
    if clean is None:
        labels.pop(machine_id, None)
    else:
        labels[machine_id] = clean
    path = _labels_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(path, json.dumps(labels, indent=2, ensure_ascii=False).encode("utf-8"))
    clear_label_memo()
    return _info_of(machine_id)


def _session_counts() -> dict[str | None, int]:
    from backend.store import ConversationStore

    counts: dict[str | None, int] = {}
    for row in ConversationStore().list_conversations(show_archived=True):
        counts[row.machine_id] = counts.get(row.machine_id, 0) + 1
    return counts


def _info_of(mid: str, counts: dict[str | None, int] | None = None,
             trust: dict[str, dict[str, Any]] | None = None, own_fp: str | None = None) -> MachineInfo:
    data_dir = get_settings().data_dir
    is_own = mid == own_machine_id()
    if is_own:
        keys = {"fingerprint": own_fp or machine_keys.own_fingerprint(create=False)}
    else:
        keys = machine_keys.trust_view((machine_keys.load_trust() if trust is None else trust).get(mid))
    return MachineInfo(machine_id=mid, label=shown_label(data_dir, mid), is_this_machine=is_own,
                       session_count=(counts or {}).get(mid, 0), **keys)


def list_machines() -> list[MachineInfo]:
    """This machine first, then the others by label, then by id.

    The first call makes this machine's id and signing key (S1).
    """
    data_dir = get_settings().data_dir
    own = own_machine_id(create=True)
    own_fp = machine_keys.own_fingerprint(create=True) if own else None
    ids = [m for m in _machine_ids(data_dir) if m != own]
    counts = _session_counts()
    trust = machine_keys.load_trust()
    others = sorted((_info_of(m, counts, trust) for m in ids), key=lambda i: (_fold(i.label), i.machine_id))
    return [*([_info_of(own, counts, trust, own_fp)] if own else []), *others]


def set_machine_trust(machine_id: str, *, require: bool, fingerprint: str) -> MachineInfo:
    """Pairing (S4): save "Require this key" for another machine, for the fingerprint the user saw.

    ``ValueError`` for a bad id, this machine's own id, or a bad
    fingerprint (HTTP 422); :class:`machine_keys.TrustConflict` when the
    fingerprint is not a key that pairing would accept (HTTP 409).
    """
    if not MACHINE_ID_RE.fullmatch(machine_id or ""):
        raise ValueError("not a machine id")
    if machine_id == own_machine_id():
        raise ValueError("this machine needs no pairing with itself")
    machine_keys.set_trust(machine_id, require=require, shown_fingerprint=fingerprint)
    return _info_of(machine_id)


# --- The shared sync folder ---------------------------------------------------------


def _deadline(reason: SyncReason) -> float | None:
    budget = _PASS_BUDGET_S.get(reason)
    return time.monotonic() + budget if budget is not None else None


def _is_revision(rel: PurePosixPath) -> bool:
    """An Antigravity ``transcripts/<id>.rev-<n>.jsonl`` (valid_relpath checked its form)."""
    return rel.parts[0] == "antigravity" and ".rev-" in rel.name


def _write_once(report: SyncReport, dest: Path, chunks: Iterator[bytes], *, same_size: int | None = None) -> None:
    """Copy a file that never changes (a revision): ``sync_stream`` refuses a stem with a dot.

    An existing copy stays; with ``same_size``, only when it has that size
    (the push rewrites its own damaged copy). The bytes go to a temp file
    first, so a failed copy leaves no partial file.
    """
    try:
        if fs_path(dest).exists() and (same_size is None or fs_path(dest).stat().st_size == same_size):
            return
        fs_path(dest.parent).mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{dest.name}.tmp")
        try:
            with open(fs_path(tmp), "wb") as out:
                out.writelines(chunks)
                out.flush()
                os.fsync(out.fileno())
            os.replace(fs_path(tmp), fs_path(dest))
        finally:
            with contextlib.suppress(OSError):
                os.unlink(fs_path(tmp))
    except (OSError, ValueError) as exc:
        report.warn(f"cannot write the archive copy of {dest.name}: {error_text(exc)}")
        return
    report.wrote_any = True
    report.counts["copied"] = report.counts.get("copied", 0) + 1


def _copy_file(report: SyncReport, machine: Path, rel: PurePosixPath, src: Path, side: Path) -> None:
    dest = machine.joinpath(*rel.parts)
    if _is_revision(rel):
        with contextlib.suppress(OSError):
            _write_once(report, dest, _plain(src), same_size=os.stat(fs_path(src)).st_size)
    elif rel.suffix == ".jsonl":
        try:
            sync_stream(report, dest_dir=dest.parent, stem=rel.name[:-6], source_path=src,
                        decode=_plain, side_dir=side)
        except ValueError as exc:
            report.warn(f"shared folder: skipped {rel}: {error_text(exc)}")
    else:
        sync_small_file(report, source_path=src, dest_path=dest)


def _plain(path: Path) -> Iterator[bytes]:
    with open(fs_path(path), "rb") as fh:
        while block := fh.read(_CHUNK):
            yield block


def _push_refusal(target: Path, real_target: str, rel: PurePosixPath) -> tuple[Path, str] | None:
    """R130 S2: why the push must not write ``rel`` under ``target``, else None.

    The rule of the pull (:func:`_shared_files`): no part from ``target``
    down to the file itself, where it exists, is a symbolic link, and the
    real folder of the file is inside the real ``target``. The copy helpers
    make the missing folders, the temp file, and the rename in that folder,
    so this one check covers each of them, and ``mkdir`` never runs through
    a link. Returns the refused path and the reason.
    """
    path = target
    for part in rel.parts:
        path = path / part
        if fs_path(path).is_symlink():
            return path, "is a symbolic link"
    if not _inside(Path(real_target), path.parent):
        return path.parent, "is outside the folder of this machine"
    return None


def _push(settings: Settings, own: str, report: SyncReport, lock_timeout_s: float, deadline: float | None) -> None:
    """Write this machine's allowed files to ``<shared>/machines/<own>/``."""
    shared = settings.shared_archive_dir
    target = shared / MACHINES_DIR / own
    for link in (shared / MACHINES_DIR, target, target / LOCK_FILE_NAME):
        if fs_path(link).is_symlink():
            report.warn(f"shared folder: not written: {link} is a symbolic link")
            return
    lock = ArchiveLock(target / LOCK_FILE_NAME)
    if not lock.acquire(lock_timeout_s):
        report.skipped_reason = "busy" if lock_timeout_s <= 0 else "timeout"
        return
    try:
        label = read_identity()[1]
        write_machine_marker(target, own, label)
        state = settings.data_dir / MACHINES_DIR / own / PUSH_STATE_DIR
        real_target = real_path(target)
        warned: set[Path] = set()
        # B1: the files of this pass -> (their local source, True when this push wrote them).
        handled: dict[str, tuple[Path, bool]] = {}
        for bpath, src, _session in _allowed_files(load_export_rules()):
            if deadline is not None and time.monotonic() >= deadline:
                break  # the signed list still covers what the folder holds now
            rel = PurePosixPath(bpath)
            refusal = _push_refusal(target, real_target, rel)
            if refusal is not None:
                # One warning per refused path; the other files still go.
                path, why = refusal
                if path not in warned:
                    warned.add(path)
                    report.warn(f"shared folder: not written: {path.relative_to(shared).as_posix()} {why}")
                continue
            dest = target.joinpath(*rel.parts)
            before = _stat_key(dest)
            _copy_file(report, target, rel, src, state.joinpath(*rel.parts[:-1]))
            after = _stat_key(dest)
            handled[bpath] = (src, after is not None and after != before)
        _write_signed_manifest(own, label, shared, target, real_target, state, handled, report)
    finally:
        lock.release()


def _stat_key(path: Path) -> tuple[int, int, int, int] | None:
    """What changes when a file is written: size, mtime, inode, ctime (lstat; None when missing)."""
    try:
        st = os.lstat(fs_path(path))
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns, st.st_ino, st.st_ctime_ns


def _regular_stat(path: Path) -> tuple[int, int] | None:
    """``(size, mtime_ns)`` of a regular file that is not a symbolic link, else None."""
    try:
        st = os.lstat(fs_path(path))
    except OSError:
        return None
    return (st.st_size, st.st_mtime_ns) if stat.S_ISREG(st.st_mode) else None


def _sha256_file(path: Path) -> str:
    """The SHA-256 of a file, read in chunks. S3 hashes a file only when its size or mtime changed."""
    h = hashlib.sha256()
    with open(fs_path(path), "rb") as fh:
        while block := fh.read(_CHUNK):
            h.update(block)
    return h.hexdigest()


def _shared_message(manifest: bytes) -> bytes:
    """What the signature of a signed list signs (S3, A1)."""
    return _SHARED_SIG_PREFIX + hashlib.sha256(manifest).digest()


def _parse_created(value: object) -> datetime | None:
    """A ``created`` time (ISO 8601 with a zone) of signed data, else None (A2)."""
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def _created_after(last: object) -> str:
    """Now, in UTC, but always after ``last`` (A2: a clock set back must not make new data look old)."""
    now = datetime.now(UTC)
    before = _parse_created(last)
    # A time more than MAX_AHEAD ahead came from a wrong clock; following it would make
    # every receiver refuse this machine's data (B2), so the clock wins then.
    if before is not None and now <= before < now + machine_keys.MAX_AHEAD:
        now = before + timedelta(microseconds=1)
    return now.astimezone(UTC).isoformat()


def _read_state(path: Path) -> dict[str, Any]:
    data = _read_meta(path)
    return data if data and data.get("version") == 1 else {"version": 1}


def _write_state(path: Path, data: dict[str, Any]) -> None:
    fs_path(path.parent).mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(fs_path(path), json.dumps(data, ensure_ascii=False).encode("utf-8"))


def _sha256_prefix(path: Path, length: int) -> str | None:
    """The SHA-256 of the first ``length`` bytes of a file; None when it is shorter."""
    h, left = hashlib.sha256(), length
    with open(fs_path(path), "rb") as fh:
        while left > 0:
            block = fh.read(min(left, _CHUNK))
            if not block:
                return None
            h.update(block)
            left -= len(block)
    return h.hexdigest()


def _copied_length(rel: PurePosixPath, src: Path, side: Path, size: int) -> int:
    """B1: how many bytes of ``src`` the push copies: the whole ``.json`` file, or the
    complete lines of a ``.jsonl`` file (the length that ``sync_stream`` recorded)."""
    if rel.suffix != ".jsonl":
        return size
    meta = _read_meta(side / f"{rel.name[:-6]}.meta.json") or {}
    copied = meta.get("copied_bytes")
    if meta.get("source_path") == str(src) and isinstance(copied, int) and not isinstance(copied, bool):
        return copied
    return _complete_length(src, size)


def _source_entry(rel: PurePosixPath, src: Path, side: Path, wrote: bool,
                  old: dict[str, Any] | None) -> dict[str, Any] | None:
    """B1: the signed record of one file, from this machine's own source; None for nothing to sign.

    The hash is ``sha256(source[:length])``, read from the local source and
    never from the shared folder. The cache entry counts only while the
    source has the same stat, and never for a file that this push wrote.
    """
    try:
        st = os.stat(fs_path(src))
        length = _copied_length(rel, src, side, st.st_size)
    except OSError:
        return None
    if length <= 0:
        return None
    key = [st.st_size, st.st_mtime_ns, st.st_ino, st.st_ctime_ns]
    if (not wrote and old and old.get("source") == str(src) and old.get("length") == length
            and old.get("src") == key and isinstance(old.get("sha256"), str)):
        return old
    try:
        sha = _sha256_prefix(src, length)
    except OSError:
        return None
    if sha is None:
        return None
    return {"source": str(src), "length": length, "src": key, "sha256": sha}


def _shared_matches(dest: Path, entry: dict[str, Any]) -> bool:
    """B1: True when the shared copy holds exactly the signed bytes. The check of a copy
    whose stat (with inode and ctime) is unchanged since it last matched is not read again."""
    key = _stat_key(dest)
    if key is None or not _regular_stat(dest) or key[0] != entry["length"]:
        return False
    if entry.get("shared") == list(key):
        return True
    try:
        if _sha256_prefix(dest, entry["length"]) != entry["sha256"]:
            return False
    except OSError:
        return False
    entry["shared"] = list(key)
    return True


def _signed_files(target: Path, real_target: str, state: Path, handled: dict[str, tuple[Path, bool]],
                  old_files: dict[str, Any], report: SyncReport) -> dict[str, dict[str, Any]]:
    """B1: the records of the files that the new signed list holds.

    A file of this pass gets its record from its source. A file of an
    earlier pass keeps its record only while its source still gives the
    same bytes, or (its source gone) while its shared copy is unchanged.
    A file whose shared copy differs is left out, with one warning, and
    its copy metadata goes, so that the next push writes it again.
    """
    files: dict[str, dict[str, Any]] = {}
    for rel_text in sorted({*handled, *old_files}):
        if not valid_relpath(rel_text):
            continue
        rel = PurePosixPath(rel_text)
        if rel_text not in handled and _push_refusal(target, real_target, rel):
            continue
        dest = target.joinpath(*rel.parts)
        old = old_files.get(rel_text)
        old = dict(old) if isinstance(old, dict) else None
        side = state.joinpath(*rel.parts[:-1])
        if rel_text in handled:
            src, wrote = handled[rel_text]
        else:
            src, wrote = Path(old["source"]) if old and isinstance(old.get("source"), str) else None, False
        entry = _source_entry(rel, src, side, wrote, old) if src is not None else None
        if (entry is None and rel_text not in handled and old and isinstance(old.get("shared"), list)
                and isinstance(old.get("length"), int) and isinstance(old.get("sha256"), str)):
            entry = old  # the source is gone: the record stays while the shared copy is unchanged
        if entry is None:
            continue
        entry = dict(entry)
        if not _shared_matches(dest, entry):
            if _stat_key(dest) is not None:
                report.warn(f"shared folder: {rel_text} in the shared folder does not hold the bytes that this "
                            f"machine wrote; it is left out of the signed list, and the next push writes it again")
                if rel.suffix == ".jsonl":
                    with contextlib.suppress(OSError):
                        os.unlink(fs_path(side / f"{rel.name[:-6]}.meta.json"))
            continue
        files[rel_text] = entry
    return files


def _write_signed_manifest(own: str, label: str | None, shared: Path, target: Path, real_target: str,
                           state: Path, handled: dict[str, tuple[Path, bool]], report: SyncReport) -> None:
    """S3, A1, B1: write the one signed file ``signed-manifest.json`` for the files of the own folder.

    Each hash comes from this machine's own source (:func:`_signed_files`),
    cached in ``signed-hashes.json`` in the push state folder while the
    source is unchanged. An unchanged list is not written again. The file
    holds the exact list bytes (base64) and their signature, as compact
    JSON (B6), and the list's ``created`` always grows (A2).
    """
    cache_path = state / PUSH_HASHES_FILE
    cache = _read_state(cache_path)
    old_files = cache.get("files") if isinstance(cache.get("files"), dict) else {}
    files = _signed_files(target, real_target, state, handled, old_files, report)
    listed = [{"path": rel, "bytes": e["length"], "sha256": e["sha256"],
               **({"mtime_ns": e["src"][1]} if rel.endswith(".pb") and isinstance(e.get("src"), list) else {})}
              for rel, e in sorted(files.items())]
    try:
        public = machine_keys.signing_key(create=True)[1]  # type: ignore[index]
    except OSError as exc:
        report.warn(f"shared folder: no signed list written: cannot make this machine's signing key: "
                    f"{error_text(exc)}")
        return
    last = cache.get("manifest") if isinstance(cache.get("manifest"), dict) else {}
    st = _regular_stat(target / SHARED_MANIFEST)
    same = (last.get("files") == listed and last.get("public_key") == machine_keys.b64(public)
            and last.get("label") == label and st is not None and last.get("stat") == list(st))
    if not same:
        refusal = _push_refusal(target, real_target, PurePosixPath(SHARED_MANIFEST))
        if refusal is not None:
            report.warn(f"shared folder: no signed list written: "
                        f"{refusal[0].relative_to(shared).as_posix()} {refusal[1]}")
            _write_state(cache_path, {**cache, "files": files})
            return
        created = _created_after(last.get("created"))
        body = json.dumps({
            "version": 1, "machine_id": own, "label": label, "public_key": machine_keys.b64(public),
            "created": created, "files": listed,
        }, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        signature = machine_keys.sign(_shared_message(body))[1]
        signed = json.dumps({
            "version": SHARED_MANIFEST_VERSION, "algorithm": machine_keys.ALGORITHM,
            "public_key": machine_keys.b64(public), "manifest": machine_keys.b64(body),
            "signature": machine_keys.b64(signature),
        }, separators=(",", ":")).encode("ascii")
        if len(signed) > MAX_SIGNED_LIST_BYTES:
            # B6: a list that the receivers would refuse is not written; the old one stays.
            report.warn(f"shared folder: no new signed list written: it would be {len(signed)} bytes, over "
                        f"MAX_SIGNED_LIST_BYTES ({MAX_SIGNED_LIST_BYTES} bytes); the old list stays")
            _write_state(cache_path, {**cache, "files": files})
            return
        atomic_write_bytes(fs_path(target / SHARED_MANIFEST), signed)
        st = _regular_stat(target / SHARED_MANIFEST)
        last = {"files": listed, "public_key": machine_keys.b64(public), "label": label,
                "created": created, "stat": list(st) if st else None}
    if not same or files != old_files:
        _write_state(cache_path, {"version": 1, "files": files, "manifest": last})


def _over_limit(path: Path, rel: str) -> str | None:
    """The name of the S3 limit that a shared file is over, else None (a stat, no read)."""
    try:
        size = fs_path(path).stat().st_size
    except OSError:
        return None
    cap, name = _member_cap(rel)
    return name if size > cap else None


def _shared_files(folder: Path, real_shared: str, report: SyncReport) -> Iterator[tuple[PurePosixPath, Path]]:
    """The files of one machine folder that a pull may copy.

    S4: no symbolic link at any level, and every file resolves inside the
    shared folder. S3: a file over a size limit is skipped. Each refused
    item gives one warning line, and the walk goes on.
    """
    for part in PARTS:
        top = folder / part
        if fs_path(top).is_symlink():
            report.warn(f"shared folder: skipped {top}: a symbolic link")
            continue
        for dirpath, dirnames, filenames in long_paths.walk(top, followlinks=False):
            keep = []
            for d in sorted(dirnames):
                if d.startswith("."):
                    continue
                if fs_path(Path(dirpath) / d).is_symlink():
                    report.warn(f"shared folder: skipped {Path(dirpath) / d}: a symbolic link")
                    continue
                keep.append(d)
            dirnames[:] = keep
            for name in sorted(filenames):
                path = Path(dirpath) / name
                rel = path.relative_to(folder).as_posix()
                if not valid_relpath(rel):
                    continue
                if fs_path(path).is_symlink() or not _inside(Path(real_shared), path):
                    report.warn(f"shared folder: skipped {path}: a symbolic link, or outside the shared folder")
                    continue
                limit = _over_limit(path, rel)
                if limit is not None:
                    report.warn(f"shared folder: skipped {path}: over {limit}")
                    continue
                yield PurePosixPath(rel), path


def _pull(settings: Settings, own: str | None, report: SyncReport, lock_timeout_s: float,
          deadline: float | None) -> None:
    """Copy every other machine's folder of the shared folder into ``data_dir``, append-only."""
    root = settings.shared_archive_dir / MACHINES_DIR
    if fs_path(root).is_symlink():
        report.warn(f"shared folder: not read: {root} is a symbolic link")
        return
    real_shared = real_path(settings.shared_archive_dir)
    for mid in _machine_ids(settings.shared_archive_dir):
        folder = root / mid
        if mid == own:
            continue
        if fs_path(folder).is_symlink():
            report.warn(f"shared folder: skipped {folder}: a symbolic link")
            continue
        if not fs_path(folder).is_dir():
            continue
        machine = settings.data_dir / MACHINES_DIR / mid
        lock = ArchiveLock(machine / LOCK_FILE_NAME)
        if not lock.acquire(lock_timeout_s):
            report.warn(f"shared folder: machine {mid[:8]} is busy; the next pass copies it")
            continue
        try:
            # S3: nothing from a folder without a valid signed list, and S4: the trust rule.
            signed = _read_signed_manifest(folder, mid, real_shared)
            if isinstance(signed, str):
                report.warn(f"shared folder: skipped {shown_label(settings.data_dir, mid)}: {signed}; "
                            f"nothing is copied from it")
                continue
            listed, public, claimed, created = signed
            if claimed is _NO_LABEL:  # a list without a label: the marker gives it, as before
                claimed = _shared_marker_label(folder, mid, report)
            label = _label_for(mid, claimed)
            # A2, B2: an older signed list than the last one accepted is a rollback (the same one
            # is not), and a time over 24 hours ahead is refused. Checked before the trust rule,
            # so that old data cannot flip the recorded key back.
            when = machine_keys.time_check(mid, "shared", public, created)
            if when == "older":  # the same key: a rollback
                report.warn(f"shared folder: The shared folder holds older data from {label} than this "
                            f"archive already has. Explorer skipped it.")
                continue
            if when == "future":
                report.warn(f"shared folder: The shared folder holds data from {label} with a time more than "
                            f"24 hours after this machine's clock. Explorer skipped it.")
                continue
            # Clarification 2: older data of another key is not skipped; it never changes the key.
            older = when == "older_key"
            check = (machine_keys.older_key_check if older else machine_keys.check_key)(mid, public, label)
            if not check.accepted:
                report.warn(f"shared folder: {check.refusal} Nothing is copied from it.")
                continue
            machine_keys.record_time(mid, "shared", public, created)
            if check.warning:
                report.warn(f"shared folder: {check.warning}")
            if claimed is not _NO_MARKER and not older:
                write_machine_marker(machine, mid, _clean_label(claimed))
            _pull_files(mid, label, folder, machine, real_shared, listed, report, deadline, older)
        finally:
            lock.release()


#: A signed list without a "label" key, and a folder whose marker gives no label.
_NO_LABEL = object()
_NO_MARKER = object()


def _shared_marker_label(folder: Path, mid: str, report: SyncReport) -> object:
    """The label of the marker ``machine.json`` of a machine folder, else ``_NO_MARKER``."""
    marker_path = folder / MACHINE_FILE
    marker_fs = fs_path(marker_path)
    if marker_fs.is_symlink():
        report.warn(f"shared folder: skipped {marker_path}: a symbolic link")
        return _NO_MARKER
    try:
        ok = marker_fs.is_file() and marker_fs.stat().st_size <= MAX_MANIFEST_BYTES
    except OSError:
        ok = False
    marker = (_read_meta(marker_path) or {}) if ok else {}
    return marker.get("label") if marker.get("machine_id") == mid else _NO_MARKER


def _read_capped(path: Path, cap: int) -> bytes | None:
    """At most ``cap`` bytes of a file; None when it holds more."""
    with open(fs_path(path), "rb") as fh:
        data = fh.read(cap + 1)
    return data if len(data) <= cap else None


def _read_signed_manifest(
    folder: Path, mid: str, real_shared: str,
) -> tuple[dict[str, dict[str, Any]], bytes, object, datetime] | str:
    """S3, A1: ``(files by path, public key, label, created)`` of a folder's signed list, else why not.

    The one file must be a regular file inside the shared folder (no
    symbolic link) of at most MAX_SIGNED_LIST_BYTES (B6); its signature must verify
    over the list bytes it holds, and the list must name the folder's
    machine and carry a ``created`` time. A ``.sig`` file is ignored.
    """
    path = folder / SHARED_MANIFEST
    if fs_path(path).is_symlink():
        return f"{path.name} is a symbolic link"
    if not fs_path(path).exists():
        return f"no signed list ({SHARED_MANIFEST})"
    if not fs_path(path).is_file() or not _inside(Path(real_shared), path):
        return f"{path.name} is not a file inside the shared folder"
    try:
        raw = _read_capped(path, MAX_SIGNED_LIST_BYTES)
    except OSError as exc:
        return f"cannot read its signed list: {error_text(exc)}"
    if raw is None:
        return f"{SHARED_MANIFEST} is over MAX_SIGNED_LIST_BYTES ({MAX_SIGNED_LIST_BYTES} bytes)"
    try:
        outer = json.loads(raw)
    except ValueError:
        outer = None
    bad = "its signed list has no valid signature"
    if (not isinstance(outer, dict) or outer.get("version") != SHARED_MANIFEST_VERSION
            or outer.get("algorithm") != machine_keys.ALGORITHM):
        return bad
    public = machine_keys.unb64(outer.get("public_key"), machine_keys.PUBLIC_KEY_BYTES)
    signature = machine_keys.unb64(outer.get("signature"), machine_keys.SIGNATURE_BYTES)
    body = machine_keys.unb64_max(outer.get("manifest"), MAX_SIGNED_LIST_BYTES)
    if public is None or signature is None or body is None \
            or not machine_keys.verify(public, signature, _shared_message(body)):
        return bad
    try:
        manifest = json.loads(body)
    except ValueError:
        return "its signed list is not valid"
    if not isinstance(manifest, dict) or manifest.get("version") != 1 \
            or manifest.get("public_key") != outer.get("public_key"):
        return "its signed list is not valid"
    if manifest.get("machine_id") != mid:
        return "its signed list names another machine"
    created = _parse_created(manifest.get("created"))
    if created is None:
        return "its signed list has no valid created time"
    files: dict[str, dict[str, Any]] = {}
    for e in manifest.get("files") if isinstance(manifest.get("files"), list) else [None]:
        ok = (isinstance(e, dict) and valid_relpath(e.get("path")) and e["path"] not in files
              and isinstance(e.get("bytes"), int) and not isinstance(e.get("bytes"), bool) and e["bytes"] >= 0
              and isinstance(e.get("sha256"), str) and _SHA_RE.fullmatch(e["sha256"]))
        if not ok:
            return "its signed list is not valid"
        files[e["path"]] = e
    return files, public, manifest.get("label", _NO_LABEL), created


def _pull_state_path(mid: str) -> Path:
    # This machine's own state: never in data_dir or the shared folder.
    return canonical_home_dir() / PULL_STATE_DIR / f"{mid}.json"


def _pull_files(mid: str, label: str, folder: Path, machine: Path, real_shared: str,
                listed: dict[str, dict[str, Any]], report: SyncReport, deadline: float | None,
                older: bool = False) -> None:
    """S3: copy the files of a verified folder that equal their entry in the signed list.

    A file is hashed only when its size or mtime changed since the last
    check (``~/.claude-explorer/shared-pull/<id>.json``). A file that
    differs waits; the second pass in a row that it still differs gives
    one warning. A file that the list does not hold is never copied.
    With ``older`` (older data of another key), a ``.json`` file that differs
    goes to a revision, and the archive keeps its copy.
    """
    state_path = _pull_state_path(mid)
    state = _read_state(state_path)
    if state.get("shared") != real_shared:
        state = {"version": 1, "shared": real_shared}
    known = state.get("files") if isinstance(state.get("files"), dict) else {}
    pending = state.get("pending") if isinstance(state.get("pending"), dict) else {}
    seen: dict[str, dict[str, Any]] = {}
    complete = False
    try:
        for rel, path in _shared_files(folder, real_shared, report):
            if deadline is not None and time.monotonic() >= deadline:
                return
            entry = listed.get(rel.as_posix())
            if entry is None:
                continue
            key = rel.as_posix()
            if _matches(path, entry, known, seen, key):
                pending.pop(key, None)
                _copy_verified(report, machine, rel, path, entry, older)
                continue
            last = pending.get(key) if isinstance(pending.get(key), dict) else {}
            passes = last.get("passes", 0) + 1 if last.get("sha256") == entry["sha256"] else 1
            pending[key] = {"sha256": entry["sha256"], "passes": passes}
            if passes == 2:
                report.warn(f"shared folder: {label}: {key} still differs from its signed list; "
                            f"it is copied when it matches")
        complete = True
    finally:
        files = seen if complete else {**known, **seen}
        pending = {k: v for k, v in pending.items() if k in listed}
        if files != known or pending != state.get("pending", {}):
            try:
                _write_state(state_path, {**state, "files": files, "pending": pending})
            except OSError as exc:
                report.warn(f"shared folder: cannot write {state_path}: {error_text(exc)}")


def _matches(path: Path, entry: dict[str, Any], known: dict[str, Any], seen: dict[str, Any], key: str) -> bool:
    """True when a shared file has the size and SHA-256 of its entry; a hash only after a change."""
    st = _regular_stat(path)
    if st is None or st[0] != entry["bytes"]:
        return False
    old = known.get(key)
    if isinstance(old, dict) and old.get("size") == st[0] and old.get("mtime_ns") == st[1]:
        seen[key] = old
    else:
        try:
            seen[key] = {"size": st[0], "mtime_ns": st[1], "sha256": _sha256_file(path)}
        except OSError:
            return False
    return seen[key].get("sha256") == entry["sha256"]


class _ChangedSinceCheck(ValueError):
    """A shared file whose bytes changed between the check and the copy."""


def _verified_chunks(path: Path, entry: dict[str, Any]) -> Iterator[bytes]:
    """The bytes of a shared file; at the end, a file that no longer matches its entry raises.

    ``sync_stream`` writes nothing until the decode is complete, so the
    archive gets only the bytes that the signed list holds.
    """
    h, n = hashlib.sha256(), 0
    for block in _plain(path):
        n += len(block)
        if n > entry["bytes"]:
            raise _ChangedSinceCheck("it changed after the check against its signed list")
        h.update(block)
        yield block
    if n != entry["bytes"] or h.hexdigest() != entry["sha256"]:
        raise _ChangedSinceCheck("it changed after the check against its signed list")


def _copy_verified(report: SyncReport, machine: Path, rel: PurePosixPath, src: Path, entry: dict[str, Any],
                   older: bool = False) -> None:
    """:func:`_copy_file` for a pull: only the bytes that equal the signed entry go in."""
    dest = machine.joinpath(*rel.parts)
    if _is_revision(rel):
        _write_once(report, dest, _verified_chunks(src, entry))
        return
    if rel.suffix == ".jsonl":
        try:
            sync_stream(report, dest_dir=dest.parent, stem=rel.name[:-6], source_path=src,
                        decode=lambda p: _verified_chunks(p, entry), side_dir=_side_dir(machine, rel))
        except ValueError as exc:
            report.warn(f"shared folder: skipped {rel}: {error_text(exc)}")
        return
    # A small JSON file or a .pb: the newest bytes replace the copy (as sync_small_file).
    try:
        data = _read_capped(src, _member_cap(rel.name)[0])
    except OSError:
        return
    if not data:
        return
    try:
        old: bytes | None = fs_path(dest).read_bytes()
    except OSError:
        old = None
    if old == data:
        return
    if len(data) != entry["bytes"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
        return  # changed after the check; the next pass checks it again
    try:
        if older and old is not None:
            # Older data never replaces the archive's copy; its bytes go to a revision.
            if _add_revision(dest, _side_dir(machine, rel), data):
                report.wrote_any = True
            return
        _replace_whole(dest, _side_dir(machine, rel), data, old)  # B4: the old bytes go to a revision
        _set_mtime(dest, entry.get("mtime_ns"))
    except OSError as exc:
        report.warn(f"cannot write the archive copy of {src.name}: {error_text(exc)}")
        return
    report.wrote_any = True


def sync_shared_folder(settings: Settings, reason: SyncReason, lock_timeout_s: float) -> SyncReport | None:
    """One pass over the shared folder: push (mode "export" only), then pull (every mode).

    ``None`` without a shared folder, and for MCP (it does not copy). The
    push waits for the D13 consent of the shared folder; the pull writes only
    ``data_dir``, which the caller's gates already checked.
    """
    if reason == "mcp":
        return None
    # A corrupt config can hide the shared folder, so this check comes first.
    if settings.config_corrupt_reason:
        return SyncReport(skipped_reason="corrupt_config")
    shared = settings.shared_archive_dir
    if shared is None:
        return None
    from backend.write_gate import cloud_sync_message, shared_archive_block

    report = SyncReport()
    deadline = _deadline(reason)
    mode = load_export_rules().mode
    own = own_machine_id(create=mode == "export")
    if mode == "export" and own:
        block = shared_archive_block(settings)
        if block is not None:
            report.skipped_reason = "cloud_sync_gate"
            report.warn(f"shared folder: {cloud_sync_message(block)}")
        else:
            try:
                _push(settings, own, report, lock_timeout_s, deadline)
            except OSError as exc:
                report.warn(f"shared folder: cannot write {shared}: {error_text(exc)}")
    if fs_path(shared).is_dir():
        try:
            _pull(settings, own, report, lock_timeout_s, deadline)
        except OSError as exc:
            report.warn(f"shared folder: cannot read {shared}: {error_text(exc)}")
    return report


def remove_own_shared_folder(settings: Settings, *, confirm: str) -> Path:
    """Delete ``<shared>/machines/<own id>/`` (only that folder) after a confirmation.

    ``confirm`` must equal this machine's id. What other machines already
    copied stays with them. With mode "export", the next pass sends again.
    """
    own = own_machine_id()
    if not own or confirm != own:
        raise ValueError("confirm must equal this machine's id")
    if settings.shared_archive_dir is None:
        raise ValueError("no shared folder is set")
    shared = settings.shared_archive_dir
    target = shared / MACHINES_DIR / own
    # S4: delete only this machine's own folder inside the shared folder.
    for link in (shared / MACHINES_DIR, target):
        if fs_path(link).is_symlink():
            raise ValueError(f"{link} is a symbolic link; nothing removed")
    real, real_shared = Path(real_path(target)), real_path(shared)
    if not real.is_relative_to(real_shared) or real == Path(real_shared):
        raise ValueError(f"{target} is not inside the shared folder; nothing removed")
    if real.is_relative_to(real_path(settings.data_dir)):
        raise ValueError(f"{target} is inside the data folder; nothing removed")
    if fs_path(target).exists():
        shutil.rmtree(fs_path(target))
    # The push metadata says what the folder held; without it the next push starts again.
    shutil.rmtree(fs_path(settings.data_dir / MACHINES_DIR / own / PUSH_STATE_DIR), ignore_errors=True)
    return target


__all__ = [
    "AllowRule",
    "BundleError",
    "ExportPreview",
    "ExportResult",
    "ExportRules",
    "ImportResult",
    "MachineInfo",
    "PreviewFile",
    "WriteBlocked",
    "default_bundle_name",
    "export_bundle",
    "import_bundle",
    "list_machines",
    "load_export_rules",
    "preview_export",
    "remove_own_shared_folder",
    "save_export_rules",
    "session_allowed",
    "set_local_label",
    "set_machine_label",
    "set_machine_trust",
    "shown_label",
    "shown_labels",
    "sync_shared_folder",
    "valid_relpath",
]
