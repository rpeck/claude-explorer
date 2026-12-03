/* eslint-disable react-refresh/only-export-components -- safe: test helper module, not a component module; HMR rules do not apply. */
/**
 * 46 P1-20: the Conversation List badge. Synthetic rows, an app shell
 * (RootLayout with a probe page in its Outlet), and the names the tests
 * assume.
 *
 * ASSUMED NAMES (ui-words.md has no words for the badge yet):
 *   - The badge is a link (`<a href>`) to
 *     `/activity?tab=subagents&center=<uuid>` plus the list parameters
 *     (activity-url.md §3). The tests find it by that href, not by a test id.
 *   - Its visible text holds the count, and its accessible name says
 *     "<N> subagent" or "<N> subagents" (BADGE_NAME).
 */
import type { ReactElement, ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { http, HttpResponse } from 'msw'
import { render } from '@testing-library/react'
import { SettingsProvider } from '@/contexts/SettingsContext'
import { SourceFilterProvider } from '@/contexts/SourceFilterContext'
import { SearchPanelProvider } from '@/contexts/SearchPanelContext'
import { SearchPinProvider } from '@/contexts/SearchPinContext'
import { KeyboardNavigationProvider } from '@/contexts/KeyboardNavigationContext'
import { FilterProvider } from '@/contexts/FilterContext'
import { BookmarkProvider } from '@/contexts/BookmarkContext'
import { FetchPipelineProvider } from '@/contexts/FetchPipelineContext'
import { RootLayout } from '@/components/layout/RootLayout'
import type { ConversationListItem } from '@/lib/types'
import { server } from '../mocks/server'
import { conv, serveRows } from '../listView/listViewHarness'

export { conv }

/** Assumed accessible name of the badge for `n` subagents. */
export const BADGE_NAME = (n: number) => new RegExp(`\\b${n} subagents?\\b`, 'i')

export const LEGACY_AGENT_NAME = 'Legacy expand-list agent'

/**
 * Rows of every source. The counts follow models.md §3.3; Cowork rows carry
 * a count only "when known" (W5 brief), so one has it and one does not.
 */
export function badgeRows(): ConversationListItem[] {
  const t = (h: number) => new Date(Date.UTC(2026, 10, 30, 12 - h)).toISOString()
  return [
    conv('cc-three', { updated_at: t(1), subagent_count: 3, internal_run_count: 2 }),
    conv('codex-one', { updated_at: t(2), source: 'CODEX', subagent_count: 1, internal_run_count: 0 }),
    conv('cowork-two', { updated_at: t(3), source: 'CLAUDE_COWORK', subagent_count: 2 }),
    conv('cc-zero', { updated_at: t(4), subagent_count: 0, internal_run_count: 4 }),
    conv('cc-absent', { updated_at: t(5), internal_run_count: 5 }),
    conv('codex-zero', { updated_at: t(6), source: 'CODEX', subagent_count: 0 }),
    conv('cowork-absent', { updated_at: t(7), source: 'CLAUDE_COWORK' }),
    conv('desktop', { updated_at: t(8), source: 'CLAUDE_AI' }),
    // The old expand list came from `subagents`; the badge reads only the count.
    conv('legacy-list', {
      updated_at: t(9),
      subagents: [
        {
          uuid: 'legacy-sub',
          agent_id: 'a1',
          name: LEGACY_AGENT_NAME,
          model: 'm',
          created_at: t(9),
          updated_at: t(9),
          message_count: 3,
        },
      ],
    }),
  ]
}

export const WITH_BADGE: [string, number][] = [
  ['cc-three', 3],
  ['codex-one', 1],
  ['cowork-two', 2],
]
export const WITHOUT_BADGE = ['cc-zero', 'cc-absent', 'codex-zero', 'cowork-absent', 'desktop', 'legacy-list']

/** Serve the rows, the side requests, and an empty search. */
export function serveBadgeRows(rows: ConversationListItem[]): void {
  serveRows(rows, {})
  server.use(
    http.get('/api/search', () =>
      HttpResponse.json({ results: [], total_messages_matched: 0, returned_messages: 0, truncated: false }),
    ),
    http.post('/api/search', () =>
      HttpResponse.json({ results: [], total_messages_matched: 0, returned_messages: 0, truncated: false }),
    ),
  )
}

/** The current route, for the tests. */
export function LocationProbe({ children }: { children?: ReactNode }) {
  const loc = useLocation()
  return (
    <>
      <div data-testid="location">{loc.pathname + loc.search}</div>
      {children}
    </>
  )
}

/** RootLayout with `page` in its Outlet on the conversation routes and on /activity. */
export function renderBadgeShell(entry: string, page: ReactElement): void {
  // SearchPinProvider and buildActivityHref read window.location, not the router.
  window.history.replaceState(null, '', entry)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 0 } } })
  render(
    <QueryClientProvider client={queryClient}>
      <SettingsProvider>
        <SourceFilterProvider>
          <FilterProvider>
            <BookmarkProvider>
              <FetchPipelineProvider>
                <MemoryRouter initialEntries={[entry]}>
                  <SearchPinProvider>
                    <SearchPanelProvider>
                      <KeyboardNavigationProvider>
                        <Routes>
                          <Route element={<RootLayout />}>
                            <Route path="conversations" element={page} />
                            <Route path="conversations/:uuid" element={page} />
                            <Route path="activity" element={page} />
                          </Route>
                        </Routes>
                      </KeyboardNavigationProvider>
                    </SearchPanelProvider>
                  </SearchPinProvider>
                </MemoryRouter>
              </FetchPipelineProvider>
            </BookmarkProvider>
          </FilterProvider>
        </SourceFilterProvider>
      </SettingsProvider>
    </QueryClientProvider>,
  )
}

/** The Conversation List row (the element with `data-out-of-scope`) of `uuid`. */
export function rowOf(uuid: string): HTMLElement | null {
  return (
    Array.from(document.querySelectorAll<HTMLElement>('[data-out-of-scope]')).find(
      (row) => row.querySelector('span[title]')?.getAttribute('title') === `Title ${uuid}`,
    ) ?? null
  )
}

/** Every link into /activity whose `center` is `uuid` (the badge of that row). */
export function badgesOf(uuid: string): HTMLAnchorElement[] {
  return Array.from(document.querySelectorAll<HTMLAnchorElement>('a[href]')).filter((a) => {
    const url = new URL(a.getAttribute('href') ?? '', 'http://x')
    return url.pathname === '/activity' && url.searchParams.get('center') === uuid
  })
}

export function currentLocation(): URL {
  const text = document.querySelector('[data-testid="location"]')?.textContent ?? ''
  return new URL(text, 'http://x')
}
