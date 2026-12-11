"""P1-24: the Claude Desktop bundle, and the MCP cache file that two versions share (issue #46).

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-24, §9 H3;
the old test cases K1 and K3 (``ff1a9422:PLANS/2026.10.24-subagent-viewer-test-cases.md``).

* **The guard:** every project module that a bundled module imports, also
  inside a function, is in the bundle or in ``NOT_BUNDLED`` with a reason.
* **The smoke test:** the unpacked bundle answers the 5 tools with the
  internal-runs toggle off and on, with no traceback and no web server module,
  and keeps the images of the sessions that it reads.
* **K1:** the outline caches of v1.2.0 (``cache.db``) and of this version, in one app home.

K3's closure canary is ``test_mcpb_closure.py``. Its comparison of the 5 tools
with ``9e6d9a55`` is a one-time check: it needs another commit. The tools with
the toggle off and on are in ``test_46_mcp_internal.py``.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from backend.long_paths import fs_path
from backend.tests.test_subagent_compat import V120_OUTLINE
from mcp_server.tests import test_46_mcp_internal as _internal
from mcp_server.tests import test_mcpb_smoke as _smoke
from mcp_server.tests.test_46_mcp_internal import (
    CASES,
    CC_COMPACT,
    GHOST,
    MIXED,
    Corpus,
    outline,
    sg,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGES = {"mcp_server", "backend", "cli", "fetcher"}

bundle = _smoke.bundle
corpus = _internal.corpus

# ---------------------------------------------------------------------------
# The guard
# ---------------------------------------------------------------------------

#: Project modules that bundled code imports inside a function that no MCP tool calls.
NOT_BUNDLED = {
    "backend.cc_steps": "store.steps_page serves only the web route /steps",
}


def _exists(root: Path, module: str) -> bool:
    path = root.joinpath(*module.split("."))
    return path.with_suffix(".py").is_file() or (path / "__init__.py").is_file()


def _not_in_bundle(server: Path) -> dict[str, list[str]]:
    """``{module: [importer:line]}`` of each project module that the bundle imports but lacks."""
    missing: dict[str, list[str]] = {}
    for path in sorted(server.rglob("*.py")):
        rel = path.relative_to(server)
        package = ".".join(rel.parent.parts)
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = importlib.util.resolve_name("." * node.level + (node.module or ""), package)
                # ``from package import name``: the name can be a module too.
                names = [base, *(f"{base}.{a.name}" for a in node.names)]
            else:
                continue
            for name in names:
                if name.split(".")[0] in PACKAGES and _exists(REPO_ROOT, name) and not _exists(server, name):
                    missing.setdefault(name, []).append(f"{rel.as_posix()}:{node.lineno}")
    return missing


def test_the_bundle_holds_every_module_that_it_imports(bundle: Path) -> None:
    missing = {m: at for m, at in _not_in_bundle(bundle / "server").items() if m not in NOT_BUNDLED}
    assert missing == {}, (
        "the bundle imports these modules but does not hold them. Add each to DYNAMIC_IMPORT_MODULES "
        "in scripts/build-mcpb.py, or to NOT_BUNDLED with the reason why no MCP tool reaches it"
    )


def test_the_guard_finds_a_lazy_import_that_the_bundle_lacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    build = _smoke._load_build_module()
    monkeypatch.setattr(build, "DYNAMIC_IMPORT_MODULES", ())
    out = build.build_bundle(output_dir=tmp_path / "bundle", project_root=REPO_ROOT)

    # An absolute import, a relative one, and one in a package below ``backend``.
    assert {"backend.search_index", "backend.cc_image_cache", "backend.cowork_reader"} <= set(_not_in_bundle(out / "server"))


# ---------------------------------------------------------------------------
# The smoke test
# ---------------------------------------------------------------------------

_CALL = """
import json, os, sys
repo, server_dir, session, run, cowork = os.path.realpath(sys.argv[1]), os.path.realpath(sys.argv[2]), *sys.argv[3:6]
sys.path[:] = [p for p in sys.path if os.path.realpath(p or os.getcwd()) != repo]
sys.path.insert(0, server_dir)
import mcp_server.server as server

