/**
 * #170 G4b (coder's tests): the Antigravity items of the frontend.
 *
 *   - The SourceBadge text and row tooltip from `source_interface`.
 *   - The Details rows: "Conversation ID:" (copy), "Antigravity home:"
 *     (shows ~/..., copies the absolute path), and "Interface:" (copy).
 *   - The source filter item, from the registry JSON.
 *   - The notice labels "System message" and "Checkpoint".
 *   - The reply label "Antigravity <model>".
 *
 * The tester's acceptance tests live in another file.
 */
import { beforeAll, describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ConversationHeader } from '@/components/conversation/ConversationHeader'
import { SourceBadge } from '@/components/conversation/SourceBadge'
import { NoticeRow } from '@/components/message/NoticeRow'
import { SearchPinProvider } from '@/contexts/SearchPinContext'
import { NOTICE_LABELS, replyLabel, senderLabel } from '@/lib/modelName'
import { sourceDescriptor, sourceHas, SOURCES } from '@/lib/sources'
import { isSourceFilter, type ConversationDetail, type Message } from '@/lib/types'
import { serveApp, setRealRegistry } from '../sources/fakeRegistry'

vi.mock('@/components/conversation/ListFilterButton', () => ({ ListFilterButton: () => null }))

const ID = '2b1c7f3e-4d5a-4b6c-8d7e-9f0a1b2c3d4e'

function antigravity(overrides: Partial<ConversationDetail> = {}): ConversationDetail {
  return {
    uuid: ID,
    name: 'Plan the garden beds',
    source: 'ANTIGRAVITY',
    model: 'gemini-4-hydrogen-low',
    created_at: '2026-12-17T09:00:00Z',
    updated_at: '2026-12-17T09:05:00Z',
    message_count: 4,
    has_branches: false,
    messages: [],
    compact_markers: [],
    prelude_hidden_count: 0,
    file_path: null,
    project_path: null,
    git_branch: null,
    sandbox_path: null,
    error: null,
    source_home: '~/.gemini/antigravity-cli',
    source_home_abs: '/home/user/.gemini/antigravity-cli',
    source_interface: 'CLI',
    ...overrides,
  } as unknown as ConversationDetail
}

function renderHeader(conversation: ConversationDetail) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <SearchPinProvider>
          <ConversationHeader conversation={conversation} onOpenTree={vi.fn()} />
        </SearchPinProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('Antigravity in the registry', () => {
  it('is the last source, with the labels and flags of the brief', () => {
    expect(SOURCES.at(-1)?.id).toBe('ANTIGRAVITY')
    expect(sourceDescriptor('ANTIGRAVITY')).toMatchObject({
      label: 'Antigravity',
      short_label: 'Antigravity',
      assistant_label: 'Antigravity',
      has_projects: true,
      has_archive_state: false,
      has_organizations: false,
      refetchable: false,
    })
    expect(isSourceFilter('ANTIGRAVITY')).toBe(true)
    expect(sourceHas('ANTIGRAVITY', 'has_projects')).toBe(true)
  })
})

describe('Antigravity SourceBadge', () => {
  it.each([
    ['CLI', 'Antigravity CLI'],
    ['desktop', 'Antigravity desktop'],
    [null, 'Antigravity'],
    [undefined, 'Antigravity'],
  ] as const)('interface %s: the header says "%s", and the row tooltip too', (iface, text) => {
    const header = render(<SourceBadge source="ANTIGRAVITY" variant="header" sourceInterface={iface} />)
    expect(header.container.textContent).toBe(text)
    expect(header.container.querySelector('.lucide-orbit')).not.toBeNull()
    header.unmount()
    const row = render(<SourceBadge source="ANTIGRAVITY" variant="row" sourceInterface={iface} />)
    expect(row.container.querySelector('span')?.getAttribute('title')).toBe(text)
  })

  it('the header badge of a conversation uses its interface', () => {
    renderHeader(antigravity({ source_interface: 'desktop' }))
    expect(screen.getByText('Antigravity desktop')).toBeInTheDocument()
  })
})

/** Click a copy button and check what reached the clipboard. */
async function copied(title: string): Promise<string> {
  const user = userEvent.setup()
  const writeText = vi.fn().mockResolvedValue(undefined)
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
  const btn = screen.getByTitle(title)
  await user.click(btn)
  await waitFor(() => expect(btn.querySelector('.lucide-check')).not.toBeNull())
  return writeText.mock.calls[0][0] as string
}

