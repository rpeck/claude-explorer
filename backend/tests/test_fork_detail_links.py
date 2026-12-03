"""The coder's own checks of the fork links in the detail (issue #46, P1-29).

The tester's suite is ``test_46_fork_detail.py``. Data: the checked-in
synthetic fixtures (P1-03b) and one fork file written here.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from backend import fork_links
from backend.long_paths import fs_path
from backend.store import ConversationStore
from backend.tests.fixtures import subagents_gen as gen

CASES = {c["name"]: c for c in json.loads((gen.CHECKED_IN["claude"] / "cases.json").read_text())}
SRC, FORK, FOF = (CASES[n]["session"] for n in ("branch_source", "branch_fork", "branch_fork_of_fork"))
CONT, TARGET = CASES["continued_in"]["session"], CASES["continued_in_target"]["session"]


@pytest.fixture
def store(tmp_path: Path) -> ConversationStore:
    claude = tmp_path / "claude"
    shutil.copytree(fs_path(gen.CHECKED_IN["claude"]), fs_path(claude))
    data = tmp_path / "data" / "conversations"
    fs_path(data).mkdir(parents=True)
    return ConversationStore(data_dir=data, claude_dir=claude)


def test_detail_links_both_ways_and_reads_no_other_session(
    store: ConversationStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.list_conversations()  # the list pass builds the index
    reads: list[Path] = []
    real = fork_links.read_cc_evidence
    monkeypatch.setattr(fork_links, "read_cc_evidence", lambda p: reads.append(p) or real(p))

    fork = ConversationStore(data_dir=store.data_dir, claude_dir=store.claude_dir).get_conversation_dict(FORK)
    assert fork["fork_of"]["uuid"] == SRC
    assert fork["fork_of"]["message_uuid"] == CASES["branch_fork"]["fork_point"]
    assert [f["uuid"] for f in fork["forks"]] == [FOF]
    assert [f["uuid"] for f in store.get_conversation_dict(SRC)["forks"]] == [FORK]
    assert "fork_of" not in store.get_conversation_dict(SRC)
    assert store.get_conversation_dict(CONT)["continued_in"]["uuid"] == TARGET
    assert store.get_conversation_dict(TARGET)["continued_from"]["uuid"] == CONT
    # The Pydantic path (export) gets the same links.
    assert store.get_conversation(FORK).fork_of.uuid == SRC
    assert reads == []


def test_a_new_fork_shows_after_the_next_list(store: ConversationStore) -> None:
    store.list_conversations()
    assert [f["uuid"] for f in store.get_conversation_dict(SRC)["forks"]] == [FORK]
    new = "46000000-0000-4000-8000-0000000009aa"
    src_file = next(fs_path(store.claude_dir).rglob(f"{SRC}.jsonl"))
    rows = [json.loads(line) for line in src_file.read_text(encoding="utf-8").splitlines()[:2]]
    for r in rows:
        r["forkedFrom"] = {"sessionId": SRC, "messageUuid": r["uuid"]}
        r["sessionId"] = new
    (src_file.parent / f"{new}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    store.list_conversations()
    assert [f["uuid"] for f in store.get_conversation_dict(SRC)["forks"]] == [FORK, new]


def test_link_index_without_a_list(store: ConversationStore) -> None:
    # The graph route (P1-13) can ask before any list ran in the process.
    index = store.link_index()
    assert [e.uuid for e in index.forks(SRC)] == [FORK]
    assert store.link_title(FORK)
