// Conversation types

import generatedSources from './sources.generated.json'

// Keep in step with `sources.generated.json` (the backend `SourceId`).
export type ConversationSource = 'CLAUDE_AI' | 'CLAUDE_CODE' | 'CLAUDE_COWORK' | 'CODEX' | 'ANTIGRAVITY'

/** Deprecated (#46): the backend still sends `subagents`; no UI reads it. */
export interface SubagentSummary {
  uuid: string
  agent_id: string
  name: string
  model: string
  created_at: string
  updated_at: string
  message_count: number
}

// Skinny per-row payload served by `/api/conversations`. Mirrors the
// backend's `ConversationListItem` (backend/models.py). Three fields
// from `ConversationSummary` (summary, human_message_count, git_branch)
// are intentionally absent here because:
//
//   - `summary` is only consumed by the backend's server-side
//     `?search=` filter (runs BEFORE the projection) and by MCP
//     `export_session`. The sidebar never renders it.
//   - `human_message_count` is only consumed by MCP `list_sessions`.
//     The sidebar never renders it.
//   - `git_branch` is only rendered by the conversation detail page,
//     which goes through `ConversationDetail` (which still extends
//     `ConversationSummary`, where the field stays).
//
// See PLANS/SPLIT_CONVERSATION_SCHEMA.md.
export interface ConversationListItem {
  uuid: string
  name: string
  model: string
  created_at: string
  updated_at: string
  is_starred: boolean
  message_count: number
  has_branches: boolean
  source: ConversationSource
  project_path?: string | null
  project_name?: string | null
  // Issue #93: the launcher (CC entrypoint, Codex originator), and the
  // ticket keys ("owner/repo#84", "#84") from the search index.
  entrypoint?: string | null
  tickets?: string[]
  // Issue #93: the keys of title, message, and branch references, and the
  // keys of the session's GitHub pr-link records; `tickets` is their union.
  named_keys?: string[]
  pr_keys?: string[]
  // cowork-multi-org C6: workspace metadata. Null for legacy untagged
  // JSONs that haven't been re-fetched yet.
  organization_id?: string | null
  organization_name?: string | null
  /** @deprecated #46: on the wire until `include_subagents` goes; use `subagent_count`. */
  subagents?: SubagentSummary[]
  // D8 (Cowork, 2026-05-25): sidecar.isArchived mirror. False for
  // Desktop + Claude Code. Server default-hides archived sessions;
  // when present and true, the sidebar can render an "Archived"
  // badge under the "Show archived" toggle.
  is_archived?: boolean
  // #170: see ConversationSummary.
  source_interface?: SourceInterface | null
  // Issue #92: see ConversationSummary.
  machine_id?: string | null
  machine_label?: string | null
  machine_labels?: string[]
  // Issue #91: Running, Open, Ended (backend/session_state.py). Null for Desktop.
  state?: SessionState | null
  // Issue #46: see ConversationSummary.
  subagent_count?: number
  internal_run_count?: number
}

/** #170: the Antigravity interface of a row's home (plan A5). */
export type SourceInterface = 'CLI' | 'desktop'

/** Issue #91 (backend/session_state.py). */
export type SessionState = 'running' | 'open' | 'ended' | 'ended_no_exit'

/** Issue #91: one session of the Messages tab (backend PeerGraphSession). */
export interface PeerGraphSession {
  /** index_key(uuid, agent_id); "name:<peer name>" for a peer not in the archive. */
  key: string
  uuid: string | null
  agent_id: string | null
  title: string | null
  name: string | null
  source: ConversationSource | null
  project_name: string | null
  project_path: string | null
  state: SessionState | null
  updated_at: string | null
  in_archive: boolean
  /** 0 = the center; null in the active scope. */
  hop: number | null
  via_key: string | null
  derived_parent_key: string | null
}

/** Issue #91: one message between two sessions (backend PeerGraphMessage). */
export interface PeerGraphMessage {
  msg_id: string | null
  kind: 'message' | 'idle_notice' | 'subagent'
  from_key: string
  to_key: string
  from_message_uuid: string | null
  to_message_uuid: string | null
  timestamp: string | null
  text: string | null
}

/** Issue #91: the data of the Messages tab (backend PeerGraph). */
export interface PeerGraph {
  scope: 'active' | 'hops'
  center_key: string | null
  /** null = the whole connected group. */
  hops: number | null
  subagents: boolean
  sessions: PeerGraphSession[]
  messages: PeerGraphMessage[]
}