describe('Antigravity Details rows', () => {
  it('"Conversation ID:" copies the id; no "Session ID:"; the Activity link (G5)', async () => {
    renderHeader(antigravity())
    expect(screen.getByText('Conversation ID:')).toBeInTheDocument()
    expect(screen.queryByText('Session ID:')).toBeNull()
    expect(screen.queryByText('Thread ID:')).toBeNull()
    expect(screen.getByTestId('details-show-in-activity')).toBeInTheDocument()
    expect(await copied('Click to copy conversation ID')).toBe(ID)
  })

  it('"Antigravity home:" shows ~/... and copies the absolute path', async () => {
    renderHeader(antigravity())
    expect(screen.getByText('Antigravity home:')).toBeInTheDocument()
    expect(screen.getByText('~/.gemini/antigravity-cli')).toBeInTheDocument()
    expect(await copied('Click to copy Antigravity home')).toBe('/home/user/.gemini/antigravity-cli')
  })

  it('the home copies the shown value when the absolute path is missing', async () => {
    renderHeader(antigravity({ source_home_abs: null }))
    expect(await copied('Click to copy Antigravity home')).toBe('~/.gemini/antigravity-cli')
  })

  it.each(['CLI', 'desktop'] as const)('"Interface:" shows %s and copies it', async (iface) => {
    renderHeader(antigravity({ source_interface: iface }))
    expect(screen.getByText('Interface:')).toBeInTheDocument()
    expect(screen.getByTestId('antigravity-interface').textContent).toBe(iface)
    expect(await copied('Click to copy interface')).toBe(iface)
  })

  it('no home and no interface: those rows do not show', () => {
    renderHeader(antigravity({ source_home: null, source_home_abs: null, source_interface: null }))
    expect(screen.getByText('Conversation ID:')).toBeInTheDocument()
    expect(screen.queryByText('Antigravity home:')).toBeNull()
    expect(screen.queryByTestId('antigravity-interface')).toBeNull()
  })
})

describe('Antigravity in the source filter', { timeout: 20_000 }, () => {
  beforeAll(() => {
    // Radix Select needs these to open in jsdom.
    Element.prototype.hasPointerCapture = () => false
    Element.prototype.releasePointerCapture = () => {}
  })

  it('the real registry gives an "Antigravity" item, last, with the Orbit icon', async () => {
    setRealRegistry()
    const { AppProviders } = await import('../sources/harness')
    const { Sidebar } = await import('@/components/layout/Sidebar')
    serveApp({ sourceFilter: 'all', sidebarFiltersOpen: true })
    render(
      <AppProviders>
        <Sidebar />
      </AppProviders>,
    )
    await userEvent.setup().click(await screen.findByTestId('source-filter-select'))
    const items = await screen.findAllByRole('option')
    const last = items.at(-1)
    expect(last?.textContent).toBe('Antigravity')
    expect(last?.querySelector('.lucide-orbit')).not.toBeNull()
  })
})

describe('Antigravity notices and reply labels', () => {
  it.each([
    ['system-message', 'System message'],
    ['checkpoint', 'Checkpoint'],
  ] as const)('the notice kind %s is labelled "%s"', async (kind, label) => {
    expect(NOTICE_LABELS[kind]).toBe(label)
    const msg = { uuid: 'm', sender: 'assistant', text: 'x', notice_kind: kind } as unknown as Message
    expect(senderLabel(msg, 'Antigravity')).toBe(label)
    render(<NoticeRow kind={kind} text="The bed plan is saved." />)
    const row = screen.getByTestId('notice-row')
    expect(row).toHaveAttribute('data-kind', kind)
    expect(screen.queryByText('The bed plan is saved.')).toBeNull()
    await userEvent.setup().click(screen.getByRole('button', { name: label }))
    expect(screen.getByText('The bed plan is saved.')).toBeInTheDocument()
  })

  it('a reply names its model after the assistant label', () => {
    const assistant = sourceDescriptor('ANTIGRAVITY')!.assistant_label
    expect(replyLabel(assistant, 'gemini-4-hydrogen-low')).toBe('Antigravity gemini-4-hydrogen-low')
    expect(replyLabel(assistant, null)).toBe('Antigravity')
  })

  it('the viewer labels an Antigravity reply "Antigravity <model>"', async () => {
    setRealRegistry()
    const { AppProviders } = await import('../sources/harness')
    const { MessageBubble } = await import('@/components/message/MessageBubble')
    serveApp({})
    const reply = {
      uuid: 'r1', sender: 'assistant', text: 'Two beds of kale.', content: [{ type: 'text', text: 'Two beds of kale.' }],
      created_at: '2026-12-17T09:01:00Z', updated_at: '2026-12-17T09:01:00Z', model: 'gemini-4-hydrogen-low',
    } as unknown as Message
    render(
      <AppProviders>
        <MessageBubble message={reply} conversationId={ID} conversationSource="ANTIGRAVITY" />
      </AppProviders>,
    )
    expect(await screen.findByText('Antigravity gemini-4-hydrogen-low')).toBeInTheDocument()
  })
})
