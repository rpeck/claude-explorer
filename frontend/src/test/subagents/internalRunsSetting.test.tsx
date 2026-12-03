/**
 * Issue #46 P1-28a: the Settings control "Include internal runs in search and MCP".
 * Words: PLANS/contracts/46-phase1/ui-words.md §5. Key `includeInternalRuns`,
 * default off; a saved change marks the search caches stale.
 */
import { describe, expect, it } from 'vitest'
import { http, HttpResponse } from 'msw'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter } from 'react-router'

import { server } from '../mocks/server'
import { serveApp } from '../sources/fakeRegistry'
import { SettingsProvider } from '@/contexts/SettingsContext'
import { SettingsPage } from '@/routes/SettingsPage'

const LABEL = 'Include internal runs in search and MCP'
const SEARCH_KEY = ['search', 'compaction']

function setup(prefs: Record<string, unknown>) {
  serveApp(prefs)
  const bodies: Record<string, unknown>[] = []
  const data = { ...prefs }
  server.use(
    http.get('/api/config', () =>
      HttpResponse.json({ data_dir: '/home/tester/.claude-explorer/conversations', config_corrupt_reason: null, version: '0.0.0-46' }),
    ),
    http.get('/api/config/stats', () => HttpResponse.json({ conversation_count: 1 })),
    http.patch('/api/preferences', async ({ request }) => {
      const body = (await request.json()) as { data?: Record<string, unknown> }
      bodies.push(body.data ?? {})
      Object.assign(data, body.data)
      return HttpResponse.json({ version: 1, data })
    }),
  )
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  qc.setQueryData(SEARCH_KEY, { results: [] })
  render(
    <QueryClientProvider client={qc}>
      <SettingsProvider>
        <BrowserRouter>
          <SettingsPage />
        </BrowserRouter>
      </SettingsProvider>
    </QueryClientProvider>,
  )
  return { qc, bodies }
}

const control = () => screen.findByLabelText(LABEL) as Promise<HTMLInputElement>

describe('Settings: include internal runs in search and MCP', () => {
  it('is off by default and shows its help text', async () => {
    setup({})
    expect((await control()).checked).toBe(false)
    expect(document.body.textContent).toContain('Claude Code compactions and side questions, and Codex compactions')
  })

  it('a click saves includeInternalRuns: true and marks the search caches stale', async () => {
    const { qc, bodies } = setup({})
    const el = await control()
    expect(qc.getQueryState(SEARCH_KEY)?.isInvalidated).toBe(false)
    await userEvent.click(el)
    await waitFor(() => expect(bodies).toContainEqual({ includeInternalRuns: true }))
    await waitFor(() => expect(qc.getQueryState(SEARCH_KEY)?.isInvalidated).toBe(true))
    expect(el.checked).toBe(true)
  })

  it('a refused write leaves the search caches as they are', async () => {
    const { qc } = setup({})
    let refused = 0
    server.use(http.patch('/api/preferences', () => {
      refused += 1
      return HttpResponse.json({ detail: 'cloud-sync gate' }, { status: 409 })
    }))
    await userEvent.click(await control())
    await waitFor(() => expect(refused).toBe(1))
    await new Promise((r) => setTimeout(r, 50))
    expect(qc.getQueryState(SEARCH_KEY)?.isInvalidated).toBe(false)
  })
})
