"""P1-27: forks and continuations, for Claude Code and Codex (issue #46 Phase 1).

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-27, §5
(FK1 to FK4), and §10 (H5 is replaced, M1 is answered). The shapes are the
contract's (``PLANS/contracts/46-phase1/models.md``: ``ConversationLink``
§4.6, ``SubagentNode`` kinds ``fork`` and ``continued`` §4.7,
``SubagentEdge`` kinds ``forked`` and ``continued`` §4.9; ``sources.md``;
``audit.md`` §2.2 and §3).

The rules these tests pin:

* Codex: ``thread_spawn`` evidence (or ``thread_source = "subagent"`` with a
  spawn parent) makes a subagent, even with ``forked_from_id``; a thread with
  ``forked_from_id`` and no spawn evidence is a fork; a parent known only from
  the state database stays unclassified.
* Claude Code: ``/branch`` writes ``forkedFrom: {sessionId, messageUuid}`` on
  every copied record; the source is ``forkedFrom.sessionId`` and the fork
  point is the ``messageUuid`` of the last record that carries it. A
  ``continued-in`` record (``continuedInSessionId``) is a ``continued`` link,
  never a fork.
* A fork is a ``fork`` node with a ``forked`` edge from its source; a
  continuation is a ``continued`` node with a ``continued`` edge. Neither has
  a topology edge (``spawned``, ``member``) or an invocation.
* The links go both ways (``fork_of``/``forks``, ``continued_in``/
  ``continued_from``), as ``ConversationLink`` (uuid, title, message_uuid).
* No link without exact evidence: never by time, title, or copied text.

Not here: the store detail path and the cached summary field (P1-29).

The API these tests assume (imported inside each test through the accessor
block below, so a rename touches one place):

* ``backend.fork_links.cc_fork_evidence(session_file)``: the fork and
  continuation evidence of one Claude Code session file. Returns an object
  or a dict with ``forked_from``, ``fork_point``, and ``continued_in`` (each
  ``str | None``), or ``None`` when the file has none.
* ``backend.fork_links.codex_fork_evidence(row)``: the same, from one Codex
  list row (``CodexAdapter.list_rows``), so no rollout opens.
* ``backend.fork_links.conversation_links(uuid, evidence, titles)``:
  ``evidence`` maps a conversation uuid to what the two functions above
  return; ``titles`` maps a uuid to its name. Returns an object or a dict
  with ``fork_of``, ``forks``, ``continued_from``, and ``continued_in``
  (``ConversationLink`` or its dict). P1-29 calls it with cached evidence,
  so a detail never scans all sessions.
* ``backend.cc_subagent_graph.build_graph(session_file)`` and
  ``backend.codex.subagents.build_codex_graph(adapter, uuid)``: the existing
  graphs, with the fork part added.

Synthetic data only: the checked-in ``fixtures/subagents`` and
``fixtures/codex_subagents`` sets (copied to a temporary folder) and sessions
built here with ``subagents_gen``'s helpers.
"""

from __future__ import annotations

import json
import shutil
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from backend.long_paths import fs_path
from backend.tests import codex_fake as cf
from backend.tests.fixtures import subagents_gen as gen
from backend.tests.test_46_codex_graph import (  # noqa: F401 (codex_env is a fixture)
    FORK4,
    ROOT4,
    STATE_ONLY,
    T,
    _root,
    _rows,
    codex_env,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "subagents"
CASES = {c["name"]: c for c in json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))}
SOURCE, FORK_CASE, FOF_CASE = (CASES[n] for n in ("branch_source", "branch_fork", "branch_fork_of_fork"))
CONT, CONT_TARGET = CASES["continued_in"], CASES["continued_in_target"]
CC_LINKED = (SOURCE, FORK_CASE, FOF_CASE, CONT, CONT_TARGET)
TOPOLOGY = {"spawned", "member"}

