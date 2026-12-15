/**
 * Issue #46 P1-33: nested agents under their caller, in the Subagents tab
 * (UX.md §23, "What the tree holds": "A nested agent sits under its caller").
 *
 * - With a `focus` in the URL, the tab asks `?resolve=<focus>`, in both views.
 * - The tree does not depend on the pages that were opened before, or on their
 *   order. A `?resolve=` answer may add a link; no later answer takes it away.
 * - An agent of an older Claude Code, whose caller no answer has named, sits
 *   in "Unlinked", and does not look like an error.
 *
 * The real ActivityPage and ConversationPage (agent route) share one query
 * client. The graph route is a mock without memory, as the backend is: a
 * `?resolve=` answers only with what the transcripts of that agent and of its
 * callers hold, an unknown one is 404 (store.subagent_graph).
 *
 * The session: it started ALPHA and ECHO. ALPHA started BRAVO, and BRAVO's
 * meta names ALPHA: the plain graph has that edge, without a call. ECHO
 * started DELTA, and no meta says so: only `?resolve=DELTA` or `?resolve=ECHO`
 * gives that edge.
 */
import { useEffect } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient } from '@tanstack/react-query'
import { Route, Routes, useNavigate } from 'react-router'
import { http, HttpResponse } from 'msw'
import { server } from '../mocks/server'
import { invalidateAfterFetch } from '@/lib/queryClient'
import { FetchPipelineProvider } from '@/contexts/FetchPipelineContext'
import { ActivityPage } from '@/components/messages/ActivityPage'
import { ConversationPage } from '@/routes/ConversationPage'
import type { SubagentEdge, SubagentGraph, SubagentNode } from '@/lib/types'
import { agentDetail, detail, serve, sessionMessages } from '../agentRoute/harness'
import {
  Providers,
  SESSION,
  edge,
  edgesOf,
  graphNode,
  graphNodes,
  graphOf,
  inv,
  localStore,
  node,
  ownText,
  parentRow,
  rowOf,
  rows,
} from '../agentGraph/harness'

const ALPHA = 'a4600000000000001'
const BRAVO = 'a4600000000000002'
const ECHO = 'a4600000000000003'
const DELTA = 'a4600000000000004'
const UNLINKED_GROUP = 'group:unlinked'

type View = 'tree' | 'graph'
const VIEWS: View[] = ['tree', 'graph']

// ---------------------------------------------------------------- the graph route

const spawned = (source: string, target: string, tool: string | null): SubagentEdge => ({
  ...edge('spawned', source, target),
  tool_use_id: tool,
})

/** The answer for `resolve` (null: the plain graph). `deltaLinks` false: no answer finds DELTA's caller. */
function answer(resolve: string | null, deltaLinks = true): SubagentGraph {
  const bravoRead = resolve === BRAVO || resolve === ALPHA
  const deltaRead = deltaLinks && (resolve === DELTA || resolve === ECHO)
  const partial: Partial<SubagentNode> = { evidence: 'partial', link_quality: 'unresolved' }
  return graphOf(
    [
      node(ALPHA, { description: 'Alpha task', tool_use_id: 'toolu_alpha', invocations: [inv('completed')] }),
      node(BRAVO, {
        description: 'Bravo task',
        caller_kind: 'agent',
        caller_id: ALPHA,
        ...(bravoRead ? { tool_use_id: 'toolu_bravo', invocations: [inv('completed')] } : partial),
      }),
      node(ECHO, { description: 'Echo task', tool_use_id: 'toolu_echo', invocations: [inv('completed')] }),
      node(DELTA, {
        description: 'Delta task',
        ...(deltaRead
          ? { caller_kind: 'agent', caller_id: ECHO, tool_use_id: 'toolu_delta', invocations: [inv('completed')] }
          : { ...partial, caller_kind: 'unknown', caller_id: null }),
      }),
    ],
    [
      spawned(SESSION, ALPHA, 'toolu_alpha'),
      spawned(SESSION, ECHO, 'toolu_echo'),
      spawned(ALPHA, BRAVO, bravoRead ? 'toolu_bravo' : null),
      ...(deltaRead ? [spawned(ECHO, DELTA, 'toolu_delta')] : []),
    ],
  )
}

