/**
 * The Tree of a subagent graph (issue #46 P1-18; plan §3, old plan step 1.6,
 * decisions S11, S15, S20, R20; UX.md §23 "Subagents tab").
 *
 * - The anchor is the session, or the node in `focus` (S11): then a
 *   breadcrumb shows its ancestors, its children start folded, and the
 *   session's groups do not show.
 * - Switches (S15): Subagents shows the hierarchy under the anchor; Tool
 *   calls shows one page of the anchor's own calls, with its top 3 tools as
 *   "own calls" chips. The switches win over the focus (the no-exceptions
 *   rule for UI controls): Subagents off shows no node at all, and Tool calls
 *   then shows the session's own calls. Both off: "Both layers are hidden".
 * - An unknown `focus` shows "No subagent <id> in this session".
 * - Keys (R20): arrows, j/k, Ctrl+n/Ctrl+p move; g/G, Home/End, Alt+</Alt+>
 *   go to the first and last row; Right unfolds; Left folds or goes to the
 *   parent; Enter opens; Esc leaves focus. The tree owns these keys while it
 *   has DOM focus, so the global shortcuts do not see them.
 * - Rows are list-rendered (up to 295 agents): a memoized row with stable
 *   props, and no useContext (AGENTS.md "Performance Work", invariant 1).
 * - The fold and selection state is kept per anchor, so leaving focus gives
 *   back the session's view.
 */
import { memo, useCallback, useEffect, useMemo, useState, type KeyboardEvent } from 'react'
import { Archive, Bot, ChevronDown, ChevronRight, CornerDownRight, FolderOpen, Ghost, GitFork, MessageSquare, Workflow } from 'lucide-react'
import type { SubagentGraph, SubagentNode } from '@/lib/types'
import { useSteps } from '@/hooks/useSteps'
import { formatDuration, outcomeClass, outcomeWords } from '@/components/message/blocks/agentFormat'
import { ancestorsOf, buildTreeModel, entryWords, INTERNAL, nodeFacts, visibleRows, type TreeEntry } from './agentTreeModel'

export interface AgentTreeProps {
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
}

const NO_KEYS: ReadonlySet<string> = new Set()
const rowId = (key: string) => `agent-tree-row-${key}`
const isFocusable = (e: TreeEntry | undefined) => e?.type === 'node' || e?.type === 'workflow'