CX_ROOT, CX_CHILD = gen.CX_ROOT, gen.CX_CHILD
CX_FORK, CX_FOF, CX_FORK_AND_SPAWN = gen.CX_FORK, gen.CX_FORK_OF_FORK, gen.CX_FORK_AND_SPAWN
CX_OLD_FORMAT, CX_ROOT_170, CX_SPAWN_COPIED = gen.CX_OLD_FORMAT, gen.CX_ROOT_170, gen.CX_SPAWN_COPIED
#: Synthetic Codex threads of this file (the 0xD_ ids belong to test_46_codex_graph's ROOT4 tree).
SOURCE_SUBAGENT, LOOK_ALIKE = gen.cx(0xD5), gen.cx(0xD6)

EVIDENCE_KEYS = ("forked_from", "fork_point", "continued_in")
LINK_KEYS = ("fork_of", "forks", "continued_from", "continued_in")


# ---------------------------------------------------------------------------
# Accessors: the one place that knows the assumed API
# ---------------------------------------------------------------------------


def _fl() -> Any:
    from backend import fork_links

    return fork_links


def _get(obj: Any, key: str) -> Any:
    if obj is None:
        return None
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def _norm_evidence(raw: Any) -> dict[str, Any]:
    # The code names the source ``fork_of``; the tests say ``forked_from``.
    out = {k: _get(raw, k) for k in EVIDENCE_KEYS}
    out["forked_from"] = _get(raw, "fork_of")
    return out


def _cc_raw(path: Path) -> Any:
    return _fl().read_cc_evidence(path)


def _cc_evidence(path: Path) -> dict[str, Any]:
    return _norm_evidence(_cc_raw(path))


def _codex_raw(row: dict[str, Any]) -> Any:
    return _fl().codex_evidence(row)


def _link(value: Any) -> Any:
    from backend.models import ConversationLink

    if value is None:
        return None
    return ConversationLink.model_validate(value.model_dump() if hasattr(value, "model_dump") else value)


def _links(uuid: str, evidence: dict[str, Any], titles: dict[str, str | None]) -> dict[str, Any]:
    """``{fork_of, forks (sorted by uuid), continued_from, continued_in}`` as ``ConversationLink``s."""
    raw = _fl().LinkIndex(evidence.values()).links(uuid, titles.get)
    out = {k: _link(_get(raw, k)) for k in ("fork_of", "continued_from", "continued_in")}
    out["forks"] = sorted((_link(x) for x in _get(raw, "forks") or []), key=lambda link: link.uuid)
    return out


def _cc_graph(session_file: Path) -> Any:
    from backend import cc_subagent_graph
    from backend.models import SubagentGraph

    g = cc_subagent_graph.build_graph(session_file)
    return SubagentGraph.model_validate(g.model_dump() if hasattr(g, "model_dump") else g)


def _codex_graph(adapter: Any, uuid: str) -> Any:
    from backend.codex.subagents import build_codex_graph
    from backend.models import SubagentGraph

    return SubagentGraph.model_validate(build_codex_graph(adapter, uuid))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _nodes(g: Any) -> dict[str, Any]:
    return {n.id: n for n in g.agents}


def _edges(g: Any, kind: str, target: str | None = None) -> list[Any]:
    return [e for e in g.edges if e.kind == kind and (target is None or e.target == target)]


def _topology_into(g: Any, target: str) -> list[Any]:
    return [e for e in g.edges if e.target == target and e.kind in TOPOLOGY]


def _assert_link_node(g: Any, node_id: str, kind: str, edge_kind: str, source: str, src: str) -> Any:
    """``node_id`` is a ``kind`` node that opens its own conversation, with one
    ``edge_kind`` edge from ``src``, no topology edge, and no invocation."""
    node = _nodes(g).get(node_id)
    assert node is not None, f"no node {node_id}"
    assert node.kind == kind
    assert node.source == source
    assert (node.locator.session_uuid, node.locator.agent_id) == (node_id, None)
    assert node.tool_use_id is None
    assert node.invocations == []
    assert _topology_into(g, node_id) == []
    edges = _edges(g, edge_kind, node_id)
    assert [e.source for e in edges] == [src]
    assert edges[0].tool_use_id is None
    return edges[0]


