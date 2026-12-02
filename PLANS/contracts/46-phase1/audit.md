# Issue #46 Phase 1, P1-00: call-site audit and record-shape check

- **Date:** 2026-12-01.
- **Plan:** `PLANS/2026.11.29-subagent-viewer-phase1-on-main.md` (§3 P1-00, §8, §9).
- **Tree:** `ec42543a` (`origin/main`). The plan's base was `9e6d9a55`; three commits came between (1.3.0, #125, #126). Line numbers below are at `ec42543a`.
- **Sources of evidence:**
  - this repository (file:line);
  - the public `openai/codex` source at tag `rust-v0.170.0` (paths are under `codex-rs/`; URL form `https://github.com/openai/codex/blob/rust-v0.170.0/codex-rs/<path>#L<n>`);
  - the Claude Code 2.1.331 CLI: `claude --help`, and the strings of its bundle (`@anthropic-ai/claude-code/bin/claude.exe`);
  - shape-only counts from `~/.claude/projects` and from the Cowork folder `~/Library/Application Support/Claude/local-agent-mode-sessions`.
- **Data rules held:** nothing under `~/.codex` was read. No value (text, path, id, title) from real data is in this file: only key names, types, counts, and byte sizes.

## Summary

| Question | Answer |
|---|---|
| Notification card owner | `MessageBubble.tsx:239-245` picks the row; `NoticeRow.tsx:13` renders it. |
| `#tool-<id>` anchor | **Does not exist.** The only anchor is `data-message-uuid` on the message. P1-17 must add a tool anchor and a reveal that works with Show Tools off. |
| Graph refresh after `?resolve=` | **No owner yet.** No graph route, hook, or query key exists. P1-14 owns it (new `useSubagentGraph.ts` plus a `queryKeys` entry). |
| Codex subagent kinds | `review`, `compact`, `thread_spawn{...}`, `memory_consolidation`, `other(<label>)` (guardian uses `other("guardian")`). |
| Codex fork | `session_meta.forked_from_id` (+ `forked_from_ordinal_exclusive` = fork point). A spawned child with copied history has `forked_from_id` too. |
| Review or compact thread to its session | Top-level `session_meta.parent_thread_id` (the spawning thread) and `session_meta.session_id` (the root thread). The repo's fixture has neither. |
| Claude Code fork record | **Yes, in the format:** every copied record gets `forkedFrom: {sessionId, messageUuid}`. **No, in the corpus:** 0 of 6,997 `.jsonl` files have one. |
| `continued-in` | `{type, sessionId, timestamp, continuedInSessionId}`; 3 of 3,976 session files. |
| Workflow agent ids unique across runs | Yes: 0 of 273 ids appear in more than one run. |
| Internal runs | 30 `acompact-*` (32,658,382 bytes) and 5 `aside_question-*` (2,476,314 bytes); 0 in the legacy layout. |
| Cowork subagents | Yes, in two forms: inline rows with `parent_tool_use_id` in `audit.jsonl`, and Claude Code transcripts under `local_<id>/.claude/projects/.../subagents/`. |

**Support matrix**

| Evidence | Claude Code | Codex | Cowork |
|---|---|---|---|
| Fork record in the format | yes (`forkedFrom` on every copied record) | yes (`forked_from_id`) | not checked (no fork command seen) |
| Fork record in the real corpus | no (0 files) | not checked (no real data read) | not checked |
| `continued-in` record | yes (3 files) | no such record | no |
| Subagents | yes | yes (`thread_spawn`) | yes (inline, plus inner transcripts) |

## 1. Owners in the frontend

### 1.1 The notification card site

- **Owner: `MessageBubble.tsx`, which picks the row; `NoticeRow.tsx` renders it.**
  - `frontend/src/components/message/MessageBubble.tsx:238-245`: `if (message.notice_kind)` wraps `<NoticeRow kind={message.notice_kind} text={message.text} />` in the `data-message-uuid` div. It is the only call site (`MessageBubble.tsx:8`).
  - `frontend/src/components/message/NoticeRow.tsx:13-29`: a folded row with a label from `NOTICE_LABELS[kind]`; it receives only `kind` and `text`.
