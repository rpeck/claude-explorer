/**
 * The Subagents tab of the Activity page (issue #46; UX.md §23 "Subagents
 * tab"). P1-18 builds the session scope: the controls and the Tree. P1-19
 * draws the Graph, P1-21 the list scope (ListActivityView). Without
 * `center`, or with `scope=list`, the tab shows the list scope. The scope
 * switch ("This session", "This list") pushes a history entry; "This list"
 * drops `focus` and keeps the center.
 *
 * - A Desktop center shows "Activity is not available for this source" and
 *   sends no graph request (AT3). The source comes from the loaded list;
 *   when the list does not hold the center, from its (often cached) detail.
 * - A Codex center on a child thread gets its root's graph; the child is the
 *   focus unless the URL names one. Leaving the focus makes the root the center.
 * - The view and the two switches are preferences (G10): a missing or bad
 *   stored value gives the default (Subagents on, Tool calls off, and R18:
 *   the Graph for 50 agents or fewer, the Tree above). A saved view wins.
 */
import { useCallback, type ReactNode } from 'react'
import { useNavigate } from 'react-router'
import { useSettings } from '@/contexts/SettingsContext'
import { ListEmptyState } from '@/components/conversation/ConversationList'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { buildActivityHref } from '@/lib/activityUrl'
import { queryKeys } from '@/lib/queryClient'
import type { ConversationSource, SubagentNode } from '@/lib/types'
import { useConversationListView, type ConversationListView } from '@/hooks/useConversationListView'
import { useSetListProjectFilter } from '@/hooks/useUrlFilters'
import { usePreferences } from '@/hooks/usePreferences'
import { useSubagentGraph } from '@/hooks/useSubagentGraph'
import { ActivityControls, ScopeSwitch, SHOW_SUBAGENTS_PREF, SHOW_TOOL_CALLS_PREF, type SubagentsScope } from './ActivityControls'
import { ListActivityView } from './ListActivityView'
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

export function SubagentsTab({ center, scope, focus }: SubagentsTabProps) {
  const session = center !== null && scope !== 'list'
  const navigate = useNavigate()
  const onScopeChange = useCallback(
    (next: SubagentsScope) => navigate(buildActivityHref({ tab: 'subagents', center, scope: next === 'list' ? 'list' : null })),
    [navigate, center],
  )
  return (
    <div data-testid="subagents-tab" data-scope={session ? 'session' : 'list'} className="min-h-0 flex-1 overflow-auto">
      {session ? <SessionScope center={center} focus={focus} onScopeChange={onScopeChange} /> : <ListScope center={center} onScopeChange={onScopeChange} />}
    </div>
  )
}

/** The list scope: the shared list view's rows, read once here and passed down as props. */
function ListScope({ center, onScopeChange }: { center: string | null; onScopeChange: (s: SubagentsScope) => void }) {
  const list = useConversationListView()
  const navigate = useNavigate()
  const onOpenSession = useCallback((uuid: string) => navigate(`/conversations/${uuid}`), [navigate])
  if (!list || list.isLoading || list.error || !list.ordered) {
    return (
      <div className="flex flex-col gap-3">
        <ScopeSwitch scope="list" hasCenter={center !== null} onScopeChange={onScopeChange} />
        {list?.error ? <p className="text-sm text-red-500">Failed to load conversations</p> : <p className="text-xs text-zinc-500">Loading…</p>}
      </div>
    )
  }
  return (
    <ListActivityView
      conversations={list.ordered}
      folders={list.folders}
      center={center}
      onOpenSession={onOpenSession}
      empty={list.ordered.length === 0 ? <ListScopeEmpty view={list} /> : null}
    />
  )
}

/** The Conversation List's empty states, with the clear actions of the sidebar. */
function ListScopeEmpty({ view }: { view: ConversationListView }) {
  const { setListRecentOnly } = useSettings()
  const setListProjectFilter = useSetListProjectFilter()
  return <ListEmptyState view={view} onShowAllProjects={() => setListProjectFilter({})} onShowOlder={() => setListRecentOnly(false)} />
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

function SessionScope({ center, focus, onScopeChange }: { center: string; focus: string | null; onScopeChange: (s: SubagentsScope) => void }) {
  const navigate = useNavigate()
  const { source, settled } = useCenterSource(center)
  const unsupported = source === 'CLAUDE_AI'
  const { data: graph, isError } = useSubagentGraph(settled && !unsupported ? center : null)
  // The focus's callers, added to the same graph (P1-33). Only for a node of it: an unknown focus is a 404.
  const inGraph = graph?.agents.some((n) => n.id === focus) || graph?.workflows.some((w) => w.run_id === focus)
  useSubagentGraph(inGraph ? center : null, focus)
  const [rawView, setView] = usePreferences<unknown>(SUBAGENTS_VIEW_PREF, null)
  const [rawSubagents, setShowSubagents] = usePreferences<unknown>(SHOW_SUBAGENTS_PREF, true)
  const [rawToolCalls, setShowToolCalls] = usePreferences<unknown>(SHOW_TOOL_CALLS_PREF, false)
  const showSubagents = rawSubagents !== false
  const showToolCalls = rawToolCalls === true

  const root = graph?.session_uuid ?? center
  const onOpen = useCallback((node: SubagentNode | null) => navigate(node ? nodeHref(node) : `/conversations/${root}`), [navigate, root])
  // Leaving the focus goes to the graph's session: a Codex child as the center would focus itself again.
  const onFocus = useCallback(
    (id: string | null) => navigate(buildActivityHref({ tab: 'subagents', center: id ? center : root, focus: id })),
    [navigate, center, root],
  )
  const onShowCalls = useCallback(() => setShowToolCalls(true), [setShowToolCalls])

  // Without a graph, the scope switch shows alone, so "This list" stays reachable.
  const alone = (note: ReactNode) => (
    <div className="flex flex-col gap-3">
      <ScopeSwitch scope="session" hasCenter onScopeChange={onScopeChange} />
      {note}
    </div>
  )
  if (unsupported) {
    return alone(
      <p data-testid="activity-unavailable" className="text-sm text-zinc-500">
        Activity is not available for this source
      </p>,
    )
  }
  if (isError) return alone(<p className="text-xs text-red-600">Could not load the subagents.</p>)
  if (!graph) return alone(<p className="text-xs text-zinc-500">Loading…</p>)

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
        scope="session"
        hasCenter
        onScopeChange={onScopeChange}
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
