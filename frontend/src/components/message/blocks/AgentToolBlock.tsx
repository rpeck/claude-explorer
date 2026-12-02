/**
 * The Agent, Task, Workflow, SendMessage, and Codex spawn_agent call block
 * (issue #46). Skeleton from P1-14; P1-16 builds it. "Open agent" and
 * "Show steps" need a target in `subagent_ref`.
 */
import type { ReactNode } from 'react'
import type { ContentBlock } from '@/lib/types'

export interface AgentToolBlockProps {
  block: ContentBlock
  /** The session that holds the call; with `block.subagent_ref` it makes the links. */
  sessionUuid: string
}

export const AgentToolBlock: (props: AgentToolBlockProps) => ReactNode = () => null
