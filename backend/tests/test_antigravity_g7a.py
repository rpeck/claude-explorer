"""G7a (#170): the code follow-ups of the Antigravity source (tester's acceptance tests).

From ``_orchestration/170/G7-BRIEF.md``, part G7a:

1. The report counts the chunk files (``logs/chunks/transcript{,_full}/<n>.jsonl``
   of agy 1.6.x), per home, counts only: conversations with chunk files; with
   more than one chunk file; whose chunks hold more lines than the whole
   ``transcript_full.jsonl``; with chunks but no whole log. Report version 4.
   The reader does not change.
2. ``manage_subagents`` is a known tool name in the report (no longer "other").
   The viewer shows it as a plain tool block, as today.
3. A message that exists only in a sidecar reaches the search index without a
   change of the step log.
4. A child's outcome is "completed" when its archived files show a report to
   the parent (a ``send_message`` from the child to the parent, in the child's
   step log or in the parent's ``messages/`` sidecar); else it stays "launched".

The brief does not name the report's new keys, so the chunk tests find them by
behavior: they add one kind of chunk case at a time to an existing conversation
and look at which integer counts under a key path with "chunk" in it go up.

Reading of the brief (see the report): "more than one chunk file" is more than
one file in one chunk folder (``chunks/transcript_full/`` or
``chunks/transcript/``). agy 1.6.x writes one file in each of the two folders,
so a count over both folders would count every 1.6.x conversation.

Some tests guard the behavior from before G7a.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from backend.tests import antigravity_fake as af
from backend.tests._platform_home import patch_home
from backend.tests.test_antigravity_subagents import (
    AgEnv,
    _detail,
    _graph,
    _invoke_blocks,
    _lines,
    _nodes,
    _reset,
)

SOURCE = "ANTIGRAVITY"
W = af.CLI_WORK
T = datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC)
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}")


def _gid(n: int) -> str:
    return f"a6000000-0000-4000-8000-{0x700 + n:012x}"


#: Only chunk files: no transcript_full.jsonl and no transcript.jsonl.
CHUNKS_ONLY = _gid(0x01)
#: A conversation with a manage_subagents call.
MANAGE = _gid(0x02)
#: Item 4. C1 reports in its own step log; C2 only in P2's messages/ sidecar;
#: C3 never reports (its messages/ holds only P3's task); C4 sends to another conversation.
P1, C1, P2, C2, P3, C3, P4, C4 = (_gid(0x10 + n) for n in range(8))
MSG_C2_TO_P2, MSG_P3_TO_C3, MSG_TO_PLAIN = _gid(0x21), _gid(0x22), _gid(0x23)
#: A word that is only in a message added later to PLAIN's messages/ sidecar.
SIDECAR_WORD = "quincewhistle"
#: A word that is only in a chunk file, never in the whole log.
CHUNK_WORD = "parsnipflute"


# ---------------------------------------------------------------------------
# Building cases with the fake's public helpers
# ---------------------------------------------------------------------------


def _logs(home: Path, conv: str) -> Path:
    return af.system_dir(home, conv) / "logs"


def _write_chunks(home: Path, conv: str, full: list[bytes], short: list[bytes]) -> None:
    """``logs/chunks/transcript_full/<n>.jsonl`` and ``logs/chunks/transcript/<n>.jsonl``, as agy 1.6.x."""
    for kind, parts in (("transcript_full", full), ("transcript", short)):
        folder = _logs(home, conv) / "chunks" / kind
        folder.mkdir(parents=True, exist_ok=True)
        for n, data in enumerate(parts):
            (folder / f"{n:08d}.jsonl").write_bytes(data)


def _whole(home: Path, conv: str) -> tuple[bytes, bytes]:
    logs = _logs(home, conv)
    return (logs / "transcript_full.jsonl").read_bytes(), (logs / "transcript.jsonl").read_bytes()


def _chunks_as_today(home: Path, conv: str) -> None:
    """One chunk per log, a byte copy of the whole log (what G9 found on every platform)."""
    full, short = _whole(home, conv)
    _write_chunks(home, conv, [full], [short])


def _chunks_split(home: Path, conv: str) -> None:
    """transcript_full in two chunk files; together they hold the same lines as the whole log."""
    full, short = _whole(home, conv)
    lines = full.splitlines(keepends=True)
    assert len(lines) >= 2
    half = len(lines) // 2
    _write_chunks(home, conv, [b"".join(lines[:half]), b"".join(lines[half:])], [short])


def _extra_step(index: int) -> dict[str, Any]:
    return af.planner(index, T, content=f"A step that only a chunk holds: {CHUNK_WORD}.")


def _chunks_with_more_lines(home: Path, conv: str) -> None:
    """One chunk per log; the transcript_full chunk holds one more step than the whole log."""
    full, short = _whole(home, conv)
    extra = af.encode_lines([_extra_step(len(full.splitlines()) + 10)])
    _write_chunks(home, conv, [full + extra], [short])


def _chunks_only_conversation(home: Path) -> None:
    """A brain folder with chunk files and no whole log (no summary row, no .db)."""
    lines: list[dict[str, Any] | str] = [af.user_input(0, T, "Name a root vegetable."),
                                         af.planner(1, T, content="Beet.")]
    af.write_conversation(home, CHUNKS_ONLY, lines, db=False)
    full, short = _whole(home, CHUNKS_ONLY)
    for name in ("transcript_full.jsonl", "transcript.jsonl"):
        (_logs(home, CHUNKS_ONLY) / name).unlink()
    _write_chunks(home, CHUNKS_ONLY, [full], [short])


def _manage_lines() -> list[dict[str, Any] | str]:
    """A manage_subagents call: 1.6.x records no arguments for it."""
    return [
        af.user_input(0, T, "Stop the helpers."),
        af.step(1, "PLANNER_RESPONSE", "MODEL", "DONE", T, model=af.MODEL, tool_calls=[{"name": "manage_subagents"}]),
        af.result(2, T + timedelta(seconds=2), "Stopped 1 subagent."),
        af.planner(3, T + timedelta(seconds=3), content="The helpers are stopped."),
    ]


def _report(home: Path) -> dict[str, Any]:
    from cli.antigravity_report import build_report

    report = build_report([home])
    return report["homes"][0]


def _leaves(obj: Any, path: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], Any]]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _leaves(v, (*path, str(k)))
    else:
        yield path, obj


def _chunk_counts(home_report: dict[str, Any]) -> dict[str, int]:
    """Every integer count whose key path names a chunk."""
    return {
        "/".join(p): v for p, v in _leaves(home_report)
        if isinstance(v, int) and not isinstance(v, bool) and any("chunk" in part.lower() for part in p)
    }


def _delta(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    assert set(before) == set(after)
    return {k: after[k] - before[k] for k in after if after[k] != before[k]}


# ---------------------------------------------------------------------------
# 1. The report counts the chunks (report version 4)
# ---------------------------------------------------------------------------


@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The fake CLI home (no chunk files), and an empty temp folder for the summary copy."""
    user = patch_home(monkeypatch, tmp_path / "user")
    user.mkdir(parents=True)
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp))
    return af.build_antigravity_home(user / ".gemini", "cli")