// Full per-conversation payload. Returned by `GET /api/conversations/{uuid}`
// and extended by `ConversationDetail`. The three fields below
// (`summary`, `human_message_count`, `git_branch`) are STRIPPED from
// the `/api/conversations` LIST wire format (see `ConversationListItem`
// above) but stay on this interface because the per-conversation
// endpoint, MCP tools, and the detail-page render path all read them.
export interface ConversationSummary {
  uuid: string
  name: string
  // Stays on ConversationSummary because the backend's
  // /api/conversations?search= filter matches against it (server-side,
  // BEFORE the ConversationListItem projection runs) and MCP
  // `export_session` threads it through the sliced ConversationDetail.
  // Stripped from `ConversationListItem` — the sidebar never renders it.
  summary: string
  model: string
  created_at: string
  updated_at: string
  is_starred: boolean
  message_count: number
  // Stays on ConversationSummary for the MCP server's public
  // `list_sessions` output (mcp_server/SPEC.md). Stripped from
  // `ConversationListItem` — not consumed by the frontend.
  human_message_count: number
  has_branches: boolean
  source: ConversationSource
  project_path?: string | null
  project_name?: string | null
  // Stays on ConversationSummary for ConversationPage's Details
  // disclosure (ConversationDetail extends this interface, so the
  // field must live here). Stripped from `ConversationListItem` —
  // the sidebar never renders it.
  git_branch?: string | null
  // Issue #93 (see ConversationListItem).
  entrypoint?: string | null
  tickets?: string[]
  // Issue #93: the keys of title, message, and branch references, and the
  // keys of the session's GitHub pr-link records; `tickets` is their union.
  named_keys?: string[]
  pr_keys?: string[]
  // cowork-multi-org C6: workspace metadata. Null for legacy untagged
  // JSONs that haven't been re-fetched yet.
  organization_id?: string | null
  organization_name?: string | null
  /** @deprecated #46: on the wire until `include_subagents` goes; use `subagent_count`. */
  subagents?: SubagentSummary[]
  // D8 (Cowork, 2026-05-25): sidecar.isArchived mirror. False for
  // Desktop + Claude Code. Server default-hides archived sessions;
  // when present and true, the sidebar can render an "Archived"
  // badge under the "Show archived" toggle.
  is_archived?: boolean
  // Codex plan §4.5. Other sources leave them null or empty.
  // The name that Codex gave the session.
  source_name?: string | null
  // The Codex home as ~/... (shown), and its absolute path (copied).
  source_home?: string | null
  source_home_abs?: string | null
  // #170 (Antigravity): the interface of the home the row came from.
  source_interface?: SourceInterface | null
  // Warnings to show above the messages, for example "incomplete: <reason>".
  notices?: string[]
  // The parent thread of a subagent or fork.
  parent_uuid?: string | null
  // Issue #91: Running, Open, Ended (backend/session_state.py). Null for Desktop.
  state?: SessionState | null
  // Issue #92: the machine that the shown copy came from (null for Desktop),
  // its shown label, and every machine that holds the session.
  machine_id?: string | null
  machine_label?: string | null
  machine_labels?: string[]
  // Issue #46 (Claude Code and Codex). Absent = unknown; show "—", not 0.
  // Agent transcripts and Codex subagent threads; internal runs never count here.
  subagent_count?: number
  // Claude Code acompact-* and aside_question-*, and Codex compact threads.
  internal_run_count?: number
}

// cowork-multi-org C6: workspace selector source.
// Issue #93: GET /api/tickets/{owner}/{repo}/{number}.
export interface TicketRefEntry {
  kind: 'title' | 'message' | 'branch' | 'pr_link' | string
  message_uuid: string | null
  snippet: string
}

export interface TicketSession {
  conversation_uuid: string
  name: string
  source: ConversationSource
  project_path: string | null
  entrypoint: string | null
  machine_id: string | null
  machine_label: string | null
  state: string | null
  created_at: string
  updated_at: string
  kinds: string[]
  refs: TicketRefEntry[]
}

export interface TicketPr {
  number: number
  repository: string
  url: string
  conversation_uuid: string
  timestamp: string
}