/** Serve the app; returns the `resolve` value of each graph request (null: the plain graph). */
function serveNested(view: View, graphs: (resolve: string | null) => SubagentGraph = answer): (string | null)[] {
  serve({
    conversations: [detail({ messages: sessionMessages() })],
    agents: [ALPHA, BRAVO, ECHO, DELTA].map((id) => agentDetail(id)),
  })
  const key = 'activity:subagentsView'
  const prefs: Record<string, unknown> = { [key]: view }
  localStore.set(key, JSON.stringify(view))
  const asked: (string | null)[] = []
  server.use(
    http.get('/api/preferences', () => HttpResponse.json({ version: 1, data: prefs })),
    http.get('/api/conversations/:uuid/subagents', ({ request }) => {
      const resolve = new URL(request.url).searchParams.get('resolve')
      asked.push(resolve)
      const graph = graphs(resolve)
      const known = resolve === null || resolve === SESSION || graph.agents.some((a) => a.id === resolve)
      return known ? HttpResponse.json(graph) : HttpResponse.json({ detail: 'not found' }, { status: 404 })
    }),
  )
  return asked
}

// ---------------------------------------------------------------- the app

let navigate: (url: string) => void = () => {}
function Nav() {
  const go = useNavigate()
  useEffect(() => {
    navigate = (url) => void go(url)
  }, [go])
  return null
}

/**
 * The app, on a page of its own first. `staleTime` 0: every visit asks the
 * graph route again; Infinity: the cached answers stay.
 */
function startApp(staleTime = 0): QueryClient {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, staleTime } } })
  render(
    <Providers qc={qc} url="/start">
      <FetchPipelineProvider>
        <Nav />
        <Routes>
          <Route path="/activity" element={<ActivityPage />} />
          <Route path="/conversations/:uuid" element={<ConversationPage />} />
          <Route path="/conversations/:uuid/agents/:agentId" element={<ConversationPage />} />
          <Route path="*" element={null} />
        </Routes>
      </FetchPipelineProvider>
    </Providers>,
  )
  return qc
}

/** No request is open, so the page shows its last answer. */
const quiet = (qc: QueryClient) => waitFor(() => expect(qc.isFetching()).toBe(0), { timeout: 3000 })

const loadedTab = () => document.querySelector('[data-testid="agent-tree"], [data-testid="agent-graph"]')

/** One step of the user: the tab, the tab with a focus, or the page of an agent. */
type Visit = 'tab' | `focus ${string}` | `page ${string}`

async function visit(qc: QueryClient, where: Visit) {
  const [kind, id] = where.split(' ')
  act(() => navigate('/start')) // the next page mounts anew
  if (kind === 'page') {
    act(() => navigate(`/conversations/${SESSION}/agents/${id}`))
    await screen.findByText(`Prompt of ${id}`, {}, { timeout: 3000 })
    await screen.findByTestId('agent-breadcrumb')
  } else {
    act(() => navigate(`/activity?tab=subagents&center=${SESSION}${id ? `&focus=${id}` : ''}`))
    await waitFor(() => expect(loadedTab()).not.toBeNull(), { timeout: 3000 })
  }
  await quiet(qc)
}

/** The Tree: `{node id: the id of the row above it}`. */
function placement(): Record<string, string | null> {
  return Object.fromEntries(
    rows().flatMap((r) => {
      const id = r.getAttribute('data-node-id')
      return id && id !== SESSION ? [[id, parentRow(r)?.getAttribute('data-node-id') ?? null]] : []
    }),
  )
}

const ALL_LINKED = { [ALPHA]: SESSION, [BRAVO]: ALPHA, [ECHO]: SESSION, [DELTA]: ECHO }

/** Each agent under its caller, and no "Unlinked". */
function expectAllLinked(view: View) {
  if (view === 'tree') {
    expect(placement()).toEqual(ALL_LINKED)
    return
  }
  expect(graphNodes().map((n) => n.getAttribute('data-node-id')).sort()).toEqual([SESSION, ALPHA, BRAVO, ECHO, DELTA].sort())
  expect(edgesOf('spawned')).toHaveLength(4)
}

/** The words of the focus breadcrumb's ancestors, root first. */
function focusPath(): string[] {
  const nav = screen.getByRole('navigation', { name: 'Focus path' })
  return within(nav)
    .getAllByRole('button')
    .map((b) => b.textContent ?? '')
    .filter((t) => t !== 'Show calls')
}

const tabText = () => screen.getByTestId('subagents-tab').textContent ?? ''

/** Nothing on the tab reads or looks like a problem. */
function expectNoError() {
  const tab = screen.getByTestId('subagents-tab')
  expect(within(tab).queryByRole('alert')).toBeNull()
  expect(tabText()).not.toMatch(/error|fail|could not|missing|not on disk|unknown|invalid|warning|unavailable/i)
  const el = rowOf(DELTA) ?? graphNode(DELTA)
  expect(el).toBeTruthy()
  const classes = [el!, ...el!.querySelectorAll('*')].map((e) => e.getAttribute('class') ?? '').join(' ')
  expect(classes).not.toMatch(/-(red|amber|yellow|orange)-/)
}

