/**
 * 46 P1-21: the list scope's session rows, with ListActivityView alone.
 *
 *   - G9 N (rows): 120 session rows do not re-render when SettingsContext,
 *     SearchPanelContext, or BookmarksContext flips (AGENTS.md "Performance
 *     Work", invariant 1). Each flip is checked on its own: a canary that
 *     reads all three contexts must see it first. A prop change that changes
 *     a row's text does re-render.
 *   - P5 (jsdom part): 3,100 sessions render one page of at most 50 rows,
 *     with totals over all 3,100; the time is printed for benchmark.md.
 *
 * Assumed names: ./harness.tsx. Synthetic data only. The `it.fails` tests
 * fail today because ListActivityView is the P1-14 skeleton (no rows).
 */
import { Profiler, useEffect, type ProfilerOnRenderCallback, type ReactNode } from 'react'
import { beforeEach, describe, expect, it } from 'vitest'
import { act, render, waitFor } from '@testing-library/react'
import { useSettings } from '@/contexts/SettingsContext'
import { useSearchPanel } from '@/contexts/SearchPanelContext'
import { useBookmarks } from '@/contexts/BookmarkContext'
import { ListActivityView, type ListActivityViewProps } from '@/components/subagents/ListActivityView'
import { Providers } from '../subagentsTab/harness'
import { WAIT, appClient, conv, listIds, listRow, serveListScope, sessionsTotal, settle, totalsText } from './harness'

const T = { timeout: WAIT }
const N = 120

const rowsOf = (n: number) =>
  Array.from({ length: n }, (_, i) =>
    conv(`s${String(i).padStart(4, '0')}`, { updated_at: new Date(Date.UTC(2026, 10, 30) - i * 60_000).toISOString(), subagent_count: i % 4 }),
  )

let commits = 0
const onRender: ProfilerOnRenderCallback = (_id, phase) => {
  if (phase !== 'mount') commits += 1
}

type Controls = {
  settings: ReturnType<typeof useSettings>
  search: ReturnType<typeof useSearchPanel>
  bookmarks: ReturnType<typeof useBookmarks>
}
const canary = { renders: 0, controls: null as Controls | null }

/** Subscribes to all three contexts: proves that each flip happened. */
function Canary() {
  const controls = { settings: useSettings(), search: useSearchPanel(), bookmarks: useBookmarks() }
  useEffect(() => {
    canary.renders += 1
    canary.controls = controls
  })
  return null
}

/** Breaks invariant 1 on purpose: proves the counter sees a subscriber. */
function SettingsReader() {
  const { showCodeMode } = useSettings()
  return <span hidden>{String(showCodeMode)}</span>
}

const onOpenSession = () => {}

/** ListActivityView in a Profiler, with stable props; `extra` goes inside the Profiler. */
function renderView(conversations: ListActivityViewProps['conversations'], extra?: ReactNode) {
  const qc = appClient()
  const ui = (convs: ListActivityViewProps['conversations']) => (
    <Providers qc={qc} url="/activity?tab=subagents&scope=list">
      <Canary />
      <Profiler id="list-scope" onRender={onRender}>
        <ListActivityView conversations={convs} center={null} onOpenSession={onOpenSession} />
        {extra}
      </Profiler>
    </Providers>
  )
  // The subagents tab is the test id that listIds() reads inside.
  const wrap = (convs: ListActivityViewProps['conversations']) => <div data-testid="subagents-tab">{ui(convs)}</div>
  const result = render(wrap(conversations))
  return { ...result, rerenderView: (next: ListActivityViewProps['conversations']) => result.rerender(wrap(next)) }
}

const c = () => canary.controls!

beforeEach(() => {
  commits = 0
  canary.renders = 0
  canary.controls = null
})

describe('G9 (rows): the list scope rows do not follow the churning contexts (46 P1-21)', { timeout: 30_000 }, () => {
  it('the counter sees a subtree that reads a churning context (control)', async () => {
    const rows = rowsOf(N)
    serveListScope(rows)
    renderView(rows, <SettingsReader />)
    await waitFor(() => expect(c()?.bookmarks.isLoaded).toBe(true), T)
    await settle()
    const before = commits
    const seen = canary.renders
    await act(async () => c().settings.setShowCodeMode(!c().settings.showCodeMode))
    await waitFor(() => expect(canary.renders).toBeGreaterThan(seen), T)
    await settle()
    expect(commits - before).toBeGreaterThan(0)
  })

  it('each flip of SettingsContext, SearchPanelContext, and BookmarksContext commits no row render; a prop change does', async () => {
    const rows = rowsOf(N)
    serveListScope(rows)
    const { rerenderView } = renderView(rows)
    await waitFor(() => expect(c()?.bookmarks.isLoaded).toBe(true), T)
    // The rows show their content: the test is not about an empty list.
    await waitFor(() => expect(listIds().length).toBeGreaterThanOrEqual(50), T)
    await settle()

    const flips: [string, () => unknown][] = [
      ['showCodeMode', () => c().settings.setShowCodeMode(!c().settings.showCodeMode)],
      ['expandAllTools', () => c().settings.setExpandAllTools(!c().settings.expandAllTools)],
      ['search panel', () => c().search.toggle()],
      ['context size', () => c().search.setContextSize(c().search.contextSize === 'full' ? 'snippet' : 'full')],
      ['bookmarks', () => c().bookmarks.reload()],
    ]
    for (const [name, flip] of flips) {
      const seen = canary.renders
      const before = commits
      await act(async () => {
        await flip()
      })
      // The flip reached the context subscribers before the count is read.
      await waitFor(() => expect(canary.renders, name).toBeGreaterThan(seen), T)
      await settle()
      expect(commits - before, name).toBe(0)
    }

    // A prop change that changes a shown row re-renders it.
    const first = listIds()[0]
    const changed = rows.map((r) => (r.uuid === first ? { ...r, name: 'Renamed session' } : r))
    const before = commits
    rerenderView(changed)
    await waitFor(() => expect(listRow(first)?.textContent).toContain('Renamed session'), T)
    expect(commits - before).toBeGreaterThan(0)
  })
})

describe('P5 (jsdom): 3,100 sessions (46 P1-21)', { timeout: 30_000 }, () => {
  it('one page of at most 50 rows, totals over all 3,100; prints the first-render time', async () => {
    const rows = rowsOf(3100)
    serveListScope(rows)
    const t0 = performance.now()
    renderView(rows)
    await waitFor(() => expect(listIds().length).toBeGreaterThan(0), { timeout: 15_000 })
    const ms = performance.now() - t0
    console.log(`P5 jsdom: first render of the 3,100-session list scope: ${ms.toFixed(1)} ms`)
    expect(listIds().length).toBeLessThanOrEqual(50)
    expect(totalsText()).toMatch(sessionsTotal(3100))
  })
})
