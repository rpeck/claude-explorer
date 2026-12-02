import { test, expect, withNetRetry, E2E_DEFAULT_PREFS, type MockBackendFn } from './fixtures'
import type { Locator, Page, Route } from '@playwright/test'
import type { ConversationDetail } from '../src/lib/types'
import { CO, S1, W11, activeGraph, hopsGraph, titleOf, treeDetails, treeSummaries } from './peerTreeFixture'

/**
 * Issue #46 P1-14, Activity wiring (plan §3 P1-14, §4, §5 AT1 AT2 AT4, §9 M4,
 * §10; PLANS/contracts/46-phase1/activity-url.md and ui-words.md). Fixture
 * mode, on the synthetic orchestrator tree of peerTreeFixture.ts.
 *
 *   - AT1: a tab change pushes a history entry; Back, Forward, and reload
 *     restore the tab; an unknown `tab` gives Messages.
 *   - The Subagents tab is enabled (no "coming in #46").
 *   - M4: `scope` and `focus` apply only to `tab=subagents`; a change to
 *     another tab drops them, and `tab=code_mode` ignores and drops `focus`.
 *   - AT2: the toolbar button, the sidebar footer link, and the
 *     `PeerSessionsRow` link keep the list parameters, also a pin set with
 *     `history.replaceState` after the page loaded; `/projects/<slug>` gives
 *     `project=<slug>` only when the slug supplied the filter.
 *   - U-h (choice C): the toolbar button opens the last tab used, stored
 *     through the preferences API (Messages the first time); a URL `tab=`
 *     wins and updates the stored tab; on an agent route the button opens
 *     `tab=subagents&focus=<agentId>`.
 *   - AT4: the Messages tab's Graph keeps its fit (within GRAPH_MIN_SCALE and
 *     1), zoom limits, Fit, and drag-to-pan, whatever component draws it.
 *
 * The console gate of TESTING.md §5.15 runs for every test (fixtures.ts).
 * Tests marked `test.fail()` ("46 P1-14") fail on `main` and pass after P1-14.
 */

const AGENT = 'a47f122549f03fce6'
const LIST_KEYS = ['project', 'path', 'q', 'title', 'filterMode', 'pin'] as const
const PROJECT_PATH = '/home/fixture/orchestra'

type Prefs = { data: Record<string, unknown> }

async function setup(
  mockBackend: MockBackendFn,
  opts: { details?: Record<string, ConversationDetail>; prefs?: Prefs } = {},
) {
  await mockBackend({
    conversations: treeSummaries(),
    details: { ...treeDetails(), ...(opts.details ?? {}) },
    sharedPrefsState: opts.prefs,
    extraRoutes: async (p: Page) => {
      await p.route('**/api/peers/active**', (route: Route) =>
        route.fulfill({ contentType: 'application/json', body: JSON.stringify(activeGraph()) }),
      )
      await p.route('**/api/conversations/*/peers**', (route: Route) => {
        const url = new URL(route.request().url())
        const raw = url.searchParams.get('hops') ?? '2'
        const g = hopsGraph(url.pathname.split('/')[3], raw === 'all' ? 'all' : Number(raw), url.searchParams.get('subagents') === 'true')
        return route.fulfill({ contentType: 'application/json', body: JSON.stringify(g) })
      })
      // The agent transcript route (#96).
      await p.route('**/api/conversations/*/subagents/*', (route: Route) =>
        route.fulfill({
          contentType: 'application/json',
          body: JSON.stringify({ ...treeDetails()[S1], agent_id: AGENT, agent_description: 'Help the sub' }),
        }),
      )
      // The subagent graph route (P1-13), for a Subagents tab that asks for it: an empty graph.
      await p.route(
        (url) => /^\/api\/conversations\/[^/]+\/subagents$/.test(url.pathname),
        (route: Route) => {
          const uuid = new URL(route.request().url()).pathname.split('/')[3]
          return route.fulfill({
            contentType: 'application/json',
            body: JSON.stringify({ session_uuid: uuid, source: 'CLAUDE_CODE', agents: [], workflows: [], edges: [], diagnostics: [] }),
          })
        },
      )
    },
  })
}