export interface TicketDetail {
  key: string
  repo: string | null
  number: number
  system: 'github' | 'linear' | 'jira' | null
  url: string | null
  sessions: TicketSession[]
  prs: TicketPr[]
}

export interface Org {
  org_id: string
  name: string | null
  is_primary: boolean
}

export interface OrgsResponse {
  authenticated: boolean
  orgs: Org[]
}

// `/api/account`: the Anthropic account the captured credentials belong
// to. Mirrors `AccountResponse` in backend/models.py. `error` is set when
// credentials exist but the identity lookup failed.
export interface AccountResponse {
  authenticated: boolean
  account_uuid: string | null
  email: string | null
  full_name: string | null
  display_name: string | null
  org_name: string | null
  error: string | null
}

export interface ImageBlockSource {
  type: 'base64' | 'url'
  // base64
  media_type?: string
  data?: string
  // url variant (claude.ai sometimes uses this for hosted refs)
  url?: string
}

export interface ContentBlock {
  // 'thinking' carries Claude's internal reasoning text (CC + extended-
  // thinking-enabled Desktop). The V1 viewer has no `case 'thinking':`
  // renderer in MessageBubble.tsx — these blocks are silently dropped
  // from the rendered output (paired with the backend search exclusion
  // in search.py:_extract_searchable_text). The type is included here
  // so the field round-trips through the API without TypeScript
  // narrowing it to `never`, and so any future "Show thinking"
  // affordance can branch on it without re-widening the union.
  //
  // Pydantic↔TS drift note (Task B, 2026-05-18): the backend
  // `ContentBlock.type` is `str` (any string), while this TS union is
  // closed. Mismatch is intentional: if Anthropic ships a new block
  // type, the BE passes it through and every consumer (MessageBubble,
  // lib/utils.ts, ConversationLightboxContext) routes through a
  // `default: return null` branch — runtime safe. Do NOT tighten the
  // BE to `Literal[...]`: that would reject new block types at the
  // ingest layer and break /api/conversations on the next Anthropic
  // release. Add the new variant to this TS union when you're ready
  // to render it.
  // 'document': only in CodeRun.media (issue #90), rendered by CodeRunBlock.
  type: 'text' | 'tool_use' | 'tool_result' | 'image' | 'thinking' | 'code_run' | 'document'
  text?: string | null
  name?: string | null // tool_use, code_run
  input?: unknown // tool_use
  content?: ContentBlock[] | null // tool_result
  id?: string | null // tool_use, code_run
  tool_use_id?: string | null // tool_result
  // Issue #90 (backend/models.py CodeRun). Set on a 'code_run' block.
  code_run?: CodeRun
  // A tool call that a Code Mode script made but that has no exact link;
  // `ambiguous_with` names the runs that were open at the time (Codex).
  from_code_mode?: boolean
  ambiguous_with?: string[]
  // Issue #91: a SendMessage call or a Codex agent message, and its other side.
  peer_ref?: PeerRef
  // Issue #46: the agent, workflow, or Codex child that this call names.
  subagent_ref?: SubagentRef
  // image content blocks (Claude Code embeds images inline as base64
  // here, alongside a sibling text block that carries the "[Image #N]"
  // marker).
  source?: ImageBlockSource | null
}

/** One tool call that a Code Mode script made (backend CodeRunCall). */
export interface CodeRunCall {
  id: string
  name: string
  input: Record<string, unknown> | null
  result: string
  is_error: boolean
  refused: boolean
  code_run_parent: string
  link_source: 'transcript_field' | 'hook_log' | 'exclusive_window' | 'caller_field'
  /** The earlier calls (indexes) whose output is in this call's input. */
  inputs_from?: number[]
}

/** A Code Mode run: Claude Code `REPL` or Codex `exec` (backend CodeRun). */
export interface CodeRun {
  language: string
  code: string
  line_count: number
  description: string | null
  status: 'completed' | 'failed' | 'terminated' | 'running' | 'unknown'
  background: boolean
  result: string | null
  stdout: string | null
  stderr: string | null
  error: string | null
  refused: string | null
  inner_calls: CodeRunCall[]
  /** The calls (indexes) whose output is in what the run returned to the model. */
  returned_from?: number[]
  /** Claude Code's note when it cut a long output; it names the file with the uncut text. */
  uncut_output_note?: string | null
  /** Images and documents (base64 `image` and `document` blocks) that went back with the run. */
  media?: ContentBlock[]
}

