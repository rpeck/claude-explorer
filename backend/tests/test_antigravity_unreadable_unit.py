"""#170 G8b: the coder's unit tests of the conversations that Explorer cannot read.

Older IDE versions keep a conversation only as ``conversations/<id>.pb``
(plan 3.4). The copier keeps it as ``raw/<id>.pb``; the reader shows a row
with a plain notice; the shape report counts them. Synthetic homes only.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from backend.antigravity import copier
from backend.antigravity.copier import sync_home
from backend.archive_sync import SyncReport
from backend.tests import antigravity_fake as af
from backend.tests._platform_home import patch_home

UNREADABLE = "Explorer cannot read this conversation's format. Its file is kept in the archive."


def run(home: Path, archive: Path) -> SyncReport:
    report = SyncReport()
    sync_home(home, archive, report)
    return report


def raw_copy(archive: Path, conv: str) -> Path:
    return archive / copier.RAW_DIR / f"{conv}.pb"


def snapshot(archive: Path, conv: str) -> dict[str, Any]:
    return json.loads((archive / copier.CONVERSATIONS_DIR / f"{conv}.json").read_bytes())


@pytest.fixture
def ide(tmp_path: Path) -> Path:
    """An older IDE home with only the two raw cases."""
    home = tmp_path / "gemini" / "antigravity-ide"
    home.mkdir(parents=True)
    af.write_raw_cases(home)
    return home


# --- The copier ------------------------------------------------------------------


def test_each_pb_without_a_step_log_is_kept_with_its_bytes_and_time(ide: Path, tmp_path: Path) -> None:
    archive = tmp_path / "archive"
    stamp = 1_700_000_000_000_000_000
    os.utime(ide / "conversations" / f"{af.RAW_ONLY}.pb", ns=(stamp, stamp))
    report = run(ide, archive)
    assert report.wrote_any and not report.warnings
    for conv in (af.RAW_WITH_ROW, af.RAW_ONLY):
        assert raw_copy(archive, conv).read_bytes() == af.RAW_PB
        assert snapshot(archive, conv)["raw_file"] == f"{conv}.pb"
    assert raw_copy(archive, af.RAW_ONLY).stat().st_mtime_ns == stamp
    assert snapshot(archive, af.RAW_WITH_ROW)["summary"]["title"] == af.RAW_TITLE
    assert snapshot(archive, af.RAW_ONLY)["summary"] is None
    assert not run(ide, archive).wrote_any


def test_a_pb_is_kept_when_it_is_gone_and_replaced_when_it_changes(ide: Path, tmp_path: Path) -> None:
    archive = tmp_path / "archive"
    run(ide, archive)
    (ide / "conversations" / f"{af.RAW_ONLY}.pb").unlink()
    (ide / "conversations" / f"{af.RAW_WITH_ROW}.pb").write_bytes(b"newer bytes")
    run(ide, archive)
    assert raw_copy(archive, af.RAW_ONLY).read_bytes() == af.RAW_PB
    assert raw_copy(archive, af.RAW_WITH_ROW).read_bytes() == b"newer bytes"


def test_a_pb_of_a_conversation_with_a_step_log_is_not_copied(tmp_path: Path) -> None:
    cli = af.build_antigravity_home(tmp_path / "gemini", "cli")
    af.write_raw_conversation(cli, af.PLAIN)
    archive = tmp_path / "archive"
    run(cli, archive)
    assert not (archive / copier.RAW_DIR).exists()
    assert "raw_file" not in snapshot(archive, af.PLAIN)


def test_a_brain_folder_with_only_an_artifact_has_no_step_log(ide: Path, tmp_path: Path) -> None:
    from cli.antigravity_report import build_report

    af.write_artifact(ide, af.RAW_ONLY, "plan.md", "Synthetic plan.")
    archive = tmp_path / "archive"
    run(ide, archive)
    assert raw_copy(archive, af.RAW_ONLY).read_bytes() == af.RAW_PB
    assert (archive / copier.ARTIFACTS_DIR / af.RAW_ONLY / "plan.md").is_file()
    assert build_report([ide])["homes"][0]["raw_only_conversations"] == 2


def test_an_empty_home_is_still_no_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend import config
    from backend.archive_sync import SyncContext
    from backend.sources.registry import get_adapter
    from backend.store import ConversationStore

    empty = tmp_path / "antigravity-ide"
    (empty / "conversations").mkdir(parents=True)  # a folder, but no .pb in it
    monkeypatch.setenv("CLAUDE_EXPLORER_ANTIGRAVITY_HOMES", str(empty))
    config.get_settings.cache_clear()
    try:
        st = ConversationStore(data_dir=tmp_path / "data", claude_dir=tmp_path / "claude")
        report = get_adapter("ANTIGRAVITY", st).archive_sync(
            SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=10)
        )
    finally:
        config.get_settings.cache_clear()
    assert report.skipped_reason == "no_home" and not report.warnings
    assert not (tmp_path / "data" / "antigravity").exists()


def test_a_pb_with_a_name_that_is_not_an_id_is_skipped(ide: Path, tmp_path: Path) -> None:
    af.write_raw_conversation(ide, "not-an-id")
    archive = tmp_path / "archive"
    report = run(ide, archive)
    assert report.counts["skipped_ids"] == 1
    assert sorted(p.name for p in (archive / copier.RAW_DIR).iterdir()) == sorted(
        f"{c}.pb" for c in (af.RAW_WITH_ROW, af.RAW_ONLY)
    )


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need a privilege on Windows")
def test_a_pb_that_links_out_of_the_home_is_not_followed(ide: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.pb"
    outside.write_bytes(b"private")
    conv = af._cid(0x4FF)
    (ide / "conversations" / f"{conv}.pb").symlink_to(outside)
    archive = tmp_path / "archive"
    report = run(ide, archive)
    assert report.counts["skipped_links"] == 1
    assert not raw_copy(archive, conv).exists()


# --- The reader ---------------------------------------------------------------------


@pytest.fixture
def pb_only(tmp_path: Path) -> Path:
    """An older IDE home with only two ``.pb`` files: no ``brain/``, no summary database."""
    home = tmp_path / "gemini" / "antigravity-ide"
    af.write_raw_conversation(home, af.RAW_WITH_ROW)
    af.write_raw_conversation(home, af.RAW_ONLY)
    return home


@pytest.fixture(params=["with-row", "pb-only"])
def home(request: pytest.FixtureRequest) -> Path:
    return request.getfixturevalue("ide" if request.param == "with-row" else "pb_only")


@pytest.fixture
def store(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """A store whose only Antigravity home is ``home``, copied by ``adapter.archive_sync``."""
    from backend import config
    from backend import search_index as si
    from backend.archive_sync import SyncContext
    from backend.sources.antigravity import clear_antigravity_caches
    from backend.sources.registry import get_adapter
    from backend.store import ConversationStore, invalidate_detail_dict_cache

    patch_home(monkeypatch, tmp_path / "home")
    data_dir = tmp_path / "explorer" / "conversations"
    data_dir.mkdir(parents=True)
    (tmp_path / "claude").mkdir()
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLAUDE_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CLAUDE_EXPLORER_ANTIGRAVITY_HOMES", str(home))
    monkeypatch.setattr(si, "default_index_path", lambda: tmp_path / "explorer" / "search-index.sqlite")
    config.get_settings.cache_clear()
    si.reset_search_index_for_tests()
    clear_antigravity_caches()
    invalidate_detail_dict_cache()
    st = ConversationStore(data_dir=data_dir, claude_dir=tmp_path / "claude")
    report = get_adapter("ANTIGRAVITY", st).archive_sync(
        SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=10)
    )
    assert report.skipped_reason is None and report.wrote_any
    try:
        yield st
    finally:
        clear_antigravity_caches()
        invalidate_detail_dict_cache()
        si.reset_search_index_for_tests()
        config.get_settings.cache_clear()


def test_a_raw_only_conversation_is_kept_and_is_a_row(store: Any, home: Path) -> None:
    from backend.archive_sync import home_key

    archive = store.data_dir / "antigravity" / home_key(home)
    for conv in (af.RAW_WITH_ROW, af.RAW_ONLY):
        assert raw_copy(archive, conv).read_bytes() == af.RAW_PB
    rows = {r.uuid: r for r in store.list_conversations(source="ANTIGRAVITY")}
    assert set(rows) == {af.RAW_WITH_ROW, af.RAW_ONLY}
    has_row = (home / "conversation_summaries.db").exists()
    assert rows[af.RAW_WITH_ROW].name == (af.RAW_TITLE if has_row else f"Antigravity conversation {af.RAW_WITH_ROW[:8]}")
    assert rows[af.RAW_ONLY].name == f"Antigravity conversation {af.RAW_ONLY[:8]}"
    assert rows[af.RAW_ONLY].source_interface == "desktop"


def test_the_viewer_shows_only_the_notice(store: Any) -> None:
    for conv in (af.RAW_WITH_ROW, af.RAW_ONLY):
        detail = store.get_conversation(conv)
        assert detail.notices == [UNREADABLE]
        assert detail.messages == []


def test_a_row_without_a_summary_has_the_time_of_its_file(store: Any, home: Path) -> None:
    source = home / "conversations" / f"{af.RAW_ONLY}.pb"
    when = datetime.fromtimestamp(source.stat().st_mtime_ns / 1e9).astimezone()
    detail = store.get_conversation(af.RAW_ONLY)
    assert abs((detail.updated_at - when).total_seconds()) < 1


def test_search_has_no_message_of_it(store: Any) -> None:
    from backend.sources.registry import get_adapter

    adapter = get_adapter("ANTIGRAVITY", store)
    for path in adapter.discover():
        assert adapter.load_for_index(path)["chat_messages"] == []


# --- The shape report ---------------------------------------------------------------


def test_the_report_counts_the_raw_only_conversations_and_names_none(ide: Path, tmp_path: Path) -> None:
    from cli.antigravity_report import REPORT_VERSION, build_report, format_report

    cli = af.build_antigravity_home(tmp_path / "gemini", "cli")
    af.write_raw_conversation(cli, af.PLAIN)  # it has a step log: not raw-only
    report = build_report([ide, cli, tmp_path / "missing"])
    assert REPORT_VERSION == report["report_version"] == 3
    assert [h["raw_only_conversations"] for h in report["homes"]] == [2, 0, 0]
    text = format_report(report)
    assert "raw-only conversations (.pb, no step log): 2" in text
    assert af.RAW_ONLY not in text and af.RAW_WITH_ROW not in text and af.RAW_TITLE not in text
