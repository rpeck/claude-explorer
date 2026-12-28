# Archive, machines, and the cloud-sync gate

Root [AGENTS.md](../../AGENTS.md) has the rules that every change follows, the
Guiding Principles first. This file has the details: how the archive keeps a
copy of each local session, how sessions move between machines, and which
gate every writer checks.

## Keep all history: the copy of local sessions and other machines

Guiding Principle 2 ("Keep all history, even when Claude removes it") in
practice:

- **Claude Code and local Cowork sessions (#92, 2026-11-27):** the copy
  pass mirrors `~/.claude/projects` into
  `<data_dir>/machines/<machine_id>/claude-code/projects/` and the local
  Cowork root into `.../machines/<machine_id>/cowork/`
  (`backend/archive_sync.py:sync_machine_tree`). It copies the subagent
  files too ([subagent contracts](./subagents.md)). Copy metadata and
  revisions go to the `sync/` folder beside the mirror, so the readers
  read the mirror unchanged.
  - The machine id is a random UUID in `~/.claude-explorer/machine.json`,
    never in `data_dir` and never the host name.
  - The readers read every `machines/*/` folder, live first by uuid. When
    Claude Code deletes a session file, the drift pass deletes the rows of
    the live path and indexes the archive copy.
  - MCP does not copy (a first copy can be gigabytes); Refresh and the
    CLI stop after 20 s, and the watcher copies the rest.
- **Other machines (#92, 2026-11-27):** `backend/machines.py` moves a
  machine's allowed sessions to another archive, on the same
  `machines/<id>/` layout: bundles (`archive export`, `archive import`)
  and the shared sync folder (`shared_archive_dir`, a pass of
  `run_archive_syncs`).
  - Nothing leaves by default: `export-rules.json` starts in mode "off".
  - An import and a pull only add and append. Each machine writes only
    its own folder in the shared folder, which never holds the search
    index and needs its own D13 consent (`allow_writes_in_shared_archive`).
  - Another machine's Codex goes to `machines/<id>/codex/<home_key>/`;
    this machine's stays in `codex/<home_key>/`. Antigravity follows the
    same rule: `machines/<id>/antigravity/<home_key>/` and
    `antigravity/<home_key>/` (issue #170). Antigravity also carries
    `transcripts/<id>.rev-<n>.jsonl` (written once, `_write_once`: the
    stem has a dot), so the receiving archive keeps its own copy state and
    revisions in `<home_key>/.sync/` (`_side_dir`).
  - Antigravity's `raw/<id>.pb` (an older IDE's conversation, G6b) is a
    whole binary file, like a `.json`: the newest bytes replace the
    receiving copy, and the old bytes first go to
    `.sync/raw/<id>.rev-<n>.pb` (`replace_whole` and `add_revision` in
    `backend/archive_sync.py`, by suffix). This machine's own copier
    (`_sync_raw`, G8c) keeps its old bytes the same way, through
    `sync_small_file(side_dir=<home_key>/.sync/raw)`; `.sync/` never leaves. Its signed entry carries `mtime_ns`, so the receiver shows
    the sender's time. `MAX_RAW_BYTES` (128 MiB) caps it. A bigger one is
    skipped with a warning at the export, the import (`_drop_big_raw`),
    and the pull, and never refuses a bundle.
  - No copy state (the `<stem>.meta.json` that `sync_stream` writes; a
    Claude Code `agent-*.meta.json` is session data) leaves a machine: it holds
    the absolute `source_path`, a home path with the user name.
    `valid_relpath` refuses it in a bundle and in the shared folder.
  - The export rules name a source by its descriptor's `machine_folder`
    (`claude-code`, `cowork`, `codex`, `antigravity`), which is also its
    folder in `machines/<id>/`. `machines.PARTS` lists the same names, and
    a test checks that they agree.
  - **Signed data (D2, `backend/machine_keys.py`):** each machine signs
    its bundles (`signature.json`) and its shared folder
    (one `signed-manifest.json`, which holds the list and its signature),
    and unsigned or older signed data is refused. The rollback times (per
    machine, kind, and key) live in `~/.claude-explorer/machine-times.json`.
    A push signs `sha256(local source[:copied length])`, never the bytes
    in the shared folder. `MAX_SIGNED_LIST_BYTES` (16 MiB) caps
    `signed-manifest.json`; `MAX_MANIFEST_BYTES` stays for bundles.
    The private key is `~/.claude-explorer/machine-key.pem` (0600), and
    the keys of the other machines are in
    `~/.claude-explorer/machine-keys.json`. Neither file may go into
    `data_dir`, a bundle, or the shared folder, and the private key never
    goes into a log, an exception message, the API, or MCP. Keep the
    `cryptography` imports inside functions (the MCP closure).
  - Tests never see this Mac's machine id: the root `conftest.py` gives a
    test that keeps the real home a temporary identity file.

## The archive copy and the cloud-sync gate

Every caller copies the local sources into the archive through
`backend/write_gate.py:run_archive_syncs(store, reason, lock_timeout_s)`
(PLANS/2026.11.18-codex-source.md §4.3). It checks two gates in order,
corrupt config and then cloud sync, and then calls each adapter's
`archive_sync` in registry order.

- **Callers and their lock wait:**
  - **Watcher** (`_event_drift_pass`, the backstop `_backstop_drift_pass`): no wait, inside the drift single-flight. A busy lock calls `_schedule_drift`, so the copy runs again after the debounce.
  - **Refresh, `/fetch/start`:** up to 60 s in a worker thread, before the capture. A busy lock sends a `progress` frame with `phase: "codex"`, and the fetch continues.
  - **`claude-explorer fetch`:** up to 60 s, before the credentials load.
  - **MCP:** no wait, inline, at most once per debounce interval; a busy lock gives `sync_pending: true`.
- **`write_gate.py` stays MCP-safe:** it imports neither `backend.cc_watcher`, `backend.deps`, nor a router.
- **Watch roots:** the watcher starts one observer per `WatchRoot` of each adapter and matches its patterns. A root with `create=False` (another tool's home) is never created; a missing one gets its watch after a later backstop scan. The Cowork root also matches the session sidecar `local_*.json`.
- **Long paths on Windows:** a new file operation under the archive (or anywhere under the data folder) gives its path through `backend/long_paths.py:fs_path` (`open`, `os.stat`, `os.replace`, `mkdir`, `listdir`, `shutil`). It lists a folder with `long_paths.iterdir`, `glob`, or `walk`, and checks containment with `real_path` or `is_inside`.
  - Never store or show an `fs_path` result. The UI, the API, MCP, the search index, and cache keys keep the normal form.
  - Without the `\\?\` prefix, Windows with `LongPathsEnabled` = 0 refuses a path over 259 characters, and the copy of a long session is lost.

**Cloud-sync gate (plan D13).** No Explorer writer puts data into a folder that a cloud client syncs until the user opts in. `write_gate.cloud_sync_block(settings)` returns `(provider, folder)` while the gate is closed.

- **Detection:** `backend/cloud_sync.py`, on `data_dir`, the search index file, and `cc-images/`. It fails closed.
- **Opt-in:** `allow_writes_in_cloud_sync` in `config.json` must equal the resolved `data_dir`. `POST /api/write-consent/cloud-sync` (`backend/routers/write_consent.py`) writes it, with the `shutdown` route's header and Origin rules and the corrupt-config gate.
- **While closed:**
  - The fetch routes return 409 before any network call; the CLI `fetch` refuses. The preferences `PUT` and `PATCH` also return 409 (`write_consent.refuse_if_cloud_sync_gate`, after the corrupt-config dependency).
  - The MCP outline cache (`cache.v2.db`) is built in memory.
  - The archive copy skips.
  - `get_search_index()` and `get_summary_cache()` return `None`.
  - The lifespan creates no data folder and skips the layout migration.
  - New Claude Code images go to `cc_image_cache.pending_dir()`. `scan_once` moves them into `cc-images/` after the opt-in.
- **A new writer** into `data_dir` or its siblings must check `cloud_sync_block` too.
