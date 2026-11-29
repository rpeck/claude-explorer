/* eslint-disable react-refresh/only-export-components -- safe: test helper module, not a component module; HMR rules do not apply. */
/**
 * D1 (remote images in sessions from other machines): the shared harness.
 * Contract: _orchestration/D1-REMOTE-IMAGES.md.
 *
 * The tests go through public behavior only: they render the real
 * ConversationPage at `/conversations/:uuid` (or the agent route), with the
 * conversation, `GET /api/machines`, and the preferences served by MSW. So
 * they do not depend on how the coder passes the machine down.
 *
 * "A session from another machine" is a conversation whose `machine_id`
 * differs from `this_machine_id` of `GET /api/machines`. Every value here
 * is synthetic.
 */
import { http, HttpResponse } from 'msw'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { render, waitFor, type RenderResult } from '@testing-library/react'
import { expect } from 'vitest'

import { server } from '../mocks/server'
import { serveApp } from '../sources/fakeRegistry'
import { SettingsProvider } from '@/contexts/SettingsContext'
import { SourceFilterProvider } from '@/contexts/SourceFilterContext'
import { SearchPanelProvider } from '@/contexts/SearchPanelContext'
import { SearchPinProvider } from '@/contexts/SearchPinContext'
import { KeyboardNavigationProvider } from '@/contexts/KeyboardNavigationContext'
import { FilterProvider } from '@/contexts/FilterContext'
import { BookmarkProvider } from '@/contexts/BookmarkContext'
import { FetchPipelineProvider } from '@/contexts/FetchPipelineContext'
import { ConversationPage } from '@/routes/ConversationPage'
import type { ContentBlock, ConversationDetail, Message } from '@/lib/types'

export const ME = '3a1b2c3d-0000-4000-8000-0000000000d1'
export const OTHER = '7e6f5a4b-0000-4000-8000-0000000000d2'
export const SESSION = 'd1d1d1d1-0000-4000-8000-0000000000a1'

export const SETTING_KEY = 'loadRemoteImagesFromOtherMachines'
export const SETTING_LABEL = 'Load remote images in sessions from other machines'
export const SETTING_HELP =
  'A remote image tells its server that someone opened the session. Sessions from this machine always load their images.'

export const REMOTE_HOST = 'beacon.example'
export const REMOTE_HTTPS = `https://${REMOTE_HOST}/pixel.png?id=d1`
export const REMOTE_HTTP = `http://${REMOTE_HOST}/plain.png`
export const TINY_PNG_B64 =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII='
export const DATA_URL = `data:image/png;base64,${TINY_PNG_B64}`

/** Which machine a test session comes from. */
export type Origin =
  | { kind: 'other' }
  | { kind: 'same' }
  | { kind: 'none' }

export const FROM_OTHER: Origin = { kind: 'other' }
export const FROM_SAME: Origin = { kind: 'same' }
export const FROM_NONE: Origin = { kind: 'none' }

function machineFields(origin: Origin): Partial<ConversationDetail> {
  if (origin.kind === 'other') {
    return { machine_id: OTHER, machine_label: 'Work laptop', machine_labels: ['Work laptop'] }
  }
  if (origin.kind === 'same') {
    return { machine_id: ME, machine_label: 'Home Mac', machine_labels: ['Home Mac'] }
  }
  return { machine_id: null, machine_label: null, machine_labels: [] }
}

export function message(uuid: string, sender: 'human' | 'assistant', content: ContentBlock[], extra: Partial<Message> = {}): Message {
  return {
    uuid,
    sender,
    text: content.filter((b) => b.type === 'text').map((b) => b.text).join('\n'),
    content,
    created_at: '2026-11-20T10:00:00Z',
    updated_at: '2026-11-20T10:00:00Z',
    truncated: false,
    parent_message_uuid: null,
    attachments: [],
    files: [],
    files_v2: [],
    ...extra,
  } as Message
}

export function textBlock(text: string): ContentBlock {
  return { type: 'text', text }
}

export function urlImageBlock(url: string): ContentBlock {
  return { type: 'image', source: { type: 'url', url } } as ContentBlock
}

export function dataImageBlock(): ContentBlock {
  return { type: 'image', source: { type: 'base64', media_type: 'image/png', data: TINY_PNG_B64 } } as ContentBlock
}

