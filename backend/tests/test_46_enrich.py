"""Issue #46 Phase 1, P1-12: the enrichment of a conversation detail.

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-12, §5
(CX5), §9, §10; the old test cases E1, E2, E3, B1, B2, B4, C3, and C7
(``ff1a9422:PLANS/2026.10.24-subagent-viewer-test-cases.md``); the contract
``PLANS/contracts/46-phase1/models.md`` §3.1, §3.2, §4.3, §4.5.

What P1-12 must do, on the detail of a session (``store.get_conversation`` and
``GET /api/conversations/{uuid}``):

* ``subagent_ref`` on every ``tool_use`` block named ``Agent``, ``Task``,
  ``Workflow``, or ``SendMessage`` (in-session only: a cross-session send
  keeps only its ``peer_ref``), and on every Codex ``spawn_agent`` block; also
  when no transcript links. The target (``agent_id``, ``run_id``,
  ``conversation_uuid``) only for a verified link. Each ref holds its own
  invocation's outcome and usage.
* The three optional ref fields, each left out of the JSON when null:
  ``is_fork`` (the target's meta has ``isFork: true``), ``transcript_state``
  ``"missing"`` for a ghost target, and ``result`` (the text of the paired
  tool result).
* ``message_id`` (the raw Anthropic ``message.id``) on each merged message.
* ``task_notification`` on a notice row whose raw ``<task-notification>``
  names a known agent (parsed before #76 strips the tags; the text keeps
  main's stripped form).
* Cowork Agent and Task calls get the same refs.
* The enriched detail is keyed on the evidence revision, outside the dict
  cache, and the shared cached objects are never changed (copy first).

Tests go through the public detail API, so the module names matter little.
Synthetic data only: the checked-in ``fixtures/subagents``,
``codex_subagents``, and ``cowork_subagents`` sets, copied to a temporary
folder, plus sessions built here with ``subagents_gen``.
"""

from __future__ import annotations

import builtins
import copy
import io
import json
import os
import re
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.long_paths import display_path, fs_path
from backend.tests._platform_home import patch_home
from backend.tests.fixtures import subagents_gen as gen

XFAIL = pytest.mark.xfail(strict=True, reason="46 P1-12")

CC_FIXTURES = gen.CHECKED_IN["claude"]
CX_FIXTURES = gen.CHECKED_IN["codex"]
CW_FIXTURES = gen.CHECKED_IN["cowork"]
CASES = {c["name"]: c for c in json.loads((CC_FIXTURES / "cases.json").read_text(encoding="utf-8"))}
CW_CASES = {c["name"]: c for c in json.loads((CW_FIXTURES / "cases.json").read_text(encoding="utf-8"))}


# ---------------------------------------------------------------------------
# Accessors: the one place that knows the assumed names
# ---------------------------------------------------------------------------

#: Wire names (models.md §3.1, §3.2, §4.5).
REF, NOTE, MSG_ID = "subagent_ref", "task_notification", "message_id"
OPTIONAL_REF_FIELDS = ("is_fork", "transcript_state", "result")
#: The only tool names that may carry a ref.
REF_TOOLS = {"Agent", "Task", "Workflow", "SendMessage", "spawn_agent"}

#: main's #76 rule for a notice row's text (``cc_message_transforms._TAG_RE``).
_TAG_RE = re.compile(r"</?[A-Za-z][\w-]*>")

SYNC_USAGE = {"total_tokens": 1500, "tool_uses": 2, "duration_ms": 4200, "source": "tool_result"}
NOTE_USAGE = {**SYNC_USAGE, "source": "task_notification"}


def _route(env: Env, uuid: str) -> dict[str, Any]:
    """``GET /api/conversations/{uuid}`` (the cached-dict path)."""
    r = env.client.get(f"/api/conversations/{uuid}")
    assert r.status_code == 200, r.text
    return r.json()


def _store_detail(uuid: str) -> dict[str, Any]:
    """``ConversationStore().get_conversation`` (export and MCP use it), as JSON."""
    from backend.store import ConversationStore

    detail = ConversationStore().get_conversation(uuid)
    assert detail is not None, uuid
    return detail.model_dump(mode="json")


def _detail(env: Env, uuid: str, path: str) -> dict[str, Any]:
    return _route(env, uuid) if path == "route" else _store_detail(uuid)


