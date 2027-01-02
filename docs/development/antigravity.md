# Antigravity source (issue #170)

The user sees Google Antigravity conversations in the list, the viewer,
search, the exports, and the MCP tools, beside the other sources. Explorer
keeps a copy of each conversation, so a conversation that Antigravity deletes
stays. [UX.md](../../UX.md) says what the user sees. The plan is
[PLANS/2026.12.16-antigravity-source.md](../../PLANS/2026.12.16-antigravity-source.md).
This file says where the data is, how each part reads it, and which changes
break something. The always-loaded rules live in [AGENTS.md](../../AGENTS.md).

## The parts

| Part | File | Job |
|---|---|---|
| Homes | `backend/config.py` | `Settings.antigravity_homes` |
| Summary reader | `backend/antigravity/summaries.py` | The rows of `conversation_summaries.db`, through a private copy |
| Copier | `backend/antigravity/copier.py` | One home into `<data_dir>/antigravity/<home_key>/` |
| Step reader | `backend/antigravity/transcript.py` | Step lines into the conversation dict |
| Links | `backend/antigravity/subagents.py` | Subagents, messages, and the graph |
| Adapter | `backend/sources/antigravity.py` | The `SourceAdapter`: list rows, `load`, `find`, the copy pass, the watch roots |
| Report | `cli/antigravity_report.py` | `claude-explorer antigravity-report` |
| Test data | `backend/tests/antigravity_fake.py` | Synthetic homes |

## The homes

Each Antigravity interface writes a home folder. Explorer reads a list of
homes, in order.

- **Defaults** (`default_antigravity_homes`):
  - `~/.gemini/antigravity-cli`: the CLI (`agy`);
  - `~/.gemini/antigravity`: the desktop apps (Antigravity and Antigravity IDE) on macOS and Linux;
  - `~/.gemini/antigravity-ide`: older IDE versions.
- **Precedence:** `CLAUDE_EXPLORER_ANTIGRAVITY_HOMES` (paths separated by
  `os.pathsep`), then `antigravity_homes` in `config.json`, then the
  defaults.
  - `antigravity_homes` must be a non-empty list of non-empty strings.
    Another value logs a warning, and Explorer uses the defaults.
  - The watcher has no shell environment. A user who moves a home puts it
    in `config.json`.
- **A missing home is not an error.** The copy pass skips a home that has no
  `brain/`, no `conversation_summaries.db`, and no `conversations/*.pb`. The
  archive still shows the rows of a home that is gone.
- **The interface of a row comes from its home's folder name**
  (`INTERFACES`): `antigravity-cli` gives "CLI", `antigravity` and
  `antigravity-ide` give "desktop". A custom home with another folder name
  gives no interface, and the badge says "Antigravity".

### What G9 found on each platform

| | macOS | Linux (Ubuntu 24.04 ARM64) | Windows |
|---|---|---|---|
| Versions recorded | CLI 1.5.30 and 1.6.0; Antigravity 2.40.0 and 2.42.0; IDE 2.10.0 | CLI 1.6.7; Antigravity 2.43.1; IDE 2.10.0 | CLI 1.6.5; Antigravity 2.0.11 and 2.43.1; IDE 2.10.0 |
| CLI home | `~/.gemini/antigravity-cli` | `~/.gemini/antigravity-cli` | `%USERPROFILE%\.gemini\antigravity-cli` |
| Desktop apps write | `~/.gemini/antigravity` | `~/.gemini/antigravity` | `%USERPROFILE%\.gemini\antigravity-cli` |
| `app_data_dir` of a desktop conversation | `antigravity` | `antigravity` | `antigravity-cli` |
| Label of a desktop conversation | "Antigravity desktop" | "Antigravity desktop" | "Antigravity CLI" |
| `~/.gemini/antigravity-ide` | Only an `.ide_migration` marker | No conversations | Missing (no folder) |
| `conversation_parents` | The table exists | No table in the CLI database | 0 rows |

- **On Windows, a desktop conversation is labeled "Antigravity CLI".** The
  CLI and both desktop apps write into the CLI home, all with `app_data_dir`
  "antigravity-cli". The files give no way to tell them apart, so Explorer
  does not guess.
