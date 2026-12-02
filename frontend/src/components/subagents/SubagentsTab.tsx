/**
 * The Subagents tab of the Activity page (issue #46). Skeleton from P1-14:
 * P1-18 builds the Tree and the controls, P1-19 the Graph, P1-21 the list
 * scope. Without `center`, or with `scope=list`, the tab shows the list scope.
 */
export interface SubagentsTabProps {
  center: string | null
  scope: 'list' | null
  /** A SubagentNode.id or a WorkflowNode.run_id, already validated. */
  focus: string | null
}

export function SubagentsTab({ center, scope }: SubagentsTabProps) {
  return (
    <div
      data-testid="subagents-tab"
      data-scope={center && scope !== 'list' ? 'session' : 'list'}
      className="min-h-0 flex-1 overflow-auto"
    />
  )
}
