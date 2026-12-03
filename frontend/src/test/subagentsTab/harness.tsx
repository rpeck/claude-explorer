/* eslint-disable react-refresh/only-export-components -- safe: test helper module, not a component module. */
/**
 * Synthetic data, MSW handlers, and render helpers for the P1-18 tests
 * (issue #46): the Subagents tab and the Tree. The data follows the contract
 * types (PLANS/contracts/46-phase1/models.md §4.7 to §4.14).
 *
 * ASSUMED NAMES (pinned here, so the combine can adapt them in one place):
 * - `AgentTree` keeps the P1-14 props (`graph`, `focus`, `showSubagents`,
 *   `showToolCalls`, `onOpen`, `onFocus`) and renders an ARIA tree:
 *   one `role="tree"`, one `role="treeitem"` per shown row.
 * - A node row carries `data-node-id={SubagentNode.id}`. Group rows
 *   ("Unlinked", "Internal runs (N)") and the "Workflow: <name>" row are found
 *   by their own text. A group row is a treeitem with `aria-expanded`.
 * - Nesting: either nested treeitems (DOM) or flat treeitems with `aria-level`;
 *   `parentRow` handles both.
 * - The selected row has `aria-selected="true"` (or is the tree's
 *   `aria-activedescendant`). Keys go to the focused element inside the tree.
 * - A node's icon is an `<svg>` in its row (lucide); a fork's svg classes differ
 *   from an agent's.
 * - The tab's controls are found by role (switch, checkbox, radio, button) and
 *   their ui-words name: "Tree", "Graph", "Subagents", "Tool calls". "On" is
 *   `aria-checked`, `aria-pressed`, `aria-selected`, `checked`, or Radix
 *   `data-state`. The disabled tooltip is a `title` or an `aria-describedby`.
 * - The tab learns the center's source from the conversation detail
 *   (`GET /api/conversations/<uuid>`), as `CodeModeTab` does.
 * - The view and the two switches are saved through `usePreferences`
 *   (G10 A); the key names are not assumed.
 */
import type { ReactElement, ReactNode } from 'react'
import { expect } from 'vitest'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { http, HttpResponse } from 'msw'
import { server } from '../mocks/server'
import { ActivityPage } from '@/components/messages/ActivityPage'
import { AgentTree, type AgentTreeProps } from '@/components/subagents/AgentTree'
import { SettingsProvider } from '@/contexts/SettingsContext'
import { SourceFilterProvider } from '@/contexts/SourceFilterContext'
import { FilterProvider } from '@/contexts/FilterContext'
import { BookmarkProvider } from '@/contexts/BookmarkContext'
import { SearchPinProvider } from '@/contexts/SearchPinContext'
import { SearchPanelProvider } from '@/contexts/SearchPanelContext'
import { KeyboardNavigationProvider } from '@/contexts/KeyboardNavigationContext'
import { ConversationListViewProvider } from '@/hooks/useConversationListView'
import type {
  ConversationSource,
  Invocation,
  Step,
  StepsPage,
  SubagentEdge,
  SubagentGraph,
  SubagentNode,
  WorkflowNode,
} from '@/lib/types'

// ---------------------------------------------------------------- ids

export const SESSION = '11111111-1111-4111-8111-111111111111'
export const AGENT_A = 'a47f122549f03fce6'
export const AGENT_B = 'a0b1c2d3e4f5a6b7c' // spawned by AGENT_A
export const GHOST = 'a9e1c0d2b3f4a5b6c'
export const UNLINKED = 'a1d2e3f4a5b6c7d8e'
export const RUN_ID = 'wf_46000001-0a1'
export const WF_AGENT = 'b1c2d3e4f5a6b7c8d'
export const COMPACT = 'acompact-5f3a9c'
export const ASIDE = 'aside_question-7b2e1f'
export const FORK = '22222222-2222-4222-8222-222222222222'
export const CONTINUED = '44444444-4444-4444-8444-444444444444'
export const DESKTOP = '55555555-5555-4555-8555-555555555555'
export const COWORK = '66666666-6666-4666-8666-666666666666'
export const CODEX_ROOT = '77777777-7777-4777-8777-777777777777'
export const CODEX_CHILD = '33333333-3333-4333-8333-333333333333'
export const CODEX_GRANDCHILD = '88888888-8888-4888-8888-888888888888'
export const CODEX_REVIEW = '99999999-9999-4999-8999-999999999999'
export const CODEX_COMPACT = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'