beforeEach(() => localStore.clear())
afterEach(() => vi.restoreAllMocks())

// ---------------------------------------------------------------- the focus

describe.each(VIEWS)('46 P1-33: the tab with a focus (%s)', (view) => {
  // Fails today: the tab asks for the plain graph only.
  it.each([
    ['a nested agent', BRAVO],
    ['an agent with no known caller', DELTA],
    ['an agent of the session', ALPHA],
  ])('asks ?resolve=<focus> for %s', async (_what, id) => {
    const asked = serveNested(view)
    const qc = startApp()
    await visit(qc, `focus ${id}`)
    expect(asked).toContain(id)
  })

  // Fails today: "Session › Unlinked › Agent".
  it('shows "Session › Agent › Agent" for an agent whose caller only ?resolve= finds', async () => {
    serveNested(view)
    const qc = startApp()
    await visit(qc, `focus ${DELTA}`)
    expect(focusPath()).toEqual(['Session', 'Agent'])
  })

  // Guard.
  it('shows "Session › Agent › Agent" for an agent whose meta names its parent', async () => {
    serveNested(view)
    const qc = startApp()
    await visit(qc, `focus ${BRAVO}`)
    expect(focusPath()).toEqual(['Session', 'Agent'])
  })

  // Guard: the route answers 404 to a ?resolve= of a node that the graph does not have.
  it('an unknown focus shows "No subagent <id> in this session", not a load error', async () => {
    const id = 'a46000000000000ff'
    serveNested(view)
    const qc = startApp()
    await visit(qc, `focus ${id}`)
    expect(tabText()).toContain(`No subagent ${id} in this session`)
    expect(tabText()).not.toContain('Could not load')
  })

  // Guard: the plain graph reads no transcript, and the tab keeps that cost.
  it('asks for the plain graph only, without a focus', async () => {
    const asked = serveNested(view)
    const qc = startApp()
    await visit(qc, 'tab')
    expect(new Set(asked)).toEqual(new Set([null]))
  })
})

describe('46 P1-33: a click on Focus and on Session', () => {
  // Fails today: nothing asks ?resolve=.
  it('links the agent, and leaving the focus keeps the link', async () => {
    serveNested('tree')
    const qc = startApp()
    await visit(qc, 'tab')
    expect(placement()[DELTA]).toBe(UNLINKED_GROUP)
    fireEvent.click(rowOf(DELTA)!)
    fireEvent.click(await screen.findByTestId('agent-tree-focus'))
    await screen.findByRole('navigation', { name: 'Focus path' })
    await quiet(qc)
    expect(focusPath()).toEqual(['Session', 'Agent'])
    fireEvent.click(within(screen.getByRole('navigation', { name: 'Focus path' })).getByRole('button', { name: 'Session' }))
    await waitFor(() => expect(screen.queryByRole('navigation', { name: 'Focus path' })).toBeNull())
    await quiet(qc)
    expectAllLinked('tree')
  })
})

// ---------------------------------------------------------------- the pages opened before

const ORDERS: Visit[][] = [
  ['tab', `page ${DELTA}`, 'tab'],
  [`page ${DELTA}`, 'tab'],
  ['tab', `page ${DELTA}`, `page ${BRAVO}`, 'tab'],
  ['tab', `page ${BRAVO}`, `page ${DELTA}`, 'tab'],
  [`page ${ECHO}`, `page ${ALPHA}`, 'tab'],
  [`focus ${DELTA}`, 'tab'],
  ['tab', `focus ${DELTA}`, `focus ${BRAVO}`, 'tab'],
]
const NAMES: Record<string, string> = { [ALPHA]: 'alpha', [BRAVO]: 'bravo', [ECHO]: 'echo', [DELTA]: 'delta' }
const named = (order: Visit[]) => order.map((v) => v.replace(/a46\d+/, (id) => NAMES[id])).join(', ')