def _tool_uses(detail: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """``{block id: tool_use block}`` of every message."""
    out: dict[str, dict[str, Any]] = {}
    for m in detail["messages"]:
        for b in m["content"]:
            if b.get("type") == "tool_use" and b.get("id"):
                assert b["id"] not in out, b["id"]
                out[b["id"]] = b
    return out


def _ref(detail: dict[str, Any], tool_id: str) -> dict[str, Any] | None:
    return _tool_uses(detail)[tool_id].get(REF)


def _has_ref(detail: dict[str, Any], tool_id: str) -> dict[str, Any]:
    ref = _ref(detail, tool_id)
    assert ref is not None, f"no {REF} on {tool_id}"
    return ref


def _inv(ref: dict[str, Any]) -> tuple[Any, Any, Any]:
    inv = ref.get("invocation") or {}
    return inv.get("tool_use_id"), inv.get("kind"), inv.get("outcome")


def _message(detail: dict[str, Any], uuid: str) -> dict[str, Any]:
    (m,) = [m for m in detail["messages"] if m["uuid"] == uuid]
    return m


def _all_refs(detail: dict[str, Any]) -> list[tuple[str | None, dict[str, Any]]]:
    """``(tool name, ref)`` of every block, nested content too."""
    out: list[tuple[str | None, dict[str, Any]]] = []

    def walk(blocks: list[dict[str, Any]] | None) -> None:
        for b in blocks or []:
            if b.get(REF) is not None:
                out.append((b.get("name") if b.get("type") == "tool_use" else f"<{b.get('type')}>", b[REF]))
            walk(b.get("content") if isinstance(b.get("content"), list) else None)

    for m in detail["messages"]:
        walk(m["content"])
    return out


def _contains_key(obj: Any, keys: set[str]) -> bool:
    if isinstance(obj, dict):
        return any(k in keys and v is not None for k, v in obj.items()) or any(
            _contains_key(v, keys) for v in obj.values()
        )
    if isinstance(obj, (list, tuple)):
        return any(_contains_key(v, keys) for v in obj)
    return False


# ---------------------------------------------------------------------------
# Environments
# ---------------------------------------------------------------------------


@dataclass
class Env:
    tmp: Path
    claude: Path
    data_dir: Path
    cowork_root: Path
    codex: Path
    client: TestClient

    def session_file(self, uuid: str, project: str = gen.PROJECT) -> Path:
        return self.claude / "projects" / project / f"{uuid}.jsonl"


def _reset() -> None:
    from backend import config
    from backend import search_index as si
    from backend import summary_cache as sc
    from backend.cache import clear_cache
    from backend.sources.codex import clear_codex_caches
    from backend.store import clear_cowork_summary_cache, invalidate_detail_dict_cache

    si.reset_search_index_for_tests()
    sc.reset_summary_cache_for_tests()
    clear_cache()
    clear_cowork_summary_cache()
    clear_codex_caches()
    invalidate_detail_dict_cache()
    config.get_settings.cache_clear()


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    """The Claude Code and Cowork fixture sets in a temporary home (no Codex)."""
    from backend import search_index as si
    from backend import summary_cache as sc
    from backend.main import app

    fs_path(patch_home(monkeypatch, tmp_path / "home")).mkdir(parents=True, exist_ok=True)
    claude = tmp_path / "claude"
    shutil.copytree(fs_path(CC_FIXTURES), fs_path(claude))
    cowork_root = tmp_path / "desktop" / "local-agent-mode-sessions"
    for d in sorted(p for p in CW_FIXTURES.iterdir() if p.is_dir()):
        shutil.copytree(fs_path(d), fs_path(cowork_root / d.name))
    data_dir = tmp_path / "explorer" / "conversations"
    fs_path(data_dir).mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLAUDE_DIR", str(claude))
    monkeypatch.setenv("CLAUDE_DESKTOP_APP_DIR", str(tmp_path / "desktop"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "no-codex"))
    index_path = tmp_path / "explorer" / "search-index.sqlite"
    monkeypatch.setattr(si, "default_index_path", lambda: index_path)
    monkeypatch.setattr(sc, "default_index_path", lambda: index_path)
    _reset()
    try:
        yield Env(tmp_path, claude, data_dir, cowork_root, tmp_path / "no-codex", TestClient(app))
    finally:
        _reset()


@pytest.fixture
def codex_env(env: Env, monkeypatch: pytest.MonkeyPatch) -> Env:
    """``env`` plus the ``codex_subagents`` set, copied into the archive."""
    from backend import config
    from backend.archive_sync import SyncContext
    from backend.sources.registry import get_adapter
    from backend.store import ConversationStore

    codex = env.tmp / "home" / ".codex"
    shutil.copytree(fs_path(CX_FIXTURES / "sessions"), fs_path(codex / "sessions"))
    monkeypatch.setenv("CODEX_HOME", str(codex))
    _reset()
    get_adapter("CODEX", ConversationStore()).archive_sync(
        SyncContext(settings=config.get_settings(), reason="cli", lock_timeout_s=10)
    )
    _reset()
    env.codex = codex
    return env


def _write_case(env: Env, case: gen.CCCase) -> str:
    """Write a synthetic Claude Code case into ``env.claude``; returns its session uuid."""
    case.done("P1-12 synthetic case")
    for rel, data in case.out.files.items():
        assert rel.startswith("claude/projects/"), rel
        path = env.claude / rel.removeprefix("claude/")
        fs_path(path.parent).mkdir(parents=True, exist_ok=True)
        fs_path(path).write_bytes(data)
    _reset()
    return case.session


def _case(name: str, n: int) -> gen.CCCase:
    """A synthetic case; ``n`` from 900 up keeps its ids apart from the checked-in set."""
    return gen.CCCase(gen.Out(), name, n)


def _touch_later(path: Path) -> None:
    """Move the mtime one second on: a write within one clock tick still changes the stamp."""
    st = os.stat(fs_path(path))
    os.utime(fs_path(path), ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))


