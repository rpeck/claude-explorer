"""The coder's own checks of ``backend.cc_steps`` (issue #46, P1-11).

The tester's suite is ``test_46_steps.py``. These use the checked-in
synthetic fixtures and small transcripts written here.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from backend.cc_steps import cc_steps, codex_steps, cowork_steps
from backend.long_paths import fs_path
from backend.tests.test_codex_subagents import ROOT as CX_ROOT
from backend.tests.test_codex_subagents import adapter  # noqa: F401  (the Codex fixture)

FIXTURES = Path(__file__).parent / "fixtures" / "subagents"
CASES = {c["name"]: c for c in json.loads((FIXTURES / "cases.json").read_text())}
SID = "46ee0000-0000-4000-8000-000000000001"


def fixture_session(name: str) -> Path:
    c = CASES[name]
    return FIXTURES / "projects" / c["project"] / f"{c['session']}.jsonl"


class T:
    """Rows of a small Claude Code transcript."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def add(self, type_: str, content: Any, sec: int | None = None, **extra: Any) -> None:
        row = {"type": type_, "uuid": f"u{len(self.rows)}", "message": {"role": type_, "content": content, **extra.pop("msg", {})}}
        if sec is not None:
            row["timestamp"] = f"2026-11-20T10:{sec // 60:02d}:{sec % 60:02d}Z"
        self.rows.append(row | extra)

    def call(self, tid: str, name: str = "Bash", mid: str | None = None, sec: int | None = None, **usage: int) -> None:
        msg: dict[str, Any] = {"usage": usage} if usage else {}
        if mid:
            msg["id"] = mid
        self.add("assistant", [{"type": "tool_use", "id": tid, "name": name, "input": {"command": f"echo {tid}"}}],
                 sec, msg=msg)

    def result(self, tid: str, sec: int | None = None, **flag: Any) -> None:
        self.add("user", [{"type": "tool_result", "tool_use_id": tid, "content": "ok", **flag}], sec)

    def write(self, tmp: Path) -> Path:
        path = tmp / "proj" / f"{SID}.jsonl"
        fs_path(path.parent).mkdir(parents=True, exist_ok=True)
        fs_path(path).write_text("".join(json.dumps(r) + "\n" for r in self.rows))
        return path


def walk(page_of, first) -> list[str]:
    """Every tool_use_id of the pages, walking from ``first`` along ``cursor_before``."""
    seen, page = [], first
    while True:
        seen[:0] = [s.tool_use_id for s in page.items]
        if page.cursor_before is None:
            return seen
        page = page_of(page.cursor_before)


def test_is_error_has_three_values_and_elapsed_is_observed(tmp_path: Path) -> None:
    t = T()
    t.add("user", "Go.", 0)
    t.call("t1", sec=1)
    t.result("t1", 15, is_error=True)
    t.call("t2", sec=16)
    t.result("t2", 17, is_error=False)
    t.call("t3")
    t.result("t3")
    t.call("t4")
    page = cc_steps(t.write(tmp_path))
    assert page is not None
    by = {s.tool_use_id: s for s in page.items}
    assert [by[i].is_error for i in ("t1", "t2", "t3", "t4")] == [True, False, None, None]
    assert by["t1"].elapsed_ms == 14_000 and by["t3"].elapsed_ms is None
    assert by["t4"].result_state == "missing" and by["t1"].result_state == "present"
    assert page.aggregates.error_count == 1 and page.aggregates.calls_by_tool == {"Bash": 4}
    assert [s.turn_index for s in page.items] == [1, 1, 1, 1]


def test_turns_count_only_real_prompts(tmp_path: Path) -> None:
    t = T()
    t.add("user", "First.")
    t.call("t1")
    t.result("t1")
    t.add("user", "<task-notification>\n<task-id>x</task-id></task-notification>")
    t.call("t2")
    t.add("user", [{"type": "text", "text": "Second."}])
    t.call("t3")
    page = cc_steps(t.write(tmp_path))
    assert page is not None
    assert [s.turn_index for s in page.items] == [1, 1, 2]


def _batched(tmp: Path, sizes: list[int]) -> Path:
    t = T()
    t.add("user", "Go.")
    n = 0
    for k, size in enumerate(sizes):
        for _ in range(size):
            n += 1
            t.call(f"t{n:03d}", mid=f"msg{k}" if size > 1 else None)
        for j in range(n - size + 1, n + 1):
            t.result(f"t{j:03d}")
    return t.write(tmp)


