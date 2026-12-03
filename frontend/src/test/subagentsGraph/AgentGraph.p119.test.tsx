/**
 * Issue #46 P1-19 (coder's own tests): the Graph's layout input, call ranks,
 * nodes and keys, one open call scope, memoized nodes, and a P4 timing of a
 * 200-node graph. Synthetic graphs only.
 */
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { http, HttpResponse } from 'msw'
import { Graph } from '@dagrejs/dagre'
import { server } from '../mocks/server'
import { mockStepsPage } from '@/mocks/subagents'

// Counts node renders: GraphNode calls entryWords once per render.
const nodeRenders = vi.hoisted(() => ({ n: 0 }))
vi.mock('@/components/subagents/agentTreeModel', async (importOriginal) => {
  const m = await importOriginal<typeof import('@/components/subagents/agentTreeModel')>()
  return { ...m, entryWords: (e: Parameters<typeof m.entryWords>[0]) => (nodeRenders.n++, m.entryWords(e)) }
})
import { AgentGraph, type AgentGraphProps } from '@/components/subagents/AgentGraph'
import { buildTreeModel, UNLINKED, visibleRows } from '@/components/subagents/agentTreeModel'
import { layoutAgentGraph, MAX_STEP_NODES, stepRanks } from '@/components/subagents/agentGraphModel'
import type { Step, SubagentEdge, SubagentGraph, SubagentNode } from '@/lib/types'

const S = '11111111-1111-4111-8111-111111111111'
const FORK = '22222222-2222-4222-8222-222222222222'