export const AgentTree = memo(function AgentTree({ graph, focus, showSubagents, showToolCalls, onOpen, onFocus, onShowCalls }: AgentTreeProps) {
  const model = useMemo(() => buildTreeModel(graph), [graph])
  // The switches win over the focus (no exceptions in UI controls): with
  // Subagents off, no node shows, the focused one included.
  const focused = showSubagents && focus !== null && isFocusable(model.entries.get(focus))
  const unknownFocus = showSubagents && focus !== null && focus !== model.root && !focused
  const anchor = focused ? focus : model.root
  const [views, setViews] = useState<Record<string, AnchorView>>({})
  const view = views[anchor] ?? { toggled: NO_KEYS, selected: anchor }

  // Default: everything open, but "Internal runs" folded (open when the
  // session has only internal runs), and under focus the anchor's children folded.
  const isExpanded = useCallback(
    (key: string) => (key === INTERNAL ? model.internalOnly : !focused || key === anchor) !== view.toggled.has(key),
    [model, focused, anchor, view.toggled],
  )
  const rows = useMemo(() => visibleRows(model, anchor, isExpanded), [model, anchor, isExpanded])

  const update = useCallback(
    (fn: (v: AnchorView) => AnchorView) =>
      setViews((all) => ({ ...all, [anchor]: fn(all[anchor] ?? { toggled: NO_KEYS, selected: anchor }) })),
    [anchor],
  )
  const select = useCallback((key: string) => update((v) => ({ ...v, selected: key })), [update])
  const toggle = useCallback(
    (key: string) =>
      update((v) => {
        const toggled = new Set(v.toggled)
        if (!toggled.delete(key)) toggled.add(key)
        return { ...v, toggled }
      }),
    [update],
  )
  const open = useCallback(
    (key: string) => {
      const e = model.entries.get(key)
      if (e?.type === 'root') onOpen(null)
      else if (e?.type === 'node') onOpen(e.node)
      else if (e) toggle(key)
    },
    [model, onOpen, toggle],
  )

  // `focus=` selects the anchor and scrolls it into view; a key move scrolls too.
  useEffect(() => {
    document.getElementById(rowId(view.selected))?.scrollIntoView?.({ block: 'nearest' })
  }, [view.selected])

  const onKeyDown = (e: KeyboardEvent<HTMLUListElement>) => {
    if (!showSubagents) return // no node rows: nothing to move to or open
    const i = rows.findIndex((r) => r.key === view.selected)
    const row = rows[i]
    const plain = !e.ctrlKey && !e.metaKey && !e.altKey
    const go = (to: number) => {
      const r = rows[Math.max(0, Math.min(rows.length - 1, to))]
      if (r) select(r.key)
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
      else if (up && rows.some((r) => r.key === up)) select(up)
    } else if (e.key === 'Enter') {
      if (row) open(row.key)
    } else if (e.key === 'Escape' && focused) onFocus(null)
    else return
    e.preventDefault()
    e.stopPropagation()
  }

  const anchorEntry = model.entries.get(anchor)
  return (
    <div data-testid="agent-tree" className="flex flex-col gap-2">
      {focused && (
        <nav aria-label="Focus path" data-testid="agent-tree-breadcrumb" className="flex flex-wrap items-center gap-1 text-xs text-zinc-500">
          {ancestorsOf(model, anchor).map((k) => {
            const e = model.entries.get(k)
            return (
              e && (
                <span key={k} className="flex items-center gap-1">
                  {/* The session or a group is not a focus target: a click leaves focus. */}
                  <button type="button" className="hover:underline" onClick={() => onFocus(isFocusable(e) ? k : null)}>
                    {entryWords(e).label}
                  </button>
                  <span aria-hidden>›</span>
                </span>
              )
            )
          })}
          {anchorEntry && <span className="text-zinc-700 dark:text-zinc-300">{entryWords(anchorEntry).label}</span>}
          {!showToolCalls && (
            <button
              type="button"
              data-testid="agent-tree-show-calls"
              className="ml-2 rounded border border-zinc-300 px-1.5 py-0.5 hover:bg-zinc-100 dark:border-zinc-700 dark:hover:bg-zinc-800"
              onClick={() => onShowCalls?.()}
            >
              Show calls
            </button>
          )}
        </nav>
      )}
      {unknownFocus && (
        <p data-testid="agent-tree-unknown-focus" className="text-sm text-zinc-500">
          No subagent {focus} in this session
        </p>
      )}
      {(showSubagents || showToolCalls) && !unknownFocus && (
        <ul
          role="tree"
          aria-label="Subagents"
          tabIndex={0}
          aria-activedescendant={showSubagents ? rowId(view.selected) : undefined}
          onKeyDown={onKeyDown}
          className="flex flex-col text-sm outline-none focus-visible:ring-2 focus-visible:ring-blue-400"
        >
          {showSubagents &&
            rows.map((r) => (
              <TreeRowView
                key={r.key}
                entry={r.entry}
                depth={r.depth}
                hasChildren={r.hasChildren}
                expanded={r.expanded}
                selected={r.key === view.selected}
                canFocus={r.key !== anchor && isFocusable(r.entry)}
                onSelect={select}
                onToggle={toggle}
                onOpen={open}
                onFocus={onFocus}
              />
            ))}
          {/* The anchor's own calls belong to it in the tree; with Subagents off, the session's. */}
          {showToolCalls && anchorEntry && (
            <li role="none">
              <AnchorCalls key={anchor} entry={anchorEntry} session={graph.session_uuid} />
            </li>
          )}
        </ul>
      )}
      {!showSubagents && !showToolCalls && (
        <p data-testid="agent-tree-both-hidden" className="text-sm text-zinc-500">
          Both layers are hidden
        </p>
      )}
    </div>
  )
})

function EntryIcon({ entry }: { entry: TreeEntry }) {
  const cls = 'h-3.5 w-3.5 shrink-0 text-zinc-500'
  if (entry.type === 'root') return <MessageSquare className={cls} aria-hidden />
  if (entry.type === 'group') return <FolderOpen className={cls} aria-hidden />
  if (entry.type === 'workflow') return <Workflow className={cls} aria-hidden />
  switch (entry.node.kind) {
    case 'fork':
      return <GitFork className={cls} aria-hidden data-testid="agent-tree-fork-icon" />
    case 'continued':
      return <CornerDownRight className={cls} aria-hidden />
    case 'internal':
      return <Archive className={cls} aria-hidden />
    case 'ghost':
      return <Ghost className={cls} aria-hidden />
    default:
      return <Bot className={cls} aria-hidden />
  }
}

interface TreeRowViewProps {
  entry: TreeEntry
  depth: number
  hasChildren: boolean
  expanded: boolean
  selected: boolean
  canFocus: boolean
  onSelect: (key: string) => void
  onToggle: (key: string) => void
  onOpen: (key: string) => void
  onFocus: (key: string) => void
}

