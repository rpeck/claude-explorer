/**
 * The calls of the one scope that the Graph has open (issue #46 P1-19; old
 * plan step 1.6, decisions S10, S13, S16, S19). AgentGraph loads the page
 * (the last page first) and lays out the call nodes; this file draws them.
 *
 * - AgentGraphSteps: the scope's name, "own calls" and its top 3 tools, then
 *   "more" (only its own calls, never a child's), "No errors in inspected
 *   activity" when the page has no error, and "Earlier" and "Later", which
 *   replace the call nodes with the page before or after (never add to them).
 * - StepNode: one call in the pane. A click (or Enter) opens its transcript
 *   at that call. Call nodes are list-rendered: memoized, with stable props,
 *   and no useContext (AGENTS.md "Performance Work", invariant 1).
 */
import { memo } from 'react'
import type { Step, StepsPage } from '@/lib/types'
import { formatDuration } from '@/components/message/blocks/agentFormat'
import { topTools } from './agentTreeModel'
import { STEP_H, STEP_W } from './agentGraphModel'

export interface AgentGraphStepsProps {
  /** The scope's name, for the heading. */
  label: string
  data: StepsPage | undefined
  isPending: boolean
  isError: boolean
  onPage: (cursor: string) => void
}

const MUTED = 'text-xs text-zinc-500 dark:text-zinc-400'

export function AgentGraphSteps({ label, data, isPending, isError, onPage }: AgentGraphStepsProps) {
  let body
  if (isPending) body = <div className={MUTED}>Loading steps…</div>
  else if (isError || !data) body = <div className={MUTED}>Steps unavailable</div>
  else {
    const { top, more } = topTools(data.aggregates.calls_by_tool)
    const { cursor_before: before, cursor_after: after } = data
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
        {(before || after) && (
          <div className="flex gap-3">
            {before && (
              <button type="button" className={`hover:underline ${MUTED}`} onClick={() => onPage(before)}>
                Earlier
              </button>
            )}
            {after && (
              <button type="button" className={`hover:underline ${MUTED}`} onClick={() => onPage(after)}>
                Later
              </button>
            )}
          </div>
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

/** The page of a call: its transcript at the call (the `?tool=` anchor of P1-17). */
function stepHref(s: Step): string {
  const { session_uuid: sess, agent_id: a } = s.locator
  const path = `/conversations/${encodeURIComponent(sess)}${a ? `/agents/${encodeURIComponent(a)}` : ''}`
  return `${path}?tool=${encodeURIComponent(s.tool_use_id)}`
}

interface StepNodeProps {
  step: Step
  rank: number
  x: number
  y: number
  onOpen: (href: string) => void
}

export const StepNode = memo(function StepNode({ step: s, rank, x, y, onOpen }: StepNodeProps) {
  const error = s.is_error === true ? 'error' : s.is_error === null ? 'no error reported' : null
  const name = s.batch_size != null ? `${s.name} ×${s.batch_size}` : s.name
  const facts = [error, formatDuration(s.elapsed_ms)].filter(Boolean).join(' · ')
  // The linked agent's id shows only where there is no description; the accessible name always has it.
  const summary = s.input_summary ?? s.target
  const label = `Call ${s.position + 1}: ${[name, s.input_summary, s.target, facts].filter(Boolean).join(' · ')}`
  return (
    <button
      type="button"
      data-testid="agent-graph-step"
      data-rank={rank}
      data-tool-use-id={s.tool_use_id}
      aria-label={label}
      title={label}
      className={`absolute flex items-center gap-1 overflow-hidden whitespace-nowrap rounded border bg-white px-2 text-left font-mono text-xs hover:bg-zinc-100 dark:bg-zinc-900 dark:hover:bg-zinc-800 ${
        s.is_error === true ? 'border-red-400 text-red-700 dark:text-red-400' : 'border-zinc-300 dark:border-zinc-700'
      }`}
      style={{ left: x, top: y, width: STEP_W, height: STEP_H }}
      onClick={() => onOpen(stepHref(s))}
    >
      <span className="shrink-0 font-medium">{name}</span>
      {/* The description keeps half of the box, or its whole text (a fixed-width font) when that is shorter. */}
      {summary && (
        <span className="shrink-[999] truncate" style={{ minWidth: `min(50%, ${summary.length}ch)` }}>
          {summary}
        </span>
      )}
      {facts && <span className="min-w-0 truncate text-zinc-500">{facts}</span>}
    </button>
  )
})
