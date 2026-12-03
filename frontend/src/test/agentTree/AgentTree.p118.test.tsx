/**
 * Issue #46 P1-18 (coder's own tests): the Tree model, the AgentTree, the
 * switches, and the Subagents tab's source rule. Synthetic graphs only.
 */
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { http, HttpResponse } from 'msw'
import { server } from '../mocks/server'
import { mockStepsPage } from '@/mocks/subagents'

// Counts row renders: TreeRowView calls entryWords once per render.
const rowRenders = vi.hoisted(() => ({ n: 0 }))
vi.mock('@/components/subagents/agentTreeModel', async (importOriginal) => {
  const m = await importOriginal<typeof import('@/components/subagents/agentTreeModel')>()
  return { ...m, entryWords: (e: Parameters<typeof m.entryWords>[0]) => (rowRenders.n++, m.entryWords(e)) }
})
import { AgentTree } from '@/components/subagents/AgentTree'
import { SubagentsTab } from '@/components/subagents/SubagentsTab'
import { ancestorsOf, buildTreeModel, INTERNAL, nodeHref, UNLINKED } from '@/components/subagents/agentTreeModel'
import type { SubagentEdge, SubagentGraph, SubagentNode } from '@/lib/types'

// This jsdom has no working localStorage; usePreferences writes through it.
const store = new Map<string, string>()
Object.defineProperty(window, 'localStorage', {
  configurable: true,
  value: {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
    clear: () => store.clear(),
  },
})

const S = '11111111-1111-4111-8111-111111111111'
const FORK = '22222222-2222-4222-8222-222222222222'
const CONT = '44444444-4444-4444-8444-444444444444'

