/**
 * Issue #46 P1-21 (coder's tests): the Subagents tab's list scope. The rows
 * come from the shared list view; 50-root pages; totals over the whole list;
 * one expanded session, and a graph request only for it; the scope switch
 * (AT5); the hidden-center note (M4); G9 for the session rows.
 */
import { Profiler, useEffect, type ProfilerOnRenderCallback } from 'react'
import { beforeEach, describe, expect, it } from 'vitest'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { server } from '../mocks/server'
import { ListActivityView } from '@/components/subagents/ListActivityView'
import { useSettings } from '@/contexts/SettingsContext'
import { useSearchPanel } from '@/contexts/SearchPanelContext'
import { useBookmarks } from '@/contexts/BookmarkContext'
import type { ConversationListItem, ConversationSource } from '@/lib/types'
import { QueryClient } from '@tanstack/react-query'
import { Route, Routes } from 'react-router'
import { ActivityPage } from '@/components/messages/ActivityPage'
import { AGENT_A, ccGraph, Providers, resetPrefs, serve, settle, subagentsUrl } from '../subagentsTab/harness'

/** A client with the app's 5-minute freshness for detail keys (lib/queryClient.ts), so a cached graph is fresh. */
function newClient() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })
  qc.setQueryDefaults(['conversations', 'detail'], { staleTime: 5 * 60 * 1000 })
  return qc
}

function renderActivity(url: string) {
  return render(
    <Providers qc={newClient()} url={url}>
      <Routes>
        <Route path="/activity" element={<ActivityPage />} />
        <Route path="*" element={<div data-testid="elsewhere" />} />
      </Routes>
    </Providers>,
  )
}

const uuid = (i: number) => `00000000-0000-4000-8000-${String(i).padStart(12, '0')}`

function item(i: number, extra: Partial<ConversationListItem> = {}): ConversationListItem {
  return {
    uuid: uuid(i),
    name: `Session ${i}`,
    model: 'claude-opus',
    created_at: '2026-11-01T10:00:00Z',
    // Newest first in the list's default order.
    updated_at: new Date(Date.UTC(2026, 10, 30) - i * 60_000).toISOString(),
    is_starred: false,
    message_count: 4,
    has_branches: false,
    source: 'CLAUDE_CODE' as ConversationSource,
    subagent_count: i % 4 === 0 ? 2 : 0,
    internal_run_count: 0,
    ...extra,
  }
}

function serveList(convs: ConversationListItem[]) {
  server.use(http.get('/api/conversations', () => HttpResponse.json(convs)))
}

const sessions = () => screen.queryAllByTestId('list-activity-session')
const sessionRow = (i: number) => sessions().find((r) => r.getAttribute('data-uuid') === uuid(i))
const graphRequests = (served: ReturnType<typeof serve>) => served.graph.map((u) => u.pathname.split('/')[3])
// getByRole over 50 rows is slow in jsdom: look inside the pager only.
const later = () => within(screen.getByTestId('list-activity-pages')).getByRole('button', { name: 'Later' })
const location = () => {
  const el = screen.getByTestId('location')
  return new URLSearchParams(el.getAttribute('data-search') ?? '')
}

beforeEach(() => resetPrefs())

