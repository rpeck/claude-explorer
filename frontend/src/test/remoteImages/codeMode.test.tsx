/**
 * D1 remote images: Code Mode run media (`CodeRunBlock.tsx`) and the run
 * overlay (Expand, then the Returned tab). Contract:
 * _orchestration/D1-REMOTE-IMAGES.md.
 *
 * A run's `media` can hold an image with a `url` source. In a session from
 * another machine, with the setting off, neither the bubble nor the overlay
 * may load it.
 *
 * Expected failures (`it.fails`, "D1 remote images") fail today because the
 * remote <img> is in the DOM and no placeholder exists.
 */
import { afterEach, describe, expect, it } from 'vitest'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { codeRunBlock } from '../fixtures/codeMode'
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
  message,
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

function serveRun(origin: Origin, setting: boolean | undefined) {
  serveSession({
    origin,
    setting,
    messages: [
      message('cm-u', 'human', [textBlock('D1 marker cm-u: draw the chart')]),
      message('cm-run', 'assistant', [codeRunBlock({ media: [urlImageBlock(REMOTE_HTTPS)] })]),
    ],
  })
}

/** Open the page, turn on Show Code Mode, and return the run's media box. */
async function openRun(): Promise<HTMLElement> {
  renderSession()
  await bubble('cm-u')
  fireEvent.click(await screen.findByTestId('header-show-code-mode-checkbox'))
  const b = await bubble('cm-run')
  return within(b).findByTestId('code-run-media')
}

/** Expand the run and show the Returned tab of the overlay. */
async function openOverlay(): Promise<HTMLElement> {
  const b = await bubble('cm-run')
  await userEvent.click(within(b).getByRole('button', { name: 'Expand' }))
  const dialog = await screen.findByRole('dialog')
  await userEvent.click(within(dialog).getByRole('tab', { name: 'Returned' }))
  return within(dialog).findByTestId('code-run-media')
}

describe('Code Mode media in a session from another machine', () => {
  // D1 remote images
  it.fails('with the setting at its default (off), the bubble never loads the image and shows a placeholder', async () => {
    serveRun(FROM_OTHER, undefined)
    watcher = watchImageLoads(REMOTE_HOST)
    const media = await openRun()
    await settled(media, 'placeholder', REMOTE_HTTPS)

    expectNothingLoads(document.body, REMOTE_HOST)
    expect(watcher.seen()).toEqual([])
    expectPlaceholder(media, REMOTE_HOST, REMOTE_HTTPS)
  })

  // D1 remote images
  it.fails('with the setting off, the run overlay never loads the image and shows a placeholder', async () => {
    serveRun(FROM_OTHER, false)
    watcher = watchImageLoads(REMOTE_HOST)
    await openRun()
    const media = await openOverlay()
    await settled(media, 'placeholder', REMOTE_HTTPS)

    expectNothingLoads(document.body, REMOTE_HOST)
    expect(watcher.seen()).toEqual([])
    expectPlaceholder(media, REMOTE_HOST, REMOTE_HTTPS)
  })

  // D1 remote images
  it.fails('with the setting on, the bubble and the overlay load it with referrerpolicy="no-referrer"', async () => {
    serveRun(FROM_OTHER, true)
    const media = await openRun()
    await settled(media, 'img', REMOTE_HTTPS)
    expect(expectLoads(media, REMOTE_HTTPS)).toHaveAttribute('referrerpolicy', 'no-referrer')

    const overlay = await openOverlay()
    await waitFor(() => expect(expectLoads(overlay, REMOTE_HTTPS)).toHaveAttribute('referrerpolicy', 'no-referrer'))
  })
})

describe('Code Mode media in a session from this machine', () => {
  const origins: [string, Origin][] = [
    ['the same machine_id', FROM_SAME],
    ['no machine_id', FROM_NONE],
  ]
  for (const [name, origin] of origins) {
    for (const setting of [false, true]) {
      it(`the bubble and the overlay load the image with ${name}, setting ${setting ? 'on' : 'off'}`, async () => {
        serveRun(origin, setting)
        const media = await openRun()
        await settled(media, 'img', REMOTE_HTTPS)
        expectLoads(media, REMOTE_HTTPS)

        const overlay = await openOverlay()
        await settled(overlay, 'img', REMOTE_HTTPS)
        expectLoads(overlay, REMOTE_HTTPS)
      })
    }
  }
})
