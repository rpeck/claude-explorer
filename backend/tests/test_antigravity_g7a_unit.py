"""G7a (#170): the coder's unit tests of the Antigravity follow-ups.

* The shape report, version 4: the chunk copies of the step log (agy 1.6), and
  ``manage_subagents`` as a known tool name.
* A message that only a sidecar holds reaches the search index.
* A child that reported to its parent has the outcome "completed".

Synthetic homes only (``backend.tests.antigravity_fake``).
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from backend.tests import antigravity_fake as af
from backend.tests._platform_home import patch_home

SIDE_WORD = "quokkaharbor"
SIDE_MSG = "a7a00000-0000-4000-8000-000000000001"
SIDE_MSG_2 = "a7a00000-0000-4000-8000-000000000002"
LOGS = ("transcript_full.jsonl", "transcript.jsonl")


# --- The report ------------------------------------------------------------------


def _chunk(home: Path, conv: str, log: str, n: int, lines: list[str]) -> None:
    folder = af.system_dir(home, conv) / "logs" / "chunks" / log
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{n:08d}.jsonl").write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


def _whole(home: Path, conv: str, name: str) -> Path:
    return af.system_dir(home, conv) / "logs" / name


def test_the_report_counts_the_chunks_of_each_conversation(tmp_path: Path) -> None:
    from cli.antigravity_report import REPORT_VERSION, build_report, format_report

    cli = af.build_antigravity_home(tmp_path / "gemini", "cli")
    convs = sorted(p.name for p in (cli / "brain").iterdir()
                   if _whole(cli, p.name, "transcript_full.jsonl").is_file())
    same, two, more, no_whole = convs[:4]
    for conv in (same, two, more):
        # Today: one chunk per log, a copy of the whole log.
        for name in ("transcript_full", "transcript"):
            whole = _whole(cli, conv, f"{name}.jsonl")
            if whole.is_file():
                _chunk(cli, conv, name, 0, whole.read_text(encoding="utf-8").splitlines())
    _chunk(cli, two, "transcript_full", 1, [])  # a second, empty chunk: not more lines
    _chunk(cli, more, "transcript_full", 1, ['{"step_index": 999}'])
    _chunk(cli, no_whole, "transcript_full", 0, ['{"step_index": 0}'])
    for name in LOGS:
        _whole(cli, no_whole, name).unlink(missing_ok=True)

    report = build_report([cli, tmp_path / "missing"])
    assert REPORT_VERSION == report["report_version"] == 4
    home, missing = report["homes"]
    assert home["chunks"] == {"conversations": 4, "more_than_one_chunk": 2,
                              "more_lines_than_whole_log": 1, "no_whole_log": 1}
    assert missing["chunks"] == dict.fromkeys(home["chunks"], 0)
    text = format_report(report)
    assert "conversations with log chunks: 4" in text
    assert "with more than one chunk: 2, with more lines than the whole log: 1, with no whole log: 1" in text
    assert not any(conv in text for conv in convs)


def test_manage_subagents_is_a_known_tool_in_the_report_and_the_reader(tmp_path: Path) -> None:
    from backend.antigravity.transcript import project_conversation, read_steps
    from cli.antigravity_report import build_report

    cli = tmp_path / "gemini" / "antigravity-cli"
    t = af._t("2026-12-17", "10:00:00")
    conv = "a7a00000-0000-4000-8000-0000000000a1"
    af.write_conversation(cli, conv, [
        af.user_input(0, t, "List my helpers."),
        af.planner(1, t, tool_calls=[af.tool_call("manage_subagents")]),
        af.result(2, t, "No helpers run."),
    ])
    tools = build_report([cli])["homes"][0]["tools"]
    assert tools["manage_subagents"] == 1 and tools["other"] == 0

    read = read_steps(_whole(cli, conv, "transcript_full.jsonl"))
    projected = project_conversation(conv, read)
    (use,) = [b for m in projected["chat_messages"] for b in m["content"] if b.get("type") == "tool_use"]
    assert use["name"] == "manage_subagents" and "unsupported" not in use
    assert not projected.get("warnings")


# --- The archive: the index and the outcome --------------------------------------


@dataclass
class Env:
    cli: Path
    data_dir: Path
    tmp: Path

    def store(self) -> Any:
        from backend.store import ConversationStore

        return ConversationStore(data_dir=self.data_dir, claude_dir=self.tmp / "claude")

    def sync(self) -> None:
        from backend import config
        from backend.archive_sync import SyncContext
        from backend.sources.registry import get_adapter

        config.get_settings.cache_clear()
        get_adapter("ANTIGRAVITY", self.store()).archive_sync(
            SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=10))


@pytest.fixture
def ag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    from backend import config
    from backend import search_index as si
    from backend.sources.antigravity import clear_antigravity_caches
    from backend.store import invalidate_detail_dict_cache

    home = patch_home(monkeypatch, tmp_path / "home")
    cli = af.build_antigravity_home(home / ".gemini", "cli")
    af.write_nested_case(cli)
    data_dir = tmp_path / "explorer" / "conversations"
    data_dir.mkdir(parents=True)
    (tmp_path / "claude").mkdir()
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLAUDE_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CLAUDE_EXPLORER_ANTIGRAVITY_HOMES", str(cli))
    monkeypatch.setattr(si, "default_index_path", lambda: tmp_path / "explorer" / "search-index.sqlite")
    config.get_settings.cache_clear()
    si.reset_search_index_for_tests()
    clear_antigravity_caches()
    invalidate_detail_dict_cache()
    env = Env(cli=cli, data_dir=data_dir, tmp=tmp_path)
    env.sync()
    try:
        yield env
    finally:
        clear_antigravity_caches()
        invalidate_detail_dict_cache()
        si.reset_search_index_for_tests()


def _report_to_root(cli: Path, msg_id: str, text: str) -> None:
    """A report from NEST_CHILD that only the root's ``messages/`` sidecar holds."""
    at = af._t("2026-12-17", "10:00:30")
    msg = af.agent_message(msg_id, sender=af.NEST_CHILD, recipient=af.NEST_ROOT, at=at,
                           title="Message from Bed Lead (self)", content=text, tool="send_message",
                           args={"Message": text, "Recipient": af.NEST_ROOT}, step_index=5, root=af.NEST_ROOT)
    folder = af.system_dir(cli, af.NEST_ROOT) / "messages"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{msg_id}.json").write_bytes(json.dumps(msg).encode())


