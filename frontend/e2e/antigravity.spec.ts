import {
  test,
  expect,
  installLocalPrefsMock,
  withNetRetry,
  waitForScrollQuiet,
  type Page,
  type Route,
} from './fixtures'
import { pickOption, sidebar } from './sidebar-list-filters.helpers'

/**
 * Antigravity end to end (issue #170, G7b), against the REAL fixture backend
 * (playwright.config.ts): the list and its labels, the source filter, the
 * viewer, search, subagents, the Messages tab, and a conversation that
 * Explorer cannot read (UX.md §19, §22, §23, "Antigravity conversations that
 * Explorer cannot read").
 *
 * The data is the committed archive in
 * `backend/tests/fixtures/desktop/antigravity/`, which
 * `scripts/generate_e2e_fixtures.py` makes with the real copier from a CLI
 * home and a desktop home of `backend/tests/antigravity_fake.py`. The ids and
 * the text below come from that fake. `CLAUDE_EXPLORER_ANTIGRAVITY_HOMES`
 * points to a missing folder, so the backend copies nothing into the fixtures,
 * and the e2e server refuses every read of the real `~/.gemini`: each test
 * checks that it refused none.
 *
 * Only `/api/preferences` and `/api/bookmarks` are mocked. The console gate of
 * TESTING.md §5.15 runs for every test (`./fixtures`).
 */

const PARENT = 'a6000000-0000-4000-8000-000000000105'
const CHILD = 'a6000000-0000-4000-8000-000000000106'
const CANCELED = 'a6000000-0000-4000-8000-000000000202'
const RAW = 'a6000000-0000-4000-8000-000000000401'

const TITLES = {
  parent: 'Start a subagent that counts the files here. Wait for it, then tell me the number.',
  // A child with no title and no user text is named by its role (UX.md §19).
  child: 'Seed Counter',
  canceled: 'Apple Grafting History',
  raw: 'Prune the pear trees',
}
/** Each row and the tooltip of its source icon (UX.md §22). */
const ROWS: ReadonlyArray<readonly [string, string]> = [
  [TITLES.parent, 'Antigravity CLI'],
  [TITLES.child, 'Antigravity CLI'],
  [TITLES.canceled, 'Antigravity desktop'],
  [TITLES.raw, 'Antigravity desktop'],
]
// The newest row of another source (a Claude Code Code Mode recording): the
// Antigravity rows sort last, and the list is virtualized.
const OTHER_SOURCE_TITLE = 'Use your REPL (Code Mode) tool'
const REPORT = 'Regular files: 1 (`seeds.txt`)'
const TASK = 'Count the files in the garden folder and report the number to me.'
const UNREADABLE = "Explorer cannot read this conversation's format. Its file is kept in the archive."
/** A word that is only inside the raw `.pb` file (antigravity_fake.RAW_WORD). */
const RAW_WORD = 'kohlrabiquill'
/** The id of the `invoke_subagent` call: the step of the PLANNER_RESPONSE and the call's index. */
const SPAWN_CALL = 'step-1-0'

interface ApiBlock {
  type: string
  text?: string | null
  name?: string | null
}
interface ApiMessage {
  uuid: string
  sender: string
  content: ApiBlock[]
}
interface ApiDetail {
  uuid: string
  messages: ApiMessage[]
  notices: string[]
}

async function mockWriters(page: Page): Promise<void> {
  await installLocalPrefsMock(page)
  await page.route('**/api/bookmarks', (route: Route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify({ bookmarks: [] }) }),
  )
}

/** The real backend's detail (not mocked: page.route does not see page.request). */
async function apiDetail(page: Page, uuid: string): Promise<ApiDetail> {
  const r = await page.request.get(`/api/conversations/${uuid}`)
  expect(r.status(), `GET /api/conversations/${uuid}`).toBe(200)
  return (await r.json()) as ApiDetail
}

function messageWith(detail: ApiDetail, pred: (b: ApiBlock) => boolean): ApiMessage {
  const m = detail.messages.find((msg) => msg.content.some(pred))
  expect(m, `a message of ${detail.uuid} that matches`).toBeTruthy()
  return m!
}

const rows = (page: Page) => sidebar(page).locator('[data-list-row]')
/** The list row of a title; no fixture title contains another. */
const rowOf = (page: Page, name: string) => rows(page).filter({ hasText: name })
const header = (page: Page) => page.locator('header').first()
const bubble = (page: Page, uuid: string) => page.locator(`[data-message-uuid="${uuid}"]`)
const showTools = (page: Page) => page.getByTestId('header-show-tools-checkbox')

async function openList(page: Page): Promise<void> {
  await withNetRetry(page, () => page.goto('/'))
  await expect(sidebar(page)).toBeVisible()
}

