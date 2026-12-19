"""G4a (#170): the 5 MCP tools work for Antigravity, and the MCPB bundle copies it.

Follows ``mcp_server/tests/test_codex_mcp.py``. The G4 brief: the server
instructions and the ``source`` docs name Antigravity ("Claude, Codex, and
Antigravity"); the 5 tools work for Antigravity rows; the MCP output carries
``source_interface``; MCP shows a home as ``~/.gemini/...``, never as an
absolute path (A15); every module that the MCP path imports inside a
function is in the bundle (``DYNAMIC_IMPORT_MODULES``).

Every test builds synthetic homes with ``backend.tests.antigravity_fake``
under a temp ``~/.gemini``; nothing reads a real ``~/.gemini``. MCP copies
the homes itself (``run_archive_syncs``, plan A10), as for Codex.

Every test is a strict xfail with the reason "170 G4a coder". Before G4a
they fail because the MCP tools refuse the source "ANTIGRAVITY"
(``ValueError`` that lists the valid sources), the server text does not
name Antigravity, or the bundle lacks ``backend/sources/antigravity.py``.
"""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest

from backend.tests import antigravity_fake as af
from backend.tests._platform_home import patch_home

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build-mcpb.py"
SOURCE = "ANTIGRAVITY"
VISIBLE = sorted({*af.ALL_CLI, *af.ALL_DESKTOP})
#: Conversations whose message text holds a ``file://`` link into the home (the
#: fake's tool results). Their text is the user's data; the home fields are not.
TEXT_WITH_HOME = {af.LONG, af.PARENT, af.DESKTOP_PARENT}


def _tool(name: str, **kwargs: Any) -> Any:
    from mcp_server import server

    fn = getattr(server, name)
    return getattr(fn, "fn", fn)(**kwargs)


@dataclass
class McpAg:
    home: pathlib.Path
    cli: pathlib.Path
    desktop: pathlib.Path
    data_dir: pathlib.Path

    def archive(self, home: pathlib.Path) -> pathlib.Path:
        from backend.archive_sync import home_key

        return self.data_dir / "antigravity" / home_key(home)

    def absolute_forms(self) -> list[str]:
        out: set[str] = set()
        for h in (self.cli, self.desktop):
            out |= {str(h), os.path.realpath(h), h.as_posix()}
        return sorted(out)


@pytest.fixture
def am(isolated_data_dir: pathlib.Path, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[McpAg]:
    from backend import config
    from mcp_server import server

    home = patch_home(monkeypatch, tmp_path / "home")
    home.mkdir()
    cli = af.build_antigravity_home(home / ".gemini", "cli")
    desktop = af.build_antigravity_home(home / ".gemini", "desktop")
    systmp = tmp_path / "systmp"
    systmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(systmp))
    monkeypatch.setenv("CLAUDE_EXPLORER_ANTIGRAVITY_HOMES", os.pathsep.join(str(h) for h in (cli, desktop)))
    config.get_settings.cache_clear()
    server.reset_archive_sync_for_tests()
    try:
        yield McpAg(home=home, cli=cli, desktop=desktop, data_dir=isolated_data_dir)
    finally:
        server.reset_archive_sync_for_tests()
        config.get_settings.cache_clear()