// ---------------------------------------------------------------- data

export function inv(outcome: string): Invocation {
  return { tool_use_id: 'toolu_01AAAAAAAAAAAAAAAAAAAAAA', prompt_id: null, kind: 'spawn', outcome, usage: null }
}

export function node(id: string, extra: Partial<SubagentNode> = {}, session = SESSION): SubagentNode {
  return {
    id,
    kind: 'agent',
    source: 'CLAUDE_CODE',
    locator: { session_uuid: session, agent_id: id, message_uuid: null },
    title: null,
    agent_type: null,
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

/** A conversation node (Codex thread, fork, continued): opens `/conversations/<id>`. */
export function convNode(id: string, extra: Partial<SubagentNode>): SubagentNode {
  return node(id, { locator: { session_uuid: id, agent_id: null, message_uuid: null }, ...extra })
}

export function edge(kind: SubagentEdge['kind'], source: string, target: string): SubagentEdge {
  return { kind, source, target, tool_use_id: null, message_uuid: null }
}

export function graphOf(agents: SubagentNode[], edges: SubagentEdge[], workflows: WorkflowNode[] = [], extra: Partial<SubagentGraph> = {}): SubagentGraph {
  return { session_uuid: SESSION, source: 'CLAUDE_CODE', agents, workflows, edges, diagnostics: [], ...extra }
}

export const internalNodes = () => [
  node(COMPACT, { kind: 'internal', internal_kind: 'compact', caller_kind: 'unknown', caller_id: null, link_quality: 'unresolved' }),
  node(ASIDE, { kind: 'internal', internal_kind: 'aside_question', caller_kind: 'unknown', caller_id: null, link_quality: 'unresolved' }),
]

/**
 * A Claude Code session with every node kind: A spawns B; a ghost; a workflow
 * run with one agent; an unlinked agent; two internal runs; a fork; a
 * continuation.
 */
export function ccGraph(): SubagentGraph {
  return graphOf(
    [
      node(AGENT_A, { agent_type: 'general-purpose', description: 'List the files', invocations: [inv('completed')] }),
      node(AGENT_B, { agent_type: 'Explore', description: 'Read the parser', caller_kind: 'agent', caller_id: AGENT_A, invocations: [inv('launched')] }),
      node(GHOST, { kind: 'ghost', transcript_state: 'missing' }),
      node(WF_AGENT, { kind: 'workflow', caller_kind: 'workflow', caller_id: RUN_ID, workflow_run_id: RUN_ID, workflow_phase: 'lint', invocations: [inv('future_state_x')] }),
      node(UNLINKED, { description: 'Orphan task', caller_kind: 'unknown', caller_id: null, link_quality: 'unresolved' }),
      ...internalNodes(),
      convNode(FORK, { kind: 'fork', title: 'Try the other parser', caller_kind: 'unknown', caller_id: null, link_quality: 'unresolved' }),
      convNode(CONTINUED, { kind: 'continued', title: 'Refactor the parser, part 2', caller_kind: 'unknown', caller_id: null, link_quality: 'unresolved' }),
    ],
    [
      edge('spawned', SESSION, AGENT_A),
      edge('spawned', AGENT_A, AGENT_B),
      edge('spawned', SESSION, GHOST),
      edge('spawned', SESSION, RUN_ID),
      edge('member', RUN_ID, WF_AGENT),
      edge('forked', SESSION, FORK),
      edge('continued', SESSION, CONTINUED),
    ],
    [{ run_id: RUN_ID, name: 'review-and-fix', summary: null, tool_use_id: null, agent_ids: [WF_AGENT] }],
  )
}

export const internalOnlyGraph = () => graphOf(internalNodes(), [])
export const ghostOnlyGraph = () => graphOf([node(GHOST, { kind: 'ghost', transcript_state: 'missing' })], [edge('spawned', SESSION, GHOST)])
export const emptyGraph = () => graphOf([], [])

/** `n` agents spawned by the session. */
export function wideGraph(n: number): SubagentGraph {
  const ids = Array.from({ length: n }, (_, i) => `a${String(i).padStart(16, '0')}`)
  return graphOf(
    ids.map((id, i) => node(id, { agent_type: 'general-purpose', description: `Agent task ${i}` })),
    ids.map((id) => edge('spawned', SESSION, id)),
  )
}

/** A Codex tree: root spawns a child (which spawns a grandchild) and a review thread; one compact thread. */
export function codexGraph(): SubagentGraph {
  const codex = (id: string, extra: Partial<SubagentNode>) => convNode(id, { source: 'CODEX', caller_id: CODEX_ROOT, ...extra })
  return graphOf(
    [
      codex(CODEX_CHILD, { agent_type: 'worker', title: 'Count the tests', invocations: [inv('launched')] }),
      codex(CODEX_GRANDCHILD, { agent_type: 'worker', title: 'Count the slow tests', caller_kind: 'agent', caller_id: CODEX_CHILD }),
      codex(CODEX_REVIEW, { agent_type: 'review', title: 'Review the diff', link_quality: 'unresolved' }),
      codex(CODEX_COMPACT, { kind: 'internal', internal_kind: 'compact', caller_kind: 'unknown', caller_id: null, link_quality: 'unresolved' }),
    ],
    [
      edge('spawned', CODEX_ROOT, CODEX_CHILD),
      edge('spawned', CODEX_CHILD, CODEX_GRANDCHILD),
      edge('spawned', CODEX_ROOT, CODEX_REVIEW),
    ],
    [],
    { session_uuid: CODEX_ROOT, source: 'CODEX' },
  )
}

export function step(over: Partial<Step>): Step {
  return {
    locator: { session_uuid: SESSION, agent_id: null, message_uuid: 'm-0102' },
    tool_use_id: 'toolu_01FFFFFFFFFFFFFFFFFFFFFF',
    position: 0,
    prompt_id: null,
    name: 'Bash',
    input_summary: 'ls src',
    target: null,
    parallel_group: null,
    result_state: 'present',
    is_error: null,
    started_at: null,
    ended_at: null,
    elapsed_ms: null,
    turn_index: null,
    batch_size: null,
    ...over,
  }
}

export function stepsPage(items: Step[], callsByTool: Record<string, number>, errorCount = 0): StepsPage {
  return {
    items,
    cursor_before: null,
    cursor_after: null,
    total_count: items.length,
    aggregates: { calls_by_tool: callsByTool, error_count: errorCount, tokens: { input_tokens: null, output_tokens: null, cache_creation_input_tokens: null, cache_read_input_tokens: null, total_tokens: null } },
    coverage: { records: items.length, records_with_usage: 0 },
    diagnostics: [],
  }
}

/**
 * Steps per scope: the session's own calls (a Bash call and the Agent call
 * that spawned A), A's calls (G6 chips), and B's calls with an error that the
 * user never opens (G7).
 */
export function defaultSteps(agentId: string | null): StepsPage {
  if (agentId === AGENT_A)
    return stepsPage([step({ name: 'Read', input_summary: 'src/parser.py', locator: { session_uuid: SESSION, agent_id: AGENT_A, message_uuid: 'm-0201' } })], { Read: 5, Bash: 3, Grep: 2, Edit: 1 })
  if (agentId === AGENT_B)
    return stepsPage([step({ name: 'Write', input_summary: 'out.txt', is_error: true })], { Write: 9 }, 1)
  return stepsPage(
    [
      step({ name: 'Bash', input_summary: 'ls src', is_error: null }),
      step({ name: 'Agent', input_summary: 'List the files', target: AGENT_A, position: 1, tool_use_id: 'toolu_01AAAAAAAAAAAAAAAAAAAAAA' }),
    ],
    { Bash: 1, Agent: 1 },
  )
}

// ---------------------------------------------------------------- MSW

export interface Served {
  graph: URL[]
  steps: URL[]
  detail: string[]
  prefs: Record<string, unknown>
}

/** The server-side preferences record; survives a remount (G10). */
export const serverPrefs: Record<string, unknown> = {}

const SOURCES: Record<string, ConversationSource> = {
  [SESSION]: 'CLAUDE_CODE',
  [DESKTOP]: 'CLAUDE_AI',
  [COWORK]: 'CLAUDE_COWORK',
  [CODEX_ROOT]: 'CODEX',
  [CODEX_CHILD]: 'CODEX',
}

/**
 * Serve the routes the tab calls. `graphs` maps a center to its graph; a Codex
 * child gets its root's graph (CX3). Every request is logged.
 */
export function serve(graphs: Record<string, SubagentGraph> = { [SESSION]: ccGraph() }, steps = defaultSteps): Served {
  const served: Served = { graph: [], steps: [], detail: [], prefs: serverPrefs }
  server.use(
    http.get('/api/preferences', () => HttpResponse.json({ version: 1, data: serverPrefs })),
    http.patch('/api/preferences', async ({ request }) => {
      const json = (await request.json()) as { data?: Record<string, unknown> }
      Object.assign(serverPrefs, json.data ?? {})
      return HttpResponse.json({ version: 1, data: serverPrefs })
    }),
    http.put('/api/preferences', async ({ request }) => {
      const json = (await request.json()) as { data?: Record<string, unknown> }
      Object.assign(serverPrefs, json.data ?? {})
      return HttpResponse.json({ version: 1, data: serverPrefs })
    }),
    http.get('/api/bookmarks', () => HttpResponse.json({ bookmarks: [] })),
    http.get('/api/orgs', () => HttpResponse.json([])),
    http.get('/api/search', () => HttpResponse.json({ results: [], total_messages_matched: 0, returned_messages: 0, truncated: false })),
    http.get('/api/conversations/:uuid/subagents', ({ params, request }) => {
      served.graph.push(new URL(request.url))
      const uuid = String(params.uuid)
      const g = graphs[uuid] ?? (uuid === CODEX_CHILD ? graphs[CODEX_ROOT] : undefined)
      return g ? HttpResponse.json(g) : new HttpResponse(null, { status: 404 })
    }),
    http.get('/api/conversations/:uuid/steps', ({ request }) => {
      const url = new URL(request.url)
      served.steps.push(url)
      return HttpResponse.json(steps(url.searchParams.get('agent_id')))
    }),
    http.get('/api/conversations/:uuid', ({ params }) => {
      const uuid = String(params.uuid)
      served.detail.push(uuid)
      const source = SOURCES[uuid]
      if (!source) return new HttpResponse(null, { status: 404 })
      return HttpResponse.json({
        uuid,
        name: `Session ${uuid.slice(0, 4)}`,
        model: null,
        created_at: '2026-11-20T10:00:00Z',
        updated_at: '2026-11-20T10:05:00Z',
        is_starred: false,
        message_count: 2,
        has_branches: false,
        source,
        summary: '',
        human_message_count: 1,
        messages: [],
        current_leaf_message_uuid: '',
      })
    }),
  )
  return served
}

// ---------------------------------------------------------------- localStorage

// This jsdom has no working localStorage; usePreferences writes through it.
export const localStore = new Map<string, string>()
Object.defineProperty(window, 'localStorage', {
  configurable: true,
  value: {
    getItem: (k: string) => localStore.get(k) ?? null,
    setItem: (k: string, v: string) => void localStore.set(k, v),
    removeItem: (k: string) => void localStore.delete(k),
    clear: () => localStore.clear(),
    key: (i: number) => [...localStore.keys()][i] ?? null,
    get length() {
      return localStore.size
    },
  },
})

/** Reset both preference stores; `keyboardMode` presets the key set (R20). */
export function resetPrefs(prefs: Record<string, unknown> = {}) {
  localStore.clear()
  for (const k of Object.keys(serverPrefs)) delete serverPrefs[k]
  Object.assign(serverPrefs, prefs)
  for (const [k, v] of Object.entries(prefs)) localStore.set(k, JSON.stringify(v))
}

// ---------------------------------------------------------------- render

function LocationProbe() {
  const loc = useLocation()
  return <div data-testid="location" data-path={loc.pathname} data-search={loc.search} hidden />
}

export function currentPath(): string {
  return document.querySelector('[data-testid="location"]')?.getAttribute('data-path') ?? ''
}

export function Providers({ children, qc, url }: { children: ReactNode; qc: QueryClient; url: string }) {
  return (
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[url]}>
        <SettingsProvider>
          <SourceFilterProvider>
            <FilterProvider>
              <BookmarkProvider>
                <SearchPinProvider>
                  <SearchPanelProvider>
                    <KeyboardNavigationProvider>
                      <ConversationListViewProvider>
                        {children}
                        <LocationProbe />
                      </ConversationListViewProvider>
                    </KeyboardNavigationProvider>
                  </SearchPanelProvider>
                </SearchPinProvider>
              </BookmarkProvider>
            </FilterProvider>
          </SourceFilterProvider>
        </SettingsProvider>
      </MemoryRouter>
    </QueryClientProvider>
  )
}

const newClient = () => new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })

