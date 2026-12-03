/**
 * 46 P1-20: the Conversation List row is list-rendered, so it must not
 * re-render when a churning context flips (AGENTS.md "Performance Work",
 * invariant 1). The rows render in the app shell (RootLayout, Sidebar).
 *
 * Probe: the row's compact SessionStateChip is mocked with a render counter;
 * it is a plain child of the row, so it renders exactly when a row does.
 * Each flip is checked on its own: the canary (a subscriber of all three
 * contexts) must see the flip before the row count is read.
 */
import { useEffect } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { act, waitFor } from '@testing-library/react'
import { useSettings } from '@/contexts/SettingsContext'
import { useSearchPanel } from '@/contexts/SearchPanelContext'
import { useBookmarks } from '@/contexts/BookmarkContext'
import { useKeyboardNavigation } from '@/contexts/KeyboardNavigationContext'
import { LocationProbe, badgeRows, renderBadgeShell, rowOf, serveBadgeRows } from './listBadgeHarness'

const probe = vi.hoisted(() => ({ rowRenders: 0 }))

vi.mock('@/components/messages/SessionStateChip', () => ({
  SessionStateChip: ({ compact }: { compact?: boolean }) => {
    if (compact) probe.rowRenders += 1
    return compact ? <span data-testid="row-probe" /> : null
  },
}))

type Controls = {
  settings: ReturnType<typeof useSettings>
  search: ReturnType<typeof useSearchPanel>
  bookmarks: ReturnType<typeof useBookmarks>
  nav: ReturnType<typeof useKeyboardNavigation>
}
const canary = { renders: 0, controls: null as Controls | null }

function Canary() {
  const controls = {
    settings: useSettings(),
    search: useSearchPanel(),
    bookmarks: useBookmarks(),
    nav: useKeyboardNavigation(),
  }
  // No deps: runs after every commit in which the canary rendered.
  useEffect(() => {
    canary.renders += 1
    canary.controls = controls
  })
  return null
}

const c = () => canary.controls!

async function settle() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 50))
  })
}

async function mountList() {
  const rows = badgeRows()
  serveBadgeRows(rows)
  canary.renders = 0
  canary.controls = null
  renderBadgeShell(
    '/conversations',
    <LocationProbe>
      <Canary />
    </LocationProbe>,
  )
  await waitFor(() => expect(rowOf('legacy-list')).not.toBeNull())
  await waitFor(() => expect(c().bookmarks.isLoaded).toBe(true))
  await settle()
  expect(document.querySelectorAll('[data-testid="row-probe"]')).toHaveLength(rows.length)
}

/** Runs `flip`, waits until the canary saw it, and returns the row renders it caused. */
async function rowRendersOf(name: string, flip: () => unknown): Promise<number> {
  const seen = canary.renders
  const before = probe.rowRenders
  await act(async () => {
    await flip()
  })
  await waitFor(() => expect(canary.renders, name).toBeGreaterThan(seen))
  await settle()
  return probe.rowRenders - before
}

type Flip = [string, () => unknown]

// 46 P1-20: these fail on main. The Sidebar re-renders on each of them, and
// the rows are not memoized, so every row renders again.
const FLIPS_FAILING_NOW: Flip[] = [
  ['Settings: expandAllTools', () => c().settings.setExpandAllTools(!c().settings.expandAllTools)],
  ['Settings: showCodeMode', () => c().settings.setShowCodeMode(!c().settings.showCodeMode)],
  ['SearchPanel: toggle', () => c().search.toggle()],
  ['SearchPanel: context size', () => c().search.setContextSize(c().search.contextSize === 'full' ? 'snippet' : 'full')],
]
const FLIPS_PASSING_NOW: Flip[] = [['Bookmarks: reload', () => c().bookmarks.reload()]]

describe('46 P1-20: list rows and churning contexts', () => {
  it('the probe sees a row re-render (control: a keyboard selection change)', async () => {
    await mountList()
    const n = await rowRendersOf('selection', () => {
      c().nav.setFocusArea('list')
      c().nav.setSelectedIndex(c().nav.selectedIndex === 1 ? 2 : 1)
    })
    expect(n).toBeGreaterThan(0)
  })

  it.fails.each(FLIPS_FAILING_NOW)('a flip of %s re-renders no row', async (name, flip) => {
    await mountList()
    expect(await rowRendersOf(name, flip)).toBe(0)
  })

  it.each(FLIPS_PASSING_NOW)('a flip of %s re-renders no row', async (name, flip) => {
    await mountList()
    expect(await rowRendersOf(name, flip)).toBe(0)
  })
})
