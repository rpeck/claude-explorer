/** The Graph of a subagent graph, in a ZoomPanPane (issue #46). Skeleton from P1-14; P1-19 builds it. */
import type { ReactNode } from 'react'
import type { SubagentGraph, SubagentNode } from '@/lib/types'

export interface AgentGraphProps {
  graph: SubagentGraph
  focus: string | null
  showSubagents: boolean
  showToolCalls: boolean
  onOpen: (node: SubagentNode) => void
  onFocus: (id: string | null) => void
}

export const AgentGraph: (props: AgentGraphProps) => ReactNode = () => null