// Image asset metadata (thumbnail or preview variant). Returned by
// claude.ai's chat_conversations API inside Message.files / files_v2.
export interface ImageAsset {
  url: string
  file_variant?: string
  primary_color?: string
  image_width?: number
  image_height?: number
}

export interface ImageFile {
  file_kind: 'image' | string
  file_uuid: string
  file_name: string
  created_at: string
  thumbnail_url?: string
  thumbnail_asset?: ImageAsset
  preview_asset?: ImageAsset
  // Other file_kind values (e.g. 'document') exist; they're carried through
  // but the renderer only treats file_kind === 'image' specially.
}

// Pydantic↔TS contract note (Task B drift audit, 2026-05-18): the
// fields below marked optional (`?:`) — `files_v2`,
// `is_command_marker`, `is_prelude`, `assistant_canned_response_consumed`,
// `slash_command` — are ALWAYS emitted by the backend (Pydantic
// defaults at construction time). The `?` marker is a deliberate
// defensive lie that keeps frontend mock construction friction-free.
// Consumers MUST treat these as possibly-absent (`?? false` / `?? []`)
// because the type system says so, even though the runtime guarantee
// is stronger. See `backend/models.py:Message` for the full rationale.
export interface Message {
  uuid: string
  sender: 'human' | 'assistant'
  text: string
  content: ContentBlock[]
  created_at: string
  updated_at: string
  truncated: boolean
  parent_message_uuid: string | null
  attachments: unknown[]
  files: ImageFile[]
  // claude.ai sometimes ships a v2 array alongside the legacy 'files'
  // with overlapping entries. Render after deduping by file_uuid.
  files_v2?: ImageFile[]
  // CC-only flags emitted by the backend's collapse/fold/prelude passes
  // for slash-command boilerplate (V1 polish, 2026-05-12). Absent on
  // Desktop messages and on regular CC turns.
  //   - is_command_marker: this row is the synthetic "Session: /foo"
  //     marker that replaces a /exit-style triplet.
  //   - is_prelude: this marker is part of the LEADING run of session
  //     prelude markers. The ConversationPage hides these by default
  //     and surfaces them via <SessionPreludeAffordance />.
  //   - assistant_canned_response_consumed: the marker absorbed CC's
  //     literal "No response requested." reply. Carried for debugging
  //     / future UI surfacing; renderers currently ignore it.
  is_command_marker?: boolean
  is_prelude?: boolean
  assistant_canned_response_consumed?: boolean
  // Slash-command name (e.g. "/coding", "/plan") for CC command-marker
  // rows; null/undefined for any other message. V1 polish round 3,
  // 2026-05-12 — paired with the args-preservation change that puts the
  // user's real prompt text into `Message.text` when the command carried
  // `<command-args>`. The MessageBubble renders a muted
  // `<SlashCommandBadge command="/coding" />` above the body whenever
  // this is truthy. Render guard MUST be `if (message.slash_command)`
  // so empty-string / null / undefined are all skipped.
  slash_command?: string | null
  // Issue #52. The model of an assistant reply ("<synthetic>" for a row
  // that Claude Code made). For Desktop and Codex the backend fills it
  // from the conversation and sets `model_from_conversation`.
  model?: string | null
  model_from_conversation?: boolean
  // The output of a local slash command, on its marker; stderr sets the flag.
  command_output?: string | null
  command_output_is_error?: boolean
  // A `!` shell command and its output.
  shell_command?: string | null
  shell_output?: string | null
  // A notice that Claude Code wrote into the session.
  notice_kind?: NoticeKind | null
  // Issue #91: a message from another session, or an idle notice.
  peer_ref?: PeerRef
  // Issue #46: a known agent's task notification, and the assistant row's
  // Anthropic message.id (parallel calls share it). Absent when null.
  task_notification?: TaskNotification
  message_id?: string
}

/** Issue #91: the other side of a message between sessions (backend PeerRef). */
export interface PeerRef {
  kind: 'sent' | 'received' | 'idle_notice'
  msg_id: string | null
  name: string | null
  conversation_uuid: string | null
  /** null: a link at session level only. */
  message_uuid: string | null
  title: string | null
  /** 'unknown': the search index cannot answer. */
  link_state: PeerLinkState
  mode: string | null
  because_text: string | null
  because_message_uuid: string | null
  notify_message_uuid: string | null
}

