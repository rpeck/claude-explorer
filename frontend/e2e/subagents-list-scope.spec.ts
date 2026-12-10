import { test, expect, withNetRetry, makeSummary, makeDetail, type MockBackendFn } from './fixtures'
import type { Page, Route } from '@playwright/test'
import type { ConversationSummary, SubagentGraph } from '../src/lib/types'

/**
 * Issue #46 P1-21 (coder's smoke spec): the Subagents tab's list scope in the
 * real app shell, on synthetic data. No graph request on open; one expanded
 * session; the scope switch; and P5: 3,100 sessions with "Last:" set to
 * Forever, in the Tree and the Graph (mounted elements, render time, heap,
 * and the time from a sidebar keystroke to the updated list scope). The
 * console gate of TESTING.md §5.15 runs (fixtures.ts).
 */

const N = 3100
const uuid = (i: number) => `00000000-0000-4000-8000-${String(i).padStart(12, '0')}`
const AGENT = 'a47f122549f03fce6'

function sessions(): ConversationSummary[] {
  return Array.from({ length: N }, (_, i) =>
    makeSummary({
      uuid: uuid(i),
      name: `Session ${i} ${i % 2 ? 'parser' : 'deploy'}`,
      source: 'CLAUDE_CODE',
      project_path: `/home/fixture/p${i % 40}`,
      project_name: `p${i % 40}`,
      updated_at: new Date(Date.UTC(2026, 10, 30) - i * 60_000).toISOString(),
      subagent_count: i % 5 === 0 ? 3 : 0,
      internal_run_count: i % 50 === 0 ? 1 : 0,
    }),
  )
}

function graphOf(session: string): SubagentGraph {
  return {
    session_uuid: session,
    source: 'CLAUDE_CODE',
    agents: [
      {
        id: AGENT,
        kind: 'agent',
        source: 'CLAUDE_CODE',
        locator: { session_uuid: session, agent_id: AGENT, message_uuid: null },
        title: null,
        agent_type: 'general-purpose',
        description: 'List the files',
        model: null,
        internal_kind: null,
        caller_kind: 'session',
        caller_id: session,
        tool_use_id: 'toolu_1',
        link_quality: 'exact',
        link_candidates: [],
        invocations: [{ tool_use_id: 'toolu_1', prompt_id: null, kind: 'spawn', outcome: 'completed', usage: null }],
        started_at: null,
        last_write_at: null,
        evidence: 'complete',
        transcript_state: 'present',
        workflow_run_id: null,
        workflow_phase: null,
      },
    ],
    workflows: [],
    edges: [{ kind: 'spawned', source: session, target: AGENT, tool_use_id: 'toolu_1', message_uuid: null }],
    diagnostics: [],
  }
}

async function setup(mockBackend: MockBackendFn, graphRequests: string[]) {
  const list = sessions()
  await mockBackend({
    conversations: list,
    details: { [uuid(0)]: makeDetail(list[0], []) },
    extraRoutes: async (p: Page) => {
      await p.route(
        (url) => /^\/api\/conversations\/[^/]+\/subagents$/.test(url.pathname),
        (route: Route) => {
          const id = new URL(route.request().url()).pathname.split('/')[3]
          graphRequests.push(id)
          return route.fulfill({ contentType: 'application/json', body: JSON.stringify(graphOf(id)) })
        },
      )
    },
  })
}

const row = (page: Page, i: number) => page.locator(`[data-testid="list-activity-session"][data-uuid="${uuid(i)}"]`)

