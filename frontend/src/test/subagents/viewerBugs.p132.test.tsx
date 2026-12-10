/**
 * Issue #46 P1-32: bugs of the subagent viewer that the end-to-end tests
 * found. The global keys against a focused control; the badge's line; the
 * focus of a Codex child; the Graph's zoom and pan over a focus; the call
 * nodes' text; the order of siblings. The widths (badge, call text) and the
 * real scroll positions can be proved only in a browser.
 */
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useLocation } from 'react-router'
import { http, HttpResponse } from 'msw'
import { server } from '../mocks/server'
import { ActivityPage } from '@/components/messages/ActivityPage'
import { GRAPH_MIN_SCALE } from '@/components/messages/model'
import { ZoomPanPane } from '@/components/graph/ZoomPanPane'
import { StepNode } from '@/components/subagents/AgentGraphSteps'
import { layoutAgentGraph, stepRanks } from '@/components/subagents/agentGraphModel'
import { buildTreeModel, UNLINKED, visibleRows } from '@/components/subagents/agentTreeModel'
import { useKeyboardShortcuts } from '@/hooks/useKeyboardShortcuts'
import { badgeRows, badgesOf, currentLocation, LocationProbe, renderBadgeShell, rowOf, serveBadgeRows } from '../listBadge/listBadgeHarness'
import {
  AGENT_A,
  ccGraph,
  CODEX_CHILD,
  CODEX_ROOT,
  codexGraph,
  defaultSteps,
  edge,
  findTree,
  graphOf,
  node,
  press,
  renderActivity,
  resetPrefs,
  rowOf as treeRowOf,
  serve,
  SESSION,
  step,
  subagentsUrl,
} from '../subagentsTab/harness'
import { findGraphNode, manySteps, renderGraph } from '../agentGraph/harness'

beforeEach(() => resetPrefs())
afterEach(() => vi.restoreAllMocks())

describe('1: a focused control keeps its keys', () => {
  function Page() {
    useKeyboardShortcuts()
    const [pressed, setPressed] = useState(0)
    return (
      <LocationProbe>
        {useLocation().pathname === '/activity' && <ActivityPage />}
        <button onClick={() => setPressed((n) => n + 1)}>Page button {pressed}</button>
      </LocationProbe>
    )
  }
  async function open(entry: string) {
    serveBadgeRows(badgeRows())
    renderBadgeShell(entry, <Page />)
    await waitFor(() => expect(rowOf('legacy-list')).not.toBeNull())
    return userEvent.setup()
  }
  const at = () => currentLocation().pathname + currentLocation().search
  const highlighted = () => [...document.querySelectorAll('[data-out-of-scope]')].findIndex((r) => r.className.includes('ring-inset'))

  it('Enter on a session row of the list scope expands that row; the arrow keys leave the sidebar alone', async () => {
    const user = await open('/activity?tab=subagents')
    const row = (await screen.findAllByTestId('list-activity-session'))[1]
    row.focus()
    await user.keyboard('{ArrowDown}j')
    expect(row).toHaveFocus()
    expect(highlighted()).toBe(0)
    await user.keyboard('{Enter}')
    expect(at()).toBe('/activity?tab=subagents')
    await waitFor(() => expect(screen.getAllByTestId('list-activity-session')[1]).toHaveAttribute('aria-expanded', 'true'))
  })

  it.each(['{Enter}', ' '])('%j presses a button of the page', async (key) => {
    const user = await open('/activity?tab=subagents')
    screen.getByRole('button', { name: 'Page button 0' }).focus()
    await user.keyboard(key)
    expect(screen.getByRole('button', { name: 'Page button 1' })).toBeInTheDocument()
    expect(at()).toBe('/activity?tab=subagents')
  })

  it('Enter on the subagent badge opens Activity, not the conversation', async () => {
    const user = await open('/conversations')
    badgesOf('codex-one')[0].focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(at()).toBe('/activity?tab=subagents&center=codex-one'))
  })

  it('Enter on a focused Conversation List row opens that row, not the highlighted one', async () => {
    const user = await open('/activity?tab=subagents')
    rowOf('cowork-two')!.focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(at()).toBe('/conversations/cowork-two'))
  })

  it('list navigation still works: from the page body, and after a click on a row', async () => {
    const user = await open('/conversations')
    await user.keyboard('{ArrowDown}{Enter}')
    await waitFor(() => expect(at()).toBe('/conversations/codex-one'))
    await user.click(rowOf('cowork-two')!)
    await waitFor(() => expect(at()).toBe('/conversations/cowork-two'))
    await waitFor(() => expect(highlighted()).toBe(2))
    await user.keyboard('{ArrowDown}{Enter}')
    await waitFor(() => expect(at()).toBe('/conversations/cc-zero'))
  })

  it('Left to the list takes the focus from a button of the pane, so Enter opens the highlighted row', async () => {
    const user = await open('/conversations')
    await user.keyboard('{Enter}') // opens the first row, with the focus area on the pane
    await waitFor(() => expect(at()).toBe('/conversations/cc-three'))
    screen.getByRole('button', { name: /Page button/ }).focus()
    await user.keyboard('{ArrowLeft}{ArrowDown}{Enter}')
    await waitFor(() => expect(at()).toBe('/conversations/codex-one'))
  })
})

