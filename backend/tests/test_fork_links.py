"""The coder's own checks of ``backend.fork_links`` (issue #46, P1-27).

The tester's suite is ``test_46_forks.py``. Data: the checked-in synthetic
fixtures (P1-03b) and small files written here.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from backend.cc_subagent_graph import build_graph
from backend.fork_links import LinkEvidence, LinkIndex, cc_evidence, read_cc_evidence
from backend.long_paths import fs_path, glob
from backend.tests.test_codex_subagents import FORK, FORK2, ROOT, adapter  # noqa: F401 (fixture)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "subagents"
CASES = {c["name"]: c for c in json.loads((FIXTURES / "cases.json").read_text())}


def session_file(name: str) -> Path:
    c = CASES[name]
    return FIXTURES / "projects" / c["project"] / f"{c['session']}.jsonl"


def project_index() -> LinkIndex:
    return LinkIndex(cc_evidence(glob(session_file("branch_source").parent, "*.jsonl")))


def test_cc_fork_chain_links_both_ways() -> None:
    src, fork, fof = (CASES[n] for n in ("branch_source", "branch_fork", "branch_fork_of_fork"))
    index = project_index()
    links = index.links(fork["session"], {src["session"]: "Source"}.get)
    assert links["fork_of"].model_dump() == {"uuid": src["session"], "title": "Source", "message_uuid": fork["fork_point"]}
    [after] = links["forks"]
    assert after.uuid == fof["session"]
    # The fork's own copy of the fork point: its last forkedFrom record.
    assert after.message_uuid == read_cc_evidence(session_file("branch_fork_of_fork")).fork_start
    assert [f.uuid for f in index.links(src["session"])["forks"]] == [fork["session"]]
    assert index.links(src["session"])["fork_of"] is None
    assert index.links(fof["session"])["forks"] == []


def test_cc_continued_links_both_ways() -> None:
    c, t = CASES["continued_in"], CASES["continued_in_target"]
    index = project_index()
    assert index.links(c["session"])["continued_in"].uuid == t["session"]
    assert index.links(t["session"])["continued_from"].uuid == c["session"]
    assert index.links(t["session"])["continued_in"] is None


def test_cc_graph_has_fork_and_continued_nodes() -> None:
    src, fork = CASES["branch_source"], CASES["branch_fork"]
    g = build_graph(session_file("branch_source"))
    [n] = [n for n in g.agents if n.kind == "fork"]
    assert (n.id, n.locator.session_uuid, n.locator.agent_id) == (fork["session"], fork["session"], None)
    [e] = [e for e in g.edges if e.kind == "forked"]
    assert (e.source, e.target, e.message_uuid) == (src["session"], fork["session"], fork["fork_point"])
    # Twice: the second graph comes from the cache, the links are added again, not twice.
    assert len([e for e in build_graph(session_file("branch_source")).edges if e.kind == "forked"]) == 1
    g = build_graph(session_file("continued_in"))
    assert [(e.kind, e.target) for e in g.edges] == [("continued", CASES["continued_in"]["continued_in"])]
    assert [n.kind for n in g.agents] == ["continued"]
    # A fork's own graph has no fork node of its source (FK3 for the other direction).
    assert not [n for n in build_graph(session_file("branch_fork_of_fork")).agents if n.kind == "fork"]


def _write(path: Path, rows: list[Any]) -> Path:
    fs_path(path).write_bytes(b"".join(json.dumps(r).encode() + b"\n" for r in rows))
    return path


A, B, C = (f"46000000-0000-4000-8000-0000000009{i:02d}" for i in range(3))


def test_no_link_without_exact_evidence(tmp_path: Path) -> None:
    # Two sources on the copied records, a continuedInSessionId that is not a uuid,
    # and a text that only mentions the keys: no link.
    _write(tmp_path / f"{A}.jsonl", [{"type": "user", "timestamp": "t0", "uuid": "u1", "message": {"content": '"forkedFrom" "continued-in"'}}])
    _write(tmp_path / f"{B}.jsonl", [
        {"type": "user", "uuid": "b1", "forkedFrom": {"sessionId": A, "messageUuid": "u1"}},
        {"type": "user", "uuid": "b2", "forkedFrom": {"sessionId": C, "messageUuid": "c1"}},
        {"type": "continued-in", "sessionId": B, "continuedInSessionId": "../x"},
    ])
    _write(tmp_path / f"{C}.jsonl", [{"type": "user", "uuid": "c1"}, "not json", [1]])
    index = LinkIndex(cc_evidence(glob(tmp_path, "*.jsonl")))
    for u in (A, B, C):
        links = index.links(u)
        assert links == {"fork_of": None, "forks": [], "continued_from": None, "continued_in": None}, u


def test_link_to_unknown_conversation_is_dropped() -> None:
    index = LinkIndex([LinkEvidence(A, fork_of=B, fork_point="m"), LinkEvidence(C, continued_in=B)])
    assert index.links(A)["fork_of"] is None and index.links(C)["continued_in"] is None


@pytest.fixture
def fake_cache(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, tuple[str, bytes]]]:
    """An in-memory ``summary_cache`` for the graph and the link evidence."""
    from backend import cc_subagents

    store: dict[str, dict[str, tuple[str, bytes]]] = {}

    class Cache:
        def get_entries(self, kind: str, paths: list[str]) -> dict[str, tuple[str, bytes]]:
            return {p: store[kind][p] for p in paths if p in store.get(kind, {})}

        def put_entries(self, kind: str, rows: dict[str, tuple[str, bytes]]) -> None:
            store.setdefault(kind, {}).update(rows)

    monkeypatch.setattr(cc_subagents, "_cache", lambda: Cache())
    return store


def test_cc_evidence_cache_follows_the_file(tmp_path: Path, fake_cache: dict) -> None:
    f = _write(tmp_path / f"{B}.jsonl", [{"type": "user", "uuid": "b1", "forkedFrom": {"sessionId": A, "messageUuid": "u1"}}])
    assert cc_evidence([f])[0].fork_of == A
    assert cc_evidence([f])[0].fork_of == A  # from the cache
    _write(f, [{"type": "user", "uuid": "b1", "timestamp": "2026-01-01T00:00:00Z"}])
    assert cc_evidence([f])[0].fork_of is None


def test_fork_made_after_a_cached_graph_shows_on_the_next_call(tmp_path: Path, fake_cache: dict) -> None:
    src = _write(tmp_path / f"{A}.jsonl", [
        {"type": "user", "uuid": "u1", "sessionId": A, "timestamp": "2026-01-01T00:00:00Z", "message": {"content": "hi"}},
        {"type": "assistant", "uuid": "u2", "sessionId": A, "message": {"content": [{"type": "text", "text": "hello"}]}},
    ])
    assert [n.kind for n in build_graph(src).agents] == []
    assert fake_cache["graph"], "the first graph is cached"
    _write(tmp_path / f"{B}.jsonl", [
        {"type": "user", "uuid": "b1", "sessionId": B, "forkedFrom": {"sessionId": A, "messageUuid": "u1"}},
        {"type": "assistant", "uuid": "b2", "sessionId": B, "forkedFrom": {"sessionId": A, "messageUuid": "u2"}},
    ])
    g = build_graph(src)  # the source's files did not change: the cached graph plus the new fork
    assert [(e.kind, e.source, e.target, e.message_uuid) for e in g.edges] == [("forked", A, B, "u2")]
    assert [(n.id, n.kind, n.locator.message_uuid) for n in g.agents] == [(B, "fork", "b2")]


def test_codex_fork_nodes_and_links(adapter: Any) -> None:  # noqa: F811
    from backend.codex.subagents import build_codex_graph
    from backend.fork_links import codex_evidence

    rows = adapter.list_rows(full_content=False, include_phantom=False)
    index = LinkIndex(codex_evidence(r) for r in rows)
    assert index.links(FORK)["fork_of"].uuid == ROOT
    assert [f.uuid for f in index.links(ROOT)["forks"]] == [FORK]
    assert [f.uuid for f in index.links(FORK)["forks"]] == [FORK2]
    g = build_codex_graph(adapter, ROOT)
    assert [(e.source, e.target) for e in g.edges if e.kind == "forked"] == [(ROOT, FORK)]
    [n] = [n for n in g.agents if n.kind == "fork"]
    assert n.id == FORK and n.title is not None
    g = build_codex_graph(adapter, FORK)  # a fork starts its own graph
    assert g.session_uuid == FORK
    assert [(e.source, e.target) for e in g.edges if e.kind == "forked"] == [(FORK, FORK2)]
