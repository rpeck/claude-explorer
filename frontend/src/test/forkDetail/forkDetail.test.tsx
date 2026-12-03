/**
 * Issue #46 P1-29 (plan §5 FK5, §9 H7): one set of fork links in the header
 * for both sources. The backend now sends `fork_of` and `forks` (models.md
 * §3.4), so the old Codex rows of CodexHistoryLinks.tsx ("Parent:" and
 * "Forks and subagents:", from `parent_uuid` and `child_uuids`) are gone:
 * a Codex subagent links through the breadcrumb, a fork through "Forked from"
 * and "Forks".
 *
 * `it.fails` marks what fails until P1-29 removes the old rows (comment
 * "46 P1-29"); the combine turns them back into `it`.
 *
 * Names: the P1-17 harness (../agentRoute/harness.tsx); the old rows'
 * test ids `codex-parent-row` and `codex-children-row`.
 */
import { describe, expect, it } from 'vitest'
import { waitFor } from '@testing-library/react'
import {
  CC_FORK,
  CODEX_CHILD,
  CODEX_FORK,
  CODEX_ROOT,
  SESSION,
  detail,
  detailsSection,
  link,
  linkInRow,
  renderPage,
  serve,
  sessionMessages,
} from '../agentRoute/harness'
import type { ConversationDetail, ConversationSource } from '@/lib/types'

const PARENT_OF_ROOT = '019a1b2c-3d4e-7f60-8a9b-0c1d2e3f4a00'
const OLD_WORDS = ['Parent:', 'Forks and subagents:']

function noOldRows(details: HTMLElement): void {
  for (const w of OLD_WORDS) expect(details.textContent).not.toContain(w)
  expect(details.querySelector('[data-testid="codex-parent-row"]')).toBeNull()
  expect(details.querySelector('[data-testid="codex-children-row"]')).toBeNull()
}

const CASES: { source: ConversationSource; root: string; fork: string }[] = [
  { source: 'CLAUDE_CODE', root: SESSION, fork: CC_FORK },
  { source: 'CODEX', root: CODEX_ROOT, fork: CODEX_FORK },
]

describe.each(CASES)('P1-29: the detail fork links ($source)', ({ source, root, fork }) => {
  it('a detail with fork_of and forks shows "Forked from" and "Forks", never the old Codex rows', async () => {
    const codex = source === 'CODEX'
    const conversations: ConversationDetail[] = [
      detail({ uuid: PARENT_OF_ROOT, source, name: 'Plan the parser work' }),
      detail({
        uuid: root,
        source,
        name: 'Fix the parser',
        messages: sessionMessages(),
        // A Codex thread still carries parent_uuid and child_uuids on the wire.
        ...(codex ? { parent_uuid: PARENT_OF_ROOT, child_uuids: [CODEX_CHILD, fork] } : {}),
        fork_of: link(PARENT_OF_ROOT, 'Plan the parser work', 'm-0002'),
        forks: [link(fork, 'Try a new lexer', null)],
      }),
      detail({ uuid: fork, source, name: 'Try a new lexer', fork_of: link(root, 'Fix the parser', null) }),
    ]
    if (codex) conversations.push(detail({ uuid: CODEX_CHILD, source, name: 'Scout: callers of parse', parent_uuid: root }))
    serve({ conversations })
    renderPage(`/conversations/${root}`)
    const details = await detailsSection()
    await waitFor(() => linkInRow(details, 'Forked from', 'Plan the parser work'))
    linkInRow(details, 'Forks', 'Try a new lexer')
    noOldRows(details)
    expect(details.textContent).not.toContain('Scout: callers of parse')
  })
})

describe('P1-29: the old Codex rows are gone', () => {
  // 46 P1-29: a Codex thread whose only relatives are subagents gets no fork_of
  // or forks (omitted), and still no "Parent:" or "Forks and subagents:" row.
  it('a Codex thread with parent_uuid and child_uuids and no fork links shows no old row', async () => {
    serve({
      conversations: [
        detail({ uuid: PARENT_OF_ROOT, source: 'CODEX', name: 'Plan the parser work' }),
        detail({
          uuid: CODEX_ROOT,
          source: 'CODEX',
          name: 'Fix the parser',
          messages: sessionMessages(),
          parent_uuid: PARENT_OF_ROOT,
          child_uuids: [CODEX_CHILD],
        }),
        detail({ uuid: CODEX_CHILD, source: 'CODEX', name: 'Scout: callers of parse', parent_uuid: CODEX_ROOT }),
      ],
    })
    renderPage(`/conversations/${CODEX_ROOT}`)
    const details = await detailsSection()
    noOldRows(details)
    expect(details.textContent).not.toMatch(/Forked from|Forks/)
  })

  // 46 P1-29
  it('CodexHistoryLinks.tsx is deleted and the header no longer names it', () => {
    const files = import.meta.glob('/src/components/conversation/CodexHistoryLinks.tsx')
    expect(Object.keys(files)).toEqual([])
    const header = import.meta.glob<string>('/src/components/conversation/ConversationHeader.tsx', {
      query: '?raw',
      import: 'default',
      eager: true,
    })
    const src = Object.values(header)
    expect(src).toHaveLength(1)
    expect(src[0]).not.toContain('CodexHistoryLinks')
  })
})