export type PeerLinkState = 'linked' | 'not_in_archive' | 'unknown'

/** One entry of the "Messages with:" row. */
export interface PeerSession {
  conversation_uuid: string | null
  name: string | null
  title: string | null
  link_state: PeerLinkState
}

export type NoticeKind =
  | 'task-notification'
  | 'bash-notification'
  | 'scheduled-task'
  | 'system-reminder'
  // Antigravity SYSTEM_MESSAGE and CHECKPOINT steps (#170).
  | 'system-message'
  | 'checkpoint'

export interface CompactMarker {
  message_uuid: string
  summary_text: string
  timestamp: string
  kind: 'auto' | 'manual'
  user_prompt: string | null
}

export interface ConversationDetail extends ConversationSummary {
  messages: Message[]
  current_leaf_message_uuid: string
  file_path?: string | null
  compact_markers?: CompactMarker[]
  // CC-only count of LEADING is_prelude messages (V1 polish, 2026-05-12).
  // 0 for Desktop conversations and for CC conversations whose first
  // message isn't a slash-command marker.
  prelude_hidden_count?: number
  // D9 (Cowork, 2026-05-25): sidecar.error — a plain string the Cowork
  // harness writes when a session ended unexpectedly. The detail view
  // renders an alert banner above the message stream when non-null.
  // Null for Desktop + Claude Code (no session-fault field).
  error?: string | null
  // D10 (Cowork, 2026-05-25): sidecar.cwd — the VM sandbox path
  // (e.g. /sessions/<vm>). Detail view renders as plain text labeled
  // "Sandbox path". Null for non-Cowork sources.
  sandbox_path?: string | null
  // Codex: the forks and subagents of this thread, oldest first.
  child_uuids?: string[]
  // Issue #96: the agent transcripts of a Claude Code session (session detail only).
  subagents_found?: SubagentFound[]
  // Issue #96: set on an agent transcript; `uuid` is then the session's.
  agent_id?: string | null
  agent_description?: string | null
  // Issue #91: the sessions that this one exchanged messages with.
  peers?: PeerSession[]
  // Issue #46. Each is absent at its default (false, null, []).
  is_internal?: boolean
  internal_kind?: InternalKind
  // Agent route: 'missing' for a ghost ("Transcript not on disk").
  transcript_state?: TranscriptState
  invocations?: Invocation[]
  // "Forked from" and "Forks".
  fork_of?: ConversationLink
  forks?: ConversationLink[]
  // Claude Code continued-in links: "Continued from" and "Continued in".
  continued_from?: ConversationLink
  continued_in?: ConversationLink
}

// ---------------------------------------------------------------------------
// Issue #46 Phase 1 (backend/models.py; PLANS/contracts/46-phase1/models.md).
// ---------------------------------------------------------------------------

export type UsageSource = 'tool_result' | 'task_notification'
/** A new raw status text passes through as itself. 'launched' shows as "launched; completion not observed". */
export type InvocationOutcome =
  | 'completed'
  | 'failed'
  | 'killed'
  | 'interrupted'
  | 'launched'
  | 'unknown'
  | (string & {})
export type TranscriptState = 'present' | 'missing'
/** 'compact': Claude Code acompact-* and Codex compact threads. */
export type InternalKind = 'compact' | 'aside_question'
export type SubagentNodeKind = 'agent' | 'workflow' | 'internal' | 'fork' | 'continued' | 'ghost'
/** Topology: spawned, member. Drawn on top: messaged, forked, continued. */
export type SubagentEdgeKind = 'spawned' | 'member' | 'messaged' | 'forked' | 'continued'

/** null = unknown, never 0. */
export interface InvocationUsage {
  total_tokens: number | null
  tool_uses: number | null
  duration_ms: number | null
  source: UsageSource | null
}

export interface Invocation {
  tool_use_id: string
  prompt_id: string | null
  kind: 'spawn' | 'message'
  outcome: InvocationOutcome
  usage: InvocationUsage | null
}

export interface TaskNotification {
  task_id: string
  tool_use_id: string | null
  status: string
  summary: string | null
  result: string | null
  usage: InvocationUsage | null
}

/** agent_id null = the session itself; message_uuid null or absent = the whole transcript. */
export interface TranscriptLocator {
  session_uuid: string
  agent_id: string | null
  // Optional, as in the backend model (default None).
  message_uuid?: string | null
}

