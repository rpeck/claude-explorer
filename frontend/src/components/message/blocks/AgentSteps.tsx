/**
 * The "Show steps" drawer of an agent block (issue #46): one line per tool
 * call of the agent, from one page of GET /{uuid}/steps. It mounts only when
 * the user opens it, so the block sends no request at render time.
 */
import { useSteps } from '@/hooks/useSteps'
import { formatDuration } from './agentFormat'

interface AgentStepsProps {
  uuid: string
  /** null = the conversation's own steps (a Codex child thread). */
  agentId: string | null
}

const MUTED = 'px-3 pb-2 text-xs text-zinc-500 dark:text-zinc-400'

export function AgentSteps({ uuid, agentId }: AgentStepsProps) {
  const { data, isPending, isError } = useSteps(uuid, agentId)
  if (isPending) return <div className={MUTED}>Loading steps…</div>
  if (isError || !data) return <div className={MUTED}>Steps unavailable</div>
  // A ghost: the call names the agent, and no transcript is on disk. Its outcome stays as recorded.
  const ghost = data.diagnostics.some((d) => d.code === 'ghost_agent')
  return (
    <div data-testid="agent-steps" className={MUTED}>
      {ghost && <div data-testid="agent-ghost">Transcript not on disk</div>}
      {data.items.length === 0 ? (
        <div>Steps unavailable</div>
      ) : (
        <ul className="flex flex-col gap-0.5 font-mono">
          {data.items.map((s) => (
            <li key={`${s.tool_use_id}-${s.position}`} data-testid="agent-step">
              {[
                s.batch_size != null ? `${s.name} ×${s.batch_size}` : s.name,
                s.input_summary,
                s.is_error === true ? 'error' : s.is_error === null ? 'no error reported' : null,
                formatDuration(s.elapsed_ms),
              ]
                .filter(Boolean)
                .join(' · ')}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
