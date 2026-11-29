/**
 * D1 remote images: agent and subagent transcripts that open in the viewer
 * (`/conversations/:uuid/agents/:agentId`) take the machine of their parent
 * session. Contract: _orchestration/D1-REMOTE-IMAGES.md, "Every place".
 *
 * The served transcript carries no `machine_id` of its own; the parent
 * session (its detail and its list row) does. So a transcript of a session
 * from another machine is from another machine too.
 *
 * Expected failures (`it.fails`, "D1 remote images") fail today because the
 * remote <img> is in the DOM and no placeholder exists.
 */
import { afterEach, describe, expect, it } from 'vitest'
import {
  FROM_NONE,
  FROM_OTHER,
  FROM_SAME,
  REMOTE_HOST,
  REMOTE_HTTPS,
  SESSION,
  bubble,
  expectNothingLoads,
  expectPlaceholder,
  message,
  renderSession,
  serveSession,
  settled,
  textBlock,
  urlImageBlock,
  watchImageLoads,
  type Origin,
} from './remoteImagesHarness'

const AGENT = 'a0d1e2f3a4b5c6d7e'
const AGENT_PATH = `/conversations/${SESSION}/agents/${AGENT}`

let watcher: ReturnType<typeof watchImageLoads> | null = null
afterEach(() => {
  watcher?.stop()
  watcher = null
})

function serveAgent(origin: Origin, setting: boolean | undefined) {
  serveSession({
    origin,
    setting,
    messages: [message('ag-parent', 'human', [textBlock('D1 marker ag-parent')])],
    agentId: AGENT,
    agentMessages: [
      message('ag-1', 'assistant', [
        textBlock(`D1 marker ag-1: ![agent chart](${REMOTE_HTTPS})`),
        urlImageBlock(REMOTE_HTTPS),
      ]),
    ],
  })
}

describe('an agent transcript of a session from another machine', () => {
  // D1 remote images
  it.fails('with the setting at its default (off), loads no remote image and shows placeholders', async () => {
    serveAgent(FROM_OTHER, undefined)
    watcher = watchImageLoads(REMOTE_HOST)
    renderSession(AGENT_PATH)
    const b = await bubble('ag-1')
    await settled(b, 'placeholder', REMOTE_HTTPS)

    expectNothingLoads(document.body, REMOTE_HOST)
    expect(watcher.seen()).toEqual([])
    expectPlaceholder(b, REMOTE_HOST, REMOTE_HTTPS)
  })

  // D1 remote images
  it.fails('with the setting on, loads the images with referrerpolicy="no-referrer"', async () => {
    serveAgent(FROM_OTHER, true)
    renderSession(AGENT_PATH)
    const b = await bubble('ag-1')
    await settled(b, 'img', REMOTE_HTTPS)

    const imgs = Array.from(b.querySelectorAll('img')).filter((i) => i.getAttribute('src') === REMOTE_HTTPS)
    expect(imgs).toHaveLength(2)
    for (const img of imgs) expect(img).toHaveAttribute('referrerpolicy', 'no-referrer')
  })
})

describe('an agent transcript of a session from this machine', () => {
  const origins: [string, Origin][] = [
    ['the same machine_id', FROM_SAME],
    ['no machine_id', FROM_NONE],
  ]
  for (const [name, origin] of origins) {
    it(`loads the images with ${name}, setting off`, async () => {
      serveAgent(origin, false)
      renderSession(AGENT_PATH)
      const b = await bubble('ag-1')
      await settled(b, 'img', REMOTE_HTTPS)

      const imgs = Array.from(b.querySelectorAll('img')).filter((i) => i.getAttribute('src') === REMOTE_HTTPS)
      expect(imgs).toHaveLength(2)
      expect(b.querySelectorAll('[data-testid="remote-image-blocked"]')).toHaveLength(0)
    })
  }
})
