/**
 * The invocation header of an agent route (issue #46, UX.md §19): the latest
 * outcome, the usage totals with their coverage ("<k> of <n> invocations
 * report usage", ui-words.md §3), and, for an agent invoked more than once,
 * one line per invocation that opens its call in the caller.
 */
import { Link } from 'react-router'
import { useSubagentGraph } from '@/hooks/useSubagentGraph'
import { cn } from '@/lib/utils'
import { outcomeClass, outcomeWords, usageParts } from '@/components/message/blocks/agentFormat'
import type { Invocation, InvocationUsage } from '@/lib/types'
import { nodeHref } from './graphLinks'

export interface AgentInvocationsProps {
  sessionUuid: string
  agentId?: string | null
  /** Oldest first. */
  invocations: Invocation[]
}

const COUNTERS = ['total_tokens', 'tool_uses', 'duration_ms'] as const

const reports = (u: InvocationUsage | null) => !!u && COUNTERS.some((c) => u[c] != null)

/** Each counter summed over the invocations that report it; null when none does. */
function usageTotals(invocations: Invocation[]): InvocationUsage {
  const total: InvocationUsage = { total_tokens: null, tool_uses: null, duration_ms: null, source: null }
  for (const inv of invocations) {
    for (const c of COUNTERS) {
      const v = inv.usage?.[c]
      if (v != null) total[c] = (total[c] ?? 0) + v
    }
  }
  return total
}

export function AgentInvocations({ sessionUuid, agentId = null, invocations }: AgentInvocationsProps) {
  const { data: graph } = useSubagentGraph(sessionUuid, agentId ?? sessionUuid)
  const latest = invocations.at(-1)
  if (!latest) return null
  const covered = invocations.filter((i) => reports(i.usage)).length

  const callHref = (inv: Invocation) => {
    const edge = graph?.edges.find((e) => e.tool_use_id === inv.tool_use_id)
    return graph && edge ? nodeHref(graph, edge.source, edge.tool_use_id) : null
  }

  return (
    <div data-testid="agent-invocations" className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
      <div className="flex flex-wrap items-center gap-x-1">
        <span data-testid="agent-route-outcome" className={cn('rounded px-1.5 py-0.5', outcomeClass(latest.outcome))}>
          {outcomeWords(latest.outcome)}
        </span>
        <span data-testid="agent-route-usage">· {usageParts(usageTotals(invocations)).join(' · ')}</span>
        <span data-testid="agent-route-coverage">
          · {covered} of {invocations.length} invocations report usage
        </span>
      </div>
      {invocations.length > 1 && (
        <ol className="mt-0.5 space-y-0.5">
          {invocations.map((inv, i) => {
            const href = callHref(inv)
            const name = inv.kind === 'message' ? 'SendMessage' : 'Agent'
            return (
              <li key={inv.tool_use_id || i} data-testid="agent-route-invocation">
                {i + 1}.{' '}
                {href ? (
                  <Link to={href} className="text-blue-600 hover:underline dark:text-blue-400">
                    {name}
                  </Link>
                ) : (
                  name
                )}{' '}
                · {outcomeWords(inv.outcome)} · {usageParts(inv.usage).join(' · ')}
              </li>
            )
          })}
        </ol>
      )}
    </div>
  )
}