@contextmanager
def open_spy() -> Iterator[list[Path]]:
    """Record the real path of every file opened through ``open``/``io.open``/``os.open``."""
    seen: list[Path] = []
    real_open, real_io_open, real_os_open = builtins.open, io.open, os.open

    def note(target: Any) -> None:
        if isinstance(target, (str, bytes, os.PathLike)):
            seen.append(Path(os.path.realpath(display_path(os.fsdecode(target)))))

    def spy_open(file: Any, *a: Any, **kw: Any) -> Any:
        note(file)
        return real_open(file, *a, **kw)

    def spy_io_open(file: Any, *a: Any, **kw: Any) -> Any:
        note(file)
        return real_io_open(file, *a, **kw)

    def spy_os_open(path: Any, *a: Any, **kw: Any) -> Any:
        note(path)
        return real_os_open(path, *a, **kw)

    mp = pytest.MonkeyPatch()
    mp.setattr(builtins, "open", spy_open)
    mp.setattr(io, "open", spy_io_open)
    mp.setattr(os, "open", spy_os_open)
    try:
        yield seen
    finally:
        mp.undo()


# ---------------------------------------------------------------------------
# E1, B1: refs on Agent and Task blocks (old_shapes: the five result shapes)
# ---------------------------------------------------------------------------

OLD = CASES["old_shapes"]
OLD_N = 15


def _old_shape_expectations() -> list[tuple[int, str, str]]:
    return [(k, tool, shape) for k, (tool, shape) in enumerate(
        ((t, s) for t in ("Task", "Agent") for s in gen.SHAPES), start=1)]


@XFAIL
@pytest.mark.parametrize("path", ["route", "store"])
def test_b1_e1_each_agent_and_task_call_gets_its_own_ref(env: Env, path: str) -> None:
    """B1: each shape's outcome and usage; a target only from a verified link (``agentId``)."""
    detail = _detail(env, OLD["session"], path)
    for k, tool, shape in _old_shape_expectations():
        tid = gen.tuid(OLD_N, k)
        ref = _has_ref(detail, tid)
        has_id = shape in ("older_finished", "current_finished", "background")
        background_agent = shape == "background" and tool == "Agent"
        outcome = {"older_finished": "completed", "current_finished": "completed", "oldest": "unknown",
                   "oldest_interrupted": "interrupted",
                   "background": "completed" if background_agent else "launched"}[shape]
        usage = NOTE_USAGE if background_agent else None if shape == "background" else SYNC_USAGE
        assert ref["agent_id"] == (gen.aid(OLD_N, k) if has_id else None), (k, shape)
        assert (ref["run_id"], ref["conversation_uuid"]) == (None, None)
        assert (ref["agent_type"], ref["description"]) == ("general-purpose", f"{tool} {shape}")
        assert _inv(ref) == (tid, "spawn", outcome), (k, tool, shape)
        assert ref["invocation"]["usage"] == usage, (k, tool, shape)
        if shape != "background":
            assert ref.get("result") == f"Check {k} done.", (k, shape)


@XFAIL
def test_b1_a_task_block_without_a_target_has_no_open_target_fields(env: Env) -> None:
    """B1, review 5: a result without ``agentId`` and no linked transcript: facts, no target."""
    detail = _route(env, OLD["session"])
    for k, _tool, shape in _old_shape_expectations():
        if shape in ("oldest", "oldest_interrupted"):
            ref = _has_ref(detail, gen.tuid(OLD_N, k))
            assert (ref["agent_id"], ref["run_id"], ref["conversation_uuid"]) == (None, None, None)
            assert ref.get("transcript_state") != "missing"


@XFAIL
@pytest.mark.parametrize(
    ("name", "calls"),
    [
        # Two calls with one prompt, two agents, no exact evidence: ambiguous, no target (B2 case 1).
        ("same_prompt", (1, 2)),
        # The meta's toolUseId names no call: dangling; the prompt match must not win (V3).
        ("dangling_tool_use_id", (1,)),
    ],
)
def test_b2_an_unlinked_call_keeps_its_outcome_and_usage_and_gets_no_target(
    env: Env, name: str, calls: tuple[int, ...]
) -> None:
    case = CASES[name]
    n = int(case["session"][-3:])
    detail = _route(env, case["session"])
    for k in calls:
        tid = gen.tuid(n, k)
        ref = _has_ref(detail, tid)
        assert ref["agent_id"] is None, (name, k)
        assert _inv(ref) == (tid, "spawn", "unknown")
        assert ref["invocation"]["usage"] == SYNC_USAGE


