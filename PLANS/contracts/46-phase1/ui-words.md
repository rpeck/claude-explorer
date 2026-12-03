# Issue #46 Phase 1: the UI words

- **Rule:** every Phase 1 UI string is here. A UI task uses these words exactly; a test may assert them. A change of a word changes this file first.
- **Pane names:** Conversation List, Conversation Pane, Search Pane (Title Case).
- `<N>`, `<name>`, and similar are placeholders.

## 1. Activity page

| Where | Words |
|---|---|
| Tabs | "Messages", "Code Mode", "Subagents" (the disabled "Subagents: coming in #46" goes away) |
| Scope switch | "This session", "This list" |
| "This session" disabled, tooltip | "Open a conversation to see its session" |
| Desktop center (AT3) | "Activity is not available for this source" |
| Center hidden by the sidebar's filters (M4) | "This session is hidden by the Conversation List filters" |
| List scope, every count 0 | "No subagent transcripts or internal runs reported in these <N> sessions. Expand a session to inspect its activity." |
| List scope totals (P1-21) | "<N> sessions · <a> with subagent transcripts · <b> subagents · <c> internal runs" ("1 session"); a sum over an unknown count is "at least <N>". Plain numbers, no separators |
| List scope session row (P1-21) | "<name>" ("Untitled" without one), then "<N> subagents · <N> internal runs · <last activity>" ("1 subagent", "1 internal run"; "—" for an unknown count; a Desktop chat counts 0) |
| List scope pager (P1-21) | "Earlier", "Sessions <a>–<b> of <N>", "Later" |
| List scope groups, accessible names (P1-21) | "Scope" (the scope switch), "Sessions" (the session rows) |
| Empty list scope actions | "Show all projects", "Show older sessions", "Clear active filter" |
| View switch | "Tree", "Graph" |
| Layer switches | "Subagents", "Tool calls" |
| Both layers off | "Both layers are hidden" |
| Subagents switch disabled, tooltip | "This session has no subagents" |
| Focus action | "Focus" |
| Tool calls off while focused | "Show calls" |
| Paging | "Earlier", "Later", "Next page" |
| Error notice | "No errors in inspected activity" (never "No errors") |
| Graph request failed (P1-18) | "Could not load the subagents." |
| `focus` names no node of the graph (P1-18, H7) | "No subagent <id> in this session" |
| Own-call chips of the anchor (P1-18, G6) | "own calls", then the top 3 tools as "<tool> (<N>)", then "more" when there are more tools |
| Graph node actions (P1-19) | "Focus", "Expand", "Collapse", "Calls" (pressed while that node's calls show) |
| Graph pane, accessible name (P1-19) | "Subagent graph" |
| Graph calls, region name (P1-19) | "Calls of <name>" (<name>: "Session", "Agent", ...) |
| Graph node, accessible name (P1-19, G8) | "<kind words>: <detail>", then ", Transcript not on disk" for a ghost, then ", <outcome words>"; " (<id>)" only when two names would be the same |

## 2. Node kinds and groups

| `kind` | Label | Notes |
|---|---|---|
| `agent` | "Agent" | Shows `agent_type` and `description` when known |
| `workflow` | "Workflow agent" | Under its "Workflow: <name>" node |
| (`WorkflowNode`) | "Workflow: <name>" | "Workflow" when the name is unknown |
| `internal` | "Compaction" (`internal_kind: compact`), "Side question" (`aside_question`) | Also the agent route's title for an internal run |
| `fork` | "Fork" | Never "Subagent" |
| `continued` | "Continued" | Never "Fork" |
| `ghost` | "Agent" plus "Transcript not on disk" | |

| Group | Words |
|---|---|
| Agents with no call link | "Unlinked" |
| Internal runs, folded (open for an internal-only session) | "Internal runs (<N>)" |

## 3. Outcomes

| `outcome` | Words |
|---|---|
| `completed` | "completed" |
| `failed` | "failed" |
| `killed` | "killed" |
| `interrupted` | "interrupted" |
| `launched` | "launched; completion not observed" (never "running") |
| `unknown` | "unknown" |
| a new raw status | the raw text |

- Usage coverage: "<k> of <n> invocations report usage".
- An unknown counter: "—", never 0.
- `is_error: null`: "no error reported", never a success color.

## 4. Conversation header and agent route

| Where | Words |
|---|---|
| Fork, link to the source | "Forked from" <title> |
| Source, links to its forks | "Forks" <title>, <title>, ... |
| Claude Code continuation, link to the session before | "Continued from" <title> |
| Claude Code continuation, link to the session after | "Continued in" <title> |
| Ghost agent route | "Transcript not on disk" |
| Details row action (P1-17) | "Show in Activity" |
| Agent block actions (P1-16) | "Open agent", "Show steps", "Raw input", "Result" |
| Agent block badge, `is_fork` (P1-16) | "forked" |
| Agent block, ghost target (P1-16) | "Transcript not on disk" |
| Agent block steps (P1-16) | "Loading steps…", "Steps unavailable" |
| Async launch result (P1-16) | "Async agent launched" |
| Task notification card toggle (P1-16) | "Raw" |
| Task notification card (P1-16) | "Subagent finished" |
| Toolbar button | "Activity" |

- "Forked from" and "Forks" replace the Codex "Parent:" and "Forks and subagents:" rows of `CodexHistoryLinks.tsx` (§9 H7). A Codex subagent thread links to its parent through the breadcrumb, not these rows.

## 5. The internal-runs toggle (U-f, P1-28)

- **Label:** "Include internal runs in search and MCP"
- **Help text:** "Internal runs are runs that the agent starts by itself: Claude Code compactions and side questions, and Codex compactions. They always show in the Activity page's \"Internal runs\" group. Turn this on to search them and to let MCP clients list and read them, for example to have Claude Code study how old sessions were compacted."
- **Default:** off.
- **Where:** the Settings page, in a section titled "Search" (P1-28a).

## 6. Conversation List (P1-20)

| Where | Words |
|---|---|
| Subagent badge on a row (`data-testid="list-row-subagent-badge"`) | the robot icon and "<N>" |
| Badge tooltip and accessible name | "Show <N> subagents in Activity"; for 1, "Show 1 subagent in Activity" |
| Count 0 or unknown | no badge |
