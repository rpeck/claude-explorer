/**
 * The breadcrumb of an agent route and of a Codex subagent thread (issue #46,
 * UX.md §19): one link per level, from the session down to the open page,
 * built from the `?resolve=` graph. A link to a caller opens it at the call
 * (`?tool=<toolUseId>`): the call shows, with a highlight, also with Show
 * Tools off. A workflow level has no transcript, so it opens the Subagents
 * tab with the run in focus.
 *
 * Until the graph answers (or when it has no ancestry for the node), an agent
 * page shows "Session › <label>", and a Codex thread shows no breadcrumb.
 */
import { Fragment } from 'react'
import { Link } from 'react-router'
import { Bot } from 'lucide-react'
import { useSubagentGraph } from '@/hooks/useSubagentGraph'
import { ActivityLink } from '@/components/messages/ActivityLink'
import type { SubagentGraph } from '@/lib/types'
import { ancestry, nodeHref } from './graphLinks'

export interface AgentBreadcrumbProps {
  /** The session of the URL (for a Codex thread, the thread itself). */
  sessionUuid: string
  /** The agent of the page; null on a Codex thread (the node is the thread). */
  agentId?: string | null
  /** The open page's name, the last level. Default: the agent id. */
  label?: string
}

const LINK = 'text-blue-600 hover:underline dark:text-blue-400'

function levelLabel(graph: SubagentGraph, id: string): string {
  if (id === graph.session_uuid) return 'Session'
  const wf = graph.workflows.find((w) => w.run_id === id)
  if (wf) return wf.name ? `Workflow: ${wf.name}` : 'Workflow'
  const node = graph.agents.find((a) => a.id === id)
  return node?.description || node?.title || node?.agent_type || id
}

export function AgentBreadcrumb({ sessionUuid, agentId = null, label }: AgentBreadcrumbProps) {
  const nodeId = agentId ?? sessionUuid
  const { data: graph } = useSubagentGraph(sessionUuid, nodeId)
  const chain = graph ? ancestry(graph, nodeId) : []
  if (!agentId && chain.length === 0) return null

  // Each level: its words, and its page (null: a workflow run, opened in Activity).
  const levels = graph
    ? chain.map((e) => ({ id: e.source, text: levelLabel(graph, e.source), href: nodeHref(graph, e.source, e.tool_use_id) }))
    : []
  // An agent belongs to the session of its URL, also when no caller is linked.
  if (agentId && (!graph || chain[0]?.source !== graph.session_uuid)) {
    levels.unshift({ id: sessionUuid, text: 'Session', href: `/conversations/${encodeURIComponent(sessionUuid)}` })
  }

  return (
    <nav aria-label="Breadcrumb" data-testid="agent-breadcrumb" className="mb-1 text-xs text-zinc-500 dark:text-zinc-400">
      <ol className="flex flex-wrap items-center gap-1">
        {levels.map((level) => (
          <Fragment key={level.id}>
            <li>
              {level.href ? (
                <Link to={level.href} className={LINK}>
                  {level.text}
                </Link>
              ) : (
                <ActivityLink to={{ tab: 'subagents', center: graph?.session_uuid, focus: level.id }} className={LINK}>
                  {level.text}
                </ActivityLink>
              )}
            </li>
            <li aria-hidden="true">›</li>
          </Fragment>
        ))}
        <li aria-current="page" className="flex items-center gap-1">
          <Bot className="h-3 w-3 text-purple-500" />
          <span>{label ?? nodeId}</span>
        </li>
      </ol>
    </nav>
  )
}