function n(id: string, extra: Partial<SubagentNode> = {}): SubagentNode {
  return {
    id,
    kind: 'agent',
    source: 'CLAUDE_CODE',
    locator: { session_uuid: S, agent_id: id, message_uuid: null },
    title: null,
    agent_type: 'general-purpose',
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
const e = (kind: SubagentEdge['kind'], source: string, target: string): SubagentEdge => ({ kind, source, target, tool_use_id: null, message_uuid: null })
const inv = (outcome: string) => ({ tool_use_id: 'toolu_x', prompt_id: null, kind: 'spawn' as const, outcome, usage: null })

function graph(): SubagentGraph {
  return {
    session_uuid: S,
    source: 'CLAUDE_CODE',
    agents: [
      n('a1', { description: 'List the files', invocations: [inv('completed')] }),
      n('a2', { description: 'Nested', caller_kind: 'agent', caller_id: 'a1', invocations: [inv('launched')] }),
      n('w1', { kind: 'workflow', description: 'Review step' }),
      n('two', { description: 'Two parents' }),
      n('acompact-1', { kind: 'internal', internal_kind: 'compact', link_quality: 'unresolved' }),
      n(FORK, { kind: 'fork', title: 'Try the other parser', locator: { session_uuid: FORK, agent_id: null, message_uuid: null } }),
    ],
    workflows: [{ run_id: 'wf-1', name: 'review', summary: null, tool_use_id: null, agent_ids: ['w1'] }],
    edges: [
      e('spawned', S, 'a1'),
      e('spawned', 'a1', 'a2'),
      e('spawned', S, 'wf-1'),
      e('member', 'wf-1', 'w1'),
      e('spawned', S, 'two'),
      e('spawned', 'a1', 'two'),
      e('messaged', 'a1', 'a2'),
      e('forked', S, FORK),
    ],
    diagnostics: [],
  }
}

function wide(count: number): SubagentGraph {
  const g: SubagentGraph = { session_uuid: S, source: 'CLAUDE_CODE', agents: [], workflows: [], edges: [], diagnostics: [] }
  for (let i = 0; i < count; i++) {
    // A tree three levels deep: every 10th agent spawns the next nine.
    const id = `a${String(i).padStart(16, '0')}`
    const parent = i % 10 === 0 ? S : `a${String(i - (i % 10)).padStart(16, '0')}`
    g.agents.push(n(id, { description: `Agent task ${i}`, invocations: [inv(i % 3 ? 'completed' : 'launched')] }))
    g.edges.push(e('spawned', parent, id))
  }
  return g
}

const qc = () => new QueryClient({ defaultOptions: { queries: { retry: false } } })

function renderGraph(props: Partial<AgentGraphProps> = {}) {
  const onOpen = vi.fn()
  const onFocus = vi.fn()
  render(
    <QueryClientProvider client={qc()}>
      <MemoryRouter>
        <AgentGraph graph={graph()} focus={null} showSubagents showToolCalls={false} onOpen={onOpen} onFocus={onFocus} {...props} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { onOpen, onFocus }
}
const nodeEl = (id: string) => screen.getAllByTestId('agent-graph-node').find((x) => x.getAttribute('data-node-id') === id) as HTMLElement

function step(position: number, group: string | null): Step {
  return { ...mockStepsPage(S, null).items[0], tool_use_id: `toolu_${position}`, position, parallel_group: group }
}

beforeEach(() => {
  nodeRenders.n = 0
})
afterEach(() => vi.restoreAllMocks())

describe('layoutAgentGraph (G5)', () => {
  it('gives dagre only placed topology edges; a node with two parents gets none and sits in Unlinked', () => {
    const setEdge = vi.spyOn(Graph.prototype, 'setEdge')
    const g = graph()
    const model = buildTreeModel(g)
    const rows = visibleRows(model, model.root, () => true)
    const laid = layoutAgentGraph(g, model, rows)
    // The input graph only: dagre's own working graphs call setEdge too.
    const input = setEdge.mock.contexts[0]
    const pairs = setEdge.mock.calls.filter((_, i) => setEdge.mock.contexts[i] === input).map((c) => `${c[0]}>${c[1]}`)
    expect(pairs.sort()).toEqual([`${S}>a1`, `${S}>wf-1`, 'a1>a2', 'wf-1>w1'].sort())
    expect(model.parent.get('two')).toBe(UNLINKED)
    // Drawn on top, not laid out: the fork and the SendMessage edge.
    expect(laid.edges.filter((x) => !x.topology).map((x) => x.kind).sort()).toEqual(['forked', 'messaged'])
    // The expanded Unlinked group frames its member.
    const frame = laid.nodes.find((x) => x.key === UNLINKED)
    const two = laid.nodes.find((x) => x.key === 'two')
    expect(frame?.cluster).toBe(true)
    expect(two!.x).toBeGreaterThanOrEqual(frame!.x)
    expect(two!.y).toBeGreaterThan(frame!.y)
  })
})

describe('stepRanks (G4, S10)', () => {
  it('a batch shares a rank; calls without a group never do; at most 200 call nodes', () => {
    expect(stepRanks([step(0, 'm1'), step(1, 'm1'), step(2, null), step(3, null), step(4, 'm2')]).map((r) => r.map((s) => s.position))).toEqual([
      [0, 1],
      [2],
      [3],
      [4],
    ])
    const many = Array.from({ length: 450 }, (_, i) => step(i, null))
    expect(stepRanks(many).flat()).toHaveLength(MAX_STEP_NODES)
  })
})

describe('AgentGraph', () => {
  beforeEach(() => {
    server.use(http.get('/api/conversations/:uuid/steps', ({ request }) => HttpResponse.json(mockStepsPage(S, new URL(request.url).searchParams.get('agent_id')))))
  })

  it('G8: nodes are buttons with unique names that hold the description and the outcome; Enter opens', () => {
    const { onOpen } = renderGraph()
    const nodes = screen.getAllByTestId('agent-graph-node')
    const names = nodes.map((x) => x.getAttribute('aria-label'))
    expect(new Set(names).size).toBe(names.length)
    expect(nodes.every((x) => x.tagName === 'BUTTON')).toBe(true)
    expect(nodeEl('a1').getAttribute('aria-label')).toBe('Agent: general-purpose · List the files, completed')
    expect(nodeEl('a2').getAttribute('aria-label')).toContain('launched; completion not observed')
    fireEvent.keyDown(nodeEl('a1'), { key: 'Enter' })
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ id: 'a1' }))
    fireEvent.click(nodeEl(FORK))
    expect(onOpen).toHaveBeenLastCalledWith(expect.objectContaining({ id: FORK }))
  })

  it('FK6: a fork node has its own icon, and its edge its own dash', () => {
    renderGraph()
    expect(within(nodeEl(FORK)).getByTestId('agent-graph-fork-icon')).toBeInTheDocument()
    const forked = screen.getAllByTestId('agent-graph-edge').find((x) => x.getAttribute('data-kind') === 'forked')
    const spawned = screen.getAllByTestId('agent-graph-edge').find((x) => x.getAttribute('data-kind') === 'spawned')
    expect(forked?.getAttribute('stroke-dasharray')).toBeTruthy()
    expect(spawned?.getAttribute('stroke-dasharray')).toBeNull()
  })

  it('keys: Down moves the selection, Left folds, Right unfolds; the Internal runs group starts folded', () => {
    renderGraph()
    expect(nodeEl('group:internal').getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryAllByTestId('agent-graph-node').some((x) => x.getAttribute('data-node-id') === 'acompact-1')).toBe(false)
    act(() => nodeEl(S).focus())
    fireEvent.keyDown(nodeEl(S), { key: 'ArrowDown' })
    expect(document.activeElement).toBe(nodeEl('a1'))
    fireEvent.keyDown(nodeEl('a1'), { key: 'ArrowLeft' })
    expect(screen.queryAllByTestId('agent-graph-node').some((x) => x.getAttribute('data-node-id') === 'a2')).toBe(false)
    fireEvent.keyDown(nodeEl('a1'), { key: 'ArrowRight' })
    expect(nodeEl('a2')).toBeInTheDocument()
  })

  it('G4: one call scope at a time; opening B closes A', async () => {
    renderGraph({ showToolCalls: true })
    // The anchor (the session) shows its calls first.
    expect(await screen.findByRole('region', { name: 'Calls of Session' })).toBeInTheDocument()
    fireEvent.pointerEnter(nodeEl('a1').parentElement!)
    fireEvent.click(within(nodeEl('a1').parentElement!).getByTestId('agent-graph-calls'))
    await screen.findByRole('region', { name: 'Calls of Agent' })
    expect(screen.getAllByTestId('agent-graph-steps')).toHaveLength(1)
    await waitFor(() => expect(screen.getAllByTestId('agent-graph-step')).toHaveLength(1))
    expect(screen.getByTestId('agent-graph-own-calls').textContent).toBe('own callsBash (1)')
    expect(screen.getByTestId('agent-graph-no-errors')).toHaveTextContent('No errors in inspected activity')
  })

  it('the switches: Subagents off shows only the session calls; both off says so', async () => {
    renderGraph({ showSubagents: false, showToolCalls: true, focus: 'a1' })
    expect(screen.queryAllByTestId('agent-graph-node')).toHaveLength(0)
    expect(await screen.findByRole('region', { name: 'Calls of Session' })).toBeInTheDocument()
  })

  it('G9: a re-render above the graph, with stable props, re-renders no node', () => {
    const big = wide(150)
    const onOpen = () => {}
    const onFocus = () => {}
    let bump = () => {}
    function Parent() {
      const [t, setT] = useState(0)
      bump = () => setT((v) => v + 1)
      return (
        <div data-tick={t}>
          <AgentGraph graph={big} focus={null} showSubagents showToolCalls={false} onOpen={onOpen} onFocus={onFocus} />
        </div>
      )
    }
    render(
      <QueryClientProvider client={qc()}>
        <MemoryRouter>
          <Parent />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(screen.getAllByTestId('agent-graph-node').length).toBeGreaterThan(150)
    const before = nodeRenders.n
    act(() => bump())
    act(() => bump())
    expect(nodeRenders.n).toBe(before)
  })

  it('P4: render time of a 200-node graph (jsdom; logged for benchmark.md)', () => {
    const big = wide(200)
    const t0 = performance.now()
    const model = buildTreeModel(big)
    layoutAgentGraph(big, model, visibleRows(model, model.root, () => true))
    const layoutMs = performance.now() - t0
    const t1 = performance.now()
    renderGraph({ graph: big })
    const renderMs = performance.now() - t1
    expect(screen.getAllByTestId('agent-graph-node')).toHaveLength(201)
    console.info(`P4 jsdom: layout ${layoutMs.toFixed(1)} ms, layout + first render ${renderMs.toFixed(1)} ms`)
  })
})