async function pickAntigravity(page: Page): Promise<void> {
  await pickOption(page, 'source-filter-select', 'Antigravity')
  await expect(page.getByTestId('source-filter-select')).toContainText('Antigravity')
}

async function openConversation(page: Page, uuid: string, title: string): Promise<void> {
  await withNetRetry(page, () => page.goto(`/conversations/${uuid}`))
  await expect(header(page).getByRole('heading', { level: 1, name: title })).toBeVisible()
}

/** Show Tools is a preference: click, then wait for the box (testing/playwright.md §3). */
async function turnOnTools(page: Page): Promise<void> {
  await expect(showTools(page)).not.toBeChecked()
  await showTools(page).click()
  await expect(showTools(page)).toBeChecked()
}

async function search(page: Page, query: string): Promise<void> {
  await page.keyboard.press('Meta+k')
  const input = page.getByPlaceholder('Search messages...')
  await expect(input).toBeVisible()
  await input.fill(query)
}

test.describe('Antigravity source end to end (#170 G7b)', () => {
  test.beforeEach(async ({ page }) => {
    await mockWriters(page)
  })

  test.afterEach(async ({ request }, testInfo) => {
    // The e2e server refuses and records each read of ~/.gemini, ~/.claude, ... (e2e_server.py).
    const api = testInfo.config.metadata.apiUrl as string
    const { blocked, guard_works } = await (await request.get(`${api}/api/e2e/roots`)).json()
    expect(guard_works, 'the e2e read guard runs').toBe(true)
    expect(blocked, 'the backend tried to read real user data').toEqual([])
  })

  test('the Antigravity filter shows only the Antigravity rows, each with its interface label', async ({ page }) => {
    await openList(page)
    await expect(rowOf(page, OTHER_SOURCE_TITLE).first()).toBeVisible()
    await pickAntigravity(page)
    for (const [title, label] of ROWS) {
      const row = rowOf(page, title)
      await expect(row, `row "${title}"`).toHaveCount(1)
      await expect(row).toBeVisible()
      await expect(row.getByTitle(label, { exact: true }), `"${title}" is from ${label}`).toBeVisible()
    }
    await expect(rows(page)).toHaveCount(ROWS.length)
    await expect(rowOf(page, OTHER_SOURCE_TITLE)).toHaveCount(0)
  })

  test('the viewer shows the messages, the tool blocks, and the interface badge', async ({ page }) => {
    const detail = await apiDetail(page, CHILD)
    const tool = messageWith(detail, (b) => b.type === 'tool_use' && b.name === 'run_command')
    const reply = messageWith(detail, (b) => b.type === 'text' && b.text === 'Sent the count to the caller.')
    await openConversation(page, CHILD, TITLES.child)

    await expect(header(page).getByText('Antigravity CLI', { exact: true })).toBeVisible()
    await expect(bubble(page, reply.uuid)).toContainText('Sent the count to the caller.')
    await expect(bubble(page, reply.uuid)).toContainText('Antigravity')
    // A message of only tool calls shows with Show Tools.
    await expect(bubble(page, tool.uuid)).toHaveCount(0)
    await turnOnTools(page)
    await expect(bubble(page, tool.uuid)).toBeVisible()
    await expect(bubble(page, tool.uuid).getByRole('button', { name: 'Tool: run_command' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Tool: send_message' })).toBeVisible()
  })

  test('the canceled reply shows its notice', async ({ page }) => {
    const detail = await apiDetail(page, CANCELED)
    const canceled = messageWith(detail, (b) => b.type === 'text' && b.text === 'The reply was canceled.')
    await openConversation(page, CANCELED, TITLES.canceled)

    await expect(header(page).getByText('Antigravity desktop', { exact: true })).toBeVisible()
    await expect(page.getByText('Write a 3000-word history of apple grafting.').first()).toBeVisible()
    await expect(bubble(page, canceled.uuid)).toContainText('The reply was canceled.')
  })

  test('search finds a word that only an Antigravity message has, and a click jumps to it', async ({ page }) => {
    const detail = await apiDetail(page, CANCELED)
    const target = messageWith(detail, (b) => b.type === 'text' && /apple grafting/.test(b.text ?? ''))

    await openList(page)
    await expect(rowOf(page, OTHER_SOURCE_TITLE).first()).toBeVisible()
    await search(page, 'grafting')
    const cards = page.locator('[data-result-card]')
    const card = cards.filter({ hasText: TITLES.canceled })
    await expect(card.first()).toBeVisible({ timeout: 10_000 })
    // No other conversation has the word.
    await expect(cards).toHaveCount(1)
    await card.first().click()

    await expect(page).toHaveURL(new RegExp(`/conversations/${CANCELED}`))
    await expect(bubble(page, target.uuid)).toHaveClass(/ring-yellow-400/, { timeout: 5_000 })
    await waitForScrollQuiet(page)
    await expect(bubble(page, target.uuid)).toBeInViewport()
  })

  test('the parent row has the subagent badge, and it opens the Subagents tab on the child', async ({ page }) => {
    await openList(page)
    await pickAntigravity(page)
    const parentRow = rowOf(page, TITLES.parent)
    await expect(parentRow).toBeVisible()
    const badge = parentRow.getByTestId('list-row-subagent-badge')
    await expect(badge).toHaveText('1')
    await expect(badge).toHaveAccessibleName('Show 1 subagent in Activity')
    for (const title of [TITLES.child, TITLES.canceled, TITLES.raw]) {
      await expect(rowOf(page, title).getByTestId('list-row-subagent-badge'), `"${title}" has no badge`).toHaveCount(0)
    }

    await badge.click()
    await expect.poll(() => new URL(page.url()).pathname).toBe('/activity')
    const params = new URL(page.url()).searchParams
    expect(params.get('tab')).toBe('subagents')
    expect(params.get('center')).toBe(PARENT)
    await expect(page.locator(`[data-node-id="${CHILD}"]`).first()).toBeVisible()
  })

  test('the agent block opens the child, and the child\'s breadcrumb goes back to the parent', async ({ page }) => {
    await openConversation(page, PARENT, TITLES.parent)
    await turnOnTools(page)
    const block = page.locator('[data-testid="agent-block"][data-tool-name="invoke_subagent"]')
    await expect(block).toHaveCount(1)
    // "Agent · <type> · <description> · …": the call's TypeName and Role (UX.md §19).
    await expect(block.getByTestId('agent-block-header')).toContainText(/^Agent · self · Seed Counter · /)
    await expect(block.getByTestId('agent-block-header')).not.toContainText('running')
    await expect(block).toContainText(TASK)
    const open = block.getByRole('link', { name: 'Open agent' })
    await expect(open).toHaveAttribute('href', `/conversations/${CHILD}`)

    await open.click()
    await expect(page).toHaveURL(new RegExp(`/conversations/${CHILD}$`))
    await expect(header(page).getByRole('heading', { level: 1, name: TITLES.child })).toBeVisible()
    const crumbs = page.getByRole('navigation', { name: 'Breadcrumb' })
    await expect(crumbs).toContainText(`Session›${TITLES.child}`)
    const back = crumbs.getByRole('link')
    await expect(back).toHaveCount(1)
    await expect(back).toHaveAttribute('href', `/conversations/${PARENT}?tool=${SPAWN_CALL}`)

    await back.click()
    await expect(page).toHaveURL(new RegExp(`/conversations/${PARENT}\\?tool=${SPAWN_CALL}$`))
    await expect(header(page).getByRole('heading', { level: 1, name: TITLES.parent })).toBeVisible()
    await expect(page.getByRole('navigation', { name: 'Breadcrumb' })).toHaveCount(0)
  })

  test('the parent shows the child\'s report as a received message', async ({ page }) => {
    const detail = await apiDetail(page, PARENT)
    const received = messageWith(detail, (b) => b.type === 'text' && (b.text ?? '').includes(REPORT))
    await openConversation(page, PARENT, TITLES.parent)
    await expect(bubble(page, received.uuid)).toContainText(REPORT)
    await expect(bubble(page, received.uuid)).toContainText('Seed Counter (self)')
    // The row shows the body without the system-message wrapper (UX.md §20).
    await expect(bubble(page, received.uuid)).not.toContainText('<SYSTEM_MESSAGE>')
  })

  // No Messages tab spec here: the tab reads its messages from the search index
  // (store.peer_graph), which playwright.config.ts turns off for every spec, for every source.
  // The tab itself is covered by messages-tab.spec.ts (mocked graph), and the Antigravity
  // messages graph by backend/tests/test_antigravity_subagents.py (_peer_graph).

  test('the raw .pb conversation shows only the notice, and search has none of its text', async ({ page }) => {
    const detail = await apiDetail(page, RAW)
    expect(detail.messages).toEqual([])
    expect(detail.notices).toEqual([UNREADABLE])
    await openConversation(page, RAW, TITLES.raw)
    await expect(page.getByTestId('conversation-notices').getByRole('listitem')).toHaveText([UNREADABLE])
    await expect(page.locator('[data-message-uuid]')).toHaveCount(0)

    await search(page, RAW_WORD)
    await expect(page.getByText(`No matches for “${RAW_WORD}”`)).toBeVisible({ timeout: 10_000 })
    await expect(page.locator('[data-result-card]')).toHaveCount(0)
  })
})