test.describe('Subagents tab: the list scope (P1-21)', () => {
  test('no graph request on open; one expanded session; the scope switch', async ({ page, mockBackend }) => {
    const graphRequests: string[] = []
    await setup(mockBackend, graphRequests)
    await withNetRetry(page, () => page.goto('/activity?tab=subagents'))
    await expect(page.getByTestId('list-activity-session')).toHaveCount(50)
    await expect(page.getByTestId('list-activity-totals')).toHaveText(
      `${N} sessions · ${N / 5} with subagent transcripts · ${(N / 5) * 3} subagents · ${N / 50} internal runs`,
    )
    await expect(page.getByRole('button', { name: 'This session' })).toBeDisabled()
    expect(graphRequests).toEqual([])

    await row(page, 0).click()
    // R18: 50 agents or fewer and no saved view, so the expanded session opens in the Graph.
    await expect(page.getByRole('button', { name: 'Graph', exact: true })).toHaveAttribute('aria-pressed', 'true')
    await page.getByRole('button', { name: 'Tree', exact: true }).click()
    await expect(page.getByTestId('list-activity-expanded').getByRole('tree')).toBeVisible()
    await row(page, 1).click()
    await expect(page.getByTestId('list-activity-expanded')).toHaveCount(1)
    await expect(page.getByTestId('list-activity-expanded')).toHaveAttribute('data-uuid', uuid(1))
    expect(graphRequests).toEqual([uuid(0), uuid(1)])

    // Focus from the list scope opens the session scope, focused.
    const agentRow = page.locator(`[data-testid="list-activity-expanded"] [data-testid="agent-tree-row"][data-node-id="${AGENT}"]`)
    await agentRow.click()
    await agentRow.getByRole('button', { name: 'Focus' }).click()
    await expect.poll(() => new URL(page.url()).searchParams.get('focus')).toBe(AGENT)
    expect(new URL(page.url()).searchParams.get('scope')).toBeNull()
    // The URL changes before React draws the session scope; in the list scope, "This list" does nothing.
    await expect(page.getByTestId('subagents-tab')).toHaveAttribute('data-scope', 'session')
    await page.getByRole('button', { name: 'This list' }).click()
    await expect.poll(() => new URL(page.url()).searchParams.get('scope')).toBe('list')
    expect(new URL(page.url()).searchParams.get('focus')).toBeNull()
  })

  test('P5: 3,100 sessions, Tree and Graph', async ({ page, mockBackend }) => {
    const graphRequests: string[] = []
    await setup(mockBackend, graphRequests)
    await withNetRetry(page, () => page.goto('/activity?tab=subagents'))
    await expect(page.getByTestId('list-activity-session')).toHaveCount(50)

    const measure = (view: 'Tree' | 'Graph') =>
      page.evaluate(
        (name) =>
          new Promise<{ ms: number; tab: number; doc: number }>((resolve) => {
            const t0 = performance.now()
            const done = () =>
              requestAnimationFrame(() =>
                resolve({
                  ms: performance.now() - t0,
                  tab: document.querySelectorAll('[data-testid="subagents-tab"] *').length,
                  doc: document.getElementsByTagName('*').length,
                }),
              )
            const want = name.toLowerCase()
            const obs = new MutationObserver(() => {
              const box = document.querySelector('[data-testid="list-activity-sessions"]')
              if (box?.getAttribute('data-view') === want && box.querySelectorAll('[data-testid="list-activity-session"]').length === 50) {
                obs.disconnect()
                done()
              }
            })
            obs.observe(document.body, { childList: true, subtree: true, attributes: true })
            const btn = [...document.querySelectorAll('button')].find((b) => b.textContent === name)
            btn?.click()
          }),
        view,
      )

    const results: Record<string, { ms: number[]; tab: number; doc: number }> = { Tree: { ms: [], tab: 0, doc: 0 }, Graph: { ms: [], tab: 0, doc: 0 } }
    for (let run = 0; run < 5; run++) {
      for (const view of ['Graph', 'Tree'] as const) {
        const r = await measure(view)
        results[view].ms.push(r.ms)
        results[view].tab = r.tab
        results[view].doc = r.doc
      }
    }
    // A keystroke in the sidebar search re-filters 3,100 sessions; the list scope follows.
    const search = page.getByPlaceholder('Search titles and projects')
    const keyMs: number[] = []
    for (const q of ['parser', '']) {
      const ms = await page.evaluate(
        (next) =>
          new Promise<number>((resolve) => {
            const input = document.querySelector<HTMLInputElement>('input[placeholder="Search titles and projects"]')
            const totals = () => document.querySelector('[data-testid="list-activity-totals"]')?.textContent ?? ''
            const before = totals()
            const t0 = performance.now()
            const obs = new MutationObserver(() => {
              if (totals() !== before) {
                obs.disconnect()
                requestAnimationFrame(() => resolve(performance.now() - t0))
              }
            })
            obs.observe(document.body, { childList: true, subtree: true, characterData: true })
            const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set
            setter?.call(input, next)
            input?.dispatchEvent(new Event('input', { bubbles: true }))
          }),
        q,
      )
      keyMs.push(ms)
    }
    await expect(search).toHaveValue('')
    const heap = await page.evaluate(() => (performance as unknown as { memory?: { usedJSHeapSize: number } }).memory?.usedJSHeapSize ?? 0)
    expect(graphRequests).toEqual([])
    const med = (xs: number[]) => [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)]
    for (const view of ['Tree', 'Graph'] as const) {
      const r = results[view]
      console.log(
        `P5 browser: ${view}, ${N} sessions, click to 50 drawn roots, ms: ${r.ms.map((s) => s.toFixed(0)).join(', ')} (median ${med(r.ms).toFixed(0)}); elements in the tab ${r.tab}, in the page ${r.doc}`,
      )
    }
    console.log(`P5 browser: sidebar keystroke to updated totals, ms: ${keyMs.map((s) => s.toFixed(0)).join(', ')}; JS heap ${(heap / 2 ** 20).toFixed(1)} MiB`)
    // Pages hold 50 roots, so the tab stays small whatever the list size.
    expect(results.Tree.tab).toBeLessThan(2000)
    expect(results.Graph.tab).toBeLessThan(2000)
  })
})
