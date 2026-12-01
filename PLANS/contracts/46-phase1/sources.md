# Issue #46 Phase 1: support per source

| Source (`SourceId`) | Subagent graph | Steps | Counts on list rows | Internal runs | Forks and continuations |
|---|---|---|---|---|---|
| Claude Code (`CLAUDE_CODE`) | Yes: agents (current, legacy, workflow layouts), workflows, ghosts, internal runs | Yes | `subagent_count`, `internal_run_count` | `acompact-*` (`compact`), `aside_question-*` (`aside_question`) | `fork` only with a real fork record (P1-00). Else `continued` from the `continued-in` record (`continuedInSessionId`), the user's Q2 answer |
| Codex (`CODEX`) | Yes: subagent threads (`thread_spawn`, or `thread_source=subagent` plus `parent_thread_id`), in the root's graph | Yes, from projected tool blocks (`parallel_group` null; `is_error` null without a status) | `subagent_count`, `internal_run_count` | compact threads (`compact`) | `fork`: a thread with `forked_from_id`, and nothing else (§9 H5) |
| Desktop (`CLAUDE_AI`) | No: "Activity is not available for this source", and no request | No | absent (unknown) | None | None |
| Cowork (`CLAUDE_COWORK`) | Decided by P1-00. Until then: as Desktop | As the graph | absent | As the graph | None |

## Rules

- **Exact evidence only.** A link comes from the meta `toolUseId`, a paired `toolUseResult.agentId`, a Codex `receiver_thread_ids`, or a unique prompt match inside the verified caller. Never from time, position, title, or name.
- **Codex review threads are not internal runs.** They stay rows in the Conversation List, searchable as on `main` (Q3).
- **Codex `running`** maps to the outcome `launched`.
- **A Codex state-only parent** (neither fork nor subagent evidence) stays unclassified: no node, no link.
- **Internal runs in search and MCP** follow the one toggle, the same for both sources (Q1). The Activity page shows them whatever the toggle is.
- **The archive** copies every file the graph reads (workflow transcripts, metas, journals, internal runs), whatever the toggle is (P1-06, §9 L1).
