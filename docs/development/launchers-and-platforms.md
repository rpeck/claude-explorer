# Watcher, launcher and platform contracts

Read this reference before changing the relevant subsystem. Paths in code spans are relative to the repository root unless stated otherwise. The always-loaded rules live in [AGENTS.md](../../AGENTS.md).

## `claude-explorer install-watcher` (cross-platform — strongly recommended)

Install a supervised job that runs the CC image-cache watcher
continuously, independent of `claude-explorer serve`. **Without this,
the watcher only runs while the dev server is up — Claude Code can
rotate images off disk during downtime, causing permanent data loss.**

The CLI dispatches by `sys.platform`:

  * macOS  → launchd user agent (`~/Library/LaunchAgents/com.claude-explorer.cc-watcher.plist`)
  * Linux  → systemd user unit (`~/.config/systemd/user/claude-explorer-cc-watcher.service`); also run `sudo loginctl enable-linger $USER` to survive logout
  * Windows → Task Scheduler task `ClaudeExplorerCCWatcher` (logon-triggered, runs the launcher at `%USERPROFILE%\.claude-explorer\cc-watcher.py` via `pythonw.exe`)

The watcher uses **`watchdog` for event-driven capture** (FSEvents on
macOS, inotify on Linux, ReadDirectoryChangesW on Windows) — sub-
second latency, near-zero idle CPU. A periodic backstop poll
(default 600s = 10 min, overridable via `--interval` or env var
`CLAUDE_EXPLORER_CC_WATCHER_INTERVAL_SEC`) catches the rare event the
OS dropped or coalesced.

```bash
uv run claude-explorer install-watcher

# Verify (per platform):
launchctl list | grep claude-explorer                                 # macOS
systemctl --user status claude-explorer-cc-watcher.service            # Linux
schtasks /Query /TN ClaudeExplorerCCWatcher                           # Windows

# Logs (macOS):
tail -f ~/Library/Logs/claude-explorer-cc-watcher.{out,err}

# Tune the backstop poll interval (default 600s):
uv run claude-explorer install-watcher --interval 60

# Uninstall:
uv run claude-explorer install-watcher --uninstall
```

## `claude-explorer install-app` (every platform)

Adds a launcher, so a user can start Claude Explorer without a terminal.
Every launcher starts the server if port 8765 does not answer, opens the
browser, and stops only a server that it started. Install code:
`cli/app_launcher.py`.

| Platform | Launcher | Stop |
|---|---|---|
| macOS | `~/Applications/Claude Explorer.app` | Quit the app |
| Windows | Start menu shortcut, runs `pythonw.exe -m cli.desktop_launcher tray` | Tray icon, **Quit** |
| Linux | `~/.local/share/applications/claude-explorer.desktop`, runs `... open` | Right-click action, runs `... stop` |

On every platform the sidebar's **power button** (UX.md → "Quit (power
button)") also stops the server: `POST /api/shutdown` raises SIGINT in the
server's own process, exactly like Ctrl+C (`backend/shutdown.py`), so
`claude-explorer serve` exits with code 0. The route requires the header
`X-Claude-Explorer-Action: shutdown` and a same-origin or loopback `Origin`,
so another website cannot stop the server. The macOS applet's `idle`
handler quits the app when the server it started is gone, and the Windows
tray removes its icon. Linux needs nothing: `open` does not stay running.

Windows and Linux share `cli/desktop_launcher.py`. It records the PID and
port of each server that it starts in `~/.claude-explorer/launcher-server.pid`.
Linux has no tray icon: GNOME shows none without an extension, and
pystray's Linux backends need GTK bindings that a `uv tool` install lacks.
Never probe a PID with `os.kill(pid, 0)` on Windows: it calls
`TerminateProcess`. The launcher watches the port there instead.

**macOS details:**

- **What it is:** an AppleScript stay-open applet, compiled on the user's
  Mac with `osacompile`. A locally made file has no quarantine flag, so it
  needs no notarization.