/** The target fields are set only for a verified link. */
export interface SubagentRef {
  agent_type: string | null
  description: string | null
  invocation: Invocation | null
  agent_id: string | null
  run_id: string | null
  /** Codex: the child thread. */
  conversation_uuid: string | null
  /** U-m: the target agent's meta has `isFork: true` ("forked" badge); absent = false. */
  is_fork?: boolean
  /** 'missing' for a ghost ("Transcript not on disk"); absent = present. */
  transcript_state?: TranscriptState
  /** The agent's final report (the paired tool result's text), when the files hold it. */
  result?: string | null
}

export interface ConversationLink {
  uuid: string
  title: string | null
  /** The fork point, when it is known. */
  message_uuid: string | null
}

export interface SubagentNode {
  /** Edges and `focus` use it: the agent id, or a conversation uuid (Codex, fork, continued). */
  id: string
  kind: SubagentNodeKind
  source: ConversationSource
  locator: TranscriptLocator
  title: string | null
  agent_type: string | null
  description: string | null
  model: string | null
  internal_kind: InternalKind | null
  caller_kind: 'session' | 'agent' | 'workflow' | 'unknown'
  caller_id: string | null
  tool_use_id: string | null
  link_quality: 'exact' | 'prompt_match' | 'ambiguous' | 'unresolved'
  link_candidates: string[]
  invocations: Invocation[]
  started_at: string | null
  last_write_at: string | null
  evidence: 'complete' | 'partial'
  transcript_state: TranscriptState
  workflow_run_id: string | null
  workflow_phase: string | null
}

export interface WorkflowNode {
  run_id: string
  name: string | null
  summary: string | null
  tool_use_id: string | null
  agent_ids: string[]
}

export interface SubagentEdge {
  kind: SubagentEdgeKind
  /** A node id, a workflow run_id, or the graph's session_uuid (the root). */
  source: string
  target: string
  tool_use_id: string | null
  message_uuid: string | null
}

export interface SubagentDiagnostic {
  code: string
  detail: string | null
  node_id: string | null
  // Sent only for a file that stopped parsing and keeps its last valid copy.
  stale?: boolean
  kept_fingerprint?: string | null
  current_fingerprint?: string | null
}

/** GET /api/conversations/{uuid}/subagents */
export interface SubagentGraph {
  session_uuid: string
  source: ConversationSource
  agents: SubagentNode[]
  workflows: WorkflowNode[]
  edges: SubagentEdge[]
  diagnostics: SubagentDiagnostic[]
}

export interface Step {
  locator: TranscriptLocator
  tool_use_id: string
  position: number
  prompt_id: string | null
  name: string
  input_summary: string | null
  target: string | null
  parallel_group: string | null
  result_state: 'present' | 'missing'
  /** null = no flag in the file ("no error reported"). */
  is_error: boolean | null
  started_at: string | null
  ended_at: string | null
  elapsed_ms: number | null
  turn_index: number | null
  /** Set on the one summary item of a batch larger than a page. */
  batch_size: number | null
}

export interface TokenTotals {
  input_tokens: number | null
  output_tokens: number | null
  cache_creation_input_tokens: number | null
  cache_read_input_tokens: number | null
  total_tokens: number | null
}

export interface StepAggregates {
  calls_by_tool: Record<string, number>
  error_count: number
  tokens: TokenTotals
}

export interface StepsCoverage {
  records: number
  records_with_usage: number
}

/** GET /api/conversations/{uuid}/steps */
export interface StepsPage {
  items: Step[]
  cursor_before: string | null
  cursor_after: string | null
  total_count: number
  aggregates: StepAggregates
  coverage: StepsCoverage
  diagnostics: SubagentDiagnostic[]
}

export interface SubagentFound {
  agent_id: string
  agent_description: string | null
}

export interface MessageNode {
  message: Message
  children: MessageNode[]
}

export interface ConversationTree {
  uuid: string
  root_messages: MessageNode[]
  active_path: string[]
}

// Search types

/**
 * Structured highlight fragment (Phase-2 Workstream A wire-format
 * addition). The FTS5 fast path emits a list of these so the
 * renderer can wrap matches in `<mark>` without parsing inline
 * HTML and without a sanitizer dependency. Each fragment is
 * either plain text (`mark: false`) or a highlighted match
 * (`mark: true`); concatenating `fragment.text` in order
 * reconstructs the rendered snippet.
 */
