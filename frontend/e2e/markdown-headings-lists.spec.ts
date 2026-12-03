import { test, expect, makeSummary, makeMessage, makeDetail, withNetRetry } from './fixtures'

/**
 * Markdown headings, lists, and quotes in a message have their own style.
 *
 * The project has no Tailwind typography plugin, and Tailwind's preflight
 * removes the browser's default heading sizes, list markers, and list
 * indents. `.prose` in index.css styled only code, so a heading showed as
 * plain text and a list showed as plain lines, in every message.
 *
 * The checks read computed styles, because jsdom (vitest) does not apply
 * index.css.
 */

const C = '00000000-0000-0000-0000-0000000md001'
const BODY = [
  'Intro paragraph XMDBODYX.',
  '',
  '## Plan heading',
  '',
  '- first bullet',
  '- second bullet',
  '',
  '1. first step',
  '2. second step',
  '',
  '> a quoted line',
].join('\n')

const summary = makeSummary({
  uuid: C,
  name: 'Markdown style fixture',
  source: 'CLAUDE_CODE',
  message_count: 2,
  human_message_count: 1,
  project_path: '/tmp/proj',
  project_name: 'proj',
})

const messages = [
  makeMessage({
    uuid: 'md-user',
    sender: 'human',
    text: 'Show me a plan.',
    content: [{ type: 'text', text: 'Show me a plan.' }],
    created_at: '2026-05-13T10:00:00Z',
    updated_at: '2026-05-13T10:00:00Z',
    parent_message_uuid: null,
  }),
  makeMessage({
    uuid: 'md-assistant',
    sender: 'assistant',
    text: BODY,
    content: [{ type: 'text', text: BODY }],
    created_at: '2026-05-13T10:00:05Z',
    updated_at: '2026-05-13T10:00:05Z',
    parent_message_uuid: 'md-user',
  }),
]

const detail = makeDetail(summary, messages, {
  current_leaf_message_uuid: 'md-assistant',
  file_path: '/tmp/proj/fake.jsonl',
})

test('headings, lists, and quotes in a message have their own style', async ({ page, mockBackend }) => {
  await mockBackend({ conversations: [summary], details: { [C]: detail } })
  await withNetRetry(page, () => page.goto(`/conversations/${C}`))
  await expect(page.getByTestId('message-stream')).toBeVisible()
  const bubble = page.locator('[data-message-uuid="md-assistant"]')
  await expect(bubble).toContainText('XMDBODYX')

  const style = (selector: string, prop: string) =>
    bubble.locator(selector).first().evaluate((el, p) => getComputedStyle(el).getPropertyValue(p), prop)
  const px = async (selector: string, prop: string) => parseFloat(await style(selector, prop))

  // A heading is larger and bolder than a paragraph.
  expect(await px('h2', 'font-size')).toBeGreaterThan(await px('p', 'font-size'))
  expect(Number(await style('h2', 'font-weight'))).toBeGreaterThanOrEqual(600)
  // Lists have markers and an indent.
  expect(await style('ul', 'list-style-type')).toBe('disc')
  expect(await style('ol', 'list-style-type')).toBe('decimal')
  expect(await px('ul', 'padding-left')).toBeGreaterThan(0)
  expect(await px('ol', 'padding-left')).toBeGreaterThan(0)
  // A quote has a left rule.
  expect(await px('blockquote', 'border-left-width')).toBeGreaterThan(0)
})