const freshPrefs = (): Prefs => ({ data: { ...E2E_DEFAULT_PREFS } })

const params = (page: Page) => new URL(page.url()).searchParams
const panel = (page: Page) => page.getByTestId('activity-panel')
const tab = (page: Page, name: 'Messages' | 'Code Mode' | 'Subagents') =>
  panel(page).getByRole('tab', { name: name === 'Subagents' ? /^Subagents/ : name })

async function expectTab(page: Page, name: 'Messages' | 'Code Mode' | 'Subagents') {
  await expect(tab(page, name)).toHaveAttribute('aria-selected', 'true')
  if (name === 'Messages') await expect(page.getByTestId('messages-scope')).toBeVisible()
  if (name === 'Code Mode') await expect(page.getByTestId('code-mode-tab')).toBeVisible()
}

async function expectOnActivity(page: Page) {
  await expect.poll(() => new URL(page.url()).pathname).toBe('/activity')
  await expect(panel(page)).toBeVisible()
}

async function goto(page: Page, url: string) {
  await withNetRetry(page, () => page.goto(url))
}

/** The pin as SearchPinContext writes it: replaceState, which the router does not see. */
async function pinWithReplaceState(page: Page) {
  await page.evaluate((path) => {
    const url = new URL(window.location.href)
    url.searchParams.set('pin', `project:${encodeURIComponent(path)}`)
    window.history.replaceState(window.history.state, '', url.toString())
  }, PROJECT_PATH)
}

async function listParamsOfPage(page: Page): Promise<Record<string, string | null>> {
  const href = await page.evaluate(() => window.location.href)
  const p = new URL(href).searchParams
  return Object.fromEntries(LIST_KEYS.map((k) => [k, p.get(k)]))
}

function expectListParams(page: Page, source: Record<string, string | null>) {
  const p = params(page)
  for (const k of LIST_KEYS) expect(p.get(k), `list parameter ${k}`).toBe(source[k])
}

/** Every string value in the preferences blob, nested ones included. */
function prefStrings(prefs: Prefs): string[] {
  const out: string[] = []
  const walk = (v: unknown) => {
    if (typeof v === 'string') out.push(v)
    else if (v && typeof v === 'object') Object.values(v).forEach(walk)
  }
  walk(prefs.data)
  return out
}

/** Drop this browser's mirror of the stored tab, so only the preferences API can supply it. */
async function forgetLocalTab(page: Page, value: string) {
  await page.evaluate((v) => {
    for (const k of Object.keys(window.localStorage)) {
      if ((window.localStorage.getItem(k) ?? '').includes(v)) window.localStorage.removeItem(k)
    }
  }, value)
}

async function openSessionAndClickActivity(page: Page, uuid: string) {
  const prefsLoaded = page.waitForResponse((r) => r.url().includes('/api/preferences') && r.request().method() === 'GET')
  await goto(page, `/conversations/${uuid}`)
  await prefsLoaded
  await page.getByTestId('conversation-activity-button').click()
  await expectOnActivity(page)
}

// ---------------------------------------------------------------------------
// AT1: the tab in the URL
// ---------------------------------------------------------------------------

