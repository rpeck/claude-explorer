/**
 * D1: the coder's own checks of the remote-image rule helper
 * (components/message/remoteImages.ts, SessionImage.tsx) and of the render
 * sites that use it. UX.md → "Machines" → "Remote images".
 */
import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { render as renderWithProviders } from '../utils'
import type { Virtualizer } from '@tanstack/react-virtual'
import { ConversationMessageStream } from '@/components/conversation/ConversationMessageStream'
import type { ConversationDetail, Message } from '@/lib/types'
import {
  decideSessionImage,
  isRemoteImageUrl,
  remoteImageModeFor,
} from '@/components/message/remoteImages'
import { SessionImage } from '@/components/message/SessionImage'
import { MarkdownRenderer } from '@/components/message/MarkdownRenderer'
import { InlineImageBlock } from '@/components/message/blocks/ImageBlocks'
import { CodeRunBlock } from '@/components/message/blocks/CodeRunBlock'
import { MessageAttachments } from '@/components/message/MessageAttachments'
import { ImageLightbox } from '@/components/message/ImageLightbox'
import type { ContentBlock, ImageFile } from '@/lib/types'

const ORIGIN = 'http://localhost:8765'
const REMOTE = 'https://x.example/a.png'

describe('isRemoteImageUrl', () => {
  it.each([REMOTE, 'http://x.example/a.png', '//x.example/a.png', 'http://localhost:9999/a.png'])(
    '%s is remote',
    (url) => expect(isRemoteImageUrl(url, ORIGIN)).toBe(true),
  )
  it.each([
    'data:image/png;base64,AAAA',
    '/api/cc-image?path=%2Fa.png',
    '/api/files/x',
    'img/a.png',
    `${ORIGIN}/api/cc-image?path=x`,
    'javascript:alert(1)',
  ])('%s is not remote', (url) => expect(isRemoteImageUrl(url, ORIGIN)).toBe(false))
})

describe('remoteImageModeFor', () => {
  it('a session with no machine, or this machine, loads', () => {
    expect(remoteImageModeFor(null, 'me', false)).toBe('load')
    expect(remoteImageModeFor(undefined, undefined, false)).toBe('load')
    expect(remoteImageModeFor('me', 'me', false)).toBe('load')
  })
  it('another machine blocks, or loads without a referrer with the setting on', () => {
    expect(remoteImageModeFor('other', 'me', false)).toBe('block')
    expect(remoteImageModeFor('other', 'me', true)).toBe('no-referrer')
  })
  it('fails closed while this machine is unknown', () => {
    expect(remoteImageModeFor('other', undefined, false)).toBe('block')
    expect(remoteImageModeFor('other', null, false)).toBe('block')
  })
})

describe('decideSessionImage', () => {
  it('a javascript: source is never an image', () => {
    for (const mode of ['load', 'no-referrer', 'block'] as const) {
      expect(decideSessionImage('javascript:alert(1)', mode, ORIGIN).kind).toBe('none')
      expect(decideSessionImage('java\tscript:alert(1)', mode, ORIGIN).kind).toBe('none')
    }
  })
  it('blocks with the host name only', () => {
    expect(decideSessionImage('https://u:p@x.example:8443/a.png', 'block', ORIGIN)).toEqual({
      kind: 'blocked',
      url: 'https://u:p@x.example:8443/a.png',
      host: 'x.example',
    })
  })
  it('local images load in every mode, without a referrer policy', () => {
    expect(decideSessionImage('/api/cc-image?path=x', 'block', ORIGIN)).toEqual({
      kind: 'load',
      src: '/api/cc-image?path=x',
    })
  })
})

function expectBlocked() {
  expect(document.querySelector(`img[src="${REMOTE}"]`)).toBeNull()
  const ph = screen.getByTestId('remote-image-blocked')
  expect(ph).toHaveTextContent('Remote image not loaded (x.example)')
  const link = screen.getByRole('link', { name: 'Open in a new tab' })
  expect(link).toHaveAttribute('href', REMOTE)
  expect(link).toHaveAttribute('target', '_blank')
  expect(link).toHaveAttribute('rel', 'noopener noreferrer')
}

function expectLoaded(referrer: string | null) {
  const img = document.querySelector(`img[src="${REMOTE}"]`)
  expect(img).not.toBeNull()
  expect(img?.getAttribute('referrerpolicy')).toBe(referrer)
  expect(screen.queryByTestId('remote-image-blocked')).toBeNull()
}

