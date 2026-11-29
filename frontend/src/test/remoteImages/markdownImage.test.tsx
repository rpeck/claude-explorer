/**
 * D1 remote images: Markdown images in message text (the ReactMarkdown
 * `img` renderer). Contract: _orchestration/D1-REMOTE-IMAGES.md.
 *
 * Covered: a user message and an assistant message (text content blocks),
 * a message with only `text` (no content blocks), and tool output and
 * command output. Today tool output and command output show plain text,
 * so they load no image; those tests pass today and guard the rule.
 *
 * Expected failures (`it.fails`, "D1 remote images") fail today because the
 * remote <img> is in the DOM and no placeholder exists.
 */
import { afterEach, describe, expect, it } from 'vitest'
import { fireEvent, screen } from '@testing-library/react'
import {
  FROM_NONE,
  FROM_OTHER,
  FROM_SAME,
  REMOTE_HOST,
  REMOTE_HTTPS,
  bubble,
  expectLoads,
  expectNothingLoads,
  expectPlaceholder,
  imgsWith,
  message,
  renderSession,
  serveSession,
  settled,
  textBlock,
  watchImageLoads,
  type Origin,
} from './remoteImagesHarness'
import type { Message } from '@/lib/types'

const MD = `Here is the chart: ![quarterly chart](${REMOTE_HTTPS}) and more text.`

let watcher: ReturnType<typeof watchImageLoads> | null = null
afterEach(() => {
  watcher?.stop()
  watcher = null
})

function msgs(): Record<string, Message> {
  return {
    user: message('md-user', 'human', [textBlock(`D1 marker md-user. ${MD}`)]),
    assistant: message('md-asst', 'assistant', [textBlock(`D1 marker md-asst. ${MD}`)]),
    // No content blocks: MessageBubble renders `text` with MarkdownRenderer.
    textOnly: message('md-text', 'assistant', [], { text: `D1 marker md-text. ${MD}` }),
  }
}

const SITES: [string, keyof ReturnType<typeof msgs>, string][] = [
  ['a user message', 'user', 'md-user'],
  ['an assistant message', 'assistant', 'md-asst'],
  ['a message with only text', 'textOnly', 'md-text'],
]

function serveMd(origin: Origin, setting: boolean | undefined, key: keyof ReturnType<typeof msgs>) {
  serveSession({ origin, setting, messages: [msgs()[key]] })
}

describe('a Markdown image in a session from another machine', () => {
  for (const [name, key, uuid] of SITES) {
    // D1 remote images
    it.fails(`in ${name}, with the setting at its default (off), never loads and shows a placeholder`, async () => {
      serveMd(FROM_OTHER, undefined, key)
      watcher = watchImageLoads(REMOTE_HOST)
      renderSession()
      const b = await bubble(uuid)
      await settled(b, 'placeholder', REMOTE_HTTPS)

      expectNothingLoads(document.body, REMOTE_HOST)
      expect(watcher.seen(), 'an <img> held the remote URL at some time').toEqual([])
      expectPlaceholder(b, REMOTE_HOST, REMOTE_HTTPS)
      // The text around the image still shows.
      expect(b).toHaveTextContent('and more text.')
    })

    // D1 remote images
    it.fails(`in ${name}, with the setting on, loads with referrerpolicy="no-referrer"`, async () => {
      serveMd(FROM_OTHER, true, key)
      renderSession()
      const b = await bubble(uuid)
      await settled(b, 'img', REMOTE_HTTPS)

      expect(expectLoads(b, REMOTE_HTTPS)).toHaveAttribute('referrerpolicy', 'no-referrer')
    })
  }
})

describe('a Markdown image in a session from this machine', () => {
  const origins: [string, Origin][] = [
    ['the same machine_id', FROM_SAME],
    ['no machine_id', FROM_NONE],
  ]
  for (const [oname, origin] of origins) {
    for (const setting of [false, true]) {
      for (const [name, key, uuid] of SITES) {
        it(`loads in ${name}, with ${oname}, setting ${setting ? 'on' : 'off'}`, async () => {
          serveMd(origin, setting, key)
          renderSession()
          const b = await bubble(uuid)
          await settled(b, 'img', REMOTE_HTTPS)

          expectLoads(b, REMOTE_HTTPS)
        })
      }
    }
  }
})

describe('tool output and command output in a session from another machine, setting off', () => {
  it('a Markdown image in tool output loads nothing', async () => {
    serveSession({
      origin: FROM_OTHER,
      setting: false,
      messages: [
        message('md-tool', 'assistant', [
          textBlock('D1 marker md-tool'),
          { type: 'tool_use', id: 'toolu_d1_md_0001', name: 'Read', input: { file_path: '/tmp/d1/README.md' } },
          { type: 'tool_result', tool_use_id: 'toolu_d1_md_0001', content: [{ type: 'text', text: MD }] },
        ]),
      ],
    })
    watcher = watchImageLoads(REMOTE_HOST)
    renderSession()
    const b = await bubble('md-tool')
    fireEvent.click(await screen.findByTestId('header-show-tools-checkbox'))
    // The settle signal: the tool output is on screen (expanded or not).
    await screen.findByText(/Read/)

    expectNothingLoads(document.body, REMOTE_HOST)
    expect(watcher.seen()).toEqual([])
    expect(imgsWith(b, REMOTE_HTTPS)).toHaveLength(0)
  })

  it('a Markdown image in command output loads nothing', async () => {
    serveSession({
      origin: FROM_OTHER,
      setting: false,
      messages: [
        message('md-cmd', 'human', [textBlock('D1 marker md-cmd')], {
          command_output: MD,
          command_output_is_error: false,
        } as Partial<Message>),
      ],
    })
    watcher = watchImageLoads(REMOTE_HOST)
    renderSession()
    const b = await bubble('md-cmd')
    await screen.findByText(/and more text\./)

    expectNothingLoads(document.body, REMOTE_HOST)
    expect(watcher.seen()).toEqual([])
    expect(imgsWith(b, REMOTE_HTTPS)).toHaveLength(0)
  })
})