describe('2: the subagent badge', () => {
  it('shares its line only with the id, which shrinks', async () => {
    serveBadgeRows(badgeRows())
    renderBadgeShell('/conversations', <LocationProbe />)
    await waitFor(() => expect(rowOf('cc-three')).not.toBeNull())
    const line = badgesOf('cc-three')[0].parentElement!
    expect(line).toHaveTextContent(/^cc-three3$/)
    expect(within(line).getByText('cc-three').className).toMatch(/min-w-0/)
  })
})

describe('3: a Codex child as the center', () => {
  const query = () => Object.fromEntries(new URLSearchParams(screen.getByTestId('location').getAttribute('data-search') ?? ''))

  it.each(['Session', 'Esc'])('starts focused on the child, and %s leaves the focus', async (how) => {
    resetPrefs({ 'activity:subagentsView': 'tree' })
    serve({ [CODEX_ROOT]: codexGraph() })
    renderActivity(subagentsUrl(CODEX_CHILD))
    const path = await screen.findByRole('navigation', { name: 'Focus path' })
    if (how === 'Session') fireEvent.click(within(path).getByRole('button', { name: 'Session' }))
    else {
      const tree = await findTree()
      tree.focus()
      press('Escape')
    }
    await waitFor(() => expect(query()).toEqual({ tab: 'subagents', center: CODEX_ROOT }))
    await waitFor(() => expect(treeRowOf(CODEX_ROOT)).toBeDefined())
    expect(screen.queryByRole('navigation', { name: 'Focus path' })).toBeNull()
  })
})

describe("4: the Graph's zoom and pan over a focus", () => {
  const box = () => screen.getByTestId('agent-graph-pane').querySelector<HTMLElement>('.overflow-auto')!
  const view = () => ({
    zoom: box().querySelector<HTMLElement>('[style*="transform"]')!.style.transform,
    left: box().scrollLeft,
    top: box().scrollTop,
  })
  function zoomAndPan() {
    fireEvent.click(screen.getByRole('button', { name: 'Zoom in' }))
    box().scrollLeft = 120
    box().scrollTop = 40
    fireEvent.scroll(box())
  }
  beforeEach(() => {
    serve()
    Element.prototype.scrollIntoView = vi.fn()
  })
  afterEach(() => {
    delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView
  })

  it('are the same before and after, and a focus starts with its own fit', async () => {
    const { rerenderGraph } = renderGraph({ graph: ccGraph() })
    await findGraphNode(AGENT_A)
    zoomAndPan()
    const before = view()
    expect(before).toEqual({ zoom: 'scale(1.25)', left: 120, top: 40 })
    rerenderGraph({ focus: AGENT_A })
    expect(view().zoom).toBe('scale(1)')
    // The browser clamps the pan to the smaller drawing.
    box().scrollLeft = 0
    box().scrollTop = 0
    fireEvent.scroll(box())
    vi.mocked(Element.prototype.scrollIntoView).mockClear()
    rerenderGraph({ focus: null })
    expect(view()).toEqual(before)
    expect(Element.prototype.scrollIntoView).not.toHaveBeenCalled()
  })

  it('hold when "Show calls" was used in the focus and the calls of the session load late', async () => {
    let release = () => {}
    const late = new Promise<void>((r) => (release = r))
    server.use(
      http.get('/api/conversations/:uuid/steps', async ({ request }) => {
        const agent = new URL(request.url).searchParams.get('agent_id')
        if (!agent) await late
        return HttpResponse.json(defaultSteps(agent))
      }),
    )
    const { rerenderGraph } = renderGraph({ graph: ccGraph() })
    await findGraphNode(AGENT_A)
    zoomAndPan()
    const before = view()
    rerenderGraph({ focus: AGENT_A, showToolCalls: true })
    await waitFor(() => expect(screen.getAllByTestId('agent-graph-step')).toHaveLength(1))
    rerenderGraph({ focus: null, showToolCalls: true })
    expect(view()).toEqual(before)
    release()
    await waitFor(() => expect(screen.getAllByTestId('agent-graph-step')).toHaveLength(2))
    expect(view()).toEqual(before)
    // The user's own change fits the drawing again, as before.
    rerenderGraph({ focus: null, showToolCalls: false })
    expect(view().zoom).toBe('scale(1)')
  })

  it('the Messages Graph (no `drawing`) fits again when its size changes', () => {
    const pane = (width: number) => (
      <ZoomPanPane width={width} height={100} testId="pane">
        {({ scale }) => <p>scale {scale}</p>}
      </ZoomPanPane>
    )
    const { rerender } = render(pane(100))
    fireEvent.click(screen.getByRole('button', { name: 'Zoom out' }))
    expect(screen.getByText('scale 0.8')).toBeInTheDocument()
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(100)
    rerender(pane(1000))
    expect(screen.getByText(`scale ${GRAPH_MIN_SCALE}`)).toBeInTheDocument()
  })
})

