"""G5 (#170): the coder's unit tests of the Antigravity subagents and messages.

``backend/antigravity/subagents.py``: the parent rules (``link_parents``), the
descendant counts, the graph, the agent block's ``subagent_ref``, and the
messages between conversations (#91). Synthetic homes only
(``backend.tests.antigravity_fake``).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from backend.tests import antigravity_fake as af
from backend.tests._platform_home import patch_home

A, B, C, D = (f"a6000000-0000-4000-8000-00000000090{n}" for n in range(1, 5))


@dataclass
class Env:
    cli: Path
    data_dir: Path
    tmp: Path

    def store(self) -> Any:
        from backend.store import ConversationStore

        return ConversationStore(data_dir=self.data_dir, claude_dir=self.tmp / "claude")

    def adapter(self) -> Any:
        from backend.sources.registry import get_adapter

        return get_adapter("ANTIGRAVITY", self.store())

    def sync(self) -> None:
        from backend import config
        from backend.archive_sync import SyncContext

        config.get_settings.cache_clear()
        self.adapter().archive_sync(SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=10))

    def rows(self) -> dict[str, dict[str, Any]]:
        return {r["uuid"]: r for r in self.adapter().list_rows(full_content=False, include_phantom=False)}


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
    monkeypatch.setenv("CLAUDE_EXPLORER_ANTIGRAVITY_HOMES", os.pathsep.join([str(cli)]))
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
        config.get_settings.cache_clear()


# --- link_parents: the rules, on rows only -----------------------------------------


def _row(spawned: tuple[str, ...] = (), sidecar: tuple[str, ...] = (), parent: str | None = None) -> dict[str, Any]:
    return {"ag_spawned": {c: {"tool_use_id": "step-1-0", "message_uuid": "m"} for c in spawned},
            "ag_sidecar_children": {c: {} for c in sidecar}, "ag_summary_parent": parent}


def _links(rows: dict[str, dict[str, Any]]) -> dict[str, str]:
    from backend.antigravity.subagents import link_parents

    return link_parents(rows)


def test_the_call_result_wins_over_the_sidecar_and_the_summary() -> None:
    rows = {A: _row(spawned=(C,)), B: _row(sidecar=(C,)), C: _row(parent=B)}
    assert _links(rows) == {C: A}


def test_the_sidecar_wins_over_the_summary() -> None:
    rows = {A: _row(), B: _row(sidecar=(C,)), C: _row(parent=A)}
    assert _links(rows) == {C: B}


def test_the_summary_alone_links() -> None:
    assert _links({A: _row(), C: _row(parent=A)}) == {C: A}


def test_two_parents_of_the_same_kind_give_no_link_even_with_lower_evidence() -> None:
    rows = {A: _row(spawned=(C,)), B: _row(spawned=(C,)), C: _row(parent=A)}
    assert _links(rows) == {}


@pytest.mark.parametrize("rows", [
    {A: _row(spawned=(A,))},
    {A: _row(parent=A)},
], ids=["call", "summary"])
def test_a_self_link_gives_no_link(rows: dict[str, dict[str, Any]]) -> None:
    assert _links(rows) == {}


def test_a_cycle_gives_no_link_and_a_node_under_it_keeps_its_link() -> None:
    rows = {A: _row(spawned=(B,)), B: _row(spawned=(A, C)), C: _row()}
    assert _links(rows) == {C: B}


def test_a_parent_that_is_not_in_the_archive_leaves_a_root() -> None:
    assert _links({C: _row(parent=D)}) == {}


def test_counts_cover_every_depth() -> None:
    from backend.antigravity.subagents import link_rows

    rows = [{"uuid": A, **_row(spawned=(B,))}, {"uuid": B, **_row(sidecar=(C,))}, {"uuid": C, **_row()}]
    link_rows(rows)
    got = {r["uuid"]: (r["parent_uuid"], r["subagent_count"]) for r in rows}
    assert got == {A: (None, 2), B: (A, 1), C: (B, 0)}


def _named(uuid: str, *, fallback: bool, **evidence: Any) -> dict[str, Any]:
    return {"uuid": uuid, "name": f"Antigravity conversation {uuid[:8]}" if fallback else "Own title",
            "ag_name_fallback": fallback, **_row(**evidence)}


def test_a_linked_child_with_the_fallback_name_gets_the_role_of_the_call_then_of_the_sidecar() -> None:
    from backend.antigravity.subagents import link_rows

    parent = _named(A, fallback=False, spawned=(B,), sidecar=(B, C))
    parent["ag_spawned"][B]["role"] = "Seed Counter"
    parent["ag_sidecar_children"][B]["role"] = "Sidecar Role"
    parent["ag_sidecar_children"][C]["role"] = "Bed Counter"
    rows = [parent, _named(B, fallback=True), _named(C, fallback=True)]
    link_rows(rows)
    assert [r["name"] for r in rows] == ["Own title", "Seed Counter", "Bed Counter"]


def test_the_role_never_replaces_a_real_name_and_an_unlinked_row_keeps_the_fallback() -> None:
    from backend.antigravity.subagents import link_rows

    parent = _named(A, fallback=False, spawned=(B,))
    parent["ag_spawned"][B]["role"] = "Seed Counter"
    rows = [parent, _named(B, fallback=False), _named(C, fallback=True, parent=D)]
    link_rows(rows)
    assert [r["name"] for r in rows] == ["Own title", "Own title", f"Antigravity conversation {C[:8]}"]


# --- messages on a projection ----------------------------------------------------


def _system(index: int, sender: str, text: str) -> dict[str, Any]:
    return af.system_message(index, af._t("2026-12-17", "11:00:00"), sender, text)


def _conv(lines: list[dict[str, Any]], conv: str = B) -> dict[str, Any]:
    from backend.antigravity.transcript import StepsRead, project_conversation

    return project_conversation(conv, StepsRead(steps=lines, damaged_lines=0, partial_last_line=False))


def test_a_system_message_from_a_conversation_is_a_received_row_with_the_body_only() -> None:
    from backend.antigravity.subagents import _link_messages, peer_key

    conv = _conv([_system(0, A, "Count the beds.")])
    _link_messages(conv, B, [])
    m = conv["chat_messages"][0]
    assert m["text"] == "Count the beds." and "notice_kind" not in m
    assert (m["peer_ref"]["kind"], m["peer_ref"]["name"], m["peer_ref"]["msg_id"]) == (
        "received", A, peer_key(A, B, "Count the beds."))


def test_the_sidecar_names_the_sender_and_the_same_message_shows_once() -> None:
    from backend.antigravity.subagents import _link_messages

    conv = _conv([_system(0, A, "Count the beds.")])
    side = af.agent_message(C, sender=A, recipient=B, at=af._t("2026-12-17", "11:00:00"), title="Message from Bed Lead",
                            content="Count the beds.", tool="invoke_subagent", args={}, step_index=2, root=A)
    _link_messages(conv, B, [side])
    assert len(conv["chat_messages"]) == 1
    assert conv["chat_messages"][0]["peer_ref"]["name"] == "Bed Lead"


def test_a_sidecar_only_message_shows_at_its_time_and_a_hidden_one_is_a_notice() -> None:
    from backend.antigravity.subagents import _link_messages

    t = af._t("2026-12-17", "11:00:00")
    conv = _conv([af.user_input(0, t, "first"), af.planner(1, af._s(t, 60), content="last")])
    early = af.agent_message(C, sender=A, recipient=B, at=af._s(t, 30), title="Message from X", content="hello",
                             tool="send_message", args={}, step_index=2, root=A)
    hidden = af.notice_message(D, recipient=B, at=af._s(t, 90), content="[Notice] stopped")
    _link_messages(conv, B, [early, hidden])
    msgs = conv["chat_messages"]
    assert [m["text"] for m in msgs] == ["first", "hello", "last", "[Notice] stopped"]
    assert msgs[1]["peer_ref"]["kind"] == "received" and "peer_ref" not in msgs[3]
    assert msgs[3]["notice_kind"] == "system-message"
    assert [m["parent_message_uuid"] for m in msgs[1:]] == [m["uuid"] for m in msgs[:-1]]
    assert conv["current_leaf_message_uuid"] == msgs[-1]["uuid"]


def test_a_system_notice_stays_folded() -> None:
    from backend.antigravity.subagents import _link_messages

    conv = _conv([_system(0, "system", "[Notice] stopped")])
    _link_messages(conv, B, [])
    assert conv["chat_messages"][0]["notice_kind"] == "system-message"
    assert "peer_ref" not in conv["chat_messages"][0]


def test_the_send_and_the_receive_build_the_same_key() -> None:
    from backend.antigravity.subagents import _link_messages

    t = af._t("2026-12-17", "11:00:00")
    sender = _conv([af.planner(0, t, tool_calls=[af.tool_call("send_message", Message="Beds: 3.", Recipient=B)])], A)
    _link_messages(sender, A, [])
    receiver = _conv([_system(0, A, "Beds: 3.")])
    _link_messages(receiver, B, [])
    sent = next(b for b in sender["chat_messages"][0]["content"] if b.get("type") == "tool_use")
    assert sent["peer_ref"]["kind"] == "sent"
    assert sent["peer_ref"]["msg_id"] == receiver["chat_messages"][0]["peer_ref"]["msg_id"]


# --- the adapter, the store, and the graph on the fake ------------------------------------


def test_rows_carry_the_tree_and_the_counts(ag: Env) -> None:
    rows = ag.rows()
    assert rows[af.CHILD]["parent_uuid"] == af.PARENT and rows[af.PARENT]["subagent_count"] == 1
    assert rows[af.NEST_GRANDCHILD]["parent_uuid"] == af.NEST_CHILD
    assert rows[af.NEST_CHILD]["parent_uuid"] == af.NEST_ROOT
    assert (rows[af.NEST_ROOT]["subagent_count"], rows[af.NEST_CHILD]["subagent_count"]) == (2, 1)
    assert rows[af.PLAIN]["parent_uuid"] is None and rows[af.PLAIN]["subagent_count"] == 0


def test_the_list_summary_has_the_badge_count(ag: Env) -> None:
    rows = {r.uuid: r for r in ag.store().list_conversations(source="ANTIGRAVITY")}
    assert rows[af.NEST_ROOT].subagent_count == 2


def test_any_member_gives_the_root_graph(ag: Env) -> None:
    graph = ag.store().subagent_graph(af.NEST_GRANDCHILD)
    assert graph is not None and graph.session_uuid == af.NEST_ROOT and graph.source == "ANTIGRAVITY"
    nodes = {n.id: n for n in graph.agents}
    assert set(nodes) == {af.NEST_CHILD, af.NEST_GRANDCHILD}
    child, grand = nodes[af.NEST_CHILD], nodes[af.NEST_GRANDCHILD]
    assert (child.caller_kind, child.caller_id, child.description, child.agent_type) == (
        "session", af.NEST_ROOT, "Bed Lead", "self")
    assert (grand.caller_kind, grand.caller_id, grand.link_quality, grand.tool_use_id) == (
        "agent", af.NEST_CHILD, "exact", "step-1-0")
    assert grand.invocations[0].outcome == "completed"  # G7a: it sent its count to the child
    assert child.invocations[0].outcome == "launched"  # it never reported to the root
    assert {(e.kind, e.source, e.target) for e in graph.edges} == {
        ("spawned", af.NEST_ROOT, af.NEST_CHILD), ("spawned", af.NEST_CHILD, af.NEST_GRANDCHILD)}


def test_a_conversation_with_no_tree_has_an_empty_graph(ag: Env) -> None:
    graph = ag.store().subagent_graph(af.PLAIN)
    assert graph is not None and graph.session_uuid == af.PLAIN and graph.agents == []


def _blocks(detail: dict[str, Any], name: str) -> list[dict[str, Any]]:
    return [b for m in detail["messages"] for b in m["content"] if b.get("name") == name]


def test_the_invoke_subagent_block_gets_the_ref_of_its_own_child_only(ag: Env) -> None:
    store = ag.store()
    root = store.get_conversation_dict(af.NEST_ROOT)
    (block,) = _blocks(root, "invoke_subagent")
    ref = block["subagent_ref"]
    assert (ref["conversation_uuid"], ref["description"], ref["agent_type"]) == (af.NEST_CHILD, "Bed Lead", "self")
    # Both conversations have a call "step-1-0": the child's call opens the grandchild.
    (child_block,) = _blocks(store.get_conversation_dict(af.NEST_CHILD), "invoke_subagent")
    assert child_block["subagent_ref"]["conversation_uuid"] == af.NEST_GRANDCHILD


def test_the_child_detail_names_its_parent_and_the_root_its_children(ag: Env) -> None:
    store = ag.store()
    assert store.get_conversation_dict(af.NEST_GRANDCHILD)["parent_uuid"] == af.NEST_CHILD
    root = store.get_conversation_dict(af.NEST_ROOT)
    assert root.get("parent_uuid") is None and root["child_uuids"] == [af.NEST_CHILD]


def test_a_child_row_and_detail_are_named_by_the_role(ag: Env) -> None:
    store = ag.store()
    rows = {r.uuid: r for r in store.list_conversations(source="ANTIGRAVITY")}
    assert (rows[af.CHILD].name, rows[af.NEST_GRANDCHILD].name) == ("Seed Counter", "Bed Counter")
    assert rows[af.CHILD].source_name is None
    detail = store.get_conversation_dict(af.CHILD)
    assert (detail["name"], detail["source_name"]) == ("Seed Counter", None)
    nodes = {n.id: n for n in store.subagent_graph(af.NEST_ROOT).agents}
    assert nodes[af.NEST_CHILD].title == "Bed Lead"


def test_load_names_a_child_by_the_sidecar_role_without_the_parent_step_log(ag: Env) -> None:
    from backend.archive_sync import home_key
    from backend.sources.antigravity import clear_antigravity_caches

    archive = ag.data_dir / "antigravity" / home_key(ag.cli)
    (archive / "transcripts" / f"{af.PARENT}.jsonl").unlink()  # no call: only the sidecar names the role
    clear_antigravity_caches()
    adapter = ag.adapter()
    path = next(p for p in adapter.discover() if p.stem == af.CHILD)
    assert adapter.load(path)["name"] == "Seed Counter"


def test_the_call_role_wins_in_the_list_when_the_sidecar_differs(ag: Env) -> None:
    import json

    from backend.archive_sync import home_key
    from backend.sources.antigravity import clear_antigravity_caches

    archive = ag.data_dir / "antigravity" / home_key(ag.cli)
    sidecar = archive / "subagents" / af.PARENT / f"{af.CHILD}.json"
    record = json.loads(sidecar.read_bytes())
    record["subagentDescriptor"]["role"] = "Sidecar Role"
    sidecar.write_bytes(json.dumps(record).encode())
    clear_antigravity_caches()
    adapter = ag.adapter()
    path = next(p for p in adapter.discover() if p.stem == af.CHILD)
    assert adapter.load(path)["name"] == "Sidecar Role"  # load (and search) see only the sidecar
    assert ag.rows()[af.CHILD]["name"] == "Seed Counter"  # the list follows the call


def test_the_fts_search_result_of_a_child_carries_the_role_name(
    ag: Env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from backend import search_index as si
    from backend.search import search_conversations

    idx = si.SearchIndex(tmp_path / "fts.sqlite")
    si.build_full_index(ag.store(), index=idx)
    assert idx.is_ready()
    monkeypatch.setattr(si, "_search_index", idx)
    try:
        # The index itself holds the name (the linear fallback would name it from the list rows).
        (title,) = idx._get_read_conn().execute(
            "SELECT title FROM conversations WHERE conv_uuid = ?", (af.NEST_GRANDCHILD,)).fetchone()
        assert title == "Bed Counter"
        hits = [r for r in search_conversations(ag.store(), "beds", source="ANTIGRAVITY").results
                if r.conversation_uuid == af.NEST_GRANDCHILD]
        assert hits and {r.conversation_name for r in hits} == {"Bed Counter"}
    finally:
        idx.close()


def test_steps_of_a_parent_name_the_child(ag: Env) -> None:
    page = ag.store().steps_page(af.NEST_ROOT)
    assert [(s.name, s.target) for s in page.items] == [("invoke_subagent", af.NEST_CHILD)]


def test_messages_link_both_ways_through_their_index_rows(ag: Env) -> None:
    from backend.cc_peer_messages import compute_links, peer_index_rows

    adapter = ag.adapter()
    convs = {u: adapter.find(u)[0] for u in (af.NEST_ROOT, af.NEST_CHILD, af.NEST_GRANDCHILD)}
    rows = [{"msg_id": r[0], "session_uuid": u, "message_uuid": r[1], "block_id": r[2], "direction": r[3],
             "peer_name": r[4], "because_uuid": r[5], "because_text": r[6], "title": conv["name"]}
            for u, conv in convs.items() for r in peer_index_rows(conv)]

    def links(u: str) -> dict[tuple[str, str], dict[str, Any]]:
        return compute_links([r for r in rows if r["session_uuid"] == u], [r for r in rows if r["session_uuid"] != u])

    received = [m for m in convs[af.NEST_CHILD]["chat_messages"] if (m.get("peer_ref") or {}).get("kind") == "received"]
    # The task from the root and the report from the grandchild; the sidecar copies show no second time.
    assert [m["peer_ref"]["name"] for m in received] == ["Parent Agent", "Bed Counter (self)"]
    got = links(af.NEST_CHILD)
    assert got[(received[0]["uuid"], "")]["conversation_uuid"] == af.NEST_ROOT
    assert got[(received[1]["uuid"], "")]["conversation_uuid"] == af.NEST_GRANDCHILD
    send = next(r for r in rows if r["session_uuid"] == af.NEST_GRANDCHILD and r["direction"] == "sent")
    back = links(af.NEST_GRANDCHILD)[(send["message_uuid"], send["block_id"])]
    assert (back["link_state"], back["conversation_uuid"], back["message_uuid"]) == (
        "linked", af.NEST_CHILD, received[1]["uuid"])


def test_projection_version_is_bumped() -> None:
    from backend.sources.antigravity import ANTIGRAVITY_PROJECTION_VERSION

    assert ANTIGRAVITY_PROJECTION_VERSION >= 2
