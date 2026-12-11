# Claude Explorer

## Guiding principles

Two rules from the user (2026-11-14). They apply to every source (Desktop, Claude Code, Cowork local and remote) and to the list, the viewer, search and the MCP tools.

1. **Show every session that has a turn** (a user or an assistant message). Hide only a session with no turns: a 0-byte file, or only metadata or setup events (a remote task that never got a prompt). Never hide a session because a field such as the title is missing; use a fallback. A user control (such as "Show empty sessions") may hide sessions; the default code path must not.
2. **Keep all history, even when Claude removes it.** Claude Code deletes old session files, and the claude.ai API stops listing deleted items; the archive keeps its copy. Never delete or mark an archived session because its source is gone. Every sync adds and updates; it never removes. How the archive copies each source and other machines: [archive contracts](./docs/development/archive-and-machines.md).

## Required workflow

- Read [UX.md](./UX.md) before changing UI behavior and keep it accurate. Write the failing behavior test first, then make it pass.
- All testing guidance starts at [TESTING.md](./TESTING.md). Read its §0 and the task's file in `testing/` before writing, reviewing or reporting on tests. Test-execution integrity is a hard invariant: verify the runner's real exit code, counts and collected files before reporting green.
- **Before committing or reporting work as done, run `uv run python scripts/check.py` until it passes.** It runs the same checks as CI. The pre-commit hook refuses content that no green run covers; never bypass it with `--no-verify`. State failures plainly.
- **Before every public-repository push, read and run the complete [pre-push checklist](./docs/development/pre-push.md).** All 13 steps must be clean or contain only known-OK matches the maintainer has reviewed. This includes an LLM security review, the React Doctor diff gate, and article image/link checks.
- Python: PEP 8 and type hints. TypeScript: strict mode and functional components. Commits: conventional messages, no AI attribution lines.

## Required reading by task

Read the matching reference before changing a subsystem, including when adding a new caller or route. These references preserve the implementation contracts and exceptions.