/** The whole Activity page at `url` (a new query client each call). */
export function renderActivity(url: string) {
  const qc = newClient()
  return render(
    <Providers qc={qc} url={url}>
      <Routes>
        <Route path="/activity" element={<ActivityPage />} />
        <Route path="*" element={<div data-testid="elsewhere" />} />
      </Routes>
    </Providers>,
  )
}

export const subagentsUrl = (center: string | null, extra = '') =>
  `/activity?tab=subagents${center ? `&center=${center}` : ''}${extra}`

/** The Tree alone, with the P1-14 props. `rerenderTree` keeps the providers and the callbacks. */
export function renderTree(props: Partial<AgentTreeProps> & { graph: SubagentGraph }, wrap?: (ui: ReactElement) => ReactElement) {
  const full: AgentTreeProps = {
    focus: null,
    showSubagents: true,
    showToolCalls: false,
    onOpen: () => {},
    onFocus: () => {},
    ...props,
  }
  const qc = newClient()
  const url = `/conversations/${props.graph.session_uuid}`
  const Wrapper = ({ children }: { children: ReactNode }) => (
    <Providers qc={qc} url={url}>
      {children}
    </Providers>
  )
  const ui = (p: AgentTreeProps) => (wrap ? wrap(<AgentTree {...p} />) : <AgentTree {...p} />)
  const result = render(ui(full), { wrapper: Wrapper })
  return { ...result, rerenderTree: (next: Partial<AgentTreeProps>) => result.rerender(ui({ ...full, ...next })) }
}