# ---------------------------------------------------------------------------
# The three optional fields: is_fork, transcript_state, result
# ---------------------------------------------------------------------------


@XFAIL
def test_ghost_target_has_transcript_state_missing_and_its_result(env: Env) -> None:
    """A11, C1: a result names the agent, no transcript on disk: the target stays, marked missing."""
    case = CASES["ghost"]
    detail = _route(env, case["session"])
    for k in (1, 2):
        ref = _has_ref(detail, gen.tuid(12, k))
        assert gen.aid(12, k) in case["ghosts"]
        assert ref["agent_id"] == gen.aid(12, k)
        assert ref.get("transcript_state") == "missing"
        assert _inv(ref) == (gen.tuid(12, k), "spawn", "completed")
        assert ref.get("result") == f"Check {k} passed."


@XFAIL
def test_is_fork_comes_from_the_target_meta(env: Env) -> None:
    c = _case("p112_is_fork", 901)
    c.root.user("Two helpers (fxp112fork).")
    fork, plain = gen.aid(c.n, 1), gen.aid(c.n, 2)
    tf, tp = c.tool_id(), c.tool_id()
    gen.spawn(c.root, "Agent", tf, fork, "Fork helper.", "Fork helper", "current_finished", "Forked done.")
    c.current(fork, "Fork helper.", "Forked done (fxp112forkagent).", gen.meta("Fork helper", tool_use_id=tf, isFork=True))
    gen.spawn(c.root, "Agent", tp, plain, "Plain helper.", "Plain helper", "current_finished", "Plain done.")
    c.current(plain, "Plain helper.", "Plain done (fxp112plain).", gen.meta("Plain helper", tool_use_id=tp))
    c.root.say("Done.")
    detail = _route(env, _write_case(env, c))

    forked, normal = _has_ref(detail, tf), _has_ref(detail, tp)
    assert (forked["agent_id"], forked.get("is_fork")) == (fork, True)
    assert normal["agent_id"] == plain
    assert not normal.get("is_fork")


@XFAIL
def test_optional_ref_fields_are_left_out_when_null(env: Env) -> None:
    """models.md §4.5: ``is_fork``, ``transcript_state``, ``result`` are never sent as null."""
    seen = 0
    for case in CASES.values():
        if not case["session"] or case["project"] != gen.PROJECT:
            continue
        for name, ref in _all_refs(_route(env, case["session"])):
            seen += 1
            for key in OPTIONAL_REF_FIELDS:
                assert key not in ref or ref[key] is not None, (case["name"], name, key)
    assert seen > 0, f"no {REF} in any fixture session"


# ---------------------------------------------------------------------------
# Workflow and SendMessage (in-session; cross-session keeps only peer_ref)
# ---------------------------------------------------------------------------


@XFAIL
def test_workflow_block_targets_its_run(env: Env) -> None:
    case = CASES["workflow"]
    (run,) = case["workflow_runs"]
    ref = _has_ref(_route(env, case["session"]), gen.tuid(7, 1))
    assert (ref["run_id"], ref["agent_id"], ref["conversation_uuid"]) == (run, None, None)
    assert ref["description"] == "Review the parser"


@XFAIL
def test_b4_send_message_gets_its_own_invocation_and_the_spawn_keeps_its_outcome(env: Env) -> None:
    """A9, B4: the SendMessage block shows its own outcome; the Agent block keeps ``completed``."""
    case = CASES["send_message"]
    detail = _route(env, case["session"])
    agent = gen.aid(8, 1)
    spawn, send = _has_ref(detail, gen.tuid(8, 1)), _has_ref(detail, gen.tuid(8, 2))
    assert spawn["agent_id"] == send["agent_id"] == agent
    assert _inv(spawn) == (gen.tuid(8, 1), "spawn", "completed")
    assert _inv(send) == (gen.tuid(8, 2), "message", "launched")
    assert _tool_uses(detail)[gen.tuid(8, 2)].get("peer_ref") is None


