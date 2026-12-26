"""G5 (#170): Antigravity subagents and the messages between conversations.

Acceptance tests from the G5 brief and plan v5 (A7, A13, 4.1), on the model of
the Codex tests (``test_46_codex_graph.py``, ``test_codex_subagents.py``, and
the Codex part of ``test_peer_messages.py``). Every test builds synthetic
homes with ``backend.tests.antigravity_fake`` and copies them with the G3
copier (``sync_home`` inside ``run_locked_pass``); nothing reads a real
``~/.gemini``.

Interface (G5 brief):

- ``backend.antigravity.subagents.build_antigravity_graph(adapter, uuid)``: the
  ``SubagentGraph`` of the tree that holds ``uuid``, rooted at its root
  conversation, in the shape of ``build_codex_graph``; None for an unknown id.
- A child's parent comes from, in this order: the parent's ``invoke_subagent``
  block (``child_conversation_id``, G1), the archived
  ``subagents/<parent>/<child>.json``, the child's summary
  ``parent_conversation_id`` (G2 fills it from ``conversation_parents`` too).
  A self-link, a cycle, or two different parents makes no link.
- List rows: ``subagent_count`` counts all descendants.
- The detail: the ``invoke_subagent`` block gets ``subagent_ref`` with
  ``conversation_uuid`` = the child and ``description`` = the call's ``Role``;
  a child has ``parent_uuid`` (the breadcrumb, as for a Codex thread); the
  graph route of a child gives its root's graph (the Activity center).
- Messages (#91): a ``send_message`` call and the archived
  ``messages/<id>/*.json`` become messages between conversations (the
  ``peers`` of a detail and ``store.peer_graph``). A message in a transcript
  ``SYSTEM_MESSAGE`` and in a sidecar shows once; ``hideFromUser`` stays a
  folded notice.
- ``ANTIGRAVITY_PROJECTION_VERSION`` goes up.

Reading of the brief (see the report): "in this order" is a precedence. When
two kinds of evidence name different parents, the first kind wins; "two
different parents" is two claims of the same kind (here: two parents'
``invoke_subagent`` blocks name one child).

"""

from __future__ import annotations

import builtins
import io
import json
import os
import tempfile
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from backend.long_paths import display_path
from backend.tests import antigravity_fake as af
from backend.tests._platform_home import patch_home

SOURCE = "ANTIGRAVITY"

W = af.CLI_WORK
T = datetime(2026, 12, 19, 9, 0, 0, tzinfo=UTC)


def _gid(n: int) -> str:
    return f"a6000000-0000-4000-8000-{0x500 + n:012x}"


# The extra cases of this file, in the CLI home (the fake's ids are 0x1xx-0x3xx).

#: Depth 2: NEST_ROOT -> NEST_MID -> NEST_LEAF, each by block, sidecar, and summary.
NEST_ROOT, NEST_MID, NEST_LEAF = _gid(0x01), _gid(0x02), _gid(0x03)
#: Only the parent's invoke_subagent block names the child.
BLOCK_P, BLOCK_C = _gid(0x11), _gid(0x12)
#: Only the archived subagents/<parent>/<child>.json names the child.
SIDECAR_P, SIDECAR_C = _gid(0x21), _gid(0x22)
#: Only the child's summary parent_conversation_id names the parent.
SUMMARY_P, SUMMARY_C = _gid(0x31), _gid(0x32)
#: Only the conversation_parents table names the parent (G2 fills the summary value).
TABLE_P, TABLE_C = _gid(0x41), _gid(0x42)
#: The block of PREC_B1 names PREC_BX; the child's summary names PREC_B2.
PREC_B1, PREC_B2, PREC_BX = _gid(0x51), _gid(0x52), _gid(0x53)
#: The sidecar of PREC_S1 names PREC_SX; the child's summary names PREC_S2.
PREC_S1, PREC_S2, PREC_SX = _gid(0x61), _gid(0x62), _gid(0x63)
#: The blocks of two conversations name one child.
TWO_P1, TWO_P2, TWO_X = _gid(0x71), _gid(0x72), _gid(0x73)
#: Its own summary names it as its parent.
SELF_SUMMARY = _gid(0x81)
#: Its own invoke_subagent block names it.
SELF_BLOCK = _gid(0x82)
#: Each one's summary names the other.
CYCLE_A, CYCLE_B = _gid(0x91), _gid(0x92)
#: Its summary names a parent that is not in the archive.
ORPHAN, NOT_ARCHIVED = _gid(0xA1), _gid(0xAF)
#: SM_CHILD sends to SM_PARENT; the message is only in SM_PARENT's messages/ sidecar.
SM_PARENT, SM_CHILD, SM_MSG = _gid(0xB1), _gid(0xB2), _gid(0xBF)

SM_REPORT = "Shed inventory: 3 rakes, 2 hoes (fxagsidecaronly)."


# ---------------------------------------------------------------------------
# Building the extra cases with the fake's public helpers
# ---------------------------------------------------------------------------