export async function settle(ms = 50) {
  await act(async () => {
    await new Promise((r) => setTimeout(r, ms))
  })
}

// ---------------------------------------------------------------- tree queries

export const tree = () => screen.getByRole('tree')
export const findTree = () => screen.findByRole('tree', {}, { timeout: 2000 })

/** Shown: in the DOM and not inside a hidden, aria-hidden, or display:none ancestor. */
export function isShown(el: Element): boolean {
  for (let e: Element | null = el; e; e = e.parentElement) {
    if (e.hasAttribute('hidden') || e.getAttribute('aria-hidden') === 'true') return false
    if ((e as HTMLElement).style?.display === 'none') return false
  }
  return el.isConnected
}

export function rows(): HTMLElement[] {
  return [...document.querySelectorAll<HTMLElement>('[role="treeitem"]')].filter(isShown)
}

export function rowsOf(id: string): HTMLElement[] {
  return rows().filter((r) => r.getAttribute('data-node-id') === id)
}

export function rowOf(id: string): HTMLElement | undefined {
  return rowsOf(id)[0]
}

/** The row's own text, without nested rows. */
export function ownText(row: HTMLElement): string {
  const copy = row.cloneNode(true) as HTMLElement
  copy.querySelectorAll('[role="treeitem"], [role="group"]').forEach((e) => e.remove())
  return (copy.textContent ?? '').replace(/\s+/g, ' ').trim()
}

