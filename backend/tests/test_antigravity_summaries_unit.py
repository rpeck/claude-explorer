"""#170 G2: unit tests of ``backend/antigravity/summaries.py`` and the shared private-copy reader.

The data comes from ``backend.tests.antigravity_fake``; no test reads a real ``~/.gemini``.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.request import url2pathname

import pytest

from backend.antigravity import summaries
from backend.antigravity.summaries import read_summaries, workspaces
from backend.tests import antigravity_fake as af

ROW_KEYS = {*summaries.COLUMNS} - {"workspace_uris"} | {"workspaces"}


@pytest.fixture
def system_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "system-tmp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture
def gemini(tmp_path: Path, system_tmp: Path) -> Path:
    root = tmp_path / "gemini"
    af.build_antigravity_home(root, "cli")
    af.build_antigravity_home(root, "desktop")
    return root


def _hashes(root: Path) -> dict[str, tuple[int, int, str]]:
    return {
        p.relative_to(root).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
        for p in sorted(root.rglob("*")) if p.is_file()
    }


def _db(home: Path) -> sqlite3.Connection:
    return sqlite3.connect(home / summaries.SUMMARY_DB, isolation_level=None)


def test_the_cli_home_gives_its_rows_with_the_known_columns(gemini: Path, system_tmp: Path) -> None:
    home = gemini / "antigravity-cli"
    read = read_summaries(home)
    assert read.warnings == []
    assert read.rows is not None
    assert set(read.rows) == {r["conversation_id"] for r in af.cli_rows(home)}
    assert af.CLEANED not in read.rows and af.SUMMARY_ONLY in read.rows
    for row in read.rows.values():
        assert set(row) == ROW_KEYS  # raw_summary is never read
    # The reader turns the file URI into a native path (backslashes on Windows).
    assert read.rows[af.PLAIN]["workspaces"] == [url2pathname(af.CLI_WORK)]
    assert read.rows[af.CHILD]["parent_conversation_id"] == af.PARENT
    assert read.rows[af.CHILD]["nesting_depth"] == 1
    assert list(system_tmp.iterdir()) == [], "the private temp folder must be removed"


def test_a_home_keeps_only_its_own_home(gemini: Path) -> None:
    home = gemini / "antigravity"
    own = read_summaries(home).rows
    everything = read_summaries(home, all_homes=True).rows
    assert own is not None and everything is not None
    assert set(own) == set(af.ALL_DESKTOP)
    assert len(everything) == len(af.ALL_DESKTOP) + len(af.cli_rows(gemini / "antigravity-cli"))
    assert own[af.NO_WORKSPACE]["workspaces"] == []


def test_an_empty_app_data_dir_is_this_homes_row(gemini: Path) -> None:
    home = gemini / "antigravity"
    with _db(home) as conn:
        conn.execute("UPDATE conversation_summaries SET app_data_dir = '' WHERE conversation_id = ?", (af.PLAIN,))
    conn.close()
    rows = read_summaries(home).rows
    assert rows is not None and af.PLAIN in rows and af.TOOLS not in rows


def test_conversation_parents_fills_only_an_empty_parent(gemini: Path) -> None:
    home = gemini / "antigravity-cli"
    conn = _db(home)
    conn.execute("INSERT INTO conversation_parents VALUES (?, ?)", (af.PLAIN, af.PARENT))
    conn.execute("INSERT INTO conversation_parents VALUES (?, ?)", (af.CHILD, af.TOOLS))
    conn.close()
    rows = read_summaries(home).rows
    assert rows is not None
    assert rows[af.PLAIN]["parent_conversation_id"] == af.PARENT
    assert rows[af.CHILD]["parent_conversation_id"] == af.PARENT  # the row's own value wins


def test_a_table_only_in_the_wal_is_read(gemini: Path) -> None:
    """The -wal file is copied too (plan §3.3): a row only in the WAL counts."""
    home = gemini / "antigravity-cli"
    writer = _db(home)
    try:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO conversation_parents VALUES (?, ?)", (af.PLAIN, af.PARENT))
        assert (home / f"{summaries.SUMMARY_DB}-wal").stat().st_size > 0
        rows = read_summaries(home).rows
    finally:
        writer.close()
    assert rows is not None and rows[af.PLAIN]["parent_conversation_id"] == af.PARENT


def test_missing_columns_and_tables_are_none(tmp_path: Path) -> None:
    home = tmp_path / "antigravity-cli"
    home.mkdir()
    conn = _db(home)
    conn.execute("CREATE TABLE conversation_summaries (conversation_id text, title text, future_column text)")
    conn.execute("INSERT INTO conversation_summaries VALUES ('c1', 'A title', 'x'), (NULL, 'no id', 'y')")
    conn.close()
    read = read_summaries(home)
    assert read.warnings == []
    assert read.rows is not None and set(read.rows) == {"c1"}
    row = read.rows["c1"]
    assert set(row) == ROW_KEYS
    assert row["title"] == "A title" and row["app_data_dir"] is None and row["workspaces"] == []
    assert row["parent_conversation_id"] is None


@pytest.mark.parametrize("case", ["missing", "damaged", "no_table", "no_id"], ids=["miss", "dmg", "notab", "noid"])
def test_a_fallback_has_no_rows_and_one_warning_without_a_path(
    tmp_path: Path, system_tmp: Path, case: str, caplog: pytest.LogCaptureFixture
) -> None:
    home = tmp_path / "SECRETHOME" / "antigravity-cli"
    home.mkdir(parents=True)
    db = home / summaries.SUMMARY_DB
    if case == "damaged":
        db.write_bytes(b"SQLite format 3\0" + b"\x07" * 4000)
    elif case != "missing":
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE other (x)" if case == "no_table" else "CREATE TABLE conversation_summaries (title)")
        conn.close()
    read = read_summaries(home)
    assert read.rows is None
    assert len(read.warnings) == 1
    logged = [r.getMessage() for r in caplog.records if r.name == "backend.antigravity.summaries"]
    assert len(logged) == 1
    for line in (*read.warnings, *logged):
        assert "SECRETHOME" not in line and str(home) not in line
    assert list(system_tmp.iterdir()) == []


def test_sqlite_never_gets_a_path_in_the_home_and_the_home_is_unchanged(
    gemini: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _hashes(gemini)
    real_connect = sqlite3.connect
    paths: list[str] = []

    def spy(database: Any, *args: Any, **kwargs: Any) -> Any:
        paths.append(os.fsdecode(database))
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", spy)
    for name in ("antigravity-cli", "antigravity"):
        assert read_summaries(gemini / name).rows is not None
    monkeypatch.setattr(sqlite3, "connect", real_connect)
    assert paths
    for path in paths:
        assert path.endswith("?mode=ro") and gemini.as_uri() not in path, path
    assert _hashes(gemini) == before


def test_workspaces_decodes_file_uris_and_drops_the_rest() -> None:
    local = "C:\\work\\a b" if sys.platform == "win32" else "/work/a b"
    uri = "file:///C:/work/a%20b" if sys.platform == "win32" else "file:///work/a%20b"
    assert workspaces(f'["{uri}", "vscode-remote://host/x", "file://server/share", 7]') == [local]
    for bad in ("", None, "not json", '{"a": 1}', "[", b"\xff", 12):
        assert workspaces(bad) == []


def test_the_shared_reader_names_no_unsafe_sqlite_flag() -> None:
    """The Codex rule (T12) moved with the code: no ``immutable``, ``readonly_shm``, or ``_winapi``."""
    from backend import sqlite_private_copy

    source = Path(sqlite_private_copy.__file__).read_text(encoding="utf-8")
    for word in ("immutable", "readonly_shm", "_winapi"):
        assert word not in source, word


def test_the_report_counts_a_fallback(tmp_path: Path, system_tmp: Path) -> None:
    from cli.antigravity_report import build_report, format_report

    home = tmp_path / "antigravity-cli"
    home.mkdir()
    (home / summaries.SUMMARY_DB).write_bytes(b"\0" * 1024)
    report = build_report([home])
    assert report["report_version"] == 3
    assert report["homes"][0]["summary_rows"] == {
        "own_home": 0, "other_homes": 0, "without_brain": 0,
        "brain_without_row": 0, "with_parent": 0, "fell_back": True,
    }
    assert "summary rows: not read" in format_report(report)


def _counts(own: int, other: int, no_brain: int, no_row: int, parent: int, fell_back: bool = False) -> dict[str, Any]:
    return {"own_home": own, "other_homes": other, "without_brain": no_brain,
            "brain_without_row": no_row, "with_parent": parent, "fell_back": fell_back}


def test_the_report_counts_the_summary_rows_of_the_fake_homes(gemini: Path, tmp_path: Path) -> None:
    from cli.antigravity_report import build_report, format_report

    empty = tmp_path / "empty-home"
    empty.mkdir()
    homes = [gemini / "antigravity-cli", gemini / "antigravity", gemini / "antigravity-ide", empty]
    report = build_report(homes)
    assert report["report_version"] == 3
    assert [h["summary_rows"] for h in report["homes"]] == [
        # CLI: CLEANED has no row, SUMMARY_ONLY has no brain/ folder, CHILD has a parent.
        _counts(10, 0, 1, 1, 1),
        # Desktop: its database lists the CLI's rows too (A5); they count only as other homes.
        _counts(4, 10, 0, 0, 1),
        _counts(0, 0, 0, 0, 0),  # a missing home
        _counts(0, 0, 0, 0, 0),  # a home with no summary database
    ]
    text = format_report(report)
    assert "summary rows: 10 of this home, 0 of other homes" in text
    assert "summary rows: 4 of this home, 10 of other homes" in text


def test_the_report_gives_sqlite_only_the_private_copy(
    gemini: Path, system_tmp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import urllib.parse
    import urllib.request

    from cli.antigravity_report import build_report

    before = _hashes(gemini)
    real_connect = sqlite3.connect
    paths: list[str] = []

    def spy(database: Any, *args: Any, **kwargs: Any) -> Any:
        paths.append(os.fsdecode(database))
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", spy)
    build_report([gemini / "antigravity-cli", gemini / "antigravity"])
    monkeypatch.setattr(sqlite3, "connect", real_connect)
    assert paths, "the report must read the summary database"
    for path in paths:
        assert path.startswith("file:") and path.endswith("?mode=ro"), path
        local = Path(urllib.request.url2pathname(urllib.parse.urlsplit(path).path))
        assert local.resolve().is_relative_to(system_tmp.resolve()), path
    assert _hashes(gemini) == before
    assert list(system_tmp.iterdir()) == []