def _lines(
    home: Path,
    t: datetime,
    *,
    prompt: str | None = None,
    sender: str | None = None,
    spawns: tuple[tuple[str, str | None], ...] = (),
    send_to: tuple[str, str] | None = None,
) -> list[dict[str, Any] | str]:
    """A user prompt (or a task from ``sender``), one invoke_subagent call per
    ``(role, child)`` (``child`` None: a result that names no child), an
    optional send_message, and a last reply."""
    if sender is not None:
        lines: list[dict[str, Any] | str] = [af.system_message(0, t, sender, f"Task from {sender[-3:]}.")]
    else:
        lines = [af.user_input(0, t, prompt or "Count the beds.")]
    i = 1
    for role, child in spawns:
        lines.append(af.planner(i, t, tool_calls=[
            af.tool_call("invoke_subagent", Prompt=f"Do the {role} task.", Role=role, TypeName="self")]))
        body = af.subagent_created(home, child, W) if child else "The subagent could not be started."
        lines.append(af.result(i + 1, t + timedelta(seconds=i), body))
        i += 2
    if send_to is not None:
        recipient, text = send_to
        lines.append(af.planner(i, t, tool_calls=[af.tool_call("send_message", Message=text, Recipient=recipient)]))
        lines.append(af.result(i + 1, t + timedelta(seconds=i), f'Message sent to "{recipient}".'))
        i += 2
    lines.append(af.planner(i, t + timedelta(seconds=i), content="Done."))
    return lines


@dataclass
class _Case:
    conv: str
    lines: list[dict[str, Any] | str]
    parent: str = ""
    depth: int | None = None
    title: str = ""
    sidecars: tuple[tuple[str, str, int], ...] = ()  # (child, role, spawn step)
    messages: list[dict[str, Any]] = field(default_factory=list)


def _cases(home: Path) -> list[_Case]:
    t = T
    out: list[_Case] = []

    def at(minutes: int) -> datetime:
        return t + timedelta(minutes=minutes)

    out += [
        _Case(NEST_ROOT, _lines(home, at(0), prompt="Nest root.", spawns=(("Mid Counter", NEST_MID),)),
              title="Nest root", sidecars=((NEST_MID, "Mid Counter", 2),)),
        _Case(NEST_MID, _lines(home, at(1), sender=NEST_ROOT, spawns=(("Leaf Counter", NEST_LEAF),)),
              parent=NEST_ROOT, sidecars=((NEST_LEAF, "Leaf Counter", 2),)),
        _Case(NEST_LEAF, _lines(home, at(2), sender=NEST_MID), parent=NEST_MID, depth=2),
        _Case(BLOCK_P, _lines(home, at(10), prompt="Block parent.", spawns=(("Block Child", BLOCK_C),)),
              title="Block parent"),
        _Case(BLOCK_C, _lines(home, at(11), sender=BLOCK_P)),
        _Case(SIDECAR_P, _lines(home, at(20), prompt="Sidecar parent.", spawns=(("Sidecar Child", None),)),
              title="Sidecar parent", sidecars=((SIDECAR_C, "Sidecar Child", 2),)),
        _Case(SIDECAR_C, _lines(home, at(21), sender=SIDECAR_P)),
        _Case(SUMMARY_P, _lines(home, at(30), prompt="Summary parent."), title="Summary parent"),
        _Case(SUMMARY_C, _lines(home, at(31), sender=SUMMARY_P), parent=SUMMARY_P),
        _Case(TABLE_P, _lines(home, at(40), prompt="Table parent."), title="Table parent"),
        _Case(TABLE_C, _lines(home, at(41), sender=TABLE_P)),
        _Case(PREC_B1, _lines(home, at(50), prompt="Block wins.", spawns=(("Prec Child", PREC_BX),)),
              title="Block wins"),
        _Case(PREC_B2, _lines(home, at(51), prompt="Summary loses."), title="Summary loses"),
        _Case(PREC_BX, _lines(home, at(52), sender=PREC_B1), parent=PREC_B2),
        _Case(PREC_S1, _lines(home, at(60), prompt="Sidecar wins.", spawns=(("Prec Child", None),)),
              title="Sidecar wins", sidecars=((PREC_SX, "Prec Child", 2),)),
        _Case(PREC_S2, _lines(home, at(61), prompt="Summary loses too."), title="Summary loses too"),
        _Case(PREC_SX, _lines(home, at(62), sender=PREC_S1), parent=PREC_S2),
        _Case(TWO_P1, _lines(home, at(70), prompt="First claim.", spawns=(("Twin", TWO_X),)), title="First claim"),
        _Case(TWO_P2, _lines(home, at(71), prompt="Second claim.", spawns=(("Twin", TWO_X),)), title="Second claim"),
        _Case(TWO_X, _lines(home, at(72), prompt="Claimed twice.")),
        _Case(SELF_SUMMARY, _lines(home, at(80), prompt="My own parent."), parent=SELF_SUMMARY, title="Self summary"),
        _Case(SELF_BLOCK, _lines(home, at(81), prompt="I start myself.", spawns=(("Self", SELF_BLOCK),)),
              title="Self block"),
        _Case(CYCLE_A, _lines(home, at(90), prompt="Cycle A."), parent=CYCLE_B, title="Cycle A"),
        _Case(CYCLE_B, _lines(home, at(91), prompt="Cycle B."), parent=CYCLE_A, title="Cycle B"),
        _Case(ORPHAN, _lines(home, at(100), prompt="Lost parent."), parent=NOT_ARCHIVED, title="Orphan"),
        # The sidecar-only message: SM_PARENT's step log has no SYSTEM_MESSAGE for it.
        _Case(SM_PARENT, _lines(home, at(110), prompt="Ask the shed.", spawns=(("Shed Counter", SM_CHILD),)),
              title="Shed parent", sidecars=((SM_CHILD, "Shed Counter", 2),),
              messages=[af.agent_message(
                  SM_MSG, sender=SM_CHILD, recipient=SM_PARENT, at=at(112), title="Message from Shed Counter (self)",
                  content=SM_REPORT, tool="send_message", args={"Message": SM_REPORT, "Recipient": SM_PARENT},
                  step_index=2, root=SM_PARENT)]),
        _Case(SM_CHILD, _lines(home, at(111), sender=SM_PARENT, send_to=(SM_PARENT, SM_REPORT)), parent=SM_PARENT),
    ]
    return out


