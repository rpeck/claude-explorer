/**
 * The scope, view, and layer switches of the Subagents tab (issue #46 P1-18,
 * P1-21, S15; words from ui-words.md §1).
 */
export type SubagentsView = 'tree' | 'graph'
export type SubagentsScope = 'session' | 'list'

/** The two layer switches are preferences, shared by both scopes. */
export const SHOW_SUBAGENTS_PREF = 'activity:showSubagents'
export const SHOW_TOOL_CALLS_PREF = 'activity:showToolCalls'

export interface ScopeSwitchProps {
  scope: SubagentsScope
  /** "This session" is disabled without a center. */
  hasCenter: boolean
  onScopeChange: (scope: SubagentsScope) => void
}

export interface ActivityControlsProps extends Partial<ScopeSwitchProps> {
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

const segment = (on: boolean) =>
  `px-2 py-0.5 disabled:cursor-not-allowed disabled:opacity-50 ${on ? 'bg-zinc-200 font-medium dark:bg-zinc-700' : 'hover:bg-zinc-100 dark:hover:bg-zinc-800'}`
const GROUP = 'flex overflow-hidden rounded border border-zinc-300 dark:border-zinc-700'

/** "This session" and "This list". Shown alone while the session scope loads or cannot load. */
export function ScopeSwitch({ scope, hasCenter, onScopeChange }: ScopeSwitchProps) {
  return (
    <div role="group" aria-label="Scope" data-testid="activity-scope" className={GROUP}>
      <button
        type="button"
        aria-pressed={scope === 'session'}
        disabled={!hasCenter}
        title={hasCenter ? undefined : 'Open a conversation to see its session'}
        className={segment(scope === 'session')}
        onClick={() => onScopeChange('session')}
      >
        This session
      </button>
      <button type="button" aria-pressed={scope === 'list'} className={segment(scope === 'list')} onClick={() => onScopeChange('list')}>
        This list
      </button>
    </div>
  )
}

export function ActivityControls(p: ActivityControlsProps) {
  return (
    <div data-testid="activity-controls" className="flex flex-wrap items-center gap-4 text-sm">
      {p.scope && p.onScopeChange && <ScopeSwitch scope={p.scope} hasCenter={!!p.hasCenter} onScopeChange={p.onScopeChange} />}
      <div role="group" aria-label="View" className={GROUP}>
        {VIEWS.map((v) => (
          <button key={v.id} type="button" aria-pressed={p.view === v.id} className={segment(p.view === v.id)} onClick={() => p.onViewChange(v.id)}>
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
