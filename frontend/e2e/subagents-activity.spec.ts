import {
  test, expect, aid, codex, expectPath, goto, graphNode, ids, installLocalPrefsMock, layer, openTab, params, sid, toggle, treeRow, view, type Page,
} from './subagents-real.helpers'

/**
 * Issue #46 H5 to H9 and CX6 on the real backend: the Activity page's
 * Subagents tab in the session scope (UX.md §23). The mocked half is in
 * subagents-tree.spec.ts and subagents-graph.spec.ts.
 */

const rows = (page: Page) => page.getByTestId('agent-tree-row')
const nodes = (page: Page) => page.getByTestId('agent-graph-node')
/** The calls of both views. */
const calls = (page: Page) => page.locator('[data-testid="agent-tree-step"], [data-testid="agent-graph-step"]')
const query = (request: string) => new URLSearchParams(request.split('?')[1])

// ---------------------------------------------------------------------------
// H5: what the tab shows for each kind of session
// ---------------------------------------------------------------------------

test.describe('H5: the content of the tab', () => {
  test('a session with subagents only', async ({ page }) => {
    await openTab(page, `&center=${sid(3)}`)
    await expect(nodes(page)).toHaveCount(2)
    await expect(graphNode(page, aid(3, 1))).toHaveAccessibleName('Agent: general-purpose · Count tests, completed')
    await expect(layer(page, 'Subagents')).toBeEnabled()
    await expect(layer(page, 'Subagents')).toBeChecked()
    await expect(layer(page, 'Tool calls')).not.toBeChecked()
  })

  test('internal runs only: their group starts open', async ({ page }) => {
    await openTab(page, `&center=${sid(10)}`)
    await view(page, 'Tree').click()
    await expect(treeRow(page, 'group:internal')).toHaveText(/Internal runs \(2\)/)
    await expect(treeRow(page, 'group:internal')).toHaveAttribute('aria-expanded', 'true')
    await expect(rows(page)).toHaveText([/^Session/, /^Internal runs/, /^Compaction/, /^Side question/])
    await expect(layer(page, 'Subagents')).toBeEnabled()
  })

  test('ghost agents only: each says that its transcript is gone, and opens its page', async ({ page }) => {
    await openTab(page, `&center=${sid(12)}`)
    const ghost = graphNode(page, aid(12, 1))
    await expect(ghost).toHaveAccessibleName('Agent: general-purpose · Quick check 1, Transcript not on disk, completed')
    await expect(graphNode(page, aid(12, 2))).toContainText('Transcript not on disk')
    await expect(layer(page, 'Subagents')).toBeEnabled()
    await ghost.click()
    await expectPath(page, `/conversations/${sid(12)}/agents/${aid(12, 1)}`)
    await expect(page.getByTestId('transcript-missing')).toBeVisible()
  })

  test('tools only: Subagents is disabled, and Tool calls shows the calls of the session', async ({ page, backend }) => {
    await openTab(page, `&center=${sid(20)}`)
    await expect(layer(page, 'Subagents')).toBeDisabled()
    expect(backend.steps()).toEqual([])
    await toggle(page, 'Tool calls', true)
    await expect(calls(page)).toHaveCount(1)
    await expect(calls(page)).toContainText('Bash')
    await expect(calls(page)).toContainText('ls')
    expect(backend.steps()).toHaveLength(1)
  })

  test('chat only: no node and no call', async ({ page }) => {
    await openTab(page, `&center=${sid(19)}`)
    await expect(nodes(page)).toHaveCount(1)
    await expect(layer(page, 'Subagents')).toBeDisabled()
    await toggle(page, 'Tool calls', true)
    await expect(page.getByRole('region', { name: 'Calls of Session' })).toContainText('No errors in inspected activity')
    await expect(calls(page)).toHaveCount(0)
  })
})

// ---------------------------------------------------------------------------
// H6: the two switches, in both views, for the session and for a focused agent
// ---------------------------------------------------------------------------