- **The desktop home's summary database also lists the CLI's
  conversations,** with `app_data_dir` "antigravity-cli", on macOS and Linux.
  The own-home rule shows each of them once.
- **The parent link worked on all three platforms.** It comes from the
  `invoke_subagent` result and the parent's `subagents/` sidecar.
  `conversation_parents` is empty or missing, so no link depends on it.
- **agy 1.6.x** writes two more kinds of file on every platform:
  `logs/chunks/transcript/00000000.jsonl` and
  `logs/chunks/transcript_full/00000000.jsonl` (today a byte-identical copy
  of the whole log, one chunk per log), and `steps/<n>/output.txt`.
- **agy 1.6.x has a new tool name, `manage_subagents`.** Its arguments are
  not recorded. The reader and the report know it (G7a). It shows as a plain
  tool block.

### Everything else that Antigravity writes

Explorer reads only the files in "The format of a home" below. G9 and the
macOS home also showed the names in this section. They were listed by name
only, and Explorer reads none of them. A new name here needs no code change.

- **Other entries in a home** (the union of what the platforms showed):
  - files: `cli.log`, `installation_id`, `jetski_state.pbtxt` (CLI home),
    `antigravity_state.pbtxt` (desktop home), `last_check.timestamp`,
    `history.jsonl` and `settings.json` (CLI home on macOS),
    `jetbox_summaries_proto.pb` (CLI home) and `agyhub_summaries_proto.pb`
    (desktop home), and `conversation_summaries.db-shm`;
  - folders: `annotations/`, `bin/`, `builtin/`, `cache/`, `crashes/`,
    `daemon/`, `implicit/`, `lib/`, `log/`, `mcp/`, `media_cas/`,
    `persistent_terminals/`, `plugin_cli_shims/`, `plugin_data/`,
    `presence/`, `scratch/`, `sidecar_data/`, and `updater/`.
  - The two `*_summaries_proto.pb` files are at the top of the home. Only a
    `.pb` file in `conversations/` counts as a conversation that Explorer
    cannot read, so these two never make a row.
- **Other folders in `~/.gemini`** (`%USERPROFILE%\.gemini` on Windows):
  - `antigravity-unified-session/`: the sign-in, shared by the CLI and the
    desktop apps. On Windows, an SSH session cannot use it: `agy` over SSH
    asks for a new sign-in, although the desktop session is signed in.
    The G0 recording (agy 1.5.30) instead saw a token file,
    `antigravity-oauth-token-unified`, in the CLI home.
  - `config/`, and on macOS and Windows `sandbox/` (on Windows it held a
    `python/` folder).
  - On macOS and Linux, also `bin/` and `logs/`.
- **Outside `~/.gemini`** (Windows, G9):
  - `%APPDATA%\antigravity\credential-user-scope\`;
  - `%LOCALAPPDATA%\antigravity-updater\`.
- **Where the programs were installed** (the installs of G9; a user's can
  differ):
  - macOS: `/Applications/Antigravity.app` and `/Applications/Antigravity IDE.app`
    (Homebrew casks `antigravity`, `antigravity-ide`); the CLI at
    `~/.local/bin/agy`, installed outside Homebrew (a cask
    `antigravity-cli` also exists).
  - Windows: winget `Google.AntigravityCLI` (the `agy` link in
    `%LOCALAPPDATA%\Microsoft\WinGet\Links\`), `Google.Antigravity`, and
    `Google.AntigravityIDE` (`%LOCALAPPDATA%\Programs\Antigravity IDE\`).
    The desktop app runs an `agy` process, which explains why it writes the
    CLI home.
  - Linux: Google's `linux-arm` `.tar.gz` files, unpacked anywhere (G9 used
    `~/.local/opt/`). The desktop app runs its own `language_server`, not
    `agy`. On Ubuntu 24.04 the two desktop apps needed `--no-sandbox`.
  - The downloads are on `storage.googleapis.com/antigravity-public/` (CLI and
    Antigravity) and `edgedl.me.gvt1.com` (Antigravity IDE), under the same
    build ids as the Homebrew casks.

## The format of a home

No Google document describes these files. The recordings of G0 (CLI), G8a
(desktop apps), and G9 (Windows and Linux) are the source.

```text
<home>/
  conversation_summaries.db            one row per conversation, and its -wal file
  conversations/<id>.db                the steps as protobuf blobs (Explorer never reads it)
  conversations/<id>.pb                an older IDE's conversation with no step log
  brain/<id>/
    *.md, *.md.metadata.json           artifacts, such as implementation_plan.md
    .system_generated/
      logs/transcript_full.jsonl       one JSON object per step, whole
      logs/transcript.jsonl            the same steps; long fields cut
      logs/chunks/transcript{,_full}/  the same logs in chunks (agy 1.6.x)
      steps/<n>/output.txt             the output of a tool step
      subagents/<child id>.json        the parent's record of a subagent
      messages/<message id>.json       a message to this conversation
      messages/read.json               {message id: true}