@XFAIL
def test_e1_cross_session_send_keeps_only_its_peer_ref_and_other_tools_get_no_ref(env: Env) -> None:
    """E1: refs only on agent tools; an unknown tool with the same input shape gets none."""
    c = _case("p112_cross_session", 902)
    c.root.user("Ask the reviewer (fxp112cross).")
    agent, ta = gen.aid(c.n, 1), c.tool_id()
    gen.spawn(c.root, "Agent", ta, agent, "Check the diff.", "Check diff", "current_finished", "Diff OK.")
    c.current(agent, "Check the diff.", "Diff OK (fxp112crossagent).", gen.meta("Check diff", tool_use_id=ta))
    send = c.tool_id()
    c.root.call(send, "SendMessage", {"to": "reviewer", "message": "Please review.", "summary": "Please review"})
    c.root.result(send, [{"type": "text", "text": "Message sent."}],
                  {"success": True, "message": "sent", "msg_id": "pm-0000000000000902"})
    lookalikes = []
    for name in ("mcp__team__Agent", "Agents", "Bash"):
        t = c.tool_id()
        lookalikes.append(t)
        # Same input shape as an Agent call, and a result that names an agent id.
        gen.spawn(c.root, name, t, gen.aid(c.n, 9), "Check the diff.", "Check diff", "current_finished", "Diff OK.")
    c.root.say("Done.")
    detail = _route(env, _write_case(env, c))
    blocks = _tool_uses(detail)

    assert _has_ref(detail, ta)["agent_id"] == agent  # enrichment ran on this session
    assert blocks[send].get("peer_ref", {}).get("kind") == "sent"
    assert blocks[send].get(REF) is None
    for t in lookalikes:
        assert blocks[t].get(REF) is None, blocks[t]["name"]


@XFAIL
def test_e1_refs_only_on_agent_tools_in_every_fixture_session(env: Env) -> None:
    names: set[str | None] = set()
    for case in CASES.values():
        if case["session"] and case["project"] == gen.PROJECT:
            names |= {name for name, _ in _all_refs(_route(env, case["session"]))}
    assert names, f"no {REF} in any fixture session"
    assert names <= REF_TOOLS


# ---------------------------------------------------------------------------
# E2: message_id
# ---------------------------------------------------------------------------


def _raw_rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in fs_path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


@XFAIL
@pytest.mark.parametrize("path", ["route", "store"])
def test_e2_message_id_is_the_raw_anthropic_id(env: Env, path: str) -> None:
    raw = {r["uuid"]: r["message"]["id"] for r in _raw_rows(env.session_file(OLD["session"]))
           if r.get("type") == "assistant"}
    detail = _detail(env, OLD["session"], path)
    assistants = [m for m in detail["messages"] if m["sender"] == "assistant"]
    assert assistants
    for m in assistants:
        assert m.get(MSG_ID) == raw[m["uuid"]], m["uuid"]
    for m in detail["messages"]:
        if m["sender"] != "assistant":
            assert m.get(MSG_ID) is None, m["uuid"]


@XFAIL
def test_e2_parallel_chunks_of_one_reply_share_the_message_id(env: Env) -> None:
    c = _case("p112_parallel", 903)
    c.root.user("List two folders (fxp112parallel).")
    t1, t2 = c.tool_id(), c.tool_id()
    c.root.call(t1, "Bash", {"command": "ls a"}, msg="msg_01FXP112PARALLEL0000001")
    c.root.call(t2, "Bash", {"command": "ls b"}, msg="msg_01FXP112PARALLEL0000001")
    c.root.result(t1, "a.py\n")
    c.root.result(t2, "b.py\n")
    c.root.say("Two files.")
    detail = _route(env, _write_case(env, c))
    (holder,) = [m for m in detail["messages"] if any(b.get("id") in (t1, t2) for b in m["content"])]
    assert {b.get("id") for b in holder["content"] if b.get("type") == "tool_use"} == {t1, t2}
    assert holder.get(MSG_ID) == "msg_01FXP112PARALLEL0000001"


# ---------------------------------------------------------------------------
# E3: task_notification wiring
# ---------------------------------------------------------------------------


def _notice_text(raw: str) -> str:
    """The text main shows for a row (#76): a notice row loses its tags."""
    return _TAG_RE.sub("", raw).strip() if raw.lstrip().startswith("<task-notification>") else raw


@XFAIL
def test_e3_the_fixture_notification_is_parsed_and_updates_its_invocation(env: Env) -> None:
    raw_rows = _raw_rows(env.session_file(OLD["session"]))
    (row,) = [r for r in raw_rows if r.get("origin", {}).get("kind") == "task-notification"]
    detail = _route(env, OLD["session"])
    msg = _message(detail, row["uuid"])
    agent, tid = gen.aid(OLD_N, 10), gen.tuid(OLD_N, 10)
    assert msg[NOTE] == {
        "task_id": agent, "tool_use_id": tid, "status": "completed",
        "summary": 'Agent "Agent background" finished', "result": "Check 10 done.", "usage": NOTE_USAGE,
    }
    assert msg["notice_kind"] == "task-notification"
    assert msg["text"] == _notice_text(row["message"]["content"])
    ref = _has_ref(detail, tid)
    assert _inv(ref) == (tid, "spawn", "completed")
    assert ref["invocation"]["usage"] == NOTE_USAGE


