/**
 * The Agent, Task, Workflow, SendMessage, Codex spawn_agent, and Antigravity invoke_subagent call block
 * (issue #46, UX.md §19). It renders only when the block has `subagent_ref`;
 * other tool calls keep `ToolUseBlock`. "Open agent" and "Show steps" need a
 * verified target in `subagent_ref`: a call without one shows its facts only.
 *
 * Rendered inside the message list: no `useContext` of a churning provider
 * (AGENTS.md, Performance Work rule 1). Everything comes in as props.
 */
import { memo, useState } from 'react'
import { Link } from 'react-router'
import { ChevronDown, ChevronRight } from 'lucide-react'
import type { ContentBlock } from '@/lib/types'
import { cn } from '@/lib/utils'
import { HighlightedText } from '@/components/HighlightedText'
import { ActivityLink } from '@/components/messages/ActivityLink'
import { MarkdownRenderer } from '../MarkdownRenderer'
import { AgentSteps } from './AgentSteps'
import { outcomeClass, outcomeWords, usageParts } from './agentFormat'

export interface AgentToolBlockProps {
  block: ContentBlock
  /** The session that holds the call; with `block.subagent_ref` it makes the links. */
  sessionUuid: string
  forceExpanded?: boolean
  searchQuery?: string
}

const ACTION = 'text-xs text-blue-600 hover:underline dark:text-blue-400'

function str(input: unknown, key: string): string | null {
  const v = input && typeof input === 'object' ? (input as Record<string, unknown>)[key] : null
  return typeof v === 'string' && v ? v : null
}

function AgentToolBlockImpl({ block, sessionUuid, forceExpanded = false, searchQuery = '' }: AgentToolBlockProps) {
  // Open by default: the prompt is the block's body (old plan step 1.4); Raw input stays folded.
  const [isExpanded, setIsExpanded] = useState(true)
  const [rawOpen, setRawOpen] = useState(false)
  const [resultOpen, setResultOpen] = useState(false)
  const [stepsOpen, setStepsOpen] = useState(false)
  const ref = block.subagent_ref
  if (!ref) return null

  const name = block.name || ''
  const input = block.input
  const isWorkflow = name === 'Workflow'
  const isMessage = name === 'SendMessage'
  const workflowName = str(input, 'workflow')
  const label = isWorkflow ? (workflowName ? `Workflow: ${workflowName}` : 'Workflow') : isMessage ? 'SendMessage' : 'Agent'
  const description = ref.description ?? str(input, 'description') ?? str(input, 'summary')
  const outcome = ref.invocation?.outcome ?? 'unknown'
  const parts = [label, ref.agent_type, description].filter((p): p is string => !!p)
  // SendMessage and Workflow get a short header (old plan step 1.4).
  if (!isWorkflow && !isMessage) parts.push(...usageParts(ref.invocation?.usage))
  // Antigravity invoke_subagent names it `Prompt` (#170 G5).
  const prompt = str(input, 'prompt') ?? str(input, 'message') ?? str(input, 'Prompt')
  const expanded = forceExpanded || isExpanded

  // Targets: only the verified ones that the backend set.
  const agentHref =
    !isWorkflow && ref.agent_id && sessionUuid
      ? `/conversations/${encodeURIComponent(sessionUuid)}/agents/${encodeURIComponent(ref.agent_id)}`
      : null
  const threadHref = ref.conversation_uuid ? `/conversations/${encodeURIComponent(ref.conversation_uuid)}` : null
  const openHref = agentHref ?? threadHref
  const ghost = ref.transcript_state === 'missing'
  const steps: { uuid: string; agentId: string | null } | null =
    isWorkflow || isMessage
      ? null
      : agentHref
        ? { uuid: sessionUuid, agentId: ref.agent_id }
        : ref.conversation_uuid
          ? { uuid: ref.conversation_uuid, agentId: null }
          : null
  const workflowFocus = isWorkflow && ref.run_id && sessionUuid ? ref.run_id : null

  return (
    <div
      data-testid="agent-block"
      data-tool-name={name}
      className="my-2 rounded-md border border-violet-200 bg-violet-50 dark:border-violet-800 dark:bg-violet-950"
    >
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setIsExpanded(!isExpanded)}
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm font-medium text-violet-900 dark:text-violet-100"
      >
        {expanded ? <ChevronDown className="h-4 w-4 shrink-0" /> : <ChevronRight className="h-4 w-4 shrink-0" />}
        <span data-testid="agent-block-header">
          {parts.join(' · ')} ·{' '}
          <span data-testid="agent-outcome" className={cn('rounded px-1.5 py-0.5 text-xs font-normal', outcomeClass(outcome))}>
            {outcomeWords(outcome)}
          </span>
        </span>
        {ref.is_fork === true && (
          <span
            data-testid="agent-forked-badge"
            className="rounded border border-violet-300 px-1.5 text-xs font-normal dark:border-violet-700"
          >
            forked
          </span>
        )}
      </button>
      {ghost && <div className="px-3 pb-2 text-xs text-zinc-500 dark:text-zinc-400">Transcript not on disk</div>}
      {(openHref || steps || workflowFocus) && (
        <div className="flex gap-3 px-3 pb-2">
          {openHref && (
            <Link to={openHref} className={ACTION}>
              Open agent
            </Link>
          )}
          {workflowFocus && (
            <ActivityLink to={{ tab: 'subagents', center: sessionUuid, focus: workflowFocus }} className={ACTION}>
              Show in Activity
            </ActivityLink>
          )}
          {steps && (
            <button type="button" aria-expanded={stepsOpen} onClick={() => setStepsOpen((v) => !v)} className={ACTION}>
              Show steps
            </button>
          )}
        </div>
      )}
      {steps && stepsOpen && <AgentSteps uuid={steps.uuid} agentId={steps.agentId} />}
      {expanded && (
        <div className="flex flex-col gap-2 border-t border-violet-200 p-3 dark:border-violet-800">
          {prompt && <MarkdownRenderer content={prompt} query={searchQuery} />}
          <button
            type="button"
            aria-expanded={rawOpen}
            onClick={() => setRawOpen((v) => !v)}
            className="self-start text-xs text-zinc-500 hover:underline dark:text-zinc-400"
          >
            Raw input
          </button>
          {rawOpen && (
            <pre data-testid="agent-raw-input" className="overflow-x-auto text-xs text-zinc-800 dark:text-zinc-200">
              <HighlightedText text={JSON.stringify(input, null, 2)} query={searchQuery} />
            </pre>
          )}
          {ref.result && (
            <>
              <button
                type="button"
                aria-expanded={resultOpen}
                onClick={() => setResultOpen((v) => !v)}
                className="self-start text-xs text-zinc-500 hover:underline dark:text-zinc-400"
              >
                Result
              </button>
              {resultOpen && (
                <div data-testid="agent-result">
                  <MarkdownRenderer content={ref.result} query={searchQuery} />
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  )
}

export const AgentToolBlock = memo(AgentToolBlockImpl)
