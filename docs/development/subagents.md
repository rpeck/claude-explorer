# Subagents (issue #46)

[UX.md](../../UX.md) §19 and §23 say what the user sees. The shapes of the API are in
[PLANS/contracts/46-phase1/models.md](../../PLANS/contracts/46-phase1/models.md).
This file says where the data is, and which changes break something. The always-loaded rules live in [AGENTS.md](../../AGENTS.md).

## Where the files are

| Source | Agent | File |
|---|---|---|
| Claude Code | Current layout | `<project>/<session>/subagents/agent-<id>.jsonl` |
| Claude Code | Workflow run | `<project>/<session>/subagents/workflows/<runId>/agent-<id>.jsonl`, and one `journal.jsonl` per run |
| Claude Code | Legacy layout | `<project>/agent-<id>.jsonl`. The first row with a `sessionId` names the session |
| Claude Code | Internal run | `agent-acompact-*` (a compaction) and `agent-aside_question-*` (a side question), in the same folders |
| Cowork | Inline | Rows of `audit.jsonl` whose `parent_tool_use_id` is the id of an `Agent` or `Task` call |
| Cowork | Inner | The Claude Code layouts, under `<session>/.claude/projects/` |
| Codex | Thread | The agent's own rollout. Its `session_meta` names the parent |
| Antigravity | Conversation | The child's own archived transcript. The parent's `invoke_subagent` result, `subagents/<parent>/<child>.json`, or the child's summary row names the parent |

- `agent-<id>.meta.json` beside a transcript holds the description, the type,
  and the ids that link it to its call. Legacy files have none.
- **Find an agent only through `backend/cc_subagents.py`** (Cowork:
  `cowork_subagents.py`). Never build a path from a request. Each file must
  have its real path inside its project, and that check comes before the read.
- An id in two layouts counts once: current, then workflow, then legacy.
- An agent id is unique only in its session. Use
  `search_index.index_key(session, agent)` as a key.

## Routes

| Route | Answer |
|---|---|
| `GET /api/conversations/{uuid}/subagents` | The graph of the session. Any Codex thread or Antigravity conversation gives the graph of its root |
| `GET /api/conversations/{uuid}/subagents?resolve=<id>` | The same graph, with more links: it also reads that agent and its callers |
| `GET /api/conversations/{uuid}/subagents/{agent_id}` | The agent page. An internal run opens too. A ghost gives 200 with `transcript_state: "missing"` |
| `GET /api/conversations/{uuid}/steps?agent_id=` | One page of tool calls, of an agent or of the session itself |
| The three export routes | `?agent_id=` exports one agent |

`include_subagents=true` on the list is deprecated. Remove it, and the
`subagents` field of a list row, in the release after 1.3.0.

## The graph and its links

A link needs exact evidence: an id in the data, or one call in the caller
whose prompt equals the agent's first message. Never use time, position,
title, or name. With no evidence, the node goes to "Unlinked".

- **Evidence in Claude Code** (`backend/cc_subagent_graph.py`): the meta's
  `toolUseId` or `enclosingToolUseId`, or the call's
  `toolUseResult.agentId`. The meta's `parentAgentId` gives the place of a
  nested agent before its call is known.
- **Evidence in Codex** (`backend/codex/subagents.py`):
  `receiver_thread_ids` of the caller's `spawn_agent` call.
- **Evidence in Antigravity** (`backend/antigravity/subagents.py`): the
  `conversationId` in the caller's `invoke_subagent` result (an exact link
  with the call), else the caller's archived `subagents/<child>.json`, else
  the child's `parent_conversation_id` (no call). The first that names a
  parent decides; two parents, a self-link, or a cycle give no link. Call
  ids (`step-<n>-<k>`) repeat across conversations, so a detail takes only
  the refs of its own calls (`graph_facts(..., caller=)`).
- **The plain graph** reads the session's own transcript, the metas, and the
  journals. For the prompt rule it reads an agent up to its first user row.