def test_the_chunk_helpers_write_what_g9_found(cli: Path) -> None:
    """The fixture itself (no coder code)."""
    _chunks_as_today(cli, af.PLAIN)
    chunks = _logs(cli, af.PLAIN) / "chunks"
    assert (chunks / "transcript_full" / "00000000.jsonl").read_bytes() == _whole(cli, af.PLAIN)[0]
    assert (chunks / "transcript" / "00000000.jsonl").read_bytes() == _whole(cli, af.PLAIN)[1]
    _chunks_only_conversation(cli)
    assert not (_logs(cli, CHUNKS_ONLY) / "transcript_full.jsonl").exists()
    assert (_logs(cli, CHUNKS_ONLY) / "chunks" / "transcript_full" / "00000000.jsonl").is_file()


def test_report_version_is_4() -> None:
    from cli.antigravity_report import REPORT_VERSION, build_report

    assert REPORT_VERSION == 4
    assert build_report([])["report_version"] == 4


def test_a_home_without_chunks_has_chunk_counts_at_zero(cli: Path) -> None:
    counts = _chunk_counts(_report(cli))
    assert len(counts) >= 4, counts  # the four counts of the brief
    assert set(counts.values()) == {0}, counts


def test_a_missing_home_has_the_same_chunk_counts_at_zero(cli: Path, tmp_path: Path) -> None:
    found = _chunk_counts(_report(cli))
    missing = _chunk_counts(_report(tmp_path / "no-such-home"))
    assert set(missing) == set(found) and len(found) >= 4
    assert set(missing.values()) == {0}