for (const shown of ['Graph', 'Tree'] as const) {
  for (const focus of [null, aid(300, 2)]) {
    test(`H6: the four switch combinations in the ${shown}, ${focus ? 'with a focused agent' : 'on the session'}`, async ({ page, backend }) => {
      await installLocalPrefsMock(page, { 'activity:subagentsView': shown.toLowerCase() })
      await openTab(page, `&center=${sid(300)}${focus ? `&focus=${focus}` : ''}`)
      await expect(view(page, shown)).toHaveAttribute('aria-pressed', 'true')
      const drawn = shown === 'Graph' ? nodes(page) : rows(page)

      // ON/OFF, the default: the hierarchy, and no steps request.
      await expect(drawn).toHaveCount(focus ? 1 : 3)
      await expect(calls(page)).toHaveCount(0)
      expect(backend.steps()).toEqual([])

      // ON/ON: the anchor's own calls too, from one request.
      await toggle(page, 'Tool calls', true)
      await expect(calls(page)).toHaveCount(focus ? 1 : 3)
      await expect(drawn).toHaveCount(focus ? 1 : 3)
      expect(backend.steps().map((r) => query(r).get('agent_id'))).toEqual([focus])

      // OFF/ON: the session's own calls, in recorded order, the agent calls as plain steps; no node.
      await toggle(page, 'Subagents', false)
      await expect(calls(page)).toHaveText([/^Agent.*Audit the parser/, /^Task.*Count the tokens/, /^Agent.*No transcript/])
      await expect(drawn).toHaveCount(0)
      expect(query(backend.steps().at(-1) ?? '').get('agent_id')).toBeNull()

      // OFF/OFF.
      await toggle(page, 'Tool calls', false)
      await expect(page.getByText('Both layers are hidden')).toBeVisible()
      await expect(drawn).toHaveCount(0)
      await expect(calls(page)).toHaveCount(0)
      await expect(page.getByTestId('agent-graph-edge')).toHaveCount(0)
    })
  }
}

// ---------------------------------------------------------------------------
// H7: focus, on a Codex tree: root a0 > a1 > a2
// ---------------------------------------------------------------------------