test.describe('Activity tab in the URL (AT1)', () => {
  test('tab changes push history; Back, Forward, and reload restore the tab', async ({ page, mockBackend }) => {
    test.fail() // 46 P1-14
    await setup(mockBackend)
    await goto(page, `/activity?center=${W11}`)
    await expectTab(page, 'Messages')

    await tab(page, 'Code Mode').click()
    await expectTab(page, 'Code Mode')
    await expect.poll(() => params(page).get('tab')).toBe('code_mode')

    await tab(page, 'Subagents').click()
    await expectTab(page, 'Subagents')
    await expect.poll(() => params(page).get('tab')).toBe('subagents')

    await page.goBack()
    await expectTab(page, 'Code Mode')
    expect(params(page).get('tab')).toBe('code_mode')

    await page.goBack()
    await expectTab(page, 'Messages')
    expect([null, 'messages']).toContain(params(page).get('tab'))
    expect(params(page).get('center')).toBe(W11)

    await page.goForward()
    await expectTab(page, 'Code Mode')

    await withNetRetry(page, () => page.reload())
    await expectTab(page, 'Code Mode')
    expect(params(page).get('center')).toBe(W11)
  })

  test('an unknown tab gives Messages', async ({ page, mockBackend }) => {
    await setup(mockBackend)
    await goto(page, `/activity?tab=nonsense&center=${W11}`)
    await expectTab(page, 'Messages')
  })

  test('the Subagents tab is enabled, opens from the URL and by a click, and is no placeholder', async ({ page, mockBackend }) => {
    test.fail() // 46 P1-14
    await setup(mockBackend)
    await goto(page, `/activity?center=${W11}`)
    const sub = tab(page, 'Subagents')
    await expect(sub).toBeEnabled()
    await expect(sub).toHaveText('Subagents')
    await sub.click()
    await expectTab(page, 'Subagents')
    await expect(page.getByTestId('messages-scope')).toHaveCount(0)
    await expect(page.getByTestId('code-mode-tab')).toHaveCount(0)
    await expect(panel(page).getByText('coming in #46')).toHaveCount(0)

    await goto(page, `/activity?tab=subagents&center=${W11}`)
    await expectTab(page, 'Subagents')
    await goto(page, '/activity?tab=subagents')
    await expectTab(page, 'Subagents')
  })
})

// ---------------------------------------------------------------------------
// M4: scope and focus only with tab=subagents
// ---------------------------------------------------------------------------

test.describe('scope and focus apply only to the Subagents tab (M4)', () => {
  test('a change to another tab drops scope and focus', async ({ page, mockBackend }) => {
    test.fail() // 46 P1-14
    await setup(mockBackend)
    await goto(page, `/activity?tab=subagents&center=${W11}&focus=${AGENT}`)
    await expectTab(page, 'Subagents')
    await tab(page, 'Code Mode').click()
    await expectTab(page, 'Code Mode')
    await expect.poll(() => params(page).get('tab')).toBe('code_mode')
    expect(params(page).get('focus')).toBeNull()
    expect(params(page).get('center')).toBe(W11)

    await goto(page, `/activity?tab=subagents&center=${W11}&scope=list`)
    await expectTab(page, 'Subagents')
    await tab(page, 'Messages').click()
    await expectTab(page, 'Messages')
    await expect.poll(() => params(page).get('scope')).toBeNull()
    expect(params(page).get('center')).toBe(W11)
  })

  test('tab=code_mode ignores and drops focus and scope', async ({ page, mockBackend }) => {
    test.fail() // 46 P1-14
    await setup(mockBackend)
    await goto(page, `/activity?tab=code_mode&center=${W11}&focus=${AGENT}&scope=list`)
    await expectTab(page, 'Code Mode')
    await expect.poll(() => params(page).get('focus')).toBeNull()
    await expect.poll(() => params(page).get('scope')).toBeNull()
    expect(params(page).get('center')).toBe(W11)
  })
})

// ---------------------------------------------------------------------------
// AT2: the links into /activity keep the list parameters
// ---------------------------------------------------------------------------

