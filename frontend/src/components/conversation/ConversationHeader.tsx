/**
 * ConversationHeader — title + source badge + metadata + details
 * collapsible. The static-information cluster that lives at the top of
 * the conversation detail pane, above the toolbar action cluster.
 *
 * Renders:
 *   - Conversation title (truncated, "Untitled" fallback). Its emoji are
 *     grayscale (TitleText, issue #44), and a hover shows the exact title.
 *   - Icon-only copy button for the session name (only when the session
 *     has a name: "Untitled" is not its name)
 *   - PinScopeButton (turns the title into a search-scope pin)
 *   - ListFilterButton (Claude Code only: filter the Conversation List
 *     to this project or path)
 *   - Source badge (Code/Cowork/Desktop), model badge, date, message
 *     count, and "View branches" button when has_branches.
 *   - NoticeList: the conversation's `notices`, above the messages
 *   - <details> collapsible (open by default) with:
 *       * Claude Code: project_path + git_branch copy buttons, after
 *         their "Project:" and "Branch:" labels
 *       * Claude Cowork: sandbox_path copy button, after its
 *         "Sandbox path:" label
 *       * UUID copy button, after "Session ID:" (every source but Codex
 *         and Antigravity)
 *       * Codex: "Thread ID", "Codex name" (or "none"), and "Codex home"
 *       * Antigravity: "Conversation ID", "Antigravity home", "Interface"
 *       * Any source: "Forked from", "Forks", "Continued from", and
 *         "Continued in" (ConversationLinkRows, issue #46)
 *       * file_path copy button, after "File:" (when present)
 *       * Claude Code: the "Subagents:" links (SubagentsDetailRow, issue #96)
 *       * Any source: the "Messages with:" links (PeerSessionsRow, issue #91)
 *   - On an agent page (issue #96, #46): the breadcrumb above the title
 *     (AgentBreadcrumb, one link per level), the invocation header
 *     (AgentInvocations), "Transcript not on disk" for a ghost, and an
 *     "Agent ID:" row with "Show in Activity". An internal run's title is
 *     its kind ("Compaction", "Side question"). A Codex thread with a
 *     parent gets the breadcrumb too.
 *
 * Every copy button is a CopyValueButton, which owns its own "copied"
 * state and copies the exact API value (UX.md, "Conversation header:
 * copy buttons"; PLANS/2026.10.28-header-copy-buttons.md).
 *
 * Props:
 *   - `conversation`: data
 *   - `onOpenTree`: opens the TreeViewModal (state owned by parent)
 *
 * Extracted from ConversationPage.tsx (2026-05-31, Commit 5 of
 * PLANS/2026.05.31-conversationpage-decomposition.md). Behavior-preserving.
 */
import { GitBranch, FolderCode, ChevronDown } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { PinScopeButton } from '@/components/search/PinScopeButton'
import { ListFilterButton } from '@/components/conversation/ListFilterButton'
import { CopyValueButton } from '@/components/conversation/CopyValueButton'
import { SourceBadge } from '@/components/conversation/SourceBadge'
import { SessionStateChip } from '@/components/messages/SessionStateChip'
import { MachineChip } from '@/components/settings/MachineChip'
import { NoticeList } from '@/components/conversation/NoticeList'
import { PeerSessionsRow } from '@/components/conversation/PeerSessionsRow'
import { EntrypointChip } from '@/components/tickets/EntrypointChip'
import { TicketsRow } from '@/components/tickets/TicketsRow'
import { PrsRow } from '@/components/tickets/PrsRow'
import { ConversationLinkRows, SubagentsDetailRow } from '@/components/conversation/SubagentLinks'
import { AgentBreadcrumb } from '@/components/subagents/AgentBreadcrumb'
import { AgentInvocations } from '@/components/subagents/AgentInvocations'
import { ActivityLink } from '@/components/messages/ActivityLink'
import { INTERNAL_WORDS } from '@/components/message/blocks/agentFormat'
import { TitleText } from '@/components/TitleText'
import { formatFullDate } from '@/lib/utils'
import { modelDisplayName } from '@/lib/modelName'
import { sourceHas } from '@/lib/sources'
import type { ConversationDetail } from '@/lib/types'

interface ConversationHeaderProps {
  conversation: ConversationDetail
  onOpenTree: () => void
}