- **The backend side:** `backend/cc_message_transforms.py:415` lists `task-notification` among `_NOTICE_TAGS`; `_classify_shell_and_notice_rows` (`:448`) strips the tags at `:466` (`_TAG_RE.sub`). `NoticeKind` is `frontend/src/lib/types.ts:450`.
- **For P1-16:** `MessageBubble.tsx` must choose the card when `task_notification` is present, before the `notice_kind` branch, because `NoticeRow` gets no message object.

### 1.2 The `#tool-<id>` anchor and the reveal of a hidden tool

- **No `#tool-<id>` anchor exists on `main`.** A search for `tool-${`, `#tool-`, and a tool `id=` finds none (the only `tool-` id is the `data-testid="tool-from-code-mode"` badge, `blocks/ToolBlocks.tsx:66`). `ToolUseBlock` (`blocks/ToolBlocks.tsx:24`) has no id attribute.
- **What does exist, at message level:**
  - The anchor: `data-message-uuid` on every bubble wrapper (`MessageBubble.tsx:233, 241, 248, 263`) and on `CompactMarker.tsx:67`.
  - The URL: `?highlight=<uuid>` or `?m=<uuid>` (`routes/ConversationPage.tsx:43`).
  - The scroll: `hooks/useScrollToHighlight.ts` (virtualizer `scrollToIndex`, then a rAF poll for `[data-message-uuid="..."]` at `:143`, a ring flash, then URL cleanup at `:99-103` and `:178-184`).
