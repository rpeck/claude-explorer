/** The agent route's breadcrumb, one link per level, from the `?resolve=` graph (issue #46). Skeleton from P1-14; P1-17 builds it. */
import type { ReactNode } from 'react'

export interface AgentBreadcrumbProps {
  sessionUuid: string
  agentId: string
}

export const AgentBreadcrumb: (props: AgentBreadcrumbProps) => ReactNode = () => null
