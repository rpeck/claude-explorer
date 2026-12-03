/**
 * Issue #46 P1-19: the Graph of a subagent graph (`AgentGraph`), on its own.
 * G8 (focusable nodes, Enter), FK6 Graph part (the fork icon and edge
 * style), G5 (dagre over the topology edges only; `continued`, `forked`, and
 * `messaged` drawn on top), G4 (the 50 and 200 limits, one scope, paging),
 * the chips, and G9 N Graph part. Assumed names: harness.tsx.
 *
 * Every `it.fails` fails today because `AgentGraph` is the P1-14 skeleton,
 * which renders nothing: no `agent-graph` element, no node, no edge, no step,
 * no dagre graph, and no steps request (checked one by one).
 */
import { Profiler, useEffect, type ProfilerOnRenderCallback, type ReactElement } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// Record each graph the app lays out (harness spyDagre): only the graph passed to layout().
vi.mock('@dagrejs/dagre', async (importOriginal) => {
  const m = await importOriginal<typeof import('@dagrejs/dagre')>()
  return {
    ...m,
    layout: (...args: Parameters<typeof m.layout>) => {
      ;(globalThis as { __dagreLayouts?: unknown[] }).__dagreLayouts?.push(args[0])
      return m.layout(...args)
    },
  }
})
import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useSettings } from '@/contexts/SettingsContext'
import { useSearchPanel } from '@/contexts/SearchPanelContext'
import { useBookmarks } from '@/contexts/BookmarkContext'
import type { SubagentGraph } from '@/lib/types'
import {
  AGENT_A,
  AGENT_B,
  ASIDE,
  COMPACT,
  CONTINUED,
  FORK,
  GHOST,
  RUN_ID,
  SESSION,
  UNLINKED,
  WF_AGENT,
  ccGraph,
  dagreId,
  edge,
  edgeStyle,
  edgesOf,
  findGraph,
  findGraphNode,
  graphNode,
  graphNodes,
  graphOf,
  graphText,
  isButton,
  layoutWith,
  manySteps,
  node,
  pageOf,
  renderGraph,
  resetPrefs,
  serve,
  serveSteps,
  settle,
  spyDagre,
  stepEls,
  svgClassesIn,
  wideGraph,
  type DagreLog,
} from './harness'

let dagre: DagreLog

beforeEach(() => {
  resetPrefs()
  serve()
  dagre = spyDagre()
})

afterEach(() => {
  vi.restoreAllMocks()
})

const SHOWN = [AGENT_A, AGENT_B, GHOST, WF_AGENT, UNLINKED, FORK, CONTINUED]
const KNOWN = [SESSION, AGENT_A, AGENT_B, GHOST, UNLINKED, RUN_ID, WF_AGENT, FORK, CONTINUED, COMPACT, ASIDE]

/** The edges of the dagre graph that holds AGENT_A, as "source>target" of the known ids. */
function dagreEdges(log: DagreLog, ids = KNOWN): Set<string> {
  const g = layoutWith(log, AGENT_A)
  const known = (v: string) => ids.filter((id) => v.includes(id)).sort((a, b) => b.length - a.length)[0] ?? `?${v}`
  return new Set(g.edges().map((e) => `${known(e.v)}>${known(e.w)}`))
}

const TOPOLOGY = [`${SESSION}>${AGENT_A}`, `${AGENT_A}>${AGENT_B}`, `${SESSION}>${GHOST}`, `${SESSION}>${RUN_ID}`, `${RUN_ID}>${WF_AGENT}`]

/** ccGraph plus a SendMessage from B to A. */
const withMessaged = (): SubagentGraph => {
  const g = ccGraph()
  return { ...g, edges: [...g.edges, edge('messaged', AGENT_B, AGENT_A)] }
}

// ---------------------------------------------------------------- G8, FK6

