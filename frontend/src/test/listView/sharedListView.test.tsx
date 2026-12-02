/**
 * 46 P1-15: one shared list view (G12 integration part, U-c, §9 H6).
 *
 *   - The Conversation List shows exactly visibleConversations' rows (G12).
 *   - The sidebar list and a second consumer (a stand-in for the Subagents
 *     tab, in RootLayout's Outlet) read one useConversationListView() and
 *     get the same rows for the same state: URL filters, preferences, the
 *     named filter, and a typed search that is not in the URL.
 *   - The open conversation gets no exception; the pin removes no row.
 *
 * Names come from ./listViewApi.ts. Synthetic data only.
 */
import { describe, expect, it } from 'vitest'
import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { loadHook, visibleIds } from './listViewApi'
import { appRows, dimmedIds, HIDE_NOTES, renderShell, serveRows, sidebarIds } from './listViewHarness'

// The named filter, already migrated, so the provider writes nothing.
const FILTER_PREFS = { filters: { ...HIDE_NOTES, _migratedV1: true, _migratedV2: true, migrationBannerDismissed: true } }
const PREFS = { listRecentOnly: true, listRecentHours: 24, sourceFilter: 'CLAUDE_CODE', ...FILTER_PREFS }
// The same state as visibleConversations' input.
const FILTERS = { project: 'alpha', recentHours: 24, source: 'CLAUDE_CODE' as const, filtersState: HIDE_NOTES }

function Empty() {
  return <div data-testid="outlet-page" />
}

/** The second consumer: it lists the rows of the shared view. */
async function consumerPage() {
  const useView = await loadHook()
  return function Consumer() {
    const { conversations } = useView()
    return (
      <ul data-testid="consumer">
        {(conversations ?? []).map((c) => (
          <li key={c.uuid}>{c.uuid}</li>
        ))}
      </ul>
    )
  }
}

const consumerIds = () => Array.from(screen.getByTestId('consumer').querySelectorAll('li'), (li) => li.textContent)

describe('G12: the Conversation List shows exactly the filtered rows (46 P1-15)', () => {
  it('project, "Last:", source, and the named filter: explicit ids', async () => {
    const rows = appRows()
    serveRows(rows, PREFS)
    renderShell('/conversations?project=alpha', <Empty />)
    // a3 is too old, b1 is another project, d1 another source, n1 the named filter hides.
    await waitFor(() => expect(sidebarIds(rows)).toEqual(['a1', 'a2']))
  })

  it('the open conversation gets no exception: a filtered-out open session is not listed', async () => {
    const rows = appRows()
    serveRows(rows, PREFS)
    renderShell('/conversations/b1?project=alpha', <Empty />)
    await waitFor(() => expect(sidebarIds(rows)).toEqual(['a1', 'a2']))
  })

  it('the pin dims rows and removes none', async () => {
    const rows = appRows()
    serveRows(rows, PREFS)
    renderShell('/conversations?project=alpha&pin=conv:a1', <Empty />)
    await waitFor(() => expect(sidebarIds(rows)).toEqual(['a1', 'a2']))
    expect(dimmedIds(rows)).toEqual(['a2'])
  })

  // 46 P1-15: visibleConversations does not exist yet.
  it.fails('the list equals visibleConversations for the same rows, filters, and clock', async () => {
    const rows = appRows()
    serveRows(rows, PREFS)
    renderShell('/conversations?project=alpha', <Empty />)
    await waitFor(() => expect(sidebarIds(rows)).toHaveLength(2))
    expect(sidebarIds(rows)).toEqual(visibleIds(rows, FILTERS, Date.now()))
  })
})

describe('one useConversationListView for the sidebar and a second consumer (46 P1-15)', () => {
  // 46 P1-15: hooks/useConversationListView.ts does not exist yet.
  it.fails('both show the same rows for the same filters', async () => {
    const rows = appRows()
    serveRows(rows, PREFS)
    const Consumer = await consumerPage()
    renderShell('/conversations?project=alpha', <Consumer />)
    await waitFor(() => expect(sidebarIds(rows)).toEqual(['a1', 'a2']))
    await waitFor(() => expect(consumerIds()).toEqual(['a1', 'a2']))
  })

  // 46 P1-15
  it.fails('a typed search that is not in the URL reaches the second consumer', async () => {
    const rows = appRows()
    serveRows(rows, {})
    const Consumer = await consumerPage()
    renderShell('/conversations', <Consumer />)
    await waitFor(() => expect(consumerIds()).toEqual(rows.map((c) => c.uuid)))
    await userEvent.setup().type(screen.getByTestId('sidebar-title-search'), 'zebra')
    await waitFor(() => expect(sidebarIds(rows)).toEqual(['a2']))
    await waitFor(() => expect(consumerIds()).toEqual(['a2']))
  })

  // 46 P1-15
  it.fails('the open conversation gets no exception in the second consumer either', async () => {
    const rows = appRows()
    serveRows(rows, PREFS)
    const Consumer = await consumerPage()
    renderShell('/conversations/b1?project=alpha', <Consumer />)
    await waitFor(() => expect(consumerIds()).toEqual(['a1', 'a2']))
    expect(sidebarIds(rows)).toEqual(['a1', 'a2'])
  })

  // 46 P1-15
  it.fails('the pin removes no row from the second consumer', async () => {
    const rows = appRows()
    serveRows(rows, PREFS)
    const Consumer = await consumerPage()
    renderShell('/conversations?project=alpha&pin=conv:a1', <Consumer />)
    await waitFor(() => expect(consumerIds()).toEqual(['a1', 'a2']))
    expect(sidebarIds(rows)).toEqual(['a1', 'a2'])
  })
})