def test_pages_keep_batches_whole_and_cursors_walk_without_gaps(tmp_path: Path) -> None:
    sizes = [1] * 48 + [5] + [1] * 30 + [3]
    path = _batched(tmp_path, sizes)
    first = cc_steps(path, limit=50)
    assert first is not None and first.total_count == 86
    groups = {s.parallel_group for s in first.items if s.parallel_group}
    for g in groups:  # no batch split across pages
        assert sum(s.parallel_group == g for s in first.items) == sizes[int(g[3:])]
    ids = walk(lambda c: cc_steps(path, cursor=c, limit=50), first)
    assert ids == [f"t{i:03d}" for i in range(1, 87)]
    # Forward from the start covers the same ids once.
    page, fwd = cc_steps(path, from_end=False, limit=50), []
    while True:
        assert page is not None
        fwd += [s.tool_use_id for s in page.items]
        if page.cursor_after is None:
            break
        page = cc_steps(path, cursor=page.cursor_after, limit=50)
    assert fwd == ids


def test_oversized_batch_is_one_summary_item_with_paged_detail(tmp_path: Path) -> None:
    path = _batched(tmp_path, [1, 7, 1])
    page = cc_steps(path, limit=3)
    assert page is not None
    items = walk(lambda c: cc_steps(path, cursor=c, limit=3), page)
    assert items == ["t001", "t002", "t009"]
    whole = [s for s in cc_steps(path, limit=200).items if s.parallel_group == "msg1"]  # type: ignore[union-attr]
    assert len(whole) == 7
    summary = cc_steps(path, cursor="before:8", limit=3)
    assert summary is not None and summary.items[-1].batch_size == 7
    detail = cc_steps(path, batch="msg1", limit=3)
    assert detail is not None
    assert walk(lambda c: cc_steps(path, batch="msg1", cursor=c, limit=3), detail) == [f"t{i:03d}" for i in range(2, 9)]
    assert all(s.batch_size is None for s in detail.items)


def test_aggregates_cover_the_whole_transcript(tmp_path: Path) -> None:
    path = _batched(tmp_path, [1] * 7)
    totals = {cc_steps(path, cursor=c, limit=3).aggregates.model_dump_json()  # type: ignore[union-attr]
              for c in (None, "before:4", "before:1")}
    assert len(totals) == 1


def test_bad_cursor_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        cc_steps(_batched(tmp_path, [1]), cursor="after:x")


def test_tokens_take_the_last_valid_usage_per_message(tmp_path: Path) -> None:
    t = T()
    t.add("user", "Go.")
    t.call("a1", mid="m1", input_tokens=10, output_tokens=1)
    t.call("a2", mid="m1", input_tokens=10, output_tokens=5)
    t.add("assistant", [{"type": "text", "text": "x"}], msg={"id": "m1"})  # no usage: ignored
    t.call("b1", input_tokens=3)  # no message.id: its own group
    t.call("b2", input_tokens=4)
    t.add("assistant", [{"type": "text", "text": "y"}])
    page = cc_steps(t.write(tmp_path))
    assert page is not None
    tok = page.aggregates.tokens
    assert (tok.input_tokens, tok.output_tokens, tok.cache_read_input_tokens, tok.total_tokens) == (17, 5, None, 22)
    assert (page.coverage.records, page.coverage.records_with_usage) == (4, 3)


def test_ghost_without_progress_is_an_empty_unavailable_page() -> None:
    ghost = CASES["ghost"]["ghosts"][0]
    page = cc_steps(fixture_session("ghost"), ghost)
    assert page is not None
    assert (page.items, page.total_count, page.coverage.records) == ([], 0, 0)
    assert page.aggregates.tokens.total_tokens is None
    assert [d.code for d in page.diagnostics] == ["ghost_agent"]
    assert cc_steps(fixture_session("ghost"), "a46000c0000000099") is None


def test_progress_rows_do_not_double_a_transcript() -> None:
    c = CASES["progress_2026_03"]
    [agent] = c["agents"]
    page = cc_steps(fixture_session("progress_2026_03"), agent)
    assert page is not None and page.diagnostics == []
    assert all(s.locator.agent_id == agent for s in page.items)
    assert page.total_count == sum(page.aggregates.calls_by_tool.values())
    root = cc_steps(fixture_session("progress_2026_03"))
    assert root is not None and [s.name for s in root.items] == ["Task"]  # progress rows are not root calls