test.describe('links into /activity keep the list parameters (AT2)', () => {
  test('the toolbar button, with a pin set by replaceState', async ({ page, mockBackend }) => {
    test.fail() // 46 P1-14
    await setup(mockBackend)
    await goto(page, `/conversations/${W11}?project=orchestra&q=fixture&title=Orchestra*&filterMode=glob`)
    await expect(page.getByTestId('conversation-activity-button')).toBeVisible()
    await pinWithReplaceState(page)
    const source = await listParamsOfPage(page)
    expect(source.pin).not.toBeNull()
    await page.getByTestId('conversation-activity-button').click()
    await expectOnActivity(page)
    expect(params(page).get('center')).toBe(W11)
    expectListParams(page, source)
  })

  test('the sidebar footer link, with a path filter and a pin', async ({ page, mockBackend }) => {
    test.fail() // 46 P1-14
    await setup(mockBackend)
    await goto(page, `/conversations?path=${encodeURIComponent(PROJECT_PATH)}&title=%5EOrch&filterMode=regex&q=fixture`)
    await expect(page.getByTestId('sidebar-activity-link')).toBeVisible()
    await pinWithReplaceState(page)
    const source = await listParamsOfPage(page)
    await page.getByTestId('sidebar-activity-link').click()
    await expectOnActivity(page)
    expect(params(page).get('center')).toBeNull()
    expectListParams(page, source)
    await expectTab(page, 'Messages')
  })

  test('the "Messages with:" row link, with a pin', async ({ page, mockBackend }) => {
    test.fail() // 46 P1-14
    const d = { ...treeDetails()[S1], peers: [{ conversation_uuid: CO, name: 'fixture-coordinator', title: titleOf(CO), link_state: 'linked' }] }
    await setup(mockBackend, { details: { [S1]: d as ConversationDetail } })
    await goto(page, `/conversations/${S1}?project=orchestra&title=Orchestra*&filterMode=glob`)
    const link = page.locator('header').first().getByTestId('peer-sessions-open-activity')
    await expect(link).toBeVisible()
    await pinWithReplaceState(page)
    const source = await listParamsOfPage(page)
    await link.click()
    await expectOnActivity(page)
    expect(params(page).get('center')).toBe(S1)
    expectListParams(page, source)
    await expectTab(page, 'Messages')
  })

  test('/projects/<slug> gives project=<slug> only when the slug supplied the filter', async ({ page, mockBackend }) => {
    test.fail() // 46 P1-14
    await setup(mockBackend)
    await goto(page, '/projects/orchestra')
    await page.getByTestId('sidebar-activity-link').click()
    await expectOnActivity(page)
    expect(params(page).get('project')).toBe('orchestra')
    expect(params(page).get('path')).toBeNull()

    // A path filter in the URL wins over the slug: the link carries the path only.
    await goto(page, `/projects/orchestra?path=${encodeURIComponent(PROJECT_PATH)}`)
    await page.getByTestId('sidebar-activity-link').click()
    await expectOnActivity(page)
    expect(params(page).get('path')).toBe(PROJECT_PATH)
    expect(params(page).get('project')).toBeNull()
  })
})

// ---------------------------------------------------------------------------
// U-h, choice C: the toolbar button opens the last tab used
// ---------------------------------------------------------------------------

test.describe('the toolbar button opens the last tab used (U-h)', () => {
  test('Messages the first time; after Code Mode is used, Code Mode, from the preferences API', async ({ page, mockBackend }) => {
    test.fail() // 46 P1-14
    const prefs = freshPrefs()
    await setup(mockBackend, { prefs })
    await openSessionAndClickActivity(page, W11)
    expect(params(page).get('center')).toBe(W11)
    expect([null, 'messages']).toContain(params(page).get('tab'))
    await expectTab(page, 'Messages')

    await tab(page, 'Code Mode').click()
    await expectTab(page, 'Code Mode')
    await expect.poll(() => prefStrings(prefs)).toContain('code_mode')

    await forgetLocalTab(page, 'code_mode')
    await openSessionAndClickActivity(page, W11)
    expect(params(page).get('tab')).toBe('code_mode')
    expect(params(page).get('center')).toBe(W11)
    await expectTab(page, 'Code Mode')
  })

  test('a URL tab= wins over the stored tab, and becomes the stored tab', async ({ page, mockBackend }) => {
    test.fail() // 46 P1-14
    const prefs = freshPrefs()
    await setup(mockBackend, { prefs })
    await goto(page, `/activity?center=${W11}`)
    await tab(page, 'Code Mode').click()
    await expectTab(page, 'Code Mode')
    await expect.poll(() => prefStrings(prefs)).toContain('code_mode')

    await goto(page, `/activity?tab=subagents&center=${W11}`)
    await expectTab(page, 'Subagents')
    await expect.poll(() => prefStrings(prefs)).toContain('subagents')
    expect(prefStrings(prefs)).not.toContain('code_mode')

    await openSessionAndClickActivity(page, W11)
    expect(params(page).get('tab')).toBe('subagents')
    await expectTab(page, 'Subagents')
  })

  test('on an agent transcript the button opens tab=subagents with focus=<agentId>', async ({ page, mockBackend }) => {
    test.fail() // 46 P1-14
    const prefs = freshPrefs()
    await setup(mockBackend, { prefs })
    await goto(page, `/conversations/${S1}/agents/${AGENT}`)
    await page.getByTestId('conversation-activity-button').click()
    await expectOnActivity(page)
    expect(params(page).get('tab')).toBe('subagents')
    expect(params(page).get('center')).toBe(S1)
    expect(params(page).get('focus')).toBe(AGENT)
    await expectTab(page, 'Subagents')
  })
})

