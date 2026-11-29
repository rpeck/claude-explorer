/**
 * D1 remote images: a `javascript:` URL as an image source is never a link
 * and never an <img> source, in any session, whatever the setting.
 * Contract: _orchestration/D1-REMOTE-IMAGES.md, "The rule" (the link must be
 * http or https) and "Tests".
 *
 * Sites: an image block with a `url` source, a Markdown image, and Code
 * Mode media.
 *
 * Expected failures (`it.fails`, "D1 remote images") fail today because
 * `InlineImageBlock` and the Code Mode media put the `javascript:` URL into
 * an <img> src (React only rewrites it to another `javascript:` URL).
 */
import { describe, expect, it } from 'vitest'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { codeRunBlock } from '../fixtures/codeMode'
import {
  FROM_NONE,
  FROM_OTHER,
  FROM_SAME,
  bubble,
  machinesWereAsked,
  message,
  renderSession,
  serveSession,
  textBlock,
  urlImageBlock,
  type Origin,
} from './remoteImagesHarness'
import type { ContentBlock } from '@/lib/types'

const JS = 'javascript:alert(document.domain)'

function isJs(v: string | null): boolean {
  // Browsers strip whitespace and control characters and ignore case.
  // eslint-disable-next-line no-control-regex
  return (v ?? '').replace(/[\u0000- ]/g, '').toLowerCase().startsWith('javascript:')
}

function expectNoJs(root: ParentNode) {
  const imgs = Array.from(root.querySelectorAll('img, source')).filter(
    (el) => isJs(el.getAttribute('src')) || (el.getAttribute('srcset') ?? '').toLowerCase().includes('javascript:'),
  )
  expect(imgs.map((el) => el.outerHTML), 'an <img> with a javascript: source').toEqual([])
  const links = Array.from(root.querySelectorAll('a')).filter((a) => isJs(a.getAttribute('href')))
  expect(links.map((a) => a.outerHTML), 'a link to a javascript: URL').toEqual([])
}

type Case = { name: string; origin: Origin; setting: boolean }
const CASES: Case[] = [
  { name: 'a session from another machine, setting off', origin: FROM_OTHER, setting: false },
  { name: 'a session from another machine, setting on', origin: FROM_OTHER, setting: true },
  { name: 'a session from this machine', origin: FROM_SAME, setting: false },
  { name: 'a session with no machine_id', origin: FROM_NONE, setting: true },
]

async function renderAndSettle(uuid: string) {
  renderSession()
  const b = await bubble(uuid)
  // The page has the machines and the setting: the decision is made.
  await waitFor(() => expect(machinesWereAsked(), 'GET /api/machines was asked').toBe(true))
  await new Promise((r) => setTimeout(r, 0))
  return b
}

describe('a javascript: URL as an image source', () => {
  for (const c of CASES) {
    // D1 remote images
    it.fails(`in an image block is no <img> source and no link: ${c.name}`, async () => {
      serveSession({
        origin: c.origin,
        setting: c.setting,
        messages: [message('js-1', 'human', [textBlock('D1 marker js-1'), urlImageBlock(JS)])],
      })
      await renderAndSettle('js-1')
      expectNoJs(document.body)
    })

    it(`in a Markdown image is no <img> source and no link: ${c.name}`, async () => {
      serveSession({
        origin: c.origin,
        setting: c.setting,
        messages: [message('js-2', 'assistant', [textBlock(`D1 marker js-2 ![x](${JS}) [y](${JS})`)])],
      })
      await renderAndSettle('js-2')
      expectNoJs(document.body)
    })

    // D1 remote images
    it.fails(`in Code Mode media is no <img> source and no link: ${c.name}`, async () => {
      serveSession({
        origin: c.origin,
        setting: c.setting,
        messages: [
          message('js-u', 'human', [textBlock('D1 marker js-u')]),
          message('js-run', 'assistant', [codeRunBlock({ media: [urlImageBlock(JS) as ContentBlock] })]),
        ],
      })
      renderSession()
      await bubble('js-u')
      fireEvent.click(await screen.findByTestId('header-show-code-mode-checkbox'))
      const b = await bubble('js-run')
      await within(b).findByTestId('code-run')
      await waitFor(() => expect(machinesWereAsked()).toBe(true))
      await new Promise((r) => setTimeout(r, 0))
      expectNoJs(document.body)
    })
  }
})
