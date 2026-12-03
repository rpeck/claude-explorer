/**
 * The list scope of the Subagents tab (issue #46 P1-21; plan §3, old plan
 * step 1.6b; UX.md §23 "List scope").
 *
 * - The sessions are the Conversation List's visible rows, in its order
 *   (`useConversationListView().ordered`), with no exception for the open
 *   conversation: a center that the filters hide is not a row, and a note
 *   says so (M4).
 * - Totals cover the whole filtered list, from list data only. An unknown
 *   count (absent on the wire) makes its sum "at least N", never a 0.
 * - Pages of 50 session roots, sliced before any row or layout is built.
 * - One expanded session at a time; only it loads its graph. Opening the
 *   scope makes no graph request. A session that leaves the page or the
 *   filters collapses, so a late answer never shows excluded content.
 * - Session rows are list-rendered: a memoized row with stable props and no
 *   useContext (AGENTS.md "Performance Work", invariant 1).
 */
import { Fragment, memo, useCallback, useMemo, useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router'
import { ChevronDown, ChevronRight } from 'lucide-react'
import type { ConversationListItem, SubagentNode } from '@/lib/types'
import type { Folder } from '@/lib/conversationListView'
import { buildActivityHref } from '@/lib/activityUrl'
import { formatDate } from '@/lib/utils'
import { usePreferences } from '@/hooks/usePreferences'
import { useSubagentGraph } from '@/hooks/useSubagentGraph'
import { ActivityControls, SHOW_SUBAGENTS_PREF, SHOW_TOOL_CALLS_PREF, type SubagentsScope, type SubagentsView } from './ActivityControls'
import { AgentGraph } from './AgentGraph'
import { AgentTree } from './AgentTree'
import { nodeHref } from './agentTreeModel'
import { GRAPH_DEFAULT_MAX_AGENTS } from './agentGraphModel'

export interface ListActivityViewProps {
  /** The Conversation List's visible sessions in display order, with no exception for the center. */
  conversations: ConversationListItem[]
  /** The list's folders when it groups by project, else null: the same headers, in the same order. */
  folders?: Folder[] | null
  center: string | null
  /** Open a session's conversation. */
  onOpenSession: (uuid: string) => void
  /** Shown in place of the rows when the list is empty. */
  empty?: ReactNode
}

export const PAGE_SIZE = 50
const LIST_VIEW_PREF = 'activity:listView'

interface Counts {
  subagents: number | null
  internal: number | null
}

/** A Desktop chat has no subagents (sources.md); elsewhere an absent count is unknown. */
function countsOf(c: ConversationListItem): Counts {
  if (c.source === 'CLAUDE_AI') return { subagents: 0, internal: 0 }
  return { subagents: c.subagent_count ?? null, internal: c.internal_run_count ?? null }
}

interface Totals {
  sessions: number
  withSubagents: number
  subagents: number
  internal: number
  /** Some subagent count is unknown. */
  subagentsUnknown: boolean
  internalUnknown: boolean
}

function listTotals(convs: ConversationListItem[]): Totals {
  const t: Totals = { sessions: convs.length, withSubagents: 0, subagents: 0, internal: 0, subagentsUnknown: false, internalUnknown: false }
  for (const c of convs) {
    const { subagents, internal } = countsOf(c)
    if (subagents === null) t.subagentsUnknown = true
    else {
      t.subagents += subagents
      if (subagents > 0) t.withSubagents += 1
    }
    if (internal === null) t.internalUnknown = true
    else t.internal += internal
  }
  return t
}

const atLeast = (n: number, unknown: boolean) => (unknown ? `at least ${n}` : String(n))
const plural = (n: number | null, one: string, many: string) => `${n ?? '—'} ${n === 1 ? one : many}`

function TotalsLine({ t }: { t: Totals }) {
  if (!t.subagentsUnknown && !t.internalUnknown && t.subagents === 0 && t.internal === 0) {
    return (
      <p data-testid="list-activity-totals" className="text-sm text-zinc-500">
        No subagent transcripts or internal runs reported in these {t.sessions} sessions. Expand a session to inspect its activity.
      </p>
    )
  }
  return (
    <p data-testid="list-activity-totals" className="text-sm text-zinc-600 dark:text-zinc-400">
      {t.sessions} {t.sessions === 1 ? 'session' : 'sessions'} · {atLeast(t.withSubagents, t.subagentsUnknown)} with subagent transcripts ·{' '}
      {atLeast(t.subagents, t.subagentsUnknown)} subagents · {atLeast(t.internal, t.internalUnknown)} internal runs
    </p>
  )
}

interface SessionRowProps {
  conv: ConversationListItem
  expanded: boolean
  /** The Graph draws each session as a box; the Tree as a row. */
  box: boolean
  onToggle: (uuid: string) => void
}

const SessionRow = memo(function SessionRow({ conv, expanded, box, onToggle }: SessionRowProps) {
  const { subagents, internal } = countsOf(conv)
  const Chevron = expanded ? ChevronDown : ChevronRight
  return (
    <button
      type="button"
      data-testid="list-activity-session"
      data-uuid={conv.uuid}
      aria-expanded={expanded}
      onClick={() => onToggle(conv.uuid)}
      className={`flex items-start gap-1 rounded text-left text-sm hover:bg-zinc-100 dark:hover:bg-zinc-800 ${
        box ? 'w-56 border border-zinc-300 p-2 dark:border-zinc-700' : 'w-full px-1 py-0.5'
      } ${expanded ? 'bg-zinc-100 dark:bg-zinc-800' : ''}`}
    >
      <Chevron className="mt-0.5 h-4 w-4 shrink-0 text-zinc-400" aria-hidden />
      <span className={`min-w-0 flex-1 ${box ? '' : 'flex items-baseline gap-2'}`}>
        <span className={`block truncate font-medium ${box ? '' : 'flex-1'}`}>{conv.name || 'Untitled'}</span>
        <span className="block shrink-0 text-xs text-zinc-500">
          {plural(subagents, 'subagent', 'subagents')} · {plural(internal, 'internal run', 'internal runs')} · {formatDate(conv.updated_at)}
        </span>
      </span>
    </button>
  )
})

function FolderHeader({ folder }: { folder: Folder }) {
  return (
    <div data-testid="list-activity-folder" title={folder.title} className="w-full pt-2 text-xs font-semibold text-zinc-500">
      {folder.name}
    </div>
  )
}

export const ListActivityView = memo(function ListActivityView({ conversations, folders = null, center, onOpenSession, empty }: ListActivityViewProps) {
  const navigate = useNavigate()
  const [rawView, setView] = usePreferences<unknown>(LIST_VIEW_PREF, null)
  const [rawSubagents, setShowSubagents] = usePreferences<unknown>(SHOW_SUBAGENTS_PREF, true)
  const [rawToolCalls, setShowToolCalls] = usePreferences<unknown>(SHOW_TOOL_CALLS_PREF, false)
  // A saved view wins; else each expanded session follows R18 as in the session scope.
  const savedView: SubagentsView | null = rawView === 'graph' || rawView === 'tree' ? rawView : null
  // The rows' own layout: the Tree's list unless the Graph is the saved choice.
  const view: SubagentsView = savedView ?? 'tree'
  const showSubagents = rawSubagents !== false
  const showToolCalls = rawToolCalls === true

  const totals = useMemo(() => listTotals(conversations), [conversations])
  const centerHidden = center !== null && !conversations.some((c) => c.uuid === center)

  // The page is clamped when the filters shrink the list.
  const [page, setPage] = useState(0)
  const pageCount = Math.max(1, Math.ceil(conversations.length / PAGE_SIZE))
  const current = Math.min(page, pageCount - 1)
  const pageRows = useMemo(() => conversations.slice(current * PAGE_SIZE, (current + 1) * PAGE_SIZE), [conversations, current])
  // The folder header goes before the first row of each folder on the page.
  const folderStarts = useMemo(() => {
    const starts = new Map<string, Folder>()
    if (!folders) return starts
    const onPage = new Set(pageRows.map((c) => c.uuid))
    for (const f of folders) {
      const first = f.convs.find((c) => onPage.has(c.uuid))
      if (first) starts.set(first.uuid, f)
    }
    return starts
  }, [folders, pageRows])

  // One expanded session, and only while it is on the page.
  const [expanded, setExpanded] = useState<string | null>(null)
  const open = pageRows.find((c) => c.uuid === expanded) ?? null
  const unsupported = open?.source === 'CLAUDE_AI'
  const { data: loaded, isError } = useSubagentGraph(open && !unsupported ? open.uuid : null)
  const graph = open && !unsupported ? loaded : undefined
  // The view the expanded session draws, and the one the Tree/Graph switch shows (R18 when none is saved).
  const drawnView: SubagentsView = savedView ?? (graph && graph.agents.length <= GRAPH_DEFAULT_MAX_AGENTS ? 'graph' : 'tree')

  const onToggle = useCallback((uuid: string) => setExpanded((prev) => (prev === uuid ? null : uuid)), [])
  const goToPage = (p: number) => {
    setExpanded(null)
    setPage(p)
  }
  const openUuid = open?.uuid ?? null
  const onOpen = useCallback(
    (node: SubagentNode | null) => {
      if (node) navigate(nodeHref(node))
      else if (openUuid) onOpenSession(openUuid)
    },
    [navigate, onOpenSession, openUuid],
  )
  // Focus opens the session scope, focused; scope=list goes.
  const root = graph?.session_uuid ?? openUuid
  const onFocus = useCallback(
    (id: string | null) => {
      if (id && root) navigate(buildActivityHref({ tab: 'subagents', center: root, focus: id }))
    },
    [navigate, root],
  )
  const onShowCalls = useCallback(() => setShowToolCalls(true), [setShowToolCalls])
  const onScopeChange = useCallback(
    (s: SubagentsScope) => {
      if (s === 'session' && center) navigate(buildActivityHref({ tab: 'subagents', center }))
    },
    [navigate, center],
  )

  let content: ReactNode = null
  if (open) {
    let inner: ReactNode
    if (unsupported) {
      inner = (
        <p data-testid="activity-unavailable" className="text-sm text-zinc-500">
          Activity is not available for this source
        </p>
      )
    } else if (isError) inner = <p className="text-xs text-red-600">Could not load the subagents.</p>
    else if (!graph) inner = <p className="text-xs text-zinc-500">Loading…</p>
    else {
      const props = { graph, focus: null, showSubagents, showToolCalls, onOpen, onFocus, onShowCalls }
      // As in the session scope (R18): Graph for 50 agents or fewer, Tree above, unless saved.
      inner =
        drawnView === 'graph' ? (
          <AgentGraph key={open.uuid} {...props} />
        ) : (
          <AgentTree key={open.uuid} {...props} />
        )
    }
    content = (
      <div data-testid="list-activity-expanded" data-uuid={open.uuid} className="w-full py-2 pl-5">
        {inner}
      </div>
    )
  }

  const pageButton = 'rounded border border-zinc-300 px-2 py-0.5 disabled:opacity-50 dark:border-zinc-700'
  return (
    <div data-testid="list-activity-view" className="flex flex-col gap-3">
      <ActivityControls
        scope="list"
        hasCenter={center !== null}
        onScopeChange={onScopeChange}
        view={drawnView}
        onViewChange={setView}
        showSubagents={showSubagents}
        onShowSubagentsChange={setShowSubagents}
        hasSubagents={!graph || graph.agents.length > 0 || graph.workflows.length > 0}
        showToolCalls={showToolCalls}
        onShowToolCallsChange={setShowToolCalls}
      />
      {centerHidden && (
        <p data-testid="list-activity-center-hidden" className="text-sm text-zinc-500">
          This session is hidden by the Conversation List filters
        </p>
      )}
      {conversations.length === 0 ? (
        empty
      ) : (
        <>
          <TotalsLine t={totals} />
          <div
            role="group"
            aria-label="Sessions"
            data-testid="list-activity-sessions"
            data-view={view}
            className={view === 'graph' ? 'flex flex-wrap items-start gap-2' : 'flex flex-col'}
          >
            {pageRows.map((c) => {
              const folder = folderStarts.get(c.uuid)
              return (
                <Fragment key={c.uuid}>
                  {folder && <FolderHeader folder={folder} />}
                  <SessionRow conv={c} expanded={c.uuid === openUuid} box={view === 'graph'} onToggle={onToggle} />
                  {view === 'tree' && c.uuid === openUuid && content}
                </Fragment>
              )
            })}
          </div>
          {view === 'graph' && content}
          {pageCount > 1 && (
            <div data-testid="list-activity-pages" className="flex items-center gap-2 text-xs text-zinc-500">
              <button type="button" className={pageButton} disabled={current === 0} onClick={() => goToPage(current - 1)}>
                Earlier
              </button>
              <span>
                Sessions {current * PAGE_SIZE + 1}–{current * PAGE_SIZE + pageRows.length} of {conversations.length}
              </span>
              <button type="button" className={pageButton} disabled={current >= pageCount - 1} onClick={() => goToPage(current + 1)}>
                Later
              </button>
            </div>
          )}
        </>
      )}
    </div>
  )
})
