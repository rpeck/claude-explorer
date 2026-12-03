import { test, expect, makeSummary, makeMessage, makeDetail, withNetRetry } from './fixtures'
import type { Locator, Page } from '@playwright/test'
import type { ConversationDetail, ConversationSummary, SubagentGraph } from '../src/lib/types'

/**
 * Issue #46 P1-17 (FK5, §9 H7): the history links in the Conversation Pane
 * header. They replace the Codex "Parent:" and "Forks and subagents:" rows
 * of N11 (one set of links for Claude Code and Codex, ui-words.md §4).
 *
 *   - A fork shows "Forked from" (data-testid="fork-of-row"); its source
 *     shows "Forks" (data-testid="forks-row"). Each link opens the other
 *     conversation, at the fork point when it is known.
 *   - A Codex subagent thread links to its parent through the breadcrumb,
 *     from its root's graph (`?resolve=`). The link opens the parent at the
 *     spawn call, which shows although Show Tools is off.
 *   - Claude Code gets the same fork rows, and "Continued from" / "Continued in".
 *
 * The console gate of TESTING.md §5.15 runs for every test.
 */

const ROOT = '019ac000-0000-7000-8000-0000000012a0'
const SUBAGENT = '019ac000-0000-7000-8000-0000000012c1'
const FORK = '019ac000-0000-7000-8000-0000000012c2'
const CC = '00000000-0000-4000-8000-0000000cd001'
const CC_FORK = '00000000-0000-4000-8000-0000000cd002'
const CC_NEXT = '00000000-0000-4000-8000-0000000cd003'

const TITLES: Record<string, string> = {
  [ROOT]: 'History: the root thread',
  [SUBAGENT]: 'History: Scout subagent',
  [FORK]: 'History: a fork that tries a new lexer',
  [CC]: 'History: a Claude Code session',
  [CC_FORK]: 'History: a Claude Code branch',
  [CC_NEXT]: 'History: the session after',
}

const FORK_POINT = `${ROOT}-m1`
const SPAWN_CALL = 'call_spawn_scout'

function summary(uuid: string, overrides: Partial<ConversationSummary> = {}): ConversationSummary {
  return makeSummary({
    uuid,
    name: TITLES[uuid],
    source: 'CODEX',
    model: 'gpt-5.6-codex',
    message_count: 2,
    human_message_count: 1,
    project_path: '/home/fixture/proj-history',
    project_name: 'proj-history',
    notices: [],
    ...overrides,
  })
}

function detailOf(s: ConversationSummary, overrides: Partial<ConversationDetail> = {}): ConversationDetail {
  const question = `Question in ${s.name}`
  return makeDetail(
    s,
    [
      makeMessage({ uuid: `${s.uuid}-m1`, sender: 'human', text: question, content: [{ type: 'text', text: question }] }),
      makeMessage({
        uuid: `${s.uuid}-m2`,
        sender: 'assistant',
        text: '',
        content: [
          {
            type: 'tool_use',
            id: s.uuid === ROOT ? SPAWN_CALL : `${s.uuid}-call`,
            name: 'spawn_agent',
            input: { message: 'Find the callers' },
          },
        ],
      }),
    ],
    overrides,
  )
}

const link = (uuid: string, message_uuid: string | null = null) => ({ uuid, title: TITLES[uuid], message_uuid })

const ccSummary = (uuid: string) => summary(uuid, { source: 'CLAUDE_CODE', model: 'claude-sonnet-4-6' })
const rows = [
  summary(ROOT),
  summary(SUBAGENT),
  summary(FORK, { is_archived: true }),
  ccSummary(CC),
  ccSummary(CC_FORK),
  ccSummary(CC_NEXT),
]

const details: Record<string, ConversationDetail> = {
  [ROOT]: detailOf(rows[0], { child_uuids: [SUBAGENT, FORK], forks: [link(FORK)] }),
  [SUBAGENT]: detailOf(rows[1], { parent_uuid: ROOT }),
  [FORK]: detailOf(rows[2], { parent_uuid: ROOT, fork_of: link(ROOT, FORK_POINT) }),
  [CC]: detailOf(rows[3], { forks: [link(CC_FORK)], continued_in: link(CC_NEXT) }),
  [CC_FORK]: detailOf(rows[4], { fork_of: link(CC, `${CC}-m1`) }),
  [CC_NEXT]: detailOf(rows[5], { continued_from: link(CC) }),
}

