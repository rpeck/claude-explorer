/**
 * 46 P1-20: a flip of a churning context (SettingsContext, SearchPanelContext)
 * re-renders no Conversation List row (AGENTS.md, Performance Work rules 1
 * and 2). The rows are memoized and their callbacks are stable.
 *
 * Probe: TitleText is mocked with a per-title render counter; only the rows
 * render it here (SearchPanel is mocked out). Each flip is checked on its
 * own, after a canary shows that the flip landed.
 */
import { useLocation } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { server } from '../mocks/server'
import { useSettings } from '@/contexts/SettingsContext'
import { useSearchPanel } from '@/contexts/SearchPanelContext'
import { appRows, renderShell, serveRows, sidebarIds } from '../listView/listViewHarness'

const renders = vi.hoisted(() => new Map<string, number>())

vi.mock('@/components/TitleText', () => ({
  TitleText: ({ text }: { text: string }) => {
    renders.set(text, (renders.get(text) ?? 0) + 1)
    return <>{text}</>
  },
}))
vi.mock('@/components/search/SearchPanel', () => ({ SearchPanel: () => null }))

function FlipPage() {
  const s = useSettings()
  const sp = useSearchPanel()
  return (
    <div>
      <div data-testid="canary">
        {[s.expandAllTools, s.showCodeMode, sp.isOpen, sp.contextSize, useLocation().pathname].join('|')}
      </div>
      <button onClick={() => s.setExpandAllTools(!s.expandAllTools)}>flip-expand</button>
      <button onClick={() => s.setShowCodeMode(!s.showCodeMode)}>flip-codemode</button>
      <button onClick={() => sp.toggle()}>flip-panel</button>
      <button onClick={() => sp.setContextSize(sp.contextSize === 'full' ? 'snippet' : 'full')}>flip-context</button>
    </div>
  )
}

const canary = () => screen.getByTestId('canary').textContent

describe('Conversation List rows skip context flips (46 P1-20)', () => {
  it('each Settings and SearchPanel flip commits no row; a selection re-renders the selected row', async () => {
    const rows = appRows().map((c, i) => (i === 0 ? { ...c, subagent_count: 2 } : c))
    serveRows(rows, {})
    server.use(http.get('/api/bookmarks', () => HttpResponse.json({ bookmarks: [] })))
    renderShell('/conversations', <FlipPage />)
    await waitFor(() => expect(sidebarIds(rows)).toEqual(rows.map((c) => c.uuid)))
    await screen.findByTestId('list-row-subagent-badge')
    const user = userEvent.setup()

    for (const flip of ['flip-expand', 'flip-codemode', 'flip-panel', 'flip-context']) {
      const before = new Map(renders)
      const was = canary()
      await user.click(screen.getByRole('button', { name: flip }))
      await waitFor(() => expect(canary()).not.toBe(was))
      expect(Object.fromEntries(renders), flip).toEqual(Object.fromEntries(before))
    }

    const name = rows[0].name as string
    const before = renders.get(name) ?? 0
    await user.click(screen.getByText(name))
    await waitFor(() => expect(canary()).toContain(`/conversations/${rows[0].uuid}`))
    expect(renders.get(name)).toBeGreaterThan(before)
  })
})
