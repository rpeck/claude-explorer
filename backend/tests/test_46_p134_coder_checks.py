"""The coder's own checks of issue #46 P1-34: the detail and the agent page read the session file once.

Counts of opened files and kept bytes, never a time. Synthetic data only.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from backend import cc_subagent_graph as ccg
from backend import cc_subagents
from backend.cc_jsonl_io import discover_jsonl_files, find_jsonl_files
from backend.cc_subagent_enrich import cc_facts
from backend.long_paths import fs_path
from backend.store import ConversationStore
from backend.tests import test_46_enrich as _enrich
from backend.tests.fixtures import subagents_gen as gen
from backend.tests.test_46_enrich import Env, _case, _reset, _write_case, open_spy

env = _enrich.env

OLD = 1_700_000_000_000_000_000  # an mtime well in the past: no fingerprint is racy
FIXTURES = Path(__file__).parent / "fixtures" / "subagents"
AGENT, OTHER = gen.aid(46, 7), gen.aid(46, 8)
BIG = gen.sid(46)


def _age(root: Path, when: int = OLD) -> None:
    for d, _dirs, files in os.walk(fs_path(root)):
        for name in [*files, ""]:
            os.utime(os.path.join(d, name), ns=(when, when))


@pytest.fixture(autouse=True)
def _no_facts() -> Iterator[None]:
    ccg._FACTS.clear()
    yield
    ccg._FACTS.clear()


@pytest.fixture
def big(env: Env) -> Env:
    """The 295-agent session, with 400 big tool results."""
    out = gen.Out()
    gen.big_cases(out, n=46)
    for rel, data in out.files.items():
        path = env.claude / rel.removeprefix("claude/")
        fs_path(path.parent).mkdir(parents=True, exist_ok=True)
        fs_path(path).write_bytes(data)
    t = gen.Transcript("p134/big", BIG, gen.T0)
    for k in range(400):
        text = f"fxp134 line {k}\n" * 2000
        t.call(f"toolu_p134{k:08d}", "Read", {"file_path": f"/w/{k}.py"})
        t.result(f"toolu_p134{k:08d}", text, {"type": "text", "file": {"filePath": f"/w/{k}.py", "content": text}})
    with open(fs_path(_session(env)), "ab") as f:
        f.write(t.bytes())
    _age(env.claude)
    _reset()
    return env


def _session(env: Env, uuid: str = BIG) -> Path:
    return env.claude / "projects" / gen.PROJECT / f"{uuid}.jsonl"


def _opens(seen: list[Path], path: Path) -> int:
    return seen.count(Path(os.path.realpath(path)))


def _view(store: ConversationStore, what: str) -> Any:
    if what == "detail":
        return store.get_conversation_dict(BIG)
    if what == "agent":
        return store.get_agent_conversation_dict(BIG, AGENT, internal=True)
    return store.subagent_graph(BIG, OTHER if what == "resolve" else None)


def _refs(detail: dict[str, Any]) -> set[str]:
    return {b["subagent_ref"].get("agent_id") for m in detail["messages"] for b in m["content"] if b.get("subagent_ref")}


# --- One read ---------------------------------------------------------------


def test_the_detail_the_graph_resolve_and_the_agent_page_share_one_read(big: Env) -> None:
    store = ConversationStore()
    store.list_conversations()
    with open_spy() as seen:
        detail = _view(store, "detail")
    assert len(_refs(detail)) == gen.BIG_AGENTS
    assert _opens(seen, _session(big)) == 1
    for what in ("agent", "graph", "resolve", "agent", "detail"):
        with open_spy() as seen:
            assert _view(store, what)
        assert _opens(seen, _session(big)) == 0, what


@pytest.mark.parametrize("first", ["agent", "graph", "resolve"])
def test_a_view_opened_first_reads_the_session_once_for_the_facts(big: Env, first: str) -> None:
    store = ConversationStore()
    store.list_conversations()
    with open_spy() as seen:
        assert _view(store, first)
    # An agent page also reads the head of the file, for the session's cwd.
    assert _opens(seen, _session(big)) == (2 if first == "agent" else 1)
    with open_spy() as seen:
        assert _view(store, "detail")
    assert _opens(seen, _session(big)) == 1  # the messages


@pytest.mark.parametrize("what", ["detail", "graph", "agent"])
def test_two_concurrent_requests_read_the_file_once(big: Env, monkeypatch: pytest.MonkeyPatch, what: str) -> None:
    store = ConversationStore()
    store.list_conversations()
    store._links()
    reads: list[int] = []
    second = threading.Event()
    real = ccg._rows

    def rows(path: Path, *a: Any, **kw: Any) -> Any:
        if path.name == f"{BIG}.jsonl":
            reads.append(1)
            if len(reads) > 1:
                second.set()
            second.wait(1.0)  # room for the other request to read too, if nothing stops it
        return real(path, *a, **kw)

    monkeypatch.setattr(ccg, "_rows", rows)
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda _: _view(store, what), range(2))
    assert a == b
    assert len(reads) == 1


# --- Freshness --------------------------------------------------------------


def test_every_view_sees_an_appended_call(big: Env) -> None:
    store = ConversationStore()
    for what in ("detail", "graph", "agent"):
        _view(store, what)
    for n in (1, 2):  # a live session grows more than once
        ghost = f"aghost{n}"
        t = gen.Transcript(f"p134/more{n}", BIG, gen.T0)
        t.call(f"toolu_more{n}", "Agent", gen.agent_input(f"More {n}.", f"More {n}"))
        t.result(f"toolu_more{n}", "Done.", {"agentId": ghost, "status": f"fxstatus{n}"})
        path = _session(big)
        with open(fs_path(path), "ab") as f:
            f.write(t.bytes())
        os.utime(fs_path(path), ns=(OLD, OLD + n * 1_000_000_000))
        with open_spy() as seen:
            detail = _view(store, "detail")
        assert ghost in _refs(detail)
        assert f"fxstatus{n}" in json.dumps(detail)
        assert _opens(seen, path) <= 2  # the read, and the tail for the session's state
        with open_spy() as seen:
            for what in ("graph", "resolve"):
                assert ghost in {x.id for x in _view(store, what).agents}, what
            assert store.get_agent_conversation_dict(BIG, ghost, internal=True)["transcript_state"] == "missing"
        assert _opens(seen, path) <= 1  # the head, for the cwd of a ghost


def _load(path: Path) -> tuple[list[str], int, list[str]]:
    """The call ids, how often the file was opened, and the diagnostics."""
    diags: list[Any] = []
    with open_spy() as seen:
        t = ccg._load(path, "owner", diags, "the name")
    return [c.tool_use_id for c in t.calls], _opens(seen, path), [d.detail for d in diags]


def _transcript(path: Path, *ids: str, when: int = OLD) -> Path:
    t = gen.Transcript("p134/small", BIG, gen.T0)
    for i in ids:
        t.call(i, "Agent", gen.agent_input("Do it.", "Do it"))
    fs_path(path.parent).mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fs_path(tmp).write_bytes(t.bytes())
    os.utime(fs_path(tmp), ns=(when, when))
    os.replace(fs_path(tmp), fs_path(path))
    return path


def test_a_replaced_file_of_the_same_size_and_time_is_read_again(env: Env) -> None:
    path = _transcript(env.tmp / "a" / "s.jsonl", "toolu_1")
    assert _load(path)[:2] == (["toolu_1"], 1)
    assert _load(path)[:2] == (["toolu_1"], 0)
    _transcript(path, "toolu_2")
    assert _load(path)[:2] == (["toolu_2"], 1)


def test_two_copies_of_a_session_have_their_own_facts(env: Env) -> None:
    live = _transcript(env.tmp / "live" / "s.jsonl", "toolu_1", "toolu_2")
    copy = _transcript(env.tmp / "copy" / "s.jsonl", "toolu_1")
    for _ in range(2):
        assert (_load(live)[0], _load(copy)[0]) == (["toolu_1", "toolu_2"], ["toolu_1"])


def test_a_file_changed_in_this_clock_tick_is_not_kept(env: Env) -> None:
    path = _transcript(env.tmp / "a" / "s.jsonl", "toolu_1", when=2**62)  # a time to come is always racy
    assert [_load(path)[1] for _ in range(2)] == [1, 1]
    ccg.read_rows(path)
    assert _load(path)[1] == 1 and not ccg._FACTS


def test_bad_lines_are_reported_on_every_load_and_an_unreadable_file_is_not_kept(env: Env) -> None:
    path = _transcript(env.tmp / "a" / "s.jsonl", "toolu_1")
    with open(fs_path(path), "ab") as f:
        f.write(b"{broken\n[1]\n")
    _age(path.parent)
    assert [_load(path) for _ in range(2)] == [
        (["toolu_1"], 1, ["the name has 2 bad line(s)"]), (["toolu_1"], 0, ["the name has 2 bad line(s)"])]
    folder = env.tmp / "folder.jsonl"
    fs_path(folder).mkdir()
    os.utime(fs_path(folder), ns=(OLD, OLD))
    assert [_load(folder)[2] for _ in range(2)] == [["the name cannot be read"]] * 2
    assert str(folder) not in ccg._FACTS


# --- Memory -----------------------------------------------------------------


def test_the_kept_facts_of_a_big_session_are_small(big: Env) -> None:
    ConversationStore().get_conversation_dict(BIG)
    size = fs_path(_session(big)).stat().st_size
    kept = sum(len(f) for _, f in ccg._FACTS.values())
    assert size > 20_000_000
    assert 0 < kept < 1_000_000
    assert b"fxp134 line" not in b"".join(f for _, f in ccg._FACTS.values())


def test_the_kept_facts_are_bounded_and_the_oldest_go_first(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = [_transcript(env.tmp / "a" / f"{k}.jsonl", *(f"toolu_{i}" for i in range(50))) for k in range(6)]
    _load(paths[0])
    one = len(ccg._FACTS[str(paths[0])][1])
    monkeypatch.setattr(ccg, "_FACTS_MAX_BYTES", one * 3 + 10)
    for p in (*paths[1:3], paths[0], paths[3]):
        _load(p)
    assert set(ccg._FACTS) == {str(paths[k]) for k in (0, 2, 3)}
    monkeypatch.setattr(ccg, "_FACTS_MAX_BYTES", one - 1)
    assert len(_load(paths[4])[0]) == 50
    assert not ccg._FACTS


# --- A new process ----------------------------------------------------------


def test_a_new_process_finds_the_facts_of_a_settled_big_file(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _transcript(env.tmp / "a" / "s.jsonl", "toolu_1")
    _load(path)
    ccg._FACTS.clear()
    assert _load(path)[1] == 1  # a small file: cheaper to read than to store
    monkeypatch.setattr(ccg, "_STORE_MIN_BYTES", 1)
    ccg._FACTS.clear()
    _load(path)
    ccg._FACTS.clear()
    assert _load(path)[:2] == (["toolu_1"], 0)
    monkeypatch.setattr(ccg, "_CODE", "other code")
    assert _load(path)[:2] == (["toolu_1"], 1)
    live = _transcript(env.tmp / "a" / "live.jsonl", "toolu_1", when=ccg.time.time_ns() - 60 * 10**9)
    _load(live)
    ccg._FACTS.clear()
    assert _load(live)[1] == 1


# --- The same answers -------------------------------------------------------


def _full_load(path: Path, owner: str, diags: list[Any], name: str) -> Any:
    """The reader before P1-34: it kept every input, result, and user text whole."""
    t = ccg._Transcript(owner)
    for row in ccg._rows(path, diags, name):
        message = row.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if row.get("forkedFrom"):
            continue
        if row.get("type") == "assistant" and isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_use" and isinstance(b.get("id"), str) and b["id"]:
                    inp = b.get("input")
                    t.calls.append(ccg._Call(b["id"], str(b.get("name") or ""), inp if isinstance(inp, dict) else {},
                                             owner, row.get("uuid")))
        elif row.get("type") == "user":
            results = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"] \
                if isinstance(content, list) else []
            for b in results:
                tid = b.get("tool_use_id")
                if isinstance(tid, str) and tid:
                    t.results[tid] = (row.get("toolUseResult") if len(results) == 1 else None, b.get("is_error") is True)
            text = None if results else ccg._user_text(row)
            if text is not None:
                t.notes.append((row.get("uuid"), text))
    return t


def _answers(session: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for focus in (None, *(n.id for n in ccg._build(session).graph.agents)):
        out[f"graph {focus}"] = ccg._build(session, focus).graph.model_dump(mode="json")
        out[f"facts {focus}"] = cc_facts(session, focus)
    return out


SESSIONS = sorted(FIXTURES.glob("projects/*/[0-9a-f]*.jsonl"))


@pytest.mark.parametrize("session", SESSIONS, ids=[p.stem[-4:] for p in SESSIONS])
def test_the_compact_facts_give_the_same_graph_and_refs(session: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    got = [_answers(session) for _ in range(2)]  # read, then kept
    monkeypatch.setattr(ccg, "_load", _full_load)
    assert got == [_answers(session)] * 2


def test_the_compact_facts_of_odd_rows_give_the_same_graph_and_refs(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    c = _case("p134_odd", 934)
    a = [gen.aid(c.n, k) for k in range(1, 7)]
    c.root.user("Odd rows.")
    # A call of another tool that a meta names, with a status, and one that runs in the background.
    c.root.call("toolu_skill", "Skill", {"skill": "x", "description": ["not", "text"]})
    c.root.result("toolu_skill", "ok", {"status": "forked", "agentId": a[0], "totalTokens": 5, "content": "fxlong"})
    c.current(a[0], "Skill prompt.", "Done.", {"agentType": "x", "toolUseId": "toolu_skill"})
    c.root.call("toolu_bash", "Bash", {"run_in_background": True, "command": "ls", "prompt": "Third."})
    c.current(a[1], "Second.", "Done.", {"toolUseId": "toolu_bash"})
    # The result before its call, odd input and result types, a list report.
    c.root.result("toolu_late", "ok", {"status": "completed", "agentId": a[2],
                                       "content": [{"type": "text", "text": " The report. "}, {"type": "image"}]})
    c.root.call("toolu_late", "Agent", {"prompt": "Third.", "description": 7, "subagent_type": "kind"})
    c.current(a[2], "Third.", "Done.", None)
    c.root.call("toolu_odd", "Agent", {"prompt": ["x"], "to": {"a": 1}, "run_in_background": "yes"})
    c.root.result("toolu_odd", "ok", {"status": {"x": 1}, "agentId": 5, "isAsync": 1, "totalTokens": True})
    c.root.call("toolu_text", "Task", gen.agent_input("Fifth.", "Fifth"))
    c.root.result("toolu_text", "Error", "Error: a plain text result")
    c.current(a[4], "Fifth.", "Done.", None)
    c.root.call("toolu_send", "SendMessage", {"to": a[0], "message": "More."})
    c.root.user("  \n" + gen.notification(a[0], "toolu_skill", "Skill", "The end.", c.session))
    uuid = _write_case(env, c)
    session = _session(env, uuid)
    got = _answers(session)
    assert {"toolu_late", "toolu_odd", "toolu_text", "toolu_send"} <= set(got["facts None"]["refs"])
    assert got["facts None"]["refs"]["toolu_late"]["result"] == "The report."
    assert {n["tool_use_id"] for n in got["graph None"]["agents"]} >= {"toolu_skill", "toolu_bash", "toolu_late"}
    monkeypatch.setattr(ccg, "_load", _full_load)
    assert got == _answers(session)


# --- The lookup -------------------------------------------------------------


def test_the_lookup_finds_what_discovery_finds_and_only_by_name(env: Env) -> None:
    dup = env.claude / "projects" / "-another"
    fs_path(dup).mkdir()
    stem = SESSIONS[0].stem
    fs_path(dup / f"{stem}.jsonl").write_bytes(b"")
    fs_path(env.claude / "projects" / "a-file").write_bytes(b"")
    found = list(discover_jsonl_files(env.claude))
    assert len({p.stem for p in found}) < len(found)
    for s in {p.stem for p in found}:
        assert find_jsonl_files(env.claude, s) == [p for p in found if p.stem == s]
    inside = f"{gen.PROJECT}/{stem}"
    for bad in ("", ".", "..", "nope", "*", f"../{inside}", f"./{stem}", str(_session(env, stem))[:-6], stem.upper() + "A",
                stem + "\n", stem + "\0", "agent-" + stem, "agent-4600101"):
        assert find_jsonl_files(env.claude, bad) == [], bad
        assert ConversationStore().get_conversation_dict(bad) is None
    assert find_jsonl_files(env.claude / "missing", stem) == []


def test_an_agent_page_of_an_internal_run_still_gets_no_refs(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    case = _enrich.CASES["internal_mixed"]
    store = ConversationStore()
    from backend import cc_subagent_enrich

    asked: list[Any] = []
    real = cc_subagent_enrich.cc_facts
    monkeypatch.setattr(cc_subagent_enrich, "cc_facts", lambda *a: (asked.append(a[1]), real(*a))[1])
    for run in case["internal"]:
        assert store.get_agent_conversation_dict(case["session"], run, internal=True)["is_internal"] is True
    assert asked == []


def test_the_session_cwd_is_the_first_turns(env: Env) -> None:
    for path in discover_jsonl_files(env.claude):
        cc_subagents._cwd_cache.clear()
        cold = cc_subagents._session_cwd(path)
        cc_subagents._cwd_cache.clear()
        ccg.read_rows(path)
        assert cc_subagents._session_cwd(path) == cold


def test_the_lookup_compares_the_case_of_a_name(env: Env) -> None:
    """On a file system that ignores case, a built path would open another name's file."""
    fs_path(env.claude / "projects" / gen.PROJECT / "fxABC.jsonl").write_bytes(b"")
    assert [find_jsonl_files(env.claude, s) != [] for s in ("fxABC", "fxabc", "FXABC")] == [True, False, False]


def test_the_mcpb_bundle_holds_what_a_claude_code_read_imports(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(repo / "scripts"))
    import mcpb_import_closure

    inside, _ = mcpb_import_closure.compute_closure(
        entry_module="mcp_server.server", project_root=repo,
        project_packages={"mcp_server", "backend", "cli", "fetcher"})
    assert {"backend.cc_subagent_graph", "backend.cc_task_notification", "backend.fork_links"} <= inside
