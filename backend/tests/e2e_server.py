"""The backend for the Playwright specs, shut off from the user's real data (issue #46, P1-22).

    uv run python -m backend.tests.e2e_server --port 18765               # fixture roots from the environment
    uv run python -m backend.tests.e2e_server --port 17173 --subagents   # generated subagent sessions

``frontend/playwright.config.ts`` starts both. Two layers keep the run off
``~/.claude``, ``~/.codex``, ``~/.gemini`` (Antigravity), ``~/.claude-explorer``, and
Claude Desktop's folder:

1. The home folder is an empty one under ``frontend/node_modules/.cache``, so no
   real ``config.json``, bookmarks, credentials, or machine list applies.
2. An audit hook refuses every ``open``, folder listing, and SQLite connection in
   the real folders, and records it. ``os.stat`` raises no audit event, so a
   check that a file exists is not refused; it reads no content.

``GET /api/e2e/roots`` reports the roots in use, and what the hook refused. The
specs check it (``subagents-synthetic-data.spec.ts``, ``subagents-real.helpers.ts``).
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import platformdirs

REPO = Path(__file__).resolve().parents[2]
CACHE = REPO / "frontend" / "node_modules" / ".cache" / "claude-explorer-e2e"

blocked: list[str] = []


def _real_homes() -> list[str]:
    homes = [os.path.expanduser("~")]
    if sys.platform != "win32":
        import pwd

        homes.append(pwd.getpwuid(os.getuid()).pw_dir)
    return homes


def _forbidden_roots() -> list[str]:
    names = (".claude", ".claude.json", ".codex", ".gemini", ".claude-explorer", ".claude-exporter")
    roots = [os.path.join(h, n) for h in _real_homes() for n in names]
    roots.append(str(platformdirs.user_data_path("Claude")))
    roots += [os.path.realpath(r) for r in roots]
    # A checkout can be inside one of them (a worktree in ~/.claude/worktrees).
    return sorted({r for r in map(_norm, roots) if not f"{_norm(REPO)}{os.sep}".startswith(r + os.sep)})


def _norm(path: Any) -> str:
    return os.path.normcase(os.path.abspath(os.fsdecode(path))).casefold()


def install_guard(roots: list[str]) -> None:
    prefixes = tuple(r + os.sep for r in roots)

    def hook(event: str, args: tuple[Any, ...]) -> None:
        if event not in ("open", "os.listdir", "os.scandir", "sqlite3.connect") or not args:
            return
        target = args[0]
        if not isinstance(target, (str, bytes, os.PathLike)):
            return  # an open file descriptor, or the current folder
        text = os.fsdecode(target).removeprefix("file:").removeprefix("\\\\?\\")
        path = _norm(text)
        if path in roots or path.startswith(prefixes):
            blocked.append(path)
            raise PermissionError(f"e2e guard: the specs do not read real user data: {path}")

    sys.addaudithook(hook)


def use_empty_home(home: Path) -> None:
    home.mkdir(parents=True)
    for var in ("HOME", "USERPROFILE"):
        os.environ[var] = str(home)
    for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        os.environ.pop(var, None)


def use_subagent_files(sandbox: Path) -> None:
    from backend.tests.fixtures import subagents_e2e

    subagents_e2e.write(sandbox)
    os.environ.update(
        CLAUDE_EXPLORER_DATA_DIR=str(sandbox / "data" / "conversations"),
        CLAUDE_DIR=str(sandbox / "claude"),
        CLAUDE_DESKTOP_APP_DIR=str(sandbox / "desktop-app"),
        CODEX_HOME=str(sandbox / "codex"),
        # An empty Antigravity home: the copy runs and finds nothing, and it never
        # reads the developer's real ~/.gemini (#170).
        CLAUDE_EXPLORER_ANTIGRAVITY_HOMES=str(sandbox / "antigravity"),
        # No "install the watcher" banner, so the page looks the same on every machine.
        CLAUDE_EXPLORER_WATCHER_INSTALLED="1",
    )
    (sandbox / "data" / "conversations").mkdir(parents=True)
    (sandbox / "antigravity" / "brain").mkdir(parents=True)  # a home exists, with no conversation
    # The app reads Codex threads from its archive, so copy them there, as a fetch does.
    from backend.deps import get_store
    from backend.write_gate import run_archive_syncs

    reports = run_archive_syncs(get_store(), "cli", 60)
    failed = [r.skipped_reason for r in reports if r.skipped_reason]
    if failed:
        sys.exit(f"e2e server: the archive copy did not run: {failed}")


def add_roots_route(app: Any, forbidden: list[str]) -> None:
    from fastapi.routing import APIRoute

    from backend.cc_jsonl_io import DEFAULT_CLAUDE_DIR
    from backend.config import canonical_home_dir, get_settings
    from backend.write_gate import write_targets
    from fetcher.paths import DEFAULT_CONFIG_DIR

    def roots() -> dict[str, Any]:
        s = get_settings()
        probe = os.path.join(forbidden[0], "e2e-guard-probe")  # no such file
        try:
            open(probe).close()
        except OSError:
            pass
        return {
            "roots": {
                "home": str(Path.home()),
                "app": str(canonical_home_dir()),
                "fetcher": str(DEFAULT_CONFIG_DIR),
                "default_claude": str(DEFAULT_CLAUDE_DIR),
                "data": str(s.data_dir),
                "claude": str(s.claude_dir),
                "desktop_app": str(s.claude_desktop_app_dir),
                "codex": str(s.codex_home),
                **{f"write_{i}": str(p) for i, p in enumerate(write_targets(s))},
                **({"shared": str(s.shared_archive_dir)} if s.shared_archive_dir else {}),
            },
            "repo": str(REPO),
            "guard_works": probe in blocked,
            "blocked": [p for p in blocked if p != probe],
        }

    # First in the list: the app may end with a catch-all route for the web page.
    app.router.routes.insert(0, APIRoute("/api/e2e/roots", roots))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--subagents", action="store_true")
    args = parser.parse_args()

    forbidden = _forbidden_roots()
    install_guard(forbidden)
    sandbox = CACHE / str(args.port)
    shutil.rmtree(sandbox, ignore_errors=True)
    use_empty_home(sandbox / "home")
    if args.subagents:
        use_subagent_files(sandbox)

    import uvicorn

    from backend.main import app

    add_roots_route(app, forbidden)
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