- **Open:** starts `claude-explorer serve` if port 8765 does not answer,
  then opens the browser. Server output goes to
  `~/Library/Logs/claude-explorer-serve.log`.
- **Quit:** stops the server, but only a server that the app started.
- **Refuses a `uvx` interpreter**, like `install-watcher`.

Three traps, each hit while building it:

1. The start command must redirect stdin, stdout, and stderr, and
   background only the server. `cd /tmp && nohup cmd & echo $!` kept the
   output pipe of `do shell script` open, and the app could not receive
   Quit.
2. Keep applet state in globals, not properties. An applet writes changed
   properties back into its bundle, which breaks the signature.
3. Changing the icon or `Info.plist` breaks the ad-hoc signature, so
   `build_app` re-signs the bundle with `codesign --force -s -`.

```bash
claude-explorer install-app              # install or rebuild
claude-explorer install-app --port 8766  # use another port (default 8765)
claude-explorer install-app --uninstall  # remove
```

The launcher keeps the port that `install-app` gave it, and `install-app`
saves it in `~/.claude-explorer/launcher-port`. A later `install-app`
without `--port` (the upgrade steps run one) reuses it; `--uninstall`
deletes it. Windows and Linux
pass `--port` to `cli.desktop_launcher` (`tray` and `open`); `stop` reads
the port from the PID file. On 2026-10-13 an Emacs process held 8765 on a
user's laptop, so the app could not start until it used another port.

**Port conflict message.** Many users are not developers. When another
program holds the port, every launcher and `serve` say so in plain words,
and give the exact fix command with a port that is free now:

- `port_in_use` (`cli/desktop_launcher.py`) is a bind test with the same
  socket options as asyncio, so it agrees with uvicorn.
- Windows and Linux: `report_port_conflict` shows the message. Windows
  also puts the command on the clipboard.
- macOS: the applet runs the hidden `claude-explorer port-check` before it
  starts `serve`. Line 1 of the output is the command for its
  **Copy Command** button; the rest is the dialog text.
- Do not switch ports automatically. The web page keeps settings in
  `localStorage`, which is per address, so a changing port loses them.

## PDF Export Dependencies

WeasyPrint requires system libraries for PDF generation:

```bash
# macOS
brew install pango cairo libffi

# Ubuntu/Debian
apt-get install libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0

# Windows (via MSYS2 — https://www.msys2.org)
# In the MSYS2 shell:
pacman -S mingw-w64-x86_64-pango
# The standalone WeasyPrint .exe does not help: the app uses the library.
```

See: https://doc.courtbouillon.org/weasyprint/stable/first_steps.html#installation

**Intel Macs:** Homebrew stopped its ready-made packages for Intel in
September 2026, so `brew install pango` builds from source. It can take an
hour, and it can fail (on our CI on 2026-12-10, at `gobject-introspection`).
CI's Intel Mac job therefore runs the tests without the PDF libraries
(`CLAUDE_EXPLORER_TEST_NO_PDF=1`, #166).

### macOS DYLD bootstrap (tests + dev server)

macOS Sonoma+ strips `DYLD_*` env vars from subprocess invocations
(SIP), so prefixing `uv run pytest` with `DYLD_FALLBACK_LIBRARY_PATH=...`
silently no-ops. The tests bootstrap this from `backend/tests/conftest.py`
at import time (sets `DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib`
before WeasyPrint imports), so `uv run pytest backend/tests` Just Works
with no `--ignore` flags or env-var prefixes.

For the live dev server (`claude-explorer serve` or
`uvicorn backend.main:app`), set `DYLD_LIBRARY_PATH` directly on the
command line because the server does not use conftest:

```bash
DYLD_LIBRARY_PATH=/opt/homebrew/lib uv run uvicorn backend.main:app --reload --port 8765
```

On an Intel Mac, use `/usr/local/lib` instead of `/opt/homebrew/lib`.
