/**
 * 46 P1-21: the Activity page's list scope, in the app shell.
 *
 *   - G13 A: the list scope shows exactly the Conversation List's sessions
 *     (project, "Last:", the named filter, a typed search that is not in the
 *     URL), with no exception for the open conversation; totals over every
 *     filtered session; pages of 50 roots; one expanded session; no request
 *     on open; one request per uncached expansion; Desktop rows; the Tree
 *     and the Graph; a late answer does not bring back a filtered session.
 *   - AT5: the scope switch ("This session" disabled without a center;
 *     switching clears `focus`), and M4 (scope only on tab=subagents).
 *
 * Assumed names: ./harness.tsx. Synthetic data only.
 *
 * Every `it.fails` fails today because ListActivityView is the P1-14
 * skeleton (it renders nothing), SubagentsTab mounts no list scope, and
 * ActivityControls has no scope switch (checked one by one).
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { graphOf } from '../subagentsTab/harness'
import {
  AGENT_A,
  HIDDEN_CENTER,
  HIDE_NOTES,
  NEXT_PAGE,
  SESSION,
  SESSION_TIP,
  THIS_LIST,
  THIS_SESSION,
  UNAVAILABLE,
  UNKNOWN_COUNT,
  WAIT,
  agentsTotal,
  allZero,
  appRows,
  ccGraph,
  conv,
  currentSearch,
  expandToggle,
  findControl,
  graphFor,
  isDisabled,
  isExpanded,
  isOn,
  listIds,
  listRow,
  listUrl,
  queryControl,
  renderListShell,
  serveListScope,
  settle,
  sessionsTotal,
  sidebarIds,
  tab,
  tooltipOf,
  totalsText,
  views,
} from './harness'

const T = { timeout: WAIT }
// The named filter, already migrated, so the provider writes nothing.
const FILTER_PREFS = { filters: { ...HIDE_NOTES, _migratedV1: true, _migratedV2: true, migrationBannerDismissed: true } }
const PREFS = { listRecentOnly: true, listRecentHours: 24, sourceFilter: 'CLAUDE_CODE', ...FILTER_PREFS }

const now = () => Date.now()
const recent = (i: number) => new Date(now() - (i + 1) * 60_000).toISOString()

/** `n` Claude Code sessions, newest first; count = i % 4 (sum 180 for 120). */
function many(n: number) {
  return Array.from({ length: n }, (_, i) =>
    conv(`s${String(i).padStart(4, '0')}`, { updated_at: recent(i), subagent_count: i % 4, internal_run_count: 0 }),
  )
}

async function expand(uuid: string) {
  await waitFor(() => expect(expandToggle(uuid), uuid).not.toBeNull(), T)
  fireEvent.click(expandToggle(uuid)!)
  await waitFor(() => expect(isExpanded(uuid)).toBe(true), T)
}

beforeEach(() => {
  window.localStorage?.clear()
})

