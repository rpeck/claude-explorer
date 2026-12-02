/**
 * 46 P1-15 (G12 unit part): the pure `visibleConversations` and
 * `orderedConversations` of lib/conversationListView.ts.
 *
 * Expected ids are written out by hand, never taken from another call to
 * the selector. The clock is fixed. Names come from ./listViewApi.ts.
 *
 * Rules (plan §3 P1-15, §9 H6, U-c; global "UI controls: no exceptions"):
 *   - every sidebar filter: project or path, the "Last:" window, source,
 *     workspace, the typed title search (also when it is not in the URL),
 *     the URL title filter, and the named filter;
 *   - the search pin only dims rows: it removes none;
 *   - the open conversation gets no exception.
 */
import { describe, expect, it } from 'vitest'
import { visibleIds, visibleIdsRaw, orderedIds, NO_FILTERS, type OrderOptions } from './listViewApi'
import { ago, conv, HIDE_NOTES } from './listViewHarness'

const NOW = Date.parse('2026-11-30T12:00:00Z')
const HOUR = 3_600_000

// In the server's order: newest first.
const ROWS = [
  conv('a1', { updated_at: ago(NOW, 1), project_name: 'alpha', project_path: '/home/u/src/alpha' }),
  conv('a2', { updated_at: ago(NOW, 2), project_name: 'Alpha', project_path: '/home/u/work/alpha' }),
  conv('d1', { updated_at: ago(NOW, 3), source: 'CLAUDE_AI', organization_id: 'org-1', name: 'Desktop chat' }),
  conv('x1', { updated_at: ago(NOW, 4), source: 'CODEX', project_name: 'gamma', project_path: '/home/u/src/gamma', name: 'Refactor parser' }),
  conv('w1', { updated_at: ago(NOW, 5), source: 'CLAUDE_COWORK', organization_id: 'org-1' }),
  conv('b1', { updated_at: ago(NOW, 30), project_name: 'beta', project_path: '/home/u/src/beta' }),
  conv('d2', { updated_at: ago(NOW, 50), source: 'CLAUDE_AI', organization_id: 'org-2' }),
]
const ALL = ROWS.map((c) => c.uuid)

describe('visibleConversations (46 P1-15)', () => {
  // 46 P1-15: visibleConversations does not exist yet.
  it.fails('no filter keeps every row, in the input order', () => {
    expect(visibleIds(ROWS, {}, NOW)).toEqual(ALL)
  })

  // 46 P1-15
  it.fails('an empty list gives an empty list', () => {
    expect(visibleIds([], NO_FILTERS, NOW)).toEqual([])
  })

  // 46 P1-15
  it.fails('?project= matches the project name, ignoring case', () => {
    expect(visibleIds(ROWS, { project: 'ALPHA' }, NOW)).toEqual(['a1', 'a2'])
  })

  // 46 P1-15
  it.fails('?path= matches one exact project_path, and wins over a project', () => {
    expect(visibleIds(ROWS, { path: '/home/u/src/alpha' }, NOW)).toEqual(['a1'])
    expect(visibleIds(ROWS, { path: '/home/u/src/alpha', project: 'beta' }, NOW)).toEqual(['a1'])
    expect(visibleIds(ROWS, { path: '/home/u/src' }, NOW)).toEqual([])
  })

  // 46 P1-15
  it.fails('"Last:" keeps a row exactly at the window edge and drops one 1 ms older', () => {
    const edge = [
      conv('in', { updated_at: new Date(NOW - 24 * HOUR).toISOString() }),
      conv('out', { updated_at: new Date(NOW - 24 * HOUR - 1).toISOString() }),
    ]
    expect(visibleIds(edge, { recentHours: 24 }, NOW)).toEqual(['in'])
  })

  // 46 P1-15
  it.fails('"Last:" uses the clock it is given, and "Forever" (null) keeps old rows', () => {
    expect(visibleIds(ROWS, { recentHours: 24 }, NOW)).toEqual(['a1', 'a2', 'd1', 'x1', 'w1'])
    expect(visibleIds(ROWS, { recentHours: 24 }, NOW + 21.5 * HOUR)).toEqual(['a1', 'a2'])
    expect(visibleIds(ROWS, { recentHours: null }, NOW)).toEqual(ALL)
  })

  // 46 P1-15
  it.fails('source keeps only that source; "all" keeps every source', () => {
    expect(visibleIds(ROWS, { source: 'CLAUDE_AI' }, NOW)).toEqual(['d1', 'd2'])
    expect(visibleIds(ROWS, { source: 'CODEX' }, NOW)).toEqual(['x1'])
    expect(visibleIds(ROWS, { source: 'all' }, NOW)).toEqual(ALL)
  })

  // 46 P1-15
  it.fails('workspace keeps only rows of that organization (a row with none is out)', () => {
    expect(visibleIds(ROWS, { organizationId: 'org-1' }, NOW)).toEqual(['d1', 'w1'])
    expect(visibleIds(ROWS, { organizationId: null }, NOW)).toEqual(ALL)
  })

  // 46 P1-15
  it.fails('the typed search matches the title or the project path, ignoring case', () => {
    expect(visibleIds(ROWS, { search: 'PARSER' }, NOW)).toEqual(['x1'])
    expect(visibleIds(ROWS, { search: '/work/' }, NOW)).toEqual(['a2'])
    expect(visibleIds(ROWS, { search: 'no such text' }, NOW)).toEqual([])
  })

  // 46 P1-15
  it.fails('the URL title filter: glob and regex modes', () => {
    expect(visibleIds(ROWS, { title: 'Desktop*' }, NOW)).toEqual(['d1'])
    expect(visibleIds(ROWS, { title: '^Refactor', titleMode: 'regex' }, NOW)).toEqual(['x1'])
  })

  // 46 P1-15
  it.fails('the named filter: active hides its matches; disabled or missing hides nothing', () => {
    const rows = [...ROWS, conv('n1', { name: 'Scratch notes', updated_at: ago(NOW, 6) })]
    const ids = rows.map((c) => c.uuid)
    expect(visibleIds(rows, { filtersState: HIDE_NOTES }, NOW)).toEqual(ALL)
    const disabled = { ...HIDE_NOTES, nodes: { f1: { ...HIDE_NOTES.nodes.f1, enabled: false } } }
    expect(visibleIds(rows, { filtersState: disabled }, NOW)).toEqual(ids)
    expect(visibleIds(rows, { filtersState: { ...HIDE_NOTES, activeId: 'gone' } }, NOW)).toEqual(ids)
  })

  // 46 P1-15
  it.fails('every filter at once is their intersection', () => {
    expect(
      visibleIds(ROWS, { source: 'CLAUDE_CODE', recentHours: 24, project: 'alpha', search: 'work' }, NOW),
    ).toEqual(['a2'])
  })

  // 46 P1-15
  it.fails('the search pin removes no row (it only dims rows in the list)', () => {
    const pin = { kind: 'conversation', uuid: 'a1', name: '' }
    expect(visibleIdsRaw(ROWS, { ...NO_FILTERS, pin, pinScope: pin }, NOW)).toEqual(ALL)
    const projectPin = { kind: 'project', path: '/home/u/src/beta', name: 'beta' }
    expect(visibleIdsRaw(ROWS, { ...NO_FILTERS, pin: projectPin, pinScope: projectPin }, NOW)).toEqual(ALL)
  })

  // 46 P1-15
  it.fails('the open conversation gets no exception: filtered out means out', () => {
    const open = { selectedUuid: 'b1', openUuid: 'b1', center: 'b1' }
    expect(visibleIdsRaw(ROWS, { ...NO_FILTERS, project: 'alpha', ...open }, NOW)).toEqual(['a1', 'a2'])
  })

  // 46 P1-15
  it.fails('does not change its input', () => {
    const copy = structuredClone(ROWS)
    visibleIds(ROWS, { project: 'alpha', recentHours: 1 }, NOW)
    expect(ROWS).toEqual(copy)
  })
})

