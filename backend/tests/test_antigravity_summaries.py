"""G2 (#170): the Antigravity summary reader and the shared private-copy reader.

Plan v5 A3, A5, §3.3, §6. The interface (G1-G2 brief):

- ``backend/sqlite_private_copy.py``: the copy, check, and read logic of
  ``backend/codex/state_db.py``, with the file name, the query, the time
  limit, and the log label as parameters. It copies the ``-wal`` file too.
  ``backend.codex.state_db.read_threads`` calls it; Codex behavior does not
  change (its own tests stay unchanged).
- ``backend.antigravity.summaries.read_summaries(home) -> SummaryRead``:
  ``rows`` (conversation id -> row, ``None`` after a fallback) and
  ``warnings`` (one per fallback, with no path, title, or id).
  - A row holds the columns ``COLUMNS`` below, except that ``workspace_uris``
    becomes ``workspaces`` (local paths; a bad value gives ``[]``). A missing
    column is ``None``. ``raw_summary`` is never read.
  - A row is kept only when its ``app_data_dir`` is the home folder's name,
    or empty (A5).
  - ``conversation_parents`` fills an empty ``parent_conversation_id``.
  - It reads the home's database only through the shared private-copy
    reader: ``sqlite3.connect`` never gets a path inside a home, and no file
    of the home changes (plan §6).

Every test that needs the coder's code is a strict xfail until G2 lands.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import json
import logging
import os
import sqlite3
import subprocess
import sys
import tempfile
import traceback
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from backend.tests import antigravity_fake as af

COLUMNS = (
    "conversation_id", "title", "preview", "step_count", "last_modified_time", "workspace_uris",
    "status", "source", "project_id", "agent_name", "parent_conversation_id", "nesting_depth",
    "battle_id", "winning_conversation_id", "app_data_dir",
)
ROW_KEYS = (*(c for c in COLUMNS if c != "workspace_uris"), "workspaces")
DB = "conversation_summaries.db"
SHARED = "sqlite_private_copy.py"
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_WRITE_VERBS = {
    "insert", "update", "delete", "replace", "create", "drop", "alter",
    "vacuum", "attach", "detach", "reindex", "analyze",
}


def _cid(n: int) -> str:
    return f"a6000000-0000-4000-8000-{0xE00 + n:012x}"


# ---------------------------------------------------------------------------
# The guard: an audit hook on sqlite3.connect and open, plus a SQL trace
# ---------------------------------------------------------------------------


class _Guard:
    def __init__(self) -> None:
        self.active = False
        self.homes: list[str] = []
        self.connects: list[tuple[str, list[str]]] = []  # (database path, files on the stack)
        self.opens: list[tuple[str, Any, Any]] = []
        self.sql: list[str] = []
        self.traced = 0
        self.errors: list[str] = []

    def reset(self, homes: list[Path]) -> None:
        self.homes = [os.path.realpath(h) for h in homes]
        self.connects, self.opens, self.sql, self.errors = [], [], [], []
        self.traced = 0

    def inside(self, name: str) -> bool:
        real = os.path.realpath(name)
        return any(real == h or real.startswith(h + os.sep) for h in self.homes)


_G = _Guard()
_HOOKED = False


def _db_path(database: Any) -> str:
    db = os.fsdecode(database)
    if db.startswith("file:"):
        return urllib.request.url2pathname(urllib.parse.urlparse(db).path)
    return db


def _audit(event: str, args: tuple[Any, ...]) -> None:
    g = _G
    if not g.active:
        return
    try:
        if event == "sqlite3.connect":
            stack = [frame.filename for frame in traceback.extract_stack()]
            g.connects.append((_db_path(args[0]), stack))
        elif event == "open":
            path, mode, flags = args
            if isinstance(path, int):
                return
            name = os.fsdecode(path)
            if g.inside(name):
                g.opens.append((name, mode, flags))
    except Exception as exc:  # noqa: BLE001 - an audit hook must never break the code under test
        g.errors.append(repr(exc))


@contextlib.contextmanager
def guarded(*homes: Path) -> Iterator[_Guard]:
    """Record every ``sqlite3.connect`` path and stack, every open inside the homes, and the SQL."""
    global _HOOKED
    if not _HOOKED:
        sys.addaudithook(_audit)  # audit hooks cannot be removed; _G.active gates it
        _HOOKED = True
    real_connect = sqlite3.connect

    def traced_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        conn = real_connect(*args, **kwargs)
        conn.set_trace_callback(_G.sql.append)
        _G.traced += 1
        return conn

    _G.reset(list(homes))
    sqlite3.connect = traced_connect
    _G.active = True
    try:
        yield _G
    finally:
        _G.active = False
        sqlite3.connect = real_connect


def assert_home_rules(g: _Guard) -> None:
    """Plan §6: SQLite never gets a path inside a home; no home file is opened to write, no ``-shm``."""
    assert g.errors == [], g.errors
    inside = [os.path.basename(db) for db, _ in g.connects if db != ":memory:" and g.inside(db)]
    assert inside == [], f"sqlite3.connect got a path inside a home: {inside}"
    for name, mode, flags in g.opens:
        base = os.path.basename(name)
        writes = (isinstance(flags, int) and flags & _WRITE_FLAGS) or (
            isinstance(mode, str) and set(mode) & set("wax+")
        )
        assert not writes, f"opened {base} in a home for writing (mode={mode!r})"
        assert not base.endswith("-shm"), f"opened {base} in a home"


def through_shared_reader(stack: list[str]) -> bool:
    return any(Path(f).name == SHARED and Path(f).parent.name == "backend" for f in stack)


def snapshot(root: Path) -> dict[str, Any]:
    """Every folder and file under root, with size, mtime, and content hash (plan §6, GPT 8)."""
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
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def sys_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty temp folder of its own, so a test can see a leftover private copy."""
    folder = tmp_path / "systmp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture(autouse=True)
