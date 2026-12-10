/**
 * The Graph of a subagent graph (issue #46 P1-19; plan §3, old plan step
 * 1.6, decisions R6, R18, R20, S10, S11, S15, S16; UX.md §23 "Subagents
 * tab").
 *
 * - The same nodes, groups, folds, and focus as the Tree (agentTreeModel):
 *   "Session" on top, each node under its caller, "Unlinked" and "Internal
 *   runs (N)" as frames (the internal runs folded unless the session has
 *   only internal runs). The layout uses only topology edges; `forked`,
 *   `continued`, and `messaged` edges are dashed lines drawn over the
 *   layout (they never move a node), each kind with its own style (FK6).
 * - Nodes are buttons: a click or Enter opens the agent route or the
 *   conversation; on a workflow run or a group it folds or unfolds. Arrows,
 *   j/k, Home/End move; Right unfolds; Left folds or goes to the parent; Esc
 *   leaves focus. The node under the pointer or the keyboard shows its
 *   actions: "Focus", "Expand"/"Collapse", and with Tool calls on, "Calls".
 * - Tool calls (S15, S16): one scope at a time shows its calls as nodes
 *   under it in the pane, the anchor at first (one steps request, the last
 *   page); "Calls" on another node, or a new focus, moves them there. The
 *   switches win over the focus (no exceptions in UI controls): Subagents
 *   off shows only the session's own calls.
 * - Nodes are list-rendered (up to 295 agents): memoized, with stable props,
 *   and no useContext (AGENTS.md "Performance Work", invariant 1).
 */
import { memo, useCallback, useEffect, useMemo, useState, type KeyboardEvent, type MouseEvent } from 'react'
import { ChevronDown, ChevronRight } from 'lucide-react'
import { useNavigate } from 'react-router'
import type { SubagentGraph, SubagentNode } from '@/lib/types'
import { useSteps } from '@/hooks/useSteps'
import { ZoomPanPane } from '@/components/graph/ZoomPanPane'
import { outcomeClass, outcomeWords } from '@/components/message/blocks/agentFormat'
import { buildTreeModel, entryWords, INTERNAL, isFocusable, nodeFacts, visibleRows, type TreeEntry, type TreeRow } from './agentTreeModel'
import { CLUSTER_HEAD, layoutAgentGraph, nodeAriaLabels, stepRanks, type LaidEdge } from './agentGraphModel'
import { AgentGraphSteps, StepNode } from './AgentGraphSteps'
import { EntryIcon, FocusPath } from './AgentTreeParts'

export interface AgentGraphProps {
  graph: SubagentGraph
  focus: string | null
  showSubagents: boolean
  showToolCalls: boolean
  /** Open a node's agent route or conversation; null = the session. */
  onOpen: (node: SubagentNode | null) => void
  onFocus: (id: string | null) => void
  /** "Show calls": turn Tool calls on while focused. */
  onShowCalls?: () => void
}

interface AnchorView {
  /** Keys whose open state differs from the default. */
  toggled: ReadonlySet<string>
  selected: string
  /** The scope whose calls show; undefined = the anchor, null = none. */
  calls?: string | null
}

const NO_KEYS: ReadonlySet<string> = new Set()
const nodeDomId = (key: string) => `agent-graph-node-${key}`

/** The dash pattern and color of each edge kind; only topology edges are solid (FK6). */
const EDGE_STYLE: Record<string, { dash?: string; cls: string }> = {
  spawned: { cls: 'stroke-zinc-400 dark:stroke-zinc-500' },
  member: { cls: 'stroke-zinc-400 dark:stroke-zinc-500' },
  forked: { dash: '8 4', cls: 'stroke-violet-500' },
  continued: { dash: '2 4', cls: 'stroke-sky-500' },
  messaged: { dash: '1 3', cls: 'stroke-amber-500' },
}

