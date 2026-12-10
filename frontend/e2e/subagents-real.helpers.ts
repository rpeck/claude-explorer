/**
 * The `test` of the subagent specs on the REAL backend (issue #46, P1-22).
 *
 * `playwright.config.ts` starts a second backend on synthetic sessions that
 * `backend/tests/fixtures/subagents_e2e.py` generates. An auto fixture here
 * sends each /api request of the page to it. Nothing is mocked but the
 * preferences, so UI state does not carry from one test to the next.
 *
 * After each test, the fixture asks that backend what its guard refused: an
 * attempt to read a real ~/.claude, ~/.codex, or ~/.claude-explorer fails the
 * test (`backend/tests/e2e_server.py`).
 */
import type { Locator } from '@playwright/test'
import { test as base, expect, installLocalPrefsMock, withNetRetry, type Page } from './fixtures'

export { expect, installLocalPrefsMock, type Page }

/** The ids of `subagents_gen.py`: session, agent, and tool call. */
export const sid = (n: number) => `46000000-0000-4000-8000-${String(n).padStart(12, '0')}`
export const aid = (n: number, k: number) => `a46${n.toString(16).padStart(4, '0')}${k.toString(16).padStart(10, '0')}`
export const tuid = (n: number, k: number) => `toolu_01FX46${String(n).padStart(4, '0')}${String(k).padStart(6, '0')}`
export const codex = (tail: string) => `019ac460-0000-7000-8000-0000000046${tail}`

interface Backend {
  /** The steps and the graph requests of the page so far, each one once, as path plus query.
   *  (React's StrictMode starts a query twice on the dev server; the page cancels the first.) */
  steps: () => string[]
  graphs: () => string[]
}

export const test = base.extend<{ backend: Backend }>({
  backend: [
    async ({ page, request }, provide, testInfo) => {
      const api = testInfo.config.metadata.subagentsApiUrl as string
      const requests = new Set<string>()
      await page.route(
        (url) => url.pathname.startsWith('/api/'),
        (route) => {
          const { pathname, search } = new URL(route.request().url())
          requests.add(pathname + search)
          return route.continue({ url: api + pathname + search })
        },
      )
      await installLocalPrefsMock(page)
      const of = (re: RegExp) => () => [...requests].filter((r) => re.test(r))
      await provide({ steps: of(/\/steps(\?|$)/), graphs: of(/\/subagents(\?|$)/) })
      const { blocked } = await (await request.get(`${api}/api/e2e/roots`)).json()
      expect(blocked, 'the backend tried to read real user data').toEqual([])
    },
    { auto: true },
  ],
})

export const goto = (page: Page, url: string) => withNetRetry(page, () => page.goto(url))
export const params = (page: Page) => new URL(page.url()).searchParams
export const expectPath = (page: Page, path: string) => expect.poll(() => new URL(page.url()).pathname).toBe(path)

/** The Subagents tab, when its graph (or the list) has answered. */
export async function openTab(page: Page, query: string) {
  await goto(page, `/activity?tab=subagents${query}`)
  await expect(page.getByTestId('activity-controls')).toBeVisible()
}

export const view = (page: Page, name: 'Tree' | 'Graph') => page.getByRole('button', { name, exact: true })
export const layer = (page: Page, name: 'Subagents' | 'Tool calls') => page.getByTestId('activity-controls').getByRole('checkbox', { name })
/** The switch is a preference, so its box changes after a re-render: click, then wait (testing/playwright.md §3). */
export async function toggle(page: Page, name: 'Subagents' | 'Tool calls', on: boolean) {
  await layer(page, name).click()
  await expect(layer(page, name)).toBeChecked({ checked: on })
}
export const treeRow = (page: Page, id: string) => page.locator(`[data-testid="agent-tree-row"][data-node-id="${id}"]`)
export const graphNode = (page: Page, id: string) => page.locator(`[data-testid="agent-graph-node"][data-node-id="${id}"]`)
export const ids = (l: Locator) => l.evaluateAll((els) => els.map((e) => e.getAttribute('data-node-id')))
