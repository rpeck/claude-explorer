import { test, expect, withNetRetry, makeSummary, makeDetail, type MockBackendFn } from './fixtures'
import type { Page, Route } from '@playwright/test'
import type { SubagentGraph, SubagentNode } from '../src/lib/types'

/**
 * Issue #46 P1-18 (coder's smoke spec): the Subagents tab's Tree in the real
 * app shell, on a mocked graph route (P1-13 comes later). Rows and groups,
 * keys and Enter, focus in the URL and Esc, and a Desktop center that sends
 * no graph request. The console gate of TESTING.md §5.15 runs (fixtures.ts).
 */

const S = '11111111-1111-4111-8111-111111111111'
const D = '99999999-9999-4999-8999-999999999999'
const FORK = '22222222-2222-4222-8222-222222222222'
const AGENT = 'a47f122549f03fce6'

function node(id: string, extra: Partial<SubagentNode>): SubagentNode {
  return {
    id,
    kind: 'agent',
    source: 'CLAUDE_CODE',
    locator: { session_uuid: S, agent_id: id, message_uuid: null },
    title: null,
    agent_type: null,
    description: null,
    model: null,
    internal_kind: null,
    caller_kind: 'session',
    caller_id: S,
    tool_use_id: null,
    link_quality: 'exact',
    link_candidates: [],
    invocations: [],
    started_at: null,
    last_write_at: null,
    evidence: 'complete',
    transcript_state: 'present',
    workflow_run_id: null,
    workflow_phase: null,
    ...extra,
  }
}

const GRAPH: SubagentGraph = {
  session_uuid: S,
  source: 'CLAUDE_CODE',
  agents: [
    node(AGENT, {
      agent_type: 'general-purpose',
      description: 'List the files',
      invocations: [{ tool_use_id: 'toolu_1', prompt_id: null, kind: 'spawn', outcome: 'launched', usage: null }],
    }),
    node('acompact-5f3a9c', { kind: 'internal', internal_kind: 'compact', link_quality: 'unresolved' }),
    node(FORK, { kind: 'fork', title: 'Try the other parser', locator: { session_uuid: FORK, agent_id: null, message_uuid: null } }),
  ],
  workflows: [],
  edges: [
    { kind: 'spawned', source: S, target: AGENT, tool_use_id: 'toolu_1', message_uuid: null },
    { kind: 'forked', source: S, target: FORK, tool_use_id: null, message_uuid: null },
  ],
  diagnostics: [],
}

async function setup(mockBackend: MockBackendFn, graphRequests: string[]) {
  const cc = makeSummary({ uuid: S, name: 'Refactor the parser', source: 'CLAUDE_CODE', project_path: '/home/fixture/parser', project_name: 'parser' })
  const desktop = makeSummary({ uuid: D, name: 'A Desktop chat', source: 'CLAUDE_AI' })
  await mockBackend({
    conversations: [cc, desktop],
    details: { [S]: makeDetail(cc, []), [D]: makeDetail(desktop, []) },
    extraRoutes: async (p: Page) => {
      await p.route('**/api/conversations/*/subagents/*', (route: Route) =>
        route.fulfill({ contentType: 'application/json', body: JSON.stringify({ ...makeDetail(cc, []), agent_id: AGENT }) }),
      )
      await p.route(
        (url) => /^\/api\/conversations\/[^/]+\/subagents$/.test(url.pathname),
        (route: Route) => {
          graphRequests.push(route.request().url())
          return route.fulfill({ contentType: 'application/json', body: JSON.stringify(GRAPH) })
        },
      )
    },
  })
}

const rows = (page: Page) => page.getByTestId('agent-tree-row')
/** The Graph is the default for 50 agents or fewer (R18, P1-19): pick the Tree. */
const chooseTree = (page: Page) => page.getByRole('button', { name: 'Tree', exact: true }).click()
const row = (page: Page, id: string) => page.locator(`[data-testid="agent-tree-row"][data-node-id="${id}"]`)

test.describe('Subagents tab: the Tree (P1-18)', () => {
  test('rows, the folded internal group, keys, and Enter opens the agent route', async ({ page, mockBackend }) => {
    const graphRequests: string[] = []
    await setup(mockBackend, graphRequests)
    await withNetRetry(page, () => page.goto(`/activity?tab=subagents&center=${S}`))
    await chooseTree(page)
    await expect(rows(page)).toHaveCount(4)
    await expect(row(page, AGENT)).toContainText('launched; completion not observed')
    await expect(row(page, FORK)).toContainText('Fork')
    await expect(row(page, 'group:internal')).toHaveText(/Internal runs \(1\)/)
    await expect(row(page, 'group:internal')).toHaveAttribute('aria-expanded', 'false')

    await page.getByRole('tree').focus()
    await page.keyboard.press('End')
    await page.keyboard.press('ArrowRight')
    await expect(row(page, 'acompact-5f3a9c')).toContainText('Compaction')
    await page.keyboard.press('Home')
    await page.keyboard.press('j')
    await expect(row(page, AGENT)).toHaveAttribute('aria-selected', 'true')
    await page.keyboard.press('Enter')
    await expect.poll(() => new URL(page.url()).pathname).toBe(`/conversations/${S}/agents/${AGENT}`)
  })

  test('Focus puts focus= in the URL, with a breadcrumb; Esc leaves it', async ({ page, mockBackend }) => {
    await setup(mockBackend, [])
    await withNetRetry(page, () => page.goto(`/activity?tab=subagents&center=${S}`))
    await chooseTree(page)
    await row(page, AGENT).click()
    await row(page, AGENT).getByRole('button', { name: 'Focus' }).click()
    await expect.poll(() => new URL(page.url()).searchParams.get('focus')).toBe(AGENT)
    await expect(page.getByTestId('agent-tree-breadcrumb')).toContainText('Session')
    await expect(rows(page)).toHaveCount(1)
    await page.getByRole('tree').focus()
    await page.keyboard.press('Escape')
    await expect.poll(() => new URL(page.url()).searchParams.get('focus')).toBeNull()
    await expect(rows(page)).toHaveCount(4)
  })

  test('AT3: a Desktop center shows the words and asks for no graph', async ({ page, mockBackend }) => {
    const graphRequests: string[] = []
    await setup(mockBackend, graphRequests)
    await withNetRetry(page, () => page.goto(`/activity?tab=subagents&center=${D}`))
    await expect(page.getByText('Activity is not available for this source')).toBeVisible()
    expect(graphRequests).toEqual([])
  })
})