export const AgentGraph = memo(function AgentGraph({ graph, focus, showSubagents, showToolCalls, onOpen, onFocus, onShowCalls }: AgentGraphProps) {
  const model = useMemo(() => buildTreeModel(graph), [graph])
  // The switches win over the focus: with Subagents off, no node shows, the focused one included.
  const focused = showSubagents && focus !== null && isFocusable(model.entries.get(focus))
  const unknownFocus = showSubagents && focus !== null && focus !== model.root && !focused
  const anchor = focused ? focus : model.root
  const [views, setViews] = useState<Record<string, AnchorView>>({})
  const view = views[anchor] ?? { toggled: NO_KEYS, selected: anchor }

  const isExpanded = useCallback(
    (key: string) => (key === INTERNAL ? model.internalOnly : !focused || key === anchor) !== view.toggled.has(key),
    [model, focused, anchor, view.toggled],
  )
  const rows = useMemo(() => (showSubagents ? visibleRows(model, anchor, isExpanded) : []), [showSubagents, model, anchor, isExpanded])
  const labels = useMemo(() => nodeAriaLabels(model, rows.map((r) => r.key)), [model, rows])
  const rowOf = useMemo(() => new Map(rows.map((r) => [r.key, r])), [rows])

  const update = useCallback(
    (fn: (v: AnchorView) => AnchorView) =>
      setViews((all) => ({ ...all, [anchor]: fn(all[anchor] ?? { toggled: NO_KEYS, selected: anchor }) })),
    [anchor],
  )
  const select = useCallback((key: string) => update((v) => (v.selected === key ? v : { ...v, selected: key })), [update])
  const toggle = useCallback(
    (key: string) =>
      update((v) => {
        const toggled = new Set(v.toggled)
        if (!toggled.delete(key)) toggled.add(key)
        return { ...v, toggled }
      }),
    [update],
  )
  const activate = useCallback(
    (key: string) => {
      const e = model.entries.get(key)
      if (e?.type === 'root') onOpen(null)
      else if (e?.type === 'node') onOpen(e.node)
      else if (e) toggle(key)
    },
    [model, onOpen, toggle],
  )
  // Opening another scope's calls closes the first (S16).
  const callsScope = !showToolCalls || unknownFocus ? null : !showSubagents ? model.root : view.calls === undefined ? anchor : view.calls
  const toggleCalls = useCallback(
    (key: string) => update((v) => ({ ...v, calls: (v.calls === undefined ? anchor : v.calls) === key ? null : key })),
    [update, anchor],
  )
  const callsEntry = callsScope !== null ? model.entries.get(callsScope) : undefined
  const callsTarget =
    callsEntry?.type === 'root'
      ? { uuid: graph.session_uuid, agentId: null }
      : callsEntry?.type === 'node'
        ? { uuid: callsEntry.node.locator.session_uuid, agentId: callsEntry.node.locator.agent_id }
        : null
  // One page of the scope's calls; "Earlier" and "Later" replace it. A new scope starts on its last page.
  const [page, setPage] = useState<{ scope: string | null; cursor: string | null }>({ scope: null, cursor: null })
  const steps = useSteps(callsTarget?.uuid ?? null, callsTarget?.agentId ?? null, page.scope === callsScope ? page.cursor : null, callsTarget !== null)
  const onPage = useCallback((cursor: string) => setPage({ scope: callsScope, cursor }), [callsScope])
  const ranks = useMemo(() => stepRanks(steps.data?.items ?? []), [steps.data])
  // With Subagents off, the session node stays in the layout (unseen) as the calls' anchor.
  const layoutRows = useMemo<TreeRow[]>(() => {
    if (showSubagents) return rows
    const entry = model.entries.get(model.root)
    return entry ? [{ key: model.root, entry, depth: 0, hasChildren: false, expanded: false }] : []
  }, [showSubagents, rows, model])
  const laid = useMemo(
    () => layoutAgentGraph(graph, model, layoutRows, callsScope !== null && callsTarget ? { scope: callsScope, ranks } : null),
    // callsTarget follows callsScope.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [graph, model, layoutRows, callsScope, callsTarget !== null, ranks],
  )
  const navigate = useNavigate()
  const openHref = useCallback((href: string) => navigate(href), [navigate])

  // An anchor that comes back (the session, after a focus) keeps its zoom and pan, also when its
  // calls load late, until the user changes a fold or a switch.
  // eslint-disable-next-line react-hooks/exhaustive-deps -- a new object for each change of these.
  const change = useMemo(() => ({}), [view.toggled, view.calls, showSubagents, showToolCalls])
  const [trip, setTrip] = useState<{ anchor: string; seen: string[]; back: object | null }>({ anchor, seen: [anchor], back: null })
  if (trip.anchor !== anchor) {
    const back = trip.seen.includes(anchor)
    setTrip({ anchor, seen: back ? trip.seen : [...trip.seen, anchor], back: back ? change : null })
  }
  const keepView = trip.back === change

  // After the pane's fit (which scrolls to the top left), bring the selected node into view.
  useEffect(() => {
    if (!keepView) document.getElementById(nodeDomId(view.selected))?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  }, [laid, view.selected, keepView])

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const key = (e.target as HTMLElement).closest<HTMLElement>('[data-testid="agent-graph-node"]')?.dataset.nodeId
    if (key === undefined) return // an action button or a call node keeps its own keys
    const i = rows.findIndex((r) => r.key === key)
    const row = rows[i]
    const plain = !e.ctrlKey && !e.metaKey && !e.altKey
    const go = (to: number) => {
      const r = rows[Math.max(0, Math.min(rows.length - 1, to))]
      if (!r) return
      select(r.key)
      document.getElementById(nodeDomId(r.key))?.focus()
    }
    if (e.key === 'ArrowDown' || (plain && e.key === 'j') || (e.ctrlKey && e.key === 'n')) go(i + 1)
    else if (e.key === 'ArrowUp' || (plain && e.key === 'k') || (e.ctrlKey && e.key === 'p')) go(i - 1)
    else if (e.key === 'Home' || (plain && e.key === 'g') || (e.altKey && e.key === '<')) go(0)
    else if (e.key === 'End' || (plain && e.key === 'G') || (e.altKey && e.key === '>')) go(rows.length - 1)
    else if (e.key === 'ArrowRight') {
      if (row?.hasChildren && !row.expanded) toggle(row.key)
    } else if (e.key === 'ArrowLeft') {
      const up = row && model.parent.get(row.key)
      if (row?.expanded) toggle(row.key)
      else if (up !== undefined) go(rows.findIndex((r) => r.key === up))
    } else if (e.key === 'Enter') activate(key)
    else if (e.key === 'Escape' && focused) onFocus(null)
    else return
    e.preventDefault()
    e.stopPropagation()
  }

  return (
    <div data-testid="agent-graph" className="flex flex-col gap-2">
      {focused && (
        <FocusPath model={model} anchor={anchor} showToolCalls={showToolCalls} onFocus={onFocus} onShowCalls={onShowCalls} prefix="agent-graph" />
      )}
      {unknownFocus && (
        <p data-testid="agent-graph-unknown-focus" className="text-sm text-zinc-500">
          No subagent {focus} in this session
        </p>
      )}
      {(showSubagents || callsTarget) && !unknownFocus && (
        // The keys of the nodes; Enter on a node opens it (G8, R20).
        <div role="group" aria-label="Subagent graph" className="h-[60vh] min-h-64 rounded border border-zinc-200 dark:border-zinc-800" onKeyDown={onKeyDown}>
          <ZoomPanPane width={laid.width} height={laid.height} testId="agent-graph-pane" drawing={anchor} keepView={keepView}>
            {({ scale, guardClick }) => (
              <div style={{ width: laid.width * scale, height: laid.height * scale }} className="relative">
                <div
                  className="absolute left-0 top-0"
                  style={{ width: laid.width, height: laid.height, transform: `scale(${scale})`, transformOrigin: '0 0' }}
                  // A drag of the pane is no click on a node.
                  onClickCapture={(ev: MouseEvent) => {
                    let click = false
                    guardClick(() => (click = true))()
                    if (!click) ev.stopPropagation()
                  }}
                >
                  <EdgeLayer edges={laid.edges} width={laid.width} height={laid.height} />
                  {laid.connectors.length > 0 && (
                    <svg width={laid.width} height={laid.height} className="pointer-events-none absolute left-0 top-0" aria-hidden>
                      {laid.connectors.map((d) => (
                        <path key={d} data-testid="agent-graph-step-connector" d={d} fill="none" strokeDasharray="3 3" className="stroke-zinc-400" />
                      ))}
                    </svg>
                  )}
                  {laid.nodes.map((n) => {
                    const r = rowOf.get(n.key)
                    if (!r) return null
                    const entry = r.entry
                    const canCalls = showToolCalls && (entry.type === 'root' || entry.type === 'node')
                    return (
                      <GraphNode
                        key={n.key}
                        entry={entry}
                        ariaLabel={labels.get(n.key) ?? n.key}
                        x={n.x}
                        y={n.y}
                        width={n.width}
                        height={n.cluster ? CLUSTER_HEAD : n.height}
                        frameHeight={n.cluster ? n.height : null}
                        hasChildren={r.hasChildren}
                        expanded={r.expanded}
                        selected={n.key === view.selected}
                        canFocus={n.key !== anchor && isFocusable(entry)}
                        callsOpen={canCalls ? callsScope === n.key : null}
                        onSelect={select}
                        onActivate={activate}
                        onToggle={toggle}
                        onFocusNode={onFocus}
                        onCalls={toggleCalls}
                      />
                    )
                  })}
                  {laid.steps.map((st) => (
                    <StepNode key={st.key} step={st.step} rank={st.rank} x={st.x} y={st.y} onOpen={openHref} />
                  ))}
                </div>
              </div>
            )}
          </ZoomPanPane>
        </div>
      )}
      {callsTarget && callsEntry && (
        <AgentGraphSteps label={entryWords(callsEntry).label} data={steps.data} isPending={steps.isPending} isError={steps.isError} onPage={onPage} />
      )}
      {!showSubagents && !showToolCalls && (
        <p data-testid="agent-graph-both-hidden" className="text-sm text-zinc-500">
          Both layers are hidden
        </p>
      )}
    </div>
  )
})