def add_g5_cases(cli: Path) -> None:
    rows = []
    for c in _cases(cli):
        af.write_conversation(cli, c.conv, c.lines)
        for child, role, spawn in c.sidecars:
            af.write_subagent(cli, c.conv, child, role, spawn, W)
        if c.messages:
            af.write_messages(cli, c.conv, c.messages)
        row = af.summary_row(c.conv, c.lines, app_data_dir=af.HOME_NAMES["cli"], workspace=W,
                             project_id=af.CLI_PROJECT, title=c.title, parent=c.parent)
        if c.depth is not None:
            row["nesting_depth"] = c.depth
        rows.append(row)
    af.add_summary_rows(cli, rows)
    af.write_parent_links(cli, {TABLE_C: TABLE_P})


# ---------------------------------------------------------------------------
# The environment
# ---------------------------------------------------------------------------


@dataclass
class AgEnv:
    tmp: Path
    cli: Path
    desktop: Path
    data_dir: Path
    claude_dir: Path

    def store(self) -> Any:
        from backend.store import ConversationStore

        return ConversationStore(data_dir=self.data_dir, claude_dir=self.claude_dir)

    def adapter(self) -> Any:
        from backend.sources.registry import get_adapter

        return get_adapter(SOURCE, self.store())  # type: ignore[arg-type]

    def archive(self, home: Path) -> Path:
        from backend.archive_sync import home_key

        return self.data_dir / "antigravity" / home_key(home)

    def copy(self) -> None:
        """One G3 copier pass over each home, as the adapter makes it."""
        from backend import config
        from backend.antigravity.copier import sync_home
        from backend.archive_sync import SyncContext, run_locked_pass

        config.get_settings.cache_clear()
        ctx = SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=10)
        for h in (self.cli, self.desktop):
            archive = self.archive(h)
            report = run_locked_pass(ctx, source_home=h, archive_dir=archive,
                                     body=lambda r, h=h, a=archive: sync_home(h, a, r))
            assert report.skipped_reason is None, report.skipped_reason

    def rows(self) -> dict[str, dict[str, Any]]:
        return {r["uuid"]: r for r in self.adapter().list_rows(full_content=False, include_phantom=False)}


def _reset() -> None:
    from backend import config
    from backend import search_index as si
    from backend.cache import clear_cache
    from backend.sources.antigravity import clear_antigravity_caches
    from backend.store import invalidate_detail_dict_cache

    si.reset_search_index_for_tests()
    invalidate_detail_dict_cache()
    clear_cache()
    clear_antigravity_caches()
    config.get_settings.cache_clear()


@pytest.fixture
def ag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[AgEnv]:
    from backend import search_index as si

    home = patch_home(monkeypatch, tmp_path / "home")
    home.mkdir()
    gemini = home / ".gemini"
    cli = af.build_antigravity_home(gemini, "cli")
    add_g5_cases(cli)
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
    monkeypatch.setenv("CLAUDE_EXPLORER_ANTIGRAVITY_HOMES", os.pathsep.join(str(h) for h in (cli, desktop)))
    monkeypatch.setattr(si, "default_index_path", lambda: tmp_path / "explorer" / "search-index.sqlite")
    _reset()
    env = AgEnv(tmp=tmp_path, cli=cli, desktop=desktop, data_dir=data_dir, claude_dir=claude_dir)
    env.copy()
    try:
        yield env
    finally:
        _reset()


@pytest.fixture
def indexed(ag: AgEnv, monkeypatch: pytest.MonkeyPatch) -> Iterator[AgEnv]:
    """``ag`` with a full search index (the peer links come from it)."""
    from backend import search_index as si

    idx = si.SearchIndex(ag.tmp / "index.sqlite")
    si.build_full_index(ag.store(), index=idx)
    monkeypatch.setattr(si, "_search_index", idx)
    try:
        yield ag
    finally:
        idx.close()


