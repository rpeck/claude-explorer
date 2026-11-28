"""Windows extended-length paths for the file operations under the archive.

On Windows with ``LongPathsEnabled`` = 0 (the default), a normal path has at
most 259 characters. The archive copy puts each session about 58 characters
deeper than the original, so a long session path cannot be copied or read
back. An extended-length path (``\\\\?\\C:\\...``, ``\\\\?\\UNC\\server\\share\\...``)
has no such limit.

The rules (PR "Windows long paths"):

- Use :func:`fs_path` at each file-system call on a path under the archive
  (``open``, ``os.stat``, ``os.replace``, ``mkdir``, ``listdir``, ...). Never
  store its result, and never show it.
- A path that leaves the file-system layer (the UI, the API, MCP, the search
  index, a cache key) stays in its normal form. The enumeration helpers here
  (:func:`iterdir`, :func:`glob`, :func:`walk`) give their results in the form
  of the path that the caller passed.
- A path check (inside a folder, ``realpath``) uses :func:`real_path` or
  :func:`is_inside`. They give the same answer for both forms.
- A path that a user typed already in the ``\\\\?\\`` form is not normalized at
  the file operation (Windows resolves nothing in it). The ``realpath``
  checks (:func:`real_path`) normalize it. Windows keeps a trailing dot or
  space of a name in that form, so a folder setting refuses such a name
  (:func:`has_trailing_dot_or_space`).
- A message for the user names a path in its normal form:
  :func:`error_text` formats an ``OSError`` that way.

On macOS and Linux every function here is the plain operation.

The Windows rule uses ``ntpath``. ``fs_path`` and ``display_path`` take
``windows=True`` to apply it on any platform (tests); by default they check
``sys.platform`` at call time.
"""

from __future__ import annotations

import ntpath
import os
import re
import sys
from collections.abc import Iterator
from pathlib import Path, PurePath
from typing import IO, Any, TypeVar

_P = TypeVar("_P", str, PurePath)

PREFIX = "\\\\?\\"
UNC_PREFIX = "\\\\?\\UNC\\"
# Paths that already skip the Win32 normalization, or name a device.
_SPECIAL_PREFIXES = ("\\\\?\\", "\\\\.\\", "//?/", "//./", "\\??\\")
_DRIVE_RE = re.compile(r"[A-Za-z]:(?:\\|$)")


def _windows(windows: bool | None = None) -> bool:
    return sys.platform == "win32" if windows is None else windows


def _is_full(path: str) -> bool:
    """A drive path with a root (``C:\\x``) or a UNC path (``\\\\server\\share``)."""
    drive, rest = ntpath.splitdrive(path)
    if not drive:
        return False  # relative, or rooted on the current drive ("\\x")
    if drive[:2] in ("\\\\", "//"):
        return True  # UNC: the share is the root
    return rest[:1] in ("\\", "/")  # "C:x" is relative to the current folder of C:


def extended(path: str) -> str:
    """The extended-length form of ``path``, by the Windows rules, on any platform.

    A full path is normalized first, because Windows resolves nothing in the
    extended form: ``/`` becomes ``\\``, ``.`` and ``..`` are resolved, and
    double separators collapse. A path that is not full (relative,
    ``C:x``, ``\\x``, the empty string) and a path that already has the
    prefix stay as they are: this never guesses the current folder.
    """
    if not path or path.startswith(_SPECIAL_PREFIXES) or not _is_full(path):
        return path
    full = ntpath.normpath(path)
    if full.startswith(_SPECIAL_PREFIXES):
        return full
    if full.startswith("\\\\"):
        return UNC_PREFIX + full[2:]
    return PREFIX + full


def plain(path: str) -> str:
    """``path`` without its extended-length prefix, by the Windows rules, on any platform.

    ``\\\\?\\C:\\x`` becomes ``C:\\x``, and ``\\\\?\\UNC\\server\\share\\x``
    (any case of ``UNC``) becomes ``\\\\server\\share\\x``. Any other path (a
    normal path, or a volume GUID path that has no normal form) stays as it is.
    """
    if not path.startswith(PREFIX):
        return path
    if path[: len(UNC_PREFIX)].upper() == UNC_PREFIX.upper():
        return "\\\\" + path[len(UNC_PREFIX):]
    rest = path[len(PREFIX):]
    return rest if _DRIVE_RE.match(rest) else path


def _same_type(original: _P, text: str) -> _P:
    if isinstance(original, PurePath):
        return type(original)(text)  # type: ignore[return-value]
    return text  # type: ignore[return-value]


def fs_path(path: _P, *, windows: bool | None = None) -> _P:
    """The path to give a file-system call: the extended-length form on Windows.

    ``windows`` = None follows the current platform; True or False forces the
    rule. A ``str`` gives a ``str``, a path object a path object of its
    class. Without the Windows rule, and for a path that :func:`extended`
    leaves alone, ``path`` itself.
    """
    if not _windows(windows):
        return path
    text = os.fspath(path)
    out = extended(text)
    return path if out == text else _same_type(path, out)


