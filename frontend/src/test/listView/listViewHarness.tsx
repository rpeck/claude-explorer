/**
 * 46 P1-15: synthetic rows and an app shell (RootLayout with a test page in
 * its Outlet) for the shared list view tests. Synthetic data only.
 */
import type { ReactElement, ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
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
import type { FiltersState } from '@/lib/filterEngine'
import { server } from '../mocks/server'
import { serveApp } from '../sources/fakeRegistry'

const HOUR = 3_600_000

/** One list row; the title is unique, so the DOM row maps back to its uuid. */
export function conv(uuid: string, o: Partial<ConversationListItem> = {}): ConversationListItem {
  return {
    uuid,
    name: `Title ${uuid}`,
    model: 'm',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    is_starred: false,
    message_count: 2,
    has_branches: false,
    source: 'CLAUDE_CODE',
    project_path: null,
    project_name: null,
    ...o,
  }
}

export const ago = (now: number, hours: number) => new Date(now - hours * HOUR).toISOString()

/** A named filter that hides titles with "notes". */
export const HIDE_NOTES: FiltersState = {
  nodes: {
    f1: {
      id: 'f1',
      type: 'atom',
      name: 'No notes',
      enabled: true,
      patterns: ['*notes*'],
      behavior: 'hide',
      mode: 'glob',
      target: 'title',
    },
  },
  activeId: 'f1',
}

/**
 * The app rows, in the server's order (newest first). Times are relative to
 * the real clock, with wide margins around the 24-hour window.
 */
export function appRows(now = Date.now()): ConversationListItem[] {
  return [
    conv('a1', { updated_at: ago(now, 1), project_name: 'alpha', project_path: '/home/u/src/alpha' }),
    conv('b1', { updated_at: ago(now, 1.5), project_name: 'beta', project_path: '/home/u/src/beta' }),
    conv('d1', { updated_at: ago(now, 1.7), source: 'CLAUDE_AI', organization_id: 'org-1' }),
    conv('a2', { updated_at: ago(now, 2), project_name: 'alpha', project_path: '/home/u/work/alpha', name: 'Unique zebra task' }),
    conv('n1', { updated_at: ago(now, 3), project_name: 'alpha', project_path: '/home/u/src/alpha', name: 'Scratch notes' }),
    conv('a3', { updated_at: ago(now, 48), project_name: 'alpha', project_path: '/home/u/src/alpha' }),
  ]
}

/** Serve `rows` like the backend: `source` and `organization_id` filter on the server. */
export function serveRows(rows: ConversationListItem[], prefs: Record<string, unknown> = {}): void {
  serveApp({ sidebarFiltersOpen: false, ...prefs })
  server.use(
    http.get('/api/conversations', ({ request }) => {
      const url = new URL(request.url)
      const source = url.searchParams.get('source')
      const org = url.searchParams.get('organization_id')
      return HttpResponse.json(
        rows.filter((c) => (!source || c.source === source) && (!org || c.organization_id === org)),
      )
    }),
    http.get('/api/health/watcher', () =>
      HttpResponse.json({ installed: true, platform: 'darwin', install_command: '', docs_url: '' }),
    ),
  )
}

/** RootLayout, with `page` in its Outlet, at `entry`. */
export function renderShell(entry: string, page: ReactElement): void {
  // SearchPinProvider reads `?pin=` from window.location, not from the router.
  window.history.replaceState(null, '', entry)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 0 } } })
  const Shell = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>
      <SettingsProvider>
        <SourceFilterProvider>
          <FilterProvider>
            <BookmarkProvider>
              <FetchPipelineProvider>
                <MemoryRouter initialEntries={[entry]}>
                  <SearchPinProvider>
                    <SearchPanelProvider>
                      <KeyboardNavigationProvider>{children}</KeyboardNavigationProvider>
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
  render(
    <Shell>
      <Routes>
        <Route element={<RootLayout />}>
          <Route path="conversations" element={page} />
          <Route path="conversations/:uuid" element={page} />
        </Route>
      </Routes>
    </Shell>,
  )
}

/** The Conversation List's rows, in display order, as uuids (from the unique titles). */
export function sidebarIds(rows: ConversationListItem[]): string[] {
  const byName = new Map(rows.map((c) => [c.name, c.uuid]))
  return Array.from(document.querySelectorAll<HTMLElement>('[data-out-of-scope]'), (row) => {
    const title = row.querySelector('span[title]')?.getAttribute('title') ?? ''
    return byName.get(title) ?? `?${title}`
  })
}

/** The rows that the list dims (the search pin). */
export function dimmedIds(rows: ConversationListItem[]): string[] {
  const all = sidebarIds(rows)
  return Array.from(document.querySelectorAll<HTMLElement>('[data-out-of-scope]'))
    .map((row, i) => (row.dataset.outOfScope === 'true' ? all[i] : null))
    .filter((id): id is string => id !== null)
}
