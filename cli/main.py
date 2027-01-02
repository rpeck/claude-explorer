"""
CLI entry point for claude-explorer.

Usage:
    claude-explorer capture [OPTIONS]  Log into Claude and capture credentials
    claude-explorer fetch [OPTIONS]    Fetch conversations from Claude Desktop API
    claude-explorer serve [OPTIONS]    Start the web server

Note: Claude Code sessions are read directly from ~/.claude/projects/
      at runtime - no import step needed.

Promoted from ``fetcher/cli.py`` to top-level ``cli/main.py`` on
2026-05-21 (council A1-CLI-LAYER). The CLI orchestrates both
``backend`` and ``fetcher`` packages; keeping it under ``fetcher/``
forced a ``fetcher -> backend`` import edge that lied about the
intended layering. The console-script entry point in pyproject.toml
is ``claude-explorer = "cli.main:main"``.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import click

# Watcher install/uninstall machinery lives in cli.watcher (promoted
# alongside cli.main on 2026-05-21 per council A1-CLI-LAYER). The
# re-imports here let the install_watcher Click command body dispatch
# on sys.platform and call _install_macos / _install_linux /
# _install_windows by bare name. Test files import
# _build_launchd_plist and _LAUNCHD_LABEL directly from cli.watcher
# now (migrated in the same A1-CLI-LAYER commit).
from cli.watcher import (  # noqa: F401  (re-exported)
    _LAUNCHD_LABEL,
    _build_launchd_plist,
    _install_linux,
    _install_macos,
    _install_windows,
    _uninstall_linux,
    _uninstall_macos,
    _uninstall_windows,
)


@click.group()
@click.version_option(package_name="claude-explorer", prog_name="claude-explorer")
def main() -> None:
    """Claude Explorer - Export and browse your Claude conversations."""


@main.command()
@click.option(
    "--output-dir",
    type=click.Path(path_type=Path),
    default=None,
    help="Where to save JSON files (default: the data directory that the app reads)",
)
@click.option(
    "--files-dir",
    type=click.Path(path_type=Path),
    default=None,
    help="Where to save downloaded files (images, PDFs; default: next to the data directory)",
)
@click.option(
    "--credentials",
    type=click.Path(path_type=Path),
    default=Path.home() / ".claude-explorer" / "credentials.json",
    help="Path to credentials file",
)
@click.option("--session-key", help="Session key (overrides credentials file)")
@click.option("--org-id", help="Org ID (overrides credentials file)")
@click.option(
    "--incremental/--full-refresh",
    default=True,
    help="Skip already-saved conversations",
)
@click.option(
    "--download-files/--no-download-files",
    default=True,
    help="Download attached images/PDFs (default: yes)",
)
@click.option("--delay", type=float, default=0.3, help="Seconds between requests")
@click.option("--limit", type=int, help="Max conversations to fetch")
@click.option("--verbose", is_flag=True, help="Show detailed output")
def fetch(
    output_dir: Path | None,
    files_dir: Path | None,
    credentials: Path,
    session_key: str | None,
    org_id: str | None,
    incremental: bool,
    download_files: bool,
    delay: float,
    limit: int | None,
    verbose: bool,
) -> None:
    """Fetch all conversations from Claude Desktop.

    Requires the credentials that 'claude-explorer capture' saves.
    Run 'claude-explorer capture' first if you haven't yet.
    """
    # Layer 2 of PLANS/2026.05.18-config-corruption-safe-mode.md:
    # refuse to write when the user's config.json didn't parse — the
    # data_dir we'd write to is the wrong-default in that case, and
    # silently building a parallel archive there is the orphaning
    # failure mode this layer was created to fix. The HTTP gate
    # surfaces this as 503; the CLI surfaces it as a clean
    # ClickException with the same recovery hint, so users see
    # identical actionable copy regardless of the entry point.
    #
    # NOTE: ``install-watcher`` is EXEMPT from this gate (its writes
    # land in ~/Library/LaunchAgents / ~/.config/systemd / a launcher
    # file outside data_dir; it IS the recovery affordance). Don't
    # add the same check to install-watcher without revisiting
    # the L2 EXEMPTION decision record.
    from backend.config import get_settings
    from backend.deps import CONFIG_CORRUPT_REFUSAL_TEMPLATE

    settings = get_settings()
    if settings.config_corrupt_reason:
        raise click.ClickException(
            CONFIG_CORRUPT_REFUSAL_TEMPLATE.format(
                reason=settings.config_corrupt_reason
            )
        )

    # Plan §4.3: copy each source into the archive before the credentials
    # load, so a user without credentials still copies. Wait up to 60 s for
    # another writer's lock; when it stays busy, skip and continue.
    from backend.long_paths import real_path
    from backend.store import ConversationStore
    from backend.write_gate import (
        cloud_sync_block,
        cloud_sync_message,
        run_archive_syncs,
        sync_busy,
    )

    if sync_busy(run_archive_syncs(ConversationStore(), "cli", 60.0)):
        click.echo(
            # The text of backend.routers.fetch.ARCHIVE_BUSY_MESSAGE; that module imports FastAPI.
            "Another Claude Explorer process is copying sessions into "
            "the archive. This fetch skipped the copy; the next one does it."
        )

    # Plan D13: no fetch into a cloud-synced folder without the opt-in.
    block = cloud_sync_block(settings)
    if block is not None:
        raise click.ClickException(
            f"{cloud_sync_message(block)}\nOr add this line to "
            f"~/.claude-explorer/config.json: "
            f'"allow_writes_in_cloud_sync": {json.dumps(real_path(settings.data_dir))}'
        )

    # Write to the data directory that the app reads (CLAUDE_EXPLORER_DATA_DIR
    # or config.json can move it). A fixed ~/.claude-explorer/conversations
    # default fetched into a folder that the app never read (2026-10-23).
    from backend.config import files_dir_for
    from fetcher.bulk_fetch import ClaudeFetcher
    from fetcher.credentials import (
        CredentialsCorruptError,
        fetcher_credentials,
        load_credentials,
    )

    if output_dir is None:
        output_dir = settings.data_dir
    if files_dir is None:
        files_dir = files_dir_for(output_dir)

    # ``--session-key`` plus ``--org-id`` need no credentials file. Otherwise
    # the file gives the rest, and an override replaces its value.
    # load_credentials and fetcher_credentials are the one loader and the one
    # conversion that every ClaudeFetcher caller uses: private copies here
    # crashed every run once (issue #1), and a plain json.load passed a list
    # or a string on as credentials.
    try:
        creds = {} if (session_key and org_id) else load_credentials(credentials)
        args = fetcher_credentials(creds, session_key=session_key, org_id=org_id)
    except FileNotFoundError as exc:
        raise click.ClickException(
            f"Credentials file not found: {credentials}\n"
            "Run `claude-explorer capture` first."
        ) from exc
    except (CredentialsCorruptError, OSError) as exc:
        # OSError: the path exists but cannot be read (a folder, no permission).
        raise click.ClickException(
            f"The credentials file {credentials} cannot be used: {exc}\n"
            "Run `claude-explorer capture` to capture the credentials again."
        ) from exc

    fetcher = ClaudeFetcher(
        **args.fetcher_kwargs(),
        output_dir=output_dir,
        files_dir=files_dir,
        delay=delay,
        incremental=incremental,
        verbose=verbose,
        download_files=download_files,
    )

    # Many users are not developers: a failed fetch is a short message
    # with the next step, not a Python traceback. Each conversation is
    # saved when it arrives, so the work before the error is kept.
    from fetcher.http_retry import (
        FetchAuthError,
        FetchTerminalError,
        FetchTransientError,
    )

    try:
        fetcher.run(limit=limit)
    except FetchAuthError as exc:
        raise click.ClickException(
            "claude.ai refused the saved credentials. The session may have "
            "expired. Run `claude-explorer capture` to capture them again."
        ) from exc
    except FetchTransientError as exc:
        raise click.ClickException(
            "Could not reach claude.ai. Check the network connection, then "
            "run the command again. The conversations that arrived before "
            f"the error are saved.\nDetails: {exc}"
        ) from exc
    except FetchTerminalError as exc:
        raise click.ClickException(f"The fetch stopped: {exc}") from exc


@main.command()
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    default=Path.home() / ".claude-explorer" / "credentials.json",
    help="Where to save credentials",
)
@click.option(
    "--timeout",
    "-t",
    type=int,
    default=300,
    help="Max seconds to wait for login (default: 300)",
)
@click.option(
    "--proxy",
    is_flag=True,
    help="Use mitmproxy method (for when you can't log in but Claude Desktop is still authenticated)",
)
@click.option(
    "--port",
    default=8080,
    help="Proxy port when using --proxy method (default: 8080)",
)
def capture(output: Path, timeout: int, proxy: bool, port: int) -> None:
    """Capture Claude session credentials.

    By default, opens a browser window where you can log into Claude normally.
    Once logged in, credentials are automatically extracted and saved.

    Use --proxy for the mitmproxy method, which captures credentials from
    Claude Desktop traffic. This is useful when you can't log in via web
    (e.g., lost access to SSO) but Claude Desktop is still authenticated.
    """
    if proxy:
        _capture_via_proxy(port)
    else:
        _capture_via_browser(output, timeout)


def _capture_via_browser(output: Path, timeout: int) -> None:
    """Capture credentials by logging in via browser."""
    import asyncio

    # Check if playwright is importable (the actual browser binary check
    # happens later in `capture_credentials`). We import the symbol just
    # to exercise the import path; `find_spec` would miss installation
    # corruption that only surfaces at import time.
    try:
        from playwright.async_api import async_playwright  # noqa: F401
    except ImportError:
        from fetcher.install_hints import playwright_install_hint

        raise click.ClickException(
            "Playwright is not installed.\n"
            f"Run: {playwright_install_hint()}"
        )

    from fetcher.credentials import save_credentials
    from fetcher.install_hints import playwright_install_hint
    from fetcher.playwright_capture import capture_credentials

    click.echo("=" * 60)
    click.echo("  Claude Credential Capture (Browser)")
    click.echo("=" * 60)
    click.echo()

    # Check if browsers are installed
    try:
        credentials = asyncio.run(capture_credentials(timeout=timeout))
    except Exception as e:
        if "Executable doesn't exist" in str(e) or "browserType.launch" in str(e):
            raise click.ClickException(
                "Playwright's Chromium build is not installed.\n"
                f"Run: {playwright_install_hint()}"
            )
        raise

    if credentials:
        save_credentials(credentials, output)

        click.echo()
        click.echo("=" * 60)
        click.echo("✅ CREDENTIALS CAPTURED SUCCESSFULLY!")
        click.echo("=" * 60)
        # Council F5: do NOT echo any prefix of the session key. The
        # Anthropic prefix "sk-ant-sid01-" is 13 chars, so even a
        # 20-char slice leaked ~7 chars of bearer-token entropy into
        # terminal scrollback, screenshots, CI logs, and shell history.
        # Saved-path + org-id remain as non-secret confirmation.
        click.echo(f"   Org ID: {credentials['primary_org_id']}")
        click.echo(f"   Saved to: {output}")
        click.echo()
        click.echo("   You can now fetch conversations:")
        click.echo("   claude-explorer fetch")
        click.echo("=" * 60)
    else:
        click.echo()
        click.echo("❌ Failed to capture credentials.", err=True)
        raise SystemExit(1)


def _capture_via_proxy(port: int) -> None:
    """Capture credentials via mitmproxy (for Claude Desktop)."""
    import importlib.util

    from fetcher.install_hints import claude_desktop_launch_command

    # Find the addon through its module, not next to this file: this command
    # moved from fetcher/ to cli/, and the old ``Path(__file__).parent`` path
    # named a file that does not exist. find_spec does not import mitmproxy.
    addon_spec = importlib.util.find_spec("fetcher.mitmproxy_addon")
    if addon_spec is None or addon_spec.origin is None:
        raise click.ClickException(
            "The mitmproxy addon is missing, so this install is incomplete.\n"
            "Reinstall: uv tool install --force claude-explorer"
        )
    addon_path = Path(addon_spec.origin)

    click.echo("=" * 60)
    click.echo("  Claude Credential Capture (Proxy)")
    click.echo("=" * 60)
    click.echo()
    click.echo("This method intercepts Claude Desktop traffic to capture")
    click.echo("credentials. Useful when you can't log in via web but")
    click.echo("Claude Desktop is still authenticated.")
    click.echo()
    click.echo(f"Proxy listening on port {port}")
    click.echo()
    click.echo("In another terminal, launch Claude Desktop through the proxy:")
    click.echo()
    click.echo(f"  {claude_desktop_launch_command(port)}")
    click.echo()
    if sys.platform == "win32":
        # A Store-packaged Claude Desktop sits under WindowsApps and may
        # ignore Chromium flags, so the proxy never sees its traffic.
        # See PLANS/2026.06.12-V2-cookie-storage-read.md.
        click.echo("  Windows notes:")
        click.echo("  - Run that line in PowerShell, not cmd.exe.")
        click.echo("  - Confirm your own path first: Get-Process Claude | Select-Object Path")
        click.echo("  - Import the mitmproxy CA before you start, or Claude Desktop")
        click.echo("    rejects the proxy certificate. See the README.")
        click.echo("  - A Microsoft Store install may ignore these flags. If no")
        click.echo("    credentials appear, use the browser capture instead:")
        click.echo("        claude-explorer capture")
        click.echo()
    click.echo("Use Claude Desktop normally. Credentials will be captured automatically.")
    click.echo("Press 'q' to quit mitmproxy when done.")
    click.echo()

    try:
        subprocess.run(
            ["mitmproxy", "-s", str(addon_path), "--listen-port", str(port)],
            check=True,
        )
    except FileNotFoundError:
        # mitmproxy is a dependency on every platform, so a missing binary
        # means an incomplete install.
        raise click.ClickException(
            "mitmproxy not found, so this install is incomplete.\n"
            "\n"
            "Reinstall: uv tool install --force claude-explorer\n"
            "(On Windows ARM, add --python cpython-3.13-windows-x86_64-none.)\n"
            "\n"
            "Or use the default browser-based capture: omit --proxy."
        )
    except subprocess.CalledProcessError as e:
        raise click.ClickException(f"mitmproxy exited with error: {e}")


@main.command()
@click.option(
    "--data-dir",
    type=click.Path(path_type=Path),
    default=Path.home() / ".claude-explorer" / "conversations",
    help="Conversations directory to migrate",
)
@click.option(
    "--credentials",
    type=click.Path(path_type=Path),
    default=Path.home() / ".claude-explorer" / "credentials.json",
    help="Path to credentials file (provides legacy_migration_target)",
)
def migrate(data_dir: Path, credentials: Path) -> None:
    """Run the v1 -> v2 per-org subdir migration explicitly.

    Useful for users with large data dirs who want to run the migration
    offline rather than blocking the SSE fetch or server startup.
    """
    from fetcher.migrate_to_v2 import migrate_to_v2

    click.echo(f"Migrating {data_dir}...")

    def _progress(moved: int, total: int) -> None:
        if total:
            click.echo(f"  {moved}/{total} files migrated")

    try:
        migrate_to_v2(
            data_dir=data_dir,
            credentials_path=credentials,
            on_progress=_progress,
            lock_command="cli_migrate",
        )
        click.echo("Migration complete.")
    except Exception as e:
        raise click.ClickException(f"Migration failed: {e}") from e


@main.command()
def mcp() -> None:
    """Start the MCP server (stdio transport).

    Exposes conversation sessions as MCP tools for use with
    Claude Desktop, Claude Code, or any MCP-compatible client.

    Configure in claude_desktop_config.json or .claude.json.
    """
    from mcp_server.server import main as mcp_main

    mcp_main()


def _is_loopback_host(host: str) -> bool:
    import ipaddress

    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def _open_host_guard_for_network(host: str) -> None:
    """Let a network ``--host`` through the backend's Host guard, with a warning.

    The backend answers only loopback Host names (``backend/host_guard.py``),
    which stops DNS-rebinding attacks from web pages. A network ``--host``
    means the user chose to expose the server: other machines reach it by
    other names, so the guard must let them in.
    """
    if _is_loopback_host(host):
        return

    from backend.host_guard import ENV

    os.environ[ENV] = "*"
    click.echo(
        f"WARNING: --host {host} makes Claude Explorer reachable from other "
        "machines on your network. Anyone who can reach it can read your "
        "archive and stop the server.",
        err=True,
    )


def _refuse_busy_port(host: str, port: int) -> None:
    """Exit with a clear message if the server cannot bind the port.

    uvicorn does not raise on a busy port. It runs the whole app startup,
    then logs ``[Errno 48] ... address already in use`` and exits. Check
    first. The text is for any user, not only developers: it names the
    problem and gives the exact commands, with a port that is free now.
    """
    import sys as _sys

    from cli.desktop_launcher import free_port_after, port_in_use, server_up

    if not port_in_use(port, host):
        return

    # A wildcard bind conflicts with a listener on loopback, so probe there.
    probe = {"": "127.0.0.1", "0.0.0.0": "127.0.0.1", "::": "::1"}.get(host, host)
    if server_up(port, host=probe):
        click.echo(
            f"Claude Explorer already runs at http://{probe}:{port}\n"
            "Open that address in your browser. To restart the server, "
            "stop the other one first.",
        )
        raise SystemExit(0)

    new_port = free_port_after(port, host)
    if _sys.platform == "win32":
        find = f"netstat -ano | findstr :{port}"
    else:
        find = f"lsof -nP -iTCP:{port} -sTCP:LISTEN"
    click.echo(
        "\nClaude Explorer could not start, because another program already "
        f"uses port {port}.\n\n"
        "To use a different port, run:\n"
        f"    claude-explorer serve --port {new_port}\n\n"
        "If you open Claude Explorer from its app or menu, also run this once:\n"
        f"    claude-explorer install-app --port {new_port}\n\n"
        f"To see which program uses port {port}, run:\n"
        f"    {find}\n",
        err=True,
    )
    raise SystemExit(1)


@main.command("port-check", hidden=True)
@click.option("--port", type=int, default=8765)
def port_check(port: int) -> None:
    """For the macOS app: explain a port conflict before it starts serve.

    Prints nothing if the app can go on: the port is free, or Claude
    Explorer already answers there. Otherwise, line 1 is the command that
    the app's Copy Command button copies, and the rest is the dialog text.
    """
    from cli.desktop_launcher import (
        app_port_conflict_message,
        free_port_after,
        port_in_use,
        server_up,
    )

    if server_up(port) or not port_in_use(port):
        return
    new_port = free_port_after(port)
    click.echo(f"claude-explorer install-app --port {new_port}")
    click.echo(app_port_conflict_message(port, new_port, platform="darwin"))


@main.command()
@click.option("--host", default="127.0.0.1", help="Host to bind to")
@click.option("--port", default=8765, help="Port to bind to")
@click.option("--reload", is_flag=True, help="Enable auto-reload for development")
def serve(host: str, port: int, reload: bool) -> None:
    """Start the web server to browse conversations.

    The server provides both the API and the web UI.
    Open http://localhost:8765 in your browser to view conversations.
    """
    import uvicorn

    # Terminal warning when the supervised CC image-cache watcher
    # isn't installed. The lifespan log inside backend/main.py also
    # logs this for supervised-job tails, but the user running
    # `claude-explorer serve` directly in their shell sees uvicorn
    # output, not the structured logs — echo to stderr so a
    # human-readable hint surfaces above the request log.
    # See PLANS/2026.05.26-watcher-install-detection.md.
    try:
        from backend.watcher_status import is_watcher_installed
        from fetcher.install_hints import watcher_install_hint
        if not is_watcher_installed():
            click.echo(
                "\nWARNING: CC image-cache watcher not installed.\n"
                f"  Run '{watcher_install_hint()}' to prevent\n"
                "  permanent image-cache data loss during backend downtime.\n",
                err=True,
            )
    except Exception:  # noqa: BLE001, S110 — detection is best-effort; never fail serve over the hint
        # Detection is best-effort; never fail `serve` over the hint.
        pass

    _refuse_busy_port(host, port)
    _open_host_guard_for_network(host)

    click.echo(f"Starting server on http://{host}:{port}")
    click.echo("Press Ctrl+C to stop.")

    try:
        uvicorn.run(
            "backend.main:app",
            host=host,
            port=port,
            reload=reload,
            # 2026-05-22: disable uvicorn's default access log because
            # backend.main's request-timing middleware emits one richer
            # line per response (method + path + status + elapsed). The
            # default line lacks elapsed and would just double-print.
            access_log=False,
            # An open Refresh stream must not hold up Ctrl+C or the web
            # UI's Quit button forever.
            timeout_graceful_shutdown=5,
        )
    except OSError as e:
        if e.errno == 48 or "address already in use" in str(e).lower():
            click.echo(
                f"\nError: port {port} is already in use.\n"
                f"Another process is bound to {host}:{port}. "
                f"Either stop it, or pick a different port with --port <N>.",
                err=True,
            )
            raise SystemExit(1) from None
        raise


@main.command("reindex-search")
@click.option(
    "--full/--drift",
    default=True,
    help="--full rebuilds from scratch (DROP+rebuild). --drift only re-indexes files whose mtime changed.",
)
def reindex_search(full: bool) -> None:
    """Manually rebuild the SQLite FTS5 search index.

    NOTE: this runs automatically in the background every time
    ``claude-explorer serve`` starts, and the watcher keeps it in sync.
    You should rarely need to invoke this CLI manually — it's a one-shot
    override for cases like:

      * the index file got corrupted (delete it and re-run);
      * you want to verify a fresh build matches your data;
      * you bumped the schema version and want to force a rebuild
        without restarting the server.

    Idempotent: re-runs are cheap because the upsert is a no-op for
    unchanged files (mtime check).
    """
    from backend.search_index import (
        build_full_index,
        get_search_index,
        update_drifted_files,
    )
    from backend.store import ConversationStore

    idx = get_search_index()
    if idx is None:
        raise click.ClickException(
            "FTS5 not available in this sqlite3 build. Search will use "
            "linear-scan fallback. Check your Python install: "
            "`python -c \"import sqlite3; "
            "sqlite3.connect(':memory:').execute('CREATE VIRTUAL TABLE x USING fts5(c)')\"`"
        )

    store = ConversationStore()
    if full:
        click.echo("Wiping index and rebuilding from scratch...")
        idx.clear_all()

        def _progress(i: int, total: int) -> None:
            if i % 50 == 0 or i == total:
                click.echo(f"  [{i}/{total}] conversations indexed")

        files, msgs = build_full_index(store, index=idx, on_progress=_progress)
        click.echo("")
        click.echo(f"Done. Indexed {files} files / {msgs} messages.")
    else:
        click.echo("Drift pass: re-indexing only files whose mtime changed...")
        updated = update_drifted_files(store, index=idx)
        click.echo(f"Done. Re-indexed {updated} file(s).")


@main.command("codex-report")
@click.option("--json", "as_json", is_flag=True, help="Print the report as JSON")
def codex_report(as_json: bool) -> None:
    """Print counts about the Codex sessions, for a codex-verification issue.

    Read-only: it copies nothing and writes nothing. The output holds no
    message text, path, title, or id.
    """
    from backend.config import get_settings
    from cli.codex_report import build_report, format_report

    settings = get_settings()
    report = build_report(Path(settings.codex_home), Path(settings.data_dir))
    click.echo(json.dumps(report) if as_json else format_report(report))


@main.command("antigravity-report")
@click.option("--json", "as_json", is_flag=True, help="Print the report as JSON")
def antigravity_report(as_json: bool) -> None:
    """Print counts about the Antigravity sessions, for a verification issue.

    Read-only: it changes no Antigravity file. It opens only a private copy
    of the summary database, in a temporary folder. The output holds no
    message text, path, title, or id.
    """
    from backend.config import get_settings
    from cli.antigravity_report import build_report, format_report

    report = build_report(get_settings().antigravity_homes)
    click.echo(json.dumps(report) if as_json else format_report(report))


_PLACEHOLDER_TEXT = "This block is not supported on your current device yet."


@main.command("rehydrate")
@click.option(
    "--data-dir",
    type=click.Path(path_type=Path, file_okay=False),
    default=None,
    help="Where conversations live (default: the data directory that the app reads).",
)
@click.option(
    "--credentials",
    type=click.Path(path_type=Path, dir_okay=False),
    default=Path.home() / ".claude-explorer" / "credentials.json",
    help="Path to credentials.json.",
)
@click.option(
    "--limit",
    type=int,
    default=None,
    help="Cap on number of conversations to attempt (default: all).",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="List candidates without re-fetching.",
)
def rehydrate(
    data_dir: Path | None,
    credentials: Path,
    limit: int | None,
    dry_run: bool,
) -> None:
    """Re-fetch on-disk Desktop conversations whose tool_use / tool_result
    blocks are stored as the legacy "This block is not supported on your
    current device yet." placeholder string.

    Background: claude.ai's chat_conversations API only returns
    structured tool blocks when ``?render_all_tools=true`` is set. Our
    fetcher has used that flag since 2026-03-09 (commit c94ce6f), but
    conversations fetched BEFORE that date are stuck with the legacy
    placeholder strings. This command finds them and re-fetches with the
    correct flag.

    claude.ai aggressively garbage-collects old Desktop conversations,
    so many candidates will return 404 — those are logged and skipped
    (not retried; the data is upstream-gone).

    Idempotent. Re-runs are cheap because already-rehydrated
    conversations no longer have the placeholder + empty content[]
    pattern that flags them as candidates.
    """
    import json
    import time
    from collections import defaultdict

    from backend.config import files_dir_for, get_settings
    from fetcher.bulk_fetch import ClaudeFetcher
    from fetcher.credentials import fetcher_credentials, load_credentials

    if data_dir is None:
        data_dir = get_settings().data_dir
    click.echo(f"Scanning {data_dir} for placeholder-affected conversations...")

    # Discover the on-disk layout (by-org/<org>/<uuid>.json or flat <uuid>.json).
    by_org_root = data_dir / "by-org"
    if by_org_root.exists():
        candidate_paths = sorted(by_org_root.glob("*/*.json"))
    else:
        candidate_paths = sorted(data_dir.glob("*.json"))

    # Identify candidates: file contains the placeholder string AND no
    # message has populated content[] (meaning the structured blocks are
    # entirely missing, not just nested-as-verbatim-file-content).
    candidates: list[dict] = []
    for path in candidate_paths:
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if _PLACEHOLDER_TEXT not in raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        has_structured_content = any(
            (msg.get("content") or [])
            for msg in (data.get("chat_messages") or [])
        )
        if has_structured_content:
            continue
        org_id = data.get("organization_id")
        if not org_id:
            org_id = path.parent.name if by_org_root.exists() else None
        if not org_id:
            click.echo(
                f"  ⚠ {path.name}: cannot determine organization_id; skipping",
                err=True,
            )
            continue
        candidates.append({
            "path": path,
            "uuid": data.get("uuid", path.stem),
            "org_id": org_id,
            "name": data.get("name", "")[:60],
        })

    if limit is not None:
        candidates = candidates[:limit]

    click.echo(f"Found {len(candidates)} candidate conversation(s).")
    if not candidates:
        return
    if dry_run:
        for c in candidates:
            click.echo(
                f"  {c['uuid']} (org {c['org_id'][:8]}) {c['name']!r}"
            )
        return

    # Group by org so we instantiate one ClaudeFetcher per org.
    by_org: dict[str, list[dict]] = defaultdict(list)
    for c in candidates:
        by_org[c["org_id"]].append(c)

    creds = load_credentials(credentials)

    rescued = 0
    upstream_gone = 0
    errors = 0

    for org_id, org_candidates in by_org.items():
        # This org is the primary. An org that the credentials do not list
        # becomes the only org: the API only needs the uuid in the URL.
        fetcher = ClaudeFetcher(
            **fetcher_credentials(creds, org_id=org_id).fetcher_kwargs(),
            output_dir=data_dir,
            files_dir=files_dir_for(data_dir),
            verbose=False,
        )

        click.echo(
            f"Re-fetching {len(org_candidates)} candidate(s) for org "
            f"{org_id[:8]}..."
        )
        for c in org_candidates:
            try:
                full = fetcher.fetch_conversation(c["uuid"])
            except Exception as e:  # noqa: BLE001
                errors += 1
                click.echo(
                    f"  ⚠ {c['uuid']} {c['name']!r}: {e}", err=True
                )
                time.sleep(0.3)
                continue
            if full is None:
                upstream_gone += 1
                click.echo(
                    f"  ❌ {c['uuid']} {c['name']!r}: 404 (upstream-gone)"
                )
            else:
                # save_conversation downloads file attachments + injects
                # organization metadata + atomic-writes to by-org/<org>/.
                fetcher.save_conversation(full)
                rescued += 1
                click.echo(
                    f"  ✅ {c['uuid']} {c['name']!r}: rehydrated"
                )
            time.sleep(0.3)

    click.echo("")
    click.echo("Done.")
    click.echo(f"  rescued:        {rescued}")
    click.echo(f"  upstream-gone:  {upstream_gone}")
    click.echo(f"  errors:         {errors}")


@main.command("warm-cc-cache")
@click.option(
    "--limit",
    type=int,
    default=None,
    help="Cap on number of CC sessions to walk (default: all).",
)
def warm_cc_cache(limit: int | None) -> None:
    """Walk every Claude Code session and copy referenced image-cache
    files into ~/.claude-explorer/cc-images/.

    NOTE: this runs automatically in the background every time
    ``claude-explorer serve`` starts. You should rarely need to invoke
    this CLI manually — it's a one-shot override for cases like:
      * you have a long-running launchd-backed watcher but want to
        force a re-walk right now;
      * you fixed a broken JSONL that previously errored out;
      * you're running the CLI on a machine that doesn't run the
        backend (rare).

    Idempotent: re-runs are cheap because copy_marker_image_to_cache
    skips files already in cache.
    """
    from backend.cc_image_cache import warm_all_sessions

    def _print_progress(state: dict) -> None:
        i = state["sessions_walked"]
        total = state["total_sessions"]
        click.echo(
            f"  [{i}/{total}] sessions with cached markers: "
            f"{state['sessions_with_markers']}; files cached: "
            f"{state['files_cached']}"
        )

    state = warm_all_sessions(limit=limit, progress=_print_progress)

    click.echo("")
    click.echo("Done.")
    click.echo(f"  sessions walked:         {state['sessions_walked']}")
    click.echo(f"  sessions with markers:   {state['sessions_with_markers']}")
    click.echo(f"  files cached (incl. dupes): {state['files_cached']}")
    if state["sessions_failed"]:
        click.echo(f"  sessions failed to read: {state['sessions_failed']}", err=True)



@main.group()
def archive() -> None:
    """Move this machine's sessions to another machine's archive (issue #92)."""


def _archive_settings(*, writes: bool):  # type: ignore[no-untyped-def]
    """The settings, or exit 1 on a corrupt config (and, to write, a closed cloud gate)."""
    from backend.config import get_settings
    from backend.deps import CONFIG_CORRUPT_REFUSAL_TEMPLATE

    get_settings.cache_clear()
    settings = get_settings()
    if settings.config_corrupt_reason:
        raise click.ClickException(
            CONFIG_CORRUPT_REFUSAL_TEMPLATE.format(reason=settings.config_corrupt_reason)
        )
    if writes:
        from backend.write_gate import cloud_sync_block, cloud_sync_message

        block = cloud_sync_block(settings)
        if block is not None:
            raise click.ClickException(cloud_sync_message(block))
    return settings


@archive.command("export")
@click.option("--to", "dest", type=click.Path(path_type=Path), default=None,
              help="The bundle file or folder (default: the current folder)")
@click.option("--passphrase", is_flag=True, help="Encrypt the bundle; asks for the passphrase")
@click.option("--full", is_flag=True, help="Carry every file, not only what is new since the last export")
def archive_export(dest: Path | None, passphrase: bool, full: bool) -> None:
    """Write a bundle of the sessions that the export rules allow."""
    from backend import machines

    _archive_settings(writes=False)
    secret = click.prompt("Passphrase", hide_input=True, confirmation_prompt=True) if passphrase else None
    try:
        result = machines.export_bundle(dest or Path.cwd(), passphrase=secret, full=full)
    except machines.BundleError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Exported {result.file_count} file(s), {result.total_bytes} bytes to {result.path}")


@archive.command("import")
@click.argument("path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--passphrase", is_flag=True, help="The bundle is encrypted; asks for the passphrase")
def archive_import(path: Path, passphrase: bool) -> None:
    """Add the sessions of another machine's bundle to this archive (append-only)."""
    from backend import machines

    _archive_settings(writes=True)
    secret = click.prompt("Passphrase", hide_input=True) if passphrase else None
    try:
        result = machines.import_bundle(path, passphrase=secret)
    except machines.BundleError as exc:
        raise click.ClickException(str(exc)) from exc
    except TimeoutError as exc:
        raise click.ClickException(str(exc)) from exc
    counts = ", ".join(f"{n} {k}" for k, n in result.counts.items())
    click.echo(f"Imported from {result.label or 'Machine ' + result.machine_id[:8]}: {counts}")
    click.echo(f"Signing key: {result.fingerprint}")
    if result.key_warning:
        click.echo(f"warning: {result.key_warning}", err=True)
    for warning in result.warnings:
        click.echo(f"warning: {warning}", err=True)
    _reindex_after_import()


def _reindex_after_import() -> None:
    """Make the imported sessions searchable now; the watcher does not watch the archive."""
    from backend import search_index
    from backend.store import ConversationStore

    idx = search_index.get_search_index()
    if idx is not None and idx.is_ready():
        search_index.update_drifted_files(ConversationStore(), index=idx)


@archive.command("preview")
@click.option("--full", is_flag=True, help="Preview a full export")
def archive_preview(full: bool) -> None:
    """List the files that the next export carries, and the total."""
    from backend import machines

    _archive_settings(writes=False)
    preview = machines.preview_export(full=full)
    for f in preview.files:
        click.echo(f"{f.bytes:>12}  {f.path}")
    click.echo(f"{preview.file_count} file(s), {preview.total_bytes} bytes")


@archive.command("remove-shared")
@click.option("--yes", is_flag=True, help="Do not ask")
def archive_remove_shared(yes: bool) -> None:
    """Remove this machine's folder (only that) from the shared sync folder."""
    from backend import machines
    from backend.archive_sync import MACHINES_DIR, own_machine_id

    settings = _archive_settings(writes=False)
    own = own_machine_id()
    if settings.shared_archive_dir is None or own is None:
        raise click.ClickException("No shared folder is set, or this machine has no id yet.")
    target = settings.shared_archive_dir / MACHINES_DIR / own
    if not yes and not click.confirm(f"Remove this machine's folder {target} from the shared folder?", default=False):
        click.echo("Nothing removed.")
        return
    machines.remove_own_shared_folder(settings, confirm=own)
    click.echo(f"Removed {target}")


@main.group()
def machine() -> None:
    """This machine's name and signing key in a shared archive (issue #92)."""


@machine.command("label")
@click.argument("text")
def machine_label(text: str) -> None:
    """Set this machine's label (empty text removes it)."""
    from backend import machines

    _archive_settings(writes=False)  # a corrupt config refuses, as for the other writers
    try:
        info = machines.set_machine_label(text)
    except (ValueError, machines.WriteBlocked) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"This machine: {info.label}")