def _notification_case(env: Env) -> tuple[dict[str, Any], dict[str, str], dict[str, str]]:
    """A session with a known agent, a ghost, and seven notification rows.

    Returns the route detail, ``{case: row uuid}``, and ``{case: raw text}``.
    """
    c = _case("p112_notifications", 904)
    c.root.user("Two background helpers (fxp112notes).")
    agent, ghost = gen.aid(c.n, 1), gen.aid(c.n, 2)
    ta, tg = c.tool_id(), c.tool_id()
    gen.spawn(c.root, "Agent", ta, agent, "Scan the logs.", "Scan logs", "background", "")
    c.current(agent, "Scan the logs.", "No errors (fxp112notesagent).", gen.meta("Scan logs", tool_use_id=ta))
    gen.spawn(c.root, "Agent", tg, ghost, "Scan the cache.", "Scan cache", "background", "")
    c.ghosts.append(ghost)
    good = gen.notification(agent, ta, "Scan logs", "No errors.", c.session)
    texts = {
        "known": good,
        "ghost": gen.notification(ghost, tg, "Scan cache", "Stopped.", c.session).replace(
            "<status>completed</status>", "<status>killed</status>"),
        "unknown_task_id": good.replace(f"<task-id>{agent}</task-id>", f"<task-id>{gen.aid(c.n, 0x99)}</task-id>"),
        "missing_close_tag": good.replace("\n</task-notification>", ""),
        "bad_usage": good.replace("<tool_uses>2</tool_uses>", "<tool_uses>two</tool_uses>"),
        "no_task_id": good.replace(f"<task-id>{agent}</task-id>\n", ""),
        "text_before_tag": "Note: " + good,
    }
    uuids = {}
    for name, text in texts.items():
        if name != "known":  # the well-formed one comes last: it is the newest for its call
            uuids[name] = c.root.user(text, origin={"kind": "task-notification"}, promptSource="system")["uuid"]
    uuids["known"] = c.root.user(good, origin={"kind": "task-notification"}, promptSource="system")["uuid"]
    c.root.say("Done.")
    detail = _route(env, _write_case(env, c))
    return detail, uuids, texts


@XFAIL
@pytest.mark.parametrize(
    "name",
    ["known", "ghost", "unknown_task_id", "missing_close_tag", "bad_usage", "no_task_id", "text_before_tag"],
)
def test_e3_a_notification_is_parsed_only_when_well_formed_and_known(env: Env, name: str) -> None:
    detail, uuids, texts = _notification_case(env)
    assert any(_all_refs(detail)), f"no {REF}: enrichment did not run"
    msg = _message(detail, uuids[name])
    assert msg["text"] == _notice_text(texts[name])  # the text is main's, parsed or not
    agent, ghost = gen.aid(904, 1), gen.aid(904, 2)
    ta, tg = gen.tuid(904, 1), gen.tuid(904, 2)
    if name == "known":
        assert msg.get(NOTE) == {"task_id": agent, "tool_use_id": ta, "status": "completed",
                                 "summary": 'Agent "Scan logs" finished', "result": "No errors.", "usage": NOTE_USAGE}
    elif name == "ghost":
        assert msg.get(NOTE) == {"task_id": ghost, "tool_use_id": tg, "status": "killed",
                                 "summary": 'Agent "Scan cache" finished', "result": "Stopped.", "usage": NOTE_USAGE}
    else:
        assert msg.get(NOTE) is None


@XFAIL
def test_e3_notifications_update_the_agent_and_the_ghost_invocations(env: Env) -> None:
    detail, _, _ = _notification_case(env)
    agent, ghost = gen.aid(904, 1), gen.aid(904, 2)
    ta, tg = gen.tuid(904, 1), gen.tuid(904, 2)
    a, g = _has_ref(detail, ta), _has_ref(detail, tg)
    assert (a["agent_id"], _inv(a), a["invocation"]["usage"]) == (agent, (ta, "spawn", "completed"), NOTE_USAGE)
    assert (g["agent_id"], g.get("transcript_state")) == (ghost, "missing")
    assert _inv(g) == (tg, "spawn", "killed")


