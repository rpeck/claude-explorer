/**
 * The `/activity` URL grammar (issue #46, PLANS/contracts/46-phase1/activity-url.md).
 * This file alone parses and builds it.
 *
 * - `tab`: messages | code_mode | subagents. Missing or unknown = Messages,
 *   so every #91 link keeps working.
 * - `center`: the session scope.
 * - `scope=list` and `focus`: only with `tab=subagents` (§9 M4). `scope=list`
 *   removes `focus`; a `focus` that is not a valid id is ignored.
 * - The sidebar's list parameters come from `window.location`, not from the
 *   router: the scope pin writes `?pin=` with `history.replaceState`.
 */

export type ActivityTab = 'messages' | 'code_mode' | 'subagents'

const TABS: readonly string[] = ['messages', 'code_mode', 'subagents']

/** The preferences key of the last tab used (U-h, choice C). */
export const LAST_ACTIVITY_TAB_PREF = 'activity:lastTab'

/** The Conversation List's parameters, copied by every link into /activity. */
export const LIST_PARAMS = ['project', 'path', 'q', 'title', 'filterMode', 'pin'] as const

// An agent id, a workflow run id, or a uuid (backend AGENT_ID_PATTERN).
// A JS `$` without the `m` flag matches only at the end, so this is a full match.
const FOCUS_RE = /^[A-Za-z0-9_-]{1,64}$/

export interface ActivityState {
  tab: ActivityTab
  center: string | null
  scope: 'list' | null
  focus: string | null
}

/** A known tab, else null (an unknown stored or URL value counts as none). */
export function asActivityTab(value: unknown): ActivityTab | null {
  return typeof value === 'string' && TABS.includes(value) ? (value as ActivityTab) : null
}

export function parseActivityUrl(search: string | URLSearchParams): ActivityState {
  const p = typeof search === 'string' ? new URLSearchParams(search) : search
  const tab = asActivityTab(p.get('tab')) ?? 'messages'
  const center = p.get('center') || null
  if (tab !== 'subagents') return { tab, center, scope: null, focus: null }
  const scope = p.get('scope') === 'list' ? 'list' : null
  const rawFocus = p.get('focus')
  const focus = scope === null && rawFocus && FOCUS_RE.test(rawFocus) ? rawFocus : null
  return { tab, center, scope, focus }
}

/**
 * The href of an /activity link. `tab` undefined leaves `tab` out (Messages).
 * `base` is the page the link is on; its list parameters are kept, and on
 * `/projects/<slug>` the slug becomes `project=<slug>` when it supplied the
 * filter (no `?project=` or `?path=`).
 */
export function buildActivityHref(
  target: Partial<ActivityState>,
  base: { pathname: string; search: string } = window.location,
): string {
  const out = new URLSearchParams()
  const tab = target.tab ?? null
  if (tab) out.set('tab', tab)
  if (target.center) out.set('center', target.center)
  if (tab === 'subagents') {
    if (target.scope === 'list') out.set('scope', 'list')
    else if (target.focus && FOCUS_RE.test(target.focus)) out.set('focus', target.focus)
  }
  const from = new URLSearchParams(base.search)
  for (const k of LIST_PARAMS) {
    const v = from.get(k)
    if (v) out.set(k, v)
  }
  const slug = base.pathname.match(/^\/projects\/([^/]+)/)?.[1]
  if (slug && !from.get('project') && !from.get('path')) out.set('project', decodeURIComponent(slug))
  const qs = out.toString()
  return qs ? `/activity?${qs}` : '/activity'
}