```

- **A step line** has `step_index`, `type`, `source`, `status`,
  `created_at`, `content`, `thinking`, `model`, `tool_calls` (`name`,
  `args`), `exit_code`, `error`, and `truncated_fields`.
  - `transcript.jsonl` cuts long fields and names them in
    `truncated_fields`. It also writes each tool argument as JSON text.
  - The same `step_index` can show again: a `RUNNING` step becomes `DONE`.
  - A step carries no call id. A result is a `GENERIC` step after the call.
- **The summary database** has one row per conversation. Explorer reads only
  these columns: `conversation_id`, `title`, `preview`, `step_count`,
  `last_modified_time`, `workspace_uris`, `status`, `source`, `project_id`,
  `agent_name`, `parent_conversation_id`, `nesting_depth`, `battle_id`,
  `winning_conversation_id`, and `app_data_dir`. It never reads
  `raw_summary`.
  - A missing column is None. A missing table is a fallback.
  - The `-wal` file can hold tables and rows that the main file does not
    have yet. A copy without it is incomplete.
  - `conversation_parents`, when it has rows, fills an empty
    `parent_conversation_id`.
- **The sidecars:**
  - `subagents/<child>.json`: `conversationId`, `subagentDescriptor`
    (`typeName`, `role`), `state`, and `spawnStepIndex`.
  - `messages/<id>.json`: `sender`, `recipient`, `timestamp`, `priority`,
    `renderDetails.messageTitle`, `hideFromUser`, and `content`.
- **`agy conversations clean <id>`** deletes `conversations/<id>.db` and the
  summary row, and keeps `brain/<id>/`.

## The own-home rule

A summary row belongs to a home only when its `app_data_dir` equals the
home's folder name, or is empty (`summaries.is_own_row`). So a conversation
that two homes' databases list shows once.

- `read_summaries(home)` drops the rows of other homes.
  `read_summaries(home, all_homes=True)` keeps them; only the report uses it.
- **A custom home needs the folder name of the kind that it holds.** A copy
  of the CLI home in a folder with another name matches no row with
  `app_data_dir` "antigravity-cli". Its `brain/` folders still show, with
  fallback values.
- **The same conversation id in two homes:** the archive keeps both copies,
  and the reader shows one (`AntigravityAdapter._newest`). This machine's
  copies win over another machine's. Then the latest summary time wins, then
  the longest step log, then the first home.

## The summary reader

`read_summaries` reads `conversation_summaries.db` only through
`backend/sqlite_private_copy.read_private_copy`, which Codex uses too. SQLite
never gets a path in a home.

- The shared reader copies the database and its `-wal` into a private temp
  folder, checks that the copy is one committed state, and opens the copy.
- Limits: 1 s (`DEADLINE_S`) and 256 MiB (`MAX_BYTES`). The file also holds
  an FTS5 index of every conversation's text, so it can be large.
- A failed read is a fallback: `rows` is None, with one warning that holds
  no path, title, or id. The copier then keeps the archived summary.
- `workspace_uris` becomes `workspaces`, a list of local paths. A `file://`
  URI with a host is skipped.

## The copier and its revisions

The copier is the only part of Explorer that reads a home. It never writes
there. Every other part reads the archive.

