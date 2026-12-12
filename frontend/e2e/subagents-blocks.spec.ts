import { test, expect, aid, expectPath, goto, sid, tuid, type Page } from './subagents-real.helpers'

/** Issue #46 H1 and H2 on the real backend: agent blocks and "Subagent finished" cards (UX.md §19). */

const S = sid(300)
const A = aid(300, 1)
const block = (page: Page, text: string) => page.getByTestId('agent-block').filter({ hasText: text })

test('H1: agent blocks show the prompt and the facts; "Show steps" sends one request, on a click', async ({ page, backend }) => {
  await goto(page, `/conversations/${S}`)
  await expect(page.getByTestId('agent-block')).toHaveCount(0)
  await page.getByTestId('header-show-tools-checkbox').check()

  const a = block(page, 'Audit the parser')
  await expect(a.getByTestId('agent-block-header')).toHaveText(
    'Agent · general-purpose · Audit the parser · 2 tools · 4s · 1.5k tokens · completed',
  )
  // The prompt is Markdown.
  await expect(a.getByRole('heading', { name: 'Audit plan' })).toBeVisible()
  await expect(a.locator('ul > li')).toHaveText(['src/lexer.py', 'src/parser.py'])

  await expect(a.locator('pre')).toHaveCount(0)
  await a.getByRole('button', { name: 'Raw input' }).click()
  expect(JSON.parse(await a.getByTestId('agent-raw-input').innerText())).toEqual({
    description: 'Audit the parser',
    prompt: '# Audit plan\n\nCheck these files:\n\n- src/lexer.py\n- src/parser.py\n',
    run_in_background: true,
    subagent_type: 'general-purpose',
  })

  // A Task call has the same header as an Agent call.
  await expect(block(page, 'Count the tokens').getByTestId('agent-block-header')).toHaveText(
    'Agent · general-purpose · Count the tokens · 2 tools · 4s · 1.5k tokens · completed',
  )

  expect(backend.steps()).toEqual([])
  await a.getByRole('button', { name: 'Show steps' }).click()
  await expect(a.getByTestId('agent-step')).toHaveText([/^Bash · ls src\/part0/, /^Bash · ls src\/part1/, /^Bash · ls src\/part2/])
  expect(backend.steps()).toHaveLength(1)
  expect(new URLSearchParams(backend.steps()[0].split('?')[1]).get('agent_id')).toBe(A)

  await a.getByRole('link', { name: 'Open agent' }).click()
  await expectPath(page, `/conversations/${S}/agents/${A}`)
  await expect(page.getByText('The audit found 2 problems.')).toBeVisible()
})

test('H1: an async launch is one line that unfolds; a call with no transcript has no action', async ({ page }) => {
  await goto(page, `/conversations/${S}`)
  await page.getByTestId('header-show-tools-checkbox').check()

  const launch = page.getByRole('button', { name: 'Async agent launched' })
  await expect(launch).toBeVisible()
  await expect(page.getByText('The agent is working in the background.')).toHaveCount(0)
  await launch.click()
  await expect(page.getByText('The agent is working in the background.')).toBeVisible()

  const bare = block(page, 'No transcript')
  await bare.scrollIntoViewIfNeeded()
  await expect(bare.getByTestId('agent-block-header')).toHaveText('Agent · general-purpose · No transcript · 2 tools · 4s · 1.5k tokens · unknown')
  await expect(bare.getByText('A call with no transcript.')).toBeVisible()
  await bare.getByRole('button', { name: 'Result' }).click()
  await expect(bare.getByTestId('agent-result')).toHaveText('It ended.')
  await expect(bare.getByRole('link', { name: 'Open agent' })).toHaveCount(0)
  await expect(bare.getByRole('button', { name: 'Show steps' })).toHaveCount(0)
})

test('H2: a notification of a known agent is a card; any other one is not', async ({ page }) => {
  await goto(page, `/conversations/${S}`)
  const cards = page.getByTestId('subagent-finished-card')
  // The second card: the same row, typed by the user.
  await expect(cards).toHaveCount(2)
  const card = cards.first()
  await expect(card).toContainText('Subagent finished')
  await expect(card.getByTestId('agent-outcome')).toHaveText('completed')
  await expect(card).toContainText('2 tools · 4s · 1.5k tokens')
  await expect(card).toContainText('Agent "Audit the parser" finished')
  await expect(card.getByRole('link', { name: 'Open agent' })).toHaveAttribute('href', `/conversations/${S}/agents/${A}`)

  await expect(card.locator('pre')).toHaveCount(0)
  await card.getByRole('button', { name: 'Raw' }).click()
  await expect(card.locator('pre')).toContainText(tuid(300, 1))

  // An unknown agent, and a known agent without a status: folded notices, no "You" bubble.
  const notices = page.getByTestId('notice-row')
  await expect(notices).toHaveCount(2)
  await notices.nth(0).getByRole('button').click()
  await expect(notices.nth(0)).toContainText('e2estranger')
  await notices.nth(1).getByRole('button').click()
  await expect(notices.nth(1)).toContainText('e2enostatus')
  await expect(page.locator('[data-message-uuid]').filter({ hasText: 'e2estranger' }).getByTestId('subagent-finished-card')).toHaveCount(0)

  // Text before the tag: the user's message.
  const quoted = page.locator('[data-message-uuid]').filter({ hasText: 'e2equoted' })
  await expect(quoted).toHaveCount(1)
  await expect(quoted.getByTestId('subagent-finished-card')).toHaveCount(0)
  await expect(quoted.getByTestId('notice-row')).toHaveCount(0)
})