def _relaxed_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    """A loaded runner must not turn a test of another rule into a deadline fallback
    (as the root conftest does for Codex). Only when the coder's module has ``DEADLINE_S``."""
    try:
        from backend.antigravity import summaries
    except ImportError:
        return
    if hasattr(summaries, "DEADLINE_S"):
        monkeypatch.setattr(summaries, "DEADLINE_S", 5.0)


@pytest.fixture
def gemini(tmp_path: Path) -> Path:
    return tmp_path / "gemini"


@pytest.fixture
def cli(gemini: Path) -> Path:
    return af.build_antigravity_home(gemini, "cli")


@pytest.fixture
def desktop(gemini: Path) -> Path:
    return af.build_antigravity_home(gemini, "desktop")


def read(home: Path) -> tuple[Any, _Guard]:
    from backend.antigravity import summaries

    with guarded(home) as g:
        result = summaries.read_summaries(home)
    assert_home_rules(g)
    return result, g


def rows_of(home: Path) -> dict[str, dict[str, Any]]:
    result, _ = read(home)
    assert result.warnings == [], result.warnings
    assert result.rows is not None
    return result.rows


def want(row: dict[str, Any]) -> dict[str, Any]:
    """The expected reader row of a fake summary row."""
    out = {c: row[c] for c in COLUMNS if c != "workspace_uris"}
    uris = json.loads(row["workspace_uris"]) if row["workspace_uris"] else []
    out["workspaces"] = [Path(urllib.parse.unquote(u.removeprefix("file://"))) for u in uris]
    return out


def got(row: dict[str, Any]) -> dict[str, Any]:
    """A reader row, with its workspaces as ``Path`` (a Windows reader may decode to backslashes)."""
    out = {k: row[k] for k in ROW_KEYS}
    assert isinstance(out["workspaces"], list) and all(isinstance(w, str) for w in out["workspaces"]), out
    out["workspaces"] = [Path(w) for w in out["workspaces"]]
    return out


