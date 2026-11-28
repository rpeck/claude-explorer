"""Windows long paths in the archive (WLP contract W1-W4, 2026-11-28).

On Windows with ``LongPathsEnabled`` = 0 (the default), a normal path has at
most 259 characters, and a folder that ``CreateDirectory`` makes at most 247.
The archive copy puts each session under
``<data_dir>/machines/<id>/claude-code/projects/<folder>/``, about 58
characters longer than the original. A copy over the limit was not written,
so the session left the list when Claude Code deleted the original
(principle 2, "keep all history").

The helper that these tests expect (names agreed with the coder through
this file):

- ``backend.long_paths.fs_path(p, *, windows=None)``: the extended-length
  form of a full path (``\\\\?\\C:\\...``, ``\\\\?\\UNC\\server\\share\\...``)
  on Windows, the path unchanged elsewhere. ``windows=None`` means "this
  process runs on Windows"; ``True``/``False`` choose the rules on any
  platform, so the pure tests run everywhere with ``ntpath`` semantics.
- ``backend.long_paths.display_path(p, *, windows=None)``: the normal form
  (the prefix removed) on Windows, the path unchanged elsewhere.
- A ``str`` gives a ``str``. Another path-like may give a ``str`` or a path
  of the same kind; the tests read it with ``os.fspath``.
- The rule for a path that is not full: a relative path, a drive-relative
  path (``C:foo``) and a rooted path without a drive (``\\foo``) are returned
  unchanged. The extended form needs a full path, and the helper does not
  guess a current folder.

How the Windows tests prove the fix also where long paths are ON (GitHub's
Windows runners may turn them on): an audit hook (``sys.addaudithook``)
records the path of every audited file operation (``open``, ``os.rename``
(also ``os.replace``), ``os.mkdir``, ``os.listdir``, ``os.scandir``,
``os.remove``, ``shutil.copyfile`` ...). Every such operation under the data
folder whose normal form has 248 characters or more must use the ``\\\\?\\``
form. Today the archive code opens these paths in their normal form, so the
check fails on every Windows machine, with or without long paths.

The end-to-end tests run on every platform. Off Windows they guard the fix
against a change there (``fs_path`` is the identity).

Every session here is synthetic and every folder is under ``tmp_path``.
"""

from __future__ import annotations

import json
import logging
import ntpath
import os
import shutil
import sqlite3
import sys
import threading
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PureWindowsPath
from typing import Any

import pytest

from backend.tests._machines_env import Machine, reset_caches
from backend.tests._platform_home import patch_home

IS_WINDOWS = sys.platform == "win32"
only_windows = pytest.mark.skipif(not IS_WINDOWS, reason="Windows path rules")
not_windows = pytest.mark.skipif(IS_WINDOWS, reason="the rules off Windows")

PREFIX = "\\\\?\\"  # the four characters \\?\
UNC_PREFIX = PREFIX + "UNC\\"
#: A normal path this long or longer needs the prefix on Windows without long paths.
LONG = 248
#: The archive copy path that the tests build (the source stays short).
COPY_LEN = 300

SESSION = "b1b1b1b1-0000-4000-8000-00000000c0de"
PROJECT = "-wlp-project"
CWD = "/tmp/wlp/project"
WORD = "longpathwordalpha"
COWORK_SID = "b1c0b1c0-2222-3333-4444-555566667777"
COWORK_DEP = "d_wlpdp"
COWORK_ORG = "o_wlpor"
WORD_COWORK = "longpathcoworkword"
THREAD = "019b0a30-0000-7000-8000-0000000c0de1"
WORD_CODEX = "longpathcodexword"


def _lp() -> Any:
    """The helper module. Imported in each test, so that a missing module is a test failure."""
    from backend import long_paths

    return long_paths


# ---------------------------------------------------------------------------
# W1-W4 helper: pure rules (every platform, ntpath semantics)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("normal", "extended"),
    [
        ("C:\\Users\\a\\b.jsonl", "\\\\?\\C:\\Users\\a\\b.jsonl"),
        ("c:\\data\\x", "\\\\?\\c:\\data\\x"),
        ("C:\\", "\\\\?\\C:\\"),
        ("C:/Users/a/b.jsonl", "\\\\?\\C:\\Users\\a\\b.jsonl"),
        ("C:\\Users\\a/mixed\\b.jsonl", "\\\\?\\C:\\Users\\a\\mixed\\b.jsonl"),
        ("C:\\Users\\a\\.\\x\\..\\b.jsonl", "\\\\?\\C:\\Users\\a\\b.jsonl"),
        ("C:\\Users\\\\a\\\\b.jsonl", "\\\\?\\C:\\Users\\a\\b.jsonl"),
        ("\\\\server\\share\\dir\\f.jsonl", "\\\\?\\UNC\\server\\share\\dir\\f.jsonl"),
        ("//server/share/dir/f.jsonl", "\\\\?\\UNC\\server\\share\\dir\\f.jsonl"),
    ],
    ids=["drive", "lower-drive", "drive-root", "slashes", "mixed", "dots", "double-sep", "unc", "unc-slashes"],
)
def test_fs_path_gives_the_extended_form_of_a_full_windows_path(normal: str, extended: str) -> None:
    lp = _lp()

    out = lp.fs_path(normal, windows=True)

    assert isinstance(out, str)
    assert out == extended


@pytest.mark.parametrize(
    "path",
    [
        "\\\\?\\C:\\Users\\a\\b.jsonl",
        "\\\\?\\C:\\Users\\a\\..\\b.jsonl",  # literal: no normalization inside the prefix
        "\\\\?\\UNC\\server\\share\\dir\\f.jsonl",
        "\\\\?\\Volume{0b5e0c3a-0000-0000-0000-000000000000}\\dir\\f.jsonl",
    ],
    ids=["drive", "dots", "unc", "volume"],
)
def test_fs_path_leaves_an_extended_path_unchanged(path: str) -> None:
    lp = _lp()

    assert lp.fs_path(path, windows=True) == path


@pytest.mark.parametrize(
    "path",
    ["conversations\\x.jsonl", "x.jsonl", ".\\x.jsonl", "C:foo\\x.jsonl", "\\foo\\x.jsonl", ""],
    ids=["relative", "bare-name", "dot-relative", "drive-relative", "rooted-no-drive", "empty"],
)
def test_fs_path_leaves_a_path_that_is_not_full_unchanged(path: str) -> None:
    # The rule these tests pin: the extended form needs a full path, and the
    # helper never guesses a current folder, so such a path stays as it is.
    lp = _lp()

    assert lp.fs_path(path, windows=True) == path


def test_fs_path_is_idempotent_and_keeps_a_long_path_whole() -> None:
    lp = _lp()
    normal = "C:\\" + "\\".join(["segment-" + "x" * 40] * 7) + "\\" + SESSION + ".jsonl"
    assert len(normal) > 300

    once = lp.fs_path(normal, windows=True)

    assert once == PREFIX + normal
    assert lp.fs_path(once, windows=True) == once


@pytest.mark.parametrize(
    "path",
    ["C:\\Users\\a\\b.jsonl", "\\\\server\\share\\x", "/Users/a/b.jsonl", "relative/x"],
    ids=["drive", "unc", "posix", "relative"],
)
def test_fs_path_with_windows_false_changes_nothing(path: str) -> None:
    lp = _lp()

    assert lp.fs_path(path, windows=False) == path
    assert lp.display_path(path, windows=False) == path