```text
<data_dir>/antigravity/<home_key>/
  transcripts/<id>.jsonl          the copy of transcript_full.jsonl, else transcript.jsonl
  transcripts/<id>.meta.json      the copy state (it holds the absolute source path)
  transcripts/<id>.rev-<n>.jsonl  an older copy, after the source diverged
  conversations/<id>.json         the summary snapshot (the conversation file)
  subagents/<id>/<child>.json     the parent's subagents/*.json
  messages/<id>/<msg>.json        the messages/*.json, and read.json
  artifacts/<id>/<name>           brain/<id>/*.md and *.md.metadata.json
  raw/<id>.pb                     conversations/<id>.pb of a conversation with no step log
  .sync/raw/<id>.rev-<n>.pb       the old bytes of raw/<id>.pb
```

- `home_key` is 12 hex characters of the SHA-256 of the home's real path
  (case-folded on macOS and Windows), as for Codex.
- **Callers:** `AntigravityAdapter.archive_sync` runs one locked pass per
  home (`run_locked_pass`). It runs through `write_gate.run_archive_syncs`,
  so the corrupt-config gate and the cloud-sync gate apply. The callers are
  the watcher, Refresh, `/fetch/start`, `claude-explorer fetch`, and MCP (at
  most once per debounce interval), as for Codex.
- **Which conversations:** each `brain/<id>/` folder, each
  `conversations/<id>.pb`, and each own summary row. An id must match
  `ID_RE` (a UUID) before Explorer uses it in a path. Another name counts in
  `skipped_ids`.
- **Containment:** the copier checks each path with `long_paths.is_inside`,
  so it follows no symbolic link out of the home (`skipped_links`). It reads
  no link inside a step.
- **The step log** (`sync_stream`, the Codex copy rules):
  - an unchanged source (size, modification time, path) is not read;
  - a last line with no final newline is not copied, because Antigravity can
    still write it;
  - a source that is a prefix of the copy (a short read) changes nothing;
  - new bytes are appended;
  - a source that diverged (for example a switch from `transcript.jsonl` to
    `transcript_full.jsonl`) makes the old copy `.rev-<n>.jsonl`, and the
    copier writes a new copy;
  - once the archive holds a copy of `transcript_full.jsonl`, the copier never
    switches back to the cut file.
- **The sidecars and artifacts** (`sync_small_file`): the newest bytes replace
  the copy. A source that is gone or empty leaves the copy.
- **A `.pb` file** is copied only when the archive has no step log of the
  conversation. The copy gets the source's modification time. Before a
  changed source replaces it, the old bytes go to `.sync/raw/<id>.rev-<n>.pb`.
  No reader lists `.sync/`, and it never leaves the machine.
- **The snapshot** (`conversations/<id>.json`, `SNAPSHOT_VERSION` 1) holds
  the summary row, the home's folder name, the name of the copied step log,
  `summary_seen_at`, and `raw_file` when a `.pb` copy exists.
  - The archived summary stays when the read fell back or the row is gone.
  - A snapshot with a newer version stays as it is.
- **Not copied:** `conversations/<id>.db`, `logs/chunks/`, `steps/`, and any
  other file.
- **Nothing in the archive is deleted,** also when the source is gone.
- **Watch roots:** one `WatchRoot` per home with `create=False`, so Explorer
  never creates a folder in a home. The patterns are the two step logs,
  `*.json`, `*.md`, `*.pb`, and `conversation_summaries.db*`.

## The reader and the projection version

`AntigravityAdapter.load` reads one snapshot, its step log copy, and its
revisions.

- **`read_steps`** takes the union of the steps of the revisions (oldest
  first) and the copy. For a step that several files hold, the newest file
  wins. Inside one file, a later line wins.
  - A last line with no final newline is ignored.
  - A line that is not a JSON object with an integer `step_index` is a
    damaged line. The conversation gets one notice with the count.
