"""Issue #46 Phase 1, P1-11: the steps extractor (one page of tool calls).

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-11 and §5
CX7; the contract ``PLANS/contracts/46-phase1/models.md`` §4.12-§4.14
(``Step``, ``TokenTotals``, ``StepAggregates``, ``StepsCoverage``,
``StepsPage``); the old test cases F1-F6, B6, A11 (steps part), and A12
(``ff1a9422:PLANS/2026.10.24-subagent-viewer-test-cases.md``) and the old
plan's §4.7 and Step 1.1 (ghosts C1, progress rows C2).

The rules these tests pin:

* one ``Step`` per tool call, in transcript order: name, a short input,
  ``is_error`` from the raw rows (``true``, ``false``, or ``null`` = no flag),
  ``result_state``, and the observed call-to-result time;
* ``parallel_group`` is the raw ``message.id``; a call without one is never
  grouped; never a group by time;
* pages hold at most ``limit`` items and never split a batch; a batch larger
  than a page is one summary item (``batch_size``) whose own detail pages;
  ``from_end`` gives the last page first; the cursors walk both ways with no
  gap and no repeat;
* ``total_count``, ``aggregates``, and ``coverage`` cover the whole
  transcript, on every page; tokens use the last valid usage of each
  ``message.id`` group, per transcript; a missing usage is unknown, never 0;
* ``turn_index`` counts real user prompts only; ``target`` is the verified
  child agent id, run id, or Codex thread, else null;
* a ghost's steps come only from its verified, deduplicated legacy progress
  records; with none, the page is empty with unknown tokens ("Steps
  unavailable"); progress rows never add steps beside a transcript;
* Codex steps never group, and ``is_error`` is null without a status (CX7);
* a Cowork agent's steps come from its own transcript.

Not pinned here (the contract leaves them open): the active-branch rule for
Claude Code (the transcript route shows the chronological stream), and
``prompt_id``.

The API these tests assume (``backend/cc_steps.py``, new; imported inside the
accessors below, so a rename touches one place):

* ``steps_page(session_file, agent_id=None, *, cursor=None, limit=50,
  from_end=False, group=None) -> StepsPage`` (or its dict): the Claude Code
  session ``<project>/<uuid>.jsonl``; ``agent_id`` None = the root's own
  calls; a ghost's id = its progress steps; ``group`` = the detail pages of
  one oversized batch (its ``parallel_group``).
* ``codex_steps_page(adapter, uuid, *, cursor=None, limit=50,
  from_end=False) -> StepsPage``: one Codex thread, from the ``CodexAdapter``.
* ``cowork_steps_page(session_dir, agent_id, *, cursor=None, limit=50,
  from_end=False) -> StepsPage``: a Cowork agent (its graph node id).

Synthetic data only: the checked-in ``fixtures/subagents`` set (copied to a
temporary folder) and sessions built here with ``subagents_gen``'s helpers.
"""

from __future__ import annotations

import itertools
import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from backend.long_paths import fs_path
from backend.tests import codex_fake as cf
from backend.tests.fixtures import subagents_gen as gen
from backend.tests.test_46_codex_graph import codex_env  # noqa: F401  (the fixture)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "subagents"
CASES = {c["name"]: c for c in json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))}
T0 = gen.T0 + timedelta(days=60)
LIMIT = 50
NO_FLAG = object()


# ---------------------------------------------------------------------------
# Accessors: the one place that knows the assumed API
# ---------------------------------------------------------------------------


def _mod() -> Any:
    from backend import cc_steps

    return cc_steps


def _as_page(page: Any) -> Any:
    from backend.models import StepsPage

    assert page is not None
    return StepsPage.model_validate(page.model_dump() if hasattr(page, "model_dump") else page)


def _kw(kw: dict[str, Any]) -> dict[str, Any]:
    """The tests' ``group`` is the code's ``batch``; the tests' default is the first page."""
    out = {"from_end": False, **kw}
    if "group" in out:
        out["batch"] = out.pop("group")
    return out


def _page(session_file: Path, agent_id: str | None = None, **kw: Any) -> Any:
    """``kw``: ``cursor``, ``limit``, ``from_end``, ``group``."""
    return _as_page(_mod().cc_steps(session_file, agent_id, **_kw(kw)))


def _codex_page(adapter: Any, uuid: str, **kw: Any) -> Any:
    found = adapter.find(uuid)
    assert found is not None, uuid
    return _as_page(_mod().codex_steps(adapter.load(found[1]), **_kw(kw)))


def _cowork_page(session_dir: Path, agent_id: str, **kw: Any) -> Any:
    return _as_page(_mod().cowork_steps(session_dir, agent_id, **_kw(kw)))


def _walk(first: Any, fetch: Any, direction: str) -> list[Any]:
    """Pages from ``first`` along ``cursor_after`` or ``cursor_before``, with a guard."""
    pages = [first]
    while (cursor := getattr(pages[-1], direction)) is not None:
        assert len(pages) < 100, "the cursors do not end"
        pages.append(fetch(cursor))
    return pages


def _ids(pages: list[Any]) -> list[str]:
    return [s.tool_use_id for p in pages for s in p.items]


# ---------------------------------------------------------------------------
# Raw-file helpers
# ---------------------------------------------------------------------------


