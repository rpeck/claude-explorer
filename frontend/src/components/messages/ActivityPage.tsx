/**
 * The Activity page (issue #91, UX.md "Activity page"): one panel with the
 * tabs Messages, Code Mode, and Subagents (issue #46). The tab, the center
 * session, the scope, and the focus are in the URL (lib/activityUrl.ts); a
 * tab change pushes a history entry, so Back, Forward, and reload restore it.
 * The page stores the tab it shows as the last tab used (U-h), which the
 * conversation toolbar's "Activity" button opens.
 */
import { useEffect } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { usePreferences } from '@/hooks/usePreferences'
import { buildActivityHref, LAST_ACTIVITY_TAB_PREF, parseActivityUrl, type ActivityTab } from '@/lib/activityUrl'
import { SubagentsTab } from '@/components/subagents/SubagentsTab'
import { CodeModeTab } from './CodeModeTab'
import { MessagesTab } from './MessagesTab'

const TABS: { id: ActivityTab; label: string }[] = [
  { id: 'messages', label: 'Messages' },
  { id: 'code_mode', label: 'Code Mode' },
  { id: 'subagents', label: 'Subagents' },
]

export function ActivityPage() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const state = parseActivityUrl(params)
  const { tab, center } = state
  const [lastTab, setLastTab] = usePreferences<unknown>(LAST_ACTIVITY_TAB_PREF, null)
  useEffect(() => {
    if (lastTab !== tab) setLastTab(tab)
  }, [tab, lastTab, setLastTab])

  // M4: scope and focus apply only to the Subagents tab. A URL that gives them
  // to another tab is cleaned in place (replace, no history entry).
  const stray = tab !== 'subagents' && (params.has('scope') || params.has('focus'))
  useEffect(() => {
    if (stray) navigate(buildActivityHref(state), { replace: true })
  }, [stray, navigate, state])

  // A tab change keeps the center and the list parameters; M4 drops scope
  // and focus on Messages and Code Mode.
  const openTab = (next: ActivityTab) => {
    if (next !== tab) navigate(buildActivityHref({ ...state, tab: next }))
  }
  const tabClass = (active: boolean) =>
    `border-b-2 px-3 py-1.5 text-sm ${active ? 'border-zinc-800 font-medium dark:border-zinc-200' : 'border-transparent text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200'}`
  return (
    <div data-testid="activity-panel" className="flex h-full min-h-0 flex-col gap-3 overflow-hidden p-4">
      <div role="tablist" aria-label="Activity" className="flex gap-1 border-b border-zinc-200 dark:border-zinc-800">
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            aria-selected={tab === t.id}
            className={tabClass(tab === t.id)}
            onClick={() => openTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>
      {tab === 'messages' && <MessagesTab key={center ?? ''} center={center} />}
      {tab === 'code_mode' && (
        <div className="min-h-0 flex-1 overflow-auto">
          <CodeModeTab center={center} />
        </div>
      )}
      {tab === 'subagents' && <SubagentsTab center={center} scope={state.scope} focus={state.focus} />}
    </div>
  )
}