def test_each_kind_of_chunk_case_raises_its_own_count(cli: Path) -> None:
    """One case at a time: the count of conversations with chunks, and one count per other kind."""
    before = _chunk_counts(_report(cli))
    assert len(before) >= 4, before

    # As agy 1.6.x writes today: one chunk per log, a copy of the whole log.
    _chunks_as_today(cli, af.PLAIN)
    after = _chunk_counts(_report(cli))
    d = _delta(before, after)
    assert list(d.values()) == [1], d  # only "conversations with chunk files"
    (with_chunks,) = d

    # transcript_full in two chunk files, the same lines in total.
    before = after
    _chunks_split(cli, af.TOOLS)
    after = _chunk_counts(_report(cli))
    d = _delta(before, after)
    assert d.pop(with_chunks, None) == 1, d
    assert list(d.values()) == [1], d
    (more_than_one,) = d

    # The chunks hold one more line than the whole transcript_full.jsonl.
    before = after
    _chunks_with_more_lines(cli, af.FAILED)
    after = _chunk_counts(_report(cli))
    d = _delta(before, after)
    assert d.pop(with_chunks, None) == 1, d
    assert list(d.values()) == [1], d
    (more_lines,) = d
    assert more_lines != more_than_one

    # Chunks and no whole log. (A count of "more lines" may also see it: no whole log has 0 lines.)
    before = after
    _chunks_only_conversation(cli)
    after = _chunk_counts(_report(cli))
    d = _delta(before, after)
    assert d.pop(with_chunks, None) == 1, d
    d.pop(more_lines, None)
    assert list(d.values()) == [1], d
    (no_whole_log,) = d
    assert no_whole_log not in (more_than_one, more_lines)

    final = _chunk_counts(_report(cli))
    assert final[with_chunks] == 4
    assert (final[more_than_one], final[no_whole_log]) == (1, 1)
    assert final[more_lines] in (1, 2)


def test_the_chunk_counts_do_not_change_the_step_counts(cli: Path) -> None:
    """The counts of steps and tools still come from the whole logs: a chunk adds no step."""
    before = _report(cli)
    _chunks_as_today(cli, af.PLAIN)
    _chunks_with_more_lines(cli, af.FAILED)
    after = _report(cli)
    for key in ("step_types", "step_sources", "step_statuses", "tools", "transcripts", "brain_folders"):
        assert after[key] == before[key], key
    assert _chunk_counts(after) != _chunk_counts(before)


def test_the_text_report_shows_the_chunk_counts(cli: Path) -> None:
    from cli.antigravity_report import build_report, format_report

    text_before = format_report(build_report([cli]))
    _chunks_as_today(cli, af.PLAIN)
    _chunks_split(cli, af.TOOLS)
    _chunks_with_more_lines(cli, af.FAILED)
    text_after = format_report(build_report([cli]))
    changed = set(text_after.splitlines()) - set(text_before.splitlines())
    assert changed, "the text shows no chunk count"
    assert all("chunk" in line.lower() for line in changed), changed