@pytest.mark.parametrize(
    ("extended", "normal"),
    [
        ("\\\\?\\C:\\Users\\a\\b.jsonl", "C:\\Users\\a\\b.jsonl"),
        ("\\\\?\\C:\\", "C:\\"),
        ("\\\\?\\UNC\\server\\share\\dir\\f.jsonl", "\\\\server\\share\\dir\\f.jsonl"),
        ("\\\\?\\unc\\server\\share\\f.jsonl", "\\\\server\\share\\f.jsonl"),
    ],
    ids=["drive", "drive-root", "unc", "unc-lowercase"],
)
def test_display_path_removes_the_prefix(extended: str, normal: str) -> None:
    lp = _lp()

    out = lp.display_path(extended, windows=True)

    assert isinstance(out, str)
    assert out == normal


@pytest.mark.parametrize(
    "path",
    [
        "C:\\Users\\a\\b.jsonl",
        "\\\\server\\share\\dir\\f.jsonl",
        "/Users/a/b.jsonl",
        "relative\\x.jsonl",
        # No normal form exists for a volume GUID path; stripping would make it relative.
        "\\\\?\\Volume{0b5e0c3a-0000-0000-0000-000000000000}\\dir\\f.jsonl",
    ],
    ids=["drive", "unc", "posix", "relative", "volume"],
)
def test_display_path_leaves_a_path_without_a_drive_or_unc_prefix_unchanged(path: str) -> None:
    lp = _lp()

    assert lp.display_path(path, windows=True) == path


@pytest.mark.parametrize(
    "path",
    [
        "C:\\Users\\a\\b.jsonl",
        "C:/Users/a/b.jsonl",
        "C:\\Users\\a\\x\\..\\b.jsonl",
        "\\\\server\\share\\dir\\f.jsonl",
        "//server/share/dir/f.jsonl",
        "D:\\" + "y" * 200 + "\\" + "z" * 200 + ".jsonl",
    ],
    ids=["drive", "slashes", "dots", "unc", "unc-slashes", "long"],
)
def test_display_path_of_fs_path_is_the_normalized_normal_form(path: str) -> None:
    lp = _lp()

    extended = lp.fs_path(path, windows=True)

    assert extended.startswith(PREFIX)
    assert lp.display_path(extended, windows=True) == ntpath.normpath(path)
    assert lp.fs_path(lp.display_path(extended, windows=True), windows=True) == extended


def test_the_helper_takes_a_path_object() -> None:
    lp = _lp()

    assert os.fspath(lp.fs_path(PureWindowsPath("C:/a/b.jsonl"), windows=True)) == "\\\\?\\C:\\a\\b.jsonl"
    assert os.fspath(lp.display_path(PureWindowsPath("\\\\?\\C:\\a\\b.jsonl"), windows=True)) == "C:\\a\\b.jsonl"


# ---------------------------------------------------------------------------
# The helper on the real platform
# ---------------------------------------------------------------------------


@not_windows
def test_off_windows_the_helper_is_the_identity(tmp_path: Path) -> None:
    lp = _lp()
    p = tmp_path / "a" / "b.jsonl"

    assert os.fspath(lp.fs_path(p)) == str(p)
    assert lp.fs_path(str(p)) == str(p)
    assert lp.display_path(str(p)) == str(p)
    # A Windows-looking string is not changed off Windows either.
    assert lp.fs_path("C:\\a\\b") == "C:\\a\\b"


@only_windows
def test_on_windows_fs_path_prefixes_and_display_path_restores(tmp_path: Path) -> None:
    lp = _lp()
    p = str(tmp_path / "a" / "b.jsonl")

    assert lp.fs_path(p) == PREFIX + p
    assert os.fspath(lp.fs_path(Path(p))) == PREFIX + p
    assert lp.display_path(lp.fs_path(p)) == p
    assert lp.fs_path("relative\\x.jsonl") == "relative\\x.jsonl"


@only_windows
def test_on_windows_a_file_of_300_characters_can_be_written_and_read(tmp_path: Path) -> None:
    lp = _lp()
    folder = tmp_path / ("f" * 120) / ("g" * 120)
    target = folder / "c.jsonl"
    assert len(str(target)) > 259

    os.makedirs(lp.fs_path(folder), exist_ok=True)
    with open(lp.fs_path(target), "wb") as fh:
        fh.write(b"{}\n")

    with open(lp.fs_path(str(target)), "rb") as fh:
        assert fh.read() == b"{}\n"


# ---------------------------------------------------------------------------
# The file-operation spy (Windows)
# ---------------------------------------------------------------------------

_SPY_EVENTS = frozenset({
    "open", "os.rename", "os.mkdir", "os.listdir", "os.scandir", "os.remove", "os.rmdir",
    "os.truncate", "os.utime", "os.chmod", "os.link", "os.symlink",
    "shutil.copyfile", "shutil.copymode", "shutil.copystat", "shutil.copytree",
    "shutil.move", "shutil.rmtree", "shutil.make_archive", "shutil.unpack_archive",
})
_spy_lock = threading.Lock()
_spy_records: list[tuple[str, str]] | None = None
_spy_hooked = False


def _spy_hook(event: str, args: tuple[Any, ...]) -> None:
    records = _spy_records
    if records is None or event not in _SPY_EVENTS:
        return
    for arg in args:
        if isinstance(arg, (str, os.PathLike)):
            try:
                s = os.fspath(arg)
            except TypeError:  # a __fspath__ that gives no str or bytes
                continue
            if isinstance(s, str):
                records.append((event, s))


def _plain(s: str) -> str:
    """The normal form of a path, independent of the helper under test."""
    if s[:8].upper() == UNC_PREFIX.upper():
        return "\\\\" + s[8:]
    if s.startswith(PREFIX):
        return s[4:]
    return s


def _norm(s: str) -> str:
    return ntpath.normcase(ntpath.normpath(_plain(s)))


@dataclass
class Spy:
    roots: list[str]
    records: list[tuple[str, str]]

    def _under(self, s: str) -> bool:
        n = _norm(s)
        return any(n == r or n.startswith(r.rstrip("\\") + "\\") for r in self.roots)

    def long_ops(self) -> list[tuple[str, str]]:
        return [(e, s) for e, s in self.records if self._under(s) and len(_plain(s)) >= LONG]

    def assert_extended(self) -> None:
        """Every long file operation under the roots used the ``\\\\?\\`` form; at least one ran."""
        long_ops = self.long_ops()
        normal = [(e, s) for e, s in long_ops if not s.startswith(PREFIX)]
        assert long_ops, "no long file operation under the data folder was seen"
        assert not normal, f"{len(normal)} long file operation(s) in the normal form, e.g. {normal[:3]}"


@contextmanager
def spy_file_ops(*roots: Path) -> Iterator[Spy]:
    """Record the audited file operations of the block (Windows only; empty elsewhere)."""
    global _spy_records, _spy_hooked
    records: list[tuple[str, str]] = []
    forms = {_norm(str(r)) for r in roots} | {_norm(os.path.realpath(r)) for r in roots}
    if not IS_WINDOWS:
        yield Spy(sorted(forms), records)
        return
    with _spy_lock:
        if not _spy_hooked:
            sys.addaudithook(_spy_hook)  # cannot be removed; idle while _spy_records is None
            _spy_hooked = True
        _spy_records = records
    try:
        yield Spy(sorted(forms), records)
    finally:
        with _spy_lock:
            _spy_records = None