@machine.command("fingerprint")
def machine_fingerprint() -> None:
    """Print this machine's signing-key fingerprint (made on first need)."""
    from backend import machine_keys

    fp = machine_keys.own_fingerprint(create=True)
    if fp is None:
        raise click.ClickException("This machine has no signing key, and none can be made.")
    click.echo(fp)


@machine.command("trust")
@click.argument("machine_id")
@click.option("--fingerprint", "fp", required=True,
              help="The fingerprint that the Machines dialog on that machine shows")
@click.option("--require/--no-require", default=False,
              help="Refuse data from that machine that has another key (default: accept it with a warning)")
def machine_trust(machine_id: str, fp: str, require: bool) -> None:
    """Pair another machine: check its key fingerprint, and require that key or not."""
    from backend import machine_keys, machines

    _archive_settings(writes=False)  # a corrupt config refuses, as for the route
    try:
        info = machines.set_machine_trust(machine_id, require=require, fingerprint=fp.strip().lower())
    except (ValueError, machine_keys.TrustConflict) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Paired {info.label}: {info.fingerprint}, require this key: {'on' if info.require_key else 'off'}")


@main.command("install-watcher")
@click.option(
    "--python",
    "python_bin",
    type=click.Path(exists=True, dir_okay=False),
    default=None,
    help="Python interpreter to use (default: this venv's python).",
)
@click.option(
    "--interval",
    type=float,
    default=600.0,
    help="Backstop poll interval in seconds (default: 600 = 10min). The "
    "watcher's primary path is event-driven (FSEvents on macOS, inotify "
    "on Linux, ReadDirectoryChangesW on Windows) with sub-second "
    "latency; the backstop only catches the rare event the OS drops or "
    "coalesces. Smaller values do not improve normal-case latency.",
)
@click.option(
    "--uninstall",
    is_flag=True,
    help="Remove the platform-specific watcher unit instead of installing.",
)
def install_watcher(python_bin: str | None, interval: float, uninstall: bool) -> None:
    """Install (or uninstall) a background job that runs the CC
    image-cache watcher continuously, independent of
    ``claude-explorer serve``.

    Cross-platform: dispatches to the OS-native supervisor.

      * macOS  → launchd user agent at
                 ``~/Library/LaunchAgents/com.claude-explorer.cc-watcher.plist``
      * Linux  → systemd user unit at
                 ``~/.config/systemd/user/claude-explorer-cc-watcher.service``
                 (run ``loginctl enable-linger $USER`` to keep it running
                 across logout — the install command prints a reminder)
      * Windows → Task Scheduler task ``ClaudeExplorerCCWatcher`` triggered
                  on logon, executing a launcher at
                  ``%USERPROFILE%\\.claude-explorer\\cc-watcher.py`` via
                  ``pythonw.exe`` (no console window).

    Why install this: without it the watcher only runs while the dev
    server is up. Quitting the server (or never starting it) leaves
    Claude Code free to rotate images off disk before any reader has
    cached them — permanent data loss. The supervised job runs at
    login and restarts on crash.

    Logs:
      * macOS:   ``~/Library/Logs/claude-explorer-cc-watcher.{out,err}``
      * Linux:   ``journalctl --user -u claude-explorer-cc-watcher.service``
      * Windows: stdout suppressed (pythonw.exe). For debugging, run
                 the launcher script manually in a console.
    """
    import sys as _sys

    if uninstall:
        if _sys.platform == "darwin":
            _uninstall_macos()
        elif _sys.platform.startswith("linux"):
            _uninstall_linux()
        elif _sys.platform == "win32":
            _uninstall_windows()
        else:
            raise click.ClickException(
                f"install-watcher --uninstall: unsupported platform {_sys.platform!r}"
            )
        return

    if python_bin is None:
        from fetcher.install_hints import is_ephemeral_interpreter

        # A uvx run lives in uv's cache, which uv may delete at any time.
        # A watcher registered against it stops at the next login with no
        # visible error, so refuse and name the lasting install instead.
        if is_ephemeral_interpreter(_sys.executable):
            raise click.ClickException(
                "install-watcher needs a lasting Python, but this one is a "
                "temporary uvx copy that uv can delete.\n"
                "Install the tool first, then run the command again:\n"
                "  uv tool install claude-explorer\n"
                "  claude-explorer install-watcher\n"
                "On Windows ARM, add --python cpython-3.13-windows-x86_64-none "
                "to the first command."
            )
        python_bin = _sys.executable

    if _sys.platform == "darwin":
        _install_macos(python_bin, interval)
    elif _sys.platform.startswith("linux"):
        _install_linux(python_bin, interval)
    elif _sys.platform == "win32":
        _install_windows(python_bin, interval)
    else:
        raise click.ClickException(
            f"install-watcher: unsupported platform {_sys.platform!r}. "
            "Supported: darwin (launchd), linux (systemd user), win32 (Task Scheduler)."
        )

    click.echo("")
    click.echo(f"Uninstall: {_sys.argv[0]} install-watcher --uninstall")


