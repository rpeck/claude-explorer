/** Issue #46 P1-14: the tab in the URL and the last tab used (U-h, choice C). */
import { beforeEach, describe, expect, it } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import { server } from '../mocks/server'
import { ActivityPage } from '../../components/messages/ActivityPage'
import { ActivityLink } from '../../components/messages/ActivityLink'
import { LAST_ACTIVITY_TAB_PREF } from '../../lib/activityUrl'

const C = '11111111-1111-4111-8111-111111111111'

// This jsdom has no working localStorage; usePreferences writes through it.
const store = new Map<string, string>()
Object.defineProperty(window, 'localStorage', {
  configurable: true,
  value: {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
    clear: () => store.clear(),
  },
})

function Where() {
  const l = useLocation()
  return <output data-testid="where">{l.pathname + l.search}</output>
}

function renderAt(url: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route path="/activity" element={<ActivityPage />} />
          <Route path="/conversations/:uuid" element={<ActivityLink to={{ tab: 'code_mode', center: C }}>go</ActivityLink>} />
        </Routes>
        <Where />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  window.localStorage.clear()
  server.use(
    http.get('/api/preferences', () => HttpResponse.json({ version: 1, data: {} })),
    http.patch('/api/preferences', () => HttpResponse.json({ version: 1, data: {} })),
  )
})

describe('Activity tabs in the URL', () => {
  it('a URL tab wins, is stored as the last tab, and a click keeps the center and drops focus', async () => {
    renderAt(`/activity?tab=subagents&center=${C}&focus=a47f122549f03fce6`)
    expect(screen.getByRole('tab', { name: 'Subagents' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByTestId('subagents-tab')).toBeInTheDocument()
    await waitFor(() => expect(JSON.parse(window.localStorage.getItem(LAST_ACTIVITY_TAB_PREF) ?? 'null')).toBe('subagents'))
    fireEvent.click(screen.getByRole('tab', { name: 'Code Mode' }))
    expect(screen.getByTestId('where').textContent).toBe(`/activity?tab=code_mode&center=${C}`)
    await waitFor(() => expect(JSON.parse(window.localStorage.getItem(LAST_ACTIVITY_TAB_PREF) ?? 'null')).toBe('code_mode'))
  })

  it('an ActivityLink keeps a pin written with replaceState', () => {
    window.history.replaceState(null, '', '/conversations/x?pin=conv%3Ay')
    renderAt('/conversations/x')
    fireEvent.click(screen.getByText('go'))
    expect(screen.getByTestId('where').textContent).toBe(`/activity?tab=code_mode&center=${C}&pin=conv%3Ay`)
    window.history.replaceState(null, '', '/')
  })
})
