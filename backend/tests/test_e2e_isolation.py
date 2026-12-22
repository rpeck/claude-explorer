"""The e2e servers point every source folder at test data, never at the developer's own.

``fetcher/tests/test_isolation.py`` lists the folder variables that every test
must isolate (``_FOLDER_VARS``). The Playwright fixture server and the subagent
e2e server set their environment themselves, so each must set every one of
those variables too. On 2026-12-22 neither set the Antigravity homes: CI failed
at start-up, and on a developer's machine the servers would have read the real
``~/.gemini`` (#170). A new source adds its variable to ``_FOLDER_VARS``, and
this test then fails until both servers set it.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SERVERS = {
    "the Playwright fixture server": ROOT / "frontend" / "playwright.config.ts",
    "the subagent e2e server": ROOT / "backend" / "tests" / "e2e_server.py",
}


def folder_vars() -> tuple[str, ...]:
    """The string items of ``_FOLDER_VARS``, read from the source without running it."""
    tree = ast.parse((ROOT / "fetcher" / "tests" / "test_isolation.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "_FOLDER_VARS" for t in node.targets):
            assert isinstance(node.value, ast.Tuple), "_FOLDER_VARS is no longer a tuple"
            return tuple(e.value for e in node.value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str))
    raise AssertionError("fetcher/tests/test_isolation.py has no _FOLDER_VARS")


def test_the_folder_variable_list_is_found() -> None:
    names = folder_vars()
    assert "CODEX_HOME" in names and "CLAUDE_EXPLORER_ANTIGRAVITY_HOMES" in names, names


@pytest.mark.parametrize("server", sorted(SERVERS), ids=["playwright", "subagents"])
def test_each_e2e_server_sets_every_folder_variable(server: str) -> None:
    text = SERVERS[server].read_text(encoding="utf-8")
    missing = [name for name in folder_vars() if name not in text]
    assert not missing, f"{server} does not set {missing}, so it would read the developer's own folders"