def _rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in fs_path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def _calls(path: Path) -> list[tuple[str, dict[str, Any]]]:
    """``(row uuid, tool_use block)`` of every call in a transcript, in order."""
    out = []
    for r in _rows(path):
        content = (r.get("message") or {}).get("content") if r.get("type") == "assistant" else None
        for b in content if isinstance(content, list) else []:
            if b.get("type") == "tool_use":
                out.append((r["uuid"], b))
    return out


def _independent_tokens(path: Path) -> tuple[tuple[int | None, ...], int, int]:
    """The contract's token formula, counted here: (components + total, records, records with usage)."""
    groups: dict[Any, dict[str, Any] | None] = {}
    for i, r in enumerate(_rows(path)):
        if r.get("type") != "assistant":
            continue
        msg = r.get("message") or {}
        key = msg.get("id") or ("row", i)
        usage = msg.get("usage")
        if isinstance(usage, dict):
            groups[key] = usage
        else:
            groups.setdefault(key, None)
    comps = []
    for name in ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"):
        vals = [u[name] for u in groups.values() if u and isinstance(u.get(name), int)]
        comps.append(sum(vals) if vals else None)
    known = [c for c in comps if c is not None]
    return (*comps, sum(known) if known else None), len(groups), sum(1 for u in groups.values() if u)


def _tokens(page: Any) -> tuple[int | None, ...]:
    t = page.aggregates.tokens
    return (t.input_tokens, t.output_tokens, t.cache_creation_input_tokens, t.cache_read_input_tokens, t.total_tokens)


def _use(tool_id: str, name: str, input_: dict[str, Any]) -> dict[str, Any]:
    return {"type": "tool_use", "id": tool_id, "name": name, "input": input_}


def _assistant(t: gen.Transcript, blocks: list[dict[str, Any]], msg_id: str | None,
               usage: dict[str, Any] | None = None) -> dict[str, Any]:
    """One assistant row; ``msg_id`` None leaves ``message.id`` out, ``usage`` None leaves usage out."""
    message: dict[str, Any] = {"role": "assistant", "type": "message", "model": gen.MODEL, "content": blocks}
    if msg_id is not None:
        message["id"] = msg_id
    if usage is not None:
        message["usage"] = usage
    return t.row("assistant", message)


def _result(t: gen.Transcript, tool_id: str, *, is_error: Any = NO_FLAG, tur: Any = None) -> dict[str, Any]:
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": tool_id, "content": "ok"}
    if is_error is not NO_FLAG:
        block["is_error"] = is_error
    return t.user([block], **({"toolUseResult": tur} if tur is not None else {}))


def _usage(i: int, o: int, cc: int | None = None, cr: int | None = None) -> dict[str, int]:
    u = {"input_tokens": i, "output_tokens": o}
    if cc is not None:
        u["cache_creation_input_tokens"] = cc
    if cr is not None:
        u["cache_read_input_tokens"] = cr
    return u


def _ts(when: datetime) -> str:
    return gen._ts(when)