@main.command("install-app")
@click.option(
    "--dest",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="Folder for the launcher. Defaults: ~/Applications (macOS), the "
    "Start menu Programs folder (Windows), ~/.local/share/applications (Linux).",
)
@click.option(
    "--uninstall",
    is_flag=True,
    help="Remove the launcher instead of installing it.",
)
@click.option(
    "--port",
    type=click.IntRange(1, 65535),
    default=None,
    help="Port for the server. Choose another port if a different program "
    "already uses 8765. Default: the port of the last install-app, else 8765.",
)
def install_app(dest: Path | None, uninstall: bool, port: int | None) -> None:
    """Add Claude Explorer to the Dock, the Start menu, or the app menu.

    \b
    macOS:   an app. Open it to start; quit it to stop.
    Windows: a Start menu shortcut with a tray icon (Open, Quit).
    Linux:   an app-menu entry; right-click it for "Stop Claude Explorer".

    Each launcher starts the server if needed and opens the browser. It
    stops only a server that it started. See cli/app_launcher.py.
    """
    import sys as _sys

    from cli import app_launcher
    from cli.desktop_launcher import port_path, saved_port

    os_name = _sys.platform
    if os_name == "darwin":
        target_dir = dest or app_launcher.default_dest()
        name = app_launcher.APP_NAME
        remove = app_launcher.uninstall_app
    elif os_name == "win32":
        target_dir = dest or app_launcher.default_start_menu_dir()
        name = app_launcher.SHORTCUT_NAME
        remove = app_launcher.uninstall_windows_shortcut
    elif os_name.startswith("linux"):
        target_dir = dest or app_launcher.default_applications_dir()
        name = app_launcher.DESKTOP_FILE
        remove = app_launcher.uninstall_linux_entry
    else:
        raise click.ClickException(
            f"install-app does not support {os_name!r}. Run "
            "'claude-explorer serve' and open http://localhost:8765."
        )

    if uninstall:
        port_path().unlink(missing_ok=True)
        if remove(target_dir):
            click.echo(f"Removed {target_dir / name}")
        else:
            click.echo(f"Not installed: {target_dir / name} does not exist")
        return

    from fetcher.install_hints import is_ephemeral_interpreter

    # Same rule as install-watcher: the launcher runs this environment's
    # interpreter, and a uvx environment can vanish from uv's cache.
    if is_ephemeral_interpreter(_sys.executable):
        raise click.ClickException(
            "install-app needs a lasting install, but this is a temporary "
            "uvx copy that uv can delete.\n"
            "Install the tool first, then run the command again:\n"
            "  uv tool install claude-explorer\n"
            "  claude-explorer install-app"
        )

    # The upgrade steps say to run install-app again, often without --port.
    # Keep the port that the user chose, so a rebuild does not move to 8765.
    if port is None:
        port = saved_port() or app_launcher.DEFAULT_PORT
    port_path().parent.mkdir(parents=True, exist_ok=True)
    port_path().write_text(f"{port}\n", encoding="utf-8")

    if os_name == "darwin":
        installed = app_launcher.build_app(
            dest=target_dir,
            executable=app_launcher.launcher_executable(),
            port=port,
            log_path=app_launcher.default_log_path(),
        )
        click.echo(f"Installed {installed} (port {port})")
        click.echo("Open it from Launchpad or Spotlight, or drag it to the Dock.")
        click.echo(f"Server log: {app_launcher.default_log_path()}")
    elif os_name == "win32":
        installed = app_launcher.install_windows_shortcut(
            dest=target_dir, executable=_sys.executable, port=port
        )
        click.echo(f"Installed {installed} (port {port})")
        click.echo("Open 'Claude Explorer' from the Start menu. Right-click it to pin it.")
        click.echo("To stop it, right-click its icon in the notification area and choose Quit.")
    else:
        installed = app_launcher.install_linux_entry(
            dest=target_dir, executable=_sys.executable, port=port
        )
        click.echo(f"Installed {installed} (port {port})")
        click.echo("Open 'Claude Explorer' from your app menu.")
        click.echo("To stop it, right-click it and choose 'Stop Claude Explorer'.")


if __name__ == "__main__":
    main()