def check_extended(spy: Spy) -> None:
    if IS_WINDOWS:
        spy.assert_extended()


def ext(p: Path | str) -> str:
    """The test's own access to a long path (not the helper under test)."""
    s = os.path.abspath(str(p))
    return PREFIX + s if IS_WINDOWS and not s.startswith(PREFIX) else s


def strings(obj: Any) -> Iterator[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from strings(k)
            yield from strings(v)
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            yield from strings(v)
    elif hasattr(obj, "model_dump"):
        yield from strings(obj.model_dump(mode="json"))


def assert_no_prefix(obj: Any) -> None:
    bad = [s for s in strings(obj) if PREFIX in s]
    assert not bad, f"a path in the extended form leaked out: {bad[:3]}"


def same_path(a: str | None, b: Path | str) -> bool:
    return a is not None and ntpath.normcase(os.path.normpath(a)) == ntpath.normcase(os.path.normpath(str(b)))


# ---------------------------------------------------------------------------
# The environment: short sources, a long data folder
# ---------------------------------------------------------------------------


@dataclass
class Env:
    home: Path
    data_dir: Path
    claude_dir: Path
    cowork_root: Path
    codex_home: Path
    index_path: Path

    @property
    def session_file(self) -> Path:
        return self.claude_dir / "projects" / PROJECT / f"{SESSION}.jsonl"

    @property
    def cowork_org(self) -> Path:
        return self.cowork_root / COWORK_DEP / COWORK_ORG

    def machine(self) -> Path:
        names = sorted(n for n in os.listdir(ext(self.data_dir / "machines")))
        assert len(names) == 1, names
        return self.data_dir / "machines" / names[0]

    def cc_copy(self) -> Path:
        return self.machine() / "claude-code" / "projects" / PROJECT / f"{SESSION}.jsonl"

    def cc_meta(self) -> Path:
        return self.machine() / "claude-code" / "sync" / PROJECT / f"{SESSION}.meta.json"

    def cowork_copy(self) -> Path:
        return self.machine() / "cowork" / COWORK_DEP / COWORK_ORG / f"local_{COWORK_SID}" / "audit.jsonl"

    def write_cc(self) -> None:
        from backend.tests._machines_env import cc_entries
        from backend.tests.builders import write_cc_jsonl

        write_cc_jsonl(self.session_file, cc_entries(SESSION, WORD, cwd=CWD, ts="2026-11-20T10:00:00Z"))

    def write_cowork(self) -> None:
        from backend.tests._machines_env import FIXTURE_COWORK, FIXTURE_SID

        folder = self.cowork_org / f"local_{COWORK_SID}"
        folder.mkdir(parents=True, exist_ok=True)
        audit = (FIXTURE_COWORK / f"local_{FIXTURE_SID}" / "audit.jsonl").read_text(encoding="utf-8")
        audit = audit.replace(FIXTURE_SID, COWORK_SID).replace("COWORK_FIXTURE_HELLO_XYZ", WORD_COWORK)
        (folder / "audit.jsonl").write_text(audit, encoding="utf-8")
        sidecar = json.loads((FIXTURE_COWORK / f"local_{FIXTURE_SID}.json").read_text(encoding="utf-8"))
        sidecar["sessionId"] = f"local_{COWORK_SID}"
        sidecar["title"] = "WLP Cowork Title"
        (self.cowork_org / f"local_{COWORK_SID}.json").write_text(json.dumps(sidecar), encoding="utf-8")

    def write_codex(self) -> Path:
        from backend.tests import codex_fake as cf

        t0 = datetime.fromisoformat("2026-11-15T09:00:00+00:00")
        return cf.write_rollout(
            cf.rollout_path(self.codex_home, t0, THREAD),
            cf._simple_paginated_lines(t0, THREAD, "/home/fixture/wlp", f"Codex asks {WORD_CODEX}",
                                       f"Codex answers {WORD_CODEX}"),
        )

    def store(self) -> Any:
        from backend.store import ConversationStore

        reset_caches()
        return ConversationStore()

    def sync(self) -> list[Any]:
        from backend.write_gate import run_archive_syncs

        reset_caches()
        return run_archive_syncs(self.store(), "refresh", 10)

    def rows(self, source: str = "all") -> dict[str, Any]:
        return {r.uuid: r for r in self.store().list_conversations(source=source)}


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    from backend import search_index as si
    from backend import summary_cache as sc

    home = patch_home(monkeypatch, tmp_path / "home")
    claude_dir = tmp_path / "c"
    app_dir = tmp_path / "a"
    cowork_root = app_dir / "local-agent-mode-sessions"
    codex_home = tmp_path / "x"
    index_path = tmp_path / "index.sqlite"
    # The data folder is long, so that its archive copies are about COPY_LEN
    # characters, while the sources stay far below the limit.
    base = tmp_path / "e"
    pad = COPY_LEN - (len(str(base)) + 1) - (10 + 36 + 22 + len(PROJECT) + 1 + len(SESSION) + 6)
    if pad < 20:
        pytest.skip(f"tmp_path is too long for this test: {tmp_path}")
    data_dir = base / ("long-data-folder-" + "d" * (pad - 17))
    for p in (home, claude_dir / "projects", cowork_root, codex_home, data_dir):
        p.mkdir(parents=True, exist_ok=True)
    assert len(str(data_dir)) < LONG - 30, "the data folder itself must be short enough to make"
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLAUDE_DIR", str(claude_dir))
    monkeypatch.setenv("CLAUDE_DESKTOP_APP_DIR", str(app_dir))
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setattr(si, "default_index_path", lambda: index_path)
    monkeypatch.setattr(sc, "default_index_path", lambda: index_path)
    reset_caches()
    try:
        yield Env(home, data_dir, claude_dir, cowork_root, codex_home, index_path)
    finally:
        reset_caches()


#: A warning that a synthetic Codex home without ``state_5.sqlite`` always gives.
_EXPECTED_WARNINGS = ("state_5 is missing",)


def _warnings(reports: list[Any]) -> list[str]:
    return [
        w for r in reports for w in (getattr(r, "warnings", None) or [])
        if not any(x in w for x in _EXPECTED_WARNINGS)
    ]


def _archive_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        m for r in caplog.records if r.levelno >= logging.WARNING
        if not any(x in (m := r.getMessage()) for x in _EXPECTED_WARNINGS)
    ]