test.describe('H7: focus', () => {
  const ROOT = codex('a0')
  const CHILD = codex('a1')
  const GRANDCHILD = codex('a2')

  test('the focused node is the anchor; "Show calls" sends one request; Esc gives the session back', async ({ page, backend }) => {
    await openTab(page, `&center=${ROOT}`)
    await view(page, 'Tree').click()
    await expect(rows(page)).toHaveCount(7)
    const before = await ids(rows(page))

    await treeRow(page, CHILD).click()
    await treeRow(page, CHILD).getByRole('button', { name: 'Focus' }).click()
    await expect.poll(() => params(page).get('focus')).toBe(CHILD)
    await expect(page.getByTestId('agent-tree-breadcrumb')).toHaveText(/^Session›Agent/)
    // Only the anchor and its child.
    await expect.poll(() => ids(rows(page))).toEqual([CHILD, GRANDCHILD])
    expect(backend.steps()).toEqual([])

    await page.getByRole('button', { name: 'Show calls' }).click()
    await expect(calls(page)).toHaveCount(1)
    await expect(layer(page, 'Tool calls')).toBeChecked()
    expect(backend.steps()).toHaveLength(1)
    expect(backend.steps()[0]).toContain(`/conversations/${CHILD}/steps`)

    // Esc in an input of the page does not leave the focus.
    await page.getByTestId('sidebar-title-search').press('Escape')
    await page.getByRole('tree').focus()
    expect(params(page).get('focus')).toBe(CHILD)
    await page.keyboard.press('Escape')
    await expect.poll(() => params(page).get('focus')).toBeNull()
    await expect.poll(() => ids(rows(page))).toEqual(before)
    await expect(treeRow(page, CHILD)).toHaveAttribute('aria-selected', 'true')
  })

  test('the focus survives a reload; Back leaves it and Forward restores it', async ({ page }) => {
    await openTab(page, `&center=${ROOT}`)
    await view(page, 'Tree').click()
    await treeRow(page, CHILD).click()
    await treeRow(page, CHILD).getByRole('button', { name: 'Focus' }).click()
    await expect(rows(page)).toHaveCount(2)
    await page.reload()
    await expect(rows(page)).toHaveCount(2)
    await page.goBack()
    await expect.poll(() => params(page).get('focus')).toBeNull()
    await expect(rows(page)).toHaveCount(7)
    await page.goForward()
    await expect(rows(page)).toHaveCount(2)
  })

  test('an unknown focus names the id and draws nothing; "This session" leads back', async ({ page }) => {
    await openTab(page, `&center=${ROOT}&focus=a0000000000000bad`)
    await expect(page.getByText('No subagent a0000000000000bad in this session')).toBeVisible()
    await expect(nodes(page)).toHaveCount(0)
    await page.getByRole('button', { name: 'This session' }).click()
    await expect.poll(() => params(page).get('focus')).toBeNull()
    await expect(graphNode(page, CHILD)).toBeVisible()
  })

  // Product gap: ZoomPanPane fits the pane again when the size of its drawing changes, and a focus changes it.
  test.fail('leaving the focus gives the Graph its zoom back', async ({ page }) => {
    await openTab(page, `&center=${ROOT}`)
    const scale = () => page.getByTestId('agent-graph-pane').locator('[style*="transform"]').evaluate((el) => (el as HTMLElement).style.transform)
    await expect(graphNode(page, CHILD)).toBeVisible()
    await page.getByRole('button', { name: 'Zoom in' }).click()
    await page.getByRole('button', { name: 'Zoom in' }).click()
    const zoomed = await scale()
    await graphNode(page, CHILD).focus()
    await page.getByTestId('agent-graph-focus').click()
    await expect(page.getByTestId('agent-graph-breadcrumb')).toBeVisible()
    await page.getByTestId('agent-graph-breadcrumb').getByRole('button', { name: 'Session' }).click()
    await expect(graphNode(page, ROOT)).toBeVisible()
    expect(await scale()).toBe(zoomed)
  })

  // Product bug: the global Enter opens a conversation instead (see subagents-list.spec.ts).
  test.fail('Enter on the Graph\'s "Focus" button focuses the node', async ({ page }) => {
    await openTab(page, `&center=${ROOT}`)
    await graphNode(page, CHILD).focus()
    await page.getByTestId('agent-graph-focus').press('Enter')
    await expect(page.getByTestId('agent-graph-breadcrumb')).toBeVisible()
    expect(params(page).get('focus')).toBe(CHILD)
  })

  // Product bug: SubagentsTab asks for the graph without `?resolve=`, and the plain graph links no nested
  // agent of Claude Code. Session 301: the session starts agent A, and A starts agent B.
  test.fail('a nested Claude Code agent is under its caller', async ({ page }) => {
    await openTab(page, `&center=${sid(301)}`)
    await view(page, 'Tree').click()
    await expect(rows(page)).toHaveText([/^Session/, /Agent A/, /Agent B/])
    await expect(treeRow(page, aid(301, 2))).toHaveAttribute('aria-level', '3')
  })

  test.fail('a link with the focus on a nested Claude Code agent shows its ancestors', async ({ page }) => {
    await installLocalPrefsMock(page, { 'activity:subagentsView': 'tree' })
    await openTab(page, `&center=${sid(301)}&focus=${aid(301, 2)}`)
    await expect(page.getByTestId('agent-tree-breadcrumb')).toHaveText(/^Session›Agent›Agent/)
  })
})

// ---------------------------------------------------------------------------
// H8: the Tree's keys and groups
// ---------------------------------------------------------------------------

