/* eslint-disable react-refresh/only-export-components -- safe: test helper module, not a component module. */
/**
 * 46 P1-21: the Activity page's list scope (`/activity?tab=subagents`
 * without `center`, or with `scope=list`). Synthetic rows, the app shell
 * (RootLayout with the Activity page in its Outlet), and MSW handlers.
 *
 * ASSUMED NAMES (pinned here only, so the combine adapts them in one place):
 * - A session row of the list scope carries `data-uuid={uuid}` (`data-testid="list-activity-session"`),
 *   inside `[data-testid="subagents-tab"]`; one element per row.
 * - The row's expand control is the row or a descendant with
 *   `aria-expanded` ("true" while expanded). A click toggles it.
 * - An expanded session shows its Tree (`role="tree"`) or its Graph
 *   (`role="group"` named "Subagent graph"), picked by the "Tree" and
 *   "Graph" controls, else by R18 (Graph for 50 agents or fewer).
 * - The totals are in `[data-testid="list-activity-totals"]`, with the
 *   text "<N> sessions" and "<M> subagents" ("at least <M> subagents" when
 *   a supported row's count is unknown). A Desktop row counts 0.
 * - A row shows its `subagent_count`; an unknown count shows "—".
 * - The page control is a button named "Later" (ui-words.md §1, "List scope pager").
 * - The scope switch: controls named "This session" and "This list"
 *   (ui-words.md §1), found by role like the P1-18 controls.
 * - The other words come from ui-words.md §1: "This session is hidden by
 *   the Conversation List filters", "No subagent transcripts or internal
 *   runs reported in these <N> sessions. ...", "Activity is not available
 *   for this source".
 * - `ListActivityView` keeps the P1-14 props (`conversations`, `center`,
 *   `onOpenSession`).
 */
import type { ReactNode } from 'react'
import { screen, render, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { http, HttpResponse } from 'msw'
import { SettingsProvider } from '@/contexts/SettingsContext'
import { SourceFilterProvider } from '@/contexts/SourceFilterContext'
import { SearchPanelProvider } from '@/contexts/SearchPanelContext'
import { SearchPinProvider } from '@/contexts/SearchPinContext'
import { KeyboardNavigationProvider } from '@/contexts/KeyboardNavigationContext'
import { FilterProvider } from '@/contexts/FilterContext'
import { BookmarkProvider } from '@/contexts/BookmarkContext'
import { FetchPipelineProvider } from '@/contexts/FetchPipelineContext'
import { RootLayout } from '@/components/layout/RootLayout'
import { ActivityPage } from '@/components/messages/ActivityPage'
import type { ConversationListItem, SubagentGraph } from '@/lib/types'
import { server } from '../mocks/server'
import { serveRows } from '../listView/listViewHarness'
import { edge, graphOf, node, queryControl } from '../subagentsTab/harness'

export { conv, appRows, HIDE_NOTES, sidebarIds } from '../listView/listViewHarness'
export { isDisabled, isOn, queryControl, settle, tooltipOf, SESSION, AGENT_A, ccGraph } from '../subagentsTab/harness'

// ---------------------------------------------------------------- words and names

/** The longest wait for one result (a loaded machine runs several suites at once). */
export const WAIT = 6000

export const ROW_ATTR = 'data-uuid'
export const TOTALS = 'list-activity-totals'
export const NEXT_PAGE = 'Later' // ui-words.md §1, "List scope pager"
export const THIS_SESSION = 'This session'
export const THIS_LIST = 'This list'
export const HIDDEN_CENTER = 'This session is hidden by the Conversation List filters'
export const UNAVAILABLE = 'Activity is not available for this source'
export const SESSION_TIP = 'Open a conversation to see its session'
export const allZero = (n: number) =>
  `No subagent transcripts or internal runs reported in these ${n} sessions. Expand a session to inspect its activity.`
export const UNKNOWN_COUNT = '—'
export const sessionsTotal = (n: number) => new RegExp(`\\b${n.toLocaleString('en-US').replace(',', ',?')} sessions\\b`)
export const agentsTotal = (n: number, atLeast = false) => new RegExp(`${atLeast ? 'at least ' : '(?<!at least )'}\\b${n} subagents\\b`, 'i')

// ---------------------------------------------------------------- data

/** `n` agents spawned by session `uuid`. */
export function graphFor(uuid: string, n: number): SubagentGraph {
  const ids = Array.from({ length: n }, (_, i) => `a${uuid.replace(/[^0-9a-f]/g, '').padEnd(4, '0').slice(0, 4)}${String(i).padStart(12, '0')}`)
  return graphOf(
    ids.map((id) => node(id, { agent_type: 'general-purpose', description: `Task ${id}`, locator: { session_uuid: uuid, agent_id: id, message_uuid: null }, caller_id: uuid })),
    ids.map((id) => edge('spawned', uuid, id)),
    [],
    { session_uuid: uuid },
  )
}

// ---------------------------------------------------------------- MSW

const NO_PEERS = { scope: 'active', center_key: null, hops: null, subagents: false, sessions: [], messages: [] }

export interface Served {
  /** The uuid of every graph request, in order. */
  graph: string[]
}

/**
 * Serve the rows (the sidebar's side requests too) and the graph route.
 * A uuid without a graph gets a 2-agent graph. `gate(uuid)` holds that
 * session's graph answer until the returned release is called.
 */
export function serveListScope(
  rows: ConversationListItem[],
  prefs: Record<string, unknown> = {},
  graphs: Record<string, SubagentGraph> = {},
) {
  serveRows(rows, { listRecentOnly: false, ...prefs })
  const served: Served = { graph: [] }
  const gates = new Map<string, Promise<void>>()
  server.use(
    http.get('/api/search', () => HttpResponse.json({ results: [], total_messages_matched: 0, returned_messages: 0, truncated: false })),
    http.post('/api/search', () => HttpResponse.json({ results: [], total_messages_matched: 0, returned_messages: 0, truncated: false })),
    http.get('/api/conversations/:uuid/subagents', async ({ params }) => {
      const uuid = String(params.uuid)
      served.graph.push(uuid)
      await gates.get(uuid)
      return HttpResponse.json(graphs[uuid] ?? graphFor(uuid, 2))
    }),
    http.get('/api/peers/active', () => HttpResponse.json(NO_PEERS)),
    http.get('/api/conversations/:uuid/peers', () => HttpResponse.json(NO_PEERS)),
    http.get('/api/conversations/:uuid/steps', () => new HttpResponse(null, { status: 404 })),
    http.get('/api/conversations/:uuid', ({ params }) => {
      const row = rows.find((c) => c.uuid === String(params.uuid))
      if (!row) return new HttpResponse(null, { status: 404 })
      return HttpResponse.json({ ...row, summary: '', human_message_count: 1, messages: [], current_leaf_message_uuid: '' })
    }),
  )
  const gate = (uuid: string) => {
    let release = () => {}
    gates.set(uuid, new Promise<void>((r) => (release = r)))
    return () => release()
  }
  return { served, gate }
}

// ---------------------------------------------------------------- render

function LocationProbe() {
  const loc = useLocation()
  return <div data-testid="location" data-search={loc.search} hidden />
}

/** The router's current query string, as a URLSearchParams. */
export function currentSearch(): URLSearchParams {
  return new URLSearchParams(document.querySelector('[data-testid="location"]')?.getAttribute('data-search') ?? '')
}

/** A query client with the app's 30 s default staleTime, so a fresh graph is not fetched again. */
export const appClient = () => new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 30_000 } } })