@pytest.fixture
def mcp(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    from mcp_server import server

    monkeypatch.setattr(server, "_store", None)
    monkeypatch.setattr(server, "_settings", None)
    server.reset_archive_sync_for_tests()
    try:
        yield server
    finally:
        server.reset_archive_sync_for_tests()


def _tool(server: Any, name: str, **kwargs: Any) -> Any:
    fn = getattr(server, name)
    return getattr(fn, "fn", fn)(**kwargs)


# ---------------------------------------------------------------------------
# W1: the archive copy writes long paths
# ---------------------------------------------------------------------------


def test_w1_a_long_claude_code_copy_is_written_with_its_meta_and_no_warning(
    env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    env.write_cc()
    assert len(str(env.session_file)) < LONG - 20

    caplog.set_level(logging.WARNING)
    with spy_file_ops(env.data_dir) as spy:
        reports = env.sync()

    copy, meta = env.cc_copy(), env.cc_meta()
    assert len(str(copy)) >= COPY_LEN - 2, f"the setup made a copy path of {len(str(copy))} characters"
    assert _warnings(reports) == []
    assert _archive_warnings(caplog) == []
    with open(ext(copy), "rb") as fh:
        assert fh.read() == env.session_file.read_bytes()
    with open(ext(meta), "rb") as fh:
        record = json.loads(fh.read())
    assert record["stem"] == SESSION
    assert same_path(record["source_path"], env.session_file)
    check_extended(spy)


def test_w1_a_second_pass_over_a_long_copy_reads_nothing_again_and_warns_nothing(
    env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    env.write_cc()
    env.sync()

    caplog.set_level(logging.WARNING)
    with spy_file_ops(env.data_dir) as spy:
        second = env.sync()

    counts = [r.counts for r in second if getattr(r, "counts", None)]
    assert _warnings(second) == []
    assert _archive_warnings(caplog) == []
    assert all(c.get("copied", 0) == c.get("appended", 0) == c.get("revisions", 0) == 0 for c in counts)
    assert any(c.get("unchanged", 0) >= 1 for c in counts), counts
    check_extended(spy)


def test_w1_a_long_local_cowork_copy_is_written_with_no_warning(
    env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    env.write_cowork()

    caplog.set_level(logging.WARNING)
    with spy_file_ops(env.data_dir) as spy:
        reports = env.sync()

    copy = env.cowork_copy()
    assert len(str(copy)) > 259, f"the setup made a copy path of {len(str(copy))} characters"
    assert _warnings(reports) == []
    assert _archive_warnings(caplog) == []
    with open(ext(copy), "rb") as fh:
        assert fh.read() == (env.cowork_org / f"local_{COWORK_SID}" / "audit.jsonl").read_bytes()
    check_extended(spy)


def test_w1_a_long_codex_copy_is_written_and_lists_after_the_rollout_is_deleted(
    env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    rollout = env.write_codex()

    caplog.set_level(logging.WARNING)
    with spy_file_ops(env.data_dir) as spy:
        reports = env.sync()

    codex_files = [os.path.join(d, n) for d, _, names in os.walk(ext(env.data_dir / "codex")) for n in names]
    assert any(len(_plain(f)) > 259 for f in codex_files), sorted(len(_plain(f)) for f in codex_files)
    assert _warnings(reports) == []
    assert _archive_warnings(caplog) == []

    rollout.unlink()
    with spy_file_ops(env.data_dir) as read_spy:
        rows = env.rows("CODEX")
    assert THREAD in rows
    assert_no_prefix(rows[THREAD])
    check_extended(spy)
    check_extended(read_spy)


def test_w1_a_bundle_imports_into_a_long_data_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    b = Machine("b", tmp_path / "mb", monkeypatch, tmp_path / "mb" / "codex")
    a = Machine("a", tmp_path / "ma", monkeypatch, tmp_path / "ma" / "codex")
    pad = COPY_LEN - len(str(a.root)) - 150
    if pad < 20:
        pytest.skip(f"tmp_path is too long for this test: {tmp_path}")
    a.data_dir = a.root / "e" / ("long-data-folder-" + "d" * pad)
    a.data_dir.mkdir(parents=True)
    try:
        b.cc_session(SESSION, WORD, cwd=b.cwd("s"))
        b.sync()
        b.export_all()
        bundle = tmp_path / "b.cebundle"
        b.export(bundle)

        with spy_file_ops(a.data_dir) as spy:
            a.import_(bundle)

        copies = [os.path.join(d, n) for d, _, names in os.walk(ext(a.foreign(b.machine_id)))
                  for n in names if n == f"{SESSION}.jsonl"]
        assert len(copies) == 1, copies
        assert len(_plain(copies[0])) > 259, len(_plain(copies[0]))
        assert SESSION in a.rows("CLAUDE_CODE")
        check_extended(spy)
    finally:
        reset_caches()


# ---------------------------------------------------------------------------
# W2 + W3: the readers find long copies and show normal paths
# ---------------------------------------------------------------------------


def test_w2_w3_a_long_copy_shows_in_the_list_and_the_viewer_after_the_original_is_deleted(env: Env) -> None:
    env.write_cc()
    env.sync()
    copy = env.cc_copy()
    shutil.rmtree(env.claude_dir / "projects" / PROJECT)

    with spy_file_ops(env.data_dir) as spy:
        rows = env.rows("CLAUDE_CODE")
        detail = env.store().get_conversation(SESSION)

    assert SESSION in rows
    assert rows[SESSION].machine_id == env.machine().name
    assert detail is not None
    assert WORD in json.dumps(detail.model_dump(mode="json")["messages"])
    # W3: the viewer shows the normal form of the copy path.
    assert same_path(detail.file_path, copy), detail.file_path
    assert not (detail.file_path or "").startswith(PREFIX)
    assert_no_prefix(rows[SESSION])
    assert_no_prefix(detail)
    check_extended(spy)


def test_w2_w3_search_finds_a_long_copy_after_the_original_is_deleted(env: Env) -> None:
    from backend import search_index as si
    from backend.search import search_conversations

    env.write_cc()
    env.sync()
    copy = env.cc_copy()
    idx = si.SearchIndex(env.index_path)
    try:
        si.build_full_index(env.store(), index=idx)
        shutil.rmtree(env.claude_dir / "projects" / PROJECT)

        with spy_file_ops(env.data_dir) as spy:
            si.update_drifted_files(env.store(), index=idx)
            hits = {h["conv_uuid"] for h in idx.query(WORD)}
        assert hits == {SESSION}
    finally:
        idx.close()

    # W3: the index stores the normal form of the copy path.
    with closing(sqlite3.connect(env.index_path)) as conn:
        paths = [r[0] for r in conn.execute("SELECT path FROM indexed_files")]
    assert not [p for p in paths if PREFIX in p], paths
    assert any(same_path(p, copy) for p in paths), paths

    with spy_file_ops(env.data_dir) as route_spy:
        response = search_conversations(env.store(), WORD)
    results = getattr(response, "results", response)
    assert SESSION in {r.conversation_uuid for r in results}
    assert_no_prefix(response)
    check_extended(spy)
    if route_spy.long_ops():
        check_extended(route_spy)


def test_w2_w3_mcp_lists_a_long_copy_after_the_original_is_deleted(env: Env, mcp: Any) -> None:
    env.write_cc()
    env.sync()
    shutil.rmtree(env.claude_dir / "projects" / PROJECT)
    reset_caches()
    mcp.reset_archive_sync_for_tests()

    with spy_file_ops(env.data_dir) as spy:
        listed = _tool(mcp, "list_sessions", limit=100)
        outline = _tool(mcp, "get_session_outline", conversation_id=SESSION)
        messages = _tool(mcp, "get_messages", conversation_id=SESSION)

    assert SESSION in {s["uuid"] for s in listed["sessions"]}
    assert len(outline["messages"]) == 2
    assert WORD in json.dumps(messages, default=str)
    assert_no_prefix(listed)
    assert_no_prefix(outline)
    assert_no_prefix(messages)
    check_extended(spy)


def test_w2_w3_a_long_cowork_copy_shows_after_the_original_is_deleted(env: Env) -> None:
    env.write_cowork()
    env.sync()
    shutil.rmtree(env.cowork_org)

    with spy_file_ops(env.data_dir) as spy:
        rows = env.rows("CLAUDE_COWORK")
        detail = env.store().get_conversation(COWORK_SID)

    assert COWORK_SID in rows
    assert detail is not None
    assert WORD_COWORK in json.dumps(detail.model_dump(mode="json")["messages"])
    assert same_path(detail.file_path, env.cowork_copy()), detail.file_path
    assert_no_prefix(rows[COWORK_SID])
    assert_no_prefix(detail)
    check_extended(spy)


# ---------------------------------------------------------------------------
# W4: the path checks give the same answers for both forms (Windows)
# ---------------------------------------------------------------------------


@only_windows
def test_w4_checked_path_accepts_a_name_in_a_prefixed_folder(tmp_path: Path) -> None:
    from backend.archive_sync import _checked_path

    folder = tmp_path / "dest"
    folder.mkdir()
    prefixed = Path(PREFIX + str(folder))

    for d in (folder, prefixed):
        out = _checked_path(d, f"{SESSION}.jsonl")
        assert _norm(str(out)) == _norm(str(folder / f"{SESSION}.jsonl"))


@only_windows
@pytest.mark.parametrize("name", ["..\\escape.jsonl", "../escape.jsonl", "sub\\x.jsonl", "C:\\x.jsonl"])
def test_w4_checked_path_refuses_an_escape_in_both_forms(tmp_path: Path, name: str) -> None:
    from backend.archive_sync import _checked_path

    folder = tmp_path / "dest"
    folder.mkdir()

    for d in (folder, Path(PREFIX + str(folder))):
        with pytest.raises(ValueError):
            _checked_path(d, name)


@only_windows
def test_w4_inside_checks_match_across_the_two_forms(tmp_path: Path) -> None:
    from backend.archive_sync import _is_inside

    root = tmp_path / "live"
    child = root / "p" / "s.jsonl"
    child.parent.mkdir(parents=True)
    child.write_text("{}\n", encoding="utf-8")
    outside = tmp_path / "other" / "s.jsonl"
    outside.parent.mkdir(parents=True)
    outside.write_text("{}\n", encoding="utf-8")

    for r in (root, Path(PREFIX + str(root))):
        for c in (child, Path(PREFIX + str(child))):
            assert _is_inside(r, c), (r, c)
        for o in (outside, Path(PREFIX + str(outside))):
            assert not _is_inside(r, o), (r, o)


@only_windows
@pytest.mark.parametrize("prefixed", ["shared", "data"])
def test_w4_a_shared_folder_inside_the_data_folder_is_refused_in_either_form(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prefixed: str
) -> None:
    from backend import config

    home = patch_home(monkeypatch, tmp_path / "home")
    data_dir = tmp_path / "data"
    shared = data_dir / "shared"
    shared.mkdir(parents=True)
    data_value = PREFIX + str(data_dir) if prefixed == "data" else str(data_dir)
    shared_value = PREFIX + str(shared) if prefixed == "shared" else str(shared)
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", data_value)
    (home / ".claude-explorer").mkdir(parents=True)
    (home / ".claude-explorer" / "config.json").write_text(
        json.dumps({"shared_archive_dir": shared_value}), encoding="utf-8"
    )
    config.get_settings.cache_clear()
    try:
        assert config.get_settings().shared_archive_dir is None
    finally:
        config.get_settings.cache_clear()


# ---------------------------------------------------------------------------
# W1 + W4: the shared folder (push, pull, removal) with long folders
# ---------------------------------------------------------------------------

S_SHARED = "b1b1b1b1-0000-4000-8000-0000000005b1"
S_SHARED_C = "b1b1b1b1-0000-4000-8000-0000000005c1"
WORD_SHARED = "longpathsharedword"
H_MACHINES = {"X-Claude-Explorer-Action": "machines"}
#: The length of the long data and shared folders; their copies get about COPY_LEN + 20.
LONG_FOLDER = 170


def _long_folder(base: Path, name: str) -> Path:
    pad = LONG_FOLDER - len(str(base)) - 1 - len(name) - 1
    if pad < 10:
        pytest.skip(f"tmp_path is too long for this test: {base}")
    return base / name / ("x" * pad)


def _machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, *, long_data: bool) -> Machine:
    m = Machine(name, tmp_path / f"m{name}", monkeypatch, tmp_path / f"m{name}" / "codex")
    if long_data:
        m.data_dir = _long_folder(m.root / "e", "long-data")
        m.data_dir.mkdir(parents=True)
    return m


def _long_shared(tmp_path: Path) -> Path:
    shared = _long_folder(tmp_path / "s", "long-shared")
    shared.mkdir(parents=True)
    return shared


def tree_ext(root: Path) -> dict[str, bytes]:
    """Every file under ``root`` (relative posix path -> bytes), long paths included."""
    top = ext(root)
    if not os.path.isdir(top):
        return {}
    out = {}
    for d, _, names in os.walk(top):
        for n in names:
            full = os.path.join(d, n)
            with open(full, "rb") as fh:
                out[Path(os.path.relpath(full, top)).as_posix()] = fh.read()
    return out


def _files_named(root: Path, name: str) -> list[str]:
    return [os.path.join(d, n) for d, _, names in os.walk(ext(root)) for n in names if n == name]


def _push(m: Machine, shared: Path, session: str, word: str) -> Path:
    """``m`` writes one session and pushes it to ``shared``; returns the live file."""
    live = m.cc_session(session, word, cwd=m.cwd("s"))
    m.write_config(shared_archive_dir=str(shared))
    m.export_all()
    return live


def _shared_pass(m: Machine) -> Any:
    from backend import machines

    return machines.sync_shared_folder(m.settings(), "refresh", 10)


@pytest.fixture
def machines_cleanup() -> Iterator[None]:
    try:
        yield
    finally:
        reset_caches()


def test_w1_a_push_to_a_long_shared_folder_writes_the_session_whole_with_no_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, machines_cleanup: None
) -> None:
    b = _machine(tmp_path, monkeypatch, "b", long_data=True)
    shared = _long_shared(tmp_path)
    live = _push(b, shared, S_SHARED, WORD_SHARED)

    caplog.set_level(logging.WARNING)
    with spy_file_ops(b.data_dir, shared) as spy:
        reports = b.sync()

    [copy] = _files_named(shared / "machines" / b.machine_id, f"{S_SHARED}.jsonl")
    assert len(_plain(copy)) > 259, len(_plain(copy))
    with open(copy, "rb") as fh:
        assert fh.read() == live.read_bytes()
    marker = tree_ext(shared / "machines" / b.machine_id)["machine.json"]
    assert json.loads(marker)["machine_id"] == b.machine_id
    assert _warnings(reports) == []
    assert _archive_warnings(caplog) == []
    check_extended(spy)


def test_w1_a_pull_from_a_long_shared_folder_into_a_long_data_folder_is_whole_with_no_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, machines_cleanup: None
) -> None:
    b = _machine(tmp_path, monkeypatch, "b", long_data=False)
    a = _machine(tmp_path, monkeypatch, "a", long_data=True)
    shared = _long_shared(tmp_path)
    live = _push(b, shared, S_SHARED, WORD_SHARED)
    b.sync()
    assert _files_named(shared / "machines" / b.machine_id, f"{S_SHARED}.jsonl")
    a.write_config(shared_archive_dir=str(shared))

    caplog.set_level(logging.WARNING)
    with spy_file_ops(a.data_dir, shared) as spy:
        report = _shared_pass(a)
        rows = a.rows("CLAUDE_CODE")
        text = a.detail_text(S_SHARED)

    [copy] = _files_named(a.foreign(b.machine_id), f"{S_SHARED}.jsonl")
    assert len(_plain(copy)) > 259, len(_plain(copy))
    with open(copy, "rb") as fh:
        assert fh.read() == live.read_bytes()
    assert report is not None
    assert report.warnings == []
    assert _archive_warnings(caplog) == []
    assert rows[S_SHARED].machine_id == b.machine_id
    assert_no_prefix(rows[S_SHARED])
    assert WORD_SHARED in text
    check_extended(spy)


def test_w1_removal_from_a_long_shared_folder_takes_only_this_machines_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machines_cleanup: None
) -> None:
    from backend import machines

    b = _machine(tmp_path, monkeypatch, "b", long_data=True)
    c = _machine(tmp_path, monkeypatch, "c", long_data=False)
    shared = _long_shared(tmp_path)
    _push(b, shared, S_SHARED, WORD_SHARED)
    b.sync()
    _push(c, shared, S_SHARED_C, "longpathcword")
    c.sync()
    own = shared / "machines" / b.machine_id
    assert any(len(_plain(f)) > 259 for f in _files_named(own, f"{S_SHARED}.jsonl"))
    c_before = tree_ext(shared / "machines" / c.machine_id)
    b_archive = {k: v for k, v in tree_ext(b.data_dir).items() if "/shared-push/" not in f"/{k}"}
    assert c_before

    settings = b.settings()
    with spy_file_ops(b.data_dir, shared) as spy:
        removed = machines.remove_own_shared_folder(settings, confirm=b.machine_id)

    assert _norm(str(removed)) == _norm(str(own))
    assert not os.path.exists(ext(own))
    assert os.path.isdir(ext(shared / "machines"))
    assert sorted(os.listdir(ext(shared / "machines"))) == [c.machine_id]
    assert tree_ext(shared / "machines" / c.machine_id) == c_before
    after = {k: v for k, v in tree_ext(b.data_dir).items() if "/shared-push/" not in f"/{k}"}
    assert after == b_archive
    check_extended(spy)


def test_removal_refuses_a_shared_folder_that_is_the_data_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machines_cleanup: None
) -> None:
    # The baseline of the next test: the normal form, on every platform.
    from backend import machines

    b = _machine(tmp_path, monkeypatch, "b", long_data=False)
    b.cc_session(S_SHARED, WORD_SHARED, cwd=b.cwd("s"))
    b.sync()
    before = tree_ext(b.data_dir)
    assert any(k.endswith(f"{S_SHARED}.jsonl") for k in before)
    settings = b.settings().model_copy(update={"shared_archive_dir": b.data_dir})

    with pytest.raises(ValueError):
        machines.remove_own_shared_folder(settings, confirm=b.machine_id)

    assert tree_ext(b.data_dir) == before