test.describe('H8: the keys and the groups of the Tree', () => {
  test.beforeEach(async ({ page }) => {
    await installLocalPrefsMock(page, { 'activity:subagentsView': 'tree' })
    await openTab(page, `&center=${sid(302)}`)
  })

  test('the groups: "Unlinked" lists its 2 agents, and "Internal runs (4)" opens to exactly its 4 runs', async ({ page }) => {
    await expect(rows(page)).toHaveText([/^Session/, /Linked agent/, /^Unlinked/, /Stray agent 2/, /Stray agent 3/, /^Internal runs \(4\)/])
    await expect(treeRow(page, 'group:internal')).toHaveAttribute('aria-expanded', 'false')
    await treeRow(page, 'group:internal').getByRole('button').click()
    await expect(treeRow(page, 'group:internal')).toHaveAttribute('aria-expanded', 'true')
    await expect(rows(page)).toHaveCount(10)
    const runs = page.locator('[data-testid="agent-tree-row"][data-kind="internal"]')
    await expect(runs).toHaveText([/^Compaction/, /^Compaction/, /^Side question/, /^Side question/])
    expect(new Set(await runs.evaluateAll((els) => els.map((e) => e.getAttribute('aria-level'))))).toEqual(new Set(['2']))
  })

  test('the keys move, fold, and open; they change neither the URL nor the history', async ({ page }) => {
    const selected = page.locator('[data-testid="agent-tree-row"][aria-selected="true"]')
    const url = page.url()
    const length = await page.evaluate(() => history.length)
    await page.getByRole('tree').focus()
    for (const [key, want] of [
      ['j', /Linked agent/], ['k', /^Session/], ['ArrowDown', /Linked agent/], ['Control+n', /^Unlinked/], ['Control+p', /Linked agent/],
      ['ArrowUp', /^Session/], ['G', /^Internal runs/], ['g', /^Session/], ['End', /^Internal runs/], ['Home', /^Session/],
    ] as const) {
      await page.keyboard.press(key)
      await expect(selected, `after ${key}`).toHaveText(want)
    }
    // Left folds, Right unfolds, and Left on a child goes to the parent.
    await page.keyboard.press('ArrowLeft')
    await expect(treeRow(page, sid(302))).toHaveAttribute('aria-expanded', 'false')
    await expect(treeRow(page, aid(302, 1))).toHaveCount(0)
    await page.keyboard.press('ArrowRight')
    await expect(treeRow(page, aid(302, 1))).toBeVisible()
    await page.keyboard.press('j')
    await page.keyboard.press('ArrowLeft')
    await expect(selected).toHaveText(/^Session/)
    await expect(page.getByRole('tree')).toBeFocused()
    expect(page.url()).toBe(url)
    expect(await page.evaluate(() => history.length)).toBe(length)

    // Enter opens the selected node.
    await page.keyboard.press('End')
    await page.keyboard.press('ArrowRight')
    await page.keyboard.press('j')
    await expect(selected).toHaveText(/^Compaction/)
    await page.keyboard.press('Enter')
    await expect.poll(() => new URL(page.url()).pathname).toContain(`/conversations/${sid(302)}/agents/acompact-`)
    await expect(page.getByRole('heading', { level: 1, name: 'Compaction' })).toBeVisible()
  })

  test('the keys do nothing in an input', async ({ page }) => {
    const selected = page.locator('[data-testid="agent-tree-row"][aria-selected="true"]')
    const search = page.getByTestId('sidebar-title-search')
    await search.focus()
    await page.keyboard.press('j')
    await page.keyboard.press('ArrowDown')
    await expect(search).toHaveValue('j')
    await expect(selected).toHaveText(/^Session/)
  })
})

// ---------------------------------------------------------------------------
// H9: large sessions
// ---------------------------------------------------------------------------

test.describe('H9: large sessions', () => {
  test('295 agents: the Tree opens, and Tool calls sends one request, not 295', async ({ page, backend }) => {
    await openTab(page, `&center=${sid(200)}`)
    await expect(view(page, 'Tree')).toHaveAttribute('aria-pressed', 'true')
    await expect(rows(page)).toHaveCount(296)
    expect(backend.steps()).toEqual([])
    await toggle(page, 'Tool calls', true)
    await expect(calls(page).first()).toBeAttached()
    expect(backend.steps()).toHaveLength(1)
    expect(query(backend.steps()[0]).get('agent_id')).toBeNull()
  })

  for (const shown of ['Graph', 'Tree'] as const) {
    test(`14,485 calls in the ${shown}: the last page first, and a page replaces the page before it`, async ({ page }) => {
      await installLocalPrefsMock(page, { 'activity:subagentsView': shown.toLowerCase(), 'activity:showToolCalls': true })
      await openTab(page, `&center=${sid(303)}`)
      await expect(calls(page).last()).toContainText('ls step14485')
      const earlier = page.getByRole('button', { name: 'Earlier' })
      const later = page.getByRole('button', { name: 'Later' })
      await expect(later).toHaveCount(0)
      let first = 14_485
      for (let k = 0; k < 6; k++) {
        const n = await calls(page).count()
        expect(n).toBeLessThanOrEqual(200)
        first -= n
        await earlier.click()
        await expect(calls(page).last()).toContainText(`ls step${first}`)
      }
      await later.click()
      await expect(calls(page).first()).toContainText(`ls step${first + 1}`)
    })
  }

  test('a click on a call of a long agent opens the agent at that call', async ({ page }) => {
    await installLocalPrefsMock(page, { 'activity:showToolCalls': true })
    await openTab(page, `&center=${sid(201)}&focus=${aid(201, 1)}`)
    await expect(calls(page)).toHaveCount(50)
    const last = calls(page).last()
    await expect(last).toContainText('ls src/part425')
    const id = await last.getAttribute('data-tool-use-id')
    await last.click()
    await expectPath(page, `/conversations/${sid(201)}/agents/${aid(201, 1)}`)
    const call = page.locator(`#tool-${id}`)
    await expect(call).toHaveAttribute('data-tool-reveal', '')
    await expect(call).toBeInViewport()
  })
})