- **`project_conversation`** builds the Codex dict shape, so the store,
  search, the exports, and MCP need no new shape:
  - `USER_INPUT`: a user message with the text inside `<USER_REQUEST>`. The
    `<ADDITIONAL_METADATA>` and `<USER_SETTINGS_CHANGE>` parts stay in the
    message's raw data.
  - `PLANNER_RESPONSE`: an assistant message with its `thinking`, its text,
    its model, and a tool block for each call. A `CANCELED` reply with no
    text says "The reply was canceled."
  - `GENERIC`: a tool result. The results after a reply pair with its calls
    in order, up to the next `USER_INPUT` or `PLANNER_RESPONSE`. An extra
    result is its own block. A call with no result says "No result
    recorded". `ERROR` with an `error` field is an error result.
  - `SYSTEM_MESSAGE` and `CHECKPOINT`: folded notices of the kinds
    `system-message` and `checkpoint`.
  - An unknown step type: a block with the raw step and a warning. An unknown
    tool name: the tool block, marked `unsupported`, and a warning. The header
    counts the warnings.
  - From `transcript.jsonl`, each step with `truncated_fields` gets an
    "incomplete" notice.
- **Message ids** are UUID5 of `<conversation id>/step/<step_index>/<part>`
  in a fixed namespace (`message_uuid`). So an id stays the same when a step
  changes from `RUNNING` to `DONE`.
- **Visibility (guiding principle 1):**
  - A conversation with a step from `USER_EXPLICIT` or `MODEL`, or a step of
    an unknown type, shows.
  - A conversation with only a `.pb` copy shows with the notice "Explorer
    cannot read this conversation's format. Its file is kept in the
    archive."
  - A conversation with no step log and a summary `step_count` above 0 shows
    with the notice "The step log of this conversation is not on disk."
  - Any other conversation is hidden.
- **Fallback values:**
  - Title: the summary title, else the first user text, else the summary
    preview (for a row with a notice), else a subagent's role, else
    "Antigravity conversation <first 8 of the id>".
  - Project: the first workspace of the summary row, else the first
    `@[<path>]` mention in the first user message.
  - Times: the steps' times, else the summary's `last_modified_time`, else
    the modification time of the `.pb` copy.
- **Caches:** the list row cache (`_row_key`) and `cache_token` change when
  the snapshot, the step log copy, or a sidecar folder changes.
  `cache_token` keys the detail cache. It also holds the revision names and
  `tree_token`, which changes when any conversation's row can change.
  `tree_token` also keys the subagent graph cache.
  - `tree_token` and the row keys of `list_rows` come from one stamp scan
    (`_stamps`): one `os.scandir` per archive folder, which stats only the
    entries that exist. `_row_key_from` builds a row key from that scan, and
    a test pins that it equals `_row_key`.
  - G7a measured it on 2,000 synthetic conversations: `list_rows` (warm),
    `cache_token`, and `tree_token` went from about 140, 84, and 79 ms to 64,
    36, and 31 ms. Before, each `tree_token` made about 8,000 `Path.stat`
    calls, half of them on sidecar folders that did not exist.
- **Search:** the conversation file is the snapshot, and the step log copy
  is its sidecar (`search_index._cowork_sidecar_mtime`). For Antigravity,
  that stamp is the sum of the modification times of the step log copy and
  the `subagents/<id>/` and `messages/<id>/` folders (G7a). So the drift pass
  reads a conversation again when the snapshot, the step log, or a sidecar
  folder changes. A message that only a sidecar holds changes no step log,
  and before G7a it never reached the index.
- **`ANTIGRAVITY_PROJECTION_VERSION`** (`backend/sources/antigravity.py`)
  goes into the index's `source_projection_versions` table. A new value
  marks every Antigravity file stale, and the drift pass reads it again.
  - 2 (G8b): the rows of conversations that Explorer cannot read.
  - 3 (G5): received messages, the `peer_ref` of send blocks, and the
    messages that only a sidecar holds.
  - Bump it when `load` gives other output for the same files.

## Subagents and messages

[subagents.md](./subagents.md) has the evidence rules that all sources share.
For Antigravity:

- **A subagent is a conversation of its own,** and a row of the list, as a
  Codex thread. `link_rows` sets `parent_uuid` and the descendant counts from
  the list rows only.
- **The parent, in order** (`link_parents`): the `conversationId` in the
  parent's `invoke_subagent` result, else the parent's archived
  `subagents/<child>.json`, else the child's `parent_conversation_id`. The
  first kind of evidence that names a parent decides. Two parents, a
  self-link, a parent that is no row, or a cycle give no link.