describe('the list scope (46 P1-21)', () => {
  it('shows 50 roots per page, totals over the whole list, and makes no graph request on open', async () => {
    const served = serve({})
    serveList(Array.from({ length: 120 }, (_, i) => item(i)))
    renderActivity(subagentsUrl(null))
    await waitFor(() => expect(sessions()).toHaveLength(50), { timeout: 3000 })
    // 30 of the 120 have 2 subagents each.
    expect(screen.getByTestId('list-activity-totals').textContent).toBe('120 sessions · 30 with subagent transcripts · 60 subagents · 0 internal runs')
    expect(sessions()[0].getAttribute('data-uuid')).toBe(uuid(0))
    fireEvent.click(later())
    await waitFor(() => expect(sessions()[0].getAttribute('data-uuid')).toBe(uuid(50)))
    expect(screen.getByTestId('list-activity-pages').textContent).toContain('Sessions 51–100 of 120')
    fireEvent.click(later())
    await waitFor(() => expect(sessions()).toHaveLength(20))
    expect(later()).toBeDisabled()
    await settle(100)
    expect(served.graph).toHaveLength(0)
  }, 20_000)

  it('expands one session at a time; only it loads, and a cached graph loads again from the cache', async () => {
    const served = serve({ [uuid(0)]: { ...ccGraph(), session_uuid: uuid(0) }, [uuid(1)]: { ...ccGraph(), session_uuid: uuid(1) } })
    serveList([item(0), item(1), item(2)])
    renderActivity(subagentsUrl(null))
    await waitFor(() => expect(sessions()).toHaveLength(3), { timeout: 3000 })
    fireEvent.click(sessionRow(0)!)
    await waitFor(() => expect(screen.getByTestId('list-activity-expanded')).toHaveAttribute('data-uuid', uuid(0)))
    // A small session opens in the Graph (R18); wait for either view.
    await waitFor(() => expect(screen.queryByRole('tree') ?? screen.queryByTestId('agent-graph')).not.toBeNull())
    expect(graphRequests(served)).toEqual([uuid(0)])
    fireEvent.click(sessionRow(1)!)
    await waitFor(() => expect(screen.getByTestId('list-activity-expanded')).toHaveAttribute('data-uuid', uuid(1)))
    expect(screen.getAllByTestId('list-activity-expanded')).toHaveLength(1)
    expect(sessionRow(0)).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(sessionRow(0)!)
    await waitFor(() => expect(screen.getByTestId('list-activity-expanded')).toHaveAttribute('data-uuid', uuid(0)))
    await settle(100)
    expect(graphRequests(served)).toEqual([uuid(0), uuid(1)])
  })

  it('with no saved view, the Tree/Graph switch shows the view that the expanded session draws', async () => {
    serve({ [uuid(0)]: { ...ccGraph(), session_uuid: uuid(0) } })
    serveList([item(0), item(1)])
    renderActivity(subagentsUrl(null))
    await waitFor(() => expect(sessions()).toHaveLength(2), { timeout: 3000 })
    fireEvent.click(sessionRow(0)!)
    // A small session draws the Graph (R18), and the switch must say so.
    await waitFor(() => expect(screen.getByTestId('agent-graph')).toBeInTheDocument())
    expect(screen.getByRole('button', { name: 'Graph' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'Tree' })).toHaveAttribute('aria-pressed', 'false')
  })

  it('a Desktop row shows "Activity is not available for this source" and requests nothing; unknown counts give "at least"', async () => {
    const served = serve({})
    serveList([item(1, { source: 'CLAUDE_AI', subagent_count: undefined, internal_run_count: undefined }), item(4), item(5, { subagent_count: undefined })])
    renderActivity(subagentsUrl(null))
    await waitFor(() => expect(sessions()).toHaveLength(3), { timeout: 3000 })
    expect(screen.getByTestId('list-activity-totals').textContent).toBe('3 sessions · at least 1 with subagent transcripts · at least 2 subagents · 0 internal runs')
    expect(sessionRow(5)!.textContent).toContain('— subagents')
    fireEvent.click(sessionRow(1)!)
    expect(await screen.findByText('Activity is not available for this source')).toBeInTheDocument()
    await settle(100)
    expect(served.graph).toHaveLength(0)
  })

  it('every count 0 gives the "No subagent transcripts" text', async () => {
    serve({})
    serveList([item(1), item(2)])
    renderActivity(subagentsUrl(null))
    await waitFor(() => expect(sessions()).toHaveLength(2), { timeout: 3000 })
    expect(screen.getByTestId('list-activity-totals').textContent).toBe(
      'No subagent transcripts or internal runs reported in these 2 sessions. Expand a session to inspect its activity.',
    )
  })

  it('a center that the filters hide is no row, and a note says so (no exception)', async () => {
    serve({})
    serveList([item(1, { name: 'parse files' }), item(2, { name: 'deploy' })])
    renderActivity(subagentsUrl(uuid(2), '&scope=list&title=parse*'))
    await waitFor(() => expect(sessions()).toHaveLength(1), { timeout: 3000 })
    expect(sessionRow(2)).toBeUndefined()
    expect(screen.getByText('This session is hidden by the Conversation List filters')).toBeInTheDocument()
  })
})

