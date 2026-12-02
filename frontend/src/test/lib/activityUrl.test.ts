/** Issue #46 P1-14: the /activity grammar (activity-url.md §1, §3, §5). */
import { describe, expect, it } from 'vitest'
import { asActivityTab, buildActivityHref, parseActivityUrl } from '../../lib/activityUrl'

const C = '11111111-1111-4111-8111-111111111111'
const A = 'a47f122549f03fce6'
const at = (pathname: string, search = '') => ({ pathname, search })

describe('parseActivityUrl', () => {
  it.each([
    [`center=${C}`, { tab: 'messages', center: C, scope: null, focus: null }],
    [`tab=subagents&center=${C}&focus=${A}`, { tab: 'subagents', center: C, scope: null, focus: A }],
    [`tab=subagents&center=${C}&scope=list&focus=${A}`, { tab: 'subagents', center: C, scope: 'list', focus: null }],
    [`tab=code_mode&center=${C}&focus=${A}`, { tab: 'code_mode', center: C, scope: null, focus: null }],
    [`tab=nonsense&center=${C}`, { tab: 'messages', center: C, scope: null, focus: null }],
    ['tab=subagents&focus=a%0A', { tab: 'subagents', center: null, scope: null, focus: null }],
  ])('%s', (search, expected) => {
    expect(parseActivityUrl(search)).toEqual(expected)
  })

  it('a stored tab must be a known one', () => {
    expect(asActivityTab('subagents')).toBe('subagents')
    expect(asActivityTab('panel')).toBeNull()
    expect(asActivityTab(3)).toBeNull()
  })
})

describe('buildActivityHref', () => {
  it('keeps the list parameters, the pin too', () => {
    expect(buildActivityHref({ center: C }, at('/conversations/x', '?title=parse*&filterMode=glob&pin=conv%3Ay&m=z'))).toBe(
      `/activity?center=${C}&title=parse*&filterMode=glob&pin=conv%3Ay`,
    )
  })

  it('drops scope and focus off the Subagents tab (M4)', () => {
    expect(buildActivityHref({ tab: 'messages', center: C, focus: A, scope: 'list' }, at('/activity'))).toBe(
      `/activity?tab=messages&center=${C}`,
    )
    expect(buildActivityHref({ tab: 'subagents', center: C, focus: A }, at('/activity'))).toBe(
      `/activity?tab=subagents&center=${C}&focus=${A}`,
    )
  })

  it('adds project=<slug> only when the slug supplied the filter', () => {
    expect(buildActivityHref({}, at('/projects/parser'))).toBe('/activity?project=parser')
    expect(buildActivityHref({}, at('/projects/parser', '?path=%2Fw%2Fa'))).toBe('/activity?path=%2Fw%2Fa')
    expect(buildActivityHref({}, at('/conversations'))).toBe('/activity')
  })
})