- **The call:** a call whose result names the child is an exact link. A call
  whose result names no child gets the sidecar child of the same `Role`, only
  when one call and one child have that role.
- **The name of a child** with no title and no user text is its role: the
  call's `Role`, else the sidecar's role.
- **The outcome** (G7a): a child with an exact call link is "completed" when
  it sent a message to its parent (`ag_sent_to`) or its parent received one
  from it (`ag_heard_from`, from a step or a sidecar). Otherwise it is
  "launched; completion not observed". A child with no exact call link has
  no invocation, so no outcome. A report that arrives later changes the
  outcome with no cache clear, because the row key and `tree_token` stamp
  the sidecar folders.
- **Messages (#91):** a `send_message` call and the task of an
  `invoke_subagent` call reach the receiver as a `SYSTEM_MESSAGE` step and as
  a `messages/` sidecar. Both ends build the same key from the sender, the
  receiver, and the text (`peer_key`), so `backend.cc_peer_messages` links
  them.
  - A message in a step and in a sidecar shows once.
  - A message that only a sidecar holds goes in at its time.
  - A message with `hideFromUser`, or from a sender that is no conversation
    id, stays a folded `system-message` notice.
- **Battle mode** (`battle_id`, `winning_conversation_id`) is not built. No
  recording shows the columns with a value.

## Other machines

`backend/machines.py` moves Antigravity conversations like Claude Code and
Codex sessions. The source name in the export rules is `antigravity`.
[archive-and-machines.md](./archive-and-machines.md) has the rules, and
[UX.md](../../UX.md) §21 says which files go.

- This machine's copies are in `antigravity/<home_key>/`. Another machine's
  copies go to `machines/<id>/antigravity/<home_key>/`.
- The copy state (`<id>.meta.json`) and the artifacts stay on this machine.
  The copy state holds the absolute home path.
- `_valid_antigravity` names the paths that a bundle or the shared folder may
  hold. A new archive folder needs an entry there.

## The report

`claude-explorer antigravity-report` (`--json` for JSON) prints counts about
each configured home. A user pastes it into a public issue, so it holds no
message text, path, title, or id.

- A home is named by its index in `Settings.antigravity_homes`.
- Per home: the `brain/` folders, the conversation databases, the
  conversations with only a `.pb` file, the summary database size, the lines
  of each step log, the step types, sources, and statuses, the tool names,
  the sidecar files, and the summary rows (this home, other homes, without a
  `brain/` folder, with a parent).
- **The chunk counts** (report version 4, G7a), per home, each conversation
  once per key:
  - `conversations`: it has files in `logs/chunks/`;
  - `more_than_one_chunk`: one chunk folder (`chunks/transcript_full/` or
    `chunks/transcript/`) holds more than one file;
  - `more_lines_than_whole_log`: a chunk folder holds more lines than its
    whole log, when that log exists;
  - `no_whole_log`: it has chunks, but neither whole log.
  - The reader does not read the chunks. Today each chunk is a byte-identical
    copy of its log. A count above 0 in the last three keys means that a new
    agy version depends on the chunks, and the reader must change.
- A value from a file becomes a key only when it is a known value. Any other
  value counts as "other". `manage_subagents` is a known tool name.
- It reads the summary database through the same private copy, and it writes
  nothing.

## Rules for a change

- **Never open a file in a home with SQLite.** Use `read_summaries`.
- **Never write into a home.** Every `WatchRoot` of a home has
  `create=False`.
- **Check an id with `ID_RE`** before it goes into a path.
- **Bump `ANTIGRAVITY_PROJECTION_VERSION`** when the reader's output changes.
- **Keep the MCP closure small.** The `backend/antigravity/` modules import
  only the standard library, `orjson`, and `backend` modules that the bundle
  has ([mcpb.md](./mcpb.md)).
- **Tests use synthetic homes only.** `backend/tests/antigravity_fake.py`
  builds a CLI home and a desktop home. The autouse fixture
  `_isolate_antigravity_homes` in the root `conftest.py` points
  `CLAUDE_EXPLORER_ANTIGRAVITY_HOMES` at an empty temp folder, so no test
  reads the real `~/.gemini`.