def a_row(conv: str, app_data_dir: str, **over: Any) -> dict[str, Any]:
    at = af._t("2026-12-17", "11:00:00")
    lines: list[dict[str, Any] | str] = [af.user_input(0, at, "Name a herb."), af.planner(1, at, content="Basil.")]
    row = af.summary_row(conv, lines, app_data_dir=app_data_dir, workspace=af.CLI_WORK, project_id=af.CLI_PROJECT)
    return {**row, **over}


def backend_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name.startswith("backend") and r.levelno >= logging.WARNING]


# ---------------------------------------------------------------------------
# The fake's G2 helpers (no coder code): the cases they build are real
# ---------------------------------------------------------------------------


def test_the_wal_writer_leaves_its_rows_and_table_only_in_the_wal(cli: Path, tmp_path: Path) -> None:
    """Guards the WAL test: a copy of the main file alone must miss the row and the table."""
    with contextlib.closing(sqlite3.connect(cli / DB)) as conn, conn:
        conn.execute("DROP TABLE conversation_parents")
    conn.close()
    writer = af.wal_writer(cli)
    try:
        af.add_summary_rows(writer, [a_row(_cid(1), af.HOME_NAMES["cli"])])
        af.write_parent_links(writer, {_cid(1): af.PLAIN})
        assert (cli / f"{DB}-wal").stat().st_size > 32
        alone = tmp_path / "main-only.db"
        alone.write_bytes((cli / DB).read_bytes())
        c = sqlite3.connect(alone)
        try:
            ids = {r[0] for r in c.execute("SELECT conversation_id FROM conversation_summaries")}
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        finally:
            c.close()
        assert _cid(1) not in ids and af.PLAIN in ids
        assert "conversation_parents" not in tables
    finally:
        writer.close()


def test_the_older_schema_helper_writes_only_the_given_columns(tmp_path: Path) -> None:
    home = tmp_path / "antigravity-cli"
    cols = ("conversation_id", "title", "app_data_dir")
    af.write_summaries_db_with_columns(home, [a_row(_cid(2), "antigravity-cli")], cols)
    c = sqlite3.connect(home / DB)
    try:
        assert tuple(r[1] for r in c.execute("PRAGMA table_info(conversation_summaries)")) == cols
    finally:
        c.close()


# ---------------------------------------------------------------------------
# Rows and columns
# ---------------------------------------------------------------------------


def test_cli_home_rows_have_every_column_and_the_home_is_unchanged(cli: Path, sys_tmp: Path) -> None:
    before = snapshot(cli)
    rows = rows_of(cli)
    assert snapshot(cli) == before
    assert not (cli / f"{DB}-wal").exists() and not (cli / f"{DB}-shm").exists()
    assert list(sys_tmp.iterdir()) == [], "a private copy stayed in the temp folder"

    fake = {r["conversation_id"]: r for r in af.cli_rows(cli)}
    assert set(rows) == set(af.ALL_CLI) - {af.CLEANED} == set(fake)
    for conv, row in rows.items():
        assert got(row) == want(fake[conv]), conv
        assert "raw_summary" not in row
    assert rows[af.CHILD]["parent_conversation_id"] == af.PARENT
    assert rows[af.CHILD]["nesting_depth"] == 1 and rows[af.CHILD]["agent_name"] == "self"
    assert rows[af.PLAIN]["step_count"] == 2
    assert got(rows[af.PLAIN])["workspaces"] == [Path(af.CLI_WORK)]


def test_desktop_home_keeps_only_its_own_rows_not_the_cli_rows_it_lists(desktop: Path) -> None:
    """A5: the desktop database lists the CLI's conversations with app_data_dir "antigravity-cli"."""
    rows = rows_of(desktop)
    assert set(rows) == set(af.ALL_DESKTOP)
    assert {r["app_data_dir"] for r in rows.values()} == {"antigravity"}
    assert got(rows[af.DESKTOP_PARENT])["workspaces"] == [Path(af.DESKTOP_WORK)]
    assert rows[af.NO_WORKSPACE]["workspaces"] == []
    assert rows[af.NO_WORKSPACE]["title"] == "Empty Orchard Folder"
    assert rows[af.NO_WORKSPACE]["project_id"] == af.NO_PROJECT
    assert rows[af.DESKTOP_CHILD]["parent_conversation_id"] == af.DESKTOP_PARENT