export function rowByText(re: RegExp): HTMLElement | undefined {
  return rows().find((r) => re.test(ownText(r)))
}

export const unlinkedGroup = () => rowByText(/^Unlinked\b/)
export const internalGroup = () => rowByText(/Internal runs \(\d+\)/)

function levelOf(row: HTMLElement): number {
  const aria = row.getAttribute('aria-level')
  if (aria) return Number(aria)
  let level = 1
  for (let e = row.parentElement; e; e = e.parentElement) if (e.getAttribute('role') === 'treeitem') level += 1
  return level
}

/** The row's parent row: the enclosing treeitem, or the nearest earlier row with a lower `aria-level`. */
export function parentRow(row: HTMLElement): HTMLElement | null {
  const enclosing = row.parentElement?.closest<HTMLElement>('[role="treeitem"]')
  if (enclosing) return enclosing
  const all = [...document.querySelectorAll<HTMLElement>('[role="treeitem"]')]
  const level = levelOf(row)
  for (let i = all.indexOf(row) - 1; i >= 0; i -= 1) if (levelOf(all[i]) < level) return all[i]
  return null
}

export function ancestors(row: HTMLElement): HTMLElement[] {
  const out: HTMLElement[] = []
  for (let p = parentRow(row); p; p = parentRow(p)) out.push(p)
  return out
}

