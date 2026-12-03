/**
 * Issue #46 P1-17, FK5 (plan §5): the header shows "Forked from" and "Forks"
 * for both sources; each link opens the other conversation, at the fork
 * point when it is known (models.md §3.4, §4.6; ui-words §4). Also the
 * Claude Code continuation links "Continued from" and "Continued in"
 * (never "Fork").
 *
 * §9 H7: "Forked from" and "Forks" replace the Codex "Parent:" and "Forks and
 * subagents:" rows of CodexHistoryLinks.tsx. A Codex subagent child is not a
 * fork: it links through the breadcrumb (breadcrumb.test.tsx), not here.
 *
 * Every `it.fails` waits for P1-17 (reason "46 P1-17"). Names: harness.tsx.
 */
import { describe, expect, it } from 'vitest'
import { fireEvent, waitFor } from '@testing-library/react'
import {
  CC_FORK,
  CC_NEXT,
  CODEX_CHILD,
  CODEX_FORK,
  CODEX_ROOT,
  SESSION,
  conversationHref,
  currentLocation,
  detail,
  detailsSection,
  link,
  linkInRow,
  renderPage,
  serve,
  sessionMessages,
  splitHref,
} from './harness'
import type { ConversationDetail, ConversationSource } from '@/lib/types'

function hrefOf(a: HTMLAnchorElement): string {
  const { path, search } = splitHref(a)
  const qs = search.toString()
  return qs ? `${path}?${qs}` : path
}

const CASES: { source: ConversationSource; root: string; fork: string }[] = [
  { source: 'CLAUDE_CODE', root: SESSION, fork: CC_FORK },
  { source: 'CODEX', root: CODEX_ROOT, fork: CODEX_FORK },
]

function pair(source: ConversationSource, root: string, fork: string): ConversationDetail[] {
  return [
    detail({
      uuid: root,
      source,
      name: 'Refactor the parser',
      messages: sessionMessages(),
      forks: [link(fork, 'Try the other parser', null)],
    }),
    detail({
      uuid: fork,
      source,
      name: 'Try the other parser',
      messages: sessionMessages(),
      fork_of: link(root, 'Refactor the parser', 'm-0003'),
    }),
  ]
}

describe.each(CASES)('FK5 fork links ($source)', ({ source, root, fork }) => {
  // 46 P1-17
  it.fails('the fork shows "Forked from" <title>, linked to the source at the fork point', async () => {
    serve({ conversations: pair(source, root, fork) })
    renderPage(`/conversations/${fork}`)
    const details = await detailsSection()
    const a = await waitFor(() => linkInRow(details, 'Forked from', 'Refactor the parser'))
    expect(hrefOf(a)).toBe(conversationHref(root, 'm-0003'))
  })

  // 46 P1-17
  it.fails('the source shows "Forks" <title>, linked to the fork', async () => {
    serve({ conversations: pair(source, root, fork) })
    renderPage(`/conversations/${root}`)
    const details = await detailsSection()
    const a = await waitFor(() => linkInRow(details, 'Forks', 'Try the other parser'))
    expect(hrefOf(a)).toBe(conversationHref(fork))
  })

  // 46 P1-17
  it.fails('each link opens the other conversation, both ways', async () => {
    serve({ conversations: pair(source, root, fork) })
    renderPage(`/conversations/${fork}`)
    let details = await detailsSection()
    fireEvent.click(await waitFor(() => linkInRow(details, 'Forked from', 'Refactor the parser')))
    await waitFor(() => expect(currentLocation().path).toBe(`/conversations/${root}`))
    expect(new URLSearchParams(currentLocation().search).get('highlight') ?? 'm-0003').toBe('m-0003')
    await waitFor(() => expect(document.querySelector('h1')?.textContent).toContain('Refactor the parser'))

    details = await detailsSection()
    fireEvent.click(await waitFor(() => linkInRow(details, 'Forks', 'Try the other parser')))
    await waitFor(() => expect(currentLocation().path).toBe(`/conversations/${fork}`))
    await waitFor(() => expect(document.querySelector('h1')?.textContent).toContain('Try the other parser'))
  })

  it('a conversation with no fork links shows neither row', async () => {
    serve({ conversations: [detail({ uuid: root, source, messages: sessionMessages() })] })
    renderPage(`/conversations/${root}`)
    const details = await detailsSection()
    expect(details.textContent).not.toMatch(/Forked from|Forks/)
  })
})