def _client() -> Any:
    from fastapi.testclient import TestClient

    from backend.main import app

    # No ``with``: the lifespan (watcher, index build) stays off.
    return TestClient(app)


def _detail(uuid: str) -> dict[str, Any]:
    from backend.store import invalidate_detail_dict_cache

    invalidate_detail_dict_cache()
    r = _client().get(f"/api/conversations/{uuid}")
    assert r.status_code == 200, r.text
    return r.json()


def _graph(ag: AgEnv, uuid: str) -> Any:
    from backend.antigravity.subagents import build_antigravity_graph
    from backend.models import SubagentGraph

    g = build_antigravity_graph(ag.adapter(), uuid)
    return None if g is None else SubagentGraph.model_validate(g)


def _route_graph(uuid: str) -> Any:
    from backend.models import SubagentGraph

    r = _client().get(f"/api/conversations/{uuid}/subagents")
    assert r.status_code == 200, r.text
    return SubagentGraph.model_validate(r.json())


def _nodes(graph: Any) -> dict[str, Any]:
    return {n.id: n for n in graph.agents}


def _spawned(graph: Any) -> set[tuple[str, str]]:
    return {(e.source, e.target) for e in graph.edges if e.kind in ("spawned", "member")}


def _invoke_block_ids(ag: AgEnv, conv: str) -> list[str]:
    """The ids of the invoke_subagent blocks of ``conv``, as G1 projects them (G4 code)."""
    data, _ = ag.adapter().find(conv)
    return [b["id"] for m in data["chat_messages"] for b in m.get("content") or []
            if b.get("type") == "tool_use" and b.get("name") == "invoke_subagent"]


def _invoke_blocks(detail: dict[str, Any]) -> list[dict[str, Any]]:
    return [b for m in detail["messages"] for b in m.get("content") or []
            if b.get("type") == "tool_use" and b.get("name") == "invoke_subagent"]


def _parent_of(ag: AgEnv, child: str) -> str | None:
    """The caller of ``child``'s node in the graph that holds it; None when it is no node."""
    g = _graph(ag, child)
    assert g is not None
    node = _nodes(g).get(child)
    return node.caller_id if node is not None else None


# ---------------------------------------------------------------------------
# The fixture itself (no coder code)
# ---------------------------------------------------------------------------


def test_the_fixture_archives_the_cases_sidecars_and_parents(ag: AgEnv) -> None:
    from backend.antigravity.summaries import read_summaries

    archive = ag.archive(ag.cli)
    snaps = {p.stem for p in (archive / "conversations").glob("*.json")}
    assert {c.conv for c in _cases(ag.cli)} <= snaps
    for parent, child in ((NEST_ROOT, NEST_MID), (NEST_MID, NEST_LEAF), (SIDECAR_P, SIDECAR_C), (PREC_S1, PREC_SX)):
        assert (archive / "subagents" / parent / f"{child}.json").is_file(), (parent, child)
    assert not (archive / "subagents" / BLOCK_P).exists()
    assert (archive / "messages" / SM_PARENT / f"{SM_MSG}.json").is_file()
    assert (archive / "messages" / af.PARENT / f"{af.MSG_TO_PARENT}.json").is_file()
    rows = read_summaries(ag.cli).rows
    assert rows is not None
    assert rows[NEST_LEAF]["parent_conversation_id"] == NEST_MID
    assert rows[NEST_LEAF]["nesting_depth"] == 2
    assert rows[TABLE_C]["parent_conversation_id"] == TABLE_P  # G2: from conversation_parents
    for conv in (BLOCK_C, SIDECAR_C, TWO_X):
        assert not rows[conv]["parent_conversation_id"], conv


def test_the_fixture_blocks_name_their_children(ag: AgEnv) -> None:
    """G1 records the child id on the block: the block evidence exists."""
    data, _ = ag.adapter().find(BLOCK_P)
    blocks = [b for m in data["chat_messages"] for b in m["content"] if b.get("name") == "invoke_subagent"]
    assert [b.get("child_conversation_id") for b in blocks] == [BLOCK_C]
    data, _ = ag.adapter().find(SIDECAR_P)
    blocks = [b for m in data["chat_messages"] for b in m["content"] if b.get("name") == "invoke_subagent"]
    assert [b.get("child_conversation_id") for b in blocks] == [None]


def test_every_case_is_its_own_row_already(ag: AgEnv) -> None:
    """G4: a child is a list row (it has a turn); G5 adds the links, never removes a row."""
    rows = ag.rows()
    for c in _cases(ag.cli):
        assert c.conv in rows, c.conv
    for conv in (af.PARENT, af.CHILD, af.DESKTOP_PARENT, af.DESKTOP_CHILD):
        assert conv in rows