/**
 * The edges, under the nodes: topology edges with arrows; the other kinds
 * after them, dashed and outside the layout. Opaque nodes keep their words
 * readable where a line crosses one.
 */
const EdgeLayer = memo(function EdgeLayer({ edges, width, height }: { edges: LaidEdge[]; width: number; height: number }) {
  return (
    <svg width={width} height={height} className="pointer-events-none absolute left-0 top-0" aria-hidden>
      <defs>
        <marker id="agent-graph-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerUnits="userSpaceOnUse" markerWidth="8" markerHeight="8" orient="auto">
          <path d="M 0 0 L 10 5 L 0 10 z" className="fill-zinc-400 dark:fill-zinc-500" />
        </marker>
      </defs>
      {edges.map((e) => {
        const style = EDGE_STYLE[e.kind] ?? EDGE_STYLE.messaged
        return (
          <path
            key={e.key}
            data-testid="agent-graph-edge"
            data-kind={e.kind}
            d={e.d}
            fill="none"
            strokeWidth={e.topology ? 1.25 : 1.75}
            strokeDasharray={style.dash}
            className={style.cls}
            markerEnd={e.topology ? 'url(#agent-graph-arrow)' : undefined}
          />
        )
      })}
    </svg>
  )
})

interface GraphNodeProps {
  entry: TreeEntry
  ariaLabel: string
  x: number
  y: number
  width: number
  height: number
  /** An expanded group: the frame's height around its members. */
  frameHeight: number | null
  hasChildren: boolean
  expanded: boolean
  selected: boolean
  canFocus: boolean
  /** null = no "Calls" action (Tool calls off, or no transcript). */
  callsOpen: boolean | null
  onSelect: (key: string) => void
  onActivate: (key: string) => void
  onToggle: (key: string) => void
  onFocusNode: (key: string) => void
  onCalls: (key: string) => void
}

