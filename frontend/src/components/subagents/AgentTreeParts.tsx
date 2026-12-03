/**
 * Parts that the Tree and the Graph share (issue #46 P1-18, P1-19): a node's
 * icon and the focus breadcrumb. `prefix` keeps each view's test ids.
 */
import { Archive, Bot, CornerDownRight, FolderOpen, Ghost, GitFork, MessageSquare, Workflow } from 'lucide-react'
import { ancestorsOf, entryWords, isFocusable, type TreeEntry, type TreeModel } from './agentTreeModel'

export function EntryIcon({ entry, prefix }: { entry: TreeEntry; prefix: string }) {
  const cls = 'h-3.5 w-3.5 shrink-0 text-zinc-500'
  if (entry.type === 'root') return <MessageSquare className={cls} aria-hidden />
  if (entry.type === 'group') return <FolderOpen className={cls} aria-hidden />
  if (entry.type === 'workflow') return <Workflow className={cls} aria-hidden />
  switch (entry.node.kind) {
    case 'fork':
      return <GitFork className={cls} aria-hidden data-testid={`${prefix}-fork-icon`} />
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

interface FocusPathProps {
  model: TreeModel
  anchor: string
  showToolCalls: boolean
  onFocus: (id: string | null) => void
  onShowCalls?: () => void
  prefix: string
}

/** The focused anchor's ancestors (S11); a click moves the focus, and the session or a group leaves it. */
export function FocusPath({ model, anchor, showToolCalls, onFocus, onShowCalls, prefix }: FocusPathProps) {
  const anchorEntry = model.entries.get(anchor)
  return (
    <nav aria-label="Focus path" data-testid={`${prefix}-breadcrumb`} className="flex flex-wrap items-center gap-1 text-xs text-zinc-500">
      {ancestorsOf(model, anchor).map((k) => {
        const e = model.entries.get(k)
        return (
          e && (
            <span key={k} className="flex items-center gap-1">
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
          data-testid={`${prefix}-show-calls`}
          className="ml-2 rounded border border-zinc-300 px-1.5 py-0.5 hover:bg-zinc-100 dark:border-zinc-700 dark:hover:bg-zinc-800"
          onClick={() => onShowCalls?.()}
        >
          Show calls
        </button>
      )}
    </nav>
  )
}