# ---------------------------------------------------------------------------
# The parent link: its three sources and their order
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("parent", "child"),
    [(BLOCK_P, BLOCK_C), (SIDECAR_P, SIDECAR_C), (SUMMARY_P, SUMMARY_C), (TABLE_P, TABLE_C)],
    ids=["block", "sidecar", "summary", "table"],
)
def test_each_source_alone_links_the_child(ag: AgEnv, parent: str, child: str) -> None:
    g = _graph(ag, child)
    assert g.session_uuid == parent
    assert _nodes(g)[child].caller_id == parent
    assert _spawned(g) == {(parent, child)}
    rows = ag.rows()
    assert rows[parent]["subagent_count"] == 1
    assert rows[child]["subagent_count"] == 0


def test_the_block_wins_over_the_summary(ag: AgEnv) -> None:
    assert _graph(ag, PREC_BX).session_uuid == PREC_B1
    assert _parent_of(ag, PREC_BX) == PREC_B1
    rows = ag.rows()
    assert (rows[PREC_B1]["subagent_count"], rows[PREC_B2]["subagent_count"]) == (1, 0)


def test_the_sidecar_wins_over_the_summary(ag: AgEnv) -> None:
    assert _graph(ag, PREC_SX).session_uuid == PREC_S1
    assert _parent_of(ag, PREC_SX) == PREC_S1
    rows = ag.rows()
    assert (rows[PREC_S1]["subagent_count"], rows[PREC_S2]["subagent_count"]) == (1, 0)


def test_the_fake_parent_and_child_link_by_all_three_sources(ag: AgEnv) -> None:
    for parent, child in ((af.PARENT, af.CHILD), (af.DESKTOP_PARENT, af.DESKTOP_CHILD)):
        g = _graph(ag, child)
        assert g.session_uuid == parent
        assert _spawned(g) == {(parent, child)}


# ---------------------------------------------------------------------------
# The guards: a self-link, a cycle, two parents, a parent not in the archive
# ---------------------------------------------------------------------------


def test_two_parents_make_no_link(ag: AgEnv) -> None:
    rows = ag.rows()
    assert (rows[TWO_P1]["subagent_count"], rows[TWO_P2]["subagent_count"], rows[TWO_X]["subagent_count"]) == (0, 0, 0)
    g = _graph(ag, TWO_X)
    assert (g.session_uuid, g.agents) == (TWO_X, [])
    for p in (TWO_P1, TWO_P2):
        assert TWO_X not in _nodes(_graph(ag, p)), p
    assert _detail(TWO_X).get("parent_uuid") is None


@pytest.mark.parametrize("conv", [SELF_SUMMARY, SELF_BLOCK], ids=["summary", "block"])
def test_a_self_link_makes_no_link(ag: AgEnv, conv: str) -> None:
    assert ag.rows()[conv]["subagent_count"] == 0
    g = _graph(ag, conv)
    assert (g.session_uuid, g.agents, g.edges) == (conv, [], [])
    assert _detail(conv).get("parent_uuid") is None


def test_a_cycle_makes_no_link(ag: AgEnv) -> None:
    rows = ag.rows()
    assert (rows[CYCLE_A]["subagent_count"], rows[CYCLE_B]["subagent_count"]) == (0, 0)
    for conv in (CYCLE_A, CYCLE_B):
        g = _graph(ag, conv)
        assert (g.session_uuid, g.agents) == (conv, []), conv
        assert _detail(conv).get("parent_uuid") is None, conv


def test_a_parent_that_is_not_in_the_archive_makes_the_child_a_root(ag: AgEnv) -> None:
    """As Codex ``tree_parents``: a link needs both ends as rows."""
    g = _graph(ag, ORPHAN)
    assert (g.session_uuid, g.agents) == (ORPHAN, [])
    assert ag.rows()[ORPHAN]["subagent_count"] == 0


def test_the_guards_leave_every_row_in_the_list(ag: AgEnv) -> None:
    rows = ag.rows()
    for conv in (TWO_P1, TWO_P2, TWO_X, SELF_SUMMARY, SELF_BLOCK, CYCLE_A, CYCLE_B, ORPHAN):
        assert conv in rows, conv
        assert rows[conv]["subagent_count"] == 0, conv


# ---------------------------------------------------------------------------
# subagent_count over nesting depth 2, and the warm list
# ---------------------------------------------------------------------------


def test_subagent_count_counts_all_descendants(ag: AgEnv) -> None:
    rows = ag.rows()
    assert {c: rows[c]["subagent_count"] for c in (NEST_ROOT, NEST_MID, NEST_LEAF)} == {
        NEST_ROOT: 2, NEST_MID: 1, NEST_LEAF: 0,
    }
    assert (rows[af.PARENT]["subagent_count"], rows[af.CHILD]["subagent_count"]) == (1, 0)
    assert (rows[af.DESKTOP_PARENT]["subagent_count"], rows[af.DESKTOP_CHILD]["subagent_count"]) == (1, 0)
    assert rows[af.PLAIN]["subagent_count"] == 0