def _indexed(index_path: Path, word: str) -> set[str]:
    with contextlib.closing(sqlite3.connect(index_path)) as conn:
        return {r[0] for r in conn.execute("SELECT conv_uuid FROM messages WHERE messages MATCH ?", (word,))}


def test_a_sidecar_only_message_reaches_the_index_without_a_step_log_change(ag: Env, tmp_path: Path) -> None:
    from backend import search_index as si

    store = ag.store()
    path = tmp_path / "index.sqlite"
    idx = si.SearchIndex(path)
    try:
        si.build_full_index(store, index=idx)
        assert si.update_drifted_files(store, index=idx) == 0
        transcript = ag.data_dir / "antigravity"
        logs_before = {p: p.stat().st_mtime_ns for p in transcript.rglob("transcripts/*.jsonl")}

        # A new sidecar folder (the root had no messages).
        _report_to_root(ag.cli, SIDE_MSG, f"Beds: 3 ({SIDE_WORD}).")
        ag.sync()
        assert {p: p.stat().st_mtime_ns for p in transcript.rglob("transcripts/*.jsonl")} == logs_before
        assert si.update_drifted_files(store, index=idx) == 1
        assert _indexed(path, SIDE_WORD) == {af.NEST_ROOT}

        # One more message in the folder that exists now.
        _report_to_root(ag.cli, SIDE_MSG_2, "Beds: 4 (wombatquay).")
        ag.sync()
        assert si.update_drifted_files(store, index=idx) == 1
        assert _indexed(path, "wombatquay") == {af.NEST_ROOT}
        assert si.update_drifted_files(store, index=idx) == 0
    finally:
        idx.close()