export function ConversationHeader({ conversation, onOpenTree }: ConversationHeaderProps) {
  const agentId = conversation.agent_id ?? null
  const internal = conversation.is_internal && conversation.internal_kind ? INTERNAL_WORDS[conversation.internal_kind] : null
  const title = internal ?? (conversation.name || 'Untitled')
  // A Codex thread or an Antigravity conversation with a parent is a node of its root's graph (models.md §4.11).
  const codexChild = (conversation.source === 'CODEX' || conversation.source === 'ANTIGRAVITY') && !!conversation.parent_uuid
  return (
    <div className="min-w-0">
      {agentId ? (
        <AgentBreadcrumb
          sessionUuid={conversation.uuid}
          agentId={agentId}
          label={internal ?? (conversation.agent_description || agentId)}
        />
      ) : (
        codexChild && <AgentBreadcrumb sessionUuid={conversation.uuid} label={title} />
      )}
      <div className="flex items-center gap-2">
        <h1
          className="truncate text-xl font-semibold text-zinc-900 dark:text-zinc-100"
          title={internal ?? (conversation.name || undefined)}
        >
          <TitleText text={title} />
        </h1>
        {/* D1: an unnamed session has no title copy button, because
            "Untitled" is not its name. */}
        {conversation.name && (
          <CopyValueButton value={conversation.name} label="session name" iconOnly />
        )}
        <PinScopeButton
          conversationUuid={conversation.uuid}
          conversationName={conversation.name || 'Untitled'}
          projectPath={conversation.project_path}
          projectName={conversation.project_path?.split('/').filter(Boolean).pop() || null}
        />
        {sourceHas(conversation.source, 'has_projects') && conversation.project_path && (
          <ListFilterButton
            projectPath={conversation.project_path}
            // The backend's project_name: the last folder of the path.
            projectName={
              conversation.project_name ||
              conversation.project_path.split('/').filter(Boolean).pop() ||
              conversation.project_path
            }
          />
        )}
      </div>
      <div className="mt-1 flex items-center gap-3 text-sm text-zinc-500 dark:text-zinc-400">
        {/* F12 (2026-05-29) → SourceBadge (2026-05-30 P1.2): Cowork is
            a first-class source. The three-way source→icon+color map
            lives in SourceBadge so a future source rename / recolor
            / addition is a single-file change. */}
        <SourceBadge source={conversation.source} variant="header" sourceInterface={conversation.source_interface} />
        <SessionStateChip state={conversation.state} />
        <EntrypointChip entrypoint={conversation.entrypoint} />
        <MachineChip
          machineId={conversation.machine_id}
          label={conversation.machine_label}
          labels={conversation.machine_labels}
        />
        <Badge variant="secondary" data-testid="model-badge" title={conversation.model}>
          {modelDisplayName(conversation.model)}
        </Badge>
        <span>{formatFullDate(conversation.created_at)}</span>
        <span>{conversation.message_count} messages</span>
        {conversation.has_branches && (
          <button
            type="button"
            onClick={onOpenTree}
            className="flex items-center gap-1 rounded px-1.5 py-0.5 text-amber-600 hover:bg-amber-50 dark:text-amber-400 dark:hover:bg-amber-950"
          >
            <GitBranch className="h-3 w-3" />
            View branches
          </button>
        )}
      </div>
      {conversation.transcript_state === 'missing' && (
        <p data-testid="transcript-missing" className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
          Transcript not on disk
        </p>
      )}
      {conversation.invocations && conversation.invocations.length > 0 && (
        <AgentInvocations sessionUuid={conversation.uuid} agentId={agentId} invocations={conversation.invocations} />
      )}
      <details open className="group mt-1 grid grid-cols-[auto_1fr] items-start gap-x-3">
        <summary
          className="flex cursor-pointer list-none items-center gap-1 text-xs text-zinc-400 hover:text-zinc-600 dark:text-zinc-500 dark:hover:text-zinc-300 [&::-webkit-details-marker]:hidden"
          title="Show conversation details"
        >
          <ChevronDown className="h-3 w-3 transition-transform group-open:rotate-0 -rotate-90" />
          <span>Details</span>
        </summary>
        <div className="space-y-0.5">
          {sourceHas(conversation.source, 'has_projects') && conversation.project_path && (
            <div className={DETAIL_ROW}>
              <FolderCode className="h-3 w-3" />
              <span className="text-zinc-500">Project:</span>
              <CopyValueButton value={conversation.project_path} label="project path">
                <span>{conversation.project_path}</span>
              </CopyValueButton>
              {conversation.git_branch && (
                <>
                  <GitBranch className="ml-2 h-3 w-3" />
                  <span className="text-zinc-500">Branch:</span>
                  <CopyValueButton value={conversation.git_branch} label="git branch">
                    <span>{conversation.git_branch}</span>
                  </CopyValueButton>
                </>
              )}
            </div>
          )}
          {/* D10 (Cowork): label cwd as "Sandbox path" — it's
              typically /sessions/<vm>, not a host filesystem path,
              so don't render it as a link. It still gets a copy
              button, like every other value in the header. */}
          {conversation.source === 'CLAUDE_COWORK' && conversation.sandbox_path && (
            <div
              className="flex items-center gap-1 text-xs text-zinc-400 dark:text-zinc-500"
              data-testid="cowork-sandbox-path"
            >
              <FolderCode className="h-3 w-3" />
              <span className="text-zinc-500">Sandbox path:</span>
              <CopyValueButton value={conversation.sandbox_path} label="sandbox path">
                <span>{conversation.sandbox_path}</span>
              </CopyValueButton>
            </div>
          )}
          {conversation.source === 'CODEX' ? (
            <CodexDetails conversation={conversation} />
          ) : conversation.source === 'ANTIGRAVITY' ? (
            <AntigravityDetails conversation={conversation} />
          ) : (
            <div className={DETAIL_ROW}>
              <span className="text-zinc-500">Session ID:</span>
              <CopyValueButton value={conversation.uuid} label="UUID">
                <span>{conversation.uuid}</span>
              </CopyValueButton>
              {/* Desktop has no Activity (sources.md); an agent route has its own link below. */}
              {!agentId && conversation.source !== 'CLAUDE_AI' && <ShowInActivity center={conversation.uuid} />}
            </div>
          )}
          {agentId && (
            <div className={DETAIL_ROW}>
              <span className="text-zinc-500">Agent ID:</span>
              <CopyValueButton value={agentId} label="agent ID">
                <span>{agentId}</span>
              </CopyValueButton>
              <ShowInActivity center={conversation.uuid} focus={agentId} />
            </div>
          )}
          <ConversationLinkRows conversation={conversation} />
          {conversation.file_path && (
            <div className={DETAIL_ROW}>
              <span className="text-zinc-500">File:</span>
              <CopyValueButton value={conversation.file_path} label="file path">
                <span className="truncate max-w-lg">{conversation.file_path}</span>
              </CopyValueButton>
            </div>
          )}
          <SubagentsDetailRow conversation={conversation} />
          <PeerSessionsRow conversation={conversation} />
          {/* Data without named_keys (an older server) keeps the old row. */}
          <TicketsRow tickets={conversation.named_keys ?? conversation.tickets} />
          <PrsRow prKeys={conversation.pr_keys} />
        </div>
      </details>
      <NoticeList notices={conversation.notices ?? []} />
    </div>
  )
}

