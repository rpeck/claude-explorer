import { test, expect, makeSummary, makeMessage, makeDetail, withNetRetry, waitForScrollQuiet, type MockBackendFn, type Page, type Route } from './fixtures'
import type { ConversationDetail, Message, SubagentGraph, SubagentNode } from '../src/lib/types'

/**
 * Issue #46 P1-17 (H3 parts): the agent route of a nested agent.
 *
 *   - The breadcrumb has one link per level, from the `?resolve=` graph:
 *     "Session › Agent A › Agent B".
 *   - A level opens its transcript at the call of the level below
 *     (`?tool=<toolUseId>`): the call shows, scrolled into view and
 *     highlighted, although Show Tools is off. The session's call sits deep
 *     in a long transcript, so the virtualizer must bring it in.
 *   - The invocation header shows the latest outcome and the coverage.
 *
 * The console gate of TESTING.md §5.15 runs for every test.
 */

const S = '11111111-1111-4111-8111-1111111111e1'
const A = 'a47f122549f03fce6'
const B = 'b1c2d3e4f5a6b7c8d'
const CALL_A = 'toolu_01AAAAAAAAAAAAAAAAAAAAAA'
const CALL_B = 'toolu_01BBBBBBBBBBBBBBBBBBBBBB'
const TITLE = 'Agent route: the session'

function turn(prefix: string, i: number): Message {
  return makeMessage({
    uuid: `${prefix}-t${i}`,
    sender: i % 2 ? 'assistant' : 'human',
    text: `${prefix} line ${i}`,
    content: [{ type: 'text', text: `${prefix} line ${i}\n\n${'Filler text. '.repeat(30)}` }],
  })
}

function callMessage(uuid: string, id: string, description: string): Message {
  return makeMessage({
    uuid,
    sender: 'assistant',
    text: '',
    content: [{ type: 'tool_use', id, name: 'Agent', input: { description, prompt: `Please ${description}` } }],
  })
}

const sessionMessages = [
  ...Array.from({ length: 50 }, (_, i) => turn('s', i)),
  callMessage('s-call', CALL_A, 'Agent A'),
  ...Array.from({ length: 10 }, (_, i) => turn('s', 50 + i)),
]
const aMessages = [turn('a', 0), callMessage('a-call', CALL_B, 'Agent B'), turn('a', 1)]
const bMessages = [turn('b', 0), turn('b', 1)]

const summary = makeSummary({ uuid: S, name: TITLE, source: 'CLAUDE_CODE', message_count: sessionMessages.length, project_path: '/home/fixture/agent-route' })
const sessionDetail = makeDetail(summary, sessionMessages)
const agentDetail = (id: string, description: string, messages: Message[], extra: Partial<ConversationDetail> = {}) =>
  makeDetail({ ...summary, name: description }, messages, { agent_id: id, agent_description: description, ...extra })

const usage = { total_tokens: 1200, tool_uses: 3, duration_ms: 4000, source: 'tool_result' as const }
const agentDetails: Record<string, ConversationDetail> = {
  [A]: agentDetail(A, 'Agent A', aMessages),
  [B]: agentDetail(B, 'Agent B', bMessages, {
    invocations: [
      { tool_use_id: CALL_B, prompt_id: null, kind: 'spawn', outcome: 'completed', usage },
      { tool_use_id: 'toolu_01CCCCCCCCCCCCCCCCCCCCCC', prompt_id: null, kind: 'message', outcome: 'killed', usage: null },
    ],
  }),
}

function node(id: string, description: string): SubagentNode {
  return {
    id,
    kind: 'agent',
    source: 'CLAUDE_CODE',
    locator: { session_uuid: S, agent_id: id, message_uuid: null },
    title: null,
    agent_type: 'general-purpose',
    description,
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
  }
}

const graph: SubagentGraph = {
  session_uuid: S,
  source: 'CLAUDE_CODE',
  agents: [node(A, 'Agent A'), node(B, 'Agent B')],
  workflows: [],
  edges: [
    { kind: 'spawned', source: S, target: A, tool_use_id: CALL_A, message_uuid: 's-call' },
    { kind: 'spawned', source: A, target: B, tool_use_id: CALL_B, message_uuid: 'a-call' },
  ],
  diagnostics: [],
}

async function setup(mockBackend: MockBackendFn) {
  await mockBackend({
    conversations: [summary],
    details: { [S]: sessionDetail },
    graphs: { [S]: graph },
    extraRoutes: async (p: Page) => {
      await p.route('**/api/conversations/*/subagents/*', (route: Route) => {
        const id = new URL(route.request().url()).pathname.split('/').pop()!
        return route.fulfill({ contentType: 'application/json', body: JSON.stringify(agentDetails[id]) })
      })
    },
  })
}

const breadcrumb = (page: Page) => page.getByRole('navigation', { name: 'Breadcrumb' })

test.describe('Agent route: breadcrumb and the way back (H3)', () => {
  test('a nested agent shows one link per level and its invocation header', async ({ page, mockBackend }) => {
    await setup(mockBackend)
    await withNetRetry(page, () => page.goto(`/conversations/${S}/agents/${B}`))
    const nav = breadcrumb(page)
    await expect(nav.getByRole('link')).toHaveText(['Session', 'Agent A'])
    await expect(nav).toContainText('Agent B')
    await expect(page.getByTestId('agent-route-outcome')).toHaveText('killed')
    await expect(page.getByTestId('agent-route-coverage')).toContainText('1 of 2 invocations report usage')
  })

  test('each level opens its transcript at the call, shown and highlighted with Show Tools off', async ({ page, mockBackend }) => {
    await setup(mockBackend)
    await withNetRetry(page, () => page.goto(`/conversations/${S}/agents/${B}`))
    await expect(page.getByTestId('header-show-tools-checkbox')).not.toBeChecked()

    await breadcrumb(page).getByRole('link', { name: 'Agent A' }).click()
    await expect(page).toHaveURL(new RegExp(`/conversations/${S}/agents/${A}\\?tool=${CALL_B}`))
    const callB = page.locator(`#tool-${CALL_B}`)
    await expect(callB).toHaveAttribute('data-tool-reveal', '')
    await expect(callB).toBeInViewport()

    await breadcrumb(page).getByRole('link', { name: 'Session' }).click()
    await expect(page.getByRole('heading', { level: 1, name: TITLE })).toBeVisible()
    const callA = page.locator(`#tool-${CALL_A}`)
    await expect(callA).toHaveAttribute('data-tool-reveal', '')
    await expect(page.locator('[data-message-uuid="s-call"]')).toHaveClass(/ring-yellow-400/)
    await waitForScrollQuiet(page)
    await expect(callA).toBeInViewport()
  })
})