export function selectedRow(): HTMLElement | null {
  const t = screen.queryByRole('tree')
  const active = t?.getAttribute('aria-activedescendant')
  if (active) return document.getElementById(active)
  return rows().find((r) => r.getAttribute('aria-selected') === 'true') ?? null
}

/** Give the tree keyboard focus: its tabbable row, else the tree. */
export function focusTree() {
  const t = tree()
  const tabbable = t.querySelector<HTMLElement>('[role="treeitem"][tabindex="0"]')
  act(() => (tabbable ?? t).focus())
}

export function press(key: string, opts: { ctrlKey?: boolean; altKey?: boolean; shiftKey?: boolean } = {}) {
  const t = tree()
  const active = document.activeElement
  const target = active && t.contains(active) ? active : t
  fireEvent.keyDown(target, { key, ...opts })
}

/** Press ArrowDown until `match` is the selected row. */
export function moveTo(match: (row: HTMLElement) => boolean, max = 60): HTMLElement {
  for (let i = 0; i < max; i += 1) {
    const sel = selectedRow()
    if (sel && match(sel)) return sel
    press('ArrowDown')
  }
  throw new Error(`no row matched after ${max} ArrowDown presses; selected: ${selectedRow()?.outerHTML.slice(0, 200)}`)
}

export const svgClasses = (row: HTMLElement) =>
  new Set([...row.querySelectorAll('svg')].filter((s) => s.closest('[role="treeitem"]') === row).flatMap((s) => (s.getAttribute('class') ?? '').split(/\s+/).filter(Boolean)))

// ---------------------------------------------------------------- controls

const CONTROL_ROLES = ['switch', 'checkbox', 'radio', 'button', 'menuitemradio'] as const

export function queryControl(name: string): HTMLElement | null {
  for (const role of CONTROL_ROLES) {
    const found = screen.queryAllByRole(role, { name })
    if (found.length) return found[0]
  }
  return null
}

export async function findControl(name: string): Promise<HTMLElement> {
  let el: HTMLElement | null = null
  await waitFor(() => {
    el = queryControl(name)
    if (!el) throw new Error(`no control named "${name}"`)
  }, { timeout: 2000 })
  return el!
}

export function isOn(el: HTMLElement): boolean {
  return (
    el.getAttribute('aria-checked') === 'true' ||
    el.getAttribute('aria-pressed') === 'true' ||
    el.getAttribute('aria-selected') === 'true' ||
    (el as HTMLInputElement).checked === true ||
    ['on', 'checked', 'active'].includes(el.getAttribute('data-state') ?? '')
  )
}

export function isDisabled(el: HTMLElement): boolean {
  return (el as HTMLButtonElement).disabled === true || el.getAttribute('aria-disabled') === 'true'
}

export function tooltipOf(el: HTMLElement): string {
  const titled = el.closest<HTMLElement>('[title]')?.getAttribute('title')
  if (titled) return titled
  const ids = (el.getAttribute('aria-describedby') ?? '').split(/\s+/).filter(Boolean)
  return ids.map((id) => document.getElementById(id)?.textContent ?? '').join(' ') || (el.getAttribute('aria-description') ?? '')
}

/** Switch a control to `on`, by a click when it differs. */
export async function setControl(name: string, on: boolean) {
  const el = await findControl(name)
  if (isOn(el) !== on) fireEvent.click(el)
  await waitFor(() => expect(isOn(queryControl(name)!)).toBe(on))
}

/** Pick the Tree view (the Graph is the default for 50 agents or fewer, R18). */
export async function chooseTree() {
  await setControl('Tree', true)
  return findTree()
}