def test_the_report_with_chunks_holds_no_id_or_path(cli: Path) -> None:
    from cli.antigravity_report import build_report, format_report

    _chunks_as_today(cli, af.PLAIN)
    _chunks_with_more_lines(cli, af.FAILED)
    _chunks_only_conversation(cli)
    report = build_report([cli])
    assert _chunk_counts(report["homes"][0])  # the chunk part is there
    for text in (json.dumps(report), format_report(report)):
        assert not UUID_RE.search(text)
        assert str(cli) not in text and "00000000" not in text and CHUNK_WORD not in text


# ---------------------------------------------------------------------------
# 2. manage_subagents is a known tool name in the report
# ---------------------------------------------------------------------------


def test_manage_subagents_counts_as_a_known_tool(cli: Path) -> None:
    before = _report(cli)["tools"]
    af.write_conversation(cli, MANAGE, _manage_lines())
    after = _report(cli)["tools"]
    assert after.get("manage_subagents") == 1, after
    assert after["other"] == before["other"]


def test_every_home_lists_manage_subagents_from_zero(cli: Path, tmp_path: Path) -> None:
    assert _report(cli)["tools"]["manage_subagents"] == 0
    assert _report(tmp_path / "no-such-home")["tools"]["manage_subagents"] == 0


# ---------------------------------------------------------------------------
# The archive environment (copier, adapter, search), for items 1-4
# ---------------------------------------------------------------------------


def _agent_message(msg_id: str, sender: str, recipient: str, text: str, tool: str, at: datetime) -> dict[str, Any]:
    args = {"Message": text, "Recipient": recipient} if tool == "send_message" else {
        "Prompt": text, "Role": "Helper", "TypeName": "self"}
    return af.agent_message(msg_id, sender=sender, recipient=recipient, at=at, title="Message from Helper (self)",
                            content=text, tool=tool, args=args, step_index=2, root=sender)


def add_g7a_cases(cli: Path) -> None:
    def at(minutes: int) -> datetime:
        return T + timedelta(minutes=minutes)

    cases: list[tuple[str, list[dict[str, Any] | str], str]] = [
        (P1, _lines(cli, at(0), prompt="Parent one.", spawns=(("Helper One", C1),)), ""),
        (C1, _lines(cli, at(1), sender=P1, send_to=(P1, "Beds: 4.")), P1),
        (P2, _lines(cli, at(10), prompt="Parent two.", spawns=(("Helper Two", C2),)), ""),
        (C2, _lines(cli, at(11), sender=P2), P2),
        (P3, _lines(cli, at(20), prompt="Parent three.", spawns=(("Helper Three", C3),)), ""),
        (C3, _lines(cli, at(21), sender=P3), P3),
        (P4, _lines(cli, at(30), prompt="Parent four.", spawns=(("Helper Four", C4),)), ""),
        (C4, _lines(cli, at(31), sender=P4, send_to=(af.PLAIN, "Rows: 9.")), P4),
        (MANAGE, _manage_lines(), ""),
    ]
    rows = []
    for conv, lines, parent in cases:
        af.write_conversation(cli, conv, lines)
        rows.append(af.summary_row(conv, lines, app_data_dir=af.HOME_NAMES["cli"], workspace=W,
                                   project_id=af.CLI_PROJECT, title="" if parent else f"Case {conv[-3:]}",
                                   parent=parent))
    af.add_summary_rows(cli, rows)
    # C2's report is only in the parent's messages/ sidecar: C2's step log has no send_message.
    af.write_messages(cli, P2, [_agent_message(MSG_C2_TO_P2, C2, P2, "Beds: 5.", "send_message", at(12))])
    # C3's messages/ holds only the parent's task: a message to the child is no report.
    af.write_messages(cli, C3, [_agent_message(MSG_P3_TO_C3, P3, C3, "Do the Helper Three task.",
                                               "invoke_subagent", at(21))])


