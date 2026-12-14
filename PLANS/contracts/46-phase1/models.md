# Issue #46 Phase 1: the models (contract package, delivery 1)

- **Code:** `backend/models.py` (Pydantic) and `frontend/src/lib/types.ts` (TypeScript). The two hold the same shapes.
- **Plan:** `PLANS/2026.11.29-subagent-viewer-phase1-on-main.md` §3 P1-01, §9 (binding), and the old plan's §4 (`ff1a9422:PLANS/2026.10.23-subagent-viewer-and-dag.md`).
- **Delivery 1 adds shapes only.** No route, reader, or UI fills a new field yet. Delivery 2 (after P1-03) adds the fixture manifests with the exact expected values.
- **Examples:** each example is a JSON block after a `<!-- example: <Model> -->` line. Each one is its model's own JSON output: `Model.model_validate(example).model_dump(mode="json") == example`, and it satisfies the TypeScript type of the same name. All data is synthetic.

## 1. The absence rule (today's output stays byte-identical)

Every field that #46 adds to an **existing** model has a default, and the JSON leaves the field out while it has that default. So every route, golden file, MCP output, and export stays byte-identical until a later task sets a value.

| Model | Field | Default | Left out by |
|---|---|---|---|
| `ContentBlock` | `subagent_ref` | `null` | the model's serializer (`_CODE_MODE_FIELDS`, as for `peer_ref`) |
| `Message` | `task_notification`, `message_id` | `null` | the model's serializer (as for `peer_ref`) |
| `ConversationListItem`, `ConversationSummary` (so `ConversationDetail` too) | `subagent_count`, `internal_run_count` | `null` | `Field(exclude_if=...)` |
| `ConversationDetail` | `is_internal` | `false` | `Field(exclude_if=...)` |
| `ConversationDetail` | `internal_kind`, `transcript_state`, `fork_of`, `continued_from`, `continued_in` | `null` | `Field(exclude_if=...)` |
| `ConversationDetail` | `invocations`, `forks` | `[]` | `Field(exclude_if=...)` |

- **Why two ways:** `ContentBlock` and `Message` already drop empty fields in a wrap `model_serializer`, so the new fields join that list. A wrap serializer that returns `dict[str, Any]` makes the model's OpenAPI output schema a bare object. `ConversationSummary`, `ConversationListItem`, and `ConversationDetail` keep their full OpenAPI schema, so their new fields use Pydantic's per-field `exclude_if` (Pydantic 2.11 and later).
- **A value that is not the default is in the JSON.** For example `subagent_count: 0` is in the JSON. `0` means "no subagents". A missing count means "unknown", and the UI shows "—".
- **The frontend types mark these fields optional (`?:`).** Absent means the default.
- **`ContentBlock` in TypeScript now allows `null`** on `text`, `name`, `content`, `id`, `tool_use_id`, and `source`, because the backend sends `null` there. Without it, a real `ContentBlock` JSON does not satisfy the type.
- **`Message` passthrough:** `backend/store.py` `_CC_ONLY_PASSTHROUGH_FIELDS` lists `task_notification` and `message_id` (the `test_cc_passthrough_fields.py` canary needs this). No reader writes them yet, so `_parse_message` gives `null`.
- **The new models** (`SubagentGraph`, `StepsPage`, and the rest) are new wire shapes. They emit every field, as most models of this codebase do.

## 2. Value sets