@XFAIL
def test_b4_notifications_are_assigned_by_explicit_correlators_only(env: Env) -> None:
    """B4: a resumed agent; a notification with only the shared task id overwrites nothing."""
    c = _case("p112_resumed", 905)
    c.root.user("Draft, then extend (fxp112resumed).")
    agent, ta, ts = gen.aid(c.n, 1), c.tool_id(), c.tool_id()
    gen.spawn(c.root, "Agent", ta, agent, "Draft the plan.", "Draft plan", "background", "")
    c.current(agent, "Draft the plan.", "Drafted (fxp112resumedagent).", gen.meta("Draft plan", tool_use_id=ta))
    c.root.call(ts, "SendMessage", {"to": agent, "message": "Add a timeline.", "summary": "Add a timeline"})
    c.root.result(ts, [{"type": "text", "text": "Message sent."}], {"success": True, "message": "Message sent."})
    base = gen.notification(agent, ta, "Draft plan", "Done.", c.session)
    first = c.root.user(base, origin={"kind": "task-notification"}, promptSource="system")["uuid"]
    bare = base.replace(f"<tool-use-id>{ta}</tool-use-id>\n", "").replace(
        "<status>completed</status>", "<status>killed</status>")
    bare_uuid = c.root.user(bare, origin={"kind": "task-notification"}, promptSource="system")["uuid"]
    resumed = base.replace(ta, ts).replace("<status>completed</status>", "<status>failed</status>")
    c.root.user(resumed, origin={"kind": "task-notification"}, promptSource="system")
    c.root.say("Done.")
    detail = _route(env, _write_case(env, c))

    assert _inv(_has_ref(detail, ta)) == (ta, "spawn", "completed")
    assert _inv(_has_ref(detail, ts)) == (ts, "message", "failed")
    assert _message(detail, first)[NOTE]["status"] == "completed"
    assert _message(detail, bare_uuid)[NOTE] == {
        "task_id": agent, "tool_use_id": None, "status": "killed",
        "summary": 'Agent "Draft plan" finished', "result": "Done.", "usage": NOTE_USAGE,
    }


# ---------------------------------------------------------------------------
# CX5: Codex spawn_agent blocks
# ---------------------------------------------------------------------------


@XFAIL
@pytest.mark.parametrize("path", ["route", "store"])
def test_cx5_spawn_agent_blocks_link_their_child_thread(codex_env: Env, path: str) -> None:
    detail = _detail(codex_env, gen.CX_ROOT, path)
    want = {
        "item-a0-spawn1": (gen.CX_CHILD, "completed"),
        "item-a0-spawn2": (gen.CX_FORK_AND_SPAWN, "launched"),  # stored "running"
        "item-a0-spawn3": (gen.CX_OLD_FORMAT, "completed"),
    }
    for item, (child, outcome) in want.items():
        ref = _has_ref(detail, item)
        assert (ref["conversation_uuid"], ref["agent_id"], ref["run_id"]) == (child, None, None), item
        assert _inv(ref) == (item, "spawn", outcome), item
    outcomes = {(r.get("invocation") or {}).get("outcome") for _, r in _all_refs(detail)}
    assert "running" not in outcomes


@XFAIL
def test_cx5_a_child_thread_links_its_own_spawn(codex_env: Env) -> None:
    """The grandchild's caller is the child (CX2): the child's detail links it."""
    ref = _has_ref(_route(codex_env, gen.CX_CHILD), "item-a1-spawn1")
    assert ref["conversation_uuid"] == gen.CX_GRANDCHILD
    assert _inv(ref) == ("item-a1-spawn1", "spawn", "completed")


# ---------------------------------------------------------------------------
# Cowork: Agent and Task calls
# ---------------------------------------------------------------------------


@XFAIL
@pytest.mark.parametrize(
    ("case", "calls"),
    [
        ("cw_inline_subagents", {
            "toolu_01FXCW000001000001": ("toolu_01FXCW000001000001", "Three topics (fxcwagent)."),
            "toolu_01FXCW000001000002": ("toolu_01FXCW000001000002", "All dated (fxcwtask)."),
        }),
        ("cw_inner_transcripts", {
            "toolu_01FXCW000002000001": (gen.aid(0xC02, 1), "Five links (fxcwinneragent)."),
        }),
    ],
)
def test_cowork_agent_and_task_calls_are_enriched(env: Env, case: str, calls: dict[str, tuple[str, str]]) -> None:
    """The agent id is the Cowork graph's node id (P1-30): the call id inline, the inner agent id otherwise."""
    detail = _route(env, CW_CASES[case]["session"])
    assert detail["source"] == "CLAUDE_COWORK"
    for call, (agent, result) in calls.items():
        ref = _has_ref(detail, call)
        assert ref["agent_id"] == agent, call
        assert _inv(ref) == (call, "spawn", "completed")
        assert ref.get("result") == result


# ---------------------------------------------------------------------------
# C3: the enriched detail follows the evidence revision
# ---------------------------------------------------------------------------