| Task | Required reference |
|---|---|
| UI behavior and user flows | [UX.md](./UX.md) |
| Tests, CI, fixtures, platform verification | [TESTING.md](./TESTING.md), then its task-specific topic |
| CLI commands, installation, options | [README.md](./README.md), command help, [CONTRIBUTING.md](./CONTRIBUTING.md) |
| MCP imports, versioning, bundle or release packaging | [MCPB contracts](./docs/development/mcpb.md) |
| Watcher, launcher lifecycle, ports, platform libraries | [Watcher, launcher and platform contracts](./docs/development/launchers-and-platforms.md) |
| Capture, fetch, SSE events, remote Cowork, search/index synchronization | [Fetch and search contracts](./docs/development/fetch-and-search.md) |
| Config loading, writer routes, host/Origin protection, CORS | [Configuration and request security](./docs/development/config-and-security.md) |
| Archive copy, other machines, cloud-sync gate, Windows long paths | [Archive and machine contracts](./docs/development/archive-and-machines.md) |
| Subagents (#46) | [Subagent contracts](./docs/development/subagents.md) |
| Static analysis, security hooks, public pushes | [Pre-push checks and tooling](./docs/development/pre-push.md), [SECURITY.md](./SECURITY.md) |
| User-reported performance | The three rules below and [testing/backend-contracts.md](./testing/backend-contracts.md) §5.14 |

## Performance Work

The search-typing-lag investigation established these three invariants. Evidence: [postmortem](./PLANS/POSTMORTEM-search-typing-lag-2026-05-22.md). Protocol: [testing/backend-contracts.md](./testing/backend-contracts.md) §5.14.

1. **No `useContext()` of a churning provider in any list-rendered component (N ≥ 100 rows).** Known churning providers are `SettingsContext`, `SearchPanelContext`, `BookmarksContext` and `useConversationListView`: their value identity changes on keystrokes, toggles or navigation. Context subscriptions bypass `React.memo`. The list-owning parent (`ConversationPage`) reads context once and threads relevant fields as props. Exceptions: dispatch-only contexts with stable function identity and configuration contexts stabilized with `useMemo([])`. React Doctor does not detect this invariant; review it manually.
2. **Memoize every `<Provider value={{...}}>` with `useMemo` and an explicit dependency list.** Inline objects change identity on every render and notify all subscribers. Follow `SearchPanelContext.tsx` and `SettingsContext.tsx`.
3. **For any user-reported "feels slow", the branch's first commit is a measurement commit.** Record one number from PerformanceObserver Long Task total or cProfile wall time on the real corpus, rather than a small synthetic corpus. Every subsequent commit must move that number or be reverted. A re-report after a shipped fix falsifies the diagnosis: re-instrument before adding another fix in the suspected layer. Instrumentation lives in §5.14.

## Cross-cutting safety contracts

These apply even when the change appears outside the named subsystem. Read the matching task reference for the full contract.

### Configuration and request security

- A corrupt config boots in read-only safe mode. Every new writer route must use `_refuse_if_config_corrupt(settings)` or its dependency form and return HTTP 503. Reads remain available; keep the corruption banner persistent and detect a repaired file without restarting.
- `install-watcher` and `cc_watcher.scan_once` are intentionally exempt from that gate. Blocking them prevents recovery or loses images. Only the watcher's archive copy skips, with one warning per pass. Preserve the test that pins the install-watcher exemption.
- Keep `backend/host_guard.py` outermost. It accepts localhost, loopback and explicitly configured hosts. **Do not add CORSMiddleware.** Vite proxies `/api` to the backend.
- New state-changing routes follow `POST /api/shutdown`: POST, a custom header, and an Origin check against the allowlist, never against Host.

### Fetch and search

- Refresh owns capture plus fetch. Capture runs at most once per request; a failed post-capture fetch emits an error instead of retrying indefinitely.
- One concurrency guard covers Refresh, Fetch New/Full Refresh and single-conversation fetch. Clear it when the response ends, including a client leaving before the first chunk.
- Any fetch path reindexes search **before** reporting completion. Its frontend consumer calls `invalidateAfterFetch` so both conversation and search caches become stale.
- Capture/fetch SSE changes update `backend/routers/fetch.py`, `FetchPipelineContext.tsx` and `FetchDialog.tsx` together. Shared text helpers live in `FetchToast.tsx`.
- Every caller reads credentials with `fetcher.credentials.load_credentials` and builds `ClaudeFetcher` arguments with `fetcher_credentials`. Do not duplicate either.
- Remote Cowork is an additional fetch source. Preserve its local-compatible storage shape, workspace identity, incremental event handling and additive failure behavior.
- Search prefers ready FTS5 and falls back to the linear scan on failure. Keep result semantics consistent. Bump `backend/search_index.SCHEMA_VERSION` when its schema changes.
- Preserve all index-update triggers: watched Code/Cowork changes, a drift pass after Desktop fetch, and the watcher's backstop. Failures in one trigger must not disable the others.

### Archive and data files

- Every archive copy goes through `write_gate.run_archive_syncs`: corrupt-config gate, then cloud-sync gate. A new writer into `data_dir` or its siblings checks `cloud_sync_block` too.
- On Windows, file operations under the data folder go through `long_paths` (`fs_path` and its listers). Never store or show that path form.
- Derived files carry their format version in their name (`search-index.v<SCHEMA_VERSION>.sqlite`, `cache.v2.db`). Only the server and the watcher remove old ones.
- Index writes delete by rowid, never `DELETE FROM messages WHERE conv_uuid = ?`. One drift pass runs at a time.

### Watcher and launchers

- The supervised image watcher must run independently of `serve`: Claude Code can rotate uncaptured images during downtime, causing permanent loss. Preserve event-driven watchdog capture plus the configurable backstop poll (600s default).
- A launcher stops only a server it started. Preserve sidebar shutdown's header/Origin checks and clean exits.
- Never use `os.kill(pid, 0)` on Windows; it can terminate the process. Watch its port instead.
- Preserve custom launcher ports across upgrades. Never switch ports automatically: localStorage belongs to the address. Port conflicts give a plain explanation and an exact fix using a port that is free.
- macOS applets use globals for state, redirect all server streams, and re-sign after bundle changes. Watcher/launcher installers refuse transient `uvx` interpreters.

## MCPB bundle and versioning

`scripts/build-mcpb.py` builds the Desktop extension. `scripts/mcpb_import_closure.py` walks eager imports; heavy dependencies can be imported lazily inside function bodies.

**Closure-canary invariant:** never relax `mcp_server/tests/test_mcpb_closure.py`. Fix an import that pulls FastAPI, weasyprint, mitmproxy, watchdog or another forbidden dependency into the MCP path. The bundle stays lightweight (under 1 MB). Its dependencies: `fastmcp`, `pydantic`, `orjson`, `platformdirs`, `portalocker`, and `zstandard` below Python 3.14. Read the [full build contracts](./docs/development/mcpb.md) before changing imports, dynamic module inclusion, manifests, or release wiring.

`mcp_server/__init__.py:__version__` is the single version source for package metadata, MCP serverInfo and the MCPB manifest.

## Development and data

Repository map: `backend/` (FastAPI), `frontend/` (React/TypeScript), `fetcher/` (capture and fetch), `cli/` (commands and launchers), `mcp_server/` (MCP tools), `scripts/` (checks and packaging), `assets/` (bundle assets), and `PLANS/` (implementation plans).

Use `uv` for Python and npm in `frontend/`. `.python-version` pins Python 3.13; a CI job for another Python sets `UV_PYTHON`. Setup and startup commands live in [CONTRIBUTING.md](./CONTRIBUTING.md); user commands and platform installation live in [README.md](./README.md). Follow current command help for options.

The default conversation directory is `~/.claude-explorer/conversations/`. Override it with `CLAUDE_EXPLORER_DATA_DIR` or `{"data_dir": "/path/to/conversations"}` in `~/.claude-explorer/config.json`. Respect corrupt-config safe mode rather than silently writing to a default path.

### PDF Export Dependencies

Read [platform/PDF contracts](./docs/development/launchers-and-platforms.md) and [README.md](./README.md) before changing PDF setup. Tests bootstrap the macOS library path in `backend/tests/conftest.py`; do not hide PDF failures with ignore flags. The live server needs `DYLD_LIBRARY_PATH` set directly because it does not use conftest.

## Pre-push checklist

The complete 13-step checklist, commands, known-OK matches and publication caveats live in [docs/development/pre-push.md](./docs/development/pre-push.md). Reading this summary does not replace running that checklist. Static analysis complements the security/hygiene scan.

`npm run lint:react` is informational. The diff gate blocks new errors against main; do not block on pre-existing findings. Read and resolve security-hook warnings rather than overriding them to silence a finding.

## Maintaining these instructions

Keep this root file at or below **12,288 UTF-8 bytes** to leave room in the combined instruction budget. Measure actual bytes after edits and check local links. Keep mandatory gates, cross-cutting safety rules and task-routing links here; put detailed command reference, implementation explanations and incident histories in the linked documents. Preserve exceptions when moving a rule. Do not move excess content into another automatically loaded instruction file.