function n(id: string, extra: Partial<SubagentNode> = {}): SubagentNode {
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
const e = (kind: SubagentEdge['kind'], source: string, target: string): SubagentEdge => ({ kind, source, target, tool_use_id: null, message_uuid: null })
const inv = (outcome: string, usage: { total_tokens: number | null; tool_uses: number | null; duration_ms: number | null } | null) => ({
  tool_use_id: 'toolu_x',
  prompt_id: null,
  kind: 'spawn' as const,
  outcome,
  usage: usage && { ...usage, source: 'tool_result' as const },
})

function graph(): SubagentGraph {
  return {
    session_uuid: S,
    source: 'CLAUDE_CODE',
    agents: [
      n('a1', { agent_type: 'general-purpose', description: 'List the files', invocations: [inv('completed', { total_tokens: 25938, tool_uses: 2, duration_ms: 1497 })] }),
      n('a2', { description: 'Nested', caller_kind: 'agent', caller_id: 'a1', invocations: [inv('future_state_x', { total_tokens: null, tool_uses: null, duration_ms: null })] }),
      n('w1', { kind: 'workflow', description: 'Review step', workflow_run_id: 'wf-1' }),
      n('g1', { kind: 'ghost', transcript_state: 'missing', description: 'Gone' }),
      n('u1', { description: 'No link', link_quality: 'unresolved' }),
      n('acompact-1', { kind: 'internal', internal_kind: 'compact', link_quality: 'unresolved' }),
      n('aside_question-1', { kind: 'internal', internal_kind: 'aside_question', link_quality: 'unresolved' }),
      n(FORK, { kind: 'fork', title: 'Try the other parser', locator: { session_uuid: FORK, agent_id: null, message_uuid: null } }),
      n(CONT, { kind: 'continued', title: 'Part 2', locator: { session_uuid: CONT, agent_id: null, message_uuid: null } }),
    ],
    workflows: [{ run_id: 'wf-1', name: 'review', summary: null, tool_use_id: null, agent_ids: ['w1'] }],
    edges: [
      e('spawned', S, 'a1'),
      e('spawned', 'a1', 'a2'),
      e('spawned', S, 'wf-1'),
      e('member', 'wf-1', 'w1'),
      e('spawned', S, 'g1'),
      e('messaged', S, 'u1'),
      e('forked', S, FORK),
      e('continued', S, CONT),
    ],
    diagnostics: [],
  }
}

const qc = () => new QueryClient({ defaultOptions: { queries: { retry: false } } })
const rowIds = () => screen.queryAllByTestId('agent-tree-row').map((r) => r.getAttribute('data-node-id'))
const row = (id: string) => screen.getAllByTestId('agent-tree-row').find((r) => r.getAttribute('data-node-id') === id) as HTMLElement

function renderTree(props: Partial<Parameters<typeof AgentTree>[0]> = {}) {
  const onOpen = vi.fn()
  const onFocus = vi.fn()
  const onShowCalls = vi.fn()
  render(
    <QueryClientProvider client={qc()}>
      <AgentTree graph={graph()} focus={null} showSubagents showToolCalls={false} onOpen={onOpen} onFocus={onFocus} onShowCalls={onShowCalls} {...props} />
    </QueryClientProvider>,
  )
  return { onOpen, onFocus, onShowCalls, get tree() { return screen.getByRole('tree') } }
}

beforeEach(() => {
  store.clear()
  server.use(
    http.get('/api/preferences', () => HttpResponse.json({ version: 1, data: {} })),
    http.patch('/api/preferences', () => HttpResponse.json({ version: 1, data: {} })),
  )
})

describe('buildTreeModel', () => {
  it('nests by edges and puts every node once: groups, workflows, forks, continuations', () => {
    const m = buildTreeModel(graph())
    expect(m.children.get(S)).toEqual(['a1', 'wf-1', 'g1', FORK, CONT])
    expect(m.children.get('a1')).toEqual(['a2'])
    expect(m.children.get('wf-1')).toEqual(['w1'])
    expect(m.children.get(UNLINKED)).toEqual(['u1'])
    expect(m.children.get(INTERNAL)).toEqual(['acompact-1', 'aside_question-1'])
    expect(m.groups).toEqual([UNLINKED, INTERNAL])
    expect(m.internalOnly).toBe(false)
    expect(ancestorsOf(m, 'a2')).toEqual([S, 'a1'])
  })

  it('never places an internal run by an edge, and puts the nodes of a cycle in Unlinked (P1-19)', () => {
    const g = graph()
    g.edges.push(e('spawned', S, 'acompact-1'), e('spawned', 'x', 'y'), e('spawned', 'y', 'x'))
    g.agents.push(n('x'), n('y'))
    const m = buildTreeModel(g)
    expect(m.children.get(INTERNAL)).toContain('acompact-1')
    expect(m.children.get(S)).not.toContain('acompact-1')
    expect(m.children.get('x')).toBeUndefined()
    expect(m.children.get('y')).toBeUndefined()
    expect(m.children.get(UNLINKED)).toEqual(['u1', 'x', 'y'])
  })

  it('opens a node at its agent route, a conversation node at its conversation', () => {
    expect(nodeHref(n('a1'))).toBe(`/conversations/${S}/agents/a1`)
    expect(nodeHref(n(FORK, { locator: { session_uuid: FORK, agent_id: null, message_uuid: 'm-1' } }))).toBe(`/conversations/${FORK}?m=m-1`)
  })
})

describe('AgentTree', () => {
  it('shows the words of ui-words §2 and §3, with "Internal runs (N)" folded', () => {
    renderTree()
    expect(rowIds()).toEqual([S, 'a1', 'a2', 'wf-1', 'w1', 'g1', FORK, CONT, UNLINKED, 'u1', INTERNAL])
    expect(row(S)).toHaveTextContent('Session')
    expect(row('a1')).toHaveTextContent('Agent')
    expect(row('a1')).toHaveTextContent('general-purpose · List the files')
    expect(row('a1')).toHaveTextContent('2 tools · 1s · 25.9k tokens')
    expect(within(row('a1')).getByTestId('agent-tree-outcome')).toHaveTextContent('completed')
    expect(row('wf-1')).toHaveTextContent('Workflow: review')
    expect(row('w1')).toHaveTextContent('Workflow agent')
    expect(row('g1')).toHaveTextContent('Transcript not on disk')
    expect(row(FORK)).toHaveTextContent('Fork')
    expect(within(row(FORK)).getByTestId('agent-tree-fork-icon')).toBeInTheDocument()
    expect(row(CONT)).toHaveTextContent('Continued')
    expect(row(UNLINKED)).toHaveTextContent('Unlinked')
    expect(row(INTERNAL)).toHaveTextContent('Internal runs (2)')
    expect(row(INTERNAL)).toHaveAttribute('aria-expanded', 'false')
  })

  it('G1: an unknown counter is "—", a new raw status is its own text, neutral', () => {
    renderTree()
    expect(row('a2')).toHaveTextContent('— tools · — · — tokens')
    const chip = within(row('a2')).getByTestId('agent-tree-outcome')
    expect(chip).toHaveTextContent('future_state_x')
    expect(chip.className).toContain('agent-outcome-neutral')
  })

  it('IR5: "Internal runs (N)" opens with Right, and Enter opens an internal run', () => {
    const { tree, onOpen } = renderTree()
    fireEvent.keyDown(tree, { key: 'End' })
    expect(row(INTERNAL)).toHaveAttribute('aria-selected', 'true')
    fireEvent.keyDown(tree, { key: 'ArrowRight' })
    expect(rowIds().slice(-2)).toEqual(['acompact-1', 'aside_question-1'])
    expect(row('acompact-1')).toHaveTextContent('Compaction')
    expect(row('aside_question-1')).toHaveTextContent('Side question')
    fireEvent.keyDown(tree, { key: 'j' })
    fireEvent.keyDown(tree, { key: 'Enter' })
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ id: 'acompact-1' }))
    fireEvent.keyDown(tree, { key: 'ArrowLeft' })
    expect(row(INTERNAL)).toHaveAttribute('aria-selected', 'true')
    fireEvent.keyDown(tree, { key: 'ArrowLeft' })
    expect(rowIds()).not.toContain('acompact-1')
  })

  it('IR5: an internal-only session opens the group', () => {
    const g = graph()
    g.agents = g.agents.filter((a) => a.kind === 'internal')
    g.workflows = []
    g.edges = []
    renderTree({ graph: g })
    expect(row(INTERNAL)).toHaveAttribute('aria-expanded', 'true')
    expect(rowIds()).toContain('acompact-1')
  })

  it('R20: arrows, j/k, Ctrl+n/p move; Enter opens a fork node and the session; the global keys see nothing', () => {
    const { tree, onOpen } = renderTree()
    const global = vi.fn()
    window.addEventListener('keydown', global)
    fireEvent.keyDown(tree, { key: 'ArrowDown' })
    expect(row('a1')).toHaveAttribute('aria-selected', 'true')
    fireEvent.keyDown(tree, { key: 'n', ctrlKey: true })
    fireEvent.keyDown(tree, { key: 'k' })
    fireEvent.keyDown(tree, { key: 'j' })
    expect(row('a2')).toHaveAttribute('aria-selected', 'true')
    fireEvent.keyDown(tree, { key: 'ArrowLeft' })
    expect(row('a1')).toHaveAttribute('aria-selected', 'true')
    fireEvent.keyDown(tree, { key: 'ArrowLeft' })
    expect(rowIds()).not.toContain('a2')
    fireEvent.keyDown(tree, { key: 'ArrowRight' })
    expect(rowIds()).toContain('a2')
    fireEvent.click(row(FORK))
    fireEvent.keyDown(tree, { key: 'Enter' })
    expect(onOpen).toHaveBeenLastCalledWith(expect.objectContaining({ id: FORK, kind: 'fork' }))
    fireEvent.keyDown(tree, { key: 'g' })
    fireEvent.keyDown(tree, { key: 'Enter' })
    expect(onOpen).toHaveBeenLastCalledWith(null)
    expect(global).not.toHaveBeenCalled()
    window.removeEventListener('keydown', global)
  })

  it('S11: focus makes the node the anchor, with a breadcrumb, folded children, and "Show calls"', () => {
    const { tree, onFocus, onShowCalls } = renderTree({ focus: 'a1' })
    expect(rowIds()).toEqual(['a1', 'a2'])
    expect(row('a1')).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByTestId('agent-tree-breadcrumb')).toHaveTextContent(/^Session›Agent/)
    fireEvent.click(screen.getByText('Show calls'))
    expect(onShowCalls).toHaveBeenCalled()
    fireEvent.keyDown(tree, { key: 'Escape' })
    expect(onFocus).toHaveBeenCalledWith(null)
  })

  it('S11: the Focus action on the selected row', () => {
    const { onFocus } = renderTree()
    fireEvent.click(row('g1'))
    fireEvent.click(within(row('g1')).getByRole('button', { name: 'Focus' }))
    expect(onFocus).toHaveBeenCalledWith('g1')
  })

  it('H7: an unknown focus names the id, with no tree', () => {
    renderTree({ focus: 'nope' })
    expect(screen.getByText('No subagent nope in this session')).toBeInTheDocument()
    expect(rowIds()).toEqual([])
    expect(screen.queryByTestId('agent-tree-breadcrumb')).toBeNull()
  })

  it('S15: both layers off shows no row and "Both layers are hidden", also while focused', () => {
    renderTree({ showSubagents: false, focus: 'a1' })
    expect(rowIds()).toEqual([])
    expect(screen.queryByTestId('agent-tree-breadcrumb')).toBeNull()
    expect(screen.getByText('Both layers are hidden')).toBeInTheDocument()
  })

  it('S15 and G7: Subagents off and Tool calls on: the session\'s own calls from one request with no agent_id, no node, also while focused', async () => {
    const requests: URL[] = []
    server.use(
      http.get('/api/conversations/:uuid/steps', ({ request }) => {
        requests.push(new URL(request.url))
        const page = mockStepsPage(S, null)
        page.items = [...page.items, { ...page.items[0], tool_use_id: 'toolu_agent', position: 1, name: 'Agent', input_summary: 'List the files', target: 'a1' }]
        return HttpResponse.json(page)
      }),
    )
    renderTree({ showSubagents: false, showToolCalls: true, focus: 'a1' })
    expect(await screen.findByText('No errors in inspected activity')).toBeInTheDocument()
    expect(rowIds()).toEqual([])
    expect(screen.getAllByTestId('agent-tree-step').map((li) => li.textContent)).toEqual([
      'Bash · ls src · no error reported · —',
      'Agent · List the files · a1 · no error reported · —',
    ])
    expect(requests).toHaveLength(1)
    expect(requests[0].pathname).toBe(`/api/conversations/${S}/steps`)
    expect(requests[0].searchParams.has('agent_id')).toBe(false)
    expect(screen.queryByText('Both layers are hidden')).toBeNull()
  })

  it('G6: a focused agent with Tool calls on: its own steps only, and its top 3 tools as "own calls" chips', async () => {
    const requests: URL[] = []
    server.use(
      http.get('/api/conversations/:uuid/steps', ({ request }) => {
        const url = new URL(request.url)
        requests.push(url)
        const page = mockStepsPage(S, url.searchParams.get('agent_id'))
        page.aggregates.calls_by_tool = { Edit: 1, Grep: 2, Read: 5, Bash: 3 }
        return HttpResponse.json(page)
      }),
    )
    renderTree({ focus: 'a1', showToolCalls: true })
    const chips = await screen.findByTestId('agent-tree-own-calls')
    expect(chips.textContent).toBe('own callsRead (5)Bash (3)Grep (2)more')
    expect(requests.map((u) => u.searchParams.get('agent_id'))).toEqual(['a1'])
  })

  it('G9: a re-render above the tree, with stable props, re-renders no row', () => {
    const big = graph()
    for (let i = 0; i < 120; i++) {
      big.agents.push(n(`b${i}`))
      big.edges.push(e('spawned', S, `b${i}`))
    }
    const onOpen = () => {}
    const onFocus = () => {}
    let bump = () => {}
    function Parent() {
      const [t, setT] = useState(0)
      bump = () => setT((v) => v + 1)
      return (
        <div data-tick={t}>
          <AgentTree graph={big} focus={null} showSubagents showToolCalls={false} onOpen={onOpen} onFocus={onFocus} />
        </div>
      )
    }
    render(
      <QueryClientProvider client={qc()}>
        <Parent />
      </QueryClientProvider>,
    )
    expect(screen.getAllByTestId('agent-tree-row').length).toBeGreaterThan(120)
    const before = rowRenders.n
    act(() => bump())
    act(() => bump())
    expect(rowRenders.n).toBe(before)
    // A selection change re-renders only the two rows whose `selected` changed.
    fireEvent.click(row('b5'))
    expect(rowRenders.n).toBe(before + 2)
  })
})

