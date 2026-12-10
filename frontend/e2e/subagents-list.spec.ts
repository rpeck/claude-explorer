import { listMenu, pickProject, pickTime, sidebar } from './sidebar-list-filters.helpers'
import { test, expect, aid, expectPath, goto, graphNode, installLocalPrefsMock, openTab, params, sid, view, type Page } from './subagents-real.helpers'

/**
 * Issue #46 H4, H11, and AT2 on the real backend: the badge of a list row, and
 * the Subagents tab's list scope (UX.md §19, §23). The sessions with two
 * folders named "parser" are 304 (one hour old at CLOCK) and 305 (23.5 hours).
 */

const NEW = sid(304)
const OLD = sid(305)
const CLOCK = new Date('2026-12-01T12:00:00.000Z')
const NEW_PATH = '/home/fixture/e2e/parser'

const search = (page: Page) => page.getByTestId('sidebar-title-search')
const badge = (page: Page) => sidebar(page).getByTestId('list-row-subagent-badge')
const sessions = (page: Page) => page.getByTestId('list-activity-session')
const uuids = (page: Page) => sessions(page).evaluateAll((els) => els.map((e) => e.getAttribute('data-uuid')))
const totals = (page: Page) => page.getByTestId('list-activity-totals')
const footer = (page: Page) => page.getByTestId('sidebar-activity-link')

/** The query of the URL, without the order. */
const all = (page: Page) => Object.fromEntries(params(page))

/** The sidebar footer's link opens the Messages tab; the tab button goes on to Subagents. */
async function openFromFooter(page: Page) {
  await footer(page).click()
  await expectPath(page, '/activity')
  await page.getByRole('tab', { name: 'Subagents' }).click()
  await expect(page.getByTestId('list-activity-view')).toBeVisible()
}

// ---------------------------------------------------------------------------
// H4: the badge
// ---------------------------------------------------------------------------

test.describe('H4: the badge of a list row', () => {
  test('shows the count, opens the session in the Subagents tab, and keeps the list parameters', async ({ page, backend }) => {
    await goto(page, `/conversations?path=${encodeURIComponent('/home/fixture/subagents')}&q=x&title=*e2eblocks*&filterMode=glob`)
    await expect(badge(page)).toHaveCount(1)
    await expect(badge(page)).toHaveText('2')
    await expect(badge(page)).toHaveAccessibleName('Show 2 subagents in Activity')
    // The agents are no rows of the list.
    await expect(sidebar(page).getByText('Audit the parser (e2eblocks).')).toHaveCount(1)
    await expect(sidebar(page).getByText('Count the tokens')).toHaveCount(0)
    expect(backend.graphs()).toEqual([])
    await badge(page).click()
    await expectPath(page, '/activity')
    expect(all(page)).toEqual({
      tab: 'subagents', center: sid(300), path: '/home/fixture/subagents', q: 'x', title: '*e2eblocks*', filterMode: 'glob',
    })
    await expect(graphNode(page, aid(300, 1))).toBeVisible()
  })

  test('from the list scope it opens the session scope: scope=list goes', async ({ page }) => {
    await openTab(page, `&center=${sid(3)}&scope=list&title=*e2eblocks*&filterMode=glob`)
    await badge(page).click()
    await expect.poll(() => all(page)).toEqual({ tab: 'subagents', center: sid(300), title: '*e2eblocks*', filterMode: 'glob' })
    await expect(graphNode(page, aid(300, 1))).toBeVisible()
  })

  // Product bug: the facts of a row do not shrink or wrap, so the row of a session with a state chip is
  // wider than the sidebar (320 px), and the list cuts the badge off.
  test.fail('the whole badge shows inside the list', async ({ page }) => {
    await goto(page, '/conversations?title=*e2eblocks*&filterMode=glob')
    await expect(badge(page)).toHaveCount(1)
    const { right, edge } = await badge(page).evaluate((el) => ({
      right: el.getBoundingClientRect().right,
      edge: el.closest('aside')?.getBoundingClientRect().right ?? 0,
    }))
    expect(right).toBeLessThanOrEqual(edge)
  })
})

// ---------------------------------------------------------------------------
// H11: the list scope
// ---------------------------------------------------------------------------