const sites: Array<[string, (mode: 'load' | 'no-referrer' | 'block') => React.ReactElement]> = [
  ['SessionImage', (m) => <SessionImage src={REMOTE} alt="a" remoteImages={m} />],
  ['MarkdownRenderer', (m) => <MarkdownRenderer content={`Look ![chart](${REMOTE}) here`} remoteImages={m} />],
  [
    'InlineImageBlock',
    (m) => <InlineImageBlock source={{ type: 'url', url: REMOTE }} onOpen={() => {}} remoteImages={m} />,
  ],
  [
    'CodeRunBlock',
    (m) => {
      const block = {
        type: 'code_run',
        id: 'r1',
        code_run: {
          code: 'x = 1',
          language: 'python',
          status: 'completed',
          line_count: 1,
          inner_calls: [],
          result: 'ok',
          media: [{ type: 'image', source: { type: 'url', url: REMOTE } }],
        },
      } as unknown as ContentBlock
      return <CodeRunBlock block={block} remoteImages={m} />
    },
  ],
  [
    'MessageAttachments',
    (m) => {
      const file: ImageFile = {
        file_kind: 'image',
        file_uuid: 'f1',
        file_name: 'a.png',
        created_at: '2026-01-01T00:00:00Z',
        preview_asset: { url: REMOTE, file_variant: 'preview' },
      }
      return <MessageAttachments message={{ uuid: 'm1', files: [file], files_v2: [] }} remoteImages={m} />
    },
  ],
  [
    'ImageLightbox',
    (m) => {
      const file: ImageFile = {
        file_kind: 'image',
        file_uuid: 'f1',
        file_name: 'a.png',
        created_at: '2026-01-01T00:00:00Z',
        preview_asset: { url: REMOTE, file_variant: 'preview' },
      }
      return <ImageLightbox files={[file]} index={0} onIndexChange={() => {}} remoteImages={m} />
    },
  ],
]

describe.each(sites)('%s', (_name, make) => {
  it('blocks a remote image from another machine', () => {
    render(make('block'))
    expectBlocked()
  })
  it('loads it without a referrer when the setting is on', () => {
    render(make('no-referrer'))
    expectLoaded('no-referrer')
  })
  it('loads it as before in a session from this machine', () => {
    render(make('load'))
    expectLoaded(null)
  })
})

it('a Markdown image with a javascript: source is no img and no link', () => {
  render(<MarkdownRenderer content="![x](javascript:alert(1))" remoteImages="load" />)
  expect(document.querySelector('img')).toBeNull()
  expect(document.querySelector('a')).toBeNull()
})

describe('ConversationMessageStream passes the mode to every bubble', () => {
  function stream(mode: 'load' | 'block') {
    const message = {
      uuid: 'm-1',
      sender: 'assistant',
      text: `See ![chart](${REMOTE})`,
      content: [{ type: 'text', text: `See ![chart](${REMOTE})` }],
      created_at: '2026-05-30T12:00:00Z',
      updated_at: '2026-05-30T12:00:00Z',
    } as unknown as Message
    const conversation = {
      uuid: 'c-1',
      source: 'CLAUDE_CODE',
      error: null,
      messages: [message],
      machine_id: 'other',
    } as unknown as ConversationDetail
    const virtualizer = {
      getTotalSize: () => 0,
      getVirtualItems: () => [],
      measureElement: () => 0,
    } as unknown as Virtualizer<HTMLDivElement, Element>
    return (
      <ConversationMessageStream
        conversation={conversation}
        visibleMessages={[message]}
        messages={[{ uuid: 'm-1', sender: 'assistant' }]}
        scrollAreaRef={{ current: null }}
        messagesEndRef={{ current: null }}
        virtualizer={virtualizer}
        isJsdom
        getSetRef={() => () => {}}
        handleScroll={vi.fn()}
        markDemonstratedFocus={vi.fn()}
        manualScrollSentinelUuid="__manual_scroll__"
        preludeHiddenCount={0}
        showPrelude={false}
        onTogglePrelude={vi.fn()}
        getSelectedMessageId={() => null}
        focusArea="detail"
        compactMarkerByUuid={new Map()}
        compactMarkers={[]}
        activeCompactIdx={null}
        focusCompactMarker={vi.fn()}
        highlightMessageId={null}
        activeMatchUuid={null}
        deferredSearchQuery=""
        showToolCalls={false}
        showCodeMode={false}
        expandAllTools={false}
        setSelectedMessageIndex={vi.fn()}
        remoteImages={mode}
        scrollControls={null}
      />
    )
  }
  it('block', () => {
    renderWithProviders(stream('block'))
    expectBlocked()
  })
  it('load', () => {
    renderWithProviders(stream('load'))
    expectLoaded(null)
  })
})
