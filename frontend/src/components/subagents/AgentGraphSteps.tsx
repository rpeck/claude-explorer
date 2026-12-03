/**
 * The call nodes of the one scope that the Graph has open (issue #46 P1-19;
 * old plan step 1.6, decisions S10, S13, S16, S19).
 *
 * - One page of the scope's own calls: the last page first, then "Earlier"
 *   and "Later", which replace the nodes (never add to them).
 * - Recorded order, top to bottom: a connector means "recorded next", never
 *   "depends on". Calls of one batch (one `parallel_group`) share a rank; a
 *   call without a group has a rank of its own.
 * - At most MAX_STEP_NODES call nodes, whatever the page holds.
 * - Above the nodes: "own calls" and the scope's top 3 tools, then "more"
 *   (only its own calls, never a child's), and "No errors in inspected
 *   activity" when the page has no error.
 * - A click (or Enter) on a call opens its transcript at that call.
 * - Call nodes are list-rendered: memoized, with stable props, and no
 *   useContext (AGENTS.md "Performance Work", invariant 1).
 */
import { memo, useCallback, useMemo, useState } from 'react'
import { useNavigate } from 'react-router'
import type { Step } from '@/lib/types'
import { useSteps } from '@/hooks/useSteps'
import { formatDuration } from '@/components/message/blocks/agentFormat'
import { topTools } from './agentTreeModel'
import { stepRanks } from './agentGraphModel'

export interface AgentGraphStepsProps {
  /** The transcript whose own calls show. */
  sessionUuid: string
  /** null = the session's own calls. */
  agentId: string | null
  /** The scope's name, for the heading. */
  label: string
}

/** The page of a call: its transcript at the call (the `?tool=` anchor of P1-17). */
function stepHref(s: Step): string {
  const { session_uuid: sess, agent_id: a } = s.locator
  const path = `/conversations/${encodeURIComponent(sess)}${a ? `/agents/${encodeURIComponent(a)}` : ''}`
  return `${path}?tool=${encodeURIComponent(s.tool_use_id)}`
}

const MUTED = 'text-xs text-zinc-500 dark:text-zinc-400'

export function AgentGraphSteps({ sessionUuid, agentId, label }: AgentGraphStepsProps) {
  const navigate = useNavigate()
  const [cursor, setCursor] = useState<string | null>(null)
  const { data, isPending, isError } = useSteps(sessionUuid, agentId, cursor)
  const ranks = useMemo(() => stepRanks(data?.items ?? []), [data])
  const onOpen = useCallback((href: string) => navigate(href), [navigate])

  let body
  if (isPending) body = <div className={MUTED}>Loading steps…</div>
  else if (isError || !data) body = <div className={MUTED}>Steps unavailable</div>
  else {
    const { top, more } = topTools(data.aggregates.calls_by_tool)
    body = (
      <>
        {top.length > 0 && (
          <div data-testid="agent-graph-own-calls" className={`flex flex-wrap items-center gap-1 ${MUTED}`}>
            <span>own calls</span>
            {top.map(([name, count]) => (
              <span key={name} data-testid="agent-graph-chip" className="rounded bg-zinc-100 px-1.5 dark:bg-zinc-800">
                {`${name} (${count})`}
              </span>
            ))}
            {more && <span>more</span>}
          </div>
        )}
        {!data.items.some((s) => s.is_error === true) && (
          <div data-testid="agent-graph-no-errors" className={MUTED}>
            No errors in inspected activity
          </div>
        )}
        {data.cursor_before && (
          <button type="button" className={`self-start hover:underline ${MUTED}`} onClick={() => setCursor(data.cursor_before)}>
            Earlier
          </button>
        )}
        <ol className="flex flex-col items-start">
          {ranks.map((rank, r) => (
            <li key={`${rank[0].tool_use_id}-${rank[0].position}`} data-testid="agent-graph-rank" data-rank={r} className="flex flex-col items-start">
              {/* "Recorded next", never "depends on". */}
              {r > 0 && <span aria-hidden data-testid="agent-graph-step-connector" className="ml-6 h-3 border-l border-dashed border-zinc-400" />}
              <div className="flex flex-wrap gap-2">
                {rank.map((s) => (
                  <StepNode key={`${s.tool_use_id}-${s.position}`} step={s} rank={r} onOpen={onOpen} />
                ))}
              </div>
            </li>
          ))}
        </ol>
        {data.cursor_after && (
          <button type="button" className={`self-start hover:underline ${MUTED}`} onClick={() => setCursor(data.cursor_after)}>
            Later
          </button>
        )}
      </>
    )
  }

  return (
    <section data-testid="agent-graph-steps" aria-label={`Calls of ${label}`} className="flex flex-col gap-1">
      <h3 className="text-xs font-medium text-zinc-600 dark:text-zinc-300">{label}</h3>
      {body}
    </section>
  )
}

const StepNode = memo(function StepNode({ step: s, rank, onOpen }: { step: Step; rank: number; onOpen: (href: string) => void }) {
  const error = s.is_error === true ? 'error' : s.is_error === null ? 'no error reported' : null
  const name = s.batch_size != null ? `${s.name} ×${s.batch_size}` : s.name
  const words = [name, s.input_summary, s.target, error, formatDuration(s.elapsed_ms)].filter(Boolean).join(' · ')
  return (
    <button
      type="button"
      data-testid="agent-graph-step"
      data-rank={rank}
      data-tool-use-id={s.tool_use_id}
      aria-label={`Call ${s.position + 1}: ${words}`}
      className={`max-w-xs truncate rounded border px-2 py-1 text-left font-mono text-xs hover:bg-zinc-100 dark:hover:bg-zinc-800 ${
        s.is_error === true ? 'border-red-400 text-red-700 dark:text-red-400' : 'border-zinc-300 dark:border-zinc-700'
      }`}
      onClick={() => onOpen(stepHref(s))}
    >
      {words}
    </button>
  )
})