def test_an_empty_app_data_dir_is_kept_and_a_row_of_another_home_is_dropped(desktop: Path) -> None:
    af.add_summary_rows(desktop, [
        a_row(_cid(3), ""),
        a_row(_cid(4), "antigravity-ide"),
        a_row(_cid(5), "antigravity-cli"),
        a_row(_cid(6), "Antigravity"),  # the name differs in case: another home
    ])
    rows = rows_of(desktop)
    assert set(rows) == {*af.ALL_DESKTOP, _cid(3)}
    assert rows[_cid(3)]["app_data_dir"] == ""


def test_the_older_ide_home_keeps_the_rows_named_after_it(gemini: Path) -> None:
    home = gemini / "antigravity-ide"
    af.write_summaries_db(home, [
        a_row(_cid(7), "antigravity-ide"), a_row(_cid(8), "antigravity"), a_row(_cid(9), "antigravity-cli"),
    ])
    assert set(rows_of(home)) == {_cid(7)}


def test_a_row_and_a_parent_table_only_in_the_wal_are_read_and_the_home_is_unchanged(cli: Path) -> None:
    """§3.3: a copy without the -wal file missed the conversation_parents table."""
    with contextlib.closing(sqlite3.connect(cli / DB)) as conn, conn:
        conn.execute("DROP TABLE conversation_parents")
    conn.close()
    writer = af.wal_writer(cli)
    try:
        af.add_summary_rows(writer, [a_row(_cid(10), "antigravity-cli", parent_conversation_id="")])
        af.write_parent_links(writer, {_cid(10): af.PLAIN})
        assert (cli / f"{DB}-wal").stat().st_size > 32
        before = snapshot(cli)
        result, g = read(cli)
        after = snapshot(cli)
    finally:
        writer.close()
    assert after == before
    assert result.warnings == [] and result.rows is not None
    assert _cid(10) in result.rows
    assert result.rows[_cid(10)]["parent_conversation_id"] == af.PLAIN
    assert len(result.rows) == len(af.ALL_CLI)  # the ten of the main file and the one in the WAL
    assert not any(n.endswith("-shm") for n, _, _ in g.opens)


def test_conversation_parents_fills_only_an_empty_parent(cli: Path) -> None:
    af.add_summary_rows(cli, [
        a_row(_cid(11), "antigravity-cli", parent_conversation_id=""),
        a_row(_cid(12), "antigravity-cli", parent_conversation_id=af.TOOLS),
    ])
    af.write_parent_links(cli, {_cid(11): af.PLAIN, _cid(12): af.FAILED, af.CHILD: af.LONG, _cid(13): af.PLAIN})
    rows = rows_of(cli)
    assert rows[_cid(11)]["parent_conversation_id"] == af.PLAIN
    assert rows[_cid(12)]["parent_conversation_id"] == af.TOOLS
    assert rows[af.CHILD]["parent_conversation_id"] == af.PARENT
    assert rows[af.PLAIN]["parent_conversation_id"] == ""
    assert _cid(13) not in rows, "a link alone makes no row"


def test_a_missing_conversation_parents_table_is_no_error(cli: Path) -> None:
    with contextlib.closing(sqlite3.connect(cli / DB)) as conn, conn:
        conn.execute("DROP TABLE conversation_parents")
    conn.close()
    rows = rows_of(cli)
    assert len(rows) == len(af.ALL_CLI) - 1
    assert rows[af.CHILD]["parent_conversation_id"] == af.PARENT


