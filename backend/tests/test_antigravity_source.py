"""G4a (#170): Antigravity is the fifth source in the list, the viewer, search, and the copy.

Acceptance tests from the G4 brief ("G4a") and plan v5 (A1, A4, A5, A6, A10,
A13, A14, A15, §4.1, §6). They follow the Codex tests
(``backend/tests/test_codex_source.py``). Every test builds synthetic homes
with ``backend.tests.antigravity_fake``; nothing reads a real ``~/.gemini``.
``Path.home()`` is a temp folder, and the homes are ``~/.gemini/antigravity-cli``
(CLI) and ``~/.gemini/antigravity`` (desktop) inside it, plus a missing
``~/.gemini/antigravity-ide``.

The archive comes from G3's copier, called the way the adapter calls it:
``sync_home(home, archive, report)`` inside ``run_locked_pass`` with
``archive = <data_dir>/antigravity/<home_key(home)>``. The tests of
``archive_sync`` and ``run_archive_syncs`` use the adapter itself.

Interface (G4 brief):

- ``backend.sources.antigravity``: ``DESCRIPTOR``, the adapter,
  ``ANTIGRAVITY_PROJECTION_VERSION``. The registry order ends with
  ``CODEX``, ``ANTIGRAVITY``.
- Rows and details: ``source`` "ANTIGRAVITY", ``name`` (summary title, else
  the first user text, else "Antigravity conversation <id8>"),
  ``source_name`` (the title or None), ``source_home`` (``~/.gemini/<folder>``),
  ``source_home_abs``, the new ``source_interface`` ("CLI" or "desktop"),
  ``project_path`` (the first workspace, else the first ``@[<path>]``
  mention, else None), ``created_at``/``updated_at``, ``model``.

Every test that needs the coder's code is a strict xfail with the reason
"170 G4a coder". Before G4a they fail because the source id "ANTIGRAVITY" is
unknown (``KeyError`` from the registry, HTTP 422 from the routes, an empty
row set, or ``ModuleNotFoundError`` for ``backend.sources.antigravity``).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.tests import antigravity_fake as af
from backend.tests._platform_home import patch_home

SOURCE = "ANTIGRAVITY"
DESKTOP_UUID = "2b3c4d5e-6f70-4812-9a3b-4c5d6e7f8092"
OTHER_MACHINE = "0e000000-0000-4000-8000-0000000000a1"
DB = "conversation_summaries.db"


def _cid(n: int) -> str:
    return f"a6000000-0000-4000-8000-{0xE00 + n:012x}"


#: Only SYSTEM steps (a system message and a checkpoint), no summary row: hidden (A6).
NO_TURN = _cid(1)
#: A 0-byte transcript_full.jsonl, no summary row: hidden.
EMPTY = _cid(2)
#: Only a summary row, with step_count 0: hidden.
ZERO_ROW = _cid(3)
#: Two replies with two models: the row's model is the last reply's.
TWO_MODELS = _cid(4)
#: Only in another machine's archive folder.
OTHER_ONLY = _cid(5)

MODEL_A = "gemini-4-neon-low"
MODEL_B = "gemini-4-argon-high"
STEP_LOG_MISSING = "The step log of this conversation is not on disk."

VISIBLE_CLI = frozenset({*af.ALL_CLI, TWO_MODELS})
VISIBLE = VISIBLE_CLI | frozenset(af.ALL_DESKTOP)
HIDDEN = frozenset({NO_TURN, EMPTY, ZERO_ROW})

WATCH_PATTERNS = {"transcript_full.jsonl", "transcript.jsonl", "*.json", "*.md", "conversation_summaries.db*"}


def _t(day: str, hms: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{hms}+00:00")


def _real(path: str | Path) -> str:
    return os.path.realpath(path)


def _workspace(path: str) -> str:
    """A workspace path as the summary reader decodes it (``url2pathname`` differs on Windows)."""
    from backend.antigravity.summaries import workspaces

    return workspaces(json.dumps([f"file://{path}"]))[0]


def add_extra_cases(cli: Path) -> None:
    """The hidden cases and TWO_MODELS, in the CLI home."""
    t = _t("2026-12-17", "10:00:00")
    af.write_conversation(cli, NO_TURN, [
        af.system_message(0, t, "system", "Setup only."),
        af.step(1, "CHECKPOINT", "SYSTEM", "DONE", t, content="Checkpoint saved."),
    ], db=False)
    logs = af.system_dir(cli, EMPTY) / "logs"
    logs.mkdir(parents=True)
    (logs / "transcript_full.jsonl").write_bytes(b"")
    zero = af.summary_row(ZERO_ROW, [af.user_input(0, t, "Never sent.")], app_data_dir=af.HOME_NAMES["cli"],
                          workspace=af.CLI_WORK, project_id=af.CLI_PROJECT)
    zero["step_count"] = 0
    t2 = t + timedelta(minutes=1)
    lines: list[dict[str, Any] | str] = [
        af.user_input(0, t, "Answer twice: radish"),
        {**af.planner(1, t, content="radish one"), "model": MODEL_A},
        af.user_input(2, t2, "Again?"),
        {**af.planner(3, t2, content="radish two"), "model": MODEL_B},
    ]
    af.write_conversation(cli, TWO_MODELS, lines, db=False)
    two = af.summary_row(TWO_MODELS, lines, app_data_dir=af.HOME_NAMES["cli"], workspace=af.CLI_WORK,
                         project_id=af.CLI_PROJECT)
    af.add_summary_rows(cli, [zero, two])


def set_summary(home: Path, conv: str, **values: Any) -> None:
    cols = ", ".join(f"{k} = ?" for k in values)
    with contextlib.closing(sqlite3.connect(home / DB)) as conn, conn:
        conn.execute(f"UPDATE conversation_summaries SET {cols} WHERE conversation_id = ?", (*values.values(), conv))


def append_lines(home: Path, conv: str, lines: list[dict[str, Any]]) -> None:
    logs = af.system_dir(home, conv) / "logs"
    with open(logs / "transcript_full.jsonl", "ab") as fh:
        fh.write(af.encode_lines(lines))
    with open(logs / "transcript.jsonl", "ab") as fh:
        fh.write(af.encode_lines([af.short_form(x) for x in lines]))  # type: ignore[misc]


def tree(root: Path) -> dict[str, Any]:
    """Name, size, mtime, and content hash of every file and folder under ``root``."""
    out: dict[str, Any] = {}
    for path in sorted(root.rglob("*")):
        st = path.lstat()
        rel = path.relative_to(root).as_posix()
        out[rel] = ("dir", st.st_mtime_ns) if path.is_dir() else (
            st.st_size, st.st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
    return out


@dataclass
class AgEnv:
    home: Path
    gemini: Path
    cli: Path
    desktop: Path
    ide: Path
    data_dir: Path
    claude_dir: Path
    homes: list[Path] = field(default_factory=list)

    def store(self) -> Any:
        from backend.store import ConversationStore

        return ConversationStore(data_dir=self.data_dir, claude_dir=self.claude_dir)

    def use_homes(self, monkeypatch: pytest.MonkeyPatch, homes: list[Path]) -> None:
        from backend import config

        self.homes = list(homes)
        monkeypatch.setenv("CLAUDE_EXPLORER_ANTIGRAVITY_HOMES", os.pathsep.join(str(h) for h in homes))
        config.get_settings.cache_clear()

    def archive(self, home: Path) -> Path:
        from backend.archive_sync import home_key

        return self.data_dir / "antigravity" / home_key(home)

    def copy(self) -> None:
        """One G3 copier pass over every existing home, as the adapter makes it."""
        from backend import config
        from backend.antigravity.copier import sync_home
        from backend.archive_sync import SyncContext, run_locked_pass

        config.get_settings.cache_clear()
        ctx = SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=10)
        for h in self.homes:
            if not h.is_dir():
                continue
            archive = self.archive(h)
            report = run_locked_pass(ctx, source_home=h, archive_dir=archive,
                                     body=lambda r, h=h, a=archive: sync_home(h, a, r))
            assert report.skipped_reason is None, report.skipped_reason

    def adapter(self) -> Any:
        from backend.sources.registry import get_adapter

        return get_adapter(SOURCE, self.store())  # type: ignore[arg-type]

    def rows(self, **kwargs: Any) -> dict[str, Any]:
        rows = self.store().list_conversations(source=SOURCE, **kwargs)
        return {r.uuid: r for r in rows}


@pytest.fixture
def ag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[AgEnv]:
    from backend import config
    from backend import search_index as si
    from backend.store import invalidate_detail_dict_cache

    home = patch_home(monkeypatch, tmp_path / "home")
    home.mkdir()
    gemini = home / ".gemini"
    cli = af.build_antigravity_home(gemini, "cli")
    add_extra_cases(cli)
    desktop = af.build_antigravity_home(gemini, "desktop")
    data_dir = tmp_path / "explorer" / "conversations"
    data_dir.mkdir(parents=True)
    claude_dir = tmp_path / "claude"
    claude_dir.mkdir()
    systmp = tmp_path / "systmp"  # the private copies of the summary read
    systmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(systmp))
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLAUDE_DIR", str(claude_dir))
    monkeypatch.setattr(si, "default_index_path", lambda: tmp_path / "explorer" / "search-index.sqlite")
    si.reset_search_index_for_tests()
    env = AgEnv(home=home, gemini=gemini, cli=cli, desktop=desktop, ide=gemini / "antigravity-ide",
                data_dir=data_dir, claude_dir=claude_dir)
    env.use_homes(monkeypatch, [cli, desktop, env.ide])
    invalidate_detail_dict_cache()
    try:
        yield env
    finally:
        invalidate_detail_dict_cache()
        si.reset_search_index_for_tests()
        config.get_settings.cache_clear()


@pytest.fixture
def api() -> TestClient:
    from backend.main import app

    # No ``with``: the lifespan (watcher, index build) stays off.
    return TestClient(app)


def _desktop_conv(data_dir: Path, uuid: str = DESKTOP_UUID) -> Path:
    from backend.tests.builders import build_desktop_conv, write_desktop_conv

    return write_desktop_conv(data_dir, build_desktop_conv(uuid=uuid, name="Desktop chat", body="hello"))


# ---------------------------------------------------------------------------
# The fixture itself (no coder code)
# ---------------------------------------------------------------------------


def test_the_fixture_copies_both_homes_with_the_g3_copier(ag: AgEnv) -> None:
    ag.copy()
    for h, ids in ((ag.cli, VISIBLE_CLI | HIDDEN), (ag.desktop, frozenset(af.ALL_DESKTOP))):
        snaps = {p.stem for p in (ag.archive(h) / "conversations").glob("*.json")}
        assert snaps == ids, h.name
    assert not ag.ide.exists()
    # The desktop home's summary database lists the CLI rows; its archive has none of them.
    assert not (ag.archive(ag.desktop) / "conversations" / f"{af.PLAIN}.json").exists()


# ---------------------------------------------------------------------------
# The descriptor, the source id, and the registry
# Before G4a: ModuleNotFoundError (backend.sources.antigravity), or "ANTIGRAVITY" missing.
# ---------------------------------------------------------------------------


def test_the_antigravity_descriptor_has_the_brief_values() -> None:
    from backend.sources.antigravity import DESCRIPTOR

    assert DESCRIPTOR.id == SOURCE
    assert (DESCRIPTOR.label, DESCRIPTOR.short_label, DESCRIPTOR.assistant_label) == ("Antigravity",) * 3
    assert DESCRIPTOR.chronological is True
    assert DESCRIPTOR.has_projects is True
    assert DESCRIPTOR.has_archive_state is False
    assert DESCRIPTOR.has_organizations is False
    assert DESCRIPTOR.refetchable is False
    assert DESCRIPTOR.messages_change_in_place is True


def test_antigravity_is_registered_after_codex() -> None:
    from backend.sources.registry import get_descriptors, reset_for_tests

    reset_for_tests()
    assert [d.id for d in get_descriptors()] == ["CLAUDE_AI", "CLAUDE_CODE", "CLAUDE_COWORK", "CODEX", SOURCE]


def test_source_id_and_source_filter_include_antigravity() -> None:
    from typing import get_args

    from backend.sources.ids import SourceFilter, SourceId
    from backend.sources.registry import get_descriptors, reset_for_tests

    reset_for_tests()
    assert SOURCE in get_args(SourceId)
    assert SOURCE in get_args(SourceFilter)
    assert set(get_args(SourceId)) == {d.id for d in get_descriptors()}


def test_the_generated_sources_json_has_the_antigravity_entry_last() -> None:
    root = Path(__file__).resolve().parents[2]
    entries = json.loads((root / "frontend" / "src" / "lib" / "sources.generated.json").read_text("utf-8"))
    assert [e["id"] for e in entries][-2:] == ["CODEX", SOURCE]
    assert entries[-1] == {
        "id": SOURCE,
        "label": "Antigravity",
        "short_label": "Antigravity",
        "chronological": True,
        "has_projects": True,
        "has_archive_state": False,
        "has_organizations": False,
        "refetchable": False,
        "messages_change_in_place": True,
        "assistant_label": "Antigravity",
        "machine_folder": "antigravity",
    }


def test_the_projection_version_is_a_positive_int() -> None:
    from backend.sources.antigravity import ANTIGRAVITY_PROJECTION_VERSION

    assert isinstance(ANTIGRAVITY_PROJECTION_VERSION, int) and ANTIGRAVITY_PROJECTION_VERSION >= 1


# ---------------------------------------------------------------------------
# Watch roots (A14) and the copy (A10)
# Before G4a: KeyError from get_adapter("ANTIGRAVITY", ...), or no antigravity/ folder.
# ---------------------------------------------------------------------------


def test_there_is_one_watch_root_per_home_and_none_is_created(ag: AgEnv) -> None:
    roots = ag.adapter().watch_roots()

    assert sorted(_real(r.path) for r in roots) == sorted(_real(h) for h in ag.homes)
    for root in roots:
        assert root.create is False
        assert WATCH_PATTERNS <= set(root.patterns), root.patterns
    assert not ag.ide.exists()


def test_archive_sync_copies_every_home_into_its_own_archive_folder(ag: AgEnv) -> None:
    from backend import config
    from backend.archive_sync import SyncContext, SyncReport

    ctx = SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=10)
    report = ag.adapter().archive_sync(ctx)

    assert isinstance(report, SyncReport)  # one combined report
    assert report.wrote_any is True
    assert (ag.archive(ag.cli) / "conversations" / f"{af.PLAIN}.json").is_file()
    assert (ag.archive(ag.cli) / "transcripts" / f"{af.PLAIN}.jsonl").is_file()
    assert (ag.archive(ag.desktop) / "conversations" / f"{af.NO_WORKSPACE}.json").is_file()
    assert not ag.ide.exists()
    assert sorted(p.name for p in (ag.data_dir / "antigravity").iterdir()) == sorted(
        ag.archive(h).name for h in (ag.cli, ag.desktop))

    again = ag.adapter().archive_sync(ctx)
    assert again is not None and again.wrote_any is False


def test_run_archive_syncs_copies_antigravity(ag: AgEnv) -> None:
    from backend.write_gate import run_archive_syncs

    reports = run_archive_syncs(ag.store(), "cli", 10)

    assert any(r.wrote_any for r in reports)
    assert (ag.archive(ag.cli) / "conversations" / f"{af.PLAIN}.json").is_file()
    assert (ag.archive(ag.desktop) / "conversations" / f"{af.CANCELED}.json").is_file()


def test_missing_homes_are_harmless_and_are_not_created(ag: AgEnv, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend import config
    from backend.archive_sync import SyncContext
    from backend.write_gate import run_archive_syncs

    missing = [ag.home / "nowhere" / "antigravity-cli", ag.ide]
    ag.use_homes(monkeypatch, missing)
    ctx = SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=10)

    report = ag.adapter().archive_sync(ctx)
    run_archive_syncs(ag.store(), "watcher", 0)

    assert report is None or report.wrote_any is False
    assert not any(p.exists() for p in missing)
    assert not (ag.data_dir / "antigravity").exists() or not any((ag.data_dir / "antigravity").iterdir())
    assert ag.rows(show_archived=True) == {}


def test_the_copy_waits_for_a_repaired_config(ag: AgEnv) -> None:
    from backend.write_gate import run_archive_syncs

    cfg = ag.home / ".claude-explorer" / "config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text("{ this is not json", encoding="utf-8")
    reports = run_archive_syncs(ag.store(), "cli", 10)

    assert [r.skipped_reason for r in reports] == ["corrupt_config"]
    assert not (ag.data_dir / "antigravity").exists()

    cfg.write_text("{}", encoding="utf-8")
    run_archive_syncs(ag.store(), "cli", 10)
    assert (ag.archive(ag.cli) / "conversations" / f"{af.PLAIN}.json").is_file()


def test_the_copy_skips_while_the_cloud_sync_gate_is_closed_and_runs_after_the_opt_in(
    ag: AgEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend import config
    from backend.store import ConversationStore
    from backend.write_gate import run_archive_syncs

    (ag.home / "Dropbox").mkdir()
    data_dir = ag.home / "Dropbox" / "explorer" / "conversations"
    data_dir.mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    config.get_settings.cache_clear()
    store = ConversationStore(data_dir=data_dir, claude_dir=ag.claude_dir)

    reports = run_archive_syncs(store, "cli", 10)
    assert [r.skipped_reason for r in reports] == ["cloud_sync_gate"]
    assert not (data_dir / "antigravity").exists()

    cfg = ag.home / ".claude-explorer" / "config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"allow_writes_in_cloud_sync": _real(data_dir)}), encoding="utf-8")
    run_archive_syncs(store, "cli", 10)
    assert list((data_dir / "antigravity").glob(f"*/conversations/{af.PLAIN}.json"))


def test_a_full_copy_and_every_reader_change_no_file_in_the_homes(ag: AgEnv, api: TestClient) -> None:
    from backend.search import search_conversations
    from backend.write_gate import run_archive_syncs

    before = {h: tree(h) for h in (ag.cli, ag.desktop)}
    run_archive_syncs(ag.store(), "cli", 10)
    ag.rows(show_archived=True)
    for conv in sorted(VISIBLE):
        assert api.get(f"/api/conversations/{conv}").status_code == 200, conv
    api.get(f"/api/conversations/{af.TOOLS}/export/markdown")
    search_conversations(ag.store(), "lantern")

    assert {h: tree(h) for h in (ag.cli, ag.desktop)} == before
    assert not list(ag.cli.glob("*-wal")) and not list(ag.cli.glob("*-shm"))
    assert not ag.ide.exists()


# ---------------------------------------------------------------------------
# The readers read only the archive (A1)
# Before G4a: no Antigravity rows; KeyError; or HTTP 404.
# ---------------------------------------------------------------------------


def test_readers_read_only_the_archive_after_the_homes_are_gone(ag: AgEnv, api: TestClient) -> None:
    ag.copy()
    shutil.rmtree(ag.gemini)

    assert set(ag.rows(show_archived=True)) == VISIBLE
    r = api.get(f"/api/conversations/{af.TOOLS}")
    assert r.status_code == 200, r.text
    assert "It has **2** words." in json.dumps(r.json()["messages"])


def test_discover_gives_archive_files_one_per_conversation(ag: AgEnv) -> None:
    ag.copy()
    paths = list(ag.adapter().discover())
    stems = [p.stem for p in paths]

    assert len(stems) == len(set(stems))
    assert VISIBLE <= set(stems) <= VISIBLE | HIDDEN
    for p in paths:
        assert _real(p).startswith(_real(ag.data_dir / "antigravity") + os.sep), p


@pytest.mark.parametrize("b_first", [False, True], ids=["ab", "ba"])
def test_the_newest_copy_wins_across_two_homes(ag: AgEnv, monkeypatch: pytest.MonkeyPatch, b_first: bool) -> None:
    home_b = af.build_antigravity_home(ag.home / ".gemini-b", "cli")
    later = _t("2026-12-20", "08:00:00")
    append_lines(home_b, af.PLAIN, [af.user_input(2, later, "Again: lantern?"),
                                    af.planner(3, later, content="lantern again")])
    set_summary(home_b, af.PLAIN, title="Copy B", step_count=4,
                last_modified_time=af.row_time(later + timedelta(seconds=3)))
    ag.use_homes(monkeypatch, [home_b, ag.cli] if b_first else [ag.cli, home_b])
    ag.copy()

    rows = ag.store().list_conversations(source=SOURCE, show_archived=True)
    plain = [r for r in rows if r.uuid == af.PLAIN]
    assert len(plain) == 1
    assert plain[0].name == "Copy B"
    assert plain[0].source_home == "~/.gemini-b/antigravity-cli"
    assert len([r for r in rows if r.uuid == af.TOOLS]) == 1
    stems = [p.stem for p in ag.adapter().discover()]
    assert len(stems) == len(set(stems))


def test_this_machine_wins_and_other_machines_are_read(ag: AgEnv, api: TestClient) -> None:
    from backend.archive_sync import home_key

    ag.copy()
    other = ag.data_dir / "machines" / OTHER_MACHINE / "antigravity" / home_key(ag.cli)
    shutil.copytree(ag.archive(ag.cli), other)
    later = _t("2026-12-25", "08:00:00")
    with open(other / "transcripts" / f"{af.PLAIN}.jsonl", "ab") as fh:
        fh.write(af.encode_lines([af.user_input(2, later, "Other machine turn."),
                                  af.planner(3, later, content="Elsewhere.")]))
    for conv, title in ((af.PLAIN, "Other machine copy"), (OTHER_ONLY, "Only elsewhere")):
        snap = json.loads((other / "conversations" / f"{af.PLAIN}.json").read_bytes())
        snap["conversation_id"] = conv
        snap["summary"] = {**snap["summary"], "conversation_id": conv, "title": title,
                           "last_modified_time": af.row_time(later)}
        (other / "conversations" / f"{conv}.json").write_bytes(json.dumps(snap).encode())
    shutil.copyfile(other / "transcripts" / f"{af.PLAIN}.jsonl", other / "transcripts" / f"{OTHER_ONLY}.jsonl")

    rows = ag.rows(show_archived=True)
    assert rows[af.PLAIN].name == "Answer with one word: lantern"
    assert rows[af.PLAIN].source_home == "~/.gemini/antigravity-cli"
    assert rows[OTHER_ONLY].name == "Only elsewhere"
    assert len(ag.store().list_conversations(source=SOURCE, show_archived=True)) == len(VISIBLE) + 1
    assert "Other machine turn." not in json.dumps(api.get(f"/api/conversations/{af.PLAIN}").json()["messages"])


# ---------------------------------------------------------------------------
# Visibility (A6, guiding principle 1)
# Before G4a: no Antigravity rows (the store lists none).
# ---------------------------------------------------------------------------


def test_every_conversation_with_a_turn_is_in_the_list_and_no_other(ag: AgEnv) -> None:
    ag.copy()
    rows = ag.store().list_conversations(source=SOURCE, show_archived=True)

    assert sorted(r.uuid for r in rows) == sorted(VISIBLE)
    assert all(r.source == SOURCE for r in rows)
    assert all(r.has_branches is False for r in rows)
    assert not HIDDEN & {r.uuid for r in rows}


def test_cli_rows_are_not_doubled_through_the_desktop_home(ag: AgEnv) -> None:
    ag.copy()
    rows = ag.store().list_conversations(source=SOURCE, show_archived=True)
    uuids = [r.uuid for r in rows]

    assert len(uuids) == len(set(uuids))
    by = {r.uuid: r for r in rows}
    for conv in VISIBLE_CLI:
        assert (by[conv].source_interface, by[conv].source_home) == ("CLI", "~/.gemini/antigravity-cli"), conv
    for conv in af.ALL_DESKTOP:
        assert (by[conv].source_interface, by[conv].source_home) == ("desktop", "~/.gemini/antigravity"), conv


def test_a_summary_only_conversation_shows_with_the_step_log_notice(ag: AgEnv, api: TestClient) -> None:
    set_summary(ag.cli, af.SUMMARY_ONLY, title="Spring beds")
    ag.copy()
    row = ag.rows()[af.SUMMARY_ONLY]

    assert row.name == "Spring beds"
    assert row.source_name == "Spring beds"
    assert STEP_LOG_MISSING in row.notices
    assert row.project_path == _workspace(af.CLI_WORK)
    when = datetime.fromisoformat(af.summary_only_row()["last_modified_time"])
    assert row.created_at == when and row.updated_at == when

    r = api.get(f"/api/conversations/{af.SUMMARY_ONLY}")
    assert r.status_code == 200, r.text
    assert STEP_LOG_MISSING in r.json()["notices"]


def test_a_summary_only_conversation_without_a_title_still_has_a_name(ag: AgEnv) -> None:
    ag.copy()
    name = ag.rows()[af.SUMMARY_ONLY].name
    # The brief: "its name from the summary"; the title is empty, so the preview or the fallback.
    assert name in {"Plan the spring beds.", f"Antigravity conversation {af.SUMMARY_ONLY[:8]}"}


def test_only_the_summary_only_row_has_the_step_log_notice(ag: AgEnv) -> None:
    ag.copy()
    with_notice = {u for u, r in ag.rows().items() if STEP_LOG_MISSING in r.notices}
    assert with_notice == {af.SUMMARY_ONLY}


# ---------------------------------------------------------------------------
# List rows and their fields
# Before G4a: no Antigravity rows (KeyError on the dict), or no source_interface field.
# ---------------------------------------------------------------------------


def test_the_name_is_the_title_else_the_first_user_text_else_the_fallback(ag: AgEnv) -> None:
    ag.copy()
    rows = ag.rows()

    assert rows[af.NO_WORKSPACE].name == "Empty Orchard Folder"
    assert rows[af.DESKTOP_PARENT].name == "Orchard Tree Count"
    assert rows[af.PLAIN].name == "Answer with one word: lantern"
    assert rows[af.CLEANED].name == "Run 'pwd' and tell me the folder."  # no summary row ever
    assert rows[af.TIMEOUT].name == "Write a long poem about every vegetable in the garden."
    assert rows[af.CHILD].name == f"Antigravity conversation {af.CHILD[:8]}"  # no title, no user input
    assert rows[af.DESKTOP_CHILD].name == f"Antigravity conversation {af.DESKTOP_CHILD[:8]}"


def test_source_name_is_the_summary_title_or_none(ag: AgEnv) -> None:
    ag.copy()
    rows = ag.rows()

    assert rows[af.NO_WORKSPACE].source_name == "Empty Orchard Folder"
    assert rows[af.CANCELED].source_name == "Apple Grafting History"
    assert rows[af.PLAIN].source_name is None
    assert rows[af.CLEANED].source_name is None


def test_rows_carry_the_home_and_the_interface(ag: AgEnv) -> None:
    ag.copy()
    rows = ag.rows()

    cli, desk = rows[af.PLAIN], rows[af.CANCELED]
    assert (cli.source, cli.source_home, cli.source_interface) == (SOURCE, "~/.gemini/antigravity-cli", "CLI")
    assert cli.source_home_abs is not None and _real(cli.source_home_abs) == _real(ag.cli)
    assert (desk.source_home, desk.source_interface) == ("~/.gemini/antigravity", "desktop")
    assert desk.source_home_abs is not None and _real(desk.source_home_abs) == _real(ag.desktop)


def test_an_antigravity_ide_home_is_a_desktop_interface(ag: AgEnv, monkeypatch: pytest.MonkeyPatch) -> None:
    ide = ag.ide
    shutil.copytree(ag.desktop, ide)
    (ide / DB).unlink()
    af.write_summaries_db(ide, [af.summary_row(af.CANCELED, af.case_lines(ide, af.CANCELED), app_data_dir="antigravity-ide",
                                               workspace=None, project_id=af.NO_PROJECT, title="IDE grafting")])
    ag.use_homes(monkeypatch, [ide])
    ag.copy()

    row = ag.rows()[af.CANCELED]
    assert (row.source_interface, row.source_home, row.name) == ("desktop", "~/.gemini/antigravity-ide", "IDE grafting")


def test_the_project_path_is_the_workspace_else_the_mention_else_none(ag: AgEnv) -> None:
    ag.copy()
    rows = ag.rows()

    assert rows[af.TOOLS].project_path == _workspace(af.CLI_WORK)
    assert rows[af.DESKTOP_PARENT].project_path == _workspace(af.DESKTOP_WORK)
    assert rows[af.NO_WORKSPACE].project_path == af.DESKTOP_WORK  # the @[<path>] mention
    assert rows[af.CANCELED].project_path is None
    assert rows[af.CLEANED].project_path is None  # no row, no mention


def test_times_come_from_the_steps(ag: AgEnv) -> None:
    ag.copy()
    rows = ag.rows()

    t = _t("2026-12-17", "09:05:00")
    assert rows[af.TOOLS].created_at == t
    assert rows[af.TOOLS].updated_at == t + timedelta(seconds=11)
    assert rows[af.PLAIN].created_at == _t("2026-12-17", "09:00:00")


def test_the_model_is_the_last_replys_model(ag: AgEnv) -> None:
    ag.copy()
    rows = ag.rows()

    assert rows[TWO_MODELS].model == MODEL_B
    assert rows[af.PLAIN].model == af.MODEL


def test_the_list_row_and_the_detail_agree(ag: AgEnv, api: TestClient) -> None:
    ag.copy()
    for conv in (af.PLAIN, af.TOOLS, af.DESKTOP_PARENT):
        row = ag.rows()[conv]
        detail = api.get(f"/api/conversations/{conv}").json()
        assert row.message_count == detail["message_count"] == len(detail["messages"]), conv
        assert row.human_message_count == sum(m["sender"] == "human" for m in detail["messages"]), conv


def test_the_list_route_accepts_the_source_and_its_rows_carry_the_interface(ag: AgEnv, api: TestClient) -> None:
    ag.copy()
    r = api.get("/api/conversations", params={"source": SOURCE})

    assert r.status_code == 200, r.text
    by = {row["uuid"]: row for row in r.json()}
    assert {row["source"] for row in by.values()} == {SOURCE}
    assert set(by) == VISIBLE
    assert by[af.PLAIN]["source_interface"] == "CLI"
    assert by[af.CANCELED]["source_interface"] == "desktop"


def test_the_source_filter_returns_only_antigravity(ag: AgEnv) -> None:
    _desktop_conv(ag.data_dir)
    ag.copy()
    store = ag.store()

    assert {r.source for r in store.list_conversations(source=SOURCE)} == {SOURCE}
    assert not VISIBLE & {r.uuid for r in store.list_conversations(source="CODEX")}
    every = {r.uuid for r in store.list_conversations()}
    assert DESKTOP_UUID in every and af.PLAIN in every


def test_other_sources_leave_source_interface_empty(ag: AgEnv) -> None:
    _desktop_conv(ag.data_dir)
    ag.copy()
    row = next(r for r in ag.store().list_conversations() if r.uuid == DESKTOP_UUID)
    assert row.source_interface is None


# ---------------------------------------------------------------------------
# The viewer: find, the revisions, the cut transcript, the cache token
# Before G4a: HTTP 404, or KeyError from the registry.
# ---------------------------------------------------------------------------


def test_the_detail_carries_the_antigravity_fields(ag: AgEnv, api: TestClient) -> None:
    from backend.antigravity.transcript import message_uuid

    ag.copy()
    r = api.get(f"/api/conversations/{af.PLAIN}")
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["uuid"] == af.PLAIN
    assert body["source"] == SOURCE
    assert body["source_interface"] == "CLI"
    assert body["source_home"] == "~/.gemini/antigravity-cli"
    assert _real(body["source_home_abs"]) == _real(ag.cli)
    assert body["has_branches"] is False
    first = body["messages"][0]
    assert first["sender"] == "human"
    assert first["uuid"] == message_uuid(af.PLAIN, 0)
    assert "Answer with one word: lantern" in first["text"]
    desk = api.get(f"/api/conversations/{af.NO_WORKSPACE}").json()
    assert (desk["source_interface"], desk["source_name"]) == ("desktop", "Empty Orchard Folder")


def test_the_viewer_reads_the_copy_and_its_revisions(ag: AgEnv, api: TestClient) -> None:
    ag.copy()
    t = _t("2026-12-17", "09:05:00")
    logs = af.system_dir(ag.cli, af.TOOLS) / "logs"
    (logs / "transcript_full.jsonl").write_bytes(af.encode_lines([
        af.user_input(0, t, "Changed request: count kale."), af.planner(1, t, content="Recounted."),
    ]))
    ag.copy()
    assert list((ag.archive(ag.cli) / "transcripts").glob(f"{af.TOOLS}.rev-*.jsonl"))  # G3 made a revision

    text = json.dumps(api.get(f"/api/conversations/{af.TOOLS}").json()["messages"])
    assert "Changed request: count kale." in text  # the copy wins for a step that both hold
    assert "Make a file seeds.txt" not in text
    assert "It has **2** words." in text  # a step that only the revision holds stays


def test_a_copy_from_the_cut_transcript_has_the_incomplete_notice(ag: AgEnv, api: TestClient) -> None:
    (af.system_dir(ag.cli, af.LONG) / "logs" / "transcript_full.jsonl").unlink()
    ag.copy()
    assert json.loads((ag.archive(ag.cli) / "conversations" / f"{af.LONG}.json").read_bytes())[
        "source_file"] == "transcript.jsonl"

    cut = json.dumps(api.get(f"/api/conversations/{af.LONG}").json()["messages"])
    whole = json.dumps(api.get(f"/api/conversations/{af.TOOLS}").json()["messages"])
    assert "Incomplete: transcript.jsonl cut content" in cut
    assert "Incomplete:" not in whole


def test_a_damaged_line_is_a_notice_and_the_other_lines_show(ag: AgEnv, api: TestClient) -> None:
    ag.copy()
    text = json.dumps(api.get(f"/api/conversations/{af.DAMAGED}").json()["messages"])
    assert "1 line of this transcript could not be read." in text
    assert "And once more?" in text


def test_the_cache_token_changes_with_the_copy_the_snapshot_and_a_revision(ag: AgEnv) -> None:
    ag.copy()

    def token() -> str:
        adapter = ag.adapter()
        path = next(p for p in adapter.discover() if p.stem == af.PLAIN)
        return adapter.cache_token(path)

    t0 = token()
    assert token() == t0
    ag.copy()
    assert token() == t0  # a pass with no change

    later = _t("2026-12-17", "09:01:00")
    append_lines(ag.cli, af.PLAIN, [af.user_input(2, later, "Once more?")])
    ag.copy()
    t1 = token()
    assert t1 != t0  # the copy grew

    set_summary(ag.cli, af.PLAIN, title="Lantern word")
    ag.copy()
    t2 = token()
    assert t2 != t1  # the snapshot changed

    (af.system_dir(ag.cli, af.PLAIN) / "logs" / "transcript_full.jsonl").write_bytes(
        af.encode_lines([af.user_input(0, later, "A rewritten start.")]))
    ag.copy()
    assert list((ag.archive(ag.cli) / "transcripts").glob(f"{af.PLAIN}.rev-*.jsonl"))
    assert token() != t2  # a revision


def test_the_viewer_shows_a_new_step_and_a_new_title_after_a_copy(ag: AgEnv, api: TestClient) -> None:
    ag.copy()
    assert api.get(f"/api/conversations/{af.PLAIN}").json()["name"] == "Answer with one word: lantern"

    later = _t("2026-12-17", "09:01:00")
    append_lines(ag.cli, af.PLAIN, [af.user_input(2, later, "Now say: beacon"), af.planner(3, later, content="beacon")])
    set_summary(ag.cli, af.PLAIN, title="Lantern word")
    ag.copy()

    body = api.get(f"/api/conversations/{af.PLAIN}").json()
    assert body["name"] == "Lantern word"
    assert "Now say: beacon" in json.dumps(body["messages"])
    assert ag.rows()[af.PLAIN].name == "Lantern word"


def test_the_tree_is_the_empty_chronological_tree(ag: AgEnv, api: TestClient) -> None:
    ag.copy()
    body = api.get(f"/api/conversations/{af.PLAIN}/tree").json()
    assert body["root_messages"] == []
    assert body["active_path"] == []


def test_the_detail_cache_never_returns_another_source_for_the_same_uuid(ag: AgEnv, tmp_path: Path) -> None:
    from backend.store import ConversationStore

    ag.copy()
    other = tmp_path / "other" / "conversations"
    desktop_path = _desktop_conv(other, af.PLAIN)
    desktop_store = ConversationStore(data_dir=other, claude_dir=ag.claude_dir)
    ag_store = ag.store()
    _, ag_path = ag_store._find_conversation_data(af.PLAIN)
    assert ag_path is not None
    for p in (desktop_path, ag_path):
        os.utime(p, (1_700_000_000, 1_700_000_000))

    assert desktop_store.get_conversation_dict(af.PLAIN)["source"] == "CLAUDE_AI"
    assert ag_store.get_conversation_dict(af.PLAIN)["source"] == SOURCE
    assert desktop_store.get_conversation_dict(af.PLAIN)["source"] == "CLAUDE_AI"


# ---------------------------------------------------------------------------
# Search (FTS, linear, A13)
# Before G4a: no Antigravity file in the index; KeyError; ModuleNotFoundError.
# ---------------------------------------------------------------------------


def _build_index(ag: AgEnv, monkeypatch: pytest.MonkeyPatch, path: Path) -> Any:
    from backend import search_index as si

    idx = si.SearchIndex(path)
    si.build_full_index(ag.store(), index=idx)
    assert idx.is_ready()
    monkeypatch.setattr(si, "_search_index", idx)
    return idx


def test_search_finds_an_antigravity_message_on_the_fts_path(
    ag: AgEnv, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from backend.search import search_conversations

    ag.copy()
    idx = _build_index(ag, monkeypatch, tmp_path / "index.sqlite")
    indexed = {_real(p) for p in idx.list_indexed_paths()}
    assert {_real(p) for p in ag.adapter().discover() if p.stem == af.PLAIN} <= indexed

    hits = {r.conversation_uuid for r in search_conversations(ag.store(), "lantern", source=SOURCE).results}
    assert af.PLAIN in hits
    assert af.PLAIN not in {r.conversation_uuid for r in search_conversations(ag.store(), "lantern", source="CODEX").results}


def test_search_finds_an_antigravity_message_on_the_linear_path(ag: AgEnv, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend import search_index as si
    from backend.search import search_conversations

    ag.copy()
    monkeypatch.setattr(si, "get_search_index", lambda: None)
    hits = {r.conversation_uuid for r in search_conversations(ag.store(), "orchard").results}
    assert af.DESKTOP_PARENT in hits


def test_load_for_index_returns_the_conversation(ag: AgEnv) -> None:
    ag.copy()
    adapter = ag.adapter()
    path = next(p for p in adapter.discover() if p.stem == af.TOOLS)
    data = adapter.load_for_index(path)

    assert data is not None
    assert (data["uuid"], data["source"]) == (af.TOOLS, SOURCE)
    assert "It has **2** words." in json.dumps(data["chat_messages"])


def test_a_new_projection_version_marks_only_the_antigravity_rows_stale(
    ag: AgEnv, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from backend import search_index as si
    from backend.sources import antigravity as ag_source

    _desktop_conv(ag.data_dir)
    ag.copy()
    path = tmp_path / "index.sqlite"
    store = ag.store()
    idx = si.SearchIndex(path)
    si.build_full_index(store, index=idx)
    idx.close()

    def versions() -> dict[str, int]:
        with contextlib.closing(sqlite3.connect(path)) as conn:
            return dict(conn.execute("SELECT source, version FROM source_projection_versions"))

    def mtimes() -> dict[str, float]:
        with contextlib.closing(sqlite3.connect(path)) as conn:
            return dict(conn.execute("SELECT path, mtime FROM indexed_files"))

    same = si.SearchIndex(path)
    assert versions()[SOURCE] == ag_source.ANTIGRAVITY_PROJECTION_VERSION  # stored in the meta table
    assert si.update_drifted_files(store, index=same) == 0
    same.close()

    monkeypatch.setattr(ag_source, "ANTIGRAVITY_PROJECTION_VERSION", ag_source.ANTIGRAVITY_PROJECTION_VERSION + 1)
    bumped = si.SearchIndex(path)
    stale = mtimes()
    plain = [p for p in stale if af.PLAIN in p and "antigravity" in p]
    desktop = [p for p in stale if DESKTOP_UUID in p]
    assert plain and desktop
    assert all(stale[p] == -1 for p in plain)
    assert all(stale[p] != -1 for p in desktop)
    assert si.update_drifted_files(store, index=bumped) >= 1
    assert si.update_drifted_files(store, index=bumped) == 0
    bumped.close()
    assert versions()[SOURCE] == ag_source.ANTIGRAVITY_PROJECTION_VERSION

    with contextlib.closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == si.SCHEMA_VERSION


# ---------------------------------------------------------------------------
# Export (A9, A15)
# Before G4a: HTTP 404.
# ---------------------------------------------------------------------------


def test_the_markdown_export_labels_replies_and_shows_no_absolute_home(ag: AgEnv, api: TestClient) -> None:
    from backend.model_names import reply_label

    ag.copy()
    r = api.get(f"/api/conversations/{af.TOOLS}/export/markdown")
    assert r.status_code == 200, r.text
    md = r.text
    assert "It has **2** words." in md
    assert f"**{reply_label('Antigravity', af.MODEL)}:**" in md
    assert "**Claude:**" not in md
    assert str(ag.cli) not in md and _real(ag.cli) not in md