describe('SubagentsTab', () => {
  function renderTab(center: string) {
    render(
      <QueryClientProvider client={qc()}>
        <MemoryRouter>
          <SubagentsTab center={center} scope={null} focus={null} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
  }

  it('AT3: a Desktop center shows the words and sends no graph request', async () => {
    const graphCalls = vi.fn()
    server.use(
      http.get('/api/conversations/:uuid', () => HttpResponse.json({ uuid: 'd1', source: 'CLAUDE_AI', messages: [] })),
      http.get('/api/conversations/:uuid/subagents', () => {
        graphCalls()
        return HttpResponse.json({})
      }),
    )
    renderTab('d1')
    expect(await screen.findByText('Activity is not available for this source')).toBeInTheDocument()
    expect(graphCalls).not.toHaveBeenCalled()
  })

  it('G3 and G10: an empty graph disables Subagents with its tooltip; Tool calls still toggles and is kept', async () => {
    server.use(
      http.get('/api/conversations/:uuid/subagents', ({ params }) =>
        HttpResponse.json({ session_uuid: String(params.uuid), source: 'CLAUDE_CODE', agents: [], workflows: [], edges: [], diagnostics: [] }),
      ),
    )
    renderTab(S)
    const subagents = await screen.findByRole('checkbox', { name: 'Subagents' })
    expect(subagents).toBeDisabled()
    expect(subagents.closest('label')).toHaveAttribute('title', 'This session has no subagents')
    const calls = screen.getByRole('checkbox', { name: 'Tool calls' })
    fireEvent.click(calls)
    await waitFor(() => expect(calls).toBeChecked())
    expect(JSON.parse(store.get('activity:showToolCalls') ?? 'null')).toBe(true)
  })

  it('G10: a bad stored value gives the defaults; the graph (50 agents or fewer, R18) shows the mock graph', async () => {
    store.set('activity:showSubagents', JSON.stringify('yes'))
    store.set('activity:subagentsView', JSON.stringify(42))
    renderTab(S)
    expect(await screen.findByRole('checkbox', { name: 'Subagents' })).toBeChecked()
    expect(screen.getByRole('button', { name: 'Graph' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('checkbox', { name: 'Tool calls' })).not.toBeChecked()
    const nodes = screen.getAllByTestId('agent-graph-node').map((el) => el.getAttribute('data-node-id'))
    expect(nodes).toContain('a47f122549f03fce6')
  })
})