describe('G13: the list scope shows the Conversation List sessions (46 P1-21)', { timeout: 30_000 }, () => {
  it('project, "Last:", source, and the named filter: the same ids as the sidebar', async () => {
    const rows = appRows()
    serveListScope(rows, PREFS)
    renderListShell(listUrl('&project=alpha'))
    await waitFor(() => expect(sidebarIds(rows)).toEqual(['a1', 'a2']), T)
    await waitFor(() => expect(listIds()).toEqual(['a1', 'a2']), T)
  })

  it('no center and no scope also gives the list scope', async () => {
    const rows = appRows()
    serveListScope(rows, PREFS)
    renderListShell('/activity?tab=subagents&project=alpha')
    await waitFor(() => expect(listIds()).toEqual(['a1', 'a2']), T)
    expect(tab()?.getAttribute('data-scope')).toBe('list')
  })

  it('a typed search that is not in the URL filters the list scope', async () => {
    const rows = appRows()
    serveListScope(rows)
    renderListShell(listUrl())
    await waitFor(() => expect(listIds()).toHaveLength(rows.length), T)
    expect(listIds()).toEqual(sidebarIds(rows))
    await userEvent.setup().type(screen.getByTestId('sidebar-title-search'), 'zebra')
    await waitFor(() => expect(sidebarIds(rows)).toEqual(['a2']), T)
    await waitFor(() => expect(listIds()).toEqual(['a2']), T)
  })

  it('the open conversation gets no exception: a hidden center is not a row, and the text says why', async () => {
    const rows = appRows()
    serveListScope(rows, PREFS)
    renderListShell(listUrl('&center=b1&project=alpha'))
    await waitFor(() => expect(listIds()).toEqual(['a1', 'a2']), T)
    expect(screen.getByText(HIDDEN_CENTER)).toBeInTheDocument()
    expect(listRow('b1')).toBeNull()
  })

  it('a visible center is a row, and no hidden-center text shows', async () => {
    const rows = appRows()
    serveListScope(rows, PREFS)
    renderListShell(listUrl('&center=a1&project=alpha'))
    await waitFor(() => expect(listIds()).toEqual(['a1', 'a2']), T)
    expect(screen.queryByText(HIDDEN_CENTER)).toBeNull()
  })

  it('zero-count, internal-only, and unknown-count sessions all stay rows; unknown shows "—", never 0', async () => {
    const rows = [
      conv('z0', { updated_at: recent(0), subagent_count: 0, internal_run_count: 0 }),
      conv('i3', { updated_at: recent(1), subagent_count: 0, internal_run_count: 3 }),
      conv('un', { updated_at: recent(2) }),
      conv('k2', { updated_at: recent(3), subagent_count: 2, internal_run_count: 0 }),
    ]
    serveListScope(rows)
    renderListShell(listUrl())
    await waitFor(() => expect(new Set(listIds())).toEqual(new Set(['z0', 'i3', 'un', 'k2'])), T)
    expect(listRow('un')!.textContent).toContain(UNKNOWN_COUNT)
    expect(listRow('k2')!.textContent).toContain('2')
  })

  it('every count 0: the all-zero text names the session count, and the rows stay', async () => {
    const rows = [0, 1, 2].map((i) => conv(`z${i}`, { updated_at: recent(i), subagent_count: 0, internal_run_count: 0 }))
    serveListScope(rows)
    renderListShell(listUrl())
    await waitFor(() => expect(screen.getByText(allZero(3))).toBeInTheDocument(), T)
    expect(listIds()).toHaveLength(3)
  })
})

// 60 s: the paging test renders 120 sessions over three pages (about 7 s alone on a busy machine).
describe('G13: totals and pages (46 P1-21)', { timeout: 60_000 }, () => {
  it('totals cover every filtered session, not the page; a Desktop row counts 0', async () => {
    const rows = [...many(120), conv('desk', { updated_at: recent(200), source: 'CLAUDE_AI' })]
    serveListScope(rows)
    renderListShell(listUrl())
    await waitFor(() => expect(listIds().length).toBeGreaterThan(0), T)
    expect(totalsText()).toMatch(sessionsTotal(121))
    expect(totalsText()).toMatch(agentsTotal(180))
  })

  it('an unknown count makes the total "at least N", never a sum that treats it as 0', async () => {
    const rows = many(8)
    rows[5] = conv(rows[5].uuid, { updated_at: rows[5].updated_at }) // count 1 becomes unknown
    serveListScope(rows)
    renderListShell(listUrl())
    await waitFor(() => expect(listIds()).toHaveLength(8), T)
    // Known: 0+1+2+3+0+(?)+2+3 = 11.
    expect(totalsText()).toMatch(agentsTotal(11, true))
  })

  it('pages hold at most 50 session roots; "Next page" replaces them; the pages cover every session once', async () => {
    const rows = many(120)
    serveListScope(rows)
    renderListShell(listUrl())
    const seen: string[] = []
    for (const size of [50, 50, 20]) {
      await waitFor(() => expect(listIds()).toHaveLength(size), T)
      const page = listIds()
      expect(page.some((id) => seen.includes(id))).toBe(false)
      seen.push(...page)
      // Within the tab: a role query over the whole app shell took about 2 s per call (G7a).
      if (seen.length < rows.length) fireEvent.click(within(tab()!).getByRole('button', { name: NEXT_PAGE }))
    }
    expect(new Set(seen)).toEqual(new Set(rows.map((c) => c.uuid)))
    expect(totalsText()).toMatch(sessionsTotal(120))
  })

  it('no "Expand all" control', async () => {
    serveListScope(many(3))
    renderListShell(listUrl())
    await waitFor(() => expect(tab()).not.toBeNull(), T)
    await settle(100)
    expect(screen.queryByRole('button', { name: /expand all/i })).toBeNull()
  })
})