def test_the_list_route_carries_the_counts(ag: AgEnv) -> None:
    rows = {r.uuid: r for r in ag.store().list_conversations(source=SOURCE)}
    assert (rows[NEST_ROOT].subagent_count, rows[NEST_MID].subagent_count) == (2, 1)
    assert rows[af.PARENT].subagent_count == 1


def test_the_warm_list_opens_no_step_log(ag: AgEnv, monkeypatch: pytest.MonkeyPatch) -> None:
    """subagents.md "Traps": a warm list opens no transcript (the counts come from cached rows)."""
    transcripts = ag.data_dir / "antigravity"
    opened: list[str] = []
    real_open = builtins.open

    def spy_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        # Windows opens through fs_path (``\\?\C:\...``): compare the normal form.
        path = Path(display_path(file)) if isinstance(file, str | Path) else None
        if path is not None and path.suffix == ".jsonl" and transcripts in path.parents:
            opened.append(path.name)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(io, "open", spy_open)
    expected = {NEST_ROOT: 2, NEST_MID: 1, NEST_LEAF: 0}
    assert {c: ag.rows()[c]["subagent_count"] for c in expected} == expected  # cold
    assert opened, "the spy saw no step log read on the cold list"
    opened.clear()
    assert {c: ag.rows()[c]["subagent_count"] for c in expected} == expected  # warm
    assert opened == []


# ---------------------------------------------------------------------------
# The graph: the shape of build_codex_graph
# ---------------------------------------------------------------------------


def test_the_nested_graph_has_the_codex_shape(ag: AgEnv) -> None:
    rows = ag.rows()
    root_call, = _invoke_block_ids(ag, NEST_ROOT)
    mid_call, = _invoke_block_ids(ag, NEST_MID)
    for center in (NEST_ROOT, NEST_MID, NEST_LEAF):  # any member gives the root's graph
        g = _graph(ag, center)
        assert (g.session_uuid, g.source) == (NEST_ROOT, SOURCE), center
        nodes = _nodes(g)
        assert set(nodes) == {NEST_MID, NEST_LEAF}
        for tid, node in nodes.items():
            assert node.kind == "agent"
            assert node.source == SOURCE
            # A node opens its own conversation, as a Codex thread (models.md §4.4, §4.7).
            assert (node.locator.session_uuid, node.locator.agent_id) == (tid, None)
            assert node.title == rows[tid]["name"]
        mid, leaf = nodes[NEST_MID], nodes[NEST_LEAF]
        assert (mid.caller_kind, mid.caller_id, mid.link_quality, mid.tool_use_id) == (
            "session", NEST_ROOT, "exact", root_call)
        assert (leaf.caller_kind, leaf.caller_id, leaf.link_quality, leaf.tool_use_id) == (
            "agent", NEST_MID, "exact", mid_call)
        assert sorted((e.kind, e.source, e.target, e.tool_use_id) for e in g.edges) == sorted([
            ("spawned", NEST_ROOT, NEST_MID, root_call),
            ("spawned", NEST_MID, NEST_LEAF, mid_call),
        ])


def test_a_link_without_a_block_names_no_call(ag: AgEnv) -> None:
    """As a Codex thread whose call is not found: the caller is known, the call is not."""
    for parent, child in ((SUMMARY_P, SUMMARY_C), (TABLE_P, TABLE_C)):
        node = _nodes(_graph(ag, child))[child]
        assert (node.caller_kind, node.caller_id) == ("session", parent)
        assert node.tool_use_id is None
        assert node.link_quality != "exact"
        assert [e.tool_use_id for e in _graph(ag, child).edges if e.target == child] == [None]


def test_no_invocation_says_running(ag: AgEnv) -> None:
    """ui-words.md: never "running"; Explorer cannot know it."""
    for root in (NEST_ROOT, af.PARENT, af.DESKTOP_PARENT):
        for node in _graph(ag, root).agents:
            assert all(i.outcome != "running" for i in node.invocations), node.id


def test_a_conversation_without_subagents_has_an_empty_graph(ag: AgEnv) -> None:
    g = _graph(ag, af.PLAIN)
    assert (g.session_uuid, g.source, g.agents, g.edges) == (af.PLAIN, SOURCE, [], [])


def test_an_unknown_id_has_no_graph(ag: AgEnv) -> None:
    assert _graph(ag, _gid(0xEEE)) is None


# ---------------------------------------------------------------------------
# The routes: the Activity center, the breadcrumb, and the agent block
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("center", [NEST_ROOT, NEST_MID, NEST_LEAF], ids=["root", "mid", "leaf"])
def test_the_graph_route_gives_the_roots_graph(ag: AgEnv, center: str) -> None:
    """UX.md §23: a child as the center shows the tree of its root (the frontend focuses the child)."""
    g = _route_graph(center)
    assert g == _graph(ag, center)
    assert (g.session_uuid, g.source) == (NEST_ROOT, SOURCE)
    assert center == NEST_ROOT or center in _nodes(g)