// ---------------------------------------------------------------------------
// CX6: Codex
// ---------------------------------------------------------------------------

test.describe('CX6: the subagents of a Codex session', () => {
  test('the Tree and the Graph, and a node opens the thread of the subagent', async ({ page }) => {
    await openTab(page, `&center=${codex('a0')}`)
    await expect(nodes(page)).toHaveCount(7)
    await expect(graphNode(page, codex('a5'))).toContainText('launched; completion not observed')
    await expect(page.locator('[data-testid="agent-graph-edge"][data-kind="forked"]')).toHaveCount(1)

    await view(page, 'Tree').click()
    await expect(rows(page)).toHaveCount(7)
    await expect(treeRow(page, codex('a1'))).toHaveAttribute('aria-level', '2')
    await expect(treeRow(page, codex('a2'))).toHaveAttribute('aria-level', '3')
    await expect(treeRow(page, codex('a3'))).toHaveText(/^Fork/)

    await treeRow(page, codex('a2')).getByRole('button', { name: 'Agent' }).click()
    await expectPath(page, `/conversations/${codex('a2')}`)
    // The thread's own breadcrumb goes up its root's tree.
    await expect(page.getByRole('navigation', { name: 'Breadcrumb' }).getByRole('link')).toHaveText(['Session', /./])
  })

  test('a subagent as the center shows the tree of its root, focused on itself', async ({ page }) => {
    await installLocalPrefsMock(page, { 'activity:subagentsView': 'tree' })
    await openTab(page, `&center=${codex('a1')}`)
    await expect(rows(page)).toHaveCount(2)
    await expect(rows(page).first()).toContainText('Find every caller of parse()')
  })

  // Product bug: without `focus` in the URL, SubagentsTab focuses a child center again, so nothing leaves the focus.
  test.fail('the breadcrumb of a subagent as the center leads to the whole tree', async ({ page }) => {
    await installLocalPrefsMock(page, { 'activity:subagentsView': 'tree' })
    await openTab(page, `&center=${codex('a1')}`)
    await page.getByTestId('agent-tree-breadcrumb').getByRole('button', { name: 'Session' }).click()
    await expect(treeRow(page, codex('a0'))).toBeVisible()
  })

  test('a review thread shows under its session (U-k)', async ({ page }) => {
    await openTab(page, `&center=${codex('b0')}`)
    await expect(graphNode(page, codex('b2'))).toHaveAccessibleName(/^Agent: review · Review the parser changes/)
    await goto(page, `/conversations/${codex('b2')}`)
    await expect(page.getByRole('heading', { level: 1, name: /^Review the parser changes/ })).toBeVisible()
  })
})

test('the same Graph from a Cowork session', async ({ page }) => {
  await openTab(page, '&center=46c0e000-0000-4000-8000-000000000002')
  await expect(nodes(page)).toHaveCount(3)
  await graphNode(page, aid(0xc02, 1)).click()
  await expect(page.getByText('fxcwinneragent')).toBeVisible()
})

test('"Show in Activity" on an agent page focuses the agent', async ({ page }) => {
  await goto(page, `/conversations/${sid(300)}/agents/${aid(300, 2)}`)
  await page.getByTestId('details-show-in-activity').last().click()
  await expectPath(page, '/activity')
  expect(params(page).get('focus')).toBe(aid(300, 2))
  await expect(graphNode(page, aid(300, 2))).toBeVisible()
  await expect(nodes(page)).toHaveCount(1)
})
