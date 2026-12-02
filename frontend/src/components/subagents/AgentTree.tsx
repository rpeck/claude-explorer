/** The Tree of a subagent graph (issue #46). Skeleton from P1-14; P1-18 builds it. */
import type { ReactNode } from 'react'
import type { SubagentGraph, SubagentNode } from '@/lib/types'

export interface AgentTreeProps {
  graph: SubagentGraph
  focus: string | null
  showSubagents: boolean
  showToolCalls: boolean
  onOpen: (node: SubagentNode) => void
  onFocus: (id: string | null) => void
}

export const AgentTree: (props: AgentTreeProps) => ReactNode = () => null