@only_windows
@pytest.mark.parametrize("prefixed", ["shared", "data"])
def test_w4_removal_refuses_a_shared_folder_that_is_the_data_folder_in_either_form(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machines_cleanup: None, prefixed: str
) -> None:
    from backend import machines

    b = _machine(tmp_path, monkeypatch, "b", long_data=False)
    b.cc_session(S_SHARED, WORD_SHARED, cwd=b.cwd("s"))
    b.sync()
    before = tree_ext(b.data_dir)
    assert any(k.endswith(f"{S_SHARED}.jsonl") for k in before)
    normal = b.data_dir
    other = Path(PREFIX + str(b.data_dir))
    update = (
        {"shared_archive_dir": other} if prefixed == "shared"
        else {"shared_archive_dir": normal, "data_dir": other}
    )
    settings = b.settings().model_copy(update=update)

    with pytest.raises(ValueError):
        machines.remove_own_shared_folder(settings, confirm=b.machine_id)

    assert tree_ext(b.data_dir) == before


def _junction(link: Path, target: Path) -> None:
    winapi = pytest.importorskip("_winapi")
    if not hasattr(winapi, "CreateJunction"):
        pytest.skip("no CreateJunction")
    winapi.CreateJunction(str(target), str(link))


@only_windows
@pytest.mark.parametrize("form", ["normal", "prefixed"])
@pytest.mark.parametrize("level", ["machines", "own"])
def test_w4_removal_refuses_a_junction_out_of_the_shared_folder_in_either_form(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machines_cleanup: None, level: str, form: str
) -> None:
    # A junction needs no extra rights (a symbolic link does), and is_symlink()
    # is False for it, so only the realpath check stops the removal.
    from backend import machines

    b = _machine(tmp_path, monkeypatch, "b", long_data=False)
    mid = b.ensure_id()
    elsewhere = tmp_path / "elsewhere"
    shared = tmp_path / "shared-j"
    if level == "machines":
        (elsewhere / mid).mkdir(parents=True)
        keep = elsewhere / mid / "keep.txt"
        shared.mkdir()
        _junction(shared / "machines", elsewhere)
    else:
        elsewhere.mkdir()
        keep = elsewhere / "keep.txt"
        (shared / "machines").mkdir(parents=True)
        _junction(shared / "machines" / mid, elsewhere)
    keep.write_text("keep", encoding="utf-8")
    shared_value = Path(PREFIX + str(shared)) if form == "prefixed" else shared
    settings = b.settings().model_copy(update={"shared_archive_dir": shared_value})

    with pytest.raises(ValueError):
        machines.remove_own_shared_folder(settings, confirm=mid)

    assert keep.read_text(encoding="utf-8") == "keep"


