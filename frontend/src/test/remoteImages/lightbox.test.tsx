/**
 * D1 remote images: the image lightbox (`ConversationLightboxContext`, one
 * <ImageLightbox> per conversation). Contract:
 * _orchestration/D1-REMOTE-IMAGES.md.
 *
 * The lightbox walks every image of the conversation with the arrow
 * buttons. A message holds a local (base64) image and then a remote one;
 * the test opens the local one and steps to the remote one. In a session
 * from another machine, with the setting off, the lightbox must not load
 * the remote URL, and shows the placeholder.
 *
 * Expected failures (`it.fails`, "D1 remote images") fail today because the
 * lightbox renders an <img> with the remote URL and no placeholder.
 */
import { afterEach, describe, expect, it } from 'vitest'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {
  FROM_NONE,
  FROM_OTHER,
  FROM_SAME,
  REMOTE_HOST,
  REMOTE_HTTPS,
  bubble,
  dataImageBlock,
  expectLoads,
  expectNothingLoads,
  expectPlaceholder,
  imgsWith,
  message,
  placeholders,
  renderSession,
  serveSession,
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

function serveTwo(origin: Origin, setting: boolean | undefined) {
  serveSession({
    origin,
    setting,
    messages: [
      message('lb-1', 'human', [textBlock('D1 marker lb-1: two images'), dataImageBlock(), urlImageBlock(REMOTE_HTTPS)]),
    ],
  })
}

/**
 * Open the lightbox on the local image, then step to the remote one.
 * `mayDrop`: a blocked image may also be left out of the lightbox (then
 * there is no Next button); the contract only requires that the lightbox
 * never loads it. Returns null in that case.
 */
async function stepToRemote(mayDrop = false): Promise<HTMLElement | null> {
  renderSession()
  const b = await bubble('lb-1')
  let local: HTMLElement | null = null
  await waitFor(() => {
    const img = Array.from(b.querySelectorAll('img')).find((i) => (i.getAttribute('src') ?? '').startsWith('data:'))
    expect(img, 'the local image tile').toBeDefined()
    local = img!.closest('button')
    expect(local, 'the local image tile is a button').not.toBeNull()
  })
  await userEvent.click(local!)
  const box = await screen.findByTestId('image-lightbox')
  // The settle signal of the first step: the lightbox shows the local image.
  await waitFor(() => expect(imgsWith(box, 'data:image/png').length).toBe(1))
  if (mayDrop && within(box).queryByRole('button', { name: 'Next image' }) === null) return null
  await userEvent.click(within(box).getByRole('button', { name: 'Next image' }))
  // The settle signal of the second step: the counter moved to 2 / 2.
  await within(box).findByText('2 / 2')
  return box
}

describe('the lightbox in a session from another machine', () => {
  // D1 remote images
  it.fails('with the setting at its default (off), never loads the remote image and shows a placeholder', async () => {
    serveTwo(FROM_OTHER, undefined)
    watcher = watchImageLoads(REMOTE_HOST)
    const box = await stepToRemote(true)
    if (box !== null) {
      await waitFor(() => expect(placeholders(box).length, 'a placeholder in the lightbox').toBeGreaterThan(0))
      expectPlaceholder(box, REMOTE_HOST, REMOTE_HTTPS)
    }

    expectNothingLoads(document.body, REMOTE_HOST)
    expect(watcher.seen(), 'an <img> held the remote URL at some time').toEqual([])
  })

  // D1 remote images
  it.fails('with the setting on, loads the remote image with referrerpolicy="no-referrer"', async () => {
    serveTwo(FROM_OTHER, true)
    const box = (await stepToRemote())!

    await waitFor(() => expect(imgsWith(box, REMOTE_HTTPS)).toHaveLength(1))
    expect(expectLoads(box, REMOTE_HTTPS)).toHaveAttribute('referrerpolicy', 'no-referrer')
  })
})

describe('the lightbox in a session from this machine', () => {
  const origins: [string, Origin][] = [
    ['the same machine_id', FROM_SAME],
    ['no machine_id', FROM_NONE],
  ]
  for (const [name, origin] of origins) {
    for (const setting of [false, true]) {
      it(`loads the remote image with ${name}, setting ${setting ? 'on' : 'off'}`, async () => {
        serveTwo(origin, setting)
        const box = (await stepToRemote())!

        await waitFor(() => expect(imgsWith(box, REMOTE_HTTPS)).toHaveLength(1))
        expectLoads(box, REMOTE_HTTPS)
      })
    }
  }
})