function detail(origin: Origin, messages: Message[], extra: Partial<ConversationDetail> = {}): ConversationDetail {
  return {
    uuid: SESSION,
    name: 'D1 remote image session',
    summary: '',
    model: 'claude-sonnet-4-6',
    created_at: '2026-11-20T10:00:00Z',
    updated_at: '2026-11-20T10:05:00Z',
    is_starred: false,
    message_count: messages.length,
    human_message_count: messages.filter((m) => m.sender === 'human').length,
    has_branches: false,
    source: 'CLAUDE_CODE',
    project_path: '/home/tester/Source/d1',
    project_name: 'd1',
    messages,
    current_leaf_message_uuid: messages.length > 0 ? messages[messages.length - 1].uuid : '',
    file_path: null,
    compact_markers: [],
    ...machineFields(origin),
    ...extra,
  } as unknown as ConversationDetail
}

interface ServeOptions {
  origin: Origin
  messages: Message[]
  /** The value of the D1 setting on the server; omitted = not set (the default). */
  setting?: boolean
  /** Serve an agent transcript (with its session's machine_id) at this agent id. */
  agentId?: string
  agentMessages?: Message[]
}

let machinesAnswered = false

/** True once the page has asked for `GET /api/machines` (a settle signal). */
export function machinesWereAsked(): boolean {
  return machinesAnswered
}

/** Serve the session, its tree, the list, the machines, and the preferences. */
export function serveSession(opts: ServeOptions): void {
  serveApp(opts.setting === undefined ? {} : { [SETTING_KEY]: opts.setting })
  const parent = detail(opts.origin, opts.messages)
  const { messages: _messages, ...row } = parent
  void _messages
  machinesAnswered = false
  server.use(
    http.get('/api/machines', () => {
      machinesAnswered = true
      return HttpResponse.json({
        this_machine_id: ME,
        machines: [
          { machine_id: ME, label: 'Home Mac', is_this_machine: true, session_count: 1 },
          { machine_id: OTHER, label: 'Work laptop', is_this_machine: false, session_count: 1 },
        ],
        shared_archive_dir: null,
        shared_archive_block: null,
      })
    }),
    http.get('/api/conversations', () => HttpResponse.json([row])),
    http.get(`/api/conversations/${SESSION}`, () => HttpResponse.json(parent)),
    http.get(`/api/conversations/${SESSION}/tree`, () =>
      HttpResponse.json({ uuid: SESSION, root_messages: [], active_path: [] }),
    ),
  )
  if (opts.agentId) {
    // An agent transcript has the machine of its parent session (contract,
    // "Every place"). The backend sends it as the transcript's own
    // `machine_id`: `store.get_agent_conversation` reads it from the agent
    // file's `machines/<id>/` folder, which is the folder of its session.
    const agent = detail(opts.origin, opts.agentMessages ?? [], {
      agent_id: opts.agentId,
      parent_uuid: SESSION,
      name: 'D1 agent transcript',
    } as Partial<ConversationDetail>)
    server.use(
      http.get(`/api/conversations/${SESSION}/subagents/${opts.agentId}`, () => HttpResponse.json(agent)),
    )
  }
}

/** Render the real ConversationPage at the session (or agent) URL. */
export function renderSession(path = `/conversations/${SESSION}`): RenderResult {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 0 } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <SettingsProvider>
        <SourceFilterProvider>
          <FilterProvider>
            <BookmarkProvider>
              <FetchPipelineProvider>
                <MemoryRouter initialEntries={[path]}>
                  <SearchPinProvider>
                    <SearchPanelProvider>
                      <KeyboardNavigationProvider>
                        <Routes>
                          <Route path="/conversations/:uuid" element={<ConversationPage />} />
                          <Route path="/conversations/:uuid/agents/:agentId" element={<ConversationPage />} />
                        </Routes>
                      </KeyboardNavigationProvider>
                    </SearchPanelProvider>
                  </SearchPinProvider>
                </MemoryRouter>
              </FetchPipelineProvider>
            </BookmarkProvider>
          </FilterProvider>
        </SourceFilterProvider>
      </SettingsProvider>
    </QueryClientProvider>,
  )
}

/** The bubble of a message, once the page has rendered it. */
export async function bubble(uuid: string): Promise<HTMLElement> {
  let el: HTMLElement | null = null
  await waitFor(() => {
    el = document.querySelector<HTMLElement>(`[data-message-uuid="${uuid}"]`)
    expect(el, `the bubble of ${uuid}`).not.toBeNull()
  })
  return el!
}

/**
 * Record every <img> that ever holds `url` in its src or srcset, from now
 * on: added to the DOM, or given the URL later. A flash of the image
 * before a placeholder replaces it still sends the request, so the tests
 * that forbid a load check this record, not only the last DOM.
 */