def _by_uuid(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {s["uuid"]: s for s in result["sessions"]}


# ---------------------------------------------------------------------------
# Server text. Before G4a: the text names only Claude and Codex.
# ---------------------------------------------------------------------------


def test_the_server_instructions_name_claude_codex_and_antigravity() -> None:
    from mcp_server.server import mcp

    instructions = getattr(mcp, "instructions", None) or getattr(mcp, "_instructions", None) or ""
    assert "Claude, Codex, and Antigravity" in instructions


@pytest.mark.parametrize("tool", ["list_sessions", "list_projects"])
def test_the_source_docs_name_antigravity(tool: str) -> None:
    from mcp_server import server

    fn = getattr(server, tool)
    assert '"ANTIGRAVITY"' in (getattr(fn, "fn", fn).__doc__ or "")


def test_the_spec_names_antigravity() -> None:
    spec = (REPO_ROOT / "mcp_server" / "SPEC.md").read_text("utf-8")
    assert "ANTIGRAVITY" in spec
    assert "source_interface" in spec


# ---------------------------------------------------------------------------
# The 5 tools. Before G4a: ValueError (unknown source), or no Antigravity rows.
# ---------------------------------------------------------------------------


def test_an_mcp_only_list_copies_antigravity_and_shows_its_conversations(am: McpAg) -> None:
    assert not (am.data_dir / "antigravity").exists()

    result = _tool("list_sessions", source=SOURCE, limit=100)

    assert sorted(_by_uuid(result)) == VISIBLE
    assert (am.archive(am.cli) / "conversations" / f"{af.PLAIN}.json").is_file()
    assert (am.archive(am.desktop) / "conversations" / f"{af.CANCELED}.json").is_file()
    assert "sync_pending" not in result


def test_the_source_filter_is_case_insensitive(am: McpAg) -> None:
    assert sorted(_by_uuid(_tool("list_sessions", source="antigravity", limit=100))) == VISIBLE


def test_list_sessions_entries_carry_the_name_the_home_and_the_interface(am: McpAg) -> None:
    sessions = _by_uuid(_tool("list_sessions", source=SOURCE, limit=100))

    cli = sessions[af.PLAIN]
    assert cli["source"] == SOURCE
    assert cli["name"] == "Answer with one word: lantern"
    assert cli["source_name"] is None
    assert cli["source_home"] == "~/.gemini/antigravity-cli"
    assert cli["source_interface"] == "CLI"
    desk = sessions[af.NO_WORKSPACE]
    assert desk["name"] == desk["source_name"] == "Empty Orchard Folder"
    assert desk["source_home"] == "~/.gemini/antigravity"
    assert desk["source_interface"] == "desktop"


def test_list_sessions_shows_the_summary_only_notice(am: McpAg) -> None:
    sessions = _by_uuid(_tool("list_sessions", source=SOURCE, limit=100))
    assert "The step log of this conversation is not on disk." in sessions[af.SUMMARY_ONLY]["notices"]


def test_list_sessions_search_finds_an_antigravity_message(am: McpAg) -> None:
    sessions = _by_uuid(_tool("list_sessions", query="lantern", limit=100))

    hit = sessions[af.PLAIN]
    assert hit["source"] == SOURCE
    assert hit["source_interface"] == "CLI"
    assert hit["match_count"] >= 1


def test_list_projects_lists_the_antigravity_projects(am: McpAg) -> None:
    projects = [p["project"] for p in _tool("list_projects", source=SOURCE)]
    # The CLI workspace and the desktop one (a workspace or an @[<path>] mention).
    assert any(p.endswith("garden") for p in projects), projects
    assert any(p.endswith("orchard") for p in projects), projects


def test_get_session_outline_of_an_antigravity_conversation(am: McpAg) -> None:
    out = _tool("get_session_outline", conversation_id=af.TOOLS)

    assert out["source"] == SOURCE
    assert out["source_home"] == "~/.gemini/antigravity-cli"
    assert out["source_interface"] == "CLI"
    assert out["message_count"] == len(out["messages"]) > 0
    assert out["messages"][0]["sender"] == "human"


def test_get_messages_of_an_antigravity_conversation(am: McpAg) -> None:
    msgs = _tool("get_messages", conversation_id=af.TOOLS, include_tool_results=True)

    text = json.dumps(msgs)
    assert "Make a file seeds.txt" in text
    assert "It has **2** words." in text
    assert "wc -w seeds.txt" in text


def test_export_session_of_an_antigravity_conversation(am: McpAg) -> None:
    from backend.model_names import reply_label

    md = _tool("export_session", conversation_id=af.TOOLS)

    assert "It has **2** words." in md
    assert f"**{reply_label('Antigravity', af.MODEL)}:**" in md


def test_no_mcp_output_holds_an_absolute_home(am: McpAg) -> None:
    outputs: list[Any] = [
        _tool("list_sessions", source=SOURCE, limit=100),
        _tool("list_sessions", query="lantern", limit=100),
        _tool("list_projects", source=SOURCE),
    ]
    for conv in VISIBLE:
        if conv in TEXT_WITH_HOME:
            continue
        outputs.append(_tool("get_session_outline", conversation_id=conv))
        outputs.append(_tool("get_messages", conversation_id=conv, include_tool_results=True))
        outputs.append(_tool("export_session", conversation_id=conv))

    text = json.dumps(outputs, default=str)
    assert "source_home_abs" not in text
    for form in am.absolute_forms():
        assert form not in text


def test_a_busy_lock_reads_the_archive_as_it_is_and_sets_sync_pending(am: McpAg) -> None:
    import contextlib
    import sqlite3

    from backend.archive_sync import LOCK_FILE_NAME, ArchiveLock
    from mcp_server import server

    _tool("list_sessions", source=SOURCE, limit=100)
    with contextlib.closing(sqlite3.connect(am.cli / "conversation_summaries.db")) as conn, conn:
        conn.execute("UPDATE conversation_summaries SET title = ? WHERE conversation_id = ?",
                     ("Lantern word", af.PLAIN))
    lock = ArchiveLock(am.archive(am.cli) / LOCK_FILE_NAME)
    assert lock.acquire(1)
    try:
        server.reset_archive_sync_for_tests()
        busy = _tool("list_sessions", source=SOURCE, limit=100)
    finally:
        lock.release()

    assert busy["sync_pending"] is True
    assert _by_uuid(busy)[af.PLAIN]["name"] == "Answer with one word: lantern"

    server.reset_archive_sync_for_tests()
    after = _tool("list_sessions", source=SOURCE, limit=100)
    assert "sync_pending" not in after
    assert _by_uuid(after)[af.PLAIN]["name"] == "Lantern word"


# ---------------------------------------------------------------------------
# The MCPB bundle. Before G4a: the bundle has no backend/sources/antigravity.py,
# and the isolated bundle refuses the source.
# ---------------------------------------------------------------------------


def _load_build_module():
    spec = importlib.util.spec_from_file_location("build_mcpb_antigravity", BUILD_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["build_mcpb_antigravity"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def bundle(tmp_path_factory: pytest.TempPathFactory) -> pathlib.Path:
    out_dir = tmp_path_factory.mktemp("mcpb_ag") / "bundle"
    return _load_build_module().build_bundle(output_dir=out_dir, project_root=REPO_ROOT)


def test_the_bundle_holds_the_antigravity_modules_and_everything_they_import(bundle: pathlib.Path) -> None:
    from mcp_server.tests.test_subagent_compat import _not_in_bundle

    server = bundle / "server"
    assert (server / "backend" / "sources" / "antigravity.py").is_file()
    for path in sorted((REPO_ROOT / "backend" / "antigravity").glob("*.py")):
        assert (server / "backend" / "antigravity" / path.name).is_file(), path.name
    missing = {m: at for m, at in _not_in_bundle(server).items() if "antigravity" in m}
    assert missing == {}, "add each to DYNAMIC_IMPORT_MODULES in scripts/build-mcpb.py"


_SMOKE = """
import json, os, sys
repo = os.path.realpath(sys.argv[1])
server_dir = os.path.realpath(sys.argv[2])
sys.path[:] = [p for p in sys.path if os.path.realpath(p or os.getcwd()) != repo]
sys.path.insert(0, server_dir)

import mcp_server.server as server

def call(name, **kw):
    fn = getattr(server, name)
    return getattr(fn, "fn", fn)(**kw)

result = call("list_sessions", source="ANTIGRAVITY", limit=100)
outline = call("get_session_outline", conversation_id=sys.argv[3])
outside = sorted(
    name for name, mod in list(sys.modules.items())
    if name.split(".")[0] in ("backend", "mcp_server", "fetcher", "cli")
    and getattr(mod, "__file__", None)
    and not os.path.realpath(mod.__file__).startswith(server_dir + os.sep)
)
web = sorted({"fastapi", "weasyprint", "mitmproxy", "watchdog"} & set(sys.modules))
print(json.dumps({"uuids": sorted(s["uuid"] for s in result["sessions"]),
                  "interface": outline.get("source_interface"), "outside": outside, "web": web}))
"""


def test_the_bundle_copies_and_lists_antigravity_in_isolation(bundle: pathlib.Path, tmp_path: pathlib.Path) -> None:
    home = tmp_path / "home"
    data_dir = home / ".claude-explorer" / "conversations"
    data_dir.mkdir(parents=True)
    cli = af.build_antigravity_home(home / ".gemini", "cli")
    desktop = af.build_antigravity_home(home / ".gemini", "desktop")
    env = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "CLAUDE_EXPLORER_DATA_DIR": str(data_dir),
        "CLAUDE_DIR": str(tmp_path / "claude"),
        "CLAUDE_DESKTOP_APP_DIR": str(tmp_path / "desktop_app"),
        "CODEX_HOME": str(tmp_path / "codex"),
        "CLAUDE_EXPLORER_ANTIGRAVITY_HOMES": os.pathsep.join((str(cli), str(desktop))),
        "CLAUDE_EXPLORER_SKIP_DATA_DIR_MIGRATION": "1",
        "TMPDIR": str(tmp_path),
    }
    env.pop("PYTHONPATH", None)

    result = subprocess.run(
        [sys.executable, "-c", _SMOKE, str(REPO_ROOT), str(bundle / "server"), af.PLAIN],
        check=False, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=180,
    )

    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout.strip().splitlines()[-1])
    assert out["outside"] == [], "these modules came from outside the bundle"
    assert out["web"] == []
    assert out["uuids"] == VISIBLE
    assert out["interface"] == "CLI"
    assert list((data_dir / "antigravity").glob(f"*/conversations/{af.PLAIN}.json"))
