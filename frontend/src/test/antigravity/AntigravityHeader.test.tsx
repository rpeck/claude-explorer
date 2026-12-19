/**
 * #170 G4b: the header of an Antigravity conversation (G4 brief, "G4b";
 * plan A4, A5).
 *
 *   - The source badge says "Antigravity CLI" or "Antigravity desktop" from
 *     `source_interface`; with no value, "Antigravity".
 *   - The Details: "Conversation ID:" with a copy button (a user pastes the
 *     id into `agy --conversation <id>`), the home (`source_home` shown, the
 *     copy button copies `source_home_abs`, as for Codex), and the interface.
 *   - No "Show in Activity" link yet (G5 adds it).
 *
 * The queries use the shown text, not the copy buttons' labels, which the
 * brief does not name. Each `it.fails` (comment "170 G4b coder") fails today
 * for the reason in its comment; the coder turns it into `it`.
 */
import { createElement, type ComponentType, type ReactNode } from 'react'
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { serveApp } from '../sources/fakeRegistry'
import {
  CLI_HOME_ABS,
  CLI_HOME_SHOWN,
  CONVERSATION_ID,
  DESKTOP_HOME_ABS,
  DESKTOP_HOME_SHOWN,
  antigravityDetail,
  clearLocalStorage,
  importModule,
  setAntigravityRegistry,
} from './antigravityHelpers'

async function renderHeader(conversation: Record<string, unknown>) {
  const { AppProviders } = await importModule<{ AppProviders: ComponentType<{ children: ReactNode }> }>(
    '@/test/sources/harness',
  )
  const { ConversationHeader } = await importModule<{ ConversationHeader: ComponentType<Record<string, unknown>> }>(
    '@/components/conversation/ConversationHeader',
  )
  serveApp({})
  const view = render(
    createElement(AppProviders, null, createElement(ConversationHeader, { conversation, onOpenTree: vi.fn() })),
  )
  await screen.findByRole('heading', { level: 1 })
  return view
}

function stubClipboard() {
  const spy = vi.fn<(text: string) => Promise<void>>(() => Promise.resolve())
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: spy } })
  return spy
}

async function click(el: HTMLElement) {
  await act(async () => {
    fireEvent.click(el)
  })
}

/** The Details block (the `<details>` element). */
function details(container: HTMLElement): HTMLElement {
  const el = container.querySelector('details')
  if (!el) throw new Error('no Details block')
  return el as HTMLElement
}

/** The header badge: the badge's text is the only text of the line's first child. */
function badgeText(container: HTMLElement): string {
  const h1Row = container.querySelector('h1')?.parentElement
  const metaRow = h1Row?.nextElementSibling
  return metaRow?.firstElementChild?.textContent?.trim() ?? ''
}

/** The copy button inside `scope` whose shown text is exactly `text`. */
function copyButtonShowing(scope: HTMLElement, text: string): HTMLElement {
  const btn = within(scope)
    .getAllByRole('button')
    .find((b) => b.textContent?.trim() === text)
  if (!btn) throw new Error(`no button that shows ${text}`)
  return btn
}

beforeEach(() => {
  clearLocalStorage()
  setAntigravityRegistry()
})

describe('Antigravity source badge', () => {
  // 170 G4b coder: today the badge reads only the descriptor's short_label, "Antigravity".
  it('source_interface "CLI": the header badge says "Antigravity CLI"', async () => {
    const { container } = await renderHeader(antigravityDetail({ source_interface: 'CLI' }))
    expect(badgeText(container)).toBe('Antigravity CLI')
  })

  // 170 G4b coder: today the badge reads only the descriptor's short_label, "Antigravity".
  it('source_interface "desktop": the header badge says "Antigravity desktop"', async () => {
    const { container } = await renderHeader(
      antigravityDetail({
        source_interface: 'desktop',
        source_home: DESKTOP_HOME_SHOWN,
        source_home_abs: DESKTOP_HOME_ABS,
      }),
    )
    expect(badgeText(container)).toBe('Antigravity desktop')
  })

  it('no source_interface: the header badge says "Antigravity"', async () => {
    const { container } = await renderHeader(antigravityDetail({ source_interface: null }))
    expect(badgeText(container)).toBe('Antigravity')
  })

  it('the badge helper reads the badge of a Codex conversation too (guards badgeText)', async () => {
    const { codexDetail, setCodexRegistry } = await import('../codex/codexHelpers')
    setCodexRegistry()
    const { container } = await renderHeader(codexDetail())
    expect(badgeText(container)).toBe('Codex')
  })
})