describe('G13: requests and the one expanded session (46 P1-21)', { timeout: 30_000 }, () => {
  it('opening makes no graph request; an expansion requests only its session; a fresh cached one none', async () => {
    const rows = many(6)
    const { served } = serveListScope(rows)
    renderListShell(listUrl())
    await waitFor(() => expect(listIds()).toHaveLength(6), T)
    await settle(100)
    expect(served.graph).toEqual([])

    await expand('s0001')
    await waitFor(() => expect(views().trees + views().graphs).toBe(1), T)
    expect(served.graph).toEqual(['s0001'])

    await expand('s0002')
    await waitFor(() => expect(served.graph).toEqual(['s0001', 's0002']), T)

    await expand('s0001')
    await waitFor(() => expect(views().trees + views().graphs).toBe(1), T)
    await settle(100)
    expect(served.graph).toEqual(['s0001', 's0002'])
  })

  it('one expanded session at a time: expanding another collapses the first', async () => {
    serveListScope(many(4))
    renderListShell(listUrl())
    await expand('s0000')
    await expand('s0003')
    expect(isExpanded('s0000')).toBe(false)
    await waitFor(() => expect(views().trees + views().graphs).toBe(1), T)
    expect(['s0000', 's0001', 's0002', 's0003'].filter(isExpanded)).toEqual(['s0003'])
  })

  it('a Desktop row: expanding shows "Activity is not available for this source" and sends no request', async () => {
    const rows = [conv('cc', { updated_at: recent(0), subagent_count: 1 }), conv('desk', { updated_at: recent(1), source: 'CLAUDE_AI' })]
    const { served } = serveListScope(rows)
    renderListShell(listUrl())
    await expand('desk')
    await waitFor(() => expect(screen.getByText(UNAVAILABLE)).toBeInTheDocument(), T)
    await settle(100)
    expect(served.graph).toEqual([])
  })

  it('the Tree and the Graph: 50 agents or fewer open in the Graph, more in the Tree; the view switch works', async () => {
    const rows = [conv('wide', { updated_at: recent(0), subagent_count: 60 }), conv('small', { updated_at: recent(1), subagent_count: 3 })]
    serveListScope(rows, {}, { wide: graphFor('wide', 60), small: graphFor('small', 3) })
    renderListShell(listUrl())
    await expand('wide')
    await waitFor(() => expect(views()).toEqual({ trees: 1, graphs: 0 }), T)
    await expand('small')
    await waitFor(() => expect(views()).toEqual({ trees: 0, graphs: 1 }), T)
    fireEvent.click(await findControl('Tree'))
    await waitFor(() => expect(views()).toEqual({ trees: 1, graphs: 0 }), T)
    fireEvent.click(await findControl('Graph'))
    await waitFor(() => expect(views()).toEqual({ trees: 0, graphs: 1 }), T)
  })

  it('a filter change that hides the expanded session removes its view', async () => {
    const rows = appRows()
    serveListScope(rows)
    renderListShell(listUrl())
    await expand('a1')
    await waitFor(() => expect(views().trees + views().graphs).toBe(1), T)
    await userEvent.setup().type(screen.getByTestId('sidebar-title-search'), 'zebra')
    await waitFor(() => expect(listIds()).toEqual(['a2']), T)
    expect(views()).toEqual({ trees: 0, graphs: 0 })
  })

  it('a late graph answer does not bring back a session that a filter hid', async () => {
    const rows = appRows()
    const { gate, served } = serveListScope(rows)
    const release = gate('a1')
    renderListShell(listUrl())
    await expand('a1')
    await waitFor(() => expect(served.graph).toEqual(['a1']), T)
    await userEvent.setup().type(screen.getByTestId('sidebar-title-search'), 'zebra')
    await waitFor(() => expect(listIds()).toEqual(['a2']), T)
    await act(async () => release())
    await settle(150)
    expect(listRow('a1')).toBeNull()
    expect(views()).toEqual({ trees: 0, graphs: 0 })
  })
})

