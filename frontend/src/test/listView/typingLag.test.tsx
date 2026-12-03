/**
 * 46 P1-15: typing in the sidebar search re-renders neither RootLayout nor
 * its Outlet subtree (AGENTS.md "Performance Work"; the 2026-05-22
 * typing-lag postmortem; plan §9 H6: the search moves into a provider that
 * wraps `children`).
 *
 * Probes:
 *   - SearchPanel is mocked with a render counter. RootLayout renders it
 *     with no props, so it renders again exactly when RootLayout does.
 *   - The Outlet's page counts its renders. It reads the route, so a `q=`
 *     written to the URL per keystroke re-renders it.
 *
 * Passes on main today (the search is local state in Sidebar.tsx); it
 * guards the lift of the search out of Sidebar.
 */
import { useLocation } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { appRows, renderShell, serveRows, sidebarIds } from './listViewHarness'

const renders = vi.hoisted(() => ({ layout: 0, page: 0 }))

vi.mock('@/components/search/SearchPanel', () => ({
  SearchPanel: () => {
    renders.layout += 1
    return null
  },
}))

const countRender = (key: keyof typeof renders) => {
  renders[key] += 1
}

// The Outlet's page. Like a real page it reads the route, so a URL write
// re-renders it.
function OutletPage() {
  countRender('page')
  return <div data-testid="outlet-page">{useLocation().search}</div>
}

describe('typing in the sidebar search (46 P1-15, typing-lag invariant)', () => {
  it('re-renders neither RootLayout nor the Outlet page, and still filters the list', async () => {
    const rows = appRows()
    serveRows(rows, {})
    renderShell('/conversations', <OutletPage />)
    await waitFor(() => expect(sidebarIds(rows)).toEqual(rows.map((c) => c.uuid)))
    const before = { ...renders }
    expect(before.layout).toBeGreaterThan(0)
    expect(before.page).toBeGreaterThan(0)

    await userEvent.setup().type(screen.getByTestId('sidebar-title-search'), 'zebra')
    await waitFor(() => expect(sidebarIds(rows)).toEqual(['a2']))

    expect(renders).toEqual(before)
  })
})