@only_windows
def test_w4_the_pull_inside_check_matches_across_the_two_forms(tmp_path: Path) -> None:
    from backend.machines import _inside

    root = tmp_path / "shared"
    child = root / "machines" / "m" / "s.jsonl"
    child.parent.mkdir(parents=True)
    child.write_text("{}\n", encoding="utf-8")
    outside = tmp_path / "other" / "s.jsonl"
    outside.parent.mkdir(parents=True)
    outside.write_text("{}\n", encoding="utf-8")

    for r in (root, Path(PREFIX + str(root))):
        for c in (child, Path(PREFIX + str(child))):
            assert _inside(r, c), (r, c)
        for o in (outside, Path(PREFIX + str(outside))):
            assert not _inside(r, o), (r, o)


@only_windows
def test_w4_a_pull_from_a_shared_folder_given_in_the_extended_form_is_the_same(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machines_cleanup: None
) -> None:
    # S4: every pulled file must resolve inside the shared folder; the check
    # gives the same answer when the setting is in the \\?\ form.
    b = _machine(tmp_path, monkeypatch, "b", long_data=False)
    a = _machine(tmp_path, monkeypatch, "a", long_data=False)
    shared = tmp_path / "shared-x"
    shared.mkdir()
    live = _push(b, shared, S_SHARED, WORD_SHARED)
    b.sync()
    a.write_config(shared_archive_dir=PREFIX + str(shared))

    report = _shared_pass(a)

    assert report is not None
    assert report.warnings == []
    [copy] = _files_named(a.foreign(b.machine_id), f"{S_SHARED}.jsonl")
    with open(copy, "rb") as fh:
        assert fh.read() == live.read_bytes()


