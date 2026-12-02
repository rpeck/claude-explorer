/** The tool-call chips of one Graph node (issue #46). Skeleton from P1-14; P1-19 builds it. */
import type { ReactNode } from 'react'

export interface AgentGraphStepsProps {
  sessionUuid: string
  /** null = the session's own calls. */
  agentId: string | null
}

export const AgentGraphSteps: (props: AgentGraphStepsProps) => ReactNode = () => null
