/**
 * D1 remote images: image blocks (`imageCollection.ts`, `InlineImageBlock`).
 * Contract: _orchestration/D1-REMOTE-IMAGES.md, "The rule" and "Tests".
 *
 * An image block with a `url` source points at a remote server. In a
 * session from another machine, with the setting off, no <img> may ever
 * hold that URL; a placeholder "Remote image not loaded (<host>)" shows
 * instead, with an "Open in a new tab" link. With the setting on, the
 * image loads with referrerpolicy="no-referrer". A session from this
 * machine (the same machine_id, or none) always loads it.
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
  REMOTE_HTTP,
  REMOTE_HTTPS,
  bubble,
  expectLoads,
  expectNothingLoads,
  expectPlaceholder,
  message,
  placeholders,
  renderSession,
  serveSession,
  settled,
  textBlock,
  urlImageBlock,
  watchImageLoads,
  type Origin,
} from './remoteImagesHarness'

let watcher: ReturnType<typeof watchImageLoads> | null = null
afterEach(() => {
  watcher?.stop()
  watcher = null
})

function serveImage(origin: Origin, setting: boolean | undefined, url = REMOTE_HTTPS) {
  serveSession({
    origin,
    setting,
    messages: [message('ib-1', 'human', [textBlock('D1 marker ib-1: see the chart'), urlImageBlock(url)])],
  })
}

describe('an image block in a session from another machine', () => {
  // D1 remote images
  it.fails('with the setting at its default (off), never loads the image and shows a placeholder', async () => {
    serveImage(FROM_OTHER, undefined)
    watcher = watchImageLoads(REMOTE_HOST)
    renderSession()
    const b = await bubble('ib-1')
    await settled(b, 'placeholder', REMOTE_HTTPS)

    expectNothingLoads(document.body, REMOTE_HOST)
    expect(watcher.seen(), 'an <img> held the remote URL at some time').toEqual([])
    expectPlaceholder(b, REMOTE_HOST, REMOTE_HTTPS)
  })

  // D1 remote images
  it.fails('with the setting off, blocks an http image too', async () => {
    serveImage(FROM_OTHER, false, REMOTE_HTTP)
    watcher = watchImageLoads(REMOTE_HOST)
    renderSession()
    const b = await bubble('ib-1')
    await settled(b, 'placeholder', REMOTE_HTTP)

    expect(watcher.seen()).toEqual([])
    expectPlaceholder(b, REMOTE_HOST, REMOTE_HTTP)
  })

  // D1 remote images
  it.fails('names only the hostname: no port, user, path, or query', async () => {
    const url = 'https://user:secret@cdn.beacon.example:8443/a/b.png?who=d1'
    serveImage(FROM_OTHER, false, url)
    watcher = watchImageLoads('cdn.beacon.example')
    renderSession()
    const b = await bubble('ib-1')
    await settled(b, 'placeholder', url)

    expect(watcher.seen()).toEqual([])
    const ph = expectPlaceholder(b, 'cdn.beacon.example', url)
    const text = ph.textContent ?? ''
    expect(text).not.toContain('8443')
    expect(text).not.toContain('secret')
    expect(text).not.toContain('/a/b.png')
    expect(text).not.toContain('who=d1')
  })

  // D1 remote images
  it.fails('shows one placeholder per remote image', async () => {
    serveSession({
      origin: FROM_OTHER,
      setting: false,
      messages: [
        message('ib-1', 'human', [
          textBlock('D1 marker ib-1: two images'),
          urlImageBlock('https://one.beacon.example/1.png'),
          urlImageBlock('https://two.beacon.example/2.png'),
        ]),
      ],
    })
    watcher = watchImageLoads('beacon.example')
    renderSession()
    const b = await bubble('ib-1')
    await settled(b, 'placeholder', '')

    expect(watcher.seen()).toEqual([])
    expect(placeholders(b)).toHaveLength(2)
    expectPlaceholder(b, 'one.beacon.example', 'https://one.beacon.example/1.png')
    expectPlaceholder(b, 'two.beacon.example', 'https://two.beacon.example/2.png')
  })

  // D1 remote images
  it.fails('with the setting on, loads the image with referrerpolicy="no-referrer"', async () => {
    serveImage(FROM_OTHER, true)
    renderSession()
    const b = await bubble('ib-1')
    await settled(b, 'img', REMOTE_HTTPS)

    const img = expectLoads(b, REMOTE_HTTPS)
    expect(img).toHaveAttribute('referrerpolicy', 'no-referrer')
  })
})

describe('an image block in a session from this machine', () => {
  const cases: [string, Origin][] = [
    ['the same machine_id', FROM_SAME],
    ['no machine_id', FROM_NONE],
  ]
  for (const [name, origin] of cases) {
    for (const setting of [false, true]) {
      it(`loads the image with ${name}, setting ${setting ? 'on' : 'off'}`, async () => {
        serveImage(origin, setting)
        renderSession()
        const b = await bubble('ib-1')
        await settled(b, 'img', REMOTE_HTTPS)

        expectLoads(b, REMOTE_HTTPS)
      })
    }
  }
})
