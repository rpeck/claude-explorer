import { readFile } from 'node:fs/promises'
import { waitForScrollQuiet } from './fixtures'
import { test, expect, aid, expectPath, goto, params, sid, tuid, type Page } from './subagents-real.helpers'

/**
 * Issue #46 H3 on the real backend: session > agent A > agent B. A started B
 * and sent it two messages, so B has three invocations, and two of them report
 * usage. The mocked half is agent-route.spec.ts.
 */

const S = sid(301)
const A = aid(301, 1)
const B = aid(301, 2)
const crumbs = (page: Page) => page.getByRole('navigation', { name: 'Breadcrumb' })

test('H3: the breadcrumb and the invocation header of a nested agent; each link opens the call', async ({ page }) => {
  await goto(page, `/conversations/${S}/agents/${B}`)
  await expect(crumbs(page).getByRole('link')).toHaveText(['Session', 'Agent A'])
  await expect(crumbs(page)).toContainText('Agent B')
  await expect(page.getByTestId('agent-route-outcome')).toHaveText('killed')
  await expect(page.getByTestId('agent-route-coverage')).toContainText('2 of 3 invocations report usage')
  await expect(page.getByTestId('agent-route-invocation')).toHaveText([
    /^1\. Agent · completed · 2 tools · 4s · 1\.5k tokens$/,
    /^2\. SendMessage · launched; completion not observed · — tools · — · — tokens$/,
    /^3\. SendMessage · killed · 2 tools · 4s · 1\.5k tokens$/,
  ])

  // The third invocation is the second message: its link opens that call in agent A, with Show Tools off.
  await page.getByTestId('agent-route-invocation').nth(2).getByRole('link').click()
  await expectPath(page, `/conversations/${S}/agents/${A}`)
  expect(params(page).get('tool')).toBe(tuid(301, 4))
  await expect(page.getByTestId('header-show-tools-checkbox')).not.toBeChecked()
  await expect(page.locator(`#tool-${tuid(301, 4)}`)).toHaveAttribute('data-tool-reveal', '')
  await waitForScrollQuiet(page)
  await expect(page.locator(`#tool-${tuid(301, 4)}`)).toBeInViewport()

  await crumbs(page).getByRole('link', { name: 'Session' }).click()
  await expectPath(page, `/conversations/${S}`)
  const call = page.locator(`#tool-${tuid(301, 1)}`)
  await expect(call).toHaveAttribute('data-tool-reveal', '')
  await waitForScrollQuiet(page)
  await expect(call).toBeInViewport()
})

test('H3: Show Tools and Expand work on an agent page, and the Markdown export holds the agent only', async ({ page }) => {
  await goto(page, `/conversations/${S}/agents/${B}`)
  await expect(page.getByRole('heading', { level: 1, name: 'Agent B' })).toBeVisible()
  await expect(page.getByText('e2eagentb')).toBeVisible()
  await expect(page.getByText('Tool: Bash')).toHaveCount(0)
  await page.getByTestId('header-show-tools-checkbox').check()
  await expect(page.getByText('Tool: Bash')).toBeVisible()
  await page.getByRole('button', { name: 'Expand' }).click()
  await expect(page.getByText('ls src/part0').first()).toBeVisible()

  await page.getByRole('button', { name: 'Markdown', exact: true }).click()
  const dialog = page.getByTestId('markdown-export-dialog')
  await dialog.getByRole('radio', { name: 'Inline' }).click()
  const download = page.waitForEvent('download')
  await dialog.getByRole('button', { name: 'Download' }).click()
  const file = await download
  expect(file.suggestedFilename()).toBe(`Agent_B-${B}.md`)
  const text = await readFile(await file.path(), 'utf8')
  expect(text).toContain('e2eagentb')
  expect(text).not.toContain('e2einvocations')
})

test('H3: the page of a ghost and of an internal run', async ({ page }) => {
  await goto(page, `/conversations/${sid(12)}/agents/${aid(12, 1)}`)
  await expect(page.getByTestId('transcript-missing')).toHaveText('Transcript not on disk')
  await expect(page.getByTestId('agent-route-outcome')).toHaveText('completed')

  await goto(page, `/conversations/${sid(302)}/agents/acompact-460000000000012e`)
  await expect(page.getByRole('heading', { level: 1, name: 'Compaction' })).toBeVisible()
  await expect(page.getByText('fxcompact302')).toBeVisible()
})