def test_ghost_steps_come_from_its_progress_records(tmp_path: Path) -> None:
    src = fixture_session("progress_2026_03")
    proj = tmp_path / "proj"
    fs_path(proj).mkdir()
    shutil.copy(fs_path(src), fs_path(proj / src.name))  # no agent transcript: a ghost
    [agent] = CASES["progress_2026_03"]["agents"]
    page = cc_steps(proj / src.name, agent)
    assert page is not None
    assert [s.input_summary for s in page.items] == ["ls dir0", "ls dir1"]
    assert all(s.locator.agent_id is None and s.locator.message_uuid for s in page.items)
    assert [d.code for d in page.diagnostics] == ["ghost_agent"]


@pytest.mark.parametrize(("case", "expected"), [
    ("current_tool_use_id", "a4600030000000001"),
    ("workflow", "wf_46000007-0a1"),
    ("same_prompt", None),
])
def test_targets_only_from_verified_links(case: str, expected: str | None) -> None:
    page = cc_steps(fixture_session(case), limit=200)
    assert page is not None
    spawns = [s for s in page.items if s.name in ("Agent", "Task", "Workflow")]
    assert spawns and {s.target for s in spawns} == {expected}
    assert all(s.target is None for s in page.items if s not in spawns)


def test_internal_run_has_steps_page() -> None:
    run = CASES["internal_only"]["internal"][0]
    page = cc_steps(fixture_session("internal_only"), run)
    assert page is not None and page.diagnostics == []


def test_codex_steps_never_group_and_is_error_needs_a_status(adapter: Any) -> None:  # noqa: F811
    conv = adapter.find(CX_ROOT)[0]
    page = codex_steps(conv, limit=200)
    assert page.items and all(s.parallel_group is None for s in page.items)
    assert all(s.is_error is None for s in page.items)
    spawns = [s for s in page.items if s.name == "spawn_agent"]
    assert spawns and all(s.locator.session_uuid == CX_ROOT for s in page.items)
    assert page.aggregates.tokens.total_tokens is None


def test_codex_status_sets_is_error() -> None:
    conv = {"uuid": "t", "chat_messages": [
        {"uuid": "m1", "sender": "human", "content": [{"type": "text", "text": "go"}]},
        {"uuid": "m2", "sender": "assistant", "created_at": "2026-11-20T10:00:00Z", "updated_at": "2026-11-20T10:00:02Z",
         "content": [{"type": "tool_use", "id": "p1", "name": "apply_patch", "input": {"changes": {"a.py": {}}}},
                     {"type": "tool_result", "tool_use_id": "p1", "content": [{"type": "text", "text": "x\n[status: failed]"}]}]},
        {"uuid": "m3", "sender": "assistant", "content": [{"type": "code_run", "id": "c1", "name": "exec",
                                                           "code_run": {"status": "completed", "code": "1+1"}}]},
    ]}
    page = codex_steps(conv)
    assert [(s.tool_use_id, s.is_error, s.turn_index) for s in page.items] == [("p1", True, 1), ("c1", False, 1)]
    assert page.items[0].input_summary == "a.py" and page.items[0].elapsed_ms == 2000


def test_cowork_agent_steps_come_from_its_inline_rows(tmp_path: Path) -> None:
    from backend.cowork_reader import iter_cowork_session_dirs

    shutil.copytree(fs_path(Path(__file__).parent / "fixtures" / "cowork_subagents"), fs_path(tmp_path / "cw"))
    sd = next(d for d in iter_cowork_session_dirs(tmp_path / "cw") if d.name.endswith("000000000001"))
    agent = cowork_steps(sd, "toolu_01FXCW000001000001")
    assert agent is not None and [s.tool_use_id for s in agent.items] == ["toolu_01FXCW000001000101"]
    assert agent.items[0].is_error is False and agent.items[0].turn_index == 1
    root = cowork_steps(sd)
    assert root is not None
    assert {s.tool_use_id: s.target for s in root.items} == {
        "toolu_01FXCW000001000001": "toolu_01FXCW000001000001",
        "toolu_01FXCW000001000002": "toolu_01FXCW000001000002",
    }
    assert cowork_steps(sd, "nope") is None
