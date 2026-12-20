"""Read a SQLite file of another program from a checked private copy (Codex plan D17).

A SQLite connection on the live file creates ``-wal`` and ``-shm`` in the
other program's folder, and it takes locks there. So this module never gives
SQLite a path in that folder. It reads ``<name>`` and ``<name>-wal`` as
bytes into a private temp folder, and it opens that copy only when the
checks prove that the copy is one committed state (council N5, 2026-11-19,
rules 1-13):

- two reads of the main file are equal;
- the main file keeps its inode, size, and mtime, and the WAL keeps its inode;
- the WAL salts at the start, in the copy, and at the end are equal;
- no ``-journal`` exists.

In WAL mode SQLite writes the main file only in a checkpoint, and a new WAL
generation gets new salts. So with one generation in the whole window, the
copied WAL holds every page that a checkpoint wrote into the main file.
A rejected copy is retried; then the read falls back, and the caller keeps
its archived values (rule 11).

Users: ``backend.codex.state_db`` (``state_5.sqlite``) and
``backend.antigravity.summaries`` (``conversation_summaries.db``, plan A3).
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import shutil
import sqlite3
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, TypeVar

T = TypeVar("T")

MAX_BYTES = 64 << 20
DEADLINE_S = 0.25
MAX_ATTEMPTS = 3
BACKOFF_S = (0.010, 0.040)
CACHE_TTL_S = 60.0
CHUNK_SIZE = 1 << 20
# Another process's folder lives for one read; the sweep at the first read of
# a process (per prefix) leaves younger folders alone.
_SWEEP_MIN_AGE_S = 60.0

_Stat = tuple[int, int, int]  # inode, size, mtime_ns
_Key = tuple[_Stat | None, _Stat | None, bytes | None]  # main, -wal, -wal salts


class _Fallback(Exception):
    """Stop the read. The message is the warning; it holds no path or title."""


class _Changed(Exception):
    """This attempt saw a change; try again."""


@dataclass(frozen=True)
class _Job:
    home: Path
    name: str
    label: str  # the file name without its suffix, for the warnings
    deadline: float
    max_bytes: int
    chunk_size: int
    after_chunk: Callable[[str, int], None] | None


# --- Files ---------------------------------------------------------------


def _open(path: Path, label: str) -> BinaryIO:
    """Open read-only, for one read. On Windows, share delete too (rule 2)."""
    if sys.platform != "win32":
        return open(path, "rb")
    import ctypes
    import errno
    import msvcrt
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel32.CreateFileW
    create.restype = wintypes.HANDLE
    create.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    )
    generic_read, share_all, open_existing, normal = 0x80000000, 0x7, 3, 0x80
    handle = create(str(path), generic_read, share_all, None, open_existing, normal, None)
    if handle is None or handle == wintypes.HANDLE(-1).value:
        if ctypes.get_last_error() in (2, 3):  # file or path not found
            raise FileNotFoundError(errno.ENOENT, "not found")
        raise _Fallback(f"{label} cannot be opened with shared delete")
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        kernel32.CloseHandle(handle)
        raise
    return os.fdopen(fd, "rb")


def _stat(path: Path) -> _Stat | None:
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None
    return (st.st_ino, st.st_size, st.st_mtime_ns)


def _salts(header: bytes) -> bytes | None:
    # WAL header bytes 16-23: salt-1 and salt-2 ("WAL file format", fileformat2).
    return header[16:24] if len(header) >= 32 else None


def _key(main: Path, wal: Path, label: str) -> _Key:
    wal_stat = _stat(wal)
    salts = None
    if wal_stat is not None:
        try:
            with _open(wal, label) as stream:
                salts = _salts(stream.read(32))
        except FileNotFoundError:
            pass
    return (_stat(main), wal_stat, salts)


def _check_deadline(job: _Job) -> None:
    if time.monotonic() > job.deadline:
        raise _Fallback(f"the {job.label} read took too long")


def _copy(job: _Job, kind: str, src: Path, dst: Path | None, digest: Any = None) -> bytes:
    """Copy (or only hash) ``src`` in chunks; return its first 32 bytes.

    After each chunk it calls ``job.after_chunk(kind, copied)`` (a test seam):
    ``kind`` is "main", "wal", or "main_reread"; ``copied`` is the number of
    bytes read from that file so far in this attempt.
    """
    head = b""
    copied = 0
    with _open(src, job.label) as stream, (open(dst, "xb") if dst else contextlib.nullcontext()) as out:
        while chunk := stream.read(job.chunk_size):
            copied += len(chunk)
            if len(head) < 32:
                head += chunk[: 32 - len(head)]
            if digest is not None:
                digest.update(chunk)
            if out is not None:
                out.write(chunk)
            if job.after_chunk is not None:
                job.after_chunk(kind, copied)
            _check_deadline(job)
    return head


# --- One attempt (rules 3, 4, 6, 7) ----------------------------------------


def _attempt(job: _Job, folder: Path, t0: _Key, query: Callable[[sqlite3.Connection], T]) -> T:
    name, label = job.name, job.label
    main, wal, journal = job.home / name, job.home / f"{name}-wal", job.home / f"{name}-journal"
    main0, wal0, salts0 = t0
    if main0 is None:
        raise _Fallback(f"{label} is missing")
    if os.path.lexists(journal):
        raise _Fallback(f"{label} has a rollback journal")
    if main0[1] + (wal0[1] if wal0 else 0) > job.max_bytes:
        raise _Fallback(f"{label} is larger than the size cap")

    folder.mkdir(mode=0o700)
    copy = folder / name
    first, second = hashlib.sha256(), hashlib.sha256()
    try:
        _copy(job, "main", main, copy, first)
        salts_copy = _salts(_copy(job, "wal", wal, folder / f"{name}-wal")) if wal0 else None
        _copy(job, "main_reread", main, None, second)
    except FileNotFoundError:
        raise _Changed from None
    main3, wal3, salts3 = _key(main, wal, label)
    if os.path.lexists(journal):
        raise _Fallback(f"{label} has a rollback journal")
    if (
        first.digest() != second.digest()
        or main0 != main3
        or (wal0 is None) != (wal3 is None)
        or (wal0 is not None and wal3 is not None and wal0[0] != wal3[0])
        or not (salts0 == salts_copy == salts3)
    ):
        raise _Changed
    return _query(job, copy, query)


def _query(job: _Job, copy: Path, query: Callable[[sqlite3.Connection], T]) -> T:
    """Rule 9: ``query_only``, ``quick_check``, then ``query``, in one transaction.

    The copy opens read-only, and ``trusted_schema=OFF`` comes first, so a
    view or a trigger in a crafted file cannot call an unsafe SQL function.
    An ``sqlite3.OperationalError`` from ``query`` means an unknown schema.
    """
    conn = sqlite3.connect(f"{copy.as_uri()}?mode=ro", uri=True, isolation_level=None)
    try:
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.set_progress_handler(lambda: time.monotonic() > job.deadline, 1000)
        conn.execute("PRAGMA query_only=1")
        conn.execute("BEGIN")
        if conn.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise _Fallback(f"{job.label} failed its integrity check")
        try:
            result = query(conn)
        except sqlite3.OperationalError:
            _check_deadline(job)
            raise _Fallback(f"{job.label} has an unknown schema") from None
        conn.execute("COMMIT")
        return result
    finally:
        conn.close()


# --- The read --------------------------------------------------------------

_cache: dict[tuple[str, str], tuple[_Key, float, Any]] = {}
_cache_lock = threading.Lock()
_swept: set[str] = set()


def read_private_copy(
    home: Path,
    name: str,
    query: Callable[[sqlite3.Connection], T],
    *,
    log: logging.Logger,
    log_label: str,
    temp_prefix: str,
    deadline_s: float = DEADLINE_S,
    max_bytes: int = MAX_BYTES,
    max_attempts: int = MAX_ATTEMPTS,
    cache_ttl_s: float = CACHE_TTL_S,
    chunk_size: int = CHUNK_SIZE,
    after_chunk: Callable[[str, int], None] | None = None,
) -> tuple[T | None, str | None]:
    """Run ``query`` on a checked private copy of ``home / name``.

    Returns ``(result, None)``, or ``(None, reason)`` after a fallback. The
    reason holds no path or title, and one WARNING line
    ``"<log_label> not used: <reason>"`` goes to ``log``.

    The whole read takes at most ``deadline_s`` and ``max_attempts``
    attempts. The last accepted result is reused for ``cache_ttl_s`` while
    the files keep the same stat and salts. The temp folder (prefix
    ``temp_prefix``, mode 0700) is removed before the return.
    """
    label = Path(name).stem
    _sweep_once(temp_prefix, label, log)
    job = _Job(home, name, label, time.monotonic() + deadline_s, max_bytes, chunk_size, after_chunk)
    main, wal = home / name, home / f"{name}-wal"
    cache_key = (str(home), name)
    folder: Path | None = None
    try:
        key = _key(main, wal, label)
        with _cache_lock:
            hit = _cache.get(cache_key)
        if hit is not None and hit[0] == key and time.monotonic() - hit[1] < cache_ttl_s:
            return hit[2], None
        folder = Path(tempfile.mkdtemp(prefix=temp_prefix))
        for attempt in range(max_attempts):
            if attempt:
                pause = BACKOFF_S[min(attempt, len(BACKOFF_S)) - 1]
                if time.monotonic() + pause > job.deadline:
                    raise _Fallback(f"the {label} read took too long")
                time.sleep(pause)
                key = _key(main, wal, label)
            try:
                result = _attempt(job, folder / str(attempt), key, query)
            except _Changed:
                continue
            with _cache_lock:
                _cache[cache_key] = (key, time.monotonic(), result)
            return result, None
        raise _Fallback(f"{label} changed during every read")
    except _Fallback as exc:
        reason = str(exc)
    except sqlite3.Error:
        late = time.monotonic() > job.deadline
        reason = f"the {label} read took too long" if late else f"{label} is damaged or has an unknown format"
    except OSError:
        reason = f"{label} cannot be read"
    finally:
        if folder is not None:
            _remove(folder, label, log)
    log.warning("%s not used: %s", log_label, reason)
    return None, reason


# --- Temp folders (rule 10) --------------------------------------------------


def _remove(folder: Path, label: str, log: logging.Logger) -> None:
    try:
        shutil.rmtree(folder)
    except OSError:
        log.warning("a %s temp folder cannot be deleted", label)


def _is_private_dir(st: os.stat_result) -> bool:
    if not stat.S_ISDIR(st.st_mode):  # an lstat result: a symlink is not a folder
        return False
    if getattr(st, "st_file_attributes", 0) & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
        return False
    if sys.platform == "win32":
        # shortcut: Windows has no uid or mode bits here, and %TEMP% is per user;
        # check the owner SID if a shared temp folder must be supported.
        return True
    return st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) == 0o700


def cleanup_stale_temp_dirs(prefix: str, label: str, log: logging.Logger, min_age_s: float = 0.0) -> None:
    """Delete leftover temp folders with ``prefix`` (the startup sweep).

    Only a folder owned by this user, mode 0700, and not a symlink or a
    reparse point. A folder younger than ``min_age_s`` stays.
    """
    try:
        entries = list(os.scandir(tempfile.gettempdir()))
    except OSError:
        return
    for entry in entries:
        if not entry.name.startswith(prefix):
            continue
        try:
            st = entry.stat(follow_symlinks=False)
            if not _is_private_dir(st) or time.time() - st.st_mtime < min_age_s:
                continue
            shutil.rmtree(entry.path)
        except OSError:
            log.warning("a leftover %s temp folder cannot be deleted", label)


def _sweep_once(prefix: str, label: str, log: logging.Logger) -> None:
    with _cache_lock:
        if prefix in _swept:
            return
        _swept.add(prefix)
    cleanup_stale_temp_dirs(prefix, label, log, _SWEEP_MIN_AGE_S)