@only_windows
@pytest.mark.parametrize("prefixed", ["shared", "data"])
def test_w4_put_shared_folder_refuses_a_folder_inside_the_data_folder_in_either_form(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machines_cleanup: None, prefixed: str
) -> None:
    from fastapi.testclient import TestClient

    from backend.main import app

    b = _machine(tmp_path, monkeypatch, "b", long_data=False)
    inner = b.data_dir / "inner"
    inner.mkdir(parents=True)
    if prefixed == "data":
        b.data_dir = Path(PREFIX + str(b.data_dir))
    b.activate()
    body = {"path": PREFIX + str(inner) if prefixed == "shared" else str(inner)}

    r = TestClient(app).put("/api/machines/shared-folder", json=body, headers=H_MACHINES)

    assert r.status_code == 422, r.text
    config = b.explorer_home / "config.json"
    saved = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
    assert saved.get("shared_archive_dir") is None


# ---------------------------------------------------------------------------
# Review findings R1-R3 (security review of the fix, 2026-11-28)
# ---------------------------------------------------------------------------

#: ``\?\``: in a path text, and also inside the repr of one (``\\\\?\\\\``).
PREFIX_MARK = "\\?\\"


def _shows_prefix(text: str) -> bool:
    return PREFIX_MARK in text


# --- R1: a folder name that ends in "." or " " -------------------------------


def _r1_shared(m: Machine, kind: str) -> str:
    """A shared folder value with a component that ends in a dot or a space."""
    root = m.root / "shared-root"
    return {
        "data-dot": str(m.data_dir) + ".",
        "end-dot": str(root / "x."),
        "end-space-inner": str(root / "x " / "inner"),
        "mid-dot": str(root / "x." / "inner"),
    }[kind]


R1_KINDS = ["data-dot", "end-dot", "end-space-inner", "mid-dot"]


@pytest.mark.parametrize("kind", R1_KINDS)
def test_r1_put_shared_folder_refuses_a_folder_name_ending_in_a_dot_or_a_space(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machines_cleanup: None, kind: str
) -> None:
    # On Windows the normal API drops a trailing dot or space of a name and
    # the \\?\ form keeps it, so such a folder has two meanings. The rule is
    # the same on every platform.
    from fastapi.testclient import TestClient

    from backend.main import app

    b = _machine(tmp_path, monkeypatch, "b", long_data=False)
    b.activate()

    r = TestClient(app).put("/api/machines/shared-folder", json={"path": _r1_shared(b, kind)}, headers=H_MACHINES)

    assert r.status_code == 422, r.text
    config = b.explorer_home / "config.json"
    saved = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
    assert saved.get("shared_archive_dir") is None


@pytest.mark.parametrize("kind", R1_KINDS)
def test_r1_config_ignores_a_shared_folder_name_ending_in_a_dot_or_a_space(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
    machines_cleanup: None, kind: str
) -> None:
    b = _machine(tmp_path, monkeypatch, "b", long_data=False)
    b.write_config(shared_archive_dir=_r1_shared(b, kind))

    with caplog.at_level(logging.WARNING):
        settings = b.settings()

    assert settings.shared_archive_dir is None
    assert [r for r in caplog.records if r.levelno >= logging.WARNING and "shared_archive_dir" in r.getMessage()]


@pytest.mark.parametrize("name", ["plain", ".hidden", "x.y", "a b"])
def test_r1_a_shared_folder_with_dots_or_spaces_inside_names_is_still_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machines_cleanup: None, name: str
) -> None:
    # The baseline of R1: only a name that ENDS in a dot or a space is refused.
    from fastapi.testclient import TestClient

    from backend.main import app

    b = _machine(tmp_path, monkeypatch, "b", long_data=False)
    shared = b.root / "shared-root" / name / "inner"
    shared.mkdir(parents=True)
    b.activate()

    r = TestClient(app).put("/api/machines/shared-folder", json={"path": str(shared)}, headers=H_MACHINES)

    assert r.status_code == 200, r.text
    assert b.settings().shared_archive_dir == shared


# --- R2: a warning text never shows the \\?\ form ------------------------------


def _read_only(path: Path) -> None:
    os.chmod(ext(path), 0o444)


def _writable(path: Path) -> None:
    if os.path.exists(ext(path)):
        os.chmod(ext(path), 0o644)


def _grow(path: Path, session: str, cwd: str) -> None:
    from backend.tests.builders import build_cc_user_entry

    with open(path, "ab") as fh:
        fh.write((json.dumps(build_cc_user_entry(
            uuid=f"u9-{session[-4:]}", text="a later turn", session_id=session, cwd=cwd,
            timestamp="2026-11-20T10:05:00Z",
        )) + "\n").encode("utf-8"))


def _assert_named_without_prefix(warnings: list[str], stem: str) -> None:
    named = [w for w in warnings if stem in w]
    assert named, f"no warning names {stem}: {warnings}"
    assert not [w for w in warnings if _shows_prefix(w)], warnings