def _outcomes(ag: Env) -> dict[str, str]:
    graph = ag.store().subagent_graph(af.NEST_ROOT)
    assert graph is not None
    return {n.id: n.invocations[0].outcome for n in graph.agents}


def test_a_child_that_reported_to_its_parent_is_completed(ag: Env) -> None:
    from backend.models import KNOWN_OUTCOMES

    # The grandchild's step log holds its send_message to the child; the child sent nothing to the root.
    assert _outcomes(ag) == {af.NEST_CHILD: "launched", af.NEST_GRANDCHILD: "completed"}
    assert {"launched", "completed"} <= set(KNOWN_OUTCOMES)

    # A later report that only the root's message sidecar holds. No cache is cleared:
    # the row and graph cache keys (_row_key, tree_token) stamp the sidecar folders.
    _report_to_root(ag.cli, SIDE_MSG, "Beds: 3.")
    ag.sync()
    assert _outcomes(ag) == {af.NEST_CHILD: "completed", af.NEST_GRANDCHILD: "completed"}


def test_a_message_to_another_conversation_is_no_report(ag: Env) -> None:
    from backend.antigravity.subagents import conversation_links

    conv = {"chat_messages": [{"uuid": "m1", "content": [
        {"type": "tool_use", "id": "t1", "name": "send_message",
         "input": {"Message": "hi", "Recipient": af.NEST_GRANDCHILD}},
        {"type": "tool_use", "id": "t2", "name": "invoke_subagent",
         "input": {"Prompt": "go"}, "child_conversation_id": af.NEST_CHILD},
    ]}]}
    conversation_links(conv, af.NEST_ROOT, ag.tmp / "nowhere", {})
    # An invoke_subagent task is no report; a send_message names its recipient only.
    assert conv["ag_sent_to"] == [af.NEST_GRANDCHILD] and conv["ag_heard_from"] == []



def test_the_tree_token_stamps_the_snapshots_the_copies_and_the_sidecar_folders(ag: Env) -> None:
    from backend.sources.registry import get_adapter

    adapter = get_adapter("ANTIGRAVITY", ag.store())
    home_dir = next(ag.data_dir.glob("antigravity/*"))
    token = adapter.tree_token()
    assert adapter.tree_token() == token  # nothing changed

    def bump(path: Path) -> None:
        nonlocal token
        stamp = path.stat().st_mtime + 7
        os.utime(path, (stamp, stamp))
        assert adapter.tree_token() != token, path.relative_to(home_dir)
        token = adapter.tree_token()

    bump(home_dir / "conversations" / f"{af.NEST_ROOT}.json")
    bump(home_dir / "transcripts" / f"{af.NEST_ROOT}.jsonl")
    bump(home_dir / "subagents" / af.NEST_ROOT)
    bump(home_dir / "messages" / af.NEST_CHILD)
    # A new sidecar folder (the root had no messages) and a removed snapshot change it too.
    _report_to_root(ag.cli, SIDE_MSG, "Beds: 3.")
    ag.sync()
    assert adapter.tree_token() != token
    token = adapter.tree_token()
    (home_dir / "conversations" / f"{af.PLAIN}.json").unlink()
    assert adapter.tree_token() != token


def test_the_row_key_from_one_scan_equals_the_row_key_of_each_conversation(ag: Env) -> None:
    from backend.sources import antigravity
    from backend.sources.registry import get_adapter

    adapter = get_adapter("ANTIGRAVITY", ag.store())
    _report_to_root(ag.cli, SIDE_MSG, "Beds: 3.")
    ag.sync()
    stamps = adapter._stamps()
    paths = adapter.discover()
    keys = {p.stem: antigravity._row_key(p) for p in paths}
    assert {p.stem: antigravity._row_key_from(stamps, p) for p in paths} == keys
    # Both kinds: a conversation with sidecar folders, and one without.
    assert keys[af.NEST_ROOT][2] and keys[af.NEST_ROOT][3] and keys[af.PLAIN][2:] == (None, None)
