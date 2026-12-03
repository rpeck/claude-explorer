/**
 * Issue #46 P1-16, G9 (blocks): list-rendered agent blocks do not follow the
 * churning contexts (AGENTS.md "Performance Work", invariant 1). 120 blocks
 * render under the real SettingsProvider, SearchPanelProvider, and
 * BookmarkProvider. A React Profiler around each block counts its commits.
 * Flipping unrelated values of the three contexts must commit zero block
 * renders; a prop change must re-render the changed block.
 */
import { Profiler, useEffect, type ProfilerOnRenderCallback, type ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { http, HttpResponse } from 'msw'

// jsdom here ships a stub localStorage (as in SearchPanelContext.requestFocus.test.tsx).
const localStorageMock = (() => {
  let store: Record<string, string> = {}
  return {
    getItem: vi.fn((k: string) => (k in store ? store[k] : null)),
    setItem: vi.fn((k: string, v: string) => { store[k] = v }),
    removeItem: vi.fn((k: string) => { delete store[k] }),
    clear: vi.fn(() => { store = {} }),
  }
})()
Object.defineProperty(window, 'localStorage', { value: localStorageMock })

import { server } from '../mocks/server'
import { AgentToolBlock } from '@/components/message/blocks/AgentToolBlock'
import { SettingsProvider, useSettings } from '@/contexts/SettingsContext'
import { SearchPanelProvider, useSearchPanel } from '@/contexts/SearchPanelContext'
import { BookmarkProvider, useBookmarks } from '@/contexts/BookmarkContext'
import { SourceFilterProvider } from '@/contexts/SourceFilterContext'
import { FilterProvider } from '@/contexts/FilterContext'
import { SearchPinProvider } from '@/contexts/SearchPinContext'
import type { ContentBlock } from '@/lib/types'
import { SESSION, agentBlock, invocation } from './harness'

const N = 120

function blocks(): ContentBlock[] {
  return Array.from({ length: N }, (_, i) =>
    agentBlock({ id: `toolu_${String(i).padStart(4, '0')}`, ref: { description: `Agent task ${i}`, agent_id: `a${String(i).padStart(16, '0')}` } }),
  )
}

const commits = new Map<string, number>()
const onRender: ProfilerOnRenderCallback = (id, phase) => {
  if (phase !== 'mount') commits.set(id, (commits.get(id) ?? 0) + 1)
}
const totalCommits = () => [...commits.values()].reduce((a, b) => a + b, 0)

type RowComponent = (props: { block: ContentBlock; sessionUuid: string }) => ReactNode

/** A control row that breaks invariant 1 on purpose: proves the counter sees it. */
function ContextReadingRow({ block }: { block: ContentBlock; sessionUuid: string }) {
  const { showCodeMode } = useSettings()
  return <span>{block.subagent_ref?.description} {String(showCodeMode)}</span>
}

function Rows({ items, Row }: { items: ContentBlock[]; Row: RowComponent }) {
  return (
    <>
      {items.map((b, i) => (
        <Profiler key={i} id={`row-${i}`} onRender={onRender}>
          <div data-testid={`row-${i}`}>
            <Row block={b} sessionUuid={SESSION} />
          </div>
        </Profiler>
      ))}
    </>
  )
}

type Controls = {
  settings: ReturnType<typeof useSettings>
  search: ReturnType<typeof useSearchPanel>
  bookmarks: ReturnType<typeof useBookmarks>
}
const canary = { renders: 0, controls: null as Controls | null }

/** Subscribes to all three contexts: proves that each flip really happened. */
function Canary() {
  const controls = { settings: useSettings(), search: useSearchPanel(), bookmarks: useBookmarks() }
  // No deps: runs after every commit in which the canary rendered.
  useEffect(() => {
    canary.renders += 1
    canary.controls = controls
  })
  return null
}

function installHandlers() {
  const prefs: Record<string, unknown> = {}
  server.use(
    http.get('/api/preferences', () => HttpResponse.json({ version: 1, data: prefs })),
    http.patch('/api/preferences', async ({ request }) => {
      const json = (await request.json()) as { data?: Record<string, unknown> }
      Object.assign(prefs, json.data ?? {})
      return HttpResponse.json({ version: 1, data: prefs })
    }),
    http.get('/api/bookmarks', () => HttpResponse.json({ bookmarks: [] })),
    http.get('/api/conversations', () => HttpResponse.json([])),
    http.get('/api/orgs', () => HttpResponse.json([])),
    http.get('/api/search', () =>
      HttpResponse.json({ results: [], total_messages_matched: 0, returned_messages: 0, truncated: false }),
    ),
  )
}

function renderList(items: ContentBlock[], Row: RowComponent = AgentToolBlock) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })
  function Providers({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={[`/conversations/${SESSION}`]}>
          <SettingsProvider>
            <SourceFilterProvider>
              <FilterProvider>
                <BookmarkProvider>
                  <SearchPinProvider>
                    <SearchPanelProvider>{children}</SearchPanelProvider>
                  </SearchPinProvider>
                </BookmarkProvider>
              </FilterProvider>
            </SourceFilterProvider>
          </SettingsProvider>
        </MemoryRouter>
      </QueryClientProvider>
    )
  }
  const tree = (rows: ContentBlock[]) => (
    <>
      <Canary />
      <Rows items={rows} Row={Row} />
    </>
  )
  const result = render(tree(items), { wrapper: Providers })
  return { ...result, rerenderRows: (rows: ContentBlock[]) => result.rerender(tree(rows)) }
}