@XFAIL
def test_c3_a_meta_only_change_updates_the_enriched_detail(env: Env) -> None:
    """The session file does not change, so the dict cache hits; the ref must still move."""
    case = CASES["dangling_tool_use_id"]
    agent, call = gen.aid(18, 1), gen.tuid(18, 1)
    meta = env.claude / "projects" / gen.PROJECT / case["session"] / "subagents" / f"agent-{agent}.meta.json"
    before = _has_ref(_route(env, case["session"]), call)
    assert before["agent_id"] is None
    stat = os.stat(fs_path(env.session_file(case["session"])))

    data = fs_path(meta).read_bytes()
    assert gen.tuid(18, 999).encode() in data
    fs_path(meta).write_bytes(data.replace(gen.tuid(18, 999).encode(), call.encode()))
    _touch_later(meta)

    assert os.stat(fs_path(env.session_file(case["session"]))).st_mtime_ns == stat.st_mtime_ns
    after = _has_ref(_route(env, case["session"]), call)
    assert after["agent_id"] == agent


@XFAIL
def test_c3_a_new_agent_file_updates_a_ghost_ref(env: Env) -> None:
    case = CASES["ghost"]
    ghost, call = gen.aid(12, 1), gen.tuid(12, 1)
    assert _has_ref(_route(env, case["session"]), call).get("transcript_state") == "missing"

    sub = env.claude / "projects" / gen.PROJECT / case["session"] / "subagents"
    fs_path(sub).mkdir(parents=True, exist_ok=True)
    t = gen.agent_file(f"p112/{ghost}", case["session"], ghost, "Quick check 1.", "Check 1 passed.", gen.T0)
    fs_path(sub / f"agent-{ghost}.jsonl").write_bytes(t.bytes())
    fs_path(sub / f"agent-{ghost}.meta.json").write_bytes(gen.meta_bytes(gen.meta("Quick check 1", tool_use_id=call)))

    after = _has_ref(_route(env, case["session"]), call)
    assert after["agent_id"] == ghost
    assert after.get("transcript_state") != "missing"


@XFAIL
def test_c3_a_warm_enriched_detail_opens_no_agent_file(env: Env) -> None:
    """Keyed on the evidence revision: with nothing changed, the second read reuses the enrichment."""
    case = CASES["is_fork_agent"]
    first = _route(env, case["session"])
    assert any(_all_refs(first)), f"no {REF}: enrichment did not run"
    root = Path(os.path.realpath(env.claude))
    with open_spy() as seen:
        second = _route(env, case["session"])
    agent_files = [p for p in seen if root in p.parents and "subagents" in p.parts]
    assert agent_files == []
    assert second == first


# ---------------------------------------------------------------------------
# C7: enrichment changes nothing that other readers share
# ---------------------------------------------------------------------------


def _shared(env: Env, uuid: str) -> dict[str, Any]:
    """The objects that other readers share: the parsed conversation and the dict cache entries."""
    from backend import store as store_mod
    from backend.claude_code_reader import _load_conversation_cached

    with store_mod._DETAIL_DICT_CACHE_LOCK:
        dicts = {k: v for k, v in store_mod._DETAIL_DICT_CACHE.items() if k[0] == uuid}
    return {"parsed": _load_conversation_cached(env.session_file(uuid)), "dicts": dicts}


@XFAIL
def test_c7_the_shared_cached_objects_never_get_enrichment(env: Env) -> None:
    uuid = OLD["session"]
    first = _route(env, uuid)
    assert any(_all_refs(first)), f"no {REF}: enrichment did not run"
    shared = _shared(env, uuid)
    assert shared["dicts"], "the route did not fill the dict cache"
    snapshot = copy.deepcopy(shared)

    assert _route(env, uuid) == first
    _store_detail(uuid)
    after = _shared(env, uuid)
    assert after["parsed"] is shared["parsed"]
    assert after == snapshot
    assert not _contains_key(after, {REF, NOTE})


@XFAIL
def test_c7_search_export_and_mcp_are_unchanged_by_an_enriched_detail(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mcp_server import server

    monkeypatch.setattr(server, "_store", None)
    monkeypatch.setattr(server, "_settings", None)
    monkeypatch.setattr(server, "_sync_archive", lambda: None)
    uuid = OLD["session"]

    def outputs() -> tuple[Any, ...]:
        search = env.client.get("/api/search", params={"q": "fxshapesroot"})
        export = env.client.get(f"/api/conversations/{uuid}/export/markdown")
        assert (search.status_code, export.status_code) == (200, 200)
        get = getattr(server.get_messages, "fn", server.get_messages)
        outline = getattr(server.get_session_outline, "fn", server.get_session_outline)
        mcp = get(conversation_id=uuid, include_tool_calls=True, include_tool_results=True)
        return search.content, export.content, json.dumps(mcp, sort_keys=True, default=str), \
            json.dumps(outline(conversation_id=uuid), sort_keys=True, default=str)

    before = outputs()
    detail = _route(env, uuid)
    assert any(_all_refs(detail)), f"no {REF}: enrichment did not run"
    _store_detail(uuid)
    assert outputs() == before