describe('AT5: the scope switch (46 P1-21)', () => {
  it('"This session" is disabled without a center, with its tooltip', async () => {
    serve({})
    serveList([item(1)])
    renderActivity(subagentsUrl(null))
    const scope = await screen.findByRole('group', { name: 'Scope' }, { timeout: 3000 })
    const session = within(scope).getByRole('button', { name: 'This session' })
    expect(session).toBeDisabled()
    expect(session).toHaveAttribute('title', 'Open a conversation to see its session')
    expect(within(scope).getByRole('button', { name: 'This list' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('"This list" clears focus and keeps the center; "This session" goes back', async () => {
    serve({ [uuid(1)]: { ...ccGraph(), session_uuid: uuid(1) } })
    serveList([item(1)])
    renderActivity(subagentsUrl(uuid(1), `&focus=${AGENT_A}`))
    fireEvent.click(await screen.findByRole('button', { name: 'This list' }, { timeout: 3000 }))
    await waitFor(() => expect(location().get('scope')).toBe('list'))
    expect(location().get('focus')).toBeNull()
    expect(location().get('center')).toBe(uuid(1))
    expect(screen.getByTestId('subagents-tab')).toHaveAttribute('data-scope', 'list')
    fireEvent.click(await screen.findByRole('button', { name: 'This session' }))
    await waitFor(() => expect(location().get('scope')).toBeNull())
    expect(screen.getByTestId('subagents-tab')).toHaveAttribute('data-scope', 'session')
  })
})

// ---------------------------------------------------------------- G9 (rows)

let commits = 0
const onRender: ProfilerOnRenderCallback = (_id, phase) => {
  if (phase !== 'mount') commits += 1
}
type Controls = { settings: ReturnType<typeof useSettings>; search: ReturnType<typeof useSearchPanel>; bookmarks: ReturnType<typeof useBookmarks> }
const canary = { renders: 0, controls: null as Controls | null }
function Canary() {
  const controls = { settings: useSettings(), search: useSearchPanel(), bookmarks: useBookmarks() }
  useEffect(() => {
    canary.renders += 1
    canary.controls = controls
  })
  return null
}

describe('G9 (rows): list-scope rows do not follow the churning contexts (46 P1-21)', () => {
  it('flips of SettingsContext, SearchPanelContext, and BookmarksContext commit no render; a prop change does', async () => {
    serve({})
    const convs = Array.from({ length: 120 }, (_, i) => item(i))
    const onOpen = () => {}
    const qc = newClient()
    const ui = (list: ConversationListItem[]) => (
      <Providers qc={qc} url="/activity?tab=subagents">
        <Canary />
        <Profiler id="list" onRender={onRender}>
          <ListActivityView conversations={list} center={null} onOpenSession={onOpen} />
        </Profiler>
      </Providers>
    )
    const { rerender } = render(ui(convs))
    await waitFor(() => expect(canary.controls?.bookmarks.isLoaded).toBe(true))
    await settle(100)
    expect(sessions()).toHaveLength(50)
    commits = 0
    const c = () => canary.controls!
    const flips: [string, () => unknown][] = [
      ['showCodeMode', () => c().settings.setShowCodeMode(!c().settings.showCodeMode)],
      ['search panel', () => c().search.toggle()],
      ['bookmarks', () => c().bookmarks.reload()],
    ]
    for (const [name, flip] of flips) {
      const seen = canary.renders
      await act(async () => {
        await flip()
      })
      await waitFor(() => expect(canary.renders, name).toBeGreaterThan(seen))
    }
    await settle()
    expect(commits).toBe(0)
    rerender(ui(convs.map((x, i) => (i === 3 ? { ...x, name: 'Renamed' } : x))))
    await settle()
    expect(commits).toBeGreaterThan(0)
    expect(sessionRow(3)!.textContent).toContain('Renamed')
  })
})