@pytest.fixture
def ag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[AgEnv]:
    from backend import search_index as si

    home = patch_home(monkeypatch, tmp_path / "home")
    home.mkdir()
    gemini = home / ".gemini"
    cli = af.build_antigravity_home(gemini, "cli")
    add_g7a_cases(cli)
    desktop = af.build_antigravity_home(gemini, "desktop")
    data_dir = tmp_path / "explorer" / "conversations"
    data_dir.mkdir(parents=True)
    claude_dir = tmp_path / "claude"
    claude_dir.mkdir()
    systmp = tmp_path / "systmp"
    systmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(systmp))
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLAUDE_DIR", str(claude_dir))
    monkeypatch.setenv("CLAUDE_EXPLORER_ANTIGRAVITY_HOMES", os.pathsep.join(str(h) for h in (cli, desktop)))
    monkeypatch.setattr(si, "default_index_path", lambda: tmp_path / "explorer" / "search-index.sqlite")
    _reset()
    env = AgEnv(tmp=tmp_path, cli=cli, desktop=desktop, data_dir=data_dir, claude_dir=claude_dir)
    env.copy()
    try:
        yield env
    finally:
        _reset()


def _messages(ag: AgEnv, conv: str) -> list[dict[str, Any]]:
    found = ag.adapter().find(conv)
    assert found is not None, conv
    return found[0]["chat_messages"]


# --- 1: the reader does not change ------------------------------------------------


def test_the_reader_does_not_read_the_chunks(ag: AgEnv) -> None:
    """A chunk that holds a step the whole log lacks adds nothing to the conversation."""
    before = _messages(ag, af.PLAIN)
    _chunks_with_more_lines(ag.cli, af.PLAIN)
    _chunks_only_conversation(ag.cli)
    ag.copy()
    _reset()
    after = _messages(ag, af.PLAIN)
    assert [m["uuid"] for m in after] == [m["uuid"] for m in before]
    assert CHUNK_WORD not in json.dumps(after)


# --- 2: the viewer shows manage_subagents as a plain tool block ------------------------


def test_manage_subagents_is_a_plain_tool_block(ag: AgEnv) -> None:
    """UX: a tool block with its result, as any tool; no agent block, no link to a conversation."""
    blocks = [b for m in _detail(MANAGE)["messages"] for b in m.get("content") or []]
    (use,) = [b for b in blocks if b.get("type") == "tool_use" and b.get("name") == "manage_subagents"]
    (res,) = [b for b in blocks if b.get("type") == "tool_result" and b.get("tool_use_id") == use["id"]]
    assert "Stopped 1 subagent." in json.dumps(res["content"])
    assert not res.get("is_error")
    assert not use.get("subagent_ref") and not use.get("peer_ref")


# --- 3: a message only in a sidecar reaches the search index ----------------------------


def _stamp(path: Path) -> tuple[int, bytes]:
    return path.stat().st_mtime_ns, path.read_bytes()