const TreeRowView = memo(function TreeRowView({ entry, depth, hasChildren, expanded, selected, canFocus, onSelect, onToggle, onOpen, onFocus }: TreeRowViewProps) {
  const { label, detail } = entryWords(entry)
  const node = entry.type === 'node' ? entry.node : null
  const facts = node ? nodeFacts(node) : null
  const Chevron = expanded ? ChevronDown : ChevronRight
  return (
    <li
      role="treeitem"
      id={rowId(entry.key)}
      aria-level={depth + 1}
      aria-expanded={hasChildren ? expanded : undefined}
      aria-selected={selected}
      data-testid="agent-tree-row"
      data-node-id={entry.key}
      data-kind={node?.kind ?? entry.type}
      className={`flex min-w-0 cursor-default items-center gap-1.5 rounded px-1 py-0.5 ${selected ? 'bg-zinc-200 dark:bg-zinc-800' : 'hover:bg-zinc-100 dark:hover:bg-zinc-900'}`}
      style={{ paddingLeft: `${depth * 1.25 + 0.25}rem` }}
      onClick={() => onSelect(entry.key)}
    >
      <span
        aria-hidden
        className={`flex h-4 w-4 shrink-0 items-center justify-center ${hasChildren ? 'cursor-pointer' : 'invisible'}`}
        onClick={(e) => {
          e.stopPropagation()
          onToggle(entry.key)
        }}
      >
        <Chevron className="h-3.5 w-3.5" />
      </span>
      <EntryIcon entry={entry} />
      <button type="button" tabIndex={-1} className="shrink-0 font-medium hover:underline" onClick={() => onOpen(entry.key)}>
        {label}
      </button>
      {detail && <span className="min-w-0 truncate text-zinc-600 dark:text-zinc-400">{detail}</span>}
      {node?.kind === 'ghost' && <span className="shrink-0 text-xs text-zinc-500">Transcript not on disk</span>}
      {facts?.usage && <span className="shrink-0 text-xs text-zinc-500">{facts.usage.join(' · ')}</span>}
      {facts?.coverage && <span className="shrink-0 text-xs text-zinc-500">{facts.coverage}</span>}
      {facts?.outcome && (
        <span data-testid="agent-tree-outcome" className={`shrink-0 rounded px-1.5 text-xs ${outcomeClass(facts.outcome)}`}>
          {outcomeWords(facts.outcome)}
        </span>
      )}
      {selected && canFocus && (
        <button
          type="button"
          data-testid="agent-tree-focus"
          className="ml-auto shrink-0 rounded border border-zinc-300 px-1.5 text-xs hover:bg-zinc-100 dark:border-zinc-700 dark:hover:bg-zinc-800"
          onClick={(e) => {
            e.stopPropagation()
            onFocus(entry.key)
          }}
        >
          Focus
        </button>
      )}
    </li>
  )
})

const MUTED = 'text-xs text-zinc-500 dark:text-zinc-400'

/** One page of the anchor's own calls (S15, S19): the last page first, then "Earlier" and "Later". */
function AnchorCalls({ entry, session }: { entry: TreeEntry; session: string }) {
  const [cursor, setCursor] = useState<string | null>(null)
  // The session's calls, an agent's, or a conversation node's (Codex, fork,
  // continued). A workflow run is not a transcript: it has no calls.
  const target =
    entry.type === 'root'
      ? { uuid: session, agentId: null }
      : entry.type === 'node'
        ? { uuid: entry.node.locator.session_uuid, agentId: entry.node.locator.agent_id }
        : null
  const { data, isPending, isError } = useSteps(target?.uuid ?? null, target?.agentId ?? null, cursor, target !== null)
  if (!target) return null
  if (isPending) return <div className={MUTED}>Loading steps…</div>
  if (isError || !data) return <div className={MUTED}>Steps unavailable</div>
  // The anchor's own calls only (never a child's, never a subtree sum), top 3 by count.
  const tools = Object.entries(data.aggregates.calls_by_tool).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
  return (
    <div data-testid="agent-tree-calls" className={`flex flex-col gap-1 ${MUTED}`}>
      {tools.length > 0 && (
        <div data-testid="agent-tree-own-calls" className="flex flex-wrap items-center gap-1">
          <span>own calls</span>
          {tools.slice(0, 3).map(([name, count]) => (
            <span key={name} data-testid="agent-tree-chip" className="rounded bg-zinc-100 px-1.5 dark:bg-zinc-800">
              {`${name} (${count})`}
            </span>
          ))}
          {tools.length > 3 && <span>more</span>}
        </div>
      )}
      {!data.items.some((s) => s.is_error === true) && <div data-testid="agent-tree-no-errors">No errors in inspected activity</div>}
      {data.cursor_before && (
        <button type="button" className="self-start hover:underline" onClick={() => setCursor(data.cursor_before)}>
          Earlier
        </button>
      )}
      <ol role="group" className="flex flex-col gap-0.5 font-mono">
        {data.items.map((s) => (
          <li key={`${s.tool_use_id}-${s.position}`} role="treeitem" aria-selected={false} data-testid="agent-tree-step">
            {[
              s.batch_size != null ? `${s.name} ×${s.batch_size}` : s.name,
              s.input_summary,
              s.target,
              s.is_error === true ? 'error' : s.is_error === null ? 'no error reported' : null,
              formatDuration(s.elapsed_ms),
            ]
              .filter(Boolean)
              .join(' · ')}
          </li>
        ))}
      </ol>
      {data.cursor_after && (
        <button type="button" className="self-start hover:underline" onClick={() => setCursor(data.cursor_after)}>
          Later
        </button>
      )}
    </div>
  )
}
