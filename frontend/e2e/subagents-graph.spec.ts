import { test, expect, withNetRetry, makeSummary, makeDetail, type MockBackendFn } from './fixtures'
import type { Page, Route } from '@playwright/test'
import type { SubagentGraph, SubagentNode } from '../src/lib/types'

/**
 * Issue #46 P1-19 (coder's smoke spec): the Subagents tab's Graph in the real
 * app shell, on a mocked graph route. The default view by agent count (R18),
 * keys and Enter, the fork edge, and P4: the time from a click on "Graph" to
 * 200 drawn agent nodes, on synthetic data. The console gate of TESTING.md
 * §5.15 runs (fixtures.ts).
 */

const S = '11111111-1111-4111-8111-111111111111'
const BIG = '33333333-3333-4333-8333-333333333333'
const FORK = '22222222-2222-4222-8222-222222222222'
const AGENT = 'a47f122549f03fce6'

function node(session: string, id: string, extra: Partial<SubagentNode>): SubagentNode {
  return {
    id,
    kind: 'agent',
    source: 'CLAUDE_CODE',
    locator: { session_uuid: session, agent_id: id, message_uuid: null },
    title: null,
    agent_type: 'general-purpose',
    description: null,
    model: null,
    internal_kind: null,
    caller_kind: 'session',
    caller_id: session,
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

const SMALL: SubagentGraph = {
  session_uuid: S,
  source: 'CLAUDE_CODE',
  agents: [
    node(S, AGENT, {
      description: 'List the files',
      invocations: [{ tool_use_id: 'toolu_1', prompt_id: null, kind: 'spawn', outcome: 'completed', usage: null }],
    }),
    node(S, FORK, { kind: 'fork', agent_type: null, title: 'Try the other parser', locator: { session_uuid: FORK, agent_id: null, message_uuid: null } }),
  ],
  workflows: [],
  edges: [
    { kind: 'spawned', source: S, target: AGENT, tool_use_id: 'toolu_1', message_uuid: null },
    { kind: 'forked', source: S, target: FORK, tool_use_id: null, message_uuid: null },
  ],
  diagnostics: [],
}

/** 200 agents, three levels: every 10th agent spawns the next nine. */
function bigGraph(): SubagentGraph {
  const id = (i: number) => `a${String(i).padStart(16, '0')}`
  const agents: SubagentNode[] = []
  const edges: SubagentGraph['edges'] = []
  for (let i = 0; i < 200; i++) {
    agents.push(
      node(BIG, id(i), {
        description: `Agent task ${i}`,
        invocations: [{ tool_use_id: `toolu_${i}`, prompt_id: null, kind: 'spawn', outcome: i % 3 ? 'completed' : 'launched', usage: null }],
      }),
    )
    edges.push({ kind: 'spawned', source: i % 10 === 0 ? BIG : id(i - (i % 10)), target: id(i), tool_use_id: `toolu_${i}`, message_uuid: null })
  }
  return { session_uuid: BIG, source: 'CLAUDE_CODE', agents, workflows: [], edges, diagnostics: [] }
}

async function setup(mockBackend: MockBackendFn) {
  const small = makeSummary({ uuid: S, name: 'Refactor the parser', source: 'CLAUDE_CODE', project_path: '/home/fixture/parser', project_name: 'parser' })
  const big = makeSummary({ uuid: BIG, name: 'A wide session', source: 'CLAUDE_CODE', project_path: '/home/fixture/parser', project_name: 'parser' })
  const graphs: Record<string, SubagentGraph> = { [S]: SMALL, [BIG]: bigGraph() }
  await mockBackend({
    conversations: [small, big],
    details: { [S]: makeDetail(small, []), [BIG]: makeDetail(big, []) },
    extraRoutes: async (p: Page) => {
      await p.route('**/api/conversations/*/subagents/*', (route: Route) =>
        route.fulfill({ contentType: 'application/json', body: JSON.stringify({ ...makeDetail(small, []), agent_id: AGENT }) }),
      )
      await p.route(
        (url) => /^\/api\/conversations\/[^/]+\/subagents$/.test(url.pathname),
        (route: Route) => route.fulfill({ contentType: 'application/json', body: JSON.stringify(graphs[route.request().url().split('/')[5].split('?')[0]]) }),
      )
    },
  })
}

const graphNode = (page: Page, id: string) => page.locator(`[data-testid="agent-graph-node"][data-node-id="${id}"]`)

test.describe('Subagents tab: the Graph (P1-19)', () => {
  test('the Graph is the default for 50 agents or fewer; keys and Enter open the agent route', async ({ page, mockBackend }) => {
    await setup(mockBackend)
    await withNetRetry(page, () => page.goto(`/activity?tab=subagents&center=${S}`))
    await expect(page.getByRole('button', { name: 'Graph', exact: true })).toHaveAttribute('aria-pressed', 'true')
    // Session, the agent, and the fork as its own node (no "Unlinked" frame).
    await expect(page.getByTestId('agent-graph-node')).toHaveCount(3)
    await expect(page.getByTestId('agent-graph-frame')).toHaveCount(0)
    await expect(graphNode(page, AGENT)).toHaveAccessibleName('Agent: general-purpose · List the files, completed')
    await expect(page.locator('[data-testid="agent-graph-edge"][data-kind="forked"]')).toHaveAttribute('stroke-dasharray', '8 4')
    await expect(graphNode(page, FORK).getByTestId('agent-graph-fork-icon')).toHaveCount(1)

    await graphNode(page, S).focus()
    await page.keyboard.press('j')
    await expect(graphNode(page, AGENT)).toBeFocused()
    await page.keyboard.press('Enter')
    await expect.poll(() => new URL(page.url()).pathname).toBe(`/conversations/${S}/agents/${AGENT}`)
  })

  test('P4: 200 agents open in the Tree; a click on Graph draws 200 nodes', async ({ page, mockBackend }) => {
    await setup(mockBackend)
    await withNetRetry(page, () => page.goto(`/activity?tab=subagents&center=${BIG}`))
    await expect(page.getByRole('button', { name: 'Tree', exact: true })).toHaveAttribute('aria-pressed', 'true')
    await expect(page.getByTestId('agent-tree-row')).toHaveCount(201)

    // In the page: click "Graph", then wait for 201 nodes and the next frame.
    const samples: number[] = []
    for (let run = 0; run < 5; run++) {
      const ms = await page.evaluate(
        () =>
          new Promise<number>((resolve) => {
            const t0 = performance.now()
            const done = () => requestAnimationFrame(() => resolve(performance.now() - t0))
            const obs = new MutationObserver(() => {
              if (document.querySelectorAll('[data-testid="agent-graph-node"]').length === 201) {
                obs.disconnect()
                done()
              }
            })
            obs.observe(document.body, { childList: true, subtree: true })
            const btn = [...document.querySelectorAll('button')].find((b) => b.textContent === 'Graph')
            btn?.click()
          }),
      )
      samples.push(ms)
      await expect(page.getByTestId('agent-graph-node')).toHaveCount(201)
      await page.getByRole('button', { name: 'Tree', exact: true }).click()
      await expect(page.getByTestId('agent-tree-row')).toHaveCount(201)
    }
    samples.sort((a, b) => a - b)
    console.log(`P4 browser: Graph of 200 agents, click to drawn, ms: ${samples.map((s) => s.toFixed(0)).join(', ')} (median ${samples[2].toFixed(0)})`)
  })
})