def test_a_new_sidecar_message_reaches_the_search_index_by_the_drift_pass(
    ag: AgEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend import search_index as si
    from backend.search import search_conversations

    idx = si.SearchIndex(ag.tmp / "index.sqlite")
    si.build_full_index(ag.store(), index=idx)
    assert idx.is_ready()
    monkeypatch.setattr(si, "_search_index", idx)
    try:
        archive = ag.archive(ag.cli)
        log = archive / "transcripts" / f"{af.PLAIN}.jsonl"
        snap = archive / "conversations" / f"{af.PLAIN}.json"
        log_before, snap_before = _stamp(log), _stamp(snap)

        text = f"Rows counted: 12 ({SIDECAR_WORD})."
        af.write_messages(ag.cli, af.PLAIN, [_agent_message(MSG_TO_PLAIN, af.TOOLS, af.PLAIN, text, "send_message",
                                                            T)])
        ag.copy()
        assert (archive / "messages" / af.PLAIN / f"{MSG_TO_PLAIN}.json").is_file()
        assert _stamp(log) == log_before, "the step log changed: the test needs a sidecar-only change"
        assert _stamp(snap) == snap_before, "the snapshot changed: the test needs a sidecar-only change"
        _reset_keep_index()
        assert SIDECAR_WORD in json.dumps(_messages(ag, af.PLAIN))  # the reader shows it
        assert af.PLAIN not in _hits(ag, search_conversations)  # not yet in the index

        si.update_drifted_files(ag.store(), index=idx)
        assert af.PLAIN in _hits(ag, search_conversations)
    finally:
        idx.close()


def _reset_keep_index() -> None:
    from backend.cache import clear_cache
    from backend.sources.antigravity import clear_antigravity_caches
    from backend.store import invalidate_detail_dict_cache

    invalidate_detail_dict_cache()
    clear_cache()
    clear_antigravity_caches()


def _hits(ag: AgEnv, search: Any) -> set[str]:
    return {r.conversation_uuid for r in search(ag.store(), SIDECAR_WORD, source=SOURCE).results}


# --- 4: the subagent outcome --------------------------------------------------------


def _outcome_in_graph(ag: AgEnv, child: str) -> str | None:
    node = _nodes(_graph(ag, child))[child]
    assert node.link_quality == "exact", child  # only an exact call has an invocation
    (inv,) = node.invocations
    return inv.outcome


def _outcome_in_block(parent: str, child: str) -> str | None:
    (block,) = [b for b in _invoke_blocks(_detail(parent)) if (b.get("subagent_ref") or {}).get("conversation_uuid")
                == child]
    return (block["subagent_ref"].get("invocation") or {}).get("outcome")


COMPLETED = [(af.PARENT, af.CHILD), (af.DESKTOP_PARENT, af.DESKTOP_CHILD), (P1, C1), (P2, C2)]
COMPLETED_IDS = ["cli", "desktop", "steplog", "sidecar"]
LAUNCHED = [(P3, C3), (P4, C4)]
LAUNCHED_IDS = ["silent", "other"]


@pytest.mark.parametrize(("parent", "child"), COMPLETED, ids=COMPLETED_IDS)
def test_a_child_that_reported_to_its_parent_is_completed(ag: AgEnv, parent: str, child: str) -> None:
    from backend.models import KNOWN_OUTCOMES

    assert "completed" in KNOWN_OUTCOMES
    assert _outcome_in_graph(ag, child) == "completed"


@pytest.mark.parametrize(("parent", "child"), COMPLETED, ids=COMPLETED_IDS)
def test_the_agent_block_of_a_reporting_child_says_completed(ag: AgEnv, parent: str, child: str) -> None:
    assert _outcome_in_block(parent, child) == "completed"


@pytest.mark.parametrize(("parent", "child"), LAUNCHED, ids=LAUNCHED_IDS)
def test_a_child_without_a_report_to_its_parent_stays_launched(ag: AgEnv, parent: str, child: str) -> None:
    """No report to the parent: a task from the parent, or a message to another conversation, is none."""
    assert _outcome_in_graph(ag, child) == "launched"


def test_a_report_added_later_turns_the_outcome_to_completed(ag: AgEnv) -> None:
    """The graph cache follows the parent's new sidecar message."""
    assert _outcome_in_graph(ag, C3) == "launched"
    af.write_messages(ag.cli, P3, [_agent_message(_gid(0x24), C3, P3, "Beds: 6.", "send_message",
                                                  T + timedelta(minutes=25))])
    ag.copy()
    assert _outcome_in_graph(ag, C3) == "completed"


def test_ux_19_names_the_completed_outcome_of_an_antigravity_call() -> None:
    """UX.md §19: the bullet of the Antigravity invoke_subagent call no longer says only "launched"."""
    ux = (Path(__file__).resolve().parents[2] / "UX.md").read_text(encoding="utf-8")
    start = ux.index("- an Antigravity `invoke_subagent` call")
    bullet = ux[start:ux.index("\n\n", start)]
    assert "completed" in bullet, bullet
