/**
 * P1-15 coder checks: the pure list-view rules, and that typing in the
 * sidebar's title search re-renders neither RootLayout nor the routed page.
 */
import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { server } from '../mocks/server'
import { Route, Routes } from 'react-router'
import { orderedConversations, visibleConversations } from '@/lib/conversationListView'
import type { FiltersState } from '@/lib/filterEngine'
import type { ConversationListItem } from '@/lib/types'
import { AppProviders } from '../sources/harness'
import { serveApp } from '../sources/fakeRegistry'
import { mockConversations } from '../mocks/data'

const layoutRenders = vi.hoisted(() => ({ n: 0 }))
// useMediaQuery runs only in RootLayout, so its calls count RootLayout's renders.
vi.mock('@/hooks/useMediaQuery', () => ({
  useMediaQuery: () => {
    layoutRenders.n += 1
    return false
  },
}))

const { RootLayout } = await import('@/components/layout/RootLayout')

const noFilters = { nodes: {}, activeId: null } as unknown as FiltersState

function row(uuid: string, extra: Partial<ConversationListItem> = {}): ConversationListItem {
  return {
    uuid,
    name: uuid,
    updated_at: '2026-11-30T12:00:00Z',
    created_at: '2026-11-30T12:00:00Z',
    is_starred: false,
    source: 'claude-code',
    project_name: 'p',
    project_path: '/w/p',
    ...extra,
  } as ConversationListItem
}

describe('visibleConversations', () => {
  const now = Date.parse('2026-12-01T12:00:00Z')
  const rows = [
    row('alpha', { project_path: '/w/one' }),
    row('beta', { updated_at: '2026-10-01T00:00:00Z' }),
    row('gamma', { name: 'Gamma notes' }),
  ]

  it('applies the search, path, Last:, and title rules together', () => {
    expect(visibleConversations(rows, { now, filtersState: noFilters }).map((c) => c.uuid)).toEqual([
      'alpha',
      'beta',
      'gamma',
    ])
    expect(visibleConversations(rows, { now, search: 'ONE', filtersState: noFilters }).map((c) => c.uuid)).toEqual([
      'alpha',
    ])
    expect(visibleConversations(rows, { now, path: '/w/p', filtersState: noFilters }).map((c) => c.uuid)).toEqual([
      'beta',
      'gamma',
    ])
    expect(visibleConversations(rows, { now, recentHours: 24, filtersState: noFilters }).map((c) => c.uuid)).toEqual([
      'alpha',
      'gamma',
    ])
    expect(visibleConversations(rows, { now, title: 'Gamma*', filtersState: noFilters }).map((c) => c.uuid)).toEqual([
      'gamma',
    ])
  })

  it('orders starred rows first when flat, and folder by folder when grouped', () => {
    const list = [row('a'), row('b', { is_starred: true }), row('c')]
    expect(orderedConversations(list, null).map((c) => c.uuid)).toEqual(['b', 'a', 'c'])
    const folders = [
      { key: 'y', name: 'y', convs: [list[2]] },
      { key: 'x', name: 'x', convs: [list[0], list[1]] },
    ]
    expect(orderedConversations(list, folders).map((c) => c.uuid)).toEqual(['c', 'a', 'b'])
  })
})

describe('the title search lives in the list-view provider', () => {
  it('typing re-renders neither RootLayout nor the routed page', async () => {
    let pageRenders = 0
    function Page() {
      pageRenders += 1
      return <div>page</div>
    }
    serveApp({})
    server.use(http.get('/api/health/watcher', () => HttpResponse.json({ installed: true })))
    render(
      <AppProviders>
        <Routes>
          <Route element={<RootLayout />}>
            <Route path="*" element={<Page />} />
          </Route>
        </Routes>
      </AppProviders>,
    )
    const input = await screen.findByTestId('sidebar-title-search')
    await screen.findAllByText(mockConversations[0].name)
    const layoutBefore = layoutRenders.n
    expect(layoutBefore).toBeGreaterThan(0)
    const pageBefore = pageRenders
    for (const text of ['R', 'Re', 'Rea', 'React']) fireEvent.change(input, { target: { value: text } })
    expect((input as HTMLInputElement).value).toBe('React')
    // The list (a consumer) did update.
    await waitFor(() => expect(screen.queryByText(mockConversations[1].name)).toBeNull())
    expect(layoutRenders.n).toBe(layoutBefore)
    expect(pageRenders).toBe(pageBefore)
  })
})