export interface SnippetFragment {
  text: string
  mark: boolean
}

export interface MessageSnippet {
  message_uuid: string
  sender: string
  snippet: string
  match_start: number
  match_end: number
  created_at: string | null
  /** Structured highlight fragments populated by the FTS5 fast path
   *  (context_size='snippet'). null on the linear-scan fallback and
   *  on context_size='full' responses; in that case the renderer
   *  falls back to the legacy snippet + match_start/match_end +
   *  live-query token scan logic. */
  fragments?: SnippetFragment[] | null
}

export interface SearchResult {
  conversation_uuid: string
  conversation_name: string
  conversation_updated_at: string
  conversation_created_at: string
  project_name: string | null
  matching_messages: MessageSnippet[]
  // Issue #96: a hit inside an agent transcript of the session `conversation_uuid`.
  agent_id?: string | null
  agent_description?: string | null
}

/**
 * Wrapped /api/search response. Mirrors backend `SearchResponse`
 * (backend/models.py). The four fields tell the UI when the FTS5
 * fast path's LIMIT clipped the result set so the sidebar can render
 * a truncation footer instead of silently capping.
 *
 *   * `results` keeps the existing per-conversation rollup. The
 *     SearchPanel renders the same MessageSnippet cards it always
 *     did; the envelope is purely additive.
 *   * `total_messages_matched` is the exact FTS5 COUNT(*) under the
 *     query's WHERE clauses (message-level, not conversation-level).
 *   * `returned_messages` is the number of body-match rows the FTS5
 *     query returned, capped at the HTTP route's LIMIT (1000).
 *   * `truncated` is derived as `returned_messages <
 *     total_messages_matched`. Carried explicitly so callers don't
 *     have to recompute.
 */
export interface SearchResponse {
  results: SearchResult[]
  total_messages_matched: number
  returned_messages: number
  truncated: boolean
  /** Issue #90, #80 option B: the archive holds at least one Code Mode run. */
  has_code_runs?: boolean
}

/**
 * Runtime predicate for the `/api/search` envelope.
 *
 * Replaces `res.json() as Promise<SearchResponse>` casts in `lib/api.ts`:
 * the cast was a runtime lie — TypeScript trusted it, but a backend
 * shape regression would propagate undefined through `results.map(...)`
 * and crash the SearchPanel with no actionable error.
 *
 * Validates only the 4 top-level required fields. Per-result shape
 * (SearchResult, MessageSnippet) is downstream of this gate; if the
 * envelope is right but a result is malformed, downstream rendering
 * still throws — but the error will be local to a single card, not the
 * whole panel.
 */
export function isSearchResponse(v: unknown): v is SearchResponse {
  if (typeof v !== 'object' || v === null || Array.isArray(v)) return false
  const obj = v as Record<string, unknown>
  return (
    Array.isArray(obj.results) &&
    typeof obj.total_messages_matched === 'number' &&
    typeof obj.returned_messages === 'number' &&
    typeof obj.truncated === 'boolean'
  )
}

// Filter types

export type SourceFilter = 'all' | ConversationSource

export type SortField = 'updated_at' | 'created_at' | 'name' | 'project'
export type SortOrder = 'asc' | 'desc'

// Runtime predicates for the closed string unions above. shadcn
// `<Select>` (and Radix RadioGroup) hand callers a `string` from
// onValueChange, not the narrow union — the old `setX(v as SortField)`
// callsites in Sidebar / SearchPanel were runtime lies. Use these
// predicates to silently reject unknown values instead of writing
// garbage to a typed setter (which would propagate into the backend
// query string, e.g. `?source=garbage`).
const SOURCE_FILTERS: readonly string[] = ['all', ...generatedSources.map((s) => s.id)]
const SORT_FIELDS: readonly SortField[] = [
  'updated_at',
  'created_at',
  'name',
  'project',
]

export function isSourceFilter(v: unknown): v is SourceFilter {
  return typeof v === 'string' && (SOURCE_FILTERS as readonly string[]).includes(v)
}

export function isSortField(v: unknown): v is SortField {
  return typeof v === 'string' && (SORT_FIELDS as readonly string[]).includes(v)
}