describe('AT5 and M4: the scope switch (46 P1-21)', { timeout: 30_000 }, () => {
  const rows = () => [conv(SESSION, { updated_at: recent(0), subagent_count: 7 }), ...many(3)]

  it('without a center, "This session" is disabled with its tooltip, and "This list" is on', async () => {
    serveListScope(rows())
    renderListShell('/activity?tab=subagents')
    const session = await findControl(THIS_SESSION)
    expect(isDisabled(session)).toBe(true)
    expect(tooltipOf(session)).toBe(SESSION_TIP)
    expect(isOn(await findControl(THIS_LIST))).toBe(true)
  })

  it('from the session scope, "This list" sets scope=list, keeps the center, and clears focus', async () => {
    serveListScope(rows(), {}, { [SESSION]: ccGraph() })
    renderListShell(`/activity?tab=subagents&center=${SESSION}&focus=${AGENT_A}`)
    fireEvent.click(await findControl(THIS_LIST))
    await waitFor(() => expect(currentSearch().get('scope')).toBe('list'), T)
    expect(currentSearch().get('center')).toBe(SESSION)
    expect(currentSearch().get('focus')).toBeNull()
    await waitFor(() => expect(tab()?.getAttribute('data-scope')).toBe('list'), T)
  })

  it('from the list scope with a center, "This session" goes back to the center, with no scope and no focus', async () => {
    serveListScope(rows(), {}, { [SESSION]: ccGraph() })
    renderListShell(listUrl(`&center=${SESSION}`))
    const session = await findControl(THIS_SESSION)
    expect(isDisabled(session)).toBe(false)
    fireEvent.click(session)
    await waitFor(() => expect(currentSearch().get('scope')).toBeNull(), T)
    expect(currentSearch().get('center')).toBe(SESSION)
    expect(currentSearch().get('focus')).toBeNull()
    await waitFor(() => expect(tab()?.getAttribute('data-scope')).toBe('session'), T)
  })

  it('the session scope shows the switch with "This session" on', async () => {
    serveListScope(rows(), {}, { [SESSION]: graphOf([], [], [], { session_uuid: SESSION }) })
    renderListShell(`/activity?tab=subagents&center=${SESSION}`)
    expect(isOn(await findControl(THIS_SESSION))).toBe(true)
    expect(isOn(queryControl(THIS_LIST)!)).toBe(false)
  })

  it('M4: the Messages tab shows no scope switch and drops scope=list from the URL', async () => {
    serveListScope(rows())
    renderListShell(`/activity?tab=messages&center=${SESSION}&scope=list`)
    await waitFor(() => expect(currentSearch().get('scope')).toBeNull(), T)
    expect(currentSearch().get('center')).toBe(SESSION)
    expect(queryControl(THIS_LIST)).toBeNull()
    expect(queryControl(THIS_SESSION)).toBeNull()
  })
})
