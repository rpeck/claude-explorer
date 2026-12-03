/* eslint-disable react-refresh/only-export-components -- safe: test helper module, not a component module. */
/**
 * Helpers for the P1-19 tests (issue #46): the Graph of a subagent graph.
 * The synthetic data, the MSW handlers, and the Activity page render come
 * from the P1-18 harness (`../subagentsTab/harness`); this file adds the
 * Graph's own names.
 *
 * ASSUMED NAMES (pinned here, so the combine can adapt them in one place):
 * - `AgentGraph` keeps the P1-14 props (`graph`, `focus`, `showSubagents`,
 *   `showToolCalls`, `onOpen`, `onFocus`) and renders one element with
 *   `data-testid="agent-graph"`, inside the `ZoomPanPane` ("Zoom in", "Fit").
 * - A node is a `<button>` (or `role="button"`) with `data-node-id` =
 *   `SubagentNode.id` and a unique `aria-label`. Its icon is an `<svg>` in it
 *   (lucide); a fork's svg classes differ from an agent's.
 * - An edge is an element with `data-edge-kind` = `SubagentEdge.kind`. Its
 *   style is its own and its descendants' `class`, `style`, `stroke`,
 *   `stroke-dasharray`, and `marker-end` attributes. "On top" = later in
 *   document order than every topology edge.
 * - A step node (Tool calls on) has `data-testid="agent-graph-step"` and shows
 *   its `input_summary`. The chips are text in the graph: "own calls",
 *   "<tool> (<N>)", "more" (ui-words §1). Paging: buttons "Earlier", "Later".
 * - The layout uses `@dagrejs/dagre` (`Graph` from the package or its
 *   `graphlib`); every node and step node is a dagre node whose id contains
 *   the `SubagentNode.id` or the step's `tool_use_id`.
 * - The anchor's calls follow the Tree (UX.md §23): one page of the anchor's
 *   own calls (the session, or the node in `focus`), from `useSteps`.
 */
import type { ReactElement, ReactNode } from 'react'
import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import { Graph } from '@dagrejs/dagre'
import { server } from '../mocks/server'
import { AgentGraph, type AgentGraphProps } from '@/components/subagents/AgentGraph'
import type { StepsPage, SubagentGraph } from '@/lib/types'
import { Providers, SESSION, step, stepsPage } from '../subagentsTab/harness'

export * from '../subagentsTab/harness'

// ---------------------------------------------------------------- render

const newClient = () => new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })

/** The Graph alone, with the P1-14 props. `rerenderGraph` keeps the providers. */
export function renderGraph(props: Partial<AgentGraphProps> & { graph: SubagentGraph }, wrap?: (ui: ReactElement) => ReactElement) {
  const full: AgentGraphProps = {
    focus: null,
    showSubagents: true,
    showToolCalls: false,
    onOpen: () => {},
    onFocus: () => {},
    ...props,
  }
  const qc = newClient()
  const Wrapper = ({ children }: { children: ReactNode }) => (
    <Providers qc={qc} url={`/conversations/${props.graph.session_uuid}`}>
      {children}
    </Providers>
  )
  const ui = (p: AgentGraphProps) => (wrap ? wrap(<AgentGraph {...p} />) : <AgentGraph {...p} />)
  const result = render(ui(full), { wrapper: Wrapper })
  return { ...result, rerenderGraph: (next: Partial<AgentGraphProps>) => result.rerender(ui({ ...full, ...next })) }
}

// ---------------------------------------------------------------- graph queries

export const graphRoot = () => document.querySelector<HTMLElement>('[data-testid="agent-graph"]')
export const findGraph = () => screen.findByTestId('agent-graph', {}, { timeout: 2000 })

export function graphNodes(): HTMLElement[] {
  return [...(graphRoot()?.querySelectorAll<HTMLElement>('[data-node-id]') ?? [])]
}

export function graphNode(id: string): HTMLElement | undefined {
  return graphNodes().find((n) => n.getAttribute('data-node-id') === id)
}

