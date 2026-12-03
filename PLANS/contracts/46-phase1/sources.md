# Issue #46 Phase 1: support per source

| Source (`SourceId`) | Subagent graph | Steps | Counts on list rows | Internal runs | Forks and continuations |
|---|---|---|---|---|---|
| Claude Code (`CLAUDE_CODE`) | Yes: agents (current, legacy, workflow layouts), workflows, ghosts, internal runs | Yes | `subagent_count`, `internal_run_count` | `acompact-*` (`compact`), `aside_question-*` (`aside_question`) | `fork` only with a real fork record (P1-00). Else `continued` from the `continued-in` record (`continuedInSessionId`), the user's Q2 answer |
| Codex (`CODEX`) | Yes: subagent threads (`thread_spawn`, or `thread_source=subagent` plus `parent_thread_id`), in the root's graph | Yes, from projected tool blocks (`parallel_group` null; `is_error` null without a status) | `subagent_count`, `internal_run_count` | compact threads (`compact`) | `fork`: a thread with `forked_from_id`, and nothing else (§9 H5) |
| Desktop (`CLAUDE_AI`) | No: "Activity is not available for this source", and no request | No | absent (unknown) | None | None |
| Cowork (`CLAUDE_COWORK`) | Yes (U-l, P1-30, `cowork_subagents.build_cowork_graph`): an `Agent` or `Task` call in `audit.jsonl` and its inline rows (`parent_tool_use_id` = the call id), and the inner Claude Code agents under `local_<id>/.claude/projects/` (meta `toolUseId`, else a paired `toolUseResult.agentId`). One node per call: its id is the linked inner agent id, else the call id. The agent's rows leave the main stream and are its transcript (inline rows first, else the inner transcript). Search gives each agent its own index entry (P1-28a, the user's decision of 2026-12-02): key `index_key(session, agent_id)`, from `audit.jsonl` for inline rows, else from the inner transcript file; a hit opens the agent route | As the graph | absent | Inner `acompact-*`, `aside_question-*` | None |

## Rules

- **Exact evidence only.** A link comes from the meta `toolUseId`, a paired `toolUseResult.agentId`, a Cowork `parent_tool_use_id`, a Codex `receiver_thread_ids`, or a unique prompt match inside the verified caller. Never from time, position, title, or name.
- **Codex review threads are not internal runs.** They stay rows in the Conversation List, searchable as on `main` (Q3).
- **Codex `running`** maps to the outcome `launched`.
- **A Codex state-only parent** (neither fork nor subagent evidence) stays unclassified: no node, no link.
- **Internal runs in search and MCP** follow the one toggle, the same for both sources (Q1). The Activity page shows them whatever the toggle is.
- **The archive** copies every file the graph reads (workflow transcripts, metas, journals, internal runs), whatever the toggle is (P1-06, §9 L1). For Cowork: each local session's inner transcripts (sessions, agents, internal runs) and agent metas, contained per project (P1-30).