describe.each(VIEWS)('46 P1-33: the pages opened before do not change the tree (%s)', (view) => {
  // Guard: the edge of the plain graph is there whatever was open.
  it.each(
    (
      [['tab'], ['tab', `page ${BRAVO}`, 'tab'], [`page ${BRAVO}`, 'tab'], [`page ${ALPHA}`, `page ${BRAVO}`, 'tab']] as Visit[][]
    ).map((o) => [named(o), o] as const),
  )('an agent whose meta names its parent is under it: %s', async (_name, order) => {
    serveNested(view)
    const qc = startApp()
    for (const v of order) await visit(qc, v)
    if (view === 'tree') expect(placement()[BRAVO]).toBe(ALPHA)
    else expect(edgesOf('spawned')).toHaveLength(3) // ALPHA, ECHO, and BRAVO; DELTA is not linked
  })

  // Fails today: the plain graph that the tab asks for again takes DELTA's link away, and the
  // tab's own focus gives none.
  it.each(ORDERS.map((o) => [named(o), o] as const))('each link that an answer gave stays: %s', async (_name, order) => {
    serveNested(view)
    const qc = startApp()
    for (const v of order) await visit(qc, v)
    expectAllLinked(view)
  })

  // Fails today: the answer for BRAVO's page replaces the one for DELTA's.
  it("the cached answer for another agent's page does not replace a link", async () => {
    serveNested(view)
    const qc = startApp(Infinity)
    for (const v of ['tab', `page ${DELTA}`, `page ${BRAVO}`, 'tab'] as Visit[]) await visit(qc, v)
    expectAllLinked(view)
  })

  // Fails today: the plain graph that a Refresh asks for replaces the one with the link.
  it('a Refresh keeps the link while the tab is open', async () => {
    const asked = serveNested(view)
    const qc = startApp(Infinity)
    await visit(qc, 'tab')
    await visit(qc, `page ${DELTA}`)
    await visit(qc, 'tab')
    expectAllLinked(view) // holds today: the one answer is still there
    const before = asked.length
    await act(() => invalidateAfterFetch(qc))
    await quiet(qc)
    expect(asked.length).toBeGreaterThan(before)
    expectAllLinked(view)
  })
})

describe('46 P1-33: the order of two agent pages', () => {
  // Fails today: the last page decides which agent has its call, its outcome, and its place.
  it('gives the same rows, with the same words', async () => {
    const shown: Record<string, string>[] = []
    for (const order of [[BRAVO, DELTA], [DELTA, BRAVO]]) {
      cleanup()
      serveNested('tree')
      const qc = startApp(Infinity)
      for (const id of order) await visit(qc, `page ${id}`)
      await visit(qc, 'tab')
      const above = placement()
      shown.push(
        Object.fromEntries(
          rows().map((r) => {
            const id = r.getAttribute('data-node-id') ?? ''
            return [id, `under ${above[id]}: ${ownText(r)}`]
          }),
        ),
      )
    }
    expect(Object.keys(shown[0])).toContain(DELTA)
    expect(shown[0]).toEqual(shown[1])
  })
})

// ---------------------------------------------------------------- older Claude Code

describe.each(VIEWS)('46 P1-33: an agent whose caller no answer names (%s)', (view) => {
  // Guard.
  it('is in "Unlinked" and does not look like an error', async () => {
    serveNested(view)
    const qc = startApp()
    await visit(qc, 'tab')
    if (view === 'tree') expect(placement()).toEqual({ ...ALL_LINKED, [DELTA]: UNLINKED_GROUP, [UNLINKED_GROUP]: null })
    else {
      expect(graphNode(UNLINKED_GROUP)).toBeTruthy()
      expect(graphNode(DELTA)).toBeTruthy()
    }
    expectNoError()
  })

  // Guard: a focus whose ?resolve= finds no caller.
  it('in focus shows "Session › Unlinked › Agent", and does not look like an error', async () => {
    serveNested(view, (resolve) => answer(resolve, false))
    const qc = startApp()
    await visit(qc, `focus ${DELTA}`)
    expect(focusPath()).toEqual(['Session', 'Unlinked'])
    expectNoError()
  })
})

// ---------------------------------------------------------------- an invalid parent

describe('46 P1-33: a caller_id without an edge', () => {
  // Guard: the backend gives no edge for these; the tab draws none either.
  it('that names itself, no agent, or a cycle leaves the agent in "Unlinked"', async () => {
    const callers = { [ALPHA]: ALPHA, [BRAVO]: 'a46000000000000ff', [ECHO]: DELTA, [DELTA]: ECHO }
    const agents = Object.entries(callers).map(([id, caller]) =>
      node(id, { caller_kind: 'agent', caller_id: caller, evidence: 'partial', link_quality: 'unresolved' }),
    )
    serveNested('tree', () => graphOf(agents, []))
    const qc = startApp()
    await visit(qc, 'tab')
    expect(placement()).toEqual({
      ...Object.fromEntries(agents.map((a) => [a.id, UNLINKED_GROUP])),
      [UNLINKED_GROUP]: null,
    })
  })
})