describe('5: the Graph', () => {
  it('a linked Agent call shows its description and not the agent id, which stays in its name', () => {
    const call = step({ name: 'Agent', input_summary: 'List the files', target: AGENT_A, is_error: null, elapsed_ms: 1000 })
    const { rerender } = render(<StepNode step={call} rank={0} x={0} y={0} onOpen={() => {}} />)
    const el = screen.getByTestId('agent-graph-step')
    expect(el).toHaveTextContent(/^AgentList the filesno error reported · \d+s$/)
    expect(el).toHaveAccessibleName(`Call 1: Agent · List the files · ${AGENT_A} · no error reported · 1s`)
    rerender(<StepNode step={{ ...call, input_summary: null }} rank={0} x={0} y={0} onOpen={() => {}} />)
    expect(screen.getByTestId('agent-graph-step')).toHaveTextContent(AGENT_A)
  })

  it.each([0, 3])('each rank is in the order of the Tree, with %i calls', (calls) => {
    // Two families of three, four leaves after them, an unlinked family, and edges in a mixed order.
    const ids = ['a', 'b', 'c', 'd', 'e', 'f', 'a1', 'a2', 'a3', 'c1', 'c2', 'c3', 'u', 'u1', 'u2', 'v']
    const edges = [
      ...['a', 'b', 'c', 'd', 'e', 'f'].map((id) => edge('spawned', SESSION, id)),
      ...['c1', 'c2', 'c3'].map((id) => edge('spawned', 'c', id)),
      ...['a1', 'a2', 'a3'].map((id) => edge('spawned', 'a', id)),
      edge('spawned', 'u', 'u1'),
      edge('spawned', 'u', 'u2'),
    ]
    const graph = graphOf(ids.map((id) => node(id)), edges)
    const model = buildTreeModel(graph)
    const rows = visibleRows(model, model.root, () => true)
    const laid = layoutAgentGraph(graph, model, rows, calls ? { scope: SESSION, ranks: stepRanks(manySteps(calls)) } : null)
    const tree = rows.map((r) => r.key).filter((k) => k !== UNLINKED)
    const byRank = new Map<number, { key: string; x: number }[]>()
    for (const n of laid.nodes) if (!n.cluster) byRank.set(n.y, [...(byRank.get(n.y) ?? []), n])
    for (const rank of byRank.values()) {
      const leftToRight = [...rank].sort((p, q) => p.x - q.x).map((n) => n.key)
      expect(leftToRight).toEqual(tree.filter((k) => leftToRight.includes(k)))
    }
    // The frame of "Unlinked" holds its members and nothing else.
    const frame = laid.nodes.find((n) => n.key === UNLINKED)!
    const inFrame = laid.nodes.filter((n) => n !== frame && n.x >= frame.x && n.x + n.width <= frame.x + frame.width && n.y < frame.y + frame.height)
    expect(inFrame.map((n) => n.key).sort()).toEqual(['u', 'v'])
  })
})
