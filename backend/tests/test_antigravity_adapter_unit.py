"""G4a (#170): the coder's unit tests of the Antigravity source adapter.

``backend/sources/antigravity.py``: the registry entry, the copy of every
home through ``archive_sync``, and the list rows, the detail, search, MCP,
and the Markdown export of the archive copies. Synthetic homes only
(``backend.tests.antigravity_fake``), copied with the adapter itself.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.request import url2pathname

import pytest

from backend.tests import antigravity_fake as af
from backend.tests._platform_home import patch_home


@dataclass
class Env:
    gemini: Path
    cli: Path
    desktop: Path
    data_dir: Path
    tmp: Path

    def store(self) -> Any:
        from backend.store import ConversationStore

        return ConversationStore(data_dir=self.data_dir, claude_dir=self.tmp / "claude")

    def adapter(self) -> Any:
        from backend.sources.registry import get_adapter

        return get_adapter("ANTIGRAVITY", self.store())

    def sync(self, lock_timeout_s: float = 10) -> Any:
        from backend import config
        from backend.archive_sync import SyncContext

        config.get_settings.cache_clear()
        ctx = SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=lock_timeout_s)
        return self.adapter().archive_sync(ctx)

    def archive(self, home: Path) -> Path:
        from backend.archive_sync import home_key

        return self.data_dir / "antigravity" / home_key(home)

    def rows(self) -> dict[str, Any]:
        return {r.uuid: r for r in self.store().list_conversations(source="ANTIGRAVITY")}


def _use_homes(monkeypatch: pytest.MonkeyPatch, *homes: Path) -> None:
    from backend import config

    monkeypatch.setenv("CLAUDE_EXPLORER_ANTIGRAVITY_HOMES", os.pathsep.join(map(str, homes)))
    config.get_settings.cache_clear()


@pytest.fixture
def ag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    from backend import config
    from backend import search_index as si
    from backend.sources.antigravity import clear_antigravity_caches
    from backend.store import invalidate_detail_dict_cache

    home = patch_home(monkeypatch, tmp_path / "home")
    gemini = home / ".gemini"
    cli = af.build_antigravity_home(gemini, "cli")
    desktop = af.build_antigravity_home(gemini, "desktop")
    data_dir = tmp_path / "explorer" / "conversations"
    data_dir.mkdir(parents=True)
    (tmp_path / "claude").mkdir()
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLAUDE_DIR", str(tmp_path / "claude"))
    _use_homes(monkeypatch, cli, desktop)
    monkeypatch.setattr(si, "default_index_path", lambda: tmp_path / "explorer" / "search-index.sqlite")
    si.reset_search_index_for_tests()
    clear_antigravity_caches()
    invalidate_detail_dict_cache()
    try:
        yield Env(gemini=gemini, cli=cli, desktop=desktop, data_dir=data_dir, tmp=tmp_path)
    finally:
        clear_antigravity_caches()
        invalidate_detail_dict_cache()
        si.reset_search_index_for_tests()
        config.get_settings.cache_clear()


# --- The registry ------------------------------------------------------------


def test_antigravity_is_registered_after_codex_with_the_brief_descriptor() -> None:
    from backend.sources.registry import get_descriptor, get_descriptors

    assert [d.id for d in get_descriptors()][-2:] == ["CODEX", "ANTIGRAVITY"]
    d = get_descriptor("ANTIGRAVITY")
    assert (d.label, d.short_label, d.assistant_label) == ("Antigravity", "Antigravity", "Antigravity")
    assert (d.chronological, d.has_projects, d.has_archive_state) == (True, True, False)
    assert (d.has_organizations, d.refetchable, d.messages_change_in_place) == (False, False, True)


def test_watch_roots_are_the_homes_and_never_create_them(ag: Env) -> None:
    roots = ag.adapter().watch_roots()
    assert [r.path for r in roots] == [ag.cli, ag.desktop]
    assert all(r.create is False for r in roots)
    assert set(roots[0].patterns) >= {"transcript_full.jsonl", "transcript.jsonl", "*.json", "*.md",
                                      "conversation_summaries.db*"}


# --- archive_sync ----------------------------------------------------------------


def test_archive_sync_copies_each_home_into_its_own_folder_and_reports_once(ag: Env) -> None:
    report = ag.sync()
    assert report.skipped_reason is None and report.wrote_any
    assert report.counts["copied"] > 0
    for home, ids in ((ag.cli, af.ALL_CLI), (ag.desktop, af.ALL_DESKTOP)):
        names = {p.stem for p in (ag.archive(home) / "conversations").iterdir()}
        assert names == set(ids)
    again = ag.sync()
    assert not again.wrote_any and again.counts["copied"] == 0


def test_archive_sync_skips_a_missing_home(ag: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_homes(monkeypatch, ag.gemini / "antigravity-ide", ag.cli)
    report = ag.sync()
    assert report.skipped_reason is None and report.wrote_any
    assert not (ag.data_dir / "antigravity" / ag.archive(ag.gemini / "antigravity-ide").name).exists()


def test_archive_sync_with_no_home_says_no_home(ag: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_homes(monkeypatch, ag.tmp / "nowhere")
    report = ag.sync()
    assert report.skipped_reason == "no_home" and not report.wrote_any
    assert not (ag.data_dir / "antigravity").exists()


def test_an_empty_home_is_skipped_with_no_warning_and_no_archive_folder(ag: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = ag.gemini / "antigravity-ide"
    empty.mkdir()
    _use_homes(monkeypatch, empty)
    report = ag.sync()
    assert report.skipped_reason == "no_home" and report.warnings == []
    assert not (ag.data_dir / "antigravity").exists()


def test_a_non_antigravity_row_has_no_interface_key(ag: Env) -> None:
    from backend.models import ConversationListItem

    item = ConversationListItem(uuid="u", name="n", created_at="2026-01-01T00:00:00Z", updated_at="2026-01-01T00:00:00Z")
    assert "source_interface" not in item.model_dump(mode="json")


def test_a_busy_home_makes_the_combined_report_busy(ag: Env) -> None:
    from backend.archive_sync import LOCK_FILE_NAME, ArchiveLock
    from backend.write_gate import sync_busy

    lock = ArchiveLock(ag.archive(ag.desktop) / LOCK_FILE_NAME)
    assert lock.acquire(1)
    try:
        report = ag.sync(lock_timeout_s=0)
    finally:
        lock.release()
    assert report.skipped_reason == "busy" and report.wrote_any  # the CLI home still copied
    assert sync_busy([report])


def test_run_archive_syncs_copies_antigravity(ag: Env) -> None:
    from backend.write_gate import run_archive_syncs

    run_archive_syncs(ag.store(), "cli", 10)
    assert (ag.archive(ag.cli) / "transcripts" / f"{af.PLAIN}.jsonl").is_file()


# --- List rows and detail ---------------------------------------------------------


def test_every_conversation_with_a_turn_and_the_summary_only_one_are_rows(ag: Env) -> None:
    ag.sync()
    assert set(ag.rows()) == set(af.ALL_CLI) | set(af.ALL_DESKTOP)


def test_the_list_row_fields(ag: Env) -> None:
    ag.sync()
    rows = ag.rows()
    plain = rows[af.PLAIN]
    assert plain.source == "ANTIGRAVITY"
    assert plain.source_interface == "CLI"
    assert plain.source_home == "~/.gemini/antigravity-cli"
    assert plain.source_home_abs == os.path.abspath(ag.cli)
    assert plain.project_path == url2pathname(af.CLI_WORK)  # native path, as the reader makes it
    assert plain.model == af.MODEL
    assert plain.message_count >= 2 and plain.human_message_count == 1
    assert rows[af.NO_WORKSPACE].source_interface == "desktop"
    assert rows[af.NO_WORKSPACE].source_home == "~/.gemini/antigravity"


def test_the_list_item_carries_the_interface_for_the_badge(ag: Env) -> None:
    from fastapi.testclient import TestClient

    from backend.main import app

    ag.sync()
    r = TestClient(app).get("/api/conversations", params={"source": "ANTIGRAVITY"})
    assert r.status_code == 200, r.text
    by_id = {row["uuid"]: row for row in r.json()}
    assert by_id[af.PLAIN]["source_interface"] == "CLI"
    assert by_id[af.CANCELED]["source_interface"] == "desktop"


def test_the_name_is_the_title_then_the_first_user_text_then_a_fallback(ag: Env) -> None:
    ag.sync()
    rows = ag.rows()
    first_user = rows[af.PLAIN]
    assert first_user.source_name is None  # the fake's titles are empty, as the CLI writes them
    assert first_user.name and not first_user.name.startswith("Antigravity conversation")
    assert "<USER_REQUEST>" not in first_user.name
    # The subagent has no user input and an empty title.
    assert rows[af.CHILD].name == f"Antigravity conversation {af.CHILD[:8]}"


def test_a_summary_title_names_the_row(ag: Env) -> None:
    ag.sync()
    snap = ag.archive(ag.cli) / "conversations" / f"{af.PLAIN}.json"
    data = json.loads(snap.read_bytes())
    data["summary"]["title"] = "Garden notes"
    snap.write_text(json.dumps(data), encoding="utf-8")
    row = ag.rows()[af.PLAIN]
    assert (row.name, row.source_name) == ("Garden notes", "Garden notes")


def test_the_project_is_the_first_mention_when_the_summary_has_no_workspace(ag: Env) -> None:
    ag.sync()
    row = ag.rows()[af.NO_WORKSPACE]
    assert row.project_path and row.project_path.startswith(af.DESKTOP_WORK)  # raw @[...] text, not converted


def test_the_summary_only_conversation_has_one_notice_and_its_summary_name(ag: Env) -> None:
    ag.sync()
    store = ag.store()
    detail = store.get_conversation(af.SUMMARY_ONLY)
    assert detail.notices == ["The step log of this conversation is not on disk."]
    assert detail.messages == []
    assert detail.name == "Plan the spring beds."
    assert detail.updated_at


def test_a_conversation_without_a_turn_or_a_summary_stays_hidden(ag: Env) -> None:
    conv = "a6000000-0000-4000-8000-000000000999"
    at = af._t("2026-12-17", "10:00:00")
    af.write_conversation(ag.cli, conv, [af.system_message(0, at, "system", "Setup only.")], db=False)
    ag.sync()
    assert conv not in ag.rows()
    assert ag.adapter().find(conv) is None


def test_a_summary_only_row_with_no_steps_stays_hidden(ag: Env) -> None:
    from backend.sources.antigravity import AntigravityAdapter

    ag.sync()
    snap = ag.archive(ag.cli) / "conversations" / f"{af.SUMMARY_ONLY}.json"
    data = json.loads(snap.read_bytes())
    data["summary"]["step_count"] = 0
    snap.write_text(json.dumps(data), encoding="utf-8")
    assert AntigravityAdapter(ag.store()).load(snap) is None


def test_the_short_transcript_gives_incomplete_notices(ag: Env) -> None:
    (af.system_dir(ag.cli, af.LONG) / "logs" / "transcript_full.jsonl").unlink()
    ag.sync()
    detail = ag.store().get_conversation(af.LONG)
    assert "incomplete: truncated transcript" in detail.notices
    assert any("Incomplete: transcript.jsonl cut" in m.text for m in detail.messages)


def test_find_and_the_detail_name_the_snapshot_file(ag: Env) -> None:
    ag.sync()
    hit = ag.adapter().find(af.PLAIN)
    assert hit is not None
    data, path = hit
    assert path == ag.archive(ag.cli) / "conversations" / f"{af.PLAIN}.json"
    assert data["source_interface"] == "CLI"
    assert ag.adapter().find("not-a-uuid") is None


def test_the_cache_token_changes_with_the_copy_and_a_revision(ag: Env) -> None:
    ag.sync()
    adapter = ag.adapter()
    snap = ag.archive(ag.cli) / "conversations" / f"{af.PLAIN}.json"
    before = adapter.cache_token(snap)
    copy = ag.archive(ag.cli) / "transcripts" / f"{af.PLAIN}.jsonl"
    shutil.copyfile(copy, copy.with_name(f"{af.PLAIN}.rev-1.jsonl"))
    assert adapter.cache_token(snap) != before


def test_the_detail_reads_a_step_that_only_a_revision_holds(ag: Env) -> None:
    ag.sync()
    copy = ag.archive(ag.cli) / "transcripts" / f"{af.PLAIN}.jsonl"
    lines = copy.read_bytes().splitlines(keepends=True)
    copy.with_name(f"{af.PLAIN}.rev-1.jsonl").write_bytes(b"".join(lines))
    copy.write_bytes(lines[0])
    detail = ag.store().get_conversation(af.PLAIN)
    assert detail.message_count >= 2  # the reply comes from the revision


def test_this_machines_copy_wins_over_another_machines(ag: Env) -> None:
    from backend.archive_sync import home_key

    ag.sync()
    other = ag.data_dir / "machines" / "b6000000-0000-4000-8000-000000000001" / "antigravity" / home_key(ag.cli)
    shutil.copytree(ag.archive(ag.cli), other)
    snap = other / "conversations" / f"{af.PLAIN}.json"
    data = json.loads(snap.read_bytes())
    data["summary"]["last_modified_time"] = "2099-01-01 00:00:00.000000+00:00"
    snap.write_text(json.dumps(data), encoding="utf-8")
    hit = ag.adapter().find(af.PLAIN)
    assert hit is not None and hit[1] == ag.archive(ag.cli) / "conversations" / f"{af.PLAIN}.json"
    assert hit[0]["source_home_abs"] == os.path.abspath(ag.cli)
    # Another machine's conversation shows, with no absolute home.
    shutil.rmtree(ag.archive(ag.cli))
    from backend.sources.antigravity import clear_antigravity_caches

    clear_antigravity_caches()
    hit = ag.adapter().find(af.PLAIN)
    assert hit is not None and hit[1] == snap
    assert hit[0]["source_home_abs"] is None and hit[0]["source_home"] == "~/.gemini/antigravity-cli"


def test_the_newest_copy_of_one_id_in_two_homes_shows(ag: Env) -> None:
    ag.sync()
    second = ag.data_dir / "antigravity" / "aaaaaaaaaaaa"
    shutil.copytree(ag.archive(ag.cli), second)
    snap = second / "conversations" / f"{af.PLAIN}.json"
    data = json.loads(snap.read_bytes())
    data["summary"]["last_modified_time"] = "2099-01-01 00:00:00.000000+00:00"
    snap.write_text(json.dumps(data), encoding="utf-8")
    paths = [p for p in ag.adapter().discover() if p.stem == af.PLAIN]
    assert paths == [snap]


# --- Search --------------------------------------------------------------------


def test_the_index_rereads_a_grown_step_log_and_a_new_projection_version(
    ag: Env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from backend import search_index as si
    from backend.sources import antigravity

    ag.sync()
    store = ag.store()
    path = tmp_path / "index.sqlite"
    idx = si.SearchIndex(path)
    si.build_full_index(store, index=idx)
    assert si.update_drifted_files(store, index=idx) == 0
    copy = ag.archive(ag.cli) / "transcripts" / f"{af.PLAIN}.jsonl"
    stamp = copy.stat().st_mtime + 5
    os.utime(copy, (stamp, stamp))
    assert si.update_drifted_files(store, index=idx) == 1
    idx.close()

    monkeypatch.setattr(antigravity, "ANTIGRAVITY_PROJECTION_VERSION", antigravity.ANTIGRAVITY_PROJECTION_VERSION + 1)
    bumped = si.SearchIndex(path)
    assert si.update_drifted_files(store, index=bumped) == len(ag.adapter().discover())
    bumped.close()


# --- MCP and export -----------------------------------------------------------------


def test_the_mcp_fields_carry_the_interface_and_never_the_absolute_home(ag: Env) -> None:
    from mcp_server.server import _source_fields, mcp

    ag.sync()
    row = ag.rows()[af.PLAIN]
    out = _source_fields(row)
    assert out["source_interface"] == "CLI"
    assert out["source_home"] == "~/.gemini/antigravity-cli"
    assert "source_home_abs" not in out
    assert "(Claude, Codex, and Antigravity)" in (mcp.instructions or "")


def test_the_markdown_header_names_the_conversation_id_the_home_and_the_interface(ag: Env) -> None:
    from fastapi.testclient import TestClient

    from backend.main import app

    ag.sync()
    r = TestClient(app).get(f"/api/conversations/{af.PLAIN}/export/markdown")
    assert r.status_code == 200, r.text
    assert f"**Conversation ID:** {af.PLAIN}" in r.text
    assert "**Antigravity home:** ~/.gemini/antigravity-cli" in r.text
    assert "**Antigravity interface:** CLI" in r.text
    assert "Codex" not in r.text
