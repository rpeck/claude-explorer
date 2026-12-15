# Fetch and search contracts

Read this reference before changing the relevant subsystem. Paths in code spans are relative to the repository root unless stated otherwise. The always-loaded rules live in [AGENTS.md](../../AGENTS.md).

## `claude-explorer capture`

The options and the platform commands are in [README.md](../../README.md#step-1-capture-your-session-cookie).

- **Default (browser):** `fetcher/playwright_capture.py` opens a Chromium
  window. After you log in, it reads the `sessionKey` cookie and the orgs.
- **`--proxy` (mitmproxy):** starts mitmproxy with the addon
  `fetcher/mitmproxy_addon.py`. `cli/main.py` finds the addon through its
  module, not through a path next to `cli/`. From v1.0.0 to v1.1.9 the path
  named `cli/mitmproxy_addon.py`, which does not exist. mitmproxy stopped at
  once with "No such script", and `--proxy` failed every time.

## `claude-explorer reindex-search` (manual override only)

Force a rebuild of the SQLite FTS5 search index at
`~/.claude-explorer/search-index.v<SCHEMA_VERSION>.sqlite`. **You should not need this in
normal operation:** the index is built automatically at backend startup
(non-blocking lifespan task) and kept in sync by the same watcher
loop that handles CC images (event-driven via `watchdog`, with a
600s backstop poll). Use only when:

- the index file got corrupted (delete it, then run this);
- you want a known-fresh full rebuild;
- a future schema bump requires manual rebuild without restarting `serve`.

```bash
# Default: full DROP + rebuild from scratch.
uv run claude-explorer reindex-search

# Drift-only pass (re-index only files whose mtime changed since last index).
uv run claude-explorer reindex-search --drift
```

**How search works in the running server:**

- `backend/search_index.py` owns the SQLite FTS5 schema, lifecycle,
  and queries. Singleton via `get_search_index()`; returns `None` on
  sqlite3 builds without FTS5.
- `backend/search.py:search_conversations` is a dispatcher: prefer
  the FTS5 fast path when `idx.is_ready()`, fall back to the
  linear-scan code on any failure (initial build still running, FTS5
  unavailable, sqlite3 error). Search never goes "down".
- Architecture is **Scatter-Gather**: FTS5 returns `(conv_uuid,
  message_uuid)` pairs; the existing Python `create_snippet`/sort
  code runs on the matched conversations only (warm via FileCache).
  Result: byte-for-byte identical `SearchResult` shape to the linear
  path for whole-word queries.
- Three triggers keep the index current. Failures in each are isolated.
  - **Claude Code and Cowork sessions:** `watchdog` events on
    `~/.claude/projects` and the Cowork root start a debounced drift pass.
  - **Desktop conversations:** every fetch route runs the drift pass
    before it reports success (`_reindex_search_after_fetch` in
    `backend/routers/fetch.py`). The watcher does not observe the Desktop
    conversations directory.
  - **Backstop:** `backend/cc_watcher.py:scan_once` runs the drift pass
    once per backstop scan (600s default). It catches anything the other
    two missed.

**Read connections close when their thread ends.** `SearchIndex` and
`SummaryCache` open one SQLite read connection per thread through
`backend/sqlite_read_conns.py`. Each event-driven drift pass runs on a new
`threading.Timer` thread, and anyio workers end after 10 s idle.

- Never keep a per-thread connection open past its thread. Before
  2026-11-08 a registry kept them until `close()`. The supervised watcher
  then held 1262 connections after 46 days, and every drift pass failed
  with `Too many open files`, so the index lagged by days (issue #33).
- `backend/tests/test_read_conn_thread_leak.py` pins this: it counts the
  open file descriptors on the index file (on Windows, all the handles of
  the process).

**At most one drift pass runs at a time, and a delete never scans
`messages`.** On 2026-11-11 the restarted watcher still went from 4 to 146
descriptors on the index in 11 minutes, by two causes together:

- **A delete by `conv_uuid` read every row.** `conv_uuid` is an UNINDEXED
  FTS5 column, which FTS5 cannot index, so each upsert scanned all 393,517
  rows (8.9 s cold) while it held the write lock.
  - Writes now find a conversation's rows in the `message_rowids` map and
    delete them by rowid.
  - Never write `DELETE FROM messages WHERE conv_uuid = ?`; use
    `SearchIndex._delete_messages_of`.
  - The map is additive, with no `SCHEMA_VERSION` bump. Code from before
    it ignores the map, and `_sync_message_rowids` rebuilds the map when
    such code changed `messages`.
- **Drift passes overlapped.** Each event during a slow pass started one
  more pass on a new Timer thread, and each waited for the write lock
  with an open read connection.
  - `_run_drift_single_flight` (`backend/cc_watcher.py`) lets one pass
    run. An event or a backstop scan during it makes it run once more.
  - The fetch routes still run their own pass, because `complete` must
    wait for it. The 409 guard allows only one fetch at a time.

**A file that loads as nothing leaves the drift backlog.** On 2026-11-13
six files stayed in the backlog for good, and every pass read them again:
four 0-byte Claude Code sessions and two remote Cowork tasks that hold only
setup events (the task was opened, but no prompt was sent).

- `_note_unloadable` (`backend/search_index.py`) records such a file with its
  mtime and size. The drift scan skips it until one of them changes, and the
  watcher log gets one line for it.
- The record is in memory, one per process. A new version of a reader thus
  reads each such file once again, and the index file gets no rows that an
  older watcher process does not know.
- A file that cannot be opened is not recorded. The readers turn an
  `OSError` into "no entries", so "Too many open files" looks like an empty
  file. The next pass tries again.
- The list and the viewer still hide both kinds: a 0-byte file has no
  entries, and a Cowork session with no turns has nothing to show (D6).

If you change the schema, bump `backend/search_index.SCHEMA_VERSION`.
The next process startup builds a new file on its own.

**A derived file has its format version in its name** (issue #46, P1-35).
Processes of several versions run at once: MCP servers and watchers live for
days. Two versions on one file emptied each other's tables, and search then
answered "no results".

- **Names:** `search-index.v<SCHEMA_VERSION>.sqlite` (search index and
  summary cache; only `search_index.index_path` names it) and
  `cache.v2.db` (MCP outline cache; `_db_path` in `mcp_server/server.py`).
  A new form of the outline cache's tables needs a new number.
- **Nothing is migrated.** The new file is built as on a first start, and
  search uses the linear scan until it is ready.
  - The server and the watcher can both build it. `upsert_conversation`
    with `skip_if_current` writes each file once.
  - A build stops below 200 MB of free disk space (`MIN_FREE_BYTES`) or on
    a full disk, and leaves the index not ready. A partial index must not
    answer.
- **Old files:** `backend/old_derived_files.py` removes `search-index.sqlite`,
  other `search-index.v<N>.sqlite`, and `cache.db`, each with its `-wal` and
  `-shm`. The server calls it at start, the watcher at each scan; MCP never does.
  - It removes a set of three only when none changed for 7 days, all are
    regular files, and the database holds Explorer's tables (a `cache.db`
    beside a custom data folder can belong to another program). A `-wal` or
    `-shm` without its database goes only with the index's own name.
  - It removes nothing in safe mode or while the cloud-sync gate is closed.

## Web UI Refresh button (Build-9)

The sidebar **Refresh** button owns the full pipeline — capture + fetch — so the user never has to drop to the CLI to re-capture credentials.

- **Endpoint:** `GET /api/fetch/refresh?incremental=true` (SSE).
- **Behavior:** if `~/.claude-explorer/credentials.json` is missing OR the fetch returns `401`/`403`/`cf-mitigated`, the backend invokes `fetcher.playwright_capture.capture_credentials` in-process. On success it persists creds (atomic write, `0o600`) and continues with an incremental fetch automatically.
- **Capture is run at most once per request.** A post-capture fetch that still 401s emits a final `error` event — no retry loop.
- **Concurrency:** one module-level flag, `_refresh_in_progress`, guards `/fetch/refresh`, `/fetch/start`, and `POST /fetch/conversation/<uuid>` (single-conversation re-fetch). A second fetch of any kind returns `409 Conflict`. Frontend disables the button while running, so 409 is defense-in-depth.
  - The route sets the flag. `_FetchStreamResponse` clears it when the response ends, also when the client leaves before the first chunk. A `finally` in the stream alone left the flag set in that case, and every later fetch got 409.
- **SSE event types:** `capture_start`, `capture_waiting_login` (heartbeat every 25s during the 5-min login wait), `capture_done`, `capture_error`, plus the existing `start`, `progress`, `complete`, `error`.
- **Manual override:** the Details modal's "Full Refresh" and "Fetch New" buttons still hit `/fetch/start` directly with no auto-capture.
- **Search is current at `complete`.** The backend re-indexes search before it emits `complete`. The frontend then calls `invalidateAfterFetch` (`frontend/src/lib/queryClient.ts`), which marks both the conversations and the search caches stale. A new fetch site must do both, or the Search Pane shows pre-fetch results.

**Remote Cowork tasks are a second fetch source.** Cowork tasks that run in
Anthropic's cloud are not chat conversations: `chat_conversations` never lists
them, and nothing lands in Claude Desktop's local `local-agent-mode-sessions/`.
An account that only runs tasks used to "fetch" 0 conversations. Every fetch
path (Refresh, `/fetch/start`, `claude-explorer fetch`) now also syncs them
through `fetcher/remote_sessions.py`:

- **API:** `GET https://claude.ai/v1/code/sessions?tags=cowork-remote` and
  `/v1/code/sessions/<id>/events` (newest first, `cursor=<seq>` pages back).
  Both need the `anthropic-beta: ccr-byoc-2025-07-29`, `anthropic-version`,
  and `x-organization-uuid` headers. Recorded from the claude.ai web app with
  Playwright; re-record the same way if the API moves.
- **Storage:** `<data_dir>/cowork-remote/<org>/remote_<id>/audit.jsonl` plus a
  sibling sidecar, in the local Cowork shape, so `backend/cowork_reader.py`,
  the store, and the search index read them unchanged
  (`iter_cowork_session_dirs` / `find_cowork_session_dirs`).
- **Workspace:** a remote task gets `organization_id` from the sidecar
  `organizationId` (the `<org>` directory is the fallback), so the
  workspace filter shows it. A local Cowork session keeps
  `organization_id = None`.
- **Incremental:** a session is skipped when its sidecar records the API's
  `updated_at`; otherwise only events newer than the highest
  `_sequence_num` in `audit.jsonl` are fetched and appended.
- **Additive:** an org without sessions-API access (401/403/404) is skipped;
  any other failure is a `progress` message, never a stream `error`.
- **Tests:** the autouse `_no_remote_cowork_network` fixture (both conftests)
  stubs `RemoteCoworkFetcher._get_json`; `fetcher/tests/ccr_fake.py` is a
  fake of the API with its real paging.

If you change capture or fetch logic, edit `backend/routers/fetch.py` (the `_capture_phase_stream`, `_fetch_phase_stream`, and `refresh_pipeline_stream` async generators) and the two web-page consumers of the stream together — the SSE event schema is shared. The consumers are `frontend/src/contexts/FetchPipelineContext.tsx` (Refresh) and `frontend/src/components/fetch/FetchDialog.tsx` (Fetch New, Full Refresh); `frontend/src/components/fetch/FetchToast.tsx` holds their shared text helpers.

**One credentials loader and one conversion.** Every caller that builds a `ClaudeFetcher` reads the file with `fetcher.credentials.load_credentials` and gets its credential arguments from `fetcher.credentials.fetcher_credentials`: the three fetch routes, `claude-explorer fetch`, and `claude-explorer rehydrate`. Do not write another copy of either.

- Five private copies of the conversion drifted apart. One passed a removed `org_id=` keyword and crashed every `claude-explorer fetch` (issue #1). The routes refused a v2 file without the legacy `org_id` mirror.
- A plain `json.load` copy of the loader in `fetcher/bulk_fetch.py` passed a list or a string on as credentials. `fetch` and the routes then failed with `AttributeError` instead of "run capture".
- Read the primary org from `primary_org_id`. `org_id` is only a legacy mirror that `CredentialsV2` plans to drop. Only the v1 paths in `fetcher/credentials.py` read it.