def test_a_missing_column_is_none_and_the_other_columns_are_read(tmp_path: Path) -> None:
    home = tmp_path / "antigravity-cli"
    gone = ("status", "source", "agent_name", "nesting_depth", "battle_id", "winning_conversation_id")
    kept = tuple(c for c in COLUMNS if c not in gone)
    row = a_row(_cid(14), "antigravity-cli", title="Herbs")
    af.write_summaries_db_with_columns(home, [row], kept)
    rows = rows_of(home)
    assert set(rows) == {_cid(14)}
    for col in gone:
        assert rows[_cid(14)][col] is None, col
    expect = want(row)
    assert {k: got(rows[_cid(14)])[k] for k in ROW_KEYS if k not in gone} == {
        k: expect[k] for k in ROW_KEYS if k not in gone
    }


def test_a_missing_app_data_dir_column_keeps_the_rows(tmp_path: Path) -> None:
    """An older schema without ``app_data_dir``: the value is None, which is empty, so the row stays."""
    home = tmp_path / "antigravity"
    kept = tuple(c for c in COLUMNS if c != "app_data_dir")
    af.write_summaries_db_with_columns(home, [a_row(_cid(15), "x"), a_row(_cid(16), "y")], kept)
    rows = rows_of(home)
    assert set(rows) == {_cid(15), _cid(16)}
    assert rows[_cid(15)]["app_data_dir"] is None


GOOD_URIS = [
    ('["file:///home/fixture/my%20garden"]', ["/home/fixture/my garden"]),
    ('["file:///home/fixture/a", "file:///home/fixture/b"]', ["/home/fixture/a", "/home/fixture/b"]),
    ("[]", []),
    ("", []),
]
BAD_URIS = ["not json", "[", "null", "42", '{"file:///home/fixture/a": 1}']


@pytest.mark.parametrize(("value", "paths"), GOOD_URIS, ids=["pct", "two", "empty-list", "empty"])
def test_workspace_uris_become_local_paths(tmp_path: Path, value: str, paths: list[str]) -> None:
    home = tmp_path / "antigravity-cli"
    af.write_summaries_db(home, [a_row(_cid(17), "antigravity-cli", workspace_uris=value)])
    assert got(rows_of(home)[_cid(17)])["workspaces"] == [Path(p) for p in paths]


@pytest.mark.parametrize("value", BAD_URIS, ids=["text", "cut", "null", "num", "obj"])
def test_a_bad_workspace_uris_value_gives_an_empty_list(tmp_path: Path, value: str) -> None:
    home = tmp_path / "antigravity-cli"
    af.write_summaries_db(home, [a_row(_cid(18), "antigravity-cli", workspace_uris=value),
                                 a_row(_cid(19), "antigravity-cli")])
    rows = rows_of(home)
    assert rows[_cid(18)]["workspaces"] == []
    assert got(rows[_cid(19)])["workspaces"] == [Path(af.CLI_WORK)], "one bad row spoils no other row"


def test_raw_summary_is_never_read_and_the_copy_is_only_read(cli: Path) -> None:
    result, g = read(cli)
    assert result.rows
    assert g.traced >= 1, "open the copy with sqlite3.connect from the sqlite3 module"
    stmts = [s.strip().lower() for s in g.sql if s.strip()]
    assert not any("raw_summary" in s for s in stmts), stmts
    assert not any("select *" in " ".join(s.split()) for s in stmts), stmts
    writes = [s for s in stmts if s.split()[0] in _WRITE_VERBS]
    assert writes == [], f"the read sent SQL that writes: {writes!r}"
    for row in result.rows.values():
        assert "raw_summary" not in row
        assert not any(isinstance(v, bytes | bytearray | memoryview) for v in row.values()), row


# ---------------------------------------------------------------------------
# Privacy and the home (plan §6): only the shared private-copy reader opens SQLite
# ---------------------------------------------------------------------------