- **`?resolve=` adds facts and never moves a node.** `_keep_places` (backend)
  and `addKnown` (frontend) hold that rule. Without it, the tree depends on
  which agents the user opened.
- **Only `spawned` and `member` edges place a node.** `forked`, `continued`,
  and `messaged` edges are drawn on top.

## Internal runs: one toggle

`preferences_store.include_internal_runs()` is the one toggle for search and
MCP, for all sources (`includeInternalRuns`, off by default). Read it at each
query and each tool call.

- The filter works at query time (`search_index._internal_filter`), so a
  change counts at once. The drift pass removes or adds the rows later.
- The Activity page, the agent route, the exports, and the archive ignore the
  toggle.
- Codex review, guardian-review, and memory-consolidation threads are list
  rows, not internal runs.

## Codex threads

`subagent_parent()` in `backend/codex/subagents.py` says what a thread is. The
order of its tests matters:

- A spawned thread that starts with a copy of the history also has
  `forked_from_id`. It is a subagent, not a fork.
- `history.parent_uuid` merges both kinds of parent. Do not classify with it.
- A stored state `running` becomes "launched": a file cannot say that a thread
  still runs.

## Forks and continuations

`backend/fork_links.py` finds both ends of each link.

- **Claude Code fork:** `/branch` copies the records and adds `forkedFrom` to
  each. The graph skips these rows: their agents belong to the source.
- **Claude Code continuation:** a `continued-in` record. It is not a fork.
- **Codex fork:** `forked_from_id` with no evidence of a spawn.
- The conversation list builds the link index, because that reads every
  session file. A graph request must not build it.

## The archive: the union of all copies

Everything about a session's agents comes from all its copies: the live
folder first, then each `machines/*/` folder. The first copy that has a file
wins. So the functions take `*copies`. Code that reads only the first copy
shows an agent that the archive kept as a ghost.

`cc_subagents.iter_archive_files` lists the files that the archive copies, and
the machine sharing uses the same list. Add a new kind of file there.

## Caches

| Cache | Where | Valid while |
|---|---|---|
| Members of a session, owners of legacy files | `subagent_cache` table, in the search-index file | The folder or the file stays the same |
| Plain graph | `subagent_cache` | `evidence_revision` and the code stay the same |
| Facts of a transcript (its calls and results) | Memory, at most 32 MiB; `subagent_cache` for a file of 4 MiB or more that did not change for 10 minutes | The file and the code stay the same |
| Fork evidence | `subagent_cache` | The file and `_EVIDENCE_VERSION` stay the same |
| `?resolve=` graphs, steps pages, Codex and Cowork graphs, enriched details | Memory, the last 32 or 64 | The revision stays the same |

- **`evidence_revision`** covers each file that the graph can read, in each
  copy. A new kind of file must go into it.
- **`_CODE`** in `cc_subagent_graph.py` is a hash of four modules. When another
  module starts to shape the graph, add it. `fork_links._EVIDENCE_VERSION` and
  the text in `LOGIC_VERSION` are changed by hand.
- A file that changed in the last 20 ms is not cached: a second write in the
  same clock tick keeps its time.
- The detail that the dict cache holds is shared. Copy it before you add to it
  (`cc_subagent_enrich.apply`).

## Traps

- **Read spies:** a warm list opens no transcript, and a detail opens no other
  session's file. `test_subagent_perf.py` and `test_46_endpoints.py` pin this.
- **One read per transcript:** `read_rows` gives the message reader its rows
  and fills the facts cache. A second read of a large session file is the
  slowest thing that a page can do
  ([benchmark.md](../../PLANS/contracts/46-phase1/benchmark.md)).
- **The UI words** are in
  [ui-words.md](../../PLANS/contracts/46-phase1/ui-words.md). Never say "running"
  or "No errors": Explorer knows neither.
- **Counts and timings:** `scripts/count_subagents.py` counts without the
  app's code, to check the app. `scripts/bench_subagents.py` measures.