export interface ConversationFilters {
  search?: string
  starred?: boolean
  model?: string
  source?: SourceFilter
  sort?: SortField
  sortOrder?: SortOrder
  includePhantom?: boolean
  // D8 (Cowork, 2026-05-25): include archived Cowork sessions
  // (sidecar.isArchived=true). Defaults to false server-side; the
  // sidebar's "Show archived" toggle flips this true.
  showArchived?: boolean
  // cowork-multi-org C6: filter conversations by workspace.
  organization_id?: string
}

// Bookmark types

export interface Bookmark {
  id: string
  conversation_id: string
  message_uuid: string
  source: 'claude_code' | 'claude_desktop'
  created_at: string
  note: string
  snippet: string
  // Issue #96: a message of this agent transcript of the session. The
  // identity is (conversation_id, agent_id, message_uuid).
  agent_id?: string | null
  agent_description?: string | null
}

// Config types

export interface AppConfig {
  data_dir: string
  // Layer 3 of PLANS/2026.05.18-config-corruption-safe-mode.md.
  //
  // Mirrors `Settings.config_corrupt_reason` on the backend. ``null``
  // when ``config.json`` parsed cleanly; a one-line human-readable
  // string (path + exception name + message) when it didn't. The
  // ``ConfigCorruptionBanner`` component renders this verbatim at the
  // top of the app shell — Layer 2's writer gates refuse mutations
  // while this is non-null, so users need to know the path of the
  // file to fix.
  config_corrupt_reason: string | null
  // The installed release (`mcp_server.__version__`), shown in the
  // Settings page's About section. Optional: servers before 2026-10-21
  // do not send it.
  version?: string
  // The home folder of the user that runs the server, so the page can
  // show project paths as ~/... (PLANS/2026.10.26-list-project-key.md).
  // Absent from an older server: the page then shows absolute paths.
  home_dir?: string
  // Plan D13: set while the cloud-sync gate is closed, null when it is
  // open. Absent from an older server. CloudSyncGateBanner reads it.
  cloud_sync_gate?: CloudSyncGate | null
}

// The closed cloud-sync gate: the provider name, the synced write target,
// and the data folder that the consent route must get back.
export interface CloudSyncGate {
  provider: string
  folder: string
  data_dir: string
}

export interface AppConfigStats extends AppConfig {
  conversation_count: number
}

// PLANS/2026.05.26-watcher-install-detection.md Phase 3:
// Shape of /api/health/watcher. The WatcherMissingBanner reads this
// and renders preventatively when `installed: false`.
export interface WatcherHealth {
  installed: boolean
  platform: string
  install_command: string
  docs_url: string
}

// API Error

export class ApiError extends Error {
  status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}
// Issue #92: the Machines settings (backend/routers/machines.py).
/** D2: the other key of a machine: the old one (an accepted change), or the refused one. */
export interface KeyChanged {
  fingerprint: string
  seen?: string | null
}

export interface MachineInfo {
  machine_id: string
  label: string
  is_this_machine: boolean
  session_count: number
  /** This machine: its own fingerprint. Another machine: the recorded key; null before signed data. */
  fingerprint?: string | null
  require_key?: boolean
  key_changed?: KeyChanged | null
}

export interface CloudSyncBlock {
  provider: string
  folder: string
}

export interface MachinesResponse {
  this_machine_id: string | null
  /** D2: this machine's signing-key fingerprint. */
  this_fingerprint?: string | null
  machines: MachineInfo[]
  shared_archive_dir: string | null
  shared_archive_block: CloudSyncBlock | null
}

export type ExportMode = 'off' | 'export' | 'receive-only'
// Keep in step with the `machine_folder` values of `sources.generated.json`.
export type MachineSource = 'claude-code' | 'cowork' | 'codex' | 'antigravity'

export interface AllowRule {
  source?: MachineSource | null
  project?: string | null
}

export interface ExportRules {
  version: number
  mode: ExportMode
  allow: AllowRule[]
  deny: string[]
  since?: string | null
}

export interface ExportPreview {
  files: { path: string; bytes: number; source: MachineSource; project?: string | null }[]
  file_count: number
  total_bytes: number
}

export interface ImportResult {
  machine_id: string
  label?: string | null
  counts: Record<string, number>
  warnings: string[]
  /** D2: the fingerprint of the key that signed the bundle. */
  fingerprint?: string
  key_warning?: string | null
}

export interface SharedFolderState {
  shared_archive_dir: string | null
  shared_archive_block: CloudSyncBlock | null
}