def test_the_graph_route_answers_for_a_conversation_without_subagents(ag: AgEnv) -> None:
    g = _route_graph(af.PLAIN)
    assert (g.session_uuid, g.source, g.agents) == (af.PLAIN, SOURCE, [])


@pytest.mark.parametrize(
    ("child", "parent"),
    [(af.CHILD, af.PARENT), (af.DESKTOP_CHILD, af.DESKTOP_PARENT), (NEST_MID, NEST_ROOT), (NEST_LEAF, NEST_MID),
     (SUMMARY_C, SUMMARY_P)],
    ids=["cli", "desktop", "mid", "leaf", "summary"],
)
def test_a_child_detail_names_its_parent(ag: AgEnv, child: str, parent: str) -> None:
    """The breadcrumb above a child's title, as for a Codex thread (``parent_uuid``)."""
    assert _detail(child)["parent_uuid"] == parent


def test_a_root_detail_names_no_parent(ag: AgEnv) -> None:
    for conv in (af.PARENT, NEST_ROOT, af.PLAIN):
        assert _detail(conv).get("parent_uuid") is None, conv


@pytest.mark.parametrize(
    ("parent", "child", "role"),
    [(af.PARENT, af.CHILD, "Seed Counter"), (af.DESKTOP_PARENT, af.DESKTOP_CHILD, "Tree Counter"),
     (NEST_ROOT, NEST_MID, "Mid Counter"), (NEST_MID, NEST_LEAF, "Leaf Counter")],
    ids=["cli", "desktop", "root", "mid"],
)
def test_the_invoke_subagent_block_gets_the_subagent_ref(ag: AgEnv, parent: str, child: str, role: str) -> None:
    """UX.md §19: an agent block that opens the child; its description is the Role."""
    block, = _invoke_blocks(_detail(parent))
    ref = block["subagent_ref"]
    assert ref["conversation_uuid"] == child
    assert ref["description"] == role
    assert ref.get("agent_id") is None  # a child is a conversation, not an agent of this one
    assert (ref.get("invocation") or {}).get("outcome") != "running"


def test_a_block_linked_by_the_sidecar_gets_the_ref_too(ag: AgEnv) -> None:
    """The block's result names no child; the sidecar names it, so the link is still exact evidence."""
    block, = _invoke_blocks(_detail(SIDECAR_P))
    assert block["subagent_ref"]["conversation_uuid"] == SIDECAR_C


def test_a_block_without_a_verified_child_gets_no_ref(ag: AgEnv) -> None:
    """UX.md §19: a call with no verified target has no action. (TWO_X has two claims.)"""
    for conv in (TWO_P1, TWO_P2):
        block, = _invoke_blocks(_detail(conv))
        assert (block.get("subagent_ref") or {}).get("conversation_uuid") is None, conv


# ---------------------------------------------------------------------------
# Messages between conversations (#91)
# ---------------------------------------------------------------------------

CLI_REPORT = "Garden folder:\n- Regular files: 1 (`seeds.txt`)\n- Hidden files: 0"
CLI_TASK = "Count the files in the garden folder and report the number to me."
CLI_NOTICE = "[Notice] All your subagents and background tasks have been stopped due to server restart."
DESKTOP_REPORT = "Orchard folder: 1 regular file (`trees.txt`)."
DESKTOP_TASK = "Count the files in the orchard folder and report the number to me."


def _shown(message: dict[str, Any]) -> str:
    """A message as JSON, without its raw step and the subagent refs (a ref can hold a report)."""
    m = {k: v for k, v in message.items() if k != "raw"}
    m["content"] = [{k: v for k, v in b.items() if k != "subagent_ref"} for b in message.get("content") or []]
    return json.dumps(m, ensure_ascii=False)


def _mentions(detail: dict[str, Any], text: str) -> list[dict[str, Any]]:
    needle = json.dumps(text, ensure_ascii=False)[1:-1]
    return [m for m in detail["messages"] if needle in _shown(m)]