export function watchImageLoads(url: string): { seen: () => string[]; stop: () => void } {
  const seen: string[] = []
  const check = (node: Node) => {
    if (!(node instanceof Element)) return
    const imgs = node.tagName === 'IMG' || node.tagName === 'SOURCE' ? [node] : Array.from(node.querySelectorAll('img, source'))
    for (const img of imgs) {
      const src = `${img.getAttribute('src') ?? ''} ${img.getAttribute('srcset') ?? ''}`
      if (src.includes(url)) seen.push(img.outerHTML)
    }
  }
  const observer = new MutationObserver((records) => {
    for (const r of records) {
      if (r.type === 'attributes') check(r.target)
      r.addedNodes.forEach(check)
    }
  })
  observer.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['src', 'srcset'] })
  return {
    seen: () => {
      // Flush the records that the observer has not delivered yet.
      for (const r of observer.takeRecords()) {
        if (r.type === 'attributes') check(r.target)
        r.addedNodes.forEach(check)
      }
      return seen
    },
    stop: () => observer.disconnect(),
  }
}

/** Wait until the page has asked for the machines and the preferences. */
export async function settled(root: HTMLElement, expected: 'placeholder' | 'img', url: string): Promise<void> {
  await waitFor(() => {
    if (expected === 'placeholder') {
      expect(placeholders(root).length, 'a remote-image-blocked placeholder').toBeGreaterThan(0)
    } else {
      expect(imgsWith(root, url).length, `an <img> with ${url}`).toBeGreaterThan(0)
    }
  })
}

/** Every <img> in `root` whose src or srcset holds `url`. */
export function imgsWith(root: ParentNode, url: string): HTMLImageElement[] {
  return Array.from(root.querySelectorAll('img')).filter(
    (img) => (img.getAttribute('src') ?? '').includes(url) || (img.getAttribute('srcset') ?? '').includes(url),
  )
}

/** No element in `root` refers to `url` in a way that would load it. */
export function expectNothingLoads(root: ParentNode, url: string): void {
  expect(imgsWith(root, url), `an <img> loads ${url}`).toHaveLength(0)
  const sources = Array.from(root.querySelectorAll('source')).filter((s) =>
    (s.getAttribute('srcset') ?? '').includes(url) || (s.getAttribute('src') ?? '').includes(url),
  )
  expect(sources, `a <source> loads ${url}`).toHaveLength(0)
  const styled = Array.from(root.querySelectorAll<HTMLElement>('[style]')).filter((el) =>
    (el.getAttribute('style') ?? '').includes(url),
  )
  expect(styled, `a style (background-image) loads ${url}`).toHaveLength(0)
  const prefetch = Array.from(document.querySelectorAll('link')).filter((l) => (l.getAttribute('href') ?? '').includes(url))
  expect(prefetch, `a <link> prefetches ${url}`).toHaveLength(0)
}

/** The placeholder for `host`, with its "Open in a new tab" link to `url`. */
export function expectPlaceholder(root: HTMLElement, host: string, url: string | null): HTMLElement {
  const all = Array.from(root.querySelectorAll<HTMLElement>('[data-testid="remote-image-blocked"]'))
  const ph = all.find((el) => (el.textContent ?? '').includes(`Remote image not loaded (${host})`))
  expect(ph, `a placeholder "Remote image not loaded (${host})" in ${all.length} placeholder(s)`).toBeDefined()
  const links = Array.from(ph!.querySelectorAll('a')).filter((a) => /Open in a new tab/.test(a.textContent ?? ''))
  if (url === null) {
    expect(links, 'the placeholder has no link').toHaveLength(0)
    return ph!
  }
  expect(links, 'the placeholder has one "Open in a new tab" link').toHaveLength(1)
  expect(links[0]).toHaveAttribute('href', url)
  expect(links[0]).toHaveAttribute('target', '_blank')
  const rel = (links[0].getAttribute('rel') ?? '').split(/\s+/)
  expect(rel).toContain('noopener')
  expect(rel).toContain('noreferrer')
  return ph!
}

export function placeholders(root: ParentNode): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>('[data-testid="remote-image-blocked"]'))
}

/** The image loads: one <img> with that src, and no placeholder in `root`. */
export function expectLoads(root: HTMLElement, url: string): HTMLImageElement {
  const imgs = imgsWith(root, url)
  expect(imgs, `an <img> loads ${url}`).toHaveLength(1)
  expect(placeholders(root), 'no placeholder').toHaveLength(0)
  return imgs[0]
}
