/**
 * The links of a session's Details to the transcripts and conversations
 * around it (UX.md §19).
 *
 *   - SubagentsDetailRow (issue #96): the "Subagents:" row, one link per
 *     agent transcript that discovery found.
 *   - ConversationLinkRows (issue #46, U-g): "Forked from" and "Forks", and
 *     for a Claude Code continuation "Continued from" and "Continued in"
 *     (ui-words.md §4). The backend fills both ends of each link, for Claude
 *     Code and Codex, so the rows need no other call. A link opens the other
 *     conversation at the fork point when it is known.
 *
 * The agent route's breadcrumb is `components/subagents/AgentBreadcrumb.tsx`.
 */
import { Link } from 'react-router'
import { Bot } from 'lucide-react'
import type { ConversationDetail, ConversationLink } from '@/lib/types'

const ROW = 'flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-zinc-400 dark:text-zinc-500'
const LINK = 'text-blue-600 hover:underline dark:text-blue-400'

function agentLabel(agentId: string, description?: string | null): string {
  return description || agentId
}

function agentPath(sessionUuid: string, agentId: string): string {
  return `/conversations/${sessionUuid}/agents/${encodeURIComponent(agentId)}`
}

export function SubagentsDetailRow({ conversation }: { conversation: ConversationDetail }) {
  const agents = conversation.subagents_found ?? []
  if (agents.length === 0) return null
  return (
    <div className={ROW} data-testid="details-subagents">
      <Bot className="h-3 w-3" />
      <span className="text-zinc-500">Subagents:</span>
      {agents.map((a) => (
        <Link key={a.agent_id} to={agentPath(conversation.uuid, a.agent_id)} className={LINK}>
          {agentLabel(a.agent_id, a.agent_description)}
        </Link>
      ))}
    </div>
  )
}

/** The other conversation, at the fork point when it is known. */
function conversationLinkHref(link: ConversationLink): string {
  const path = `/conversations/${encodeURIComponent(link.uuid)}`
  return link.message_uuid ? `${path}?highlight=${encodeURIComponent(link.message_uuid)}` : path
}

export function ConversationLinkRows({ conversation }: { conversation: ConversationDetail }) {
  const one = (l: ConversationLink | null | undefined) => (l ? [l] : [])
  const rows: [testId: string, words: string, links: ConversationLink[]][] = [
    ['fork-of-row', 'Forked from', one(conversation.fork_of)],
    ['forks-row', 'Forks', conversation.forks ?? []],
    ['continued-from-row', 'Continued from', one(conversation.continued_from)],
    ['continued-in-row', 'Continued in', one(conversation.continued_in)],
  ]
  return rows
    .filter(([, , links]) => links.length > 0)
    .map(([testId, words, links]) => (
      <div key={testId} className={ROW} data-testid={testId}>
        <span className="text-zinc-500">{words}</span>
        {links.map((l) => (
          <Link key={l.uuid} to={conversationLinkHref(l)} className={LINK}>
            {l.title || l.uuid}
          </Link>
        ))}
      </div>
    ))
}