def _no_link_nodes(g: Any) -> None:
    assert [n.id for n in g.agents if n.kind in ("fork", "continued")] == []
    assert [e for e in g.edges if e.kind in ("forked", "continued")] == []


def _session(c: dict[str, Any], claude: Path) -> Path:
    return claude / "projects" / c["project"] / f"{c['session']}.jsonl"


@pytest.fixture(scope="module")
def fx(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A read-only copy of the checked-in Claude Code set; returns its ``claude`` dir."""
    root = tmp_path_factory.mktemp("p127_fx") / "claude"
    shutil.copytree(fs_path(FIXTURES), fs_path(root))
    return root


def _write_session(project_dir: Path, t: gen.Transcript) -> Path:
    path = project_dir / f"{t.session_id}.jsonl"
    fs_path(project_dir).mkdir(parents=True, exist_ok=True)
    fs_path(path).write_bytes(t.bytes())
    return path


# ---------------------------------------------------------------------------
# Claude Code: the evidence of one file
# ---------------------------------------------------------------------------


def test_fk2_cc_branch_fork_evidence_is_the_source_and_the_last_forked_from_record(fx: Path) -> None:
    """The source is ``forkedFrom.sessionId``; the fork point is the
    ``messageUuid`` of the last record that carries ``forkedFrom`` (audit §3.2)."""
    assert _cc_evidence(_session(FORK_CASE, fx)) == {
        "forked_from": SOURCE["session"], "fork_point": FORK_CASE["fork_point"], "continued_in": None}
    # FK4: a fork of a fork names the fork, not the first source.
    assert _cc_evidence(_session(FOF_CASE, fx)) == {
        "forked_from": FORK_CASE["session"], "fork_point": FOF_CASE["fork_point"], "continued_in": None}
    assert _cc_evidence(_session(SOURCE, fx)) == dict.fromkeys(EVIDENCE_KEYS)


def test_cc_continued_in_evidence_is_a_continuation_not_a_fork(fx: Path) -> None:
    assert _cc_evidence(_session(CONT, fx)) == {
        "forked_from": None, "fork_point": None, "continued_in": CONT["continued_in"]}
    # The target has no record that points back.
    assert _cc_evidence(_session(CONT_TARGET, fx)) == dict.fromkeys(EVIDENCE_KEYS)


# ---------------------------------------------------------------------------
# Claude Code: the links (FK2, FK4, continued)
# ---------------------------------------------------------------------------


def _cc_link_maps(claude: Path) -> tuple[dict[str, Any], dict[str, str | None]]:
    evidence = {c["session"]: _cc_raw(_session(c, claude)) for c in CC_LINKED}
    titles = {c["session"]: f"Title of {c['name']}" for c in CC_LINKED}
    return evidence, titles


def test_fk2_fk4_cc_fork_links_go_both_ways_and_chain(fx: Path) -> None:
    from backend.models import ConversationLink

    evidence, titles = _cc_link_maps(fx)
    src, fork, fof = SOURCE["session"], FORK_CASE["session"], FOF_CASE["session"]

    got = _links(src, evidence, titles)
    assert got["fork_of"] is None
    assert [(f.uuid, f.title) for f in got["forks"]] == [(fork, titles[fork])]

    got = _links(fork, evidence, titles)
    assert got["fork_of"] == ConversationLink(uuid=src, title=titles[src], message_uuid=FORK_CASE["fork_point"])
    assert [(f.uuid, f.title) for f in got["forks"]] == [(fof, titles[fof])]

    got = _links(fof, evidence, titles)
    assert got["fork_of"] == ConversationLink(uuid=fork, title=titles[fork], message_uuid=FOF_CASE["fork_point"])
    assert got["forks"] == []

    for uuid in (src, fork, fof):
        got = _links(uuid, evidence, titles)
        assert (got["continued_from"], got["continued_in"]) == (None, None), uuid


def test_cc_continued_in_links_go_both_ways_and_are_never_forks(fx: Path) -> None:
    from backend.models import ConversationLink

    evidence, titles = _cc_link_maps(fx)
    a, b = CONT["session"], CONT_TARGET["session"]

    got = _links(a, evidence, titles)
    assert got["continued_in"] == ConversationLink(uuid=b, title=titles[b], message_uuid=None)
    assert (got["continued_from"], got["fork_of"], got["forks"]) == (None, None, [])

    got = _links(b, evidence, titles)
    assert got["continued_from"] == ConversationLink(uuid=a, title=titles[a], message_uuid=None)
    assert (got["continued_in"], got["fork_of"], got["forks"]) == (None, None, [])


# ---------------------------------------------------------------------------
# Claude Code: the graph
# ---------------------------------------------------------------------------


def test_fk2_fk4_cc_graph_has_a_fork_node_and_a_forked_edge_from_the_source(fx: Path) -> None:
    src, fork, fof = SOURCE["session"], FORK_CASE["session"], FOF_CASE["session"]

    g = _cc_graph(_session(SOURCE, fx))
    edge = _assert_link_node(g, fork, "fork", "forked", "CLAUDE_CODE", src)
    assert edge.message_uuid == FORK_CASE["fork_point"]
    # A fork is never a subagent: nothing of the fork's own turns joins the source's graph.
    assert [n.id for n in g.agents if n.kind != "fork"] == []

    # FK4: the fork's graph has the fork of the fork; the first source is no node there.
    g = _cc_graph(_session(FORK_CASE, fx))
    edge = _assert_link_node(g, fof, "fork", "forked", "CLAUDE_CODE", fork)
    assert edge.message_uuid == FOF_CASE["fork_point"]
    assert src not in _nodes(g)
    assert _edges(g, "forked", fork) == []

    _no_link_nodes(_cc_graph(_session(FOF_CASE, fx)))


def test_cc_graph_has_a_continued_node_and_edge(fx: Path) -> None:
    a, b = CONT["session"], CONT_TARGET["session"]
    g = _cc_graph(_session(CONT, fx))
    edge = _assert_link_node(g, b, "continued", "continued", "CLAUDE_CODE", a)
    assert edge.message_uuid is None
    assert _edges(g, "forked") == []
    assert [n.id for n in g.agents if n.kind == "fork"] == []


def test_fk3_cc_no_link_without_exact_evidence(tmp_path: Path) -> None:
    """A session that looks like a fork (the same opening text, the same
    title, one second after the source) is no fork; a ``forkedFrom`` or a
    ``continued-in`` record that names the session itself, no id, or a
    non-uuid id gives no link either."""
    project = tmp_path / "claude" / "projects" / gen.PROJECT
    start = gen.T0 + timedelta(days=60)

    src = gen.Transcript("p127/src", gen.sid(9100), start)
    src.user("Design the cache (fxp127src).")
    src.say("Use an LRU cache.")
    src.user("Write it (fxp127src2).")
    src.say("Written.")

    look = gen.Transcript("p127/look", gen.sid(9101), start + timedelta(seconds=5))
    look.user("Design the cache (fxp127src).")
    look.say("Use an LRU cache.")
    look.user("Try a TTL cache instead (fxp127look).")
    look.say("A TTL cache needs a clock.")

    self_named = gen.Transcript("p127/self", gen.sid(9102), start + timedelta(seconds=6))
    for i, text in enumerate(("Design the cache (fxp127self).", "Go on (fxp127self2).")):
        self_named.user(text, forkedFrom={"sessionId": gen.sid(9102), "messageUuid": f"m-self-{i}"})
    self_named.rows.append({"type": "continued-in", "sessionId": gen.sid(9102),
                            "timestamp": "2026-06-01T10:00:09.000Z", "continuedInSessionId": gen.sid(9102)})

    bad_ids = gen.Transcript("p127/bad", gen.sid(9103), start + timedelta(seconds=7))
    bad_ids.user("Design the cache (fxp127bad).", forkedFrom={"messageUuid": "m-no-session"})
    bad_ids.user("Go on (fxp127bad2).", forkedFrom={"sessionId": "../../etc/passwd", "messageUuid": "m-path"})
    bad_ids.user("And on (fxp127bad3).", forkedFrom={"sessionId": 46, "messageUuid": "m-int"})
    bad_ids.rows.append({"type": "continued-in", "sessionId": gen.sid(9103),
                         "timestamp": "2026-06-01T10:00:10.000Z", "continuedInSessionId": "../other"})
    bad_ids.rows.append({"type": "continued-in", "sessionId": gen.sid(9103),
                         "timestamp": "2026-06-01T10:00:11.000Z"})

    sessions = [src, look, self_named, bad_ids]
    paths = {t.session_id: _write_session(project, t) for t in sessions}

    evidence = {u: _cc_raw(p) for u, p in paths.items()}
    titles = {u: "Design the cache" for u in paths}  # one title for all: titles never link
    for uuid, path in paths.items():
        assert _cc_evidence(path) == dict.fromkeys(EVIDENCE_KEYS), uuid
        got = _links(uuid, evidence, titles)
        assert got == {"fork_of": None, "forks": [], "continued_from": None, "continued_in": None}, uuid
        _no_link_nodes(_cc_graph(path))

    # The same project with one real /branch fork: only that one links.
    real = gen.Transcript("p127/real", gen.sid(9104), start + timedelta(seconds=8))
    point = real.branch_from(src, 2)
    real.user("Try a TTL cache instead (fxp127real).")
    real_path = _write_session(project, real)
    g = _cc_graph(paths[src.session_id])
    assert [(n.id, n.kind) for n in g.agents] == [(real.session_id, "fork")]
    assert [(e.source, e.target, e.message_uuid) for e in _edges(g, "forked")] == [
        (src.session_id, real.session_id, point)]
    evidence[real.session_id] = _cc_raw(real_path)
    assert [f.uuid for f in _links(src.session_id, evidence, titles)["forks"]] == [real.session_id]


# ---------------------------------------------------------------------------
# Codex (FK1, FK4, H5 as replaced in §10)
# ---------------------------------------------------------------------------


def _codex_link_maps(rows: dict[str, dict[str, Any]]) -> tuple[dict[str, Any], dict[str, str | None]]:
    return {u: _codex_raw(r) for u, r in rows.items()}, {u: r.get("name") for u, r in rows.items()}


def test_fk1_fk4_codex_fork_nodes_and_forked_edges(codex_env: Any) -> None:  # noqa: F811
    adapter = codex_env()
    rows = _rows(adapter)

    g = _codex_graph(adapter, CX_ROOT)
    _assert_link_node(g, CX_FORK, "fork", "forked", "CODEX", CX_ROOT)
    assert _nodes(g)[CX_FORK].title == rows[CX_FORK]["name"]
    # Spawn evidence wins over forked_from_id; thread_source subagent with a parent is a subagent.
    for tid in (CX_CHILD, CX_FORK_AND_SPAWN, CX_OLD_FORMAT):
        assert _nodes(g)[tid].kind == "agent", tid
        assert _edges(g, "forked", tid) == [], tid
    if CX_FOF in _nodes(g):  # the chain may show in the first source's graph too
        _assert_link_node(g, CX_FOF, "fork", "forked", "CODEX", CX_FORK)

    # FK4: a fork starts its own graph, which holds the fork of the fork.
    g = _codex_graph(adapter, CX_FORK)
    assert g.session_uuid == CX_FORK
    _assert_link_node(g, CX_FOF, "fork", "forked", "CODEX", CX_FORK)

    # A spawned child that starts with copied history (forked_from_id too) is no fork.
    g = _codex_graph(adapter, CX_ROOT_170)
    assert _nodes(g)[CX_SPAWN_COPIED].kind == "agent"
    assert _edges(g, "forked") == []


def test_fk1_fk4_codex_fork_links_go_both_ways_and_chain(codex_env: Any) -> None:  # noqa: F811
    rows = _rows(codex_env())
    evidence, titles = _codex_link_maps(rows)

    for tid in (CX_CHILD, CX_FORK_AND_SPAWN, CX_OLD_FORMAT, CX_SPAWN_COPIED, CX_ROOT):
        assert _norm_evidence(evidence[tid])["forked_from"] is None, tid
    assert _norm_evidence(evidence[CX_FORK])["forked_from"] == CX_ROOT

    got = _links(CX_ROOT, evidence, titles)
    assert got["fork_of"] is None
    assert [(f.uuid, f.title) for f in got["forks"]] == [(CX_FORK, titles[CX_FORK])]

    got = _links(CX_FORK, evidence, titles)
    assert (got["fork_of"].uuid, got["fork_of"].title) == (CX_ROOT, titles[CX_ROOT])
    assert [f.uuid for f in got["forks"]] == [CX_FOF]

    got = _links(CX_FOF, evidence, titles)
    assert got["fork_of"].uuid == CX_FORK
    assert got["forks"] == []

    for tid in (CX_FORK_AND_SPAWN, CX_SPAWN_COPIED, CX_CHILD):
        assert _links(tid, evidence, titles)["fork_of"] is None, tid
    assert _links(CX_ROOT_170, evidence, titles)["forks"] == []
    # Codex writes no continued-in record.
    for tid in rows:
        got = _links(tid, evidence, titles)
        assert (got["continued_from"], got["continued_in"]) == (None, None), tid


def test_fk3_codex_state_only_parent_and_look_alikes_get_no_fork(codex_env: Any) -> None:  # noqa: F811
    """A parent known only from the state database stays unclassified; a thread
    with ``thread_source = "subagent"`` and a spawn parent is a subagent even
    with ``forked_from_id``; a thread with the root's prompt and a near time is
    nothing. A real fork in the same tree is the control."""
    started = T + timedelta(minutes=9)
    root_prompt = f"Root task {ROOT4[-2:]}."
    adapter = codex_env(
        [
            _root(ROOT4, T),
            (STATE_ONLY, started, gen.cx_rollout(STATE_ONLY, started, "A task (fxp127stateonly).", "Done.")),
            (FORK4, T + timedelta(minutes=2),
             gen.cx_rollout(FORK4, T + timedelta(minutes=2), "Fork task (fxp127fork).", "Forked.", forked_from=ROOT4)),
            (SOURCE_SUBAGENT, T + timedelta(minutes=3),
             gen.cx_rollout(SOURCE_SUBAGENT, T + timedelta(minutes=3), "Sub task (fxp127sub).", "Done.",
                            forked_from=ROOT4, thread_source="subagent", parent_thread_id=ROOT4)),
            (LOOK_ALIKE, T + timedelta(seconds=1),
             gen.cx_rollout(LOOK_ALIKE, T + timedelta(seconds=1), root_prompt, "Planned.")),
        ],
        state_rows=lambda home: [
            cf.state_row(
                STATE_ONLY, cf.rollout_path(home, started, STATE_ONLY), started=started, updated=started,
                cwd=gen.CX_CWD, title="A task", model=gen.CX_MODEL, history_mode="paginated",
                source=gen.thread_spawn(ROOT4, 1, "/root/stateonly", "StateOnly"), thread_source="subagent",
            )
        ],
    )
    rows = _rows(adapter)
    evidence, titles = _codex_link_maps(rows)

    g = _codex_graph(adapter, ROOT4)
    _assert_link_node(g, FORK4, "fork", "forked", "CODEX", ROOT4)
    assert _nodes(g)[SOURCE_SUBAGENT].kind == "agent"
    for tid in (STATE_ONLY, SOURCE_SUBAGENT, LOOK_ALIKE):
        assert _edges(g, "forked", tid) == [], tid
        assert tid not in _nodes(g) or _nodes(g)[tid].kind != "fork", tid
        assert _norm_evidence(evidence[tid])["forked_from"] is None, tid
        assert _links(tid, evidence, titles)["fork_of"] is None, tid
    assert [f.uuid for f in _links(ROOT4, evidence, titles)["forks"]] == [FORK4]