describe('FK5 / H7: the Codex rows are replaced', () => {
  // 46 P1-17
  it.fails('a Codex fork with parent_uuid and child_uuids shows "Forked from" and "Forks", not "Parent:" or "Forks and subagents:"', async () => {
    const PARENT_OF_ROOT = '019a1b2c-3d4e-7f60-8a9b-0c1d2e3f4a00'
    serve({
      conversations: [
        detail({ uuid: PARENT_OF_ROOT, source: 'CODEX', name: 'Plan the parser work' }),
        detail({
          uuid: CODEX_ROOT,
          source: 'CODEX',
          name: 'Fix the parser',
          messages: sessionMessages(),
          parent_uuid: PARENT_OF_ROOT,
          // A subagent child and a fork child: only the fork is a "Forks" link.
          child_uuids: [CODEX_CHILD, CODEX_FORK],
          fork_of: link(PARENT_OF_ROOT, 'Plan the parser work', null),
          forks: [link(CODEX_FORK, 'Fork: try a new lexer', null)],
        }),
        detail({ uuid: CODEX_CHILD, source: 'CODEX', name: 'Scout: callers of parse', parent_uuid: CODEX_ROOT }),
        detail({ uuid: CODEX_FORK, source: 'CODEX', name: 'Fork: try a new lexer', fork_of: link(CODEX_ROOT, 'Fix the parser', null) }),
      ],
    })
    renderPage(`/conversations/${CODEX_ROOT}`)
    const details = await detailsSection()
    await waitFor(() => linkInRow(details, 'Forked from', 'Plan the parser work'))
    linkInRow(details, 'Forks', 'Fork: try a new lexer')
    expect(details.textContent).not.toContain('Parent:')
    expect(details.textContent).not.toContain('Forks and subagents:')
    expect(details.textContent).not.toContain('Scout: callers of parse')
    expect(details.querySelector('[data-testid="codex-parent-row"]')).toBeNull()
    expect(details.querySelector('[data-testid="codex-children-row"]')).toBeNull()
  })
})

describe('Claude Code continuations: "Continued in" and "Continued from"', () => {
  function continued(): ConversationDetail[] {
    return [
      detail({
        uuid: SESSION,
        name: 'Refactor the parser',
        messages: sessionMessages(),
        continued_in: link(CC_NEXT, 'Refactor the parser, part 2', null),
      }),
      detail({
        uuid: CC_NEXT,
        name: 'Refactor the parser, part 2',
        messages: sessionMessages(),
        continued_from: link(SESSION, 'Refactor the parser', null),
      }),
    ]
  }

  // 46 P1-17
  it.fails('the session before shows "Continued in" <title>, and the link opens the session after', async () => {
    serve({ conversations: continued() })
    renderPage(`/conversations/${SESSION}`)
    const details = await detailsSection()
    const a = await waitFor(() => linkInRow(details, 'Continued in', 'Refactor the parser, part 2'))
    expect(hrefOf(a)).toBe(conversationHref(CC_NEXT))
    fireEvent.click(a)
    await waitFor(() => expect(currentLocation().path).toBe(`/conversations/${CC_NEXT}`))
    await waitFor(() => expect(document.querySelector('h1')?.textContent).toContain('part 2'))
  })

  // 46 P1-17
  it.fails('the session after shows "Continued from" <title>, never a fork word', async () => {
    serve({ conversations: continued() })
    renderPage(`/conversations/${CC_NEXT}`)
    const details = await detailsSection()
    const a = await waitFor(() => linkInRow(details, 'Continued from', 'Refactor the parser'))
    expect(hrefOf(a)).toBe(conversationHref(SESSION))
    expect(details.textContent).not.toMatch(/Forked from|Forks/)
  })
})
