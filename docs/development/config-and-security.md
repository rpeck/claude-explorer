# Configuration and request security contracts

Read this reference before changing the relevant subsystem. Paths in code spans are relative to the repository root unless stated otherwise. The always-loaded rules live in [AGENTS.md](../../AGENTS.md).

## Corrupt-config safe mode

When `~/.claude-explorer/config.json` fails to parse (editor crash mid-save, truncated JSON, non-dict root, permission flip, non-UTF-8 contents), the app does NOT crash and does NOT silently fall back to defaults. Instead it boots in **read-only safe mode**:

1. `backend/config.py:Settings` catches `(JSONDecodeError, OSError, TypeError, ValueError)` and populates `config_corrupt_reason: str | None` with a one-line `<path>: <ExceptionType>: <message>` summary. The reader continues to the next candidate (canonical → legacy) instead of `break`ing — a valid legacy config next to a corrupt canonical still wins.
2. Every writer route checks the flag via `_refuse_if_config_corrupt(settings)` (defined in `backend/deps.py`) and returns **HTTP 503** with a recovery message instead of writing. Currently gated: `POST/PATCH/DELETE /api/bookmarks/*`, `PUT/PATCH /api/preferences`, `GET /api/fetch/{start,refresh}`, `POST /api/fetch/conversation/{uuid}`, every `PUT` and `POST` of `/api/machines` and `/api/write-consent`, and the `claude-explorer fetch` CLI.
3. `GET /api/config` exposes `config_corrupt_reason` to the frontend. The lru_cache on `get_settings()` is cleared on every `/api/config` call so the user fixing the file mid-session is detected without a server restart.
4. The frontend renders a persistent (non-dismissible) `ConfigCorruptionBanner` at the top of the app shell. Dismissing it would re-enable the data-orphaning failure mode it exists to prevent, so the only way to remove the banner is to fix the underlying file.
5. Reads remain unconditional — `/api/conversations`, `/api/search`, `/api/conversations/{uuid}` all stay at 200 even when corrupt. The user can still browse what's already on disk while they recover.

**When adding a new writer route**, wire it through `_refuse_if_config_corrupt(settings)` (or `Depends(refuse_if_config_corrupt)` if you prefer the FastAPI-dep form). Otherwise a corrupt-config user can silently write to the wrong data_dir and orphan their archive.

**`install-watcher` is intentionally EXEMPT** from the writer gate. The launcher template lives under `~/Library/LaunchAgents/` (or systemd/Task Scheduler equivalents), NOT under `data_dir`, AND the supervised watcher IS the recovery path the user needs to reach when config is corrupt. Gating it would lock the user out of recovery. The CLI test `test_install_watcher_runs_when_config_corrupt` pins this exemption as a HARD invariant — do not remove.

**`cc_watcher.scan_once` is also NOT gated.** Blocking the background CC image-cache watcher during corrupt-config would cause the data loss it exists to prevent (Claude Code rotates images off disk while the watcher is blocked). Only its archive copy of the local sources skips (plan D9): `backend/write_gate.py:run_archive_syncs` logs one WARNING line per pass, and image capture and the drift pass still run.

## Host-header guard (DNS rebinding)

The server listens on localhost, but any web page can make its own domain
resolve to 127.0.0.1 (DNS rebinding). Its requests are then same-origin, so
the browser sends no CORS preflight, and the page can read every response
and call every route. A probe in the PR #6 review (2026-10-19) read
`/api/conversations` and `/api/account`, and stopped the server.

- **The guard:** `backend/host_guard.py` refuses (400) every request whose
  Host is not `localhost`, `127.0.0.1`, or `::1`. It is the outermost
  middleware; a test pins that.
- **Extra names:** `CLAUDE_EXPLORER_ALLOWED_HOSTS` (comma-separated). The
  root `conftest.py` adds the test-client names `testserver` and `test`.
- **`serve --host <network address>`** sets that variable to `*` and prints
  a warning, because the user chose to expose the server.
- **No CORS.** Do not add `CORSMiddleware` back. The web page calls `/api`
  on its own origin, and the Vite dev server proxies `/api`. CORS for
  `localhost:5173` let any project's dev server read the archive.
- **A new state-changing route** follows `POST /api/shutdown`: POST only, a
  custom header (which needs a preflight that the server never answers), and
  an Origin check against the guard's allowlist, never against Host.