| Name | Values | Notes |
|---|---|---|
| `SubagentNodeKind` | `agent`, `workflow`, `internal`, `fork`, `continued`, `ghost` | `agent`: started by an Agent or Task call, or a Codex subagent thread. `workflow`: an agent of a workflow run. `internal`: an internal run. `fork`: a fork (Codex `forked_from_id`; Claude Code only with a real fork record, P1-00). `continued`: a Claude Code `continued-in` continuation (the user's Q2 answer). `ghost`: a call result names the agent, and no transcript is on disk |
| `SubagentEdgeKind` | `spawned`, `member`, `messaged`, `forked`, `continued` | Topology: `spawned`, `member`. Drawn on top, never used for the layout: `messaged`, `forked`, `continued` |
| `InternalKind` | `compact`, `aside_question` | `compact`: Claude Code `acompact-*` and Codex compact threads. `aside_question`: Claude Code `aside_question-*`. Codex review threads are not internal runs (Q3) |
| `TranscriptState` | `present`, `missing` | `missing` = a ghost |
| `UsageSource` | `tool_result`, `task_notification` | The two never add together |
| Invocation `kind` | `spawn`, `message` | `message`: a SendMessage to the agent |
| Invocation `outcome` | `completed`, `failed`, `killed`, `interrupted`, `launched`, `unknown`, or a new raw status text | A plain string, so a new status passes through. Codex stored `running` maps to `launched`. The UI shows `launched` as "launched; completion not observed" |
| `link_quality` | `exact`, `prompt_match`, `ambiguous`, `unresolved` | Old plan §4.1 |
| `caller_kind` | `session`, `agent`, `workflow`, `unknown` | |
| `evidence` | `complete`, `partial` | `partial` until the caller's transcript is read |

## 3. New fields on existing models

### 3.1 `ContentBlock.subagent_ref: SubagentRef | null`

Set (by P1-12) on a `tool_use` block named `Agent`, `Task`, `SendMessage` (in-session only; a cross-session send keeps only its `peer_ref`), or `Workflow`, and on a Codex `spawn_agent` block. Set also when no transcript links.

<!-- example: ContentBlock -->
```json
{
  "type": "tool_use",
  "text": null,
  "name": "Agent",
  "input": {
    "description": "List the files",
    "prompt": "Run ls src and report.",
    "subagent_type": "general-purpose"
  },
  "content": null,
  "source": null,
  "id": "toolu_01AAAAAAAAAAAAAAAAAAAAAA",
  "tool_use_id": null,
  "subagent_ref": {
    "agent_type": "general-purpose",
    "description": "List the files",
    "invocation": {
      "tool_use_id": "toolu_01AAAAAAAAAAAAAAAAAAAAAA",
      "prompt_id": null,
      "kind": "spawn",
      "outcome": "completed",
      "usage": {
        "total_tokens": 25938,
        "tool_uses": 2,
        "duration_ms": 1497,
        "source": "tool_result"
      }
    },
    "agent_id": "a47f122549f03fce6",
    "run_id": null,
    "conversation_uuid": null
  }
}
```

### 3.2 `Message.task_notification: TaskNotification | null` and `Message.message_id: string | null`

- `task_notification`: set (by P1-12, parser P1-07) on a notice row whose `<task-notification>` names a known agent. It is parsed from the raw row, before #76 strips the tags. An unknown agent gives no `task_notification`, and the row stays a plain notice.
- `message_id`: the Anthropic `message.id` of an assistant row. Parallel calls of one reply share it (`Step.parallel_group`).

<!-- example: Message -->
```json
{
  "uuid": "m-0004",
  "sender": "human",
  "text": "Agent \"List the files\" completed",
  "content": [
    {
      "type": "text",
      "text": "Agent \"List the files\" completed",
      "name": null,
      "input": null,
      "content": null,
      "source": null,
      "id": null,
      "tool_use_id": null
    }
  ],
  "created_at": "2026-11-20T10:00:05Z",
  "updated_at": "2026-11-20T10:00:05Z",
  "truncated": false,
  "parent_message_uuid": "m-0003",
  "attachments": [],
  "files": [],
  "files_v2": [],
  "is_command_marker": false,
  "is_prelude": false,
  "assistant_canned_response_consumed": false,
  "slash_command": null,
  "model": null,
  "model_from_conversation": false,
  "command_output": null,
  "command_output_is_error": false,
  "shell_command": null,
  "shell_output": null,
  "notice_kind": "task-notification",
  "task_notification": {
    "task_id": "a47f122549f03fce6",
    "tool_use_id": "toolu_01AAAAAAAAAAAAAAAAAAAAAA",
    "status": "completed",
    "summary": "Agent \"List the files\" completed",
    "result": "Two files: app.py, util.py",
    "usage": {
      "total_tokens": 25938,
      "tool_uses": 2,
      "duration_ms": 1497,
      "source": "task_notification"
    }
  }
}
```

### 3.3 `subagent_count` and `internal_run_count` (list rows)

On `ConversationListItem` and `ConversationSummary` (so on `ConversationDetail` too), for Claude Code and Codex rows. Filled by P1-09 (Codex) and P1-10 (Claude Code), from the cache, without opening a transcript on a warm list.

- `subagent_count`: agent transcripts (current, legacy, workflow) and Codex subagent threads. Never internal runs, ghosts, forks, or continuations.
- `internal_run_count`: Claude Code `acompact-*` and `aside_question-*`, and Codex compact threads.
- `null` (absent) = unknown. Desktop and Cowork rows leave both absent.

<!-- example: ConversationListItem -->
```json
{
  "uuid": "11111111-1111-4111-8111-111111111111",
  "name": "Refactor the parser",
  "model": "claude-opus-5-5",
  "created_at": "2026-11-20T10:00:00Z",
  "updated_at": "2026-11-20T11:30:00Z",
  "is_starred": false,
  "message_count": 42,
  "has_branches": false,
  "source": "CLAUDE_CODE",
  "project_path": "/home/fixture/parser",
  "project_name": "parser",
  "entrypoint": null,
  "tickets": [],
  "named_keys": [],
  "pr_keys": [],
  "organization_id": null,
  "organization_name": null,
  "subagents": [],
  "state": null,
  "machine_id": null,
  "machine_label": null,
  "machine_labels": [],
  "subagent_count": 3,
  "internal_run_count": 1
}
```

### 3.4 `ConversationDetail` fields

| Field | Type | Meaning |
|---|---|---|
| `is_internal` | `bool` | The agent route serves an internal run (P1-13). The title is the kind ("Compaction", "Side question") |
| `internal_kind` | `InternalKind \| null` | Which internal run |
| `transcript_state` | `TranscriptState \| null` | On the agent route: `present`, or `missing` for a ghost (200 with "Transcript not on disk"). `null` on a session |
| `invocations` | `Invocation[]` | On the agent route: every invocation of the agent, oldest first. The header shows the latest outcome and the totals with coverage |
| `fork_of` | `ConversationLink \| null` | "Forked from": the conversation before the fork, and the fork point's message when known |
| `forks` | `ConversationLink[]` | "Forks": the conversations forked from this one |
| `continued_from` | `ConversationLink \| null` | "Continued from": the Claude Code session whose `continued-in` record names this one |
| `continued_in` | `ConversationLink \| null` | "Continued in": the session that this one's `continued-in` record (`continuedInSessionId`) names |

The links go both ways: if A has `forks: [B]`, then B has `fork_of: A`; if A has `continued_in: B`, then B has `continued_from: A`. Filled by P1-27 and P1-29.

<!-- example: ConversationDetail -->
```json
{
  "uuid": "11111111-1111-4111-8111-111111111111",
  "name": "Compaction",
  "summary": "",
  "model": "",
  "created_at": "2026-11-20T10:30:00Z",
  "updated_at": "2026-11-20T10:31:00Z",
  "is_starred": false,
  "message_count": 0,
  "human_message_count": 0,
  "has_branches": false,
  "source": "CLAUDE_CODE",
  "project_path": null,
  "project_name": null,
  "entrypoint": null,
  "tickets": [],
  "named_keys": [],
  "pr_keys": [],
  "git_branch": null,
  "organization_id": null,
  "organization_name": null,
  "subagents": [],
  "is_archived": false,
  "source_name": null,
  "source_home": null,
  "source_home_abs": null,
  "notices": [],
  "parent_uuid": null,
  "state": null,
  "machine_id": null,
  "machine_label": null,
  "machine_labels": [],
  "messages": [],
  "current_leaf_message_uuid": "",
  "file_path": null,
  "compact_markers": [],
  "prelude_hidden_count": 0,
  "error": null,
  "sandbox_path": null,
  "child_uuids": [],
  "subagents_found": [],
  "agent_id": "acompact-5f3a9c",
  "agent_description": null,
  "peers": [],
  "is_internal": true,
  "internal_kind": "compact",
  "transcript_state": "present"
}
```

<!-- example: ConversationDetail -->
```json
{
  "uuid": "22222222-2222-4222-8222-222222222222",
  "name": "Try the other parser",
  "summary": "",
  "model": "",
  "created_at": "2026-11-21T09:00:00Z",
  "updated_at": "2026-11-21T09:40:00Z",
  "is_starred": false,
  "message_count": 0,
  "human_message_count": 0,
  "has_branches": false,
  "source": "CODEX",
  "project_path": null,
  "project_name": null,
  "entrypoint": null,
  "tickets": [],
  "named_keys": [],
  "pr_keys": [],
  "git_branch": null,
  "organization_id": null,
  "organization_name": null,
  "subagents": [],
  "is_archived": false,
  "source_name": null,
  "source_home": null,
  "source_home_abs": null,
  "notices": [],
  "parent_uuid": null,
  "state": null,
  "machine_id": null,
  "machine_label": null,
  "machine_labels": [],
  "messages": [],
  "current_leaf_message_uuid": "",
  "file_path": null,
  "compact_markers": [],
  "prelude_hidden_count": 0,
  "error": null,
  "sandbox_path": null,
  "child_uuids": [],
  "subagents_found": [],
  "agent_id": null,
  "agent_description": null,
  "peers": [],
  "fork_of": {
    "uuid": "11111111-1111-4111-8111-111111111111",
    "title": "Refactor the parser",
    "message_uuid": "m-0012"
  },
  "forks": [
    {
      "uuid": "55555555-5555-4555-8555-555555555555",
      "title": "Try the other parser, again",
      "message_uuid": null
    }
  ],
  "continued_in": {
    "uuid": "44444444-4444-4444-8444-444444444444",
    "title": "Refactor the parser, part 2",
    "message_uuid": null
  }
}
```

## 4. New models

### 4.1 `InvocationUsage`

| Field | Type | Meaning |
|---|---|---|
| `total_tokens` | `int \| null` | Tokens that the invocation reports (`<subagent_tokens>` or the tool result's total) |
| `tool_uses` | `int \| null` | Tool calls that the invocation reports |
| `duration_ms` | `int \| null` | Duration that the invocation reports |
| `source` | `UsageSource \| null` | Where the values came from. A notification and a tool result of one invocation never add |

`null` = unknown, never 0.

<!-- example: InvocationUsage -->
```json
{
  "total_tokens": 25938,
  "tool_uses": 2,
  "duration_ms": 1497,
  "source": "task_notification"
}
```

### 4.2 `Invocation`

One Agent or Task call, one Codex `spawn_agent` call, or one SendMessage to an agent (old plan §4.3).

| Field | Type | Meaning |
|---|---|---|
| `tool_use_id` | `str` | The call |
| `prompt_id` | `str \| null` | The invocation's prompt, for a resumed agent |
| `kind` | `spawn \| message` | |
| `outcome` | `str` | From evidence only, in this order: a task notification; a non-async tool result; `launched` for an async call; `unknown` |
| `usage` | `InvocationUsage \| null` | |

<!-- example: Invocation -->
```json
{
  "tool_use_id": "toolu_01BBBBBBBBBBBBBBBBBBBBBB",
  "prompt_id": null,
  "kind": "message",
  "outcome": "launched",
  "usage": null
}
```

### 4.3 `TaskNotification`

| Field | Type | Meaning |
|---|---|---|
| `task_id` | `str` | `<task-id>`: the agent id. It must name a known agent |
| `tool_use_id` | `str \| null` | `<tool-use-id>` |
| `status` | `str` | `<status>`, raw |
| `summary` | `str \| null` | `<summary>` |
| `result` | `str \| null` | `<result>` |
| `usage` | `InvocationUsage \| null` | `<usage>`: `<subagent_tokens>`, `<tool_uses>`, `<duration_ms>`, with `source: "task_notification"` |

The `<output-file>` path is not kept.

<!-- example: TaskNotification -->
```json
{
  "task_id": "a47f122549f03fce6",
  "tool_use_id": "toolu_01AAAAAAAAAAAAAAAAAAAAAA",
  "status": "killed",
  "summary": null,
  "result": null,
  "usage": null
}
```

### 4.4 `TranscriptLocator`

One locator for every place that names a transcript or a message (old plan §4.5).

| Field | Type | Meaning |
|---|---|---|
| `session_uuid` | `str` | The owning session (for Codex, the thread) |
| `agent_id` | `str \| null` | The agent transcript; `null` = the session itself (also a Codex, fork, or continued node) |
| `message_uuid` | `str \| null` | One message; `null` = the whole transcript |

<!-- example: TranscriptLocator -->
```json
{
  "session_uuid": "11111111-1111-4111-8111-111111111111",
  "agent_id": "a47f122549f03fce6",
  "message_uuid": "m-0101"
}
```

### 4.5 `SubagentRef`

| Field | Type | Meaning |
|---|---|---|
| `agent_type` | `str \| null` | From the call's input or result |
| `description` | `str \| null` | From the call's input |
| `invocation` | `Invocation \| null` | This call's own invocation |
| `agent_id` | `str \| null` | Target, for a verified link only |
| `run_id` | `str \| null` | Target of a `Workflow` call, for a verified link only |
| `conversation_uuid` | `str \| null` | Target of a Codex `spawn_agent` call: the child thread |
| `is_fork` | `bool \| null` | `true` when the target agent's meta has `isFork: true` (the "forked" badge). Omitted when `null` |
| `transcript_state` | `TranscriptState \| null` | `missing` for a ghost target ("Transcript not on disk"). Omitted when `null` |
| `result` | `str \| null` | The agent's final report: the text of the paired tool result, when the files hold it. Omitted when `null` |

A block without a target shows the invocation facts and no "Open agent" or "Show steps" action. The backend never makes a target from a description or a prompt.

<!-- example: SubagentRef -->
```json
{
  "agent_type": "worker",
  "description": null,
  "invocation": {
    "tool_use_id": "call_01",
    "prompt_id": null,
    "kind": "spawn",
    "outcome": "launched",
    "usage": null
  },
  "agent_id": null,
  "run_id": null,
  "conversation_uuid": "33333333-3333-4333-8333-333333333333"
}
```

### 4.6 `ConversationLink`

| Field | Type | Meaning |
|---|---|---|
| `uuid` | `str` | The other conversation |
| `title` | `str \| null` | Its name |
| `message_uuid` | `str \| null` | The fork point, when it is known; the link opens there |

<!-- example: ConversationLink -->
```json
{
  "uuid": "11111111-1111-4111-8111-111111111111",
  "title": "Refactor the parser",
  "message_uuid": "m-0012"
}
```

### 4.7 `SubagentNode`

| Field | Type | Meaning |
|---|---|---|
| `id` | `str` | The node key, used by edges and `focus`: the agent id; for a Codex, fork, or continued node, the conversation uuid |
| `kind` | `SubagentNodeKind` | |
| `source` | `SourceId` | `CLAUDE_CODE` or `CODEX` |
| `locator` | `TranscriptLocator` | Opens the node: an agent route (`agent_id` set) or a conversation (`agent_id` null). `session_uuid` is the owning session |
| `title` | `str \| null` | The conversation's name (Codex, fork, continued nodes) |
| `agent_type`, `description`, `model` | `str \| null` | |
| `internal_kind` | `InternalKind \| null` | Set when `kind` is `internal` |
| `caller_kind`, `caller_id` | | The verified immediate caller; a `parentAgentId` of this session verifies it, also while `evidence` is `partial` |
| `tool_use_id` | `str \| null` | The linked call |
| `link_quality`, `link_candidates` | | Old plan §4.1. `link_candidates`: the candidate tool_use ids of an `ambiguous` link |
| `invocations` | `Invocation[]` | Oldest first |
| `started_at`, `last_write_at` | `datetime \| null` | |
| `evidence` | `complete \| partial` | |
| `transcript_state` | `TranscriptState` | `missing` for a ghost |
| `workflow_run_id`, `workflow_phase` | `str \| null` | Set when `kind` is `workflow` |

- Internal runs get no link attempt: `link_quality` stays `unresolved`, and the Tree puts them in "Internal runs (N)", never in "Unlinked".
- If P1-00 finds that a workflow agent id is not unique across runs (§9 M6), `run_id` joins the locator, `focus`, and the query keys in delivery 2.

<!-- example: SubagentNode -->
```json
{
  "id": "a47f122549f03fce6",
  "kind": "agent",
  "source": "CLAUDE_CODE",
  "locator": {
    "session_uuid": "11111111-1111-4111-8111-111111111111",
    "agent_id": "a47f122549f03fce6",
    "message_uuid": null
  },
  "title": null,
  "agent_type": "general-purpose",
  "description": "List the files",
  "model": "claude-opus-5-5",
  "internal_kind": null,
  "caller_kind": "session",
  "caller_id": "11111111-1111-4111-8111-111111111111",
  "tool_use_id": "toolu_01AAAAAAAAAAAAAAAAAAAAAA",
  "link_quality": "exact",
  "link_candidates": [],
  "invocations": [
    {
      "tool_use_id": "toolu_01AAAAAAAAAAAAAAAAAAAAAA",
      "prompt_id": null,
      "kind": "spawn",
      "outcome": "completed",
      "usage": {
        "total_tokens": 25938,
        "tool_uses": 2,
        "duration_ms": 1497,
        "source": "tool_result"
      }
    }
  ],
  "started_at": "2026-11-20T10:00:01Z",
  "last_write_at": "2026-11-20T10:00:04Z",
  "evidence": "complete",
  "transcript_state": "present",
  "workflow_run_id": null,
  "workflow_phase": null
}
```

<!-- example: SubagentNode -->
```json
{
  "id": "22222222-2222-4222-8222-222222222222",
  "kind": "fork",
  "source": "CODEX",
  "locator": {
    "session_uuid": "22222222-2222-4222-8222-222222222222",
    "agent_id": null,
    "message_uuid": null
  },
  "title": "Try the other parser",
  "agent_type": null,
  "description": null,
  "model": null,
  "internal_kind": null,
  "caller_kind": "unknown",
  "caller_id": null,
  "tool_use_id": null,
  "link_quality": "unresolved",
  "link_candidates": [],
  "invocations": [],
  "started_at": null,
  "last_write_at": null,
  "evidence": "complete",
  "transcript_state": "present",
  "workflow_run_id": null,
  "workflow_phase": null
}
```

<!-- example: SubagentNode -->
```json
{
  "id": "a9e1c0d2b3f4a5b6c",
  "kind": "ghost",
  "source": "CLAUDE_CODE",
  "locator": {
    "session_uuid": "11111111-1111-4111-8111-111111111111",
    "agent_id": "a9e1c0d2b3f4a5b6c",
    "message_uuid": null
  },
  "title": null,
  "agent_type": null,
  "description": null,
  "model": null,
  "internal_kind": null,
  "caller_kind": "session",
  "caller_id": "11111111-1111-4111-8111-111111111111",
  "tool_use_id": "toolu_01CCCCCCCCCCCCCCCCCCCCCC",
  "link_quality": "exact",
  "link_candidates": [],
  "invocations": [],
  "started_at": null,
  "last_write_at": null,
  "evidence": "complete",
  "transcript_state": "missing",
  "workflow_run_id": null,
  "workflow_phase": null
}
```

### 4.8 `WorkflowNode`

One workflow run (`subagents/workflows/<runId>/`).

| Field | Type | Meaning |
|---|---|---|
| `run_id` | `str` | The run; edges name it |
| `name`, `summary` | `str \| null` | |
| `tool_use_id` | `str \| null` | The `Workflow` call |
| `agent_ids` | `str[]` | Its agents (nodes of kind `workflow`) |

<!-- example: WorkflowNode -->
```json
{
  "run_id": "wf-7c2e",
  "name": "review-and-fix",
  "summary": "Review the diff, then fix it",
  "tool_use_id": "toolu_01DDDDDDDDDDDDDDDDDDDDDD",
  "agent_ids": [
    "b1c2d3e4f5a6b7c8d"
  ]
}
```

### 4.9 `SubagentEdge`

| Field | Type | Meaning |
|---|---|---|
| `kind` | `SubagentEdgeKind` | |
| `source`, `target` | `str` | A node `id`, a workflow `run_id`, or the graph's `session_uuid` (the root) |
| `tool_use_id` | `str \| null` | The call behind a `spawned` or `messaged` edge. `null` on a `spawned` edge that rests on `parentAgentId` alone |
| `message_uuid` | `str \| null` | The message that holds the call, or the fork point |

- `spawned`: from the caller (root, agent) to an agent, or from the root to a workflow node (the old `launched_workflow` kind is folded into `spawned`).
  - A Claude Code agent whose meta has the `parentAgentId` of another agent of the session gets the edge from that agent in every answer, also while no call is linked (`partial`, `ambiguous`, `dangling_tool_use_id`). `tool_use_id` and `message_uuid` are then `null`.
  - No edge for a `parentAgentId` that names no agent of the session, names the agent itself, or makes a cycle. Evidence for another caller gives `conflicting_evidence` and no `tool_use_id`; the edge stays.
- `member`: from a workflow node to each of its agents.
- `messaged`: from the sender of a SendMessage to an agent id of this graph (renamed from the old `continued`, §9 M1).
- `forked`: from the source conversation to a fork node.
- `continued`: from a Claude Code session to the session that its `continued-in` record names.
- The topology (`spawned`, `member`) is checked: a self-link, a cycle, or two topology parents gives a diagnostic and no topology edge for that node.

<!-- example: SubagentEdge -->
```json
{
  "kind": "spawned",
  "source": "11111111-1111-4111-8111-111111111111",
  "target": "a47f122549f03fce6",
  "tool_use_id": "toolu_01AAAAAAAAAAAAAAAAAAAAAA",
  "message_uuid": "m-0003"
}
```

### 4.10 `SubagentDiagnostic`

| Field | Type | Meaning |
|---|---|---|
| `code` | `str` | For example `dangling_tool_use_id`, `invalid_topology`, `conflicting_evidence`, `parse_failure`, `trailing_bytes`, `unknown_layout`, `ghost_agent`, `unknown_owner`, `skipped_file` |
| `detail` | `str \| null` | A short text; never an absolute path |
| `node_id` | `str \| null` | The node it is about |
| `stale` | `bool` | Sent only when true: a file that stopped parsing keeps its last valid copy (P1-05) |
| `kept_fingerprint` | `str \| null` | Sent only with `stale`: the fingerprint of the kept copy |
| `current_fingerprint` | `str \| null` | Sent only with `stale`: the fingerprint of the file now |

<!-- example: SubagentDiagnostic -->
```json
{
  "code": "dangling_tool_use_id",
  "detail": "toolu_01EEEEEEEEEEEEEEEEEEEEEE is not in the caller's transcript",
  "node_id": "a0b1c2d3e4f5a6b7c"
}
```

### 4.11 `SubagentGraph`

`GET /api/conversations/{uuid}/subagents?resolve=<id>` (P1-13). Any Codex thread of a tree returns its root's graph. A `resolve` answer has every topology edge of the plain graph and adds facts to it: it moves no node to another parent (P1-33). For an agent whose meta names no parent and whose call is not in the session's own transcript, it finds the agent whose transcript holds the call.

| Field | Type | Meaning |
|---|---|---|
| `session_uuid` | `str` | The root: the Claude Code session, or the root thread of a Codex tree |
| `source` | `SourceId` | |
| `agents` | `SubagentNode[]` | Every node, of every kind |
| `workflows` | `WorkflowNode[]` | |
| `edges` | `SubagentEdge[]` | |
| `diagnostics` | `SubagentDiagnostic[]` | |

<!-- example: SubagentGraph -->
```json
{
  "session_uuid": "11111111-1111-4111-8111-111111111111",
  "source": "CLAUDE_CODE",
  "agents": [
    {
      "id": "a47f122549f03fce6",
      "kind": "agent",
      "source": "CLAUDE_CODE",
      "locator": {
        "session_uuid": "11111111-1111-4111-8111-111111111111",
        "agent_id": "a47f122549f03fce6",
        "message_uuid": null
      },
      "title": null,
      "agent_type": null,
      "description": null,
      "model": null,
      "internal_kind": null,
      "caller_kind": "session",
      "caller_id": "11111111-1111-4111-8111-111111111111",
      "tool_use_id": "toolu_01AAAAAAAAAAAAAAAAAAAAAA",
      "link_quality": "exact",
      "link_candidates": [],
      "invocations": [],
      "started_at": null,
      "last_write_at": null,
      "evidence": "complete",
      "transcript_state": "present",
      "workflow_run_id": null,
      "workflow_phase": null
    },
    {
      "id": "acompact-5f3a9c",
      "kind": "internal",
      "source": "CLAUDE_CODE",
      "locator": {
        "session_uuid": "11111111-1111-4111-8111-111111111111",
        "agent_id": "acompact-5f3a9c",
        "message_uuid": null
      },
      "title": null,
      "agent_type": null,
      "description": null,
      "model": null,
      "internal_kind": "compact",
      "caller_kind": "unknown",
      "caller_id": null,
      "tool_use_id": null,
      "link_quality": "unresolved",
      "link_candidates": [],
      "invocations": [],
      "started_at": null,
      "last_write_at": null,
      "evidence": "complete",
      "transcript_state": "present",
      "workflow_run_id": null,
      "workflow_phase": null
    },
    {
      "id": "44444444-4444-4444-8444-444444444444",
      "kind": "continued",
      "source": "CLAUDE_CODE",
      "locator": {
        "session_uuid": "44444444-4444-4444-8444-444444444444",
        "agent_id": null,
        "message_uuid": null
      },
      "title": "Refactor the parser, part 2",
      "agent_type": null,
      "description": null,
      "model": null,
      "internal_kind": null,
      "caller_kind": "unknown",
      "caller_id": null,
      "tool_use_id": null,
      "link_quality": "unresolved",
      "link_candidates": [],
      "invocations": [],
      "started_at": null,
      "last_write_at": null,
      "evidence": "complete",
      "transcript_state": "present",
      "workflow_run_id": null,
      "workflow_phase": null
    }
  ],
  "workflows": [],
  "edges": [
    {
      "kind": "spawned",
      "source": "11111111-1111-4111-8111-111111111111",
      "target": "a47f122549f03fce6",
      "tool_use_id": "toolu_01AAAAAAAAAAAAAAAAAAAAAA",
      "message_uuid": "m-0003"
    },
    {
      "kind": "continued",
      "source": "11111111-1111-4111-8111-111111111111",
      "target": "44444444-4444-4444-8444-444444444444",
      "tool_use_id": null,
      "message_uuid": null
    }
  ],
  "diagnostics": []
}
```

### 4.12 `Step`

`GET /api/conversations/{uuid}/steps?agent_id=<id>&cursor=<c>&limit=50&from=end` (old plan §4.7). Without `agent_id`, the root's own calls.

`batch=<parallel_group>` pages the calls of one batch that is larger than a page: its summary item (`batch_size` set) links to them. The cursors work the same inside the batch (P1-11; P1-13 adds the parameter to the route).

| Field | Type | Meaning |
|---|---|---|
| `locator` | `TranscriptLocator` | The transcript and the message of the call |
| `tool_use_id` | `str` | |
| `position` | `int` | Order in the transcript |
| `prompt_id` | `str \| null` | The invocation, for a resumed agent |
| `name` | `str` | The tool |
| `input_summary` | `str \| null` | The command, path, URL, or query, cut short |
| `target` | `str \| null` | The child `agent_id` (Agent, Task), `run_id` (Workflow), or Codex thread uuid |
| `parallel_group` | `str \| null` | The `message.id`. `null` is never grouped. Always `null` for Codex |
| `result_state` | `present \| missing` | |
| `is_error` | `bool \| null` | From the raw rows. `null` = no flag in the file, shown as "no error reported" |
| `started_at`, `ended_at` | `datetime \| null` | |
| `elapsed_ms` | `int \| null` | Observed call to result time; can include waits |
| `turn_index` | `int \| null` | The number of the real user prompt |
| `batch_size` | `int \| null` | Set on the one summary item of a batch larger than a page |

<!-- example: Step -->
```json
{
  "locator": {
    "session_uuid": "11111111-1111-4111-8111-111111111111",
    "agent_id": "a47f122549f03fce6",
    "message_uuid": "m-0102"
  },
  "tool_use_id": "toolu_01FFFFFFFFFFFFFFFFFFFFFF",
  "position": 0,
  "prompt_id": null,
  "name": "Bash",
  "input_summary": "ls src",
  "target": null,
  "parallel_group": "msg_01GGGGGGGGGGGGGGGGGGGGGG",
  "result_state": "present",
  "is_error": null,
  "started_at": "2026-11-20T10:00:02Z",
  "ended_at": "2026-11-20T10:00:03Z",
  "elapsed_ms": 812,
  "turn_index": 1,
  "batch_size": null
}
```

### 4.13 `TokenTotals`, `StepAggregates`, `StepsCoverage`

**Token formula** (old plan §4.7, C6). For one transcript, on its active branch:

1. Group the assistant records by non-null `message.id`. A record without `message.id` is its own group.
2. In each group, take the last valid `usage` object in transcript order. Later records without `usage` do not count.
3. Each component is the sum over the groups that report it: `input_tokens`, `output_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`. A component that no group reports is `null`.
4. `total_tokens = input_tokens + output_tokens + cache_creation_input_tokens + cache_read_input_tokens`, over the components that are not `null`; `null` when all four are `null`.
5. Coverage: `records` is the number of groups, `records_with_usage` the number with a usage object. Missing usage lowers coverage. It is never 0 tokens.
6. Invocation usage (`InvocationUsage`) stays separate. Never add it to these totals.

<!-- example: TokenTotals -->
```json
{
  "input_tokens": 1200,
  "output_tokens": 340,
  "cache_creation_input_tokens": 0,
  "cache_read_input_tokens": 24398,
  "total_tokens": 25938
}
```

`StepAggregates` covers the whole transcript, not the page: own-call counts by tool name, the error count (`is_error: true` only), and the token totals.

<!-- example: StepAggregates -->
```json
{
  "calls_by_tool": {
    "Bash": 2
  },
  "error_count": 0,
  "tokens": {
    "input_tokens": 1200,
    "output_tokens": 340,
    "cache_creation_input_tokens": 0,
    "cache_read_input_tokens": 24398,
    "total_tokens": 25938
  }
}
```

<!-- example: StepsCoverage -->
```json
{
  "records": 3,
  "records_with_usage": 2
}
```

### 4.14 `StepsPage`

| Field | Type | Meaning |
|---|---|---|
| `items` | `Step[]` | One page; pages break at batch boundaries |
| `cursor_before`, `cursor_after` | `str \| null` | Opaque. `from=end` gives the last page first |
| `total_count` | `int` | Steps in the transcript |
| `aggregates` | `StepAggregates` | |
| `coverage` | `StepsCoverage` | |
| `diagnostics` | `SubagentDiagnostic[]` | |

<!-- example: StepsPage -->
```json
{
  "items": [
    {
      "locator": {
        "session_uuid": "11111111-1111-4111-8111-111111111111",
        "agent_id": "a47f122549f03fce6",
        "message_uuid": "m-0102"
      },
      "tool_use_id": "toolu_01FFFFFFFFFFFFFFFFFFFFFF",
      "position": 0,
      "prompt_id": null,
      "name": "Bash",
      "input_summary": "ls src",
      "target": null,
      "parallel_group": "msg_01GGGGGGGGGGGGGGGGGGGGGG",
      "result_state": "present",
      "is_error": null,
      "started_at": null,
      "ended_at": null,
      "elapsed_ms": null,
      "turn_index": null,
      "batch_size": null
    }
  ],
  "cursor_before": null,
  "cursor_after": null,
  "total_count": 1,
  "aggregates": {
    "calls_by_tool": {
      "Bash": 1
    },
    "error_count": 0,
    "tokens": {
      "input_tokens": 1200,
      "output_tokens": 340,
      "cache_creation_input_tokens": 0,
      "cache_read_input_tokens": 24398,
      "total_tokens": 25938
    }
  },
  "coverage": {
    "records": 1,
    "records_with_usage": 1
  },
  "diagnostics": []
}
```

## 5. Names fixed by this package

- **`?resolve=<id>`:** the graph route's query parameter that names a node (agent id, run id, Codex thread uuid) whose ancestry the breadcrumb needs (P1-13, P1-17).
- **Locator in every cache key:** `agent_id` is part of every cache and query key for an agent transcript, and of every bookmark identity.
