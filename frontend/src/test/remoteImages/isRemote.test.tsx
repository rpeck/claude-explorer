/**
 * D1 remote images: which URLs are remote. Contract:
 * _orchestration/D1-REMOTE-IMAGES.md, "Terms" and "Tests".
 *
 * A remote image has the scheme http or https and a host that is not this
 * server's own origin. `data:` URLs, relative URLs, and this server's own
 * routes (`/api/cc-image?...`, `/api/files/...`) are not remote.
 *
 * The contract names no function for the check, so these tests use it
 * through the page: in a session from another machine, with the setting
 * off, a remote URL gets the placeholder, and every other URL loads.
 *
 * Expected failures (`it.fails`, "D1 remote images") fail today because the
 * remote <img> is in the DOM and no placeholder exists.
 */
import { describe, expect, it } from 'vitest'
import {
  FROM_OTHER,
  TINY_PNG_B64,
  bubble,
  dataImageBlock,
  expectLoads,
  expectPlaceholder,
  imgsWith,
  message,
  renderSession,
  serveSession,
  settled,
  textBlock,
  urlImageBlock,
} from './remoteImagesHarness'
import type { ContentBlock } from '@/lib/types'

function serveOne(content: ContentBlock[]) {
  serveSession({
    origin: FROM_OTHER,
    setting: false,
    messages: [message('rm-1', 'assistant', [textBlock('D1 marker rm-1'), ...content])],
  })
}

describe('a remote URL, in a session from another machine with the setting off', () => {
  const remote: [string, string, string, ContentBlock[]][] = [
    ['an https image block', 'x.example', 'https://x.example/a.png', [urlImageBlock('https://x.example/a.png')]],
    ['an http image block', 'x.example', 'http://x.example/a.png', [urlImageBlock('http://x.example/a.png')]],
    ['an https Markdown image', 'x.example', 'https://x.example/a.png', [textBlock('![a](https://x.example/a.png)')]],
    ['an http Markdown image', 'x.example', 'http://x.example/a.png', [textBlock('![a](http://x.example/a.png)')]],
  ]
  for (const [name, host, url, content] of remote) {
    // D1 remote images
    it.fails(`is remote: ${name}`, async () => {
      serveOne(content)
      renderSession()
      const b = await bubble('rm-1')
      await settled(b, 'placeholder', url)

      expect(imgsWith(b, url)).toHaveLength(0)
      expectPlaceholder(b, host, url)
    })
  }

  // D1 remote images. A protocol-relative URL resolves to http(s) on
  // another host, so it is the same beacon (the contract's "scheme http or
  // https" holds after the browser resolves it).
  it.fails('is remote: a protocol-relative Markdown image (//host/path)', async () => {
    serveOne([textBlock('![a](//x.example/a.png)')])
    renderSession()
    const b = await bubble('rm-1')
    await settled(b, 'placeholder', '//x.example/a.png')

    expect(imgsWith(b, 'x.example')).toHaveLength(0)
  })
})

describe('a URL that is not remote, in a session from another machine with the setting off', () => {
  const origin = window.location.origin
  const local: [string, string, ContentBlock[]][] = [
    ['an inline base64 image block', `data:image/png;base64,${TINY_PNG_B64}`, [dataImageBlock()]],
    ['a data: URL image block', `data:image/png;base64,${TINY_PNG_B64}`, [urlImageBlock(`data:image/png;base64,${TINY_PNG_B64}`)]],
    ['an /api/cc-image image block', '/api/cc-image?path=%2Ftmp%2Fd1%2F1.png', [urlImageBlock('/api/cc-image?path=%2Ftmp%2Fd1%2F1.png')]],
    ['an [Image: source: <path>] marker (/api/cc-image)', '/api/cc-image?path=', [textBlock('[Image: source: /tmp/d1/image-cache/1.png]')]],
    ['a relative Markdown image', 'images/local.png', [textBlock('![local](images/local.png)')]],
    ['a Markdown image on /api/files', '/api/files/d1-file/preview', [textBlock('![file](/api/files/d1-file/preview)')]],
    ['a Markdown image on the page\'s own origin', `${origin}/api/files/d1-file/preview`, [textBlock(`![own](${origin}/api/files/d1-file/preview)`)]],
    ['an image block on the page\'s own origin', `${origin}/api/cc-image?path=%2Ftmp%2Fd1%2F2.png`, [urlImageBlock(`${origin}/api/cc-image?path=%2Ftmp%2Fd1%2F2.png`)]],
  ]
  for (const [name, url, content] of local) {
    it(`is not remote, and loads: ${name}`, async () => {
      serveOne(content)
      renderSession()
      const b = await bubble('rm-1')
      await settled(b, 'img', url)

      expectLoads(b, url)
    })
  }
})