def test_sqlite_only_sees_a_private_copy_made_by_the_shared_reader(desktop: Path, sys_tmp: Path) -> None:
    importlib.import_module("backend.sqlite_private_copy")
    before = snapshot(desktop.parent)
    result, g = read(desktop)
    assert result.rows
    assert g.connects, "the guard saw no sqlite3.connect (it did not check the read)"
    assert all(through_shared_reader(stack) for _, stack in g.connects), [db for db, _ in g.connects]
    assert snapshot(desktop.parent) == before
    assert list(sys_tmp.iterdir()) == [], "a private copy stayed in the temp folder"
    # The guard catches the read that the plan forbids.
    with guarded(desktop) as g2:
        sqlite3.connect(f"file:{(desktop / DB).as_posix()}?mode=ro", uri=True).close()
    assert any(g2.inside(db) for db, _ in g2.connects)


def test_the_codex_reader_uses_the_shared_private_copy_reader(tmp_path: Path) -> None:
    from backend.codex import state_db
    from backend.tests.codex_fake import ALL_THREADS, build_codex_home

    importlib.import_module("backend.sqlite_private_copy")
    home = build_codex_home(tmp_path / "codex")
    before = snapshot(home)
    with guarded(home) as g:
        result = state_db.read_threads(home)
    assert_home_rules(g)
    assert result.rows is not None and set(result.rows) <= set(ALL_THREADS)
    assert g.connects
    assert all(through_shared_reader(stack) for _, stack in g.connects)
    assert snapshot(home) == before


@pytest.mark.parametrize("case", ["garbage", "journal"], ids=["garbage", "journal"])
def test_a_fallback_gives_no_rows_and_one_warning_with_no_path_title_or_id(
    tmp_path: Path, case: str, caplog: pytest.LogCaptureFixture
) -> None:
    home = tmp_path / "MRKUSER" / "antigravity-cli"
    if case == "garbage":
        home.mkdir(parents=True)
        (home / DB).write_bytes(b"MRKNOTADB " * 600)
    else:
        af.write_summaries_db(home, [a_row(_cid(20), "antigravity-cli", title="MRKTITLE")])
        (home / f"{DB}-journal").write_bytes(b"\xd9\xd5\x05\xf9\x20\xa1\x63\xd7" + b"\0" * 504)
    before = snapshot(home)
    caplog.set_level(logging.WARNING)
    result, _ = read(home)
    assert snapshot(home) == before
    assert result.rows is None
    assert len(result.warnings) == 1, result.warnings
    for text in (*result.warnings, *backend_warnings(caplog)):
        assert "MRK" not in text and str(tmp_path) not in text and tmp_path.as_posix() not in text, text
        assert _cid(20) not in text, text


def test_a_home_without_a_summary_db_creates_none_and_has_no_rows(cli: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The brief leaves open whether this is a fallback: only no rows, no new file, and no path."""
    (cli / DB).unlink()
    before = snapshot(cli)
    caplog.set_level(logging.WARNING)
    result, _ = read(cli)
    assert snapshot(cli) == before, "the read made a file in the home"
    assert not result.rows
    assert len(result.warnings) <= 1
    for text in (*result.warnings, *backend_warnings(caplog)):
        assert str(cli) not in text and cli.as_posix() not in text, text


def test_the_new_modules_stay_in_the_mcp_closure() -> None:
    """MCP closure: only the standard library, orjson, and backend modules (no FastAPI, watchdog, ...)."""
    importlib.import_module("backend.antigravity.summaries")
    importlib.import_module("backend.sqlite_private_copy")
    code = (
        "import sys, backend.antigravity.summaries, backend.sqlite_private_copy\n"
        "bad = {'fastapi', 'starlette', 'uvicorn', 'weasyprint', 'mitmproxy', 'watchdog', 'playwright', 'click'}\n"
        "print(sorted({m.split('.')[0] for m in sys.modules} & bad))\n"
    )
    root = Path(__file__).resolve().parents[2]
    out = subprocess.run([sys.executable, "-c", code], check=False, cwd=root, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]", out.stdout