async function settle() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 50))
  })
}

describe('G9: agent blocks do not re-render on a context flip', () => {
  it('the counter sees a row that reads a churning context (control)', async () => {
    installHandlers()
    commits.clear()
    canary.renders = 0
    renderList(blocks(), ContextReadingRow)
    await waitFor(() => expect(canary.controls?.bookmarks.isLoaded).toBe(true))
    await settle()
    const before = totalCommits()
    await act(async () => canary.controls!.settings.setShowCodeMode(!canary.controls!.settings.showCodeMode))
    await settle()
    expect(totalCommits() - before).toBe(N)
  })

  // 46 P1-16: fails on the skeleton, which renders no "Open agent" per row.
  it('flips of SettingsContext, SearchPanelContext, and BookmarksContext commit zero block renders', async () => {
    installHandlers()
    commits.clear()
    canary.renders = 0
    const items = blocks()
    const { rerenderRows } = renderList(items)
    await waitFor(() => expect(canary.controls?.bookmarks.isLoaded).toBe(true))
    await settle()

    // The rows show their content: the test is not about an empty block.
    expect(screen.getAllByText('Open agent')).toHaveLength(N)

    const before = { commits: totalCommits() }
    const c = () => canary.controls!
    const flips: [string, () => unknown][] = [
      ['showCodeMode', () => c().settings.setShowCodeMode(!c().settings.showCodeMode)],
      ['expandAllTools', () => c().settings.setExpandAllTools(!c().settings.expandAllTools)],
      ['search panel', () => c().search.toggle()],
      ['context size', () => c().search.setContextSize(c().search.contextSize === 'full' ? 'snippet' : 'full')],
      ['bookmarks', () => c().bookmarks.reload()],
    ]
    // Each flip must reach the context subscribers (the canary) before the next one.
    for (const [name, flip] of flips) {
      const seen = canary.renders
      await act(async () => {
        await flip()
      })
      await waitFor(() => expect(canary.renders, name).toBeGreaterThan(seen))
    }
    await settle()
    // ...and no block.
    expect(totalCommits() - before.commits).toBe(0)

    // A prop change that changes the shown content re-renders that block.
    const changed = [...items]
    changed[7] = agentBlock({
      id: 'toolu_0007',
      ref: { description: 'Agent task 7', agent_id: 'a0000000000000007', invocation: invocation({ outcome: 'failed' }) },
    })
    const row7Before = commits.get('row-7') ?? 0
    rerenderRows(changed)
    await settle()
    expect(commits.get('row-7') ?? 0).toBeGreaterThan(row7Before)
    expect(within(screen.getByTestId('row-7')).getByText(/failed/)).toBeInTheDocument()
  })
})