- **The reveal of a hidden tool is search-only.**
  - `components/search/toolReveal.ts:23` `revealedToolBlockIndexes(message, query)` picks the tool blocks that hold the search match.
  - `MessageBubble.tsx:156-159` calls it only when `showToolCalls` is true (since #84). `ContentBlockRenderer.tsx:111` and `:125` render a tool block when `showToolCalls || revealed`.
  - So with Show Tools off (the default, `SettingsContext.tsx:146`), nothing can reveal a tool block; with it on, the block is already visible.
- **Owner for P1-17:** the anchor file is `blocks/ToolBlocks.tsx` (`ToolUseBlock` gets `data-tool-use-id`), plus `toolReveal.ts` and `MessageBubble.tsx` for a reveal keyed on a tool-use id that works with Show Tools off, plus `useScrollToHighlight.ts` for the scroll. The message uuid of the call is needed to bring the row into the virtualizer, so the link should carry it (for example `?highlight=<message uuid>&tool=<toolUseId>`), not a bare hash.

### 1.3 The graph refresh after `?resolve=`

- **No owner on `main`:** no `GET /{uuid}/subagents` route, no `useSubagentGraph` hook, and no query key for a subagent graph (`lib/queryClient.ts:58-97`).
- **The nearest pattern:** `components/messages/MessagesTab.tsx:53-58` uses an inline key `['peers', center, hops, subagents]`, outside the `queryKeys` factory.
- **A trap:** `invalidateAfterFetch` (`lib/queryClient.ts:107-111`) invalidates `['conversations']`, `['search']`, and the account. It misses a key that does not start with `['conversations']`, as the peers key shows.
- **Owner for P1-14:** `frontend/src/hooks/useSubagentGraph.ts` (new) and `lib/queryClient.ts`.
  - Put the graph key under the session's detail key (as `queryKeys.conversations.agent` does at `:66-67`), so fetch invalidation covers it.
  - Write the `?resolve=` response into the same key with `setQueryData`, so the Tree, the Graph, and the breadcrumb (P1-17) read one copy.

## 2. Codex record shapes (public source and repo fixtures only)

### 2.1 `source` and `thread_source`

- **`SessionSource`** (`protocol/src/protocol.rs:3208-3219`), serialized lowercase: `cli`, `vscode`, `exec`, `mcp`, `custom(<s>)`, `internal(<InternalSessionSource>)`, `subagent(<SubAgentSource>)`, and `unknown` for anything else.
- **`SubAgentSource`** (`protocol.rs:3290-3305`), snake_case, so `source` looks like:

| Kind | `session_meta.source` | `thread_source` | Created in v0.170.0 by |
|---|---|---|---|
| `review` | `{"subagent": "review"}` | `"subagent"` | `/review`: `core/src/tasks/review.rs:135` through `core/src/codex_delegate.rs:53` |
| `compact` | `{"subagent": "compact"}` | — | **no constructor in `core`**; only matches (`core/src/responses_metadata.rs:479`, `codex-api/src/requests/headers.rs:42`) and a cloud wire decode (`cloud-client/src/activation.rs:484`) |
| `thread_spawn` | `{"subagent": {"thread_spawn": {"parent_thread_id", "depth", "agent_path", "agent_nickname", "agent_role"}}}` | `"subagent"` | `core/src/thread_spawn.rs:164-170`; `core/src/agent/host/spawn.rs:68-70` |
| `memory_consolidation` | `{"subagent": "memory_consolidation"}` or `{"internal": "memory_consolidation"}` | `"memory_consolidation"` | `protocol.rs:3282-3286`, `:3303`; `core/src/client.rs:609-610` |
| `other` | `{"subagent": {"other": "<label>"}}` | depends | the guardian reviewer uses `other("guardian")` or `internal("guardian")` (`ext/guardian-reviewer/src/session.rs:8-16`), with `thread_source = "guardian_review"` (`core/src/codex_delegate.rs:139-143`) |

- **`ThreadSource`** (`protocol.rs:3225-3277`): `user`, `subagent`, `guardian_review`, `memory_consolidation`, or any other string (`Feature`).
- **Codex compaction is inline:** a `compacted` record (`CompactedItem`, `history/src/lib.rs:321`) in the same rollout, as the repo already models (`backend/tests/test_codex_history.py:27-28`).

### 2.2 Fork, spawned subagent, and the top-level `parent_thread_id` (council H5)

`SessionMeta` (`protocol.rs:3505-3580`) has three link fields, all written by the rollout recorder at creation (`rollout/src/recorder.rs:972-980`):

| Field | Meaning | Line |
|---|---|---|
| `session_id` | "equal to the root thread's ID" | `protocol.rs:3515-3516` |
| `forked_from_id` | the thread whose history was copied | `protocol.rs:3519` |
| `forked_from_ordinal_exclusive` | the fork point (exclusive ordinal in the parent) | `protocol.rs:3524-3526` |
| `parent_thread_id` | the thread that spawned this one | `protocol.rs:3528` |

- **A user fork:** `forked_from_id` set; no `source.subagent`. The fork point is `forked_from_ordinal_exclusive` or `history_base.end_ordinal_exclusive` (`core/src/session/session.rs:917-945`).
- **A spawned subagent:** `source.subagent.thread_spawn.parent_thread_id`.
  - **It can also have `forked_from_id`.** With `fork_turns = "all"` (v2) or `fork_context = true` (v1), the child starts from `InitialHistory::Forked` (`core/src/agent/host/spawn.rs:53-58`, `core/src/agent/control/spawn.rs:833-847`, `core/src/agent/history.rs:270`). `forked_from_id()` then returns the parent's id (`history/src/lib.rs:441-444`), and the session stores it (`session.rs:917-920`). `spawn_legacy_subagent` passes it directly (`core/src/thread_manager.rs:1499-1530`). The repo already strips that copied prefix (`backend/codex/projection.py:735-745`, `_own_start`).
- **The top-level `parent_thread_id` is not an old format.** It is current in v0.170.0. Every delegate thread (review, guardian) sets it to the spawning thread (`core/src/codex_delegate.rs:138`). Internal sessions set it too (`core/src/thread_manager.rs:1475`).
- **The repo merges all three** into one `parent_uuid` (`backend/codex/history.py:76-88`: `forked_from_id`, then top-level `parent_thread_id`, then `thread_spawn.parent_thread_id`). The state-file fallback reads any nested `parent_thread_id` in `source` (`backend/codex/identity.py:78-89`, `:152-155`). The repo never reads `session_id`.

**Classification rule that fits v0.170.0** (replaces the H5 wording; see §6, items 5 and 6):

1. `source.subagent.thread_spawn` present → **subagent** (caller = `thread_spawn.parent_thread_id`), even when `forked_from_id` is also set.
2. Else `source.subagent` is `review`, `compact`, `memory_consolidation`, or `other` → **that kind**, linked to `parent_thread_id` (top level) when present, else to `session_id` when it differs from `id`, else unlinked.
3. Else `forked_from_id` present → **fork**.
4. Else a parent only from the state file → unclassified, as H5 says.

### 2.3 What ties a review or compact thread to its session (council H1)

- **In v0.170.0:** the top-level `parent_thread_id` (the spawning thread, `codex_delegate.rs:138`) and `session_id` (the root, `session.rs:1050-1064`). Old subagent rollouts "synthesized session_id from their own thread ID" (`session.rs:1050`), so `session_id == id` means no link.
- **In the repo's fixture:** nothing. `backend/tests/codex_fake.py:736` (`{"subagent": "review"}`) and `:752-756` write the guardian thread with `thread_source = "guardian_review"`, no `parent_thread_id`, and `session_id` equal to its own id (`codex_fake.py:112`). `test_codex_history.py:344-346` pins "no parent". That shape mixes the `/review` source with the guardian's `thread_source`. v0.170.0 writes neither combination.
- **Compact threads:** none are created locally in v0.170.0 (§2.1), so no record was found for them.

## 3. Claude Code forks and `continued-in`

### 3.1 The CLI (2.1.331)

- `claude --help`: `--fork-session`: "When resuming, create a new session ID instead of reusing the original (use with --resume or --continue)".
- Slash commands in the bundle:
  - `/branch` "Create a branch of the current conversation at this point".
  - Two `/fork` variants: "Start a background agent with the full conversation", and "Copy this conversation into a new background session and keep working here".
- The bundle tells users "add --fork-session to branch off a copy".

### 3.2 The fork record

- **The writer:** two copies of the branch writer in the bundle (both end with the error "No messages to branch"; the `/branch` one prints "Branched session ... Back to the original: /resume <id>"). Each copied transcript record is written as `{...record, sessionId: <new>, parentUuid: <re-chained>, isSidechain: false, forkedFrom: {sessionId: <source session>, messageUuid: <record's uuid in the source>}}`.
- **Parent session:** `forkedFrom.sessionId` on any copied record.
- **Fork point:** `forkedFrom.messageUuid` of the last record that carries `forkedFrom`. The records after it (no `forkedFrom`) are the new turns.
- **Readers in the bundle:** a resumed session keeps `forkedFromSessionId` in memory and labels its provenance `branch`, `background`, or `fork`.
- **Not confirmed:** whether `--fork-session` goes through the same writer. The bundle is minified; I did not run it, because a run writes under `~/.claude`.
- **The repo:** no code or test reads `forkedFrom` (`git grep forkedFrom` finds nothing outside `PLANS/`).
- **The corpus:** 0 of 6,997 `.jsonl` files (3,976 sessions) have a `forkedFrom` key. A key-name scan for `fork`, `branch`, and `continu` finds only unrelated keys (`gitBranch`, `preventedContinuation`, `continuation_id`, `canContinueAgent`, and others) plus `continuedInSessionId`.

### 3.3 `continued-in`

- **Shape:** `{type: "continued-in", timestamp, sessionId, continuedInSessionId}`. All 3 records have exactly these keys. The writer is in the bundle; it runs when a conversation moves to a background session.
- **Count:** 3 records in 3 of 3,976 session files. All 3 targets exist as session files.
- **The repo:** `backend/session_state.py:34` uses only the type name, as an end record (`_END_TYPES`). Nothing in `backend/` reads `continuedInSessionId`; only the tests do (`backend/tests/test_session_state.py:48`, `backend/tests/peer_tree_fake.py:199-200`).

### 3.4 Other fork-like shapes in subagent folders (not in the plan)

- `isFork: true` in 14 of 1,221 current-layout `agent-<id>.meta.json` files: a subagent started with the full conversation (the first `/fork` variant). It is an agent, not a session fork.
- `agent-<id>.forked-skill.json` (keys `skillName`, `attributionName`, `effort`) and `agent-<id>.forked-skill.marker.json` (keys `skillName`, `forkedSkill`): 25 pairs.
- `agent-<id>.prefix.json` (keys `v`, `by`, `state`, `outlines`): 1 file.
- Meta keys that are exact nesting evidence: `parentAgentId` (23 metas) and `enclosingToolUseId` (4). `toolUseId` is in 826 of 1,221.

## 4. Counts in `~/.claude/projects` (counts and sizes only)

| Item | Files | Bytes |
|---|---|---|
| Session files (top level) | 3,976 | 4,762,068,988 |
| Legacy agents (`<project>/agent-*.jsonl`) | 1,478 | 237,091,383 |
| Current agents (`subagents/agent-*.jsonl`, not internal) | 1,227 | 911,011,525 |
| Current metas | 1,221 | 178,309 |
| Workflow agents (`subagents/workflows/<runId>/agent-*.jsonl`) | 273 | 51,051,418 |
| Workflow metas | 273 | 11,444 |
| `journal.jsonl` | 8 | 1,066,777 |
| `acompact-*` (all in `subagents/`) | 30 | 32,658,382 |
| `aside_question-*` (all in `subagents/`) | 5 | 2,476,314 |
| Internal runs in the legacy layout | 0 | 0 |

- **Workflow runs:** 8 runs in 4 sessions; 74 sessions have a `subagents/` folder.
- **Agent id uniqueness (council M6):** 273 workflow agent ids; 0 appear in more than one run, 0 in more than one session, and 0 equal a current-layout agent id of the same session. No `runId` is needed in the locator for this corpus. Keep the containment and the "two runs" guard, since nothing in the format promises uniqueness.
- **Journal records:** keys `type`, `key`, `agentId`, `result` (object or string), `label`, `phase`. `type` values: `started` 273, `result` 210, `launched` 2.
- **Workflow meta keys:** `agentType` (273); `spawnDepth` (50); `description`, `requestShape`, `requestNonInteractive`, `workflowPhase` (17 each).
- **First record of an internal run:** `agentId`, `sessionId`, `isSidechain`, `uuid`, `parentUuid`, `type`, and others. Some first records have `isCompactSummary`, `compactMetadata`, and `logicalParentUuid`. No internal run has a `.meta.json`.
- **Cost of the toggle (council M8):** internal runs total 35,134,696 bytes in 35 files. That is 0.59% of the 5,910,171,896 bytes that the index reads today (sessions plus current and legacy agents). P1-23 still measures the drift pass and the index size.

## 5. Cowork

- **Repo code:** `backend/cowork_reader.py:1-35` reads `local_<id>/audit.jsonl` and its sidecar only. It ignores `parent_tool_use_id` (`:16-17`) and has no subagent code.
- **Synthetic fixtures:** `backend/tests/fixtures/cowork/` has 2 sessions. No record has a non-null `parent_tool_use_id`, and there is no `subagents/` folder.
- **The real folder (shape only):** 79 `audit.jsonl` sessions.
  - **Inline subagent rows:** 5 audit files have records with `parent_tool_use_id`. Of the records that are not tool results, 162 point at an `Agent` (100) or `Task` (62) `tool_use` block in the same file; 17 point at other tools (progress rows). The files have 16 such calls (11 `Agent`, 5 `Task`). `cowork_reader` shows these rows inline in the parent today, as if the main agent wrote them.
  - **Inner Claude Code transcripts:** `local_<id>/.claude/projects/<encoded>/` holds 76 session transcripts, and 5 sessions have `subagents/` folders with 14 `agent-*.jsonl` (1 internal) and 8 metas. No `workflows/`, no legacy agents.
- **Verdict:** Cowork has subagents, with exact evidence (`parent_tool_use_id` = the call's `tool_use.id`). Phase 1 support needs a user decision (§7).

## 6. What the code contradicts in the plan

1. **§1, `cc_message_transforms.py:416`.** The tag strip is at `:466`, in `_classify_shell_and_notice_rows` (`:448`); `:415` is `_NOTICE_TAGS`.
2. **§1, `machines.py:373`.** `_cc_sessions` is now at `backend/machines.py:398` (moved by #126). The gap still holds: it collects only `discover_jsonl_files` and `iter_agent_files` (`:399-425`).
3. **§9 Q2 answer, "`continuedInSessionId`, `backend/session_state.py:34`".** Line 34 is `_END_TYPES = ("cost-state", "continued-in")`. No backend code reads `continuedInSessionId`, so the "Continued in/from" link is new code. It is not a reuse.
4. **§3 P1-00 and P1-17, "the `#tool-<id>` anchor".** No tool anchor exists (§1.2). The reveal works only from search, and only with Show Tools on (`MessageBubble.tsx:156-159`). The `toolReveal.ts:6-12` comment still says the reveal works with the setting off; #84 changed that. P1-17 must build the anchor and a reveal that works with Show Tools off.
5. **§9 H5, "A Codex fork is a thread with `forked_from_id`, and nothing else".** A spawned subagent with copied history has `forked_from_id` too (§2.2). The rule must check `thread_spawn` first, or FK1 and CX1 conflict on that child.
6. **§9 H5, "an old-format `parent_thread_id`", and "a subagent is ... `thread_source=subagent` plus `parent_thread_id`".** In v0.170.0 the top-level `parent_thread_id` is current. A `/review` thread has `thread_source = "subagent"` and that `parent_thread_id` (§2.1, §2.2), so the H5 rule would class every review as a subagent. Today `history.parent_uuid` (`history.py:82-84`) would already make a real review thread a child in `child_uuids` (`sources/codex.py:564`).
7. **§9 H1, "review threads have no parent link (`test_codex_history.py:344-346`)".** This holds only for the repo's fixture (`codex_fake.py:736`, `:752-756`), whose shape v0.170.0 does not write (§2.3). P1-03 needs v0.170.0 shapes: `/review` with `parent_thread_id` and a root `session_id`; the guardian with `{"subagent": {"other": "guardian"}}`; a spawned child with `forked_from_id`.
8. **§0 U-f and §9 Q1, "Codex compact threads" as internal runs.** v0.170.0 creates no `compact` threads locally (§2.1). The Codex half of the toggle is probably empty. Two other non-user kinds are not in the plan: `memory_consolidation` and the guardian reviewer (§2.1).
9. **§8.2 and §9 M1, "Claude Code may write no fork record".** It does write one (`forkedFrom`, §3.2). Under the Q2 answer, that makes Claude Code forks real `fork` nodes. `continued-in` stays a `continued` link. The real corpus has 0 forks and 3 `continued-in` records, so FK2 and FK7 rest on synthetic fixtures built from the §3.2 shape.
10. **§3 P1-06 and §7.8, the archive file list.** The plan names transcripts, metas, journals, and internal runs. The corpus also has `.forked-skill.json`, `.forked-skill.marker.json`, and `.prefix.json` side files (§3.4). "Keep all history" needs a decision on them.
11. **§0 "Rules kept", the link evidence list.** Metas also carry `parentAgentId` (23) and `enclosingToolUseId` (4), which are exact evidence for nesting. They are not in the list (meta `toolUseId`, paired `toolUseResult.agentId`, prompt match).
12. **§1, "Codex (#79) ... `parent_uuid` merges a fork parent and a subagent parent".** It also merges the top-level `parent_thread_id` of review and guardian threads (`history.py:82-84`; item 6).

The other §1 claims that I checked still hold at `ec42543a`: `store.py:113` `_agent_key`, `sources/claude_code.py:60` `archive_sync`, `claude_code_reader.py:359`, `sources/codex.py:564`, `projection.py:593`, `App.tsx:70`, `ConversationToolbar.tsx:218`, `PeerSessionsRow.tsx:33`, and the Activity tab in `useState` (`ActivityPage.tsx:17`).

## 7. Questions for the user (decision gates)

1. **Codex guardian and memory-consolidation threads:** are they internal runs (under the toggle), rows like review threads, or out of Phase 1? The plan names neither.
2. **Codex review threads now have a parent link in v0.170.0** (item 6). They stay rows (Q3). Should the Tree also show them under their parent, or only as rows?
3. **Cowork subagents:** in Phase 1 (inline `parent_tool_use_id` rows and inner transcripts), or "not available for this source"?
4. **Claude Code `isFork` subagents and `forked-skill` side files:** an `agent` node with a flag? And should the archive copy the side files?