describe('orderedConversations (46 P1-15)', () => {
  // Server order for updated_at desc, and three folders named "alpha" or not.
  const a3 = conv('a3', { updated_at: ago(NOW, 40), project_name: 'alpha', project_path: '/home/u/src/alpha' })
  const a2 = { ...ROWS[1], project_name: 'alpha' }
  const DESC = [ROWS[0], a2, ROWS[3], ROWS[5], a3] // a1, a2, x1, b1, a3
  const ASC = [...DESC].reverse() // a3, b1, x1, a2, a1
  const base: OrderOptions = {
    sortField: 'updated_at',
    sortOrder: 'desc',
    grouped: false,
    projectKey: 'path',
    inventory: DESC,
    homeDir: '/home/u',
  }

  // 46 P1-15: orderedConversations does not exist yet.
  it.fails('flat: starred rows first, each part in the input order', () => {
    const rows = DESC.map((c) => (c.uuid === 'x1' || c.uuid === 'a3' ? { ...c, is_starred: true } : c))
    expect(orderedIds(rows, base)).toEqual(['x1', 'a3', 'a1', 'a2', 'b1'])
  })

  // 46 P1-15
  it.fails('grouped by path: two folders named "alpha" under different paths stay apart', () => {
    expect(orderedIds(DESC, { ...base, grouped: true })).toEqual(['a1', 'a3', 'a2', 'x1', 'b1'])
  })

  // 46 P1-15
  it.fails('grouped by name: the two "alpha" folders are one', () => {
    expect(orderedIds(DESC, { ...base, grouped: true, projectKey: 'name' })).toEqual(['a1', 'a2', 'a3', 'x1', 'b1'])
  })

  // 46 P1-15
  it.fails('grouped, ascending: a folder sorts by its oldest row', () => {
    expect(orderedIds(ASC, { ...base, grouped: true, sortOrder: 'asc' })).toEqual(['a3', 'a1', 'b1', 'x1', 'a2'])
  })

  // 46 P1-15
  it.fails('grouped: starred rows come first inside their folder', () => {
    const rows = DESC.map((c) => (c.uuid === 'a3' ? { ...c, is_starred: true } : c))
    expect(orderedIds(rows, { ...base, grouped: true })).toEqual(['a3', 'a1', 'a2', 'x1', 'b1'])
  })

  // 46 P1-15
  it.fails('keeps every visible row: no collapse, no paging', () => {
    expect([...orderedIds(DESC, { ...base, grouped: true })].sort()).toEqual(['a1', 'a2', 'a3', 'b1', 'x1'])
  })
})