def test_r2_a_failed_archive_write_warns_without_the_extended_form(
    env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    env.write_cc()
    env.sync()
    copy = env.cc_copy()
    _grow(env.session_file, SESSION, CWD)
    _read_only(copy)
    try:
        caplog.set_level(logging.WARNING)
        reports = env.sync()
    finally:
        _writable(copy)

    _assert_named_without_prefix(_warnings(reports), SESSION)
    assert not [m for m in _archive_warnings(caplog) if _shows_prefix(m)]


def test_r2_a_failed_import_write_warns_without_the_extended_form(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machines_cleanup: None
) -> None:
    b = _machine(tmp_path, monkeypatch, "b", long_data=False)
    a = _machine(tmp_path, monkeypatch, "a", long_data=True)
    cwd = b.cwd("s")
    live = b.cc_session(S_SHARED, WORD_SHARED, cwd=cwd)
    b.sync()
    b.export_all()
    b.export(tmp_path / "b1.cebundle")
    a.import_(tmp_path / "b1.cebundle")
    [copy] = _files_named(a.foreign(b.machine_id), f"{S_SHARED}.jsonl")
    _grow(live, S_SHARED, cwd)
    b.sync()
    b.export(tmp_path / "b2.cebundle", full=True)
    _read_only(Path(_plain(copy)))
    try:
        result = a.import_(tmp_path / "b2.cebundle")
    finally:
        _writable(Path(_plain(copy)))

    _assert_named_without_prefix(result.warnings, S_SHARED)


def test_r2_a_failed_pull_write_warns_without_the_extended_form(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machines_cleanup: None
) -> None:
    b = _machine(tmp_path, monkeypatch, "b", long_data=False)
    a = _machine(tmp_path, monkeypatch, "a", long_data=True)
    shared = _long_shared(tmp_path)
    cwd = b.cwd("s")
    live = _push(b, shared, S_SHARED, WORD_SHARED)
    b.sync()
    a.write_config(shared_archive_dir=str(shared))
    _shared_pass(a)
    [copy] = _files_named(a.foreign(b.machine_id), f"{S_SHARED}.jsonl")
    _grow(live, S_SHARED, cwd)
    b.sync()
    _read_only(Path(_plain(copy)))
    try:
        report = _shared_pass(a)
    finally:
        _writable(Path(_plain(copy)))

    assert report is not None
    _assert_named_without_prefix(report.warnings, S_SHARED)


# --- R3: the cloud-sync consent stores the normal form ---------------------------

#: The data folder of the R3 tests is longer than 259 characters.
R3_DATA_LEN = 280


def _cloud_machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Machine:
    """A machine whose long data folder is in its home's ``Dropbox`` folder."""
    m = Machine("b", tmp_path / "mb", monkeypatch, tmp_path / "mb" / "codex")
    dropbox = m.home / "Dropbox"
    dropbox.mkdir(parents=True)
    pad = R3_DATA_LEN - len(str(dropbox)) - 2 * 2
    if pad < 20:
        pytest.skip(f"tmp_path is too long for this test: {tmp_path}")
    half = min(pad // 2, 200)
    m.data_dir = dropbox / ("d" * half) / ("e" * (pad - half))
    os.makedirs(ext(m.data_dir))
    assert len(str(m.data_dir)) > 259
    return m


def test_r3_the_consent_route_stores_the_normal_form_of_a_long_data_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machines_cleanup: None
) -> None:
    from fastapi.testclient import TestClient

    from backend.main import app
    from backend.write_gate import cloud_sync_block

    m = _cloud_machine(tmp_path, monkeypatch)
    settings = m.settings()
    assert cloud_sync_block(settings) is not None, "the setup is not cloud-synced"

    r = TestClient(app).post(
        "/api/write-consent/cloud-sync",
        json={"data_dir": str(m.data_dir), "provider": "Dropbox"},
        headers={"X-Claude-Explorer-Action": "allow-cloud-sync-writes"},
    )

    assert r.status_code == 200, r.text
    saved = json.loads((m.explorer_home / "config.json").read_text(encoding="utf-8"))
    allowed = saved["allow_writes_in_cloud_sync"]
    assert not _shows_prefix(allowed), allowed
    assert not _shows_prefix(json.dumps(r.json()))
    assert same_path(allowed, os.path.realpath(m.data_dir) if not IS_WINDOWS else m.data_dir), allowed
    assert cloud_sync_block(m.settings()) is None


def test_r3_the_cli_shows_the_normal_form_of_a_long_data_folder_for_the_opt_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machines_cleanup: None
) -> None:
    from click.testing import CliRunner

    from backend.tests.test_archive_sync_wiring import _v2_creds
    from cli.main import main

    m = _cloud_machine(tmp_path, monkeypatch)
    m.activate()
    creds = tmp_path / "credentials.json"
    creds.write_text(json.dumps(_v2_creds()), encoding="utf-8")

    result = CliRunner().invoke(main, ["fetch", "--credentials", str(creds)])

    assert result.exit_code != 0
    assert "allow_writes_in_cloud_sync" in result.output
    line = next(ln for ln in result.output.splitlines() if "allow_writes_in_cloud_sync" in ln)
    assert not _shows_prefix(line), line
    value = json.loads(line.split('"allow_writes_in_cloud_sync":', 1)[1].strip())
    assert same_path(value, os.path.realpath(m.data_dir) if not IS_WINDOWS else m.data_dir), value


# --- R4: an incremental import whose append fails ----------------------------------

S_SHARED_2 = "b1b1b1b1-0000-4000-8000-0000000005b2"


def _r4_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Machine, Machine, Path, Path]:
    """B exports twice; A imported the first bundle. The second bundle has an
    incremental part of S_SHARED (offset > 0) and a new session S_SHARED_2.
    A's copy of S_SHARED is read-only. Returns (a, b, bundle 2, A's copy)."""
    from backend.tests._machines_env import bundle_manifest

    b = _machine(tmp_path, monkeypatch, "b", long_data=False)
    a = _machine(tmp_path, monkeypatch, "a", long_data=True)
    cwd = b.cwd("s")
    live = b.cc_session(S_SHARED, WORD_SHARED, cwd=cwd)
    b.sync()
    b.export_all()
    b.export(tmp_path / "b1.cebundle")
    a.import_(tmp_path / "b1.cebundle")
    [copy] = _files_named(a.foreign(b.machine_id), f"{S_SHARED}.jsonl")
    _grow(live, S_SHARED, cwd)
    b.cc_session(S_SHARED_2, "longpathsecondword", cwd=b.cwd("t"))
    b.sync()
    bundle = tmp_path / "b2.cebundle"
    b.export(bundle)
    _, manifest = bundle_manifest(bundle)
    offsets = {Path(e["path"]).name: e["offset"] for e in manifest["files"]}
    assert offsets.get(f"{S_SHARED}.jsonl", 0) > 0, f"bundle 2 has no incremental part: {offsets}"
    assert offsets.get(f"{S_SHARED_2}.jsonl") == 0, offsets
    return a, b, bundle, Path(_plain(copy))


def _assert_rest_applied(a: Machine, b: Machine) -> None:
    assert _files_named(a.foreign(b.machine_id), f"{S_SHARED_2}.jsonl"), "the other session was not imported"


def test_r4_an_incremental_import_onto_a_read_only_copy_warns_and_applies_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machines_cleanup: None
) -> None:
    # The rule allows a warning or a BundleError with a reason; either way the
    # text shows no \\?\ and the other files of the bundle are applied.
    from backend import machines

    a, b, bundle, copy = _r4_world(tmp_path, monkeypatch)
    before = tree_ext(copy.parent)[copy.name]
    _read_only(copy)
    try:
        try:
            result = a.import_(bundle)
        except machines.BundleError as exc:
            assert exc.reason, "a BundleError needs a reason"
            assert not _shows_prefix(str(exc)), str(exc)
        else:
            _assert_named_without_prefix(result.warnings, S_SHARED)
    finally:
        _writable(copy)

    assert tree_ext(copy.parent)[copy.name] == before, "the failed append changed the copy"
    _assert_rest_applied(a, b)


def test_r4_the_import_route_answers_a_failed_append_without_a_500(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machines_cleanup: None
) -> None:
    from fastapi.testclient import TestClient

    from backend.main import app

    a, b, bundle, copy = _r4_world(tmp_path, monkeypatch)
    _read_only(copy)
    try:
        a.activate()
        with open(bundle, "rb") as fh:
            r = TestClient(app, raise_server_exceptions=False).post(
                "/api/machines/import", files={"file": ("b2.cebundle", fh)}, headers=H_MACHINES
            )
    finally:
        _writable(copy)

    assert r.status_code in (200, 400), f"{r.status_code}: {r.text}"
    assert not _shows_prefix(r.text), r.text
    if r.status_code == 200:
        assert [w for w in r.json()["warnings"] if S_SHARED in w], r.json()
    else:
        assert r.json()["detail"]["reason"], r.json()
    _assert_rest_applied(a, b)
