/**
 * The view and layer switches of the Subagents tab (issue #46 P1-18, S15;
 * words from ui-words.md §1). P1-21 adds the scope switch.
 */
export type SubagentsView = 'tree' | 'graph'

export interface ActivityControlsProps {
  /** P1-21: the scope switch ("This session" is disabled without a center). */
  scope?: 'session' | 'list'
  hasCenter?: boolean
  onScopeChange?: (scope: 'session' | 'list') => void
  view: SubagentsView
  onViewChange: (view: SubagentsView) => void
  showSubagents: boolean
  onShowSubagentsChange: (on: boolean) => void
  /** The Subagents switch is disabled when the graph has no node at all. */
  hasSubagents: boolean
  showToolCalls: boolean
  onShowToolCallsChange: (on: boolean) => void
}

const VIEWS: { id: SubagentsView; label: string }[] = [
  { id: 'tree', label: 'Tree' },
  { id: 'graph', label: 'Graph' },
]

export function ActivityControls(p: ActivityControlsProps) {
  return (
    <div data-testid="activity-controls" className="flex flex-wrap items-center gap-4 text-sm">
      <div role="group" aria-label="View" className="flex overflow-hidden rounded border border-zinc-300 dark:border-zinc-700">
        {VIEWS.map((v) => (
          <button
            key={v.id}
            type="button"
            aria-pressed={p.view === v.id}
            className={`px-2 py-0.5 ${p.view === v.id ? 'bg-zinc-200 font-medium dark:bg-zinc-700' : 'hover:bg-zinc-100 dark:hover:bg-zinc-800'}`}
            onClick={() => p.onViewChange(v.id)}
          >
            {v.label}
          </button>
        ))}
      </div>
      <label className="flex items-center gap-1" title={p.hasSubagents ? undefined : 'This session has no subagents'}>
        <input
          type="checkbox"
          checked={p.showSubagents}
          disabled={!p.hasSubagents}
          onChange={(e) => p.onShowSubagentsChange(e.target.checked)}
        />
        Subagents
      </label>
      <label className="flex items-center gap-1">
        <input type="checkbox" checked={p.showToolCalls} onChange={(e) => p.onShowToolCallsChange(e.target.checked)} />
        Tool calls
      </label>
    </div>
  )
}
