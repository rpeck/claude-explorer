/**
 * 46 P1-20, H4 unit part: the Conversation List badge. A row with
 * `subagent_count > 0` shows the count as a link to
 * `/activity?tab=subagents&center=<uuid>` plus the list parameters
 * (activity-url.md §3). No badge for an absent or 0 count; internal runs are
 * not counted; `SubagentListItem` and the expand list are gone. The assumed
 * badge names are in listBadgeHarness.tsx.
 */
import { describe, expect, it } from 'vitest'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {
  BADGE_NAME,
  LEGACY_AGENT_NAME,
  LocationProbe,
  WITHOUT_BADGE,
  WITH_BADGE,
  badgeRows,
  badgesOf,
  conv,
  currentLocation,
  renderBadgeShell,
  rowOf,
  serveBadgeRows,
} from './listBadgeHarness'

async function showList(entry = '/conversations') {
  const rows = badgeRows()
  serveBadgeRows(rows)
  renderBadgeShell(entry, <LocationProbe />)
  await waitFor(() => expect(rowOf('legacy-list')).not.toBeNull())
  return rows
}

function onlyBadgeOf(uuid: string): HTMLAnchorElement {
  const badges = badgesOf(uuid)
  expect(badges, `badges of ${uuid}`).toHaveLength(1)
  return badges[0]
}

describe('46 P1-20: the Conversation List badge', () => {
  it.fails.each(WITH_BADGE)('row %s shows a badge with its count %i that links to its Subagents tab', async (uuid, n) => {
    await showList()
    const badge = onlyBadgeOf(uuid)
    expect(badge).toHaveTextContent(new RegExp(`\\b${n}\\b`))
    expect(badge).toHaveAccessibleName(BADGE_NAME(n))
    const href = new URL(badge.getAttribute('href') ?? '', 'http://x')
    expect(href.pathname).toBe('/activity')
    expect(Object.fromEntries(href.searchParams)).toEqual({ tab: 'subagents', center: uuid })
  })

  it('no row without a positive subagent_count has a badge (absent, 0, Desktop, legacy `subagents` only)', async () => {
    await showList()
    for (const uuid of WITHOUT_BADGE) {
      expect(rowOf(uuid), uuid).not.toBeNull()
      expect(badgesOf(uuid), uuid).toHaveLength(0)
    }
  })

  it.fails('counts subagents only: internal runs are not in the badge', async () => {
    await showList()
    // cc-three: 3 subagents and 2 internal runs.
    const badge = onlyBadgeOf('cc-three')
    expect(badge).toHaveAccessibleName(BADGE_NAME(3))
    expect(badge).not.toHaveTextContent(/\b5\b/)
    expect(badge).not.toHaveTextContent(/\b2\b/)
  })

  it.fails('keeps the list parameters and drops scope and focus (from the list scope)', async () => {
    const path = '/home/u/src/alpha'
    const rows = [
      conv('in-path', { project_path: path, project_name: 'alpha', subagent_count: 2 }),
      conv('other', { project_path: '/home/u/src/beta', project_name: 'beta', subagent_count: 1 }),
    ]
    serveBadgeRows(rows)
    const search = new URLSearchParams({ tab: 'subagents', scope: 'list', focus: 'a0000000000000001', path, filterMode: 'glob' })
    renderBadgeShell(`/activity?${search}`, <LocationProbe />)
    await waitFor(() => expect(rowOf('in-path')).not.toBeNull())
    const href = new URL(onlyBadgeOf('in-path').getAttribute('href') ?? '', 'http://x')
    expect(href.pathname).toBe('/activity')
    expect(Object.fromEntries(href.searchParams)).toEqual({ tab: 'subagents', center: 'in-path', path, filterMode: 'glob' })
  })

  it.fails('a click on the badge opens the Subagents tab, not the row', async () => {
    await showList()
    await userEvent.setup().click(onlyBadgeOf('cc-three'))
    await waitFor(() => expect(currentLocation().pathname).toBe('/activity'))
    expect(Object.fromEntries(currentLocation().searchParams)).toEqual({ tab: 'subagents', center: 'cc-three' })
  })

  it.fails('Enter on the focused badge opens the Subagents tab, not the row', async () => {
    await showList()
    const badge = onlyBadgeOf('codex-one')
    badge.focus()
    expect(badge).toHaveFocus()
    await userEvent.setup().keyboard('{Enter}')
    await waitFor(() => expect(currentLocation().pathname).toBe('/activity'))
    expect(Object.fromEntries(currentLocation().searchParams)).toEqual({ tab: 'subagents', center: 'codex-one' })
  })

  it('a click on the row (not the badge) still opens the conversation', async () => {
    await showList()
    fireEvent.click(rowOf('cc-three')!)
    await waitFor(() => expect(currentLocation().pathname).toBe('/conversations/cc-three'))
  })

  it.fails('SubagentListItem and the expand list are gone: no toggle, no agent rows', async () => {
    const rows = await showList()
    // One list row per session; no agent rows.
    expect(document.querySelectorAll('[data-out-of-scope]')).toHaveLength(rows.length)
    for (const uuid of ['legacy-list', 'cc-three']) {
      const row = rowOf(uuid)!
      expect(row.querySelectorAll('button'), uuid).toHaveLength(0)
      expect(row.querySelector('[aria-expanded]'), uuid).toBeNull()
    }
    expect(screen.queryByText(LEGACY_AGENT_NAME)).toBeNull()
  })
})