def display_path(path: _P, *, windows: bool | None = None) -> _P:
    """The normal form of ``path``: the extended-length prefix removed.

    ``windows`` as in :func:`fs_path`. ``display_path(fs_path(x))`` is the
    normalized form of a full path ``x``.
    """
    if not _windows(windows):
        return path
    text = os.fspath(path)
    out = plain(text)
    return path if out == text else _same_type(path, out)


def real_path(path: str | os.PathLike[str]) -> str:
    """``os.path.realpath`` in the normal form, for a path in either form.

    On Windows the resolve also works for a path over 259 characters.
    """
    if not _windows():
        return os.path.realpath(path)
    return plain(os.path.realpath(fs_path(os.fspath(path))))


def is_inside(root: str | os.PathLike[str], path: str | os.PathLike[str]) -> bool:
    """True when the real path of ``path`` is ``root`` or under it (either form)."""
    try:
        return Path(real_path(path)).is_relative_to(real_path(root))
    except (OSError, ValueError):
        return False


def has_trailing_dot_or_space(path: str | os.PathLike[str]) -> bool:
    """True when a name in ``path`` ends in ``.`` or a space (``.`` and ``..`` excepted).

    Normal Windows paths drop such a dot or space, but the ``\\\\?\\`` form
    keeps it, so ``C:\\\\data.`` and ``C:\\\\data`` can name two folders or one.
    Checked on every platform, with both separators.
    """
    text = os.fspath(path)
    text = text.removeprefix(PREFIX)
    names = text.replace("\\", "/").split("/")
    return any(n not in ("", ".", "..") and n[-1] in ". " for n in names)


def error_text(exc: BaseException) -> str:
    """The text of ``exc`` for a user message: an ``OSError`` names its files
    in the normal form (:func:`display_path`) and keeps its reason (``strerror``)."""
    if not isinstance(exc, OSError) or exc.strerror is None:
        return str(exc)
    winerror = getattr(exc, "winerror", None)
    code = f"[WinError {winerror}] " if winerror else f"[Errno {exc.errno}] " if exc.errno is not None else ""
    text = code + exc.strerror
    names = [n for n in (exc.filename, getattr(exc, "filename2", None)) if n is not None]
    shown = [display_path(os.fsdecode(n)) if isinstance(n, (str, bytes)) else str(n) for n in names]
    if shown:
        text += ": " + " -> ".join(shown)
    return text


def open_file(path: str | os.PathLike[str], mode: str = "r", *args: Any, **kwargs: Any) -> IO[Any]:
    """``open(fs_path(path), ...)``, with the file's ``name`` in the caller's form.

    For a caller that shows or keys on ``file.name``: the OS gets the
    extended form, and the name stays the path that the caller passed.
    """
    target = fs_path(path)
    fh = open(target, mode, *args, **kwargs)  # noqa: SIM115 - the caller closes it
    if target is not path:
        raw: Any = fh
        while hasattr(raw, "buffer"):
            raw = raw.buffer
        raw = getattr(raw, "raw", raw)
        try:
            raw.name = os.fspath(path)
        except (AttributeError, TypeError):
            pass
    return fh


def iterdir(folder: Path) -> Iterator[Path]:
    """``folder.iterdir()``; each child is ``folder / name``, in the caller's form."""
    if not _windows():
        return folder.iterdir()
    return (folder / child.name for child in fs_path(folder).iterdir())


def glob(folder: Path, pattern: str) -> list[Path]:
    """``folder.glob(pattern)``; each match is under ``folder``, in the caller's form."""
    if not _windows():
        return list(folder.glob(pattern))
    base = fs_path(folder)
    return [folder / match.relative_to(base) for match in base.glob(pattern)]


def walk(top: str | os.PathLike[str], **kwargs: object) -> Iterator[tuple[str, list[str], list[str]]]:
    """``os.walk(top)``; each ``dirpath`` starts with ``top`` as the caller gave it.

    The ``dirnames`` lists are the ones ``os.walk`` uses, so a caller can
    prune them as usual.
    """
    top_text = os.fspath(top)
    if not _windows():
        yield from os.walk(top_text, **kwargs)  # type: ignore[call-overload]
        return
    base = fs_path(top_text)
    for dirpath, dirnames, filenames in os.walk(base, **kwargs):  # type: ignore[call-overload]
        rest = dirpath[len(base):].lstrip("\\/")
        yield (os.path.join(top_text, rest) if rest else top_text), dirnames, filenames


__all__ = [
    "PREFIX",
    "UNC_PREFIX",
    "display_path",
    "error_text",
    "extended",
    "fs_path",
    "glob",
    "has_trailing_dot_or_space",
    "is_inside",
    "iterdir",
    "open_file",
    "plain",
    "real_path",
    "walk",
]