def _peer_refs(detail: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Every ``peer_ref`` of a detail, on a message or on a block, with the message uuid."""
    out = []
    for m in detail["messages"]:
        if isinstance(m.get("peer_ref"), dict):
            out.append((m["uuid"], m["peer_ref"]))
        out += [(m["uuid"], b["peer_ref"]) for b in m.get("content") or [] if isinstance(b.get("peer_ref"), dict)]
    return out


def _peer_graph(center: str) -> dict[str, Any]:
    r = _client().get(f"/api/conversations/{center}/peers", params={"hops": "1", "subagents": "false"})
    assert r.status_code == 200, r.text
    return r.json()


def _message_pairs(g: dict[str, Any]) -> Counter[tuple[str, str]]:
    return Counter((m["from_key"], m["to_key"]) for m in g["messages"] if m["kind"] == "message")


@pytest.mark.parametrize(("parent", "child"), [(af.PARENT, af.CHILD), (af.DESKTOP_PARENT, af.DESKTOP_CHILD)],
                         ids=["cli", "desktop"])
def test_the_messages_tab_has_one_message_each_way(indexed: AgEnv, parent: str, child: str) -> None:
    """The task (invoke_subagent, in the child's sidecar) and the report (send_message), once each."""
    for center in (parent, child):
        g = _peer_graph(center)
        assert _message_pairs(g) == Counter({(parent, child): 1, (child, parent): 1}), center
        assert {s["key"] for s in g["sessions"]} == {parent, child}, center


def test_a_hidden_notice_is_no_message_between_conversations(indexed: AgEnv) -> None:
    g = _peer_graph(af.PARENT)
    assert not any(s["key"].startswith("name:") for s in g["sessions"])
    assert all(CLI_NOTICE not in (m.get("text") or "") for m in g["messages"])


@pytest.mark.parametrize(("parent", "child"), [(af.PARENT, af.CHILD), (af.DESKTOP_PARENT, af.DESKTOP_CHILD)],
                         ids=["cli", "desktop"])
def test_messages_with_lists_the_other_conversation(indexed: AgEnv, parent: str, child: str) -> None:
    """Details, "Messages with:" (``peers``): the other side, linked; never the system sender."""
    assert [(p["conversation_uuid"], p["link_state"]) for p in _detail(parent)["peers"]] == [(child, "linked")]
    assert [(p["conversation_uuid"], p["link_state"]) for p in _detail(child)["peers"]] == [(parent, "linked")]


@pytest.mark.parametrize(
    ("receiver", "sender", "text"),
    [(af.PARENT, af.CHILD, CLI_REPORT), (af.CHILD, af.PARENT, CLI_TASK),
     (af.DESKTOP_PARENT, af.DESKTOP_CHILD, DESKTOP_REPORT), (af.DESKTOP_CHILD, af.DESKTOP_PARENT, DESKTOP_TASK)],
    ids=["cli-report", "cli-task", "desktop-report", "desktop-task"],
)
def test_a_message_in_the_step_log_and_in_a_sidecar_shows_once(
    indexed: AgEnv, receiver: str, sender: str, text: str
) -> None:
    detail = _detail(receiver)
    shown = _mentions(detail, text)
    assert len(shown) == 1, [m["uuid"] for m in shown]
    # That one row is the received side, linked to the sender.
    refs = [r for uuid, r in _peer_refs(detail) if uuid == shown[0]["uuid"] and r.get("kind") == "received"]
    assert [(r.get("conversation_uuid"), r.get("link_state")) for r in refs] == [(sender, "linked")]


@pytest.mark.parametrize(("child", "parent"), [(af.CHILD, af.PARENT), (af.DESKTOP_CHILD, af.DESKTOP_PARENT)],
                         ids=["cli", "desktop"])
def test_the_send_message_block_links_to_the_receiver(indexed: AgEnv, child: str, parent: str) -> None:
    """UX.md §20: "Sent to <title> →" on the send block."""
    detail = _detail(child)
    sends = [b for m in detail["messages"] for b in m.get("content") or []
             if b.get("type") == "tool_use" and b.get("name") == "send_message"]
    assert len(sends) == 1
    ref = sends[0]["peer_ref"]
    assert (ref["kind"], ref.get("conversation_uuid"), ref.get("link_state")) == ("sent", parent, "linked")
    assert ref.get("message_uuid") == _mentions(_detail(parent), CLI_REPORT if child == af.CHILD else DESKTOP_REPORT)[0]["uuid"]


def test_a_hidden_message_stays_one_folded_notice(indexed: AgEnv) -> None:
    detail = _detail(af.PARENT)
    shown = _mentions(detail, CLI_NOTICE)
    assert len(shown) == 1
    notice = shown[0]
    assert notice.get("notice_kind")  # folded
    assert notice.get("peer_ref") is None
    assert all(b.get("peer_ref") is None for b in notice.get("content") or [])


def test_a_message_only_in_a_sidecar_shows_and_links(indexed: AgEnv) -> None:
    """The archived messages/<id>/*.json is the evidence when the step log has no SYSTEM_MESSAGE."""
    assert len(_mentions(_detail(SM_PARENT), SM_REPORT)) == 1
    assert _message_pairs(_peer_graph(SM_PARENT))[(SM_CHILD, SM_PARENT)] == 1


def test_the_sidecar_only_case_has_no_system_message(ag: AgEnv) -> None:
    """Guard: SM_PARENT's own step log does not hold the report, so the sidecar is the only copy."""
    logs = [p for home in (ag.cli, ag.desktop)
            for p in home.glob(f"brain/{SM_PARENT}/.system_generated/logs/transcript*.jsonl")]
    assert logs
    assert all(SM_REPORT not in p.read_text(encoding="utf-8") for p in logs)


# ---------------------------------------------------------------------------
# The projection version (A13)
# ---------------------------------------------------------------------------


def test_the_projection_version_goes_up() -> None:
    """The projection gains subagent_ref, so the index reads the Antigravity rows again."""
    from backend.sources.antigravity import ANTIGRAVITY_PROJECTION_VERSION

    assert ANTIGRAVITY_PROJECTION_VERSION >= 2