const codexGraph: SubagentGraph = {
  session_uuid: ROOT,
  source: 'CODEX',
  agents: [
    {
      id: SUBAGENT,
      kind: 'agent',
      source: 'CODEX',
      locator: { session_uuid: SUBAGENT, agent_id: null, message_uuid: null },
      title: TITLES[SUBAGENT],
      agent_type: null,
      description: null,
      model: null,
      internal_kind: null,
      caller_kind: 'session',
      caller_id: ROOT,
      tool_use_id: SPAWN_CALL,
      link_quality: 'exact',
      link_candidates: [],
      invocations: [],
      started_at: null,
      last_write_at: null,
      evidence: 'complete',
      transcript_state: 'present',
      workflow_run_id: null,
      workflow_phase: null,
    },
  ],
  workflows: [],
  edges: [{ kind: 'spawned', source: ROOT, target: SUBAGENT, tool_use_id: SPAWN_CALL, message_uuid: null }],
  diagnostics: [],
}

async function openConversation(page: Page, uuid: string): Promise<Locator> {
  await withNetRetry(page, () => page.goto(`/conversations/${uuid}`))
  return expectOpen(page, uuid)
}

async function expectOpen(page: Page, uuid: string): Promise<Locator> {
  const header = page.locator('header').first()
  await expect(header.getByRole('heading', { level: 1, name: TITLES[uuid] })).toBeVisible()
  return header
}

test.describe('History links in the header (FK5)', () => {
  test.beforeEach(async ({ mockBackend }) => {
    await mockBackend({ conversations: rows, details, graphs: { [SUBAGENT]: codexGraph } })
  })

  test('a Codex fork links to its source at the fork point, and the source links back', async ({ page }) => {
    const header = await openConversation(page, FORK)
    const forkOf = header.getByTestId('fork-of-row')
    await expect(forkOf).toContainText('Forked from')
    await forkOf.getByRole('link', { name: TITLES[ROOT] }).click()

    await expectOpen(page, ROOT)
    await expect(page.locator(`[data-message-uuid="${FORK_POINT}"]`)).toHaveClass(/ring-yellow-400/)
    const forks = header.getByTestId('forks-row')
    await expect(forks).toContainText('Forks')
    // FORK is archived: the link still shows and opens it.
    await forks.getByRole('link', { name: TITLES[FORK] }).click()
    await expect(page).toHaveURL(new RegExp(`/conversations/${FORK}$`))
    await expectOpen(page, FORK)
  })

  test('a Codex subagent thread links to its parent through the breadcrumb, at the spawn call', async ({ page }) => {
    const header = await openConversation(page, SUBAGENT)
    const nav = header.getByRole('navigation', { name: 'Breadcrumb' })
    await expect(nav).toContainText(TITLES[SUBAGENT])
    await nav.getByRole('link', { name: 'Session' }).click()

    await expectOpen(page, ROOT)
    // Show Tools is off; the call still shows, highlighted.
    await expect(page.getByTestId('header-show-tools-checkbox')).not.toBeChecked()
    const call = page.locator(`#tool-${SPAWN_CALL}`)
    await expect(call).toBeVisible()
    await expect(call).toHaveAttribute('data-tool-reveal', '')
    await expect(page.locator(`[data-message-uuid="${ROOT}-m2"]`)).toHaveClass(/ring-yellow-400/)
  })

  test('no Codex session shows the old "Parent:" or "Forks and subagents:" rows', async ({ page }) => {
    const header = await openConversation(page, ROOT)
    await expect(header.getByTestId('forks-row').getByRole('link')).toHaveText([TITLES[FORK]])
    await expect(header.getByText('Parent:')).toHaveCount(0)
    await expect(header.getByText('Forks and subagents:')).toHaveCount(0)
  })

  test('Claude Code: "Forks", "Forked from", "Continued in", and "Continued from" link both ways', async ({ page }) => {
    const header = await openConversation(page, CC)
    await header.getByTestId('forks-row').getByRole('link', { name: TITLES[CC_FORK] }).click()
    await expectOpen(page, CC_FORK)
    await header.getByTestId('fork-of-row').getByRole('link', { name: TITLES[CC] }).click()
    await expectOpen(page, CC)

    await header.getByTestId('continued-in-row').getByRole('link', { name: TITLES[CC_NEXT] }).click()
    await expectOpen(page, CC_NEXT)
    await expect(header.getByTestId('continued-from-row')).toContainText('Continued from')
    await header.getByTestId('continued-from-row').getByRole('link', { name: TITLES[CC] }).click()
    await expectOpen(page, CC)
  })
})