def call(name, **kw):
    fn = getattr(server, name)
    try:
        return getattr(fn, "fn", fn)(**kw)
    except ValueError as e:
        return f"error: {e}"

out = {
    "sources": sorted({s["source"] for s in call("list_sessions", limit=500)["sessions"]}),
    "hits": [[s["uuid"], s["agent_id"]] for s in call("list_sessions", query="fxcompact11")["sessions"]],
    "projects": len(call("list_projects")),
    "outline": call("get_session_outline", conversation_id=session),
    "cowork_outline": call("get_session_outline", conversation_id=cowork),
    "messages": call("get_messages", conversation_id=session),
    "export": call("export_session", conversation_id=session),
    "run_outline": call("get_session_outline", conversation_id=session, agent_id=run),
    "run_messages": call("get_messages", conversation_id=session, agent_id=run),
    "run_export": call("export_session", conversation_id=session, agent_id=run),
    "web": sorted({"fastapi", "weasyprint", "mitmproxy", "watchdog"} & set(sys.modules)),
    "outside": sorted(
        n for n, m in sys.modules.items()
        if n.split(".")[0] in ("backend", "mcp_server", "fetcher", "cli") and getattr(m, "__file__", None)
        and not os.path.realpath(m.__file__).startswith(server_dir + os.sep)
    ),
}
print(json.dumps(out, default=str))
"""


def _add_image_row(claude: Path, session: str) -> None:
    """A user row of ``session`` that names two images: one on disk, one that Claude Code removed."""
    live = claude / "image-cache" / "sess" / "1.png"
    live.parent.mkdir(parents=True)
    live.write_bytes(b"png bytes")
    path = fs_path(claude / "projects" / sg.PROJECT / f"{session}.jsonl")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    last = next(r for r in reversed(rows) if r["type"] in ("user", "assistant"))
    text = "".join(f"[Image: source: {live.with_name(name)}]" for name in ("gone.png", "1.png"))
    path.write_bytes(sg.jsonl([*rows, {
        **last, "type": "user", "uuid": "46000000-0000-4000-8000-0000000ima9e", "parentUuid": last["uuid"],
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
    }]))


@pytest.mark.parametrize("on", [False, True], ids=["toggle-off", "toggle-on"])
def test_the_bundle_answers_the_five_tools(bundle: Path, tmp_path: Path, on: bool) -> None:
    home = tmp_path / "home"
    data_dir = home / ".claude-explorer" / "conversations"
    data_dir.mkdir(parents=True)
    (data_dir.parent / "preferences.json").write_text(json.dumps({"version": 1, "data": {"includeInternalRuns": on}}))
    for source, dest in (
        (sg.CHECKED_IN["claude"] / "projects", tmp_path / "claude" / "projects"),
        (sg.CHECKED_IN["codex"] / "sessions", tmp_path / "codex" / "sessions"),
        (sg.CHECKED_IN["cowork"], tmp_path / "app" / "local-agent-mode-sessions"),
    ):
        shutil.copytree(fs_path(source), fs_path(dest))
    _add_image_row(tmp_path / "claude", MIXED["session"])
    env = {
        **os.environ,
        "HOME": str(home), "USERPROFILE": str(home), "CLAUDE_EXPLORER_DATA_DIR": str(data_dir),
        "CLAUDE_DIR": str(tmp_path / "claude"), "CODEX_HOME": str(tmp_path / "codex"),
        "CLAUDE_DESKTOP_APP_DIR": str(tmp_path / "app"),
    }
    env.pop("PYTHONPATH", None)

    result = subprocess.run(
        [sys.executable, "-c", _CALL, str(REPO_ROOT), str(bundle / "server"),
         MIXED["session"], CC_COMPACT.agent_id, CASES["cowork"]["cw_inner_transcripts"]["session"]],
        check=False, cwd=tmp_path, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=180,
    )

    assert result.returncode == 0, result.stderr
    # A lazy import that the bundle lacks can be caught and logged: the read of a session did that.
    assert "Traceback" not in result.stderr and "No module named" not in result.stderr, result.stderr
    out: dict[str, Any] = json.loads(result.stdout.strip().splitlines()[-1])
    assert out["outside"] == [], "these modules came from outside the bundle"
    assert out["web"] == []
    assert out["sources"] == ["CLAUDE_CODE", "CLAUDE_COWORK", "CODEX"]
    assert out["projects"] > 0
    assert out["messages"] and out["export"].startswith("# ")
    assert out["cowork_outline"]["messages"]
    # The read keeps the session's images, also after one that is gone.
    kept = data_dir.parent / "cc-images" / MIXED["session"]
    assert [p.name.split(".")[0] for p in kept.iterdir()] == ["sess--1"]
    runs = [(r["agent_id"], r["internal_kind"]) for r in out["outline"].get("internal_runs", [])]
    readers = [out["run_outline"], out["run_messages"], out["run_export"]]
    if on:
        assert sorted(runs) == _internal.kinds_of(MIXED)
        assert out["hits"] == [[CC_COMPACT.session, CC_COMPACT.agent_id]]
        assert all(CC_COMPACT.word in json.dumps(r) for r in readers)
    else:
        assert "internal_runs" not in out["outline"]
        assert out["hits"] == []
        assert all("not found" in r for r in readers)


# ---------------------------------------------------------------------------
# K1: the outline cache
# ---------------------------------------------------------------------------


def _v120_outline(db: Path, session: str, messages: int) -> list[int]:
    """The positions that v1.2.0's ``get_session_outline`` gives for a session of ``messages`` messages.

    The statements of v1.2.0 (``mcp_server/server.py``: ``_get_db``, ``_ensure_schema``, and
    the cache miss and append paths of ``_build_outline``).
    """
    con = sqlite3.connect(str(db))
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.executescript(V120_OUTLINE)
        row = con.execute("SELECT message_count FROM session_files WHERE session_id = ?", (session,)).fetchone()
        append_from = row[0] if row else 0
        con.execute("INSERT OR REPLACE INTO session_files (session_id, file_path, file_mtime, leaf_message_uuid, "
                    "message_count, cached_at) VALUES (?, '', 1.0, 'leaf', ?, '')", (session, messages))
        for pos in range(append_from, messages):
            con.execute("INSERT OR REPLACE INTO message_summaries (message_uuid, session_id, position, sender, "
                        "summary, char_count, tool_count, timestamp) VALUES (?, ?, ?, 'human', '', 0, 0, '')",
                        (f"v120-{pos}", session, pos))
        con.commit()
        return [r[0] for r in con.execute(
            "SELECT position FROM message_summaries WHERE session_id = ? ORDER BY position", (session,))]
    finally:
        con.close()


def test_k1_a_v120_mcp_server_gives_the_whole_outline_after_this_version_cached_it(corpus: Corpus) -> None:
    session = GHOST["session"]
    cached = outline(session)["message_count"]
    assert cached > 0

    # v1.2.0 shows the tool rows that this version folds away, so it counts more messages.
    assert _v120_outline(corpus.root / "cache.db", session, cached + 2) == list(range(cached + 2))


def test_k1_this_version_gives_the_whole_outline_after_v120_cached_it(corpus: Corpus) -> None:
    session = GHOST["session"]
    db = corpus.root / "cache.db"
    _v120_outline(db, session, 9)

    whole = outline(session)
    assert [m["position"] for m in whole["messages"]] == list(range(whole["message_count"]))

    _v120_outline(db, session, whole["message_count"] + 2)
    assert outline(session) == whole