const DETAIL_ROW = 'flex items-center gap-1 text-xs text-zinc-400 dark:text-zinc-500'

/** Issue #46: the Subagents tab of the Activity page on this conversation, focused on a node when given. */
function ShowInActivity({ center, focus = null }: { center: string; focus?: string | null }) {
  return (
    <ActivityLink
      to={{ tab: 'subagents', center, focus }}
      data-testid="details-show-in-activity"
      className="ml-2 text-blue-600 hover:underline dark:text-blue-400"
    >
      Show in Activity
    </ActivityLink>
  )
}

/** Codex plan §4.5 and D8: the thread ID is what `codex resume <id>` takes. */
function CodexDetails({ conversation }: { conversation: ConversationDetail }) {
  const home = conversation.source_home
  return (
    <>
      <div className={DETAIL_ROW}>
        <span className="text-zinc-500">Thread ID:</span>
        <CopyValueButton value={conversation.uuid} label="thread ID">
          <span>{conversation.uuid}</span>
        </CopyValueButton>
        <ShowInActivity center={conversation.uuid} focus={conversation.parent_uuid ? conversation.uuid : null} />
      </div>
      <div className={DETAIL_ROW}>
        <span className="text-zinc-500">Codex name:</span>
        {conversation.source_name ? (
          <CopyValueButton value={conversation.source_name} label="Codex name">
            <span>{conversation.source_name}</span>
          </CopyValueButton>
        ) : (
          <span>none</span>
        )}
      </div>
      {home && (
        <div className={DETAIL_ROW}>
          <span className="text-zinc-500">Codex home:</span>
          {/* D14: show ~/..., copy the absolute path. */}
          <CopyValueButton value={conversation.source_home_abs || home} label="Codex home">
            <span>{home}</span>
          </CopyValueButton>
        </div>
      )}
    </>
  )
}

/** #170 (plan A4, A5): the conversation ID is what `agy --conversation <id>` takes. G5: Activity as for Codex. */
function AntigravityDetails({ conversation }: { conversation: ConversationDetail }) {
  const home = conversation.source_home
  return (
    <>
      <div className={DETAIL_ROW}>
        <span className="text-zinc-500">Conversation ID:</span>
        <CopyValueButton value={conversation.uuid} label="conversation ID">
          <span>{conversation.uuid}</span>
        </CopyValueButton>
        <ShowInActivity center={conversation.uuid} focus={conversation.parent_uuid ? conversation.uuid : null} />
      </div>
      {home && (
        <div className={DETAIL_ROW}>
          <span className="text-zinc-500">Antigravity home:</span>
          {/* As Codex D14: show ~/..., copy the absolute path. */}
          <CopyValueButton value={conversation.source_home_abs || home} label="Antigravity home">
            <span>{home}</span>
          </CopyValueButton>
        </div>
      )}
      {conversation.source_interface && (
        <div className={DETAIL_ROW}>
          <span className="text-zinc-500">Interface:</span>
          <CopyValueButton value={conversation.source_interface} label="interface">
            <span data-testid="antigravity-interface">{conversation.source_interface}</span>
          </CopyValueButton>
        </div>
      )}
    </>
  )
}