/** RootLayout with the Activity page at `/activity`, at `entry`. */
export function renderListShell(entry: string) {
  // SearchPinProvider and buildActivityHref read window.location, not the router.
  window.history.replaceState(null, '', entry)
  const qc = appClient()
  const Shell = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>
      <SettingsProvider>
        <SourceFilterProvider>
          <FilterProvider>
            <BookmarkProvider>
              <FetchPipelineProvider>
                <MemoryRouter initialEntries={[entry]}>
                  <SearchPinProvider>
                    <SearchPanelProvider>
                      <KeyboardNavigationProvider>
                        {children}
                        <LocationProbe />
                      </KeyboardNavigationProvider>
                    </SearchPanelProvider>
                  </SearchPinProvider>
                </MemoryRouter>
              </FetchPipelineProvider>
            </BookmarkProvider>
          </FilterProvider>
        </SourceFilterProvider>
      </SettingsProvider>
    </QueryClientProvider>
  )
  return render(
    <Shell>
      <Routes>
        <Route element={<RootLayout />}>
          <Route path="activity" element={<ActivityPage />} />
          <Route path="*" element={<div data-testid="elsewhere" />} />
        </Route>
      </Routes>
    </Shell>,
  )
}

export const listUrl = (extra = '') => `/activity?tab=subagents&scope=list${extra}`

// ---------------------------------------------------------------- queries

export const tab = () => screen.queryByTestId('subagents-tab')

/** The list scope's session rows, as uuids, in display order. */
export function listIds(): string[] {
  const t = tab()
  if (!t) return []
  return [...new Set(Array.from(t.querySelectorAll<HTMLElement>(`[${ROW_ATTR}]`), (e) => e.getAttribute(ROW_ATTR)!))]
}

export function listRow(uuid: string): HTMLElement | null {
  return tab()?.querySelector<HTMLElement>(`[${ROW_ATTR}="${uuid}"]`) ?? null
}

export function expandToggle(uuid: string): HTMLElement | null {
  const row = listRow(uuid)
  if (!row) return null
  return row.hasAttribute('aria-expanded') ? row : row.querySelector<HTMLElement>('[aria-expanded]')
}

export const isExpanded = (uuid: string) => expandToggle(uuid)?.getAttribute('aria-expanded') === 'true'

/** The expanded sessions' views: every Tree and every Graph on the tab. */
export function views(): { trees: number; graphs: number } {
  return {
    trees: screen.queryAllByRole('tree').length,
    graphs: screen.queryAllByRole('group', { name: 'Subagent graph' }).length,
  }
}

/** Wait for a control by its name: the app shell can be slow on a loaded machine. */
export async function findControl(name: string, timeout = WAIT): Promise<HTMLElement> {
  let el: HTMLElement | null = null
  await waitFor(() => {
    el = queryControl(name)
    if (!el) throw new Error(`no control named "${name}"`)
  }, { timeout })
  return el!
}

export const totalsText = () => screen.queryByTestId(TOTALS)?.textContent?.replace(/\s+/g, ' ') ?? ''