const ACTION =
  'rounded border border-zinc-300 bg-white px-1.5 text-xs hover:bg-zinc-100 aria-pressed:bg-zinc-200 dark:border-zinc-700 dark:bg-zinc-900 dark:hover:bg-zinc-800 dark:aria-pressed:bg-zinc-700'

const GraphNode = memo(function GraphNode(p: GraphNodeProps) {
  const { entry } = p
  const { label, detail } = entryWords(entry)
  const node = entry.type === 'node' ? entry.node : null
  const facts = node ? nodeFacts(node) : null
  const Chevron = p.expanded ? ChevronDown : ChevronRight
  return (
    <>
      {p.frameHeight !== null && (
        <div
          aria-hidden
          data-testid="agent-graph-frame"
          className="pointer-events-none absolute rounded border border-dashed border-zinc-300 dark:border-zinc-700"
          style={{ left: p.x, top: p.y, width: p.width, height: p.frameHeight }}
        />
      )}
      <div
        className="absolute"
        style={{ left: p.x, top: p.y, width: p.width, height: p.height }}
        onPointerEnter={() => p.onSelect(entry.key)}
      >
        <button
          type="button"
          id={nodeDomId(entry.key)}
          data-testid="agent-graph-node"
          data-node-id={entry.key}
          data-kind={node?.kind ?? entry.type}
          aria-label={p.ariaLabel}
          aria-expanded={p.hasChildren ? p.expanded : undefined}
          className={
            p.frameHeight !== null
              ? 'flex h-full items-center gap-1 px-1.5 text-xs font-medium text-zinc-600 hover:underline dark:text-zinc-300'
              : `flex h-full w-full flex-col items-start gap-0.5 overflow-hidden rounded-md border px-2 py-1 text-left text-xs shadow-sm ${
                  p.selected ? 'border-blue-400 bg-blue-50 dark:bg-blue-950' : 'border-zinc-300 bg-white hover:bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-900 dark:hover:bg-zinc-800'
                } ${node?.kind === 'fork' ? 'border-dashed' : ''}`
          }
          onFocus={() => p.onSelect(entry.key)}
          onClick={() => p.onActivate(entry.key)}
        >
          <span className="flex max-w-full items-center gap-1">
            {p.hasChildren && <Chevron className="h-3 w-3 shrink-0" aria-hidden />}
            <EntryIcon entry={entry} prefix="agent-graph" />
            <span className="truncate font-medium">{label}</span>
          </span>
          {p.frameHeight === null && detail && <span className="max-w-full truncate text-zinc-600 dark:text-zinc-400">{detail}</span>}
          {p.frameHeight === null && (facts?.outcome || facts?.usage || node?.kind === 'ghost') && (
            <span className="flex max-w-full items-center gap-1 truncate text-zinc-500">
              {facts?.outcome && <span className={`shrink-0 rounded px-1 ${outcomeClass(facts.outcome)}`}>{outcomeWords(facts.outcome)}</span>}
              {node?.kind === 'ghost' && <span>Transcript not on disk</span>}
              {facts?.usage && <span className="truncate">{facts.usage.join(' · ')}</span>}
            </span>
          )}
        </button>
        {p.selected && (p.canFocus || p.callsOpen !== null || (p.hasChildren && entry.type === 'node')) && (
          <div className="absolute -top-3 right-1 flex gap-1">
            {p.hasChildren && entry.type === 'node' && (
              <button type="button" className={ACTION} onClick={() => p.onToggle(entry.key)}>
                {p.expanded ? 'Collapse' : 'Expand'}
              </button>
            )}
            {p.callsOpen !== null && (
              <button type="button" data-testid="agent-graph-calls" aria-pressed={p.callsOpen} className={ACTION} onClick={() => p.onCalls(entry.key)}>
                Calls
              </button>
            )}
            {p.canFocus && (
              <button type="button" data-testid="agent-graph-focus" className={ACTION} onClick={() => p.onFocusNode(entry.key)}>
                Focus
              </button>
            )}
          </div>
        )}
      </div>
    </>
  )
})
