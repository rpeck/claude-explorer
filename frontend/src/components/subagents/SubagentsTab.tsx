/**
 * The Subagents tab of the Activity page (issue #46; UX.md §23 "Subagents
 * tab"). P1-18 builds the session scope: the controls and the Tree. P1-19
 * draws the Graph, P1-21 the list scope. Without `center`, or with
 * `scope=list`, the tab shows the list scope.
 *
 * - A Desktop center shows "Activity is not available for this source" and
 *   sends no graph request (AT3). The source comes from the loaded list;
 *   when the list does not hold the center, from its (often cached) detail.
 * - A Codex center on a child thread gets its root's graph; the child is the
 *   focus unless the URL names one.
 * - The view and the two switches are preferences (G10): a missing or bad
 *   stored value gives the default (Subagents on, Tool calls off, and R18:
 *   the Graph for 50 agents or fewer, the Tree above). A saved view wins.
 */
import { useCallback } from 'react'
import { useNavigate } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { buildActivityHref } from '@/lib/activityUrl'
import { queryKeys } from '@/lib/queryClient'
import type { ConversationSource, SubagentNode } from '@/lib/types'
import { useConversationListView } from '@/hooks/useConversationListView'
import { usePreferences } from '@/hooks/usePreferences'
import { useSubagentGraph } from '@/hooks/useSubagentGraph'
import { ActivityControls } from './ActivityControls'
import { AgentGraph } from './AgentGraph'
import { AgentTree } from './AgentTree'
import { nodeHref } from './agentTreeModel'
import { GRAPH_DEFAULT_MAX_AGENTS } from './agentGraphModel'

export interface SubagentsTabProps {
  center: string | null
  scope: 'list' | null
  /** A SubagentNode.id or a WorkflowNode.run_id, already validated. */
  focus: string | null
}

const SUBAGENTS_VIEW_PREF = 'activity:subagentsView'
const SHOW_SUBAGENTS_PREF = 'activity:showSubagents'
const SHOW_TOOL_CALLS_PREF = 'activity:showToolCalls'

export function SubagentsTab({ center, scope, focus }: SubagentsTabProps) {
  const session = center !== null && scope !== 'list'
  return (
    <div data-testid="subagents-tab" data-scope={session ? 'session' : 'list'} className="min-h-0 flex-1 overflow-auto">
      {session && <SessionScope center={center} focus={focus} />}
    </div>
  )
}

function useCenterSource(center: string): { source: ConversationSource | undefined; settled: boolean } {
  const list = useConversationListView()
  const fromList = list?.inventory?.find((c) => c.uuid === center)?.source
  // The same key and fetch as useConversation, so a cached detail costs nothing.
  const detail = useQuery({
    queryKey: queryKeys.conversations.detail(center),
    queryFn: ({ signal }) => api.getConversation(center, undefined, signal),
    // Ask only when the loaded list does not hold the center.
    enabled: !fromList && !list?.isLoading,
  })
  const source = fromList ?? detail.data?.source
  return { source, settled: source !== undefined || detail.isError }
}

function SessionScope({ center, focus }: { center: string; focus: string | null }) {
  const navigate = useNavigate()
  const { source, settled } = useCenterSource(center)
  const unsupported = source === 'CLAUDE_AI'
  const { data: graph, isError } = useSubagentGraph(settled && !unsupported ? center : null)
  const [rawView, setView] = usePreferences<unknown>(SUBAGENTS_VIEW_PREF, null)
  const [rawSubagents, setShowSubagents] = usePreferences<unknown>(SHOW_SUBAGENTS_PREF, true)
  const [rawToolCalls, setShowToolCalls] = usePreferences<unknown>(SHOW_TOOL_CALLS_PREF, false)
  const showSubagents = rawSubagents !== false
  const showToolCalls = rawToolCalls === true

  const root = graph?.session_uuid ?? center
  const onOpen = useCallback((node: SubagentNode | null) => navigate(node ? nodeHref(node) : `/conversations/${root}`), [navigate, root])
  const onFocus = useCallback((id: string | null) => navigate(buildActivityHref({ tab: 'subagents', center, focus: id })), [navigate, center])
  const onShowCalls = useCallback(() => setShowToolCalls(true), [setShowToolCalls])

  if (unsupported) {
    return (
      <p data-testid="activity-unavailable" className="text-sm text-zinc-500">
        Activity is not available for this source
      </p>
    )
  }
  if (isError) return <p className="text-xs text-red-600">Could not load the subagents.</p>
  if (!graph) return <p className="text-xs text-zinc-500">Loading…</p>

  const view = rawView === 'graph' || rawView === 'tree' ? rawView : graph.agents.length <= GRAPH_DEFAULT_MAX_AGENTS ? 'graph' : 'tree'
  const props = {
    graph,
    // A Codex child thread opens in its root's graph, focused on itself.
    focus: focus ?? (graph.session_uuid !== center ? center : null),
    showSubagents,
    showToolCalls,
    onOpen,
    onFocus,
  }
  return (
    <div className="flex flex-col gap-3">
      <ActivityControls
        view={view}
        onViewChange={setView}
        showSubagents={showSubagents}
        onShowSubagentsChange={setShowSubagents}
        hasSubagents={graph.agents.length > 0 || graph.workflows.length > 0}
        showToolCalls={showToolCalls}
        onShowToolCallsChange={setShowToolCalls}
      />
      {view === 'graph' ? <AgentGraph {...props} onShowCalls={onShowCalls} /> : <AgentTree {...props} onShowCalls={onShowCalls} />}
    </div>
  )
}