// ---------------------------------------------------------------------------
// AT4: the Messages tab's Graph keeps fit, zoom, and pan
// ---------------------------------------------------------------------------

/** On-screen width of a node box over its drawn width: the Graph's scale. */
async function graphScale(page: Page): Promise<number> {
  return page
    .getByTestId('messages-graph-node')
    .first()
    .locator('rect')
    .evaluate((r) => r.getBoundingClientRect().width / Number(r.getAttribute('width')))
}

/** The scrolling pane around the drawing; marked so a locator can find it. */
async function panPane(page: Page): Promise<Locator> {
  await page.getByTestId('messages-graph').locator('svg').first().evaluate((svg) => {
    let el: HTMLElement | null = svg.parentElement
    while (el && !/(auto|scroll)/.test(getComputedStyle(el).overflow + getComputedStyle(el).overflowX)) el = el.parentElement
    el?.setAttribute('data-at4-pane', 'true')
  })
  return page.locator('[data-at4-pane="true"]')
}

const scroll = (pane: Locator) => pane.evaluate((e) => ({ left: e.scrollLeft, top: e.scrollTop, w: e.scrollWidth - e.clientWidth, h: e.scrollHeight - e.clientHeight }))

test.describe('Messages tab Graph: fit, zoom, and pan (AT4)', () => {
  test('Fit stays within [GRAPH_MIN_SCALE, 1]; zoom steps and stops at 0.25 and 2; Fit returns; a drag pans', async ({ page, mockBackend }) => {
    await setup(mockBackend)
    await goto(page, '/activity')
    await page.getByTestId('messages-view-graph').click()
    const graph = page.getByTestId('messages-graph')
    await expect(graph.getByTestId('messages-graph-node').first()).toBeVisible()

    const fit = await graphScale(page)
    expect(fit).toBeGreaterThanOrEqual(0.75 - 0.01)
    expect(fit).toBeLessThanOrEqual(1 + 0.01)

    const zoomIn = graph.getByRole('button', { name: 'Zoom in' })
    const zoomOut = graph.getByRole('button', { name: 'Zoom out' })
    const fitButton = graph.getByRole('button', { name: 'Fit' })

    await zoomIn.click()
    await expect.poll(() => graphScale(page)).toBeCloseTo(Math.min(2, fit * 1.25), 2)
    await zoomOut.click()
    await zoomOut.click()
    await expect.poll(() => graphScale(page)).toBeCloseTo(fit * 1.25 * 0.8 * 0.8, 2)

    for (let i = 0; i < 12; i++) await zoomOut.click()
    await expect.poll(() => graphScale(page)).toBeCloseTo(0.25, 2)
    for (let i = 0; i < 12; i++) await zoomIn.click()
    await expect.poll(() => graphScale(page)).toBeCloseTo(2, 2)

    // At scale 2 the drawing overflows the pane, so a drag scrolls it.
    const pane = await panPane(page)
    const before = await scroll(pane)
    expect(before.w).toBeGreaterThan(0)
    const box = (await pane.boundingBox())!
    const cx = box.x + box.width / 2
    const cy = box.y + box.height / 2
    await page.mouse.move(cx, cy)
    await page.mouse.down()
    await page.mouse.move(cx - 120, cy - 80, { steps: 6 })
    await page.mouse.up()
    await expect.poll(async () => (await scroll(pane)).left).toBeGreaterThan(before.left)
    if (before.h > 0) expect((await scroll(pane)).top).toBeGreaterThan(before.top)
    await expect(page).toHaveURL(/\/activity$/) // the drag opened nothing

    await fitButton.click()
    await expect.poll(() => graphScale(page)).toBeCloseTo(fit, 2)
    await expect.poll(async () => {
      const s = await scroll(pane)
      return [s.left, s.top]
    }).toEqual([0, 0])
  })
})