# ---------------------------------------------------------------------------
# Trees
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def fx(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A read-only copy of the checked-in set; returns its ``claude`` dir."""
    root = tmp_path_factory.mktemp("p111_fx") / "claude"
    shutil.copytree(fs_path(FIXTURES), fs_path(root))
    return root


@pytest.fixture
def fx_rw(tmp_path: Path) -> Path:
    root = tmp_path / "claude"
    shutil.copytree(fs_path(FIXTURES), fs_path(root))
    return root


def _case(claude: Path, name: str) -> Path:
    c = CASES[name]
    return claude / "projects" / c["project"] / f"{c['session']}.jsonl"


def _case_file(claude: Path, name: str, suffix: str) -> Path:
    (rel,) = [f for f in CASES[name]["files"] if f.endswith(suffix)]
    return claude / rel


class Sess:
    """One synthetic Claude Code session: a root transcript and its agents."""

    def __init__(self, base: Path, n: int) -> None:
        self.n, self.session = n, gen.sid(n)
        self.project_dir = base / "claude" / "projects" / gen.PROJECT
        self.file = self.project_dir / f"{self.session}.jsonl"
        self.root = gen.Transcript(f"p111/{n}/root", self.session, T0 + timedelta(hours=n))
        self.k = 0
        self.files: dict[Path, gen.Transcript | bytes] = {}

    def tid(self) -> str:
        self.k += 1
        return gen.tuid(self.n, self.k)

    def agent(self, agent_id: str, prompt: str, *, tool_use_id: str | None = None, rel: str = "",
              meta: dict[str, Any] | None = None) -> gen.Transcript:
        t = gen.Transcript(f"p111/{self.n}/{agent_id}", self.session,
                           self.root.start + timedelta(minutes=30), agent_id=agent_id)
        t.user(prompt, promptId=gen._uuid(f"p111/{self.n}/{agent_id}/prompt"))
        folder = self.project_dir / self.session / "subagents" / rel
        self.files[folder / f"agent-{agent_id}.jsonl"] = t
        if meta is None and tool_use_id is not None:
            meta = gen.meta(f"Agent {agent_id}", tool_use_id=tool_use_id)
        if meta is not None:
            self.files[folder / f"agent-{agent_id}.meta.json"] = gen.meta_bytes(meta)
        return t

    def write(self) -> Path:
        for path, data in {self.file: self.root, **self.files}.items():
            fs_path(path.parent).mkdir(parents=True, exist_ok=True)
            fs_path(path).write_bytes(data if isinstance(data, bytes) else data.bytes())
        return self.file


def _agent_path(s: Sess, agent_id: str) -> Path:
    return s.project_dir / s.session / "subagents" / f"agent-{agent_id}.jsonl"


# ---------------------------------------------------------------------------
# F1: one line per call: name, short input, error state
# ---------------------------------------------------------------------------


def test_f1_is_error_has_three_values_and_each_step_names_its_call(tmp_path: Path) -> None:
    s = Sess(tmp_path, 1101)
    a = gen.aid(1101, 1)
    t = s.tid()
    s.root.user("Check three files (fxp111f1).")
    gen.spawn(s.root, "Agent", t, a, "Check three files.", "Check", "current_finished", "Checked.")
    ag = s.agent(a, "Check three files.", tool_use_id=t)
    ids = [gen.tuid(1101, 100 + k) for k in range(4)]
    holders = [
        _assistant(ag, [_use(ids[0], "Bash", {"command": "ls src", "description": "List"})], "msg_f1a", _usage(1, 1)),
        _result(ag, ids[0], is_error=True),
        _assistant(ag, [_use(ids[1], "Read", {"file_path": "/home/fixture/subagents/src/a.py"})], "msg_f1b", _usage(1, 1)),
        _result(ag, ids[1], is_error=False),
        _assistant(ag, [_use(ids[2], "WebFetch", {"url": "https://example.com/doc", "prompt": "Sum up"})], "msg_f1c",
                   _usage(1, 1)),
        _result(ag, ids[2]),  # no is_error key in the file
        _assistant(ag, [_use(ids[3], "Grep", {"pattern": "def parse", "path": "src"})], "msg_f1d", _usage(1, 1)),
        # no result: the agent stopped before it
    ][::2]
    sf = s.write()

    page = _page(sf, a)

    assert [st.tool_use_id for st in page.items] == ids
    assert [st.name for st in page.items] == ["Bash", "Read", "WebFetch", "Grep"]
    assert [st.is_error for st in page.items] == [True, False, None, None]
    assert [st.result_state for st in page.items] == ["present", "present", "present", "missing"]
    for st, text in zip(page.items, ["ls src", "a.py", "https://example.com/doc", "def parse"], strict=True):
        assert text in (st.input_summary or ""), (st.name, st.input_summary)
    assert [st.position for st in page.items] == [0, 1, 2, 3]
    for st, row in zip(page.items, holders, strict=True):
        assert (st.locator.session_uuid, st.locator.agent_id, st.locator.message_uuid) == (s.session, a, row["uuid"])
    assert page.total_count == 4
    assert page.aggregates.error_count == 1  # only is_error: true counts
    assert page.aggregates.calls_by_tool == {"Bash": 1, "Read": 1, "WebFetch": 1, "Grep": 1}


def test_f1_input_summary_is_cut_short(tmp_path: Path) -> None:
    s = Sess(tmp_path, 1102)
    s.root.user("Run a long command (fxp111f1long).")
    command = "echo " + "x" * 5000
    tid = s.tid()
    _assistant(s.root, [_use(tid, "Bash", {"command": command})], "msg_f1long", _usage(1, 1))
    _result(s.root, tid, is_error=False)
    sf = s.write()

    (step,) = _page(sf).items

    assert step.input_summary
    assert len(step.input_summary) < len(command)
    assert len(step.input_summary) <= 1000
    assert step.input_summary.startswith("echo xxxx")


@pytest.mark.parametrize("case", ["current_tool_use_id", "legacy", "workflow"])
def test_f1_every_layout_gives_its_agent_transcript_calls(fx: Path, case: str) -> None:
    agent_id = min(CASES[case]["agents"])
    path = _case_file(fx, case, f"agent-{agent_id}.jsonl")
    want = _calls(path)
    assert want, "the fixture agent makes calls"

    page = _page(_case(fx, case), agent_id)

    assert [st.tool_use_id for st in page.items] == [b["id"] for _, b in want]
    assert [st.locator.message_uuid for st in page.items] == [u for u, _ in want]
    assert {st.locator.agent_id for st in page.items} == {agent_id}


# ---------------------------------------------------------------------------
# F2: elapsed_ms is the observed call-to-result time
# ---------------------------------------------------------------------------


def test_f2_elapsed_ms_is_the_observed_time_not_the_reported_duration(tmp_path: Path) -> None:
    s = Sess(tmp_path, 1201)
    s.root.user("Time the calls (fxp111f2).")
    at = T0 + timedelta(days=1)
    t_agent, t_untimed, t_open = s.tid(), s.tid(), s.tid()
    call = _assistant(s.root, [_use(t_agent, "Agent", gen.agent_input("Wait for it.", "Wait"))], "msg_f2a", _usage(1, 1))
    call["timestamp"] = _ts(at)
    res = _result(s.root, t_agent, is_error=False, tur={
        "content": [{"type": "text", "text": "Waited."}], "status": "completed", "totalDurationMs": 1000})
    res["timestamp"] = _ts(at + timedelta(seconds=14))
    untimed = _assistant(s.root, [_use(t_untimed, "Bash", {"command": "true"})], "msg_f2b", _usage(1, 1))
    del untimed["timestamp"]
    _result(s.root, t_untimed, is_error=False)
    _assistant(s.root, [_use(t_open, "Bash", {"command": "sleep 99"})], "msg_f2c", _usage(1, 1))
    sf = s.write()

    steps = {st.tool_use_id: st for st in _page(sf).items}

    timed = steps[t_agent]
    assert timed.started_at == at
    assert timed.ended_at == at + timedelta(seconds=14)
    assert timed.elapsed_ms == 14_000
    assert (steps[t_untimed].started_at, steps[t_untimed].elapsed_ms) == (None, None)
    assert (steps[t_open].ended_at, steps[t_open].elapsed_ms, steps[t_open].result_state) == (None, None, "missing")


# ---------------------------------------------------------------------------
# F3: parallel grouping by message.id
# ---------------------------------------------------------------------------


def test_f3_calls_of_one_message_id_share_a_group_and_others_never_group(tmp_path: Path) -> None:
    s = Sess(tmp_path, 1301)
    a = gen.aid(1301, 1)
    s.root.user("Fan out (fxp111f3).")
    ag = s.agent(a, "Read three things at once.")
    c = [gen.tuid(1301, 100 + k) for k in range(8)]
    same = T0 + timedelta(days=2)
    _assistant(ag, [_use(c[0], "Bash", {"command": "ls"}), _use(c[1], "Read", {"file_path": "/x/a"})], "msg_par", _usage(1, 1))
    _assistant(ag, [_use(c[2], "Grep", {"pattern": "y"})], "msg_par", _usage(1, 2))  # a streamed row of the same message
    for tid in c[:3]:
        _result(ag, tid, is_error=False)
    _assistant(ag, [_use(c[3], "Bash", {"command": "a"}), _use(c[4], "Bash", {"command": "b"})], None, _usage(1, 1))
    _assistant(ag, [_use(c[5], "Bash", {"command": "c"})], None, _usage(1, 1))
    _assistant(ag, [_use(c[6], "Bash", {"command": "d"})], "msg_x", _usage(1, 1))["timestamp"] = _ts(same)
    _assistant(ag, [_use(c[7], "Bash", {"command": "e"})], "msg_y", _usage(1, 1))["timestamp"] = _ts(same)
    sf = s.write()

    page = _page(sf, a)

    assert [st.tool_use_id for st in page.items] == c
    assert [st.parallel_group for st in page.items] == [
        "msg_par", "msg_par", "msg_par", None, None, None, "msg_x", "msg_y"]


# ---------------------------------------------------------------------------
# F4: pages (bounded, batch-aligned, both directions)
# ---------------------------------------------------------------------------


def _singles(t: gen.Transcript, ids: list[str], tag: str) -> None:
    for k, tid in enumerate(ids):
        _assistant(t, [_use(tid, "Bash", {"command": f"echo {tag}{k}"})], f"msg_{tag}{k:04d}", _usage(1, 1))


def test_f4_a_batch_that_crosses_the_page_boundary_is_not_split(tmp_path: Path) -> None:
    s = Sess(tmp_path, 1401)
    a = gen.aid(1401, 1)
    s.root.user("Many calls (fxp111f4a).")
    ag = s.agent(a, "Run 63 commands.")
    before = [gen.tuid(1401, 100 + k) for k in range(48)]
    batch = [gen.tuid(1401, 200 + k) for k in range(5)]
    after = [gen.tuid(1401, 300 + k) for k in range(10)]
    _singles(ag, before, "pre")
    _assistant(ag, [_use(tid, "Read", {"file_path": f"/x/{tid}"}) for tid in batch], "msg_batch", _usage(1, 1))
    _singles(ag, after, "post")
    sf = s.write()

    first = _page(sf, a, limit=LIMIT)
    pages = _walk(first, lambda cur: _page(sf, a, cursor=cur, limit=LIMIT), "cursor_after")

    assert first.cursor_before is None
    assert _ids(pages) == before + batch + after
    assert all(len(p.items) <= LIMIT for p in pages)
    assert sum(1 for p in pages if any(st.parallel_group == "msg_batch" for st in p.items)) == 1
    assert all(st.batch_size is None for p in pages for st in p.items)
    assert {p.total_count for p in pages} == {63}


def test_f4_a_batch_larger_than_a_page_is_one_summary_item_with_paged_detail(tmp_path: Path) -> None:
    s = Sess(tmp_path, 1402)
    a = gen.aid(1402, 1)
    s.root.user("A huge batch (fxp111f4b).")
    ag = s.agent(a, "Read 60 files at once.")
    head = [gen.tuid(1402, 100 + k) for k in range(3)]
    huge = [gen.tuid(1402, 200 + k) for k in range(60)]
    tail = [gen.tuid(1402, 400 + k) for k in range(3)]
    _singles(ag, head, "head")
    for tid in huge:  # streamed: one row per call, one message.id
        _assistant(ag, [_use(tid, "Read", {"file_path": f"/x/{tid}"})], "msg_huge", _usage(1, 1))
    _singles(ag, tail, "tail")
    sf = s.write()

    pages = _walk(_page(sf, a, limit=LIMIT), lambda cur: _page(sf, a, cursor=cur, limit=LIMIT), "cursor_after")
    items = [st for p in pages for st in p.items]

    summaries = [st for st in items if st.batch_size is not None]
    assert [(st.batch_size, st.parallel_group) for st in summaries] == [(60, "msg_huge")]
    assert [st.tool_use_id for st in items if st.batch_size is None] == head + tail
    assert not any(st.parallel_group == "msg_huge" and st.batch_size is None for st in items)
    assert [st.batch_size is not None for st in items] == [False] * 3 + [True] + [False] * 3
    assert all(len(p.items) <= LIMIT for p in pages)
    assert {p.total_count for p in pages} == {66}

    detail = _walk(_page(sf, a, limit=LIMIT, group="msg_huge"),
                   lambda cur: _page(sf, a, cursor=cur, limit=LIMIT, group="msg_huge"), "cursor_after")
    assert _ids(detail) == huge
    assert all(len(p.items) <= LIMIT for p in detail)
    assert all(st.batch_size is None and st.parallel_group == "msg_huge" for p in detail for st in p.items)


def test_f4_the_root_opens_on_its_last_page_and_the_cursors_walk_both_ways(tmp_path: Path) -> None:
    s = Sess(tmp_path, 1403)
    s.root.user("The root's own calls (fxp111f4c).")
    a, t = gen.aid(1403, 1), s.tid()
    gen.spawn(s.root, "Agent", t, a, "Side work.", "Side", "current_finished", "Side done.")
    ag = s.agent(a, "Side work.", tool_use_id=t)
    _singles(ag, [gen.tuid(1403, 900 + k) for k in range(7)], "agent")  # never the root's steps
    own = [gen.tuid(1403, 100 + k) for k in range(130)]
    _singles(s.root, own, "root")
    sf = s.write()
    every = [t, *own]

    last = _page(sf, None, from_end=True, limit=LIMIT)

    assert last.cursor_after is None
    assert own[-1] in [st.tool_use_id for st in last.items]
    back = _walk(last, lambda cur: _page(sf, None, cursor=cur, limit=LIMIT), "cursor_before")
    for later, earlier in itertools.pairwise(back):
        assert max(st.position for st in earlier.items) < min(st.position for st in later.items)
    walked_back = sorted((st for p in back for st in p.items), key=lambda st: st.position)
    assert [st.tool_use_id for st in walked_back] == every
    assert all(len(p.items) <= LIMIT for p in back)

    forward = _walk(back[-1], lambda cur: _page(sf, None, cursor=cur, limit=LIMIT), "cursor_after")
    assert back[-1].cursor_before is None
    assert _ids(forward) == every
    assert _ids(_walk(_page(sf, None, limit=LIMIT), lambda cur: _page(sf, None, cursor=cur, limit=LIMIT),
                      "cursor_after")) == every
    assert {p.total_count for p in forward} == {131}


# ---------------------------------------------------------------------------
# F5: aggregates cover the whole transcript
# ---------------------------------------------------------------------------


def test_f5_every_page_reports_the_totals_of_the_whole_transcript(tmp_path: Path) -> None:
    s = Sess(tmp_path, 1501)
    a = gen.aid(1501, 1)
    s.root.user("A long agent (fxp111f5).")
    ag = s.agent(a, "Run 120 calls.")
    errors = {5, 50, 100}
    for k in range(120):
        tid = gen.tuid(1501, 100 + k)
        if k % 3 == 0:
            ag.call(tid, "Read", {"file_path": f"/x/{k}"})
        else:
            ag.call(tid, "Bash", {"command": f"echo {k}"})
        _result(ag, tid, is_error=True if k in errors else (NO_FLAG if k % 2 else False))
    sf = s.write()
    path = _agent_path(s, a)
    names = [b["name"] for _, b in _calls(path)]
    want_tools = {n: names.count(n) for n in set(names)}
    want_errors = sum(1 for r in _rows(path) for b in (r.get("message") or {}).get("content") or []
                      if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error") is True)
    want_tokens, records, with_usage = _independent_tokens(path)

    pages = _walk(_page(sf, a, limit=LIMIT), lambda cur: _page(sf, a, cursor=cur, limit=LIMIT), "cursor_after")

    assert len(pages) == 3
    assert (want_tools, want_errors) == ({"Read": 40, "Bash": 80}, 3)
    for p in pages:
        assert p.total_count == 120
        assert p.aggregates.calls_by_tool == want_tools
        assert p.aggregates.error_count == want_errors
        assert _tokens(p) == want_tokens == (14_400, 3_600, 0, 0, 18_000)
        assert (p.coverage.records, p.coverage.records_with_usage) == (records, with_usage) == (120, 120)


# ---------------------------------------------------------------------------
# F6: turns and targets
# ---------------------------------------------------------------------------


def test_f6_turn_index_counts_only_real_user_prompts(tmp_path: Path) -> None:
    s = Sess(tmp_path, 1601)
    c1, c2, c3 = s.tid(), s.tid(), s.tid()
    s.root.user("First prompt (fxp111f6a).")
    s.root.call(c1, "Bash", {"command": "ls"})
    _result(s.root, c1, is_error=False)
    s.root.user(gen.notification(gen.aid(1601, 9), gen.tuid(1601, 99), "Old task", "Done.", s.session),
                origin={"kind": "task-notification"}, promptSource="system")
    s.root.call(c2, "Bash", {"command": "pwd"})
    _result(s.root, c2, is_error=False)
    s.root.user("Second prompt (fxp111f6b).")
    s.root.call(c3, "Bash", {"command": "date"})
    _result(s.root, c3, is_error=False)
    sf = s.write()

    page = _page(sf)

    assert [(st.tool_use_id, st.turn_index) for st in page.items] == [(c1, 1), (c2, 1), (c3, 2)]


def test_f6_targets_are_set_only_for_verified_links(tmp_path: Path) -> None:
    from backend.cc_subagent_graph import build_graph

    s = Sess(tmp_path, 1602)
    s.root.user("Delegate (fxp111f6t).")
    a_agent, a_task, a_wf = gen.aid(1602, 1), gen.aid(1602, 2), gen.aid(1602, 3)
    x1, x2 = gen.aid(1602, 4), gen.aid(1602, 5)
    t_agent, t_task, t_wf, t_x1, t_x2, t_bash = (s.tid() for _ in range(6))
    run = "wf_p111-0f6"
    gen.spawn(s.root, "Agent", t_agent, a_agent, "Agent work.", "Agent work", "current_finished", "A done.")
    s.agent(a_agent, "Agent work.", tool_use_id=t_agent)
    gen.spawn(s.root, "Task", t_task, a_task, "Task work.", "Task work", "older_finished", "T done.")
    s.agent(a_task, "Task work.", tool_use_id=t_task)
    s.root.call(t_wf, "Workflow", {"description": "Review", "workflow": "fixture-review"})
    s.root.result(t_wf, [{"type": "text", "text": f"Workflow {run} finished."}],
                  {"runId": run, "status": "completed", "agentCount": 1})
    s.agent(a_wf, "Workflow step.", rel=f"workflows/{run}/",
            meta=gen.meta("Step", agent_type="workflow-step", workflowPhase="read"))
    s.files[s.project_dir / s.session / "subagents" / "workflows" / run / "journal.jsonl"] = gen.jsonl(
        [{"type": "started", "agentId": a_wf, "label": "Step", "phase": "read", "timestamp": _ts(T0)}])
    for t, x in ((t_x1, x1), (t_x2, x2)):  # equal prompts and no exact evidence: ambiguous
        gen.spawn(s.root, "Agent", t, None, "Same task.", "Same", "oldest", "Same done.")
        s.agent(x, "Same task.")
    s.root.call(t_bash, "Bash", {"command": "ls"})
    _result(s.root, t_bash, is_error=False)
    sf = s.write()
    g = build_graph(sf)
    nodes = {n.id: n for n in g.agents}
    assert (nodes[a_agent].link_quality, nodes[a_agent].tool_use_id) == ("exact", t_agent)
    assert (nodes[a_task].link_quality, nodes[a_task].tool_use_id) == ("exact", t_task)
    assert {nodes[x1].link_quality, nodes[x2].link_quality} == {"ambiguous"}
    assert [(w.run_id, w.tool_use_id) for w in g.workflows] == [(run, t_wf)]

    targets = {st.tool_use_id: st.target for st in _page(sf).items}

    assert targets == {t_agent: a_agent, t_task: a_task, t_wf: run, t_x1: None, t_x2: None, t_bash: None}


# ---------------------------------------------------------------------------
# B6: tokens from the last usage of each message
# ---------------------------------------------------------------------------


def test_b6_tokens_use_the_last_valid_usage_of_each_message_per_transcript(tmp_path: Path) -> None:
    s = Sess(tmp_path, 1701)
    a = gen.aid(1701, 1)
    s.root.user("Count tokens (fxp111b6).")
    _assistant(s.root, [{"type": "text", "text": "root"}], "msg_A", _usage(1000, 1000, 0, 0))  # same id, other file
    ag = s.agent(a, "Stream some replies.")
    c1, c2, c3 = (gen.tuid(1701, 100 + k) for k in range(3))
    _assistant(ag, [{"type": "text", "text": "a"}], "msg_A", _usage(10, 1, 0, 100))
    _assistant(ag, [_use(c1, "Bash", {"command": "ls"})], "msg_A", _usage(10, 5, 0, 100))
    _assistant(ag, [_use(c2, "Bash", {"command": "pwd"})], "msg_A", _usage(10, 9, 2, 100))
    _assistant(ag, [{"type": "text", "text": "tail"}], "msg_A")  # a later row without usage: ignored
    _assistant(ag, [{"type": "text", "text": "x"}], None, _usage(5, 1, 0, 0))  # no message.id: its own group
    _assistant(ag, [{"type": "text", "text": "y"}], None, _usage(7, 2, 0, 0))
    _assistant(ag, [_use(c3, "Read", {"file_path": "/x"})], "msg_B", _usage(20, 3, 0, 0))
    _assistant(ag, [{"type": "text", "text": "z"}], "msg_C")  # no usage at all
    sf = s.write()

    page = _page(sf, a)

    assert _tokens(page) == (42, 15, 2, 100, 159)
    assert (page.coverage.records, page.coverage.records_with_usage) == (5, 4)
    assert _tokens(page) == _independent_tokens(_agent_path(s, a))[0]
    assert [st.parallel_group for st in page.items] == ["msg_A", "msg_A", "msg_B"]
    assert _tokens(_page(sf)) == (1000, 1000, 0, 0, 2000)  # the root's own file only


def test_b6_a_component_that_no_record_reports_is_unknown_not_zero(tmp_path: Path) -> None:
    s = Sess(tmp_path, 1702)
    partial, none = gen.aid(1702, 1), gen.aid(1702, 2)
    s.root.user("Missing usage (fxp111b6m).")
    pa = s.agent(partial, "Partial usage.")
    _assistant(pa, [_use(gen.tuid(1702, 100), "Bash", {"command": "ls"})], "msg_p1", _usage(4, 2))
    na = s.agent(none, "No usage.")
    _assistant(na, [_use(gen.tuid(1702, 200), "Bash", {"command": "ls"})], "msg_n1")
    _assistant(na, [{"type": "text", "text": "done"}], "msg_n2")
    sf = s.write()

    assert _tokens(_page(sf, partial)) == (4, 2, None, None, 6)
    empty = _page(sf, none)
    assert _tokens(empty) == (None, None, None, None, None)
    assert (empty.coverage.records, empty.coverage.records_with_usage) == (2, 0)
    assert empty.total_count == 1


# ---------------------------------------------------------------------------
# A11 (steps): a ghost without progress records
# ---------------------------------------------------------------------------


def test_a11_a_ghost_without_progress_has_no_steps_and_unknown_tokens(fx_rw: Path) -> None:
    from backend.cc_subagent_graph import build_graph

    sf = _case(fx_rw, "ghost")
    ghosts = CASES["ghost"]["ghosts"]
    nodes = {n.id: n for n in build_graph(sf).agents}
    assert {nodes[g].kind for g in ghosts} == {"ghost"}

    for g in ghosts:
        page = _page(sf, g)
        assert (page.items, page.total_count) == ([], 0)
        assert _tokens(page) == (None, None, None, None, None)  # unavailable, never 0 tokens
        assert (page.aggregates.calls_by_tool, page.aggregates.error_count) == ({}, 0)
        assert page.coverage.records_with_usage == 0
        assert (page.cursor_before, page.cursor_after) == (None, None)

    root_targets = {st.tool_use_id: st.target for st in _page(sf).items}
    assert sorted(t for t in root_targets.values() if t) == sorted(ghosts)

    g = ghosts[0]
    t = gen.agent_file("p111/ghost-back", sf.stem, g, "Quick check 1.", "Check 1 passed.", T0, tools=1)
    path = sf.parent / sf.stem / "subagents" / f"agent-{g}.jsonl"
    fs_path(path.parent).mkdir(parents=True, exist_ok=True)
    fs_path(path).write_bytes(t.bytes())
    assert [st.tool_use_id for st in _page(sf, g).items] == [b["id"] for _, b in _calls(path)]


# ---------------------------------------------------------------------------
# A12: legacy progress rows are not counted twice
# ---------------------------------------------------------------------------


def test_a12_progress_rows_beside_a_transcript_add_no_steps(fx: Path) -> None:
    sf = _case(fx, "progress_2026_03")
    (agent,) = CASES["progress_2026_03"]["agents"]
    path = _case_file(fx, "progress_2026_03", f"agent-{agent}.jsonl")
    want = [b["id"] for _, b in _calls(path)]
    progress_ids = {r["data"]["message"]["message"]["content"][0]["id"] for r in _rows(sf) if r.get("type") == "progress"}
    assert len(want) == 2 and len(progress_ids) == 2

    page = _page(sf, agent)

    assert [st.tool_use_id for st in page.items] == want
    assert page.aggregates.calls_by_tool == {"Bash": 2}
    assert page.total_count == 2
    assert _tokens(page) == _independent_tokens(path)[0]
    root = _page(sf)
    assert [st.tool_use_id for st in root.items] == [b["id"] for _, b in _calls(sf)]
    assert not progress_ids & {st.tool_use_id for st in root.items}


def test_a12_a_ghost_gets_its_verified_progress_steps_once(tmp_path: Path) -> None:
    from backend.cc_subagent_graph import ghost_progress

    s = Sess(tmp_path, 1801)
    g, other = gen.aid(1801, 1), gen.aid(1801, 2)
    t = s.tid()
    c1, c2, c_other, c_wrong = (gen.tuid(1801, 100 + k) for k in range(4))
    s.root.user("Index (fxp111a12).")
    s.root.call(t, "Task", gen.agent_input("Index the repo files.", "Index repo"))

    def progress(agent: str, parent: str, key: str, block: dict[str, Any]) -> dict[str, Any]:
        return s.root.row("progress", None, toolUseID=f"agent_msg_{key}", parentToolUseID=parent, data={
            "type": "agent_progress", "agentId": agent, "prompt": "Index the repo files.", "normalizedMessages": [],
            "message": {"type": "assistant", "uuid": gen._uuid(f"p111/{key}"), "timestamp": _ts(T0),
                        "message": {"role": "assistant", "id": f"msg_{key}", "model": gen.MODEL, "content": [block]}}})

    first = progress(g, t, "p1", _use(c1, "Bash", {"command": "ls dir0"}))
    dup = progress(g, t, "p1", _use(c1, "Bash", {"command": "ls dir0"}))  # the same record again
    second = progress(g, t, "p2", _use(c2, "Read", {"file_path": "/x/README.md"}))
    progress(other, t, "p3", _use(c_other, "Bash", {"command": "ls other"}))  # another agent's identity
    progress(g, gen.tuid(1801, 99), "p4", _use(c_wrong, "Bash", {"command": "ls wrong"}))  # another call
    s.root.result(t, [{"type": "text", "text": "Indexed."}], gen.tool_use_result(
        "older_finished", agent_id=g, prompt="Index the repo files.", text="Indexed.", description="Index repo",
        session=s.session))
    sf = s.write()
    assert len(ghost_progress(sf, g)) == 2

    page = _page(sf, g)

    assert [st.tool_use_id for st in page.items] == [c1, c2]
    assert [st.name for st in page.items] == ["Bash", "Read"]
    assert page.total_count == 2
    assert page.aggregates.calls_by_tool == {"Bash": 1, "Read": 1}
    assert {(st.locator.session_uuid, st.locator.agent_id) for st in page.items} == {(s.session, None)}
    assert page.items[0].locator.message_uuid in {first["uuid"], dup["uuid"]}
    assert page.items[1].locator.message_uuid == second["uuid"]
    # The result's reported usage (1,500 tokens) is invocation usage: never added to the steps' totals.
    assert page.aggregates.tokens.total_tokens is None
    assert [st.tool_use_id for st in _page(sf).items] == [t]  # no progress call is a root step


# ---------------------------------------------------------------------------
# CX7: Codex steps never group; is_error is null without a status
# ---------------------------------------------------------------------------


def test_cx7_codex_steps_never_group_and_is_error_is_null_without_a_status(codex_env: Any) -> None:  # noqa: F811
    from backend.tests.fixtures.subagents_gen import (
        CX_CWD,
        cx,
        cx_rollout,
        spawn_item,
        thread_spawn,
    )

    root, child = cx(0xF0), cx(0xF1)
    started = gen.CX_T0 + timedelta(hours=5)
    ok = cf.command_item("item-f0-cmd1", ["ls", "src"], cwd=CX_CWD, output="a.py\n")
    failed = cf.command_item("item-f0-cmd2", ["false"], cwd=CX_CWD, output="", exit_code=1)
    no_status = cf.command_item("item-f0-cmd3", ["pwd"], cwd=CX_CWD, output="/\n")
    del no_status["status"]
    prompt = "Count the tests (fxp111cx)."
    spawn = spawn_item("item-f0-spawn", root, [child], prompt, {child: {"completed": "12 tests."}})
    assert (ok["status"], failed["status"]) == ("completed", "failed")
    adapter = codex_env([
        (root, started, cx_rollout(root, started, "Inspect the repo (fxp111cxroot).", "Done.",
                                   items=(ok, failed, no_status, spawn))),
        (child, started + timedelta(minutes=1), cx_rollout(
            child, started + timedelta(minutes=1), prompt, "12 tests.",
            source=thread_spawn(root, 1, "/root/counter", "Counter"), thread_source="subagent",
            agent_nickname="Counter")),
    ])

    page = _codex_page(adapter, root)

    steps = {st.tool_use_id: st for st in page.items}
    assert list(steps) == ["item-f0-cmd1", "item-f0-cmd2", "item-f0-cmd3", "item-f0-spawn"]
    assert all(st.parallel_group is None for st in page.items)  # one turn, still never grouped
    assert steps["item-f0-cmd3"].is_error is None
    assert steps["item-f0-cmd2"].is_error is True
    assert steps["item-f0-spawn"].name == "spawn_agent"
    assert steps["item-f0-spawn"].target == child
    assert all(steps[i].target is None for i in ("item-f0-cmd1", "item-f0-cmd2", "item-f0-cmd3"))
    assert "ls" in (steps["item-f0-cmd1"].input_summary or "")
    assert {(st.locator.session_uuid, st.locator.agent_id) for st in page.items} == {(root, None)}
    assert page.total_count == 4
    assert page.aggregates.error_count == 1

    child_page = _codex_page(adapter, child)
    assert (child_page.items, child_page.total_count) == ([], 0)


# ---------------------------------------------------------------------------
# Cowork: an agent's steps come from its own transcript
# ---------------------------------------------------------------------------


def test_cowork_agent_steps_come_from_its_transcript(tmp_path: Path) -> None:
    from backend.cowork_subagents import read_cowork_agent

    audit = gen.Audit(gen.cw(0x46F2), gen.CW_T0)
    call, t1, t2, main_bash = "toolu_01FXCWP111AGENT0001", "toolu_01FXCWP111BASH00001", "toolu_01FXCWP111READ00001", \
        "toolu_01FXCWP111MAIN00001"
    audit.user("Tidy the notes (fxp111cw).")
    audit.assistant(_use(main_bash, "Bash", {"command": "ls notes"}))
    audit.result(main_bash, "a.md\n")
    audit.assistant(_use(call, "Agent", gen.agent_input("Check the notes.", "Check notes")))
    audit.user([{"type": "text", "text": "Check the notes."}], call)
    audit.assistant(_use(t1, "Bash", {"command": "wc -l notes/a.md"}),
                    _use(t2, "Read", {"file_path": "/w/notes/b.md"}), parent=call)
    audit.user([{"type": "tool_result", "tool_use_id": t1, "content": "no such file", "is_error": True},
                {"type": "tool_result", "tool_use_id": t2, "content": "b"}], call)
    audit.assistant({"type": "text", "text": "One file is missing."}, parent=call)
    audit.result(call, "One file is missing.")
    audit.assistant({"type": "text", "text": "Done."})
    session_dir = tmp_path / f"local_{audit.session}"
    fs_path(session_dir).mkdir()
    fs_path(session_dir / "audit.jsonl").write_bytes(gen.jsonl(audit.rows))
    assert read_cowork_agent(session_dir, call) is not None

    page = _cowork_page(session_dir, call)

    assert [st.tool_use_id for st in page.items] == [t1, t2]  # not the main agent's Bash
    assert [st.name for st in page.items] == ["Bash", "Read"]
    assert [st.is_error for st in page.items] == [True, None]
    assert [st.result_state for st in page.items] == ["present", "present"]
    assert "wc -l" in (page.items[0].input_summary or "")
    assert "b.md" in (page.items[1].input_summary or "")
    assert {(st.locator.session_uuid, st.locator.agent_id) for st in page.items} == {(audit.session, call)}
    assert page.total_count == 2
    assert page.aggregates.error_count == 1
