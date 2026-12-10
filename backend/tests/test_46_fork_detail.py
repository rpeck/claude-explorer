"""P1-29: fork and continuation links in the conversation detail (issue #46 Phase 1).

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §5 (FK2, FK4, FK5),
§9 H7, §10 M1; contract ``PLANS/contracts/46-phase1/models.md`` §3.4
(``ConversationDetail.fork_of``, ``forks``, ``continued_from``,
``continued_in``) and §4.6 (``ConversationLink``).

The rules these tests pin, through ``GET /api/conversations/{uuid}`` and the
store's ``get_conversation``:

* Claude Code and Codex details carry ``fork_of`` (with the fork point's
  message uuid when known), ``forks``, ``continued_from``, ``continued_in``;
  the links go both ways and a fork of a fork chains.
* No link without exact evidence (never by time, title, or copied text). A
  Codex subagent, also one that starts with copied history, is no fork.
* Each field is omitted from the JSON when it has no value (``exclude_if``).
* Once the evidence is cached, the detail of one session opens no other
  session file (the summary-cache evidence of P1-27/P1-29).
* A new fork shows on the next detail of its source.

Names assumed: only the contract's wire fields and the existing
``ConversationStore.get_conversation``; the link ``title`` is the other
conversation's detail ``name``.

Synthetic data only: the checked-in ``fixtures/subagents`` (Claude Code) and
``fixtures/codex_subagents`` (Codex) sets, copied to a temporary folder, and
sessions built here with ``subagents_gen``.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.long_paths import fs_path
from backend.tests._platform_home import patch_home
from backend.tests.fixtures import subagents_gen as gen
from backend.tests.test_46_cache_list import open_spy
from backend.tests.test_46_codex_graph import codex_env  # noqa: F401 (a fixture)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "subagents"
CASES = {c["name"]: c for c in json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))}
SOURCE, FORK, FOF = (CASES[n] for n in ("branch_source", "branch_fork", "branch_fork_of_fork"))
CONT, CONT_TARGET = CASES["continued_in"], CASES["continued_in_target"]
LINK_KEYS = ("fork_of", "forks", "continued_from", "continued_in")

CX_ROOT, CX_CHILD, CX_GRANDCHILD = gen.CX_ROOT, gen.CX_CHILD, gen.CX_GRANDCHILD
CX_FORK, CX_FOF, CX_FORK_AND_SPAWN = gen.CX_FORK, gen.CX_FORK_OF_FORK, gen.CX_FORK_AND_SPAWN
CX_OLD_FORMAT, CX_ROOT_170, CX_SPAWN_COPIED = gen.CX_OLD_FORMAT, gen.CX_ROOT_170, gen.CX_SPAWN_COPIED


# ---------------------------------------------------------------------------
# Environments and helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def cc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    """A copy of the Claude Code fixture set as ``CLAUDE_DIR``, a client, and a store."""
    from backend import config
    from backend.cache import get_conversation_cache
    from backend.main import app
    from backend.store import ConversationStore, invalidate_detail_dict_cache

    patch_home(monkeypatch, tmp_path / "home")
    claude = tmp_path / "claude"
    shutil.copytree(fs_path(FIXTURES), fs_path(claude))
    data_dir = tmp_path / "explorer" / "conversations"
    fs_path(data_dir).mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLAUDE_DIR", str(claude))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "no-codex"))
    config.get_settings.cache_clear()
    get_conversation_cache().clear()
    invalidate_detail_dict_cache()
    try:
        yield SimpleNamespace(
            claude=claude,
            project=claude / "projects" / gen.PROJECT,
            client=TestClient(app),
            store=ConversationStore(data_dir=data_dir, claude_dir=claude),
        )
    finally:
        get_conversation_cache().clear()
        invalidate_detail_dict_cache()
        config.get_settings.cache_clear()


@pytest.fixture
def cx(codex_env: Any) -> SimpleNamespace:  # noqa: F811
    """The checked-in Codex set, synced, and a client."""
    from backend.main import app

    return SimpleNamespace(adapter=codex_env(), client=TestClient(app))


def _route(client: TestClient, uuid: str) -> dict[str, Any]:
    r = client.get(f"/api/conversations/{uuid}")
    assert r.status_code == 200, (uuid, r.status_code, r.text[:300])
    return r.json()


def _store(store: Any, uuid: str) -> dict[str, Any]:
    """The store's detail on the wire (the model's own JSON, so omitted fields stay omitted)."""
    d = store.get_conversation(uuid)
    assert d is not None, uuid
    return json.loads(d.model_dump_json())


def _link(d: dict[str, Any], key: str) -> tuple[str, str | None, str | None] | None:
    v = d.get(key)
    return None if v is None else (v["uuid"], v.get("title"), v.get("message_uuid"))


def _fork_uuids(d: dict[str, Any]) -> list[str]:
    return [f["uuid"] for f in d.get("forks") or []]


def _msg_uuids(d: dict[str, Any]) -> set[str]:
    return {m["uuid"] for m in d.get("messages") or []}


def _absent(d: dict[str, Any], *keys: str) -> None:
    for k in keys:
        assert k not in d, (d.get("uuid"), k, d.get(k))


def _cc_file(c: dict[str, Any], claude: Path) -> Path:
    return claude / "projects" / c["project"] / f"{c['session']}.jsonl"


def _write(project: Path, t: gen.Transcript) -> Path:
    path = project / f"{t.session_id}.jsonl"
    fs_path(project).mkdir(parents=True, exist_ok=True)
    fs_path(path).write_bytes(t.bytes())
    return path


# ---------------------------------------------------------------------------
# Claude Code (FK2, FK4, continued)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("via", ["route", "store"])
def test_fk2_fk4_cc_detail_fork_links_go_both_ways_and_chain(cc: SimpleNamespace, via: str) -> None:
    get = (lambda u: _route(cc.client, u)) if via == "route" else (lambda u: _store(cc.store, u))
    src, fork, fof = (get(c["session"]) for c in (SOURCE, FORK, FOF))

    # The source: one fork, no source of its own, no continuation.
    assert _fork_uuids(src) == [FORK["session"]]
    _absent(src, "fork_of", "continued_from", "continued_in")
    f = src["forks"][0]
    assert f["title"] == fork["name"]
    # "Forks" opens the fork at its own copy of the fork point, when known.
    assert f.get("message_uuid") is None or f["message_uuid"] in _msg_uuids(fork)

    # The fork: "Forked from" the source at the fork point, and its own fork (FK4).
    assert _link(fork, "fork_of") == (SOURCE["session"], src["name"], FORK["fork_point"])
    assert FORK["fork_point"] in _msg_uuids(src)
    assert _fork_uuids(fork) == [FOF["session"]]
    _absent(fork, "continued_from", "continued_in")

    # The fork of the fork names the fork, never the first source.
    assert _link(fof, "fork_of") == (FORK["session"], fork["name"], FOF["fork_point"])
    _absent(fof, "forks", "continued_from", "continued_in")


@pytest.mark.parametrize("via", ["route", "store"])
def test_cc_detail_continued_links_go_both_ways_and_are_no_forks(cc: SimpleNamespace, via: str) -> None:
    get = (lambda u: _route(cc.client, u)) if via == "route" else (lambda u: _store(cc.store, u))
    a, b = get(CONT["session"]), get(CONT_TARGET["session"])

    assert _link(a, "continued_in") == (CONT_TARGET["session"], b["name"], None)
    _absent(a, "continued_from", "fork_of", "forks")
    # The target has no record that points back: the link comes from the index.
    assert _link(b, "continued_from") == (CONT["session"], a["name"], None)
    _absent(b, "continued_in", "fork_of", "forks")


def test_cc_detail_without_links_omits_every_link_field(cc: SimpleNamespace) -> None:
    """Every other fixture session has none of the four fields on the wire, and
    the linked ones are the control (so the omission is not just "never sent")."""
    linked = {c["session"] for c in (SOURCE, FORK, FOF, CONT, CONT_TARGET)}
    others = [c for c in CASES.values() if c["session"] not in linked
              and fs_path(_cc_file(c, cc.claude)).is_file()]
    assert others
    for c in others[:6]:
        _absent(_route(cc.client, c["session"]), *LINK_KEYS)
    assert "forks" in _route(cc.client, SOURCE["session"])


def test_fk3_cc_detail_has_no_link_without_exact_evidence(cc: SimpleNamespace) -> None:
    """A look-alike (same opening text and title, five seconds later) and
    records that name the session itself or no valid id link nothing; a real
    ``/branch`` fork in the same project is the control."""
    start = gen.T0 + timedelta(days=61)
    src = gen.Transcript("p129/src", gen.sid(9200), start)
    src.user("Design the cache (fxp129src).")
    src.say("Use an LRU cache.")
    src.user("Write it (fxp129src2).")
    src.say("Written.")

    look = gen.Transcript("p129/look", gen.sid(9201), start + timedelta(seconds=5))
    look.user("Design the cache (fxp129src).")
    look.say("Use an LRU cache.")
    look.user("Try a TTL cache (fxp129look).")
    look.say("A TTL cache needs a clock.")

    bad = gen.Transcript("p129/bad", gen.sid(9202), start + timedelta(seconds=6))
    bad.user("Design the cache (fxp129bad).", forkedFrom={"sessionId": gen.sid(9202), "messageUuid": "m-self"})
    bad.user("Go on (fxp129bad2).", forkedFrom={"sessionId": "../../etc/passwd", "messageUuid": "m-path"})
    bad.say("On.")
    bad.rows.append({"type": "continued-in", "sessionId": gen.sid(9202),
                     "timestamp": "2026-06-02T10:00:10.000Z", "continuedInSessionId": "../other"})

    real = gen.Transcript("p129/real", gen.sid(9203), start + timedelta(seconds=8))
    point = real.branch_from(src, 2)
    real.user("Try a TTL cache instead (fxp129real).")
    real.say("Done.")

    for t in (src, look, bad, real):
        _write(cc.project, t)

    for t in (look, bad):
        _absent(_route(cc.client, t.session_id), *LINK_KEYS)
    got = _route(cc.client, src.session_id)
    assert _fork_uuids(got) == [real.session_id]
    assert _link(_route(cc.client, real.session_id), "fork_of")[::2] == (src.session_id, point)


def test_cc_detail_reads_no_other_session_file_once_the_evidence_is_cached(cc: SimpleNamespace) -> None:
    """H7: a detail never scans the sessions. After one warm detail of each
    linked session, a cold detail (the dict caches dropped, the evidence kept
    in ``summary_cache``) of the fork opens only its own session file."""
    from backend.cache import get_conversation_cache
    from backend.store import invalidate_detail_dict_cache

    for c in (SOURCE, FORK, FOF, CONT, CONT_TARGET):
        _route(cc.client, c["session"])
    get_conversation_cache().clear()
    invalidate_detail_dict_cache()

    own = Path(os.path.realpath(_cc_file(FORK, cc.claude)))
    projects = Path(os.path.realpath(cc.claude / "projects"))
    with open_spy() as seen:
        d = _route(cc.client, FORK["session"])
    sessions = {p for p in seen if p.suffix == ".jsonl" and p.parent.parent == projects}
    assert own in sessions  # the spy sees the detail's own read
    assert sessions <= {own}, sorted(map(str, sessions - {own}))
    # The links are still there (from the cached evidence).
    assert _link(d, "fork_of")[0] == SOURCE["session"]
    assert _fork_uuids(d) == [FOF["session"]]


def test_a_new_fork_shows_on_the_next_detail_of_its_source(cc: SimpleNamespace) -> None:
    start = gen.T0 + timedelta(days=62)
    src = gen.Transcript("p129/new-src", gen.sid(9210), start)
    src.user("Plan the release (fxp129new).")
    src.say("Three steps.")
    _write(cc.project, src)
    before = _route(cc.client, src.session_id)
    _absent(before, *LINK_KEYS)

    fork = gen.Transcript("p129/new-fork", gen.sid(9211), start + timedelta(minutes=1))
    point = fork.branch_from(src, 2)
    fork.user("Do it in two steps (fxp129newfork).")
    fork.say("Two steps.")
    _write(cc.project, fork)

    after = _route(cc.client, src.session_id)
    assert _fork_uuids(after) == [fork.session_id]
    assert _link(_route(cc.client, fork.session_id), "fork_of")[::2] == (src.session_id, point)


# ---------------------------------------------------------------------------
# Codex (FK1 detail, FK4, subagents are no forks)
# ---------------------------------------------------------------------------


def test_fk4_codex_detail_fork_links_go_both_ways_and_chain(cx: SimpleNamespace) -> None:
    root, fork, fof = (_route(cx.client, u) for u in (CX_ROOT, CX_FORK, CX_FOF))

    # The root's spawned subagents (also one with forked_from_id) are no forks.
    assert _fork_uuids(root) == [CX_FORK]
    assert root["forks"][0]["title"] == fork["name"]
    _absent(root, "fork_of", "continued_from", "continued_in")

    assert _link(fork, "fork_of")[:2] == (CX_ROOT, root["name"])
    assert _fork_uuids(fork) == [CX_FOF]
    assert _link(fof, "fork_of")[:2] == (CX_FORK, fork["name"])
    _absent(fof, "forks")
    # Codex writes no continuation record.
    for d in (root, fork, fof):
        _absent(d, "continued_from", "continued_in")


def test_codex_subagents_are_no_forks_in_the_detail(cx: SimpleNamespace) -> None:
    """A spawned child, also one with ``forked_from_id`` or copied history,
    has no "Forked from" (its parent shows in the breadcrumb, not here)."""
    for tid in (CX_CHILD, CX_GRANDCHILD, CX_FORK_AND_SPAWN, CX_OLD_FORMAT, CX_SPAWN_COPIED):
        _absent(_route(cx.client, tid), *LINK_KEYS)
    _absent(_route(cx.client, CX_ROOT_170), *LINK_KEYS)
    # The control: the real fork links.
    assert _link(_route(cx.client, CX_FORK), "fork_of")[0] == CX_ROOT
