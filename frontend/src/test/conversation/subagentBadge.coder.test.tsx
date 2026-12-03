/**
 * Issue #46 P1-20 (H4 unit part): the subagent badge on Conversation List rows.
 *
 * - The badge shows `subagent_count` for any source that reports it; nothing
 *   when the count is absent (unknown) or 0.
 * - It opens `/activity?tab=subagents&center=<uuid>` and keeps the list
 *   parameters (activity-url.md §3), also a pin set after the first render.
 * - The badge does not select the row; the row's click and Enter still do.
 * - No expand list and no agent rows.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { http, HttpResponse } from 'msw'
import { server } from '../mocks/server'
import { render, screen, userEvent, waitFor } from '../utils'
import { ConversationList } from '../../components/conversation/ConversationList'
import type { ConversationListItem } from '../../lib/types'

const CC = '11111111-1111-4111-8111-111111111111'
const row = (over: Partial<ConversationListItem>): ConversationListItem => ({
  uuid: CC,
  name: 'Refactor the parser',
  model: 'claude-opus-5-5',
  created_at: '2026-11-20T10:00:00Z',
  updated_at: '2026-11-20T11:30:00Z',
  is_starred: false,
  message_count: 42,
  has_branches: false,
  source: 'CLAUDE_CODE',
  ...over,
})

function serve(rows: ConversationListItem[]) {
  server.use(http.get('/api/conversations', () => HttpResponse.json(rows)))
}

beforeEach(() => {
  window.history.replaceState(null, '', '/conversations')
  server.use(
    http.get('/api/bookmarks', () => HttpResponse.json({ bookmarks: [] })),
    http.get('/api/preferences', () => HttpResponse.json({ version: 1, data: {} })),
  )
})

describe('subagent badge on list rows (P1-20)', () => {
  it('shows the count with its words for Claude Code, Codex, and Cowork rows; nothing for 0 or unknown', async () => {
    serve([
      row({ uuid: 'cc-3', name: 'cc three', subagent_count: 3 }),
      row({ uuid: 'cx-1', name: 'codex one', source: 'CODEX', subagent_count: 1 }),
      row({ uuid: 'cw-2', name: 'cowork two', source: 'CLAUDE_COWORK', subagent_count: 2 }),
      row({ uuid: 'cc-0', name: 'cc zero', subagent_count: 0 }),
      row({ uuid: 'cc-x', name: 'cc unknown' }),
      row({ uuid: 'dt', name: 'desktop', source: 'CLAUDE_AI' }),
    ])
    render(<ConversationList />)
    await screen.findByText('cc unknown')

    const badges = screen.getAllByTestId('list-row-subagent-badge')
    expect(badges.map((b) => b.textContent)).toEqual(['3', '1', '2'])
    expect(badges[0]).toHaveAccessibleName('Show 3 subagents in Activity')
    expect(badges[0]).toHaveAttribute('title', 'Show 3 subagents in Activity')
    expect(badges[1]).toHaveAccessibleName('Show 1 subagent in Activity')
    expect(badges[0]).toHaveAttribute('href', '/activity?tab=subagents&center=cc-3')
  })

  it('a click opens the Subagents tab on that session, keeps the pin, and does not select the row', async () => {
    serve([row({ subagent_count: 3 })])
    render(<ConversationList />)
    const badge = await screen.findByTestId('list-row-subagent-badge')
    // The scope pin writes ?pin= with replaceState after the first render.
    window.history.replaceState(null, '', '/conversations?pin=project%3A%2Fhome%2Ffixture')

    await userEvent.click(badge)
    await waitFor(() => expect(window.location.pathname).toBe('/activity'))
    const p = new URLSearchParams(window.location.search)
    expect(p.get('tab')).toBe('subagents')
    expect(p.get('center')).toBe(CC)
    expect(p.get('pin')).toBe('project:/home/fixture')
  })

  it('Enter on the focused badge opens Activity, not the conversation', async () => {
    serve([row({ subagent_count: 2 })])
    render(<ConversationList />)
    const badge = await screen.findByTestId('list-row-subagent-badge')
    badge.focus()
    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(window.location.pathname).toBe('/activity'))
  })

  it('the row click and Enter still open the conversation', async () => {
    serve([row({ subagent_count: 2 })])
    render(<ConversationList />)
    await userEvent.click(await screen.findByText('Refactor the parser'))
    await waitFor(() => expect(window.location.pathname).toBe(`/conversations/${CC}`))

    window.history.replaceState(null, '', '/conversations')
    const rowEl = screen.getByTestId('list-row-subagent-badge').closest('[role="button"]') as HTMLElement
    rowEl.focus()
    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(window.location.pathname).toBe(`/conversations/${CC}`))
  })

  it('the grouped view shows the badge too, and no row expands into agent rows', async () => {
    serve([row({ subagent_count: 4, project_path: '/home/fixture/parser', project_name: 'parser' })])
    render(<ConversationList groupByProject={true} />)
    const badge = await screen.findByTestId('list-row-subagent-badge')
    expect(badge.textContent).toBe('4')
    expect(screen.getAllByRole('button').filter((b) => b.textContent === '4')).toHaveLength(0)
  })
})
