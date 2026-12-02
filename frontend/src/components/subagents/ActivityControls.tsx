/** The scope, view, and layer switches of the Subagents tab (issue #46). Skeleton from P1-14; P1-18 and P1-21 build it. */
import type { ReactNode } from 'react'

export type SubagentsView = 'tree' | 'graph'

export interface ActivityControlsProps {
  scope: 'session' | 'list'
  /** "This session" is disabled without a center. */
  hasCenter: boolean
  onScopeChange: (scope: 'session' | 'list') => void
  view: SubagentsView
  onViewChange: (view: SubagentsView) => void
  showSubagents: boolean
  onShowSubagentsChange: (on: boolean) => void
  /** The Subagents switch is disabled when the session has none. */
  hasSubagents: boolean
  showToolCalls: boolean
  onShowToolCallsChange: (on: boolean) => void
}

export const ActivityControls: (props: ActivityControlsProps) => ReactNode = () => null