describe('Antigravity Details rows', () => {
  // 170 G4b coder: today an Antigravity conversation gets the "Session ID:" row.
  it('"Conversation ID:" shows the id, and its copy button copies the id exactly', async () => {
    const writeText = stubClipboard()
    const { container } = await renderHeader(antigravityDetail())
    const block = details(container)
    const label = within(block).getByText('Conversation ID:')
    const row = label.parentElement as HTMLElement
    const btn = copyButtonShowing(row, CONVERSATION_ID)
    await click(btn)
    expect(writeText).toHaveBeenCalledTimes(1)
    expect(writeText).toHaveBeenCalledWith(CONVERSATION_ID)
  })

  // 170 G4b coder: today an Antigravity conversation gets the "Session ID:" row.
  it('no "Session ID:" and no Codex "Thread ID:" row', async () => {
    const { container } = await renderHeader(antigravityDetail())
    const block = details(container)
    expect(within(block).queryByText(/Session ID:/)).toBeNull()
    expect(within(block).queryByText(/Thread ID|Codex name|Codex home/)).toBeNull()
    expect(within(block).getByText('Conversation ID:')).toBeInTheDocument()
  })

  // 170 G4b coder: today the default row adds "Show in Activity" for every source but Desktop.
  it('no "Show in Activity" link (G5 adds it)', async () => {
    const { container } = await renderHeader(antigravityDetail())
    expect(within(details(container)).getByText('Conversation ID:')).toBeInTheDocument()
    expect(screen.queryByTestId('details-show-in-activity')).toBeNull()
    expect(screen.queryByText('Show in Activity')).toBeNull()
  })

  // 170 G4b coder: today no row shows source_home for an Antigravity conversation.
  it('the home shows the ~/ form and its copy button copies the absolute path', async () => {
    const writeText = stubClipboard()
    const { container } = await renderHeader(antigravityDetail())
    const btn = copyButtonShowing(details(container), CLI_HOME_SHOWN)
    expect(btn).not.toHaveTextContent(CLI_HOME_ABS)
    await click(btn)
    expect(writeText).toHaveBeenCalledTimes(1)
    expect(writeText).toHaveBeenCalledWith(CLI_HOME_ABS)
  })

  // 170 G4b coder: today no row shows source_home for an Antigravity conversation.
  it('with no absolute home path, the home copy button copies source_home', async () => {
    const writeText = stubClipboard()
    const { container } = await renderHeader(antigravityDetail({ source_home_abs: null }))
    await click(copyButtonShowing(details(container), CLI_HOME_SHOWN))
    expect(writeText).toHaveBeenCalledWith(CLI_HOME_SHOWN)
  })

  // 170 G4b coder: today no row shows source_interface.
  it('the Details show the interface "CLI"', async () => {
    const { container } = await renderHeader(antigravityDetail({ source_interface: 'CLI' }))
    // Case-sensitive: the home "antigravity-cli" must not count.
    expect(within(details(container)).getAllByText(/\bCLI\b/).length).toBeGreaterThan(0)
  })

  // 170 G4b coder: today no row shows source_interface.
  it('the Details show the interface "desktop"', async () => {
    const { container } = await renderHeader(
      antigravityDetail({
        source_interface: 'desktop',
        source_home: DESKTOP_HOME_SHOWN,
        source_home_abs: DESKTOP_HOME_ABS,
      }),
    )
    expect(within(details(container)).getAllByText(/\bdesktop\b/i).length).toBeGreaterThan(0)
  })

  it('the fixture puts "CLI" and "desktop" nowhere else in the Details (guards the two tests above)', async () => {
    const { container } = await renderHeader(antigravityDetail({ source_interface: null }))
    const text = details(container).textContent ?? ''
    expect(text).not.toMatch(/\bCLI\b/)
    expect(text).not.toMatch(/\bdesktop\b/i)
  })
})

describe('Other sources keep their Details', () => {
  for (const source of ['CLAUDE_CODE', 'CLAUDE_COWORK']) {
    it(`${source}: "Session ID:", no "Conversation ID:"`, async () => {
      const { container } = await renderHeader(
        antigravityDetail({
          source,
          source_name: null,
          source_home: null,
          source_home_abs: null,
          source_interface: null,
        }),
      )
      const block = details(container)
      expect(within(block).getByText('Session ID:')).toBeInTheDocument()
      expect(within(block).queryByText('Conversation ID:')).toBeNull()
    })
  }
})