test.describe('H11: the list scope', () => {
  test('it has the rows, the order, and the folders of the Conversation List', async ({ page, backend }) => {
    await installLocalPrefsMock(page, { listRecentOnly: true, listRecentHours: 24, groupByProject: true })
    await page.clock.install({ time: CLOCK })
    await goto(page, '/conversations')
    await expect(sidebar(page).getByText('e2elistrecent')).toBeVisible()
    await openFromFooter(page)
    await expect.poll(() => uuids(page)).toEqual([NEW, OLD])
    await expect(totals(page)).toHaveText('2 sessions · 2 with subagent transcripts · 2 subagents · 0 internal runs')
    await expect(page.getByTestId('list-activity-folder')).toHaveText(['e2e/parser', 'old/parser'])
    await expect(page.getByRole('button', { name: 'This session' })).toBeDisabled()

    // The other order of the list is the other order of the scope.
    await sidebar(page).getByRole('button', { name: '↓' }).click()
    await expect.poll(() => uuids(page)).toEqual([OLD, NEW])
    expect(backend.graphs()).toEqual([])

    // "1 day" goes on with the clock: after an hour, the older session leaves both, with no reload.
    await page.clock.fastForward('01:00:00')
    await expect(sidebar(page).getByText('e2elistyesterday')).toHaveCount(0)
    await expect.poll(() => uuids(page)).toEqual([NEW])
  })

  test('the time window of the sidebar applies to it, and "Show older sessions" opens the window', async ({ page }) => {
    await page.clock.install({ time: new Date('2027-12-01T12:00:00.000Z') })
    await openTab(page, '')
    await expect(sessions(page)).toHaveCount(50)
    await pickTime(page, '1 day')
    await expect(sessions(page)).toHaveCount(0)
    await page.getByTestId('activity-panel').getByRole('button', { name: 'Show older sessions' }).click()
    await expect(sessions(page)).toHaveCount(50)
    await expect(page.getByTestId('list-activity-pages')).toContainText(/Sessions 1–50 of \d+/)
    await page.getByTestId('list-activity-pages').getByRole('button', { name: 'Later' }).click()
    await expect(sessions(page)).not.toHaveCount(50)
  })

  test('a pick in the project picker sets path= in path mode, and the scope follows', async ({ page }) => {
    await goto(page, '/conversations')
    await pickProject(page, 'e2e/parser')
    await openFromFooter(page)
    expect(all(page)).toEqual({ tab: 'subagents', path: NEW_PATH })
    await expect.poll(() => uuids(page)).toEqual([NEW])
  })

  test('a pick in the project picker sets project= in name mode, and both folders show', async ({ page }) => {
    await installLocalPrefsMock(page, { listProjectKey: 'name' })
    await goto(page, '/conversations')
    await pickProject(page, 'parser')
    await openFromFooter(page)
    expect(all(page)).toEqual({ tab: 'subagents', project: 'parser' })
    await expect.poll(() => uuids(page)).toEqual([NEW, OLD])
  })

  for (const [mode, item] of [['path', 'list-filter-project'], ['name', 'list-filter-path']] as const) {
    test(`the "List" menu of a conversation narrows it to one folder, in ${mode} mode`, async ({ page }) => {
      await installLocalPrefsMock(page, { listProjectKey: mode })
      await goto(page, `/conversations/${OLD}`)
      await listMenu(page, item)
      await openFromFooter(page)
      expect(all(page)).toEqual({ tab: 'subagents', path: '/home/fixture/old/parser' })
      await expect.poll(() => uuids(page)).toEqual([OLD])
    })
  }

  for (const [url, want, shown] of [
    ['/projects/parser', { project: 'parser' }, [NEW, OLD]],
    ['/projects/parser?project=live', { project: 'live' }, [sid(100)]],
    [`/projects/parser?path=${NEW_PATH}`, { path: NEW_PATH }, [NEW]],
    [`/projects/parser?project=live&path=${NEW_PATH}`, { project: 'live', path: NEW_PATH }, [NEW]],
  ] as const) {
    test(`from ${url}`, async ({ page }) => {
      await goto(page, url)
      await openFromFooter(page)
      expect(all(page)).toEqual({ tab: 'subagents', ...want })
      await expect.poll(() => uuids(page)).toEqual(shown)
    })
  }

  test('AT2: a typed search, which is not in the URL, also narrows the scope', async ({ page }) => {
    await goto(page, '/conversations')
    await search(page).fill('e2elist')
    await openFromFooter(page)
    expect(all(page)).toEqual({ tab: 'subagents' })
    await expect.poll(() => uuids(page)).toEqual([NEW, OLD])
    await search(page).fill('e2elistrecent')
    await expect.poll(() => uuids(page)).toEqual([NEW])
  })

  test('an open conversation that a filter hides is no row; its session scope still works', async ({ page }) => {
    await openTab(page, `&center=${sid(300)}&scope=list&path=${encodeURIComponent(NEW_PATH)}`)
    await expect.poll(() => uuids(page)).toEqual([NEW])
    await expect(page.getByTestId('list-activity-center-hidden')).toHaveText('This session is hidden by the Conversation List filters')
    await page.getByRole('button', { name: 'This session' }).click()
    await expect.poll(() => all(page)).toEqual({ tab: 'subagents', center: sid(300), path: NEW_PATH })
    await expect(graphNode(page, aid(300, 1))).toBeVisible()
  })

  test('"Show all projects" clears the project only; the title filter goes on', async ({ page }) => {
    await openTab(page, `&title=*e2elistrecent*&filterMode=glob&path=${encodeURIComponent('/home/fixture/old/parser')}`)
    await expect(sessions(page)).toHaveCount(0)
    await page.getByTestId('activity-panel').getByRole('button', { name: 'Show all projects' }).click()
    await expect.poll(() => all(page)).toEqual({ tab: 'subagents', title: '*e2elistrecent*', filterMode: 'glob' })
    await expect.poll(() => uuids(page)).toEqual([NEW])
  })

  test('expand a session, focus an agent, and come back', async ({ page, backend }) => {
    await installLocalPrefsMock(page, { 'activity:subagentsView': 'tree', 'activity:listView': 'tree' })
    await openTab(page, '&title=*e2elist*&filterMode=glob')
    await expect(sessions(page)).toHaveCount(2)
    expect(backend.graphs()).toEqual([])
    const row = page.locator(`[data-testid="list-activity-session"][data-uuid="${NEW}"]`)
    await row.click()
    const agent = page.getByTestId('list-activity-expanded').locator(`[data-node-id="${aid(304, 1)}"]`)
    await expect(agent).toContainText('Look around')
    expect(backend.graphs()).toEqual([`/api/conversations/${NEW}/subagents`])

    await agent.click()
    await agent.getByRole('button', { name: 'Focus' }).click()
    await expect.poll(() => all(page)).toEqual({ tab: 'subagents', center: NEW, focus: aid(304, 1), title: '*e2elist*', filterMode: 'glob' })
    await expect(page.getByTestId('agent-tree-breadcrumb')).toBeVisible()
    await page.goBack()
    await expect.poll(() => all(page)).toEqual({ tab: 'subagents', title: '*e2elist*', filterMode: 'glob' })
    await expect(sessions(page)).toHaveCount(2)
    await page.goForward()
    await expect(page.getByTestId('agent-tree-breadcrumb')).toBeVisible()
    await page.reload()
    await expect(page.getByTestId('agent-tree-breadcrumb')).toBeVisible()

    // "This list" drops the focus and keeps the center.
    await page.getByRole('button', { name: 'This list' }).click()
    await expect.poll(() => all(page)).toEqual({ tab: 'subagents', center: NEW, scope: 'list', title: '*e2elist*', filterMode: 'glob' })
    await row.click()
    await agent.getByRole('button', { name: 'Agent' }).click()
    await expectPath(page, `/conversations/${NEW}/agents/${aid(304, 1)}`)
  })

  // Product bug: on this page focusArea is still "list", so the global Enter (useKeyboardShortcuts) opens the
  // Conversation List's selected conversation, whatever control has the keyboard focus.
  test.fail('Enter on a session row expands it', async ({ page }) => {
    await openTab(page, '&title=*e2elist*&filterMode=glob')
    await page.locator(`[data-testid="list-activity-session"][data-uuid="${OLD}"]`).press('Enter')
    await expect(page.getByTestId('list-activity-expanded')).toHaveAttribute('data-uuid', OLD)
  })

  test('scope=list wins over focus in the URL', async ({ page, backend }) => {
    await openTab(page, `&center=${NEW}&scope=list&focus=${aid(304, 1)}&title=*e2elist*&filterMode=glob`)
    await expect(sessions(page)).toHaveCount(2)
    await expect(page.getByTestId('agent-tree-breadcrumb')).toHaveCount(0)
    await expect(view(page, 'Tree')).toBeVisible()
    expect(backend.graphs()).toEqual([])
  })
})
