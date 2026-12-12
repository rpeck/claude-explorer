import { test, expect, codex, expectPath, goto, sid, type Page } from './subagents-real.helpers'

/** Issue #46 FK7 on the real backend: the history links of forks and continuations, both ways (UX.md §16). */

const link = (page: Page, row: string) => page.getByTestId(row).getByRole('link')

for (const [source, from, fork, reply] of [
  ['Claude Code', sid(22), sid(23), 'Written.'],
  ['Codex', codex('a0'), codex('a3'), 'The refactor is planned.'],
]) {
  test(`FK7: ${source}: "Forked from" opens the source, and its "Forks" row opens the fork`, async ({ page }) => {
    await goto(page, `/conversations/${fork}`)
    await expect(page.getByTestId('fork-of-row')).toContainText('Forked from')
    await link(page, 'fork-of-row').click()
    await expectPath(page, `/conversations/${from}`)
    await expect(page.locator('[data-message-uuid]').filter({ hasText: reply })).toBeVisible()

    await expect(page.getByTestId('forks-row')).toContainText('Forks')
    await link(page, 'forks-row').click()
    await expectPath(page, `/conversations/${fork}`)
    await expect(page.getByTestId('fork-of-row')).toBeVisible()
  })
}

test('FK7: the link to a Claude Code source opens it at the fork point', async ({ page }) => {
  await goto(page, `/conversations/${sid(23)}`)
  await link(page, 'fork-of-row').click()
  await expectPath(page, `/conversations/${sid(22)}`)
  // The fork copied the first 4 records; the 4th is the source's second reply.
  await expect(page.locator('[data-message-uuid]').filter({ hasText: '1000 entries.' })).toHaveClass(/ring-yellow-400/)
})

test('FK7: "Continued in" and "Continued from", and never "Fork"', async ({ page }) => {
  await goto(page, `/conversations/${sid(25)}`)
  await expect(page.getByTestId('continued-in-row')).toContainText('Continued in')
  await link(page, 'continued-in-row').click()
  await expectPath(page, `/conversations/${sid(26)}`)
  await expect(page.locator('[data-message-uuid]').filter({ hasText: 'fxconttarget' })).toBeVisible()
  await expect(page.getByTestId('fork-of-row')).toHaveCount(0)
  await link(page, 'continued-from-row').click()
  await expectPath(page, `/conversations/${sid(25)}`)
})