export async function findGraphNode(id: string): Promise<HTMLElement> {
  let el: HTMLElement | undefined
  await waitFor(() => {
    el = graphNode(id)
    if (!el) throw new Error(`no graph node ${id}`)
  }, { timeout: 2000 })
  return el!
}

export const isButton = (el: Element) => el.tagName === 'BUTTON' || el.getAttribute('role') === 'button'

export function edgesOf(kind: string): Element[] {
  return [...(graphRoot()?.querySelectorAll(`[data-testid="agent-graph-edge"][data-kind="${kind}"]`) ?? [])]
}

const STYLE_ATTRS = ['class', 'style', 'stroke', 'stroke-dasharray', 'marker-end']

/** The drawing style of an edge element: its own and its descendants' style attributes. */
export function edgeStyle(el: Element): string {
  return [el, ...el.querySelectorAll('*')]
    .map((e) => STYLE_ATTRS.map((a) => `${a}=${e.getAttribute(a) ?? ''}`).join(';'))
    .join('|')
}

export const svgClassesIn = (el: Element) =>
  new Set([...el.querySelectorAll('svg')].flatMap((s) => (s.getAttribute('class') ?? '').split(/\s+/).filter(Boolean)))

export const stepEls = () => [...(graphRoot()?.querySelectorAll<HTMLElement>('[data-testid="agent-graph-step"]') ?? [])]

export const graphText = () => (graphRoot()?.textContent ?? '').replace(/\s+/g, ' ')

// ---------------------------------------------------------------- dagre spy

export interface DagreLog {
  /** Every dagre graph the code built, in order. */
  graphs: Graph[]
  /** The last graph that got a node: the layout of the current render. */
  last: () => Graph | undefined
}

/**
 * Record the graphs that the app passes to dagre's `layout` (call in `beforeEach`).
 *
 * The test file mocks `@dagrejs/dagre` so that `layout` pushes its graph onto
 * `globalThis.__dagreLayouts` (see AgentGraph.test.tsx). A spy on every `Graph`
 * also caught dagre's own inner layout graphs, whose helper edges are not the app's.
 */
export function spyDagre(): DagreLog {
  const graphs: Graph[] = []
  ;(globalThis as { __dagreLayouts?: Graph[] }).__dagreLayouts = graphs
  return { graphs, last: () => graphs.at(-1) }
}

/** The dagre graph that holds the node `id` (the latest one). */
export function layoutWith(log: DagreLog, id: string): Graph {
  const g = [...log.graphs].reverse().find((x) => x.nodes().some((v) => v.includes(id)))
  if (!g) throw new Error(`no dagre graph holds ${id}; graphs: ${log.graphs.map((x) => x.nodes().join(',')).join(' / ')}`)
  return g
}

/** The dagre node id that stands for `id`. */
export function dagreId(g: Graph, id: string): string | undefined {
  return g.nodes().find((v) => v.includes(id))
}

// ---------------------------------------------------------------- steps

/** `n` steps of the session's own calls, ids `toolu_step_<i>`, text `cmd <i>`. */
export function manySteps(n: number, from = 0, agentId: string | null = null) {
  return Array.from({ length: n }, (_, i) =>
    step({
      tool_use_id: `toolu_step_${from + i}`,
      position: from + i,
      input_summary: `cmd ${from + i}`,
      locator: { session_uuid: SESSION, agent_id: agentId, message_uuid: `m-${from + i}` },
    }),
  )
}

/** A page with cursors. */
export function pageOf(items: StepsPage['items'], cursors: { before?: string | null; after?: string | null } = {}): StepsPage {
  return { ...stepsPage(items, { Bash: items.length }), cursor_before: cursors.before ?? null, cursor_after: cursors.after ?? null }
}

/** Serve `/steps` from `fn` (it wins over the P1-18 handler); every request is logged in `log`. */
export function serveSteps(fn: (url: URL) => StepsPage, log: URL[] = []): URL[] {
  server.use(
    http.get('/api/conversations/:uuid/steps', ({ request }) => {
      const url = new URL(request.url)
      log.push(url)
      return HttpResponse.json(fn(url))
    }),
  )
  return log
}