describe('G8: Graph nodes work from the keyboard (46 P1-19)', () => {
  it('every node is a focusable button with a unique aria-label, in the ZoomPanPane', async () => {
    renderGraph({ graph: ccGraph() })
    await findGraph()
    for (const id of SHOWN) {
      const el = await findGraphNode(id)
      expect(isButton(el), id).toBe(true)
      act(() => el.focus())
      expect(document.activeElement, id).toBe(el)
    }
    const labels = graphNodes().map((n) => n.getAttribute('aria-label') ?? '')
    expect(labels.every((l) => l.length > 0)).toBe(true)
    expect(new Set(labels).size).toBe(labels.length)
    expect(screen.getByRole('button', { name: 'Zoom in' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Fit' })).toBeInTheDocument()
  })

  it("a node's aria-label holds its description and its outcome (ui-words §3)", async () => {
    renderGraph({ graph: ccGraph() })
    const a = (await findGraphNode(AGENT_A)).getAttribute('aria-label') ?? ''
    expect(a).toContain('List the files')
    expect(a).toContain('completed')
    const b = (await findGraphNode(AGENT_B)).getAttribute('aria-label') ?? ''
    expect(b).toContain('Read the parser')
    expect(b).toContain('launched; completion not observed')
    expect(b).not.toMatch(/running/i)
  })

  it('Enter does what a click does: both open the node', async () => {
    const onOpen = vi.fn()
    const user = userEvent.setup()
    renderGraph({ graph: ccGraph(), onOpen })
    fireEvent.click(await findGraphNode(AGENT_A))
    expect(onOpen).toHaveBeenLastCalledWith(expect.objectContaining({ id: AGENT_A }))
    for (const id of [AGENT_B, FORK, CONTINUED]) {
      act(() => graphNode(id)!.focus())
      await user.keyboard('{Enter}')
      expect(onOpen, id).toHaveBeenLastCalledWith(expect.objectContaining({ id }))
    }
  })
})

describe('FK6 (Graph): fork nodes have their own icon and edge style (46 P1-19)', () => {
  it("a fork node's icon differs from an agent's", async () => {
    renderGraph({ graph: ccGraph() })
    const fork = [...svgClassesIn(await findGraphNode(FORK))].sort().join(' ')
    const agent = [...svgClassesIn(await findGraphNode(AGENT_A))].sort().join(' ')
    expect(fork).not.toBe('')
    expect(fork).not.toBe(agent)
  })

  it('forked, continued, and messaged edges have their own style and draw on top of the topology edges', async () => {
    renderGraph({ graph: withMessaged() })
    await findGraphNode(FORK)
    const topology = [...edgesOf('spawned'), ...edgesOf('member')]
    expect(edgesOf('spawned').length).toBeGreaterThanOrEqual(3)
    expect(edgesOf('member')).toHaveLength(1)
    const spawnedStyle = edgeStyle(edgesOf('spawned')[0])
    for (const kind of ['forked', 'continued', 'messaged']) {
      const els = edgesOf(kind)
      expect(els, kind).toHaveLength(1)
      expect(edgeStyle(els[0]), kind).not.toBe(spawnedStyle)
      for (const t of topology) expect(t.compareDocumentPosition(els[0]) & Node.DOCUMENT_POSITION_FOLLOWING, kind).toBeTruthy()
    }
  })
})

// ---------------------------------------------------------------- G5

describe('G5: the layout uses only topology edges (46 P1-19)', () => {
  it('the dagre input holds the spawned and member edges, and no forked, continued, or messaged edge', async () => {
    renderGraph({ graph: withMessaged() })
    await findGraphNode(FORK)
    expect([...dagreEdges(dagre)].sort()).toEqual([...TOPOLOGY].sort())
  })

  it('continued, forked, and messaged edges do not change the layout', async () => {
    const full = withMessaged()
    const first = renderGraph({ graph: full })
    await findGraphNode(FORK)
    const edgesWith = dagreEdges(dagre)
    const at = (id: string) => {
      const g = layoutWith(dagre, AGENT_A)
      const n = g.node(dagreId(g, id)!)
      // The rank (y): without its forked edge the fork node sits in "Unlinked",
      // which re-centers a row (x) but must not move any node to another rank.
      return `${n.y}`
    }
    const posWith = [AGENT_A, AGENT_B, GHOST, WF_AGENT].map(at)
    first.unmount()
    dagre.graphs.length = 0

    const topologyOnly = { ...full, edges: full.edges.filter((e) => e.kind === 'spawned' || e.kind === 'member') }
    renderGraph({ graph: topologyOnly })
    await findGraphNode(AGENT_B)
    expect([...dagreEdges(dagre)].sort()).toEqual([...edgesWith].sort())
    expect([AGENT_A, AGENT_B, GHOST, WF_AGENT].map(at)).toEqual(posWith)
  })

  it('a self-link, a cycle, or a second parent puts no edge for that node into the dagre input', async () => {
    const C = 'c0c1c2c3c4c5c6c7c'
    const D = 'd0d1d2d3d4d5d6d7d'
    const graph = graphOf(
      [node(AGENT_A), node(AGENT_B), node(GHOST), node(C), node(D)],
      [
        edge('spawned', AGENT_A, AGENT_A), // self-link
        edge('spawned', SESSION, GHOST),
        edge('spawned', SESSION, AGENT_B), // B: two parents
        edge('spawned', GHOST, AGENT_B),
        edge('spawned', C, D), // C and D: a cycle
        edge('spawned', D, C),
      ],
    )
    renderGraph({ graph })
    for (const id of [AGENT_A, AGENT_B, GHOST, C, D]) await findGraphNode(id)
    expect([...dagreEdges(dagre, [SESSION, AGENT_A, AGENT_B, GHOST, C, D])]).toEqual([`${SESSION}>${GHOST}`])
  })

  it('steps of one batch share a rank; two adjacent steps without a message id do not', async () => {
    const items = manySteps(6).map((s, i) => (i >= 2 && i <= 4 ? { ...s, parallel_group: 'msg_batch_1' } : s))
    serveSteps(() => pageOf(items))
    renderGraph({ graph: ccGraph(), showToolCalls: true })
    await waitFor(() => expect(stepEls()).toHaveLength(6), { timeout: 2000 })
    const g = layoutWith(dagre, 'toolu_step_2')
    const axis = ['LR', 'RL'].includes(String(g.graph()?.rankdir ?? 'TB').toUpperCase()) ? 'x' : 'y'
    const rank = (i: number) => g.node(dagreId(g, `toolu_step_${i}`)!)[axis]
    expect(rank(3)).toBe(rank(2))
    expect(rank(4)).toBe(rank(2))
    expect(rank(1)).not.toBe(rank(0))
    expect(rank(2)).not.toBe(rank(1))
  })
})

// ---------------------------------------------------------------- G4

const stepNumbers = () => stepEls().map((s) => Number((s.textContent ?? '').match(/cmd (\d+)/)?.[1]))
const range = (from: number, n: number) => Array.from({ length: n }, (_, i) => from + i)
const layoutSteps = () => {
  const g = dagre.last()
  return g ? g.nodes().filter((v) => v.includes('toolu_step_')).length : 0
}

describe('G4: limits on step nodes (46 P1-19)', () => {
  it("Tool calls shows one page of the anchor's own calls; the request asks for at most 50", async () => {
    const log = serveSteps(() => pageOf(manySteps(50)))
    renderGraph({ graph: ccGraph(), showToolCalls: true })
    await waitFor(() => expect(stepEls()).toHaveLength(50), { timeout: 2000 })
    expect(stepNumbers()).toEqual(range(0, 50))
    expect(log.length).toBeGreaterThan(0)
    for (const url of log) {
      expect(url.searchParams.get('agent_id')).toBe(null)
      expect(Number(url.searchParams.get('limit'))).toBeLessThanOrEqual(50)
    }
  })

  // jsdom draws about 20 ms per step node (a browser draws a 200-agent graph in 76 ms, P4), so
  // 250 steps take about 5 s alone and over 15 s under parallel check runs.
  it('never more than 200 step nodes, on the page and in the layout input', { timeout: 30_000 }, async () => {
    serveSteps(() => pageOf(manySteps(250)))
    renderGraph({ graph: ccGraph(), showToolCalls: true })
    await waitFor(() => expect(stepEls().length).toBeGreaterThan(0), { timeout: 10_000 })
    await settle()
    expect(stepEls().length).toBeLessThanOrEqual(200)
    expect(layoutSteps()).toBeGreaterThan(0)
    expect(layoutSteps()).toBeLessThanOrEqual(200)
  })

  it('"Earlier" and "Later" replace the steps, never add to them', async () => {
    const log = serveSteps((url) =>
      url.searchParams.get('cursor') === 'p1' ? pageOf(manySteps(50, 0), { after: 'p2' }) : pageOf(manySteps(50, 50), { before: 'p1' }),
    )
    renderGraph({ graph: ccGraph(), showToolCalls: true })
    // The last page first (S19).
    await waitFor(() => expect(stepNumbers()).toEqual(range(50, 50)), { timeout: 2000 })
    expect(log[0].searchParams.get('from')).toBe('end')

    fireEvent.click(screen.getByRole('button', { name: 'Earlier' }))
    await waitFor(() => expect(stepNumbers()).toEqual(range(0, 50)), { timeout: 2000 })
    expect(layoutSteps()).toBeLessThanOrEqual(50)

    fireEvent.click(screen.getByRole('button', { name: 'Later' }))
    await waitFor(() => expect(stepNumbers()).toEqual(range(50, 50)), { timeout: 2000 })
    expect(layoutSteps()).toBeLessThanOrEqual(50)
  })

  it("one scope at a time: opening B's calls closes A's", async () => {
    const log = serveSteps((url) => {
      const agent = url.searchParams.get('agent_id')
      return pageOf(agent === AGENT_B ? manySteps(3, 100, AGENT_B) : manySteps(3, 0, agent))
    })
    const { rerenderGraph } = renderGraph({ graph: ccGraph(), focus: AGENT_A, showToolCalls: true })
    await waitFor(() => expect(stepNumbers()).toEqual([0, 1, 2]), { timeout: 2000 })
    rerenderGraph({ focus: AGENT_B })
    await waitFor(() => expect(stepNumbers()).toEqual([100, 101, 102]), { timeout: 2000 })
    expect(layoutSteps()).toBe(3)
    expect(new Set(log.map((u) => u.searchParams.get('agent_id')))).toEqual(new Set([AGENT_A, AGENT_B]))
  })

  it("Tool calls on asks only for the anchor's calls, never one request per node", async () => {
    const log = serveSteps(() => pageOf(manySteps(2)))
    renderGraph({ graph: wideGraph(60), showToolCalls: true })
    await waitFor(() => expect(stepEls()).toHaveLength(2), { timeout: 2000 })
    await settle(100)
    expect(graphNodes().length).toBeGreaterThanOrEqual(60)
    expect(log.length).toBeGreaterThan(0)
    expect(log.every((u) => u.searchParams.get('agent_id') === null)).toBe(true)
  })
})

// ---------------------------------------------------------------- chips

describe("Chips: the anchor's own calls (46 P1-19, G6 words)", () => {
  it('"own calls", the top 3 tools as "<tool> (<N>)", then "more"', async () => {
    renderGraph({ graph: ccGraph(), focus: AGENT_A, showToolCalls: true })
    await waitFor(() => expect(graphText()).toContain('Read (5)'), { timeout: 2000 })
    const text = graphText()
    for (const words of ['own calls', 'Bash (3)', 'Grep (2)', 'more']) expect(text).toContain(words)
    // Only the top 3, and only the anchor's: B's Write calls never show.
    expect(text).not.toContain('Edit (1)')
    expect(text).not.toContain('Write (9)')
  })

  it('Tool calls off: the nodes show, with no chips and no steps request', async () => {
    const log = serveSteps(() => pageOf(manySteps(2)))
    renderGraph({ graph: ccGraph(), showToolCalls: false })
    await findGraphNode(AGENT_A)
    await settle(100)
    expect(graphText()).not.toContain('own calls')
    expect(stepEls()).toHaveLength(0)
    expect(log).toHaveLength(0)
  })
})

// ---------------------------------------------------------------- G9 (Graph)

const N = 120
let commits = 0
const onRender: ProfilerOnRenderCallback = (_id, phase) => {
  if (phase !== 'mount') commits += 1
}

type Controls = {
  settings: ReturnType<typeof useSettings>
  search: ReturnType<typeof useSearchPanel>
  bookmarks: ReturnType<typeof useBookmarks>
}
const canary = { renders: 0, controls: null as Controls | null }

/** Subscribes to all three contexts: proves that each flip happened. */
function Canary() {
  const controls = { settings: useSettings(), search: useSearchPanel(), bookmarks: useBookmarks() }
  useEffect(() => {
    canary.renders += 1
    canary.controls = controls
  })
  return null
}

/** Breaks invariant 1 on purpose: proves the counter sees a subscriber. */
function SettingsReader() {
  const { showCodeMode } = useSettings()
  return <span hidden>{String(showCodeMode)}</span>
}

const profiled = (extra?: ReactElement) => (ui: ReactElement) => (
  <>
    <Canary />
    <Profiler id="graph" onRender={onRender}>
      {ui}
      {extra}
    </Profiler>
  </>
)

describe('G9 (Graph): Graph nodes and step nodes do not follow the churning contexts (46 P1-19)', () => {
  beforeEach(() => {
    commits = 0
    canary.renders = 0
    canary.controls = null
  })

  it('the counter sees a subtree that reads a churning context (control)', async () => {
    renderGraph({ graph: wideGraph(N) }, profiled(<SettingsReader />))
    await waitFor(() => expect(canary.controls?.bookmarks.isLoaded).toBe(true))
    await settle()
    const before = commits
    await act(async () => canary.controls!.settings.setShowCodeMode(!canary.controls!.settings.showCodeMode))
    await settle()
    expect(commits - before).toBeGreaterThan(0)
  })

  it('flips of SettingsContext, SearchPanelContext, and BookmarksContext commit no Graph render; a prop change does', async () => {
    serveSteps(() => pageOf(manySteps(N)))
    const graph = wideGraph(N)
    const { rerenderGraph } = renderGraph({ graph, showToolCalls: true }, profiled())
    await waitFor(() => expect(canary.controls?.bookmarks.isLoaded).toBe(true))
    // The nodes and the step nodes show: the test is not about an empty graph.
    await waitFor(() => expect(stepEls()).toHaveLength(N), { timeout: 3000 })
    expect(graphNodes().length).toBeGreaterThanOrEqual(N)
    await settle()

    const before = commits
    const c = () => canary.controls!
    const flips: [string, () => unknown][] = [
      ['showCodeMode', () => c().settings.setShowCodeMode(!c().settings.showCodeMode)],
      ['expandAllTools', () => c().settings.setExpandAllTools(!c().settings.expandAllTools)],
      ['search panel', () => c().search.toggle()],
      ['context size', () => c().search.setContextSize(c().search.contextSize === 'full' ? 'snippet' : 'full')],
      ['bookmarks', () => c().bookmarks.reload()],
    ]
    // Each flip must reach the context subscribers (the canary) before the next one.
    for (const [name, flip] of flips) {
      const seen = canary.renders
      await act(async () => {
        await flip()
      })
      await waitFor(() => expect(canary.renders, name).toBeGreaterThan(seen))
      expect(commits - before, name).toBe(0)
    }
    await settle()
    expect(commits - before).toBe(0)

    // A prop change that changes the shown content re-renders.
    const id = graph.agents[7].id
    const changed = { ...graph, agents: graph.agents.map((a, i) => (i === 7 ? { ...a, description: 'Agent task seven, renamed' } : a)) }
    rerenderGraph({ graph: changed })
    await settle()
    expect(commits - before).toBeGreaterThan(0)
    const el = graphNode(id)!
    expect(`${el.getAttribute('aria-label')} ${el.textContent}`).toContain('Agent task seven, renamed')
  })
})
