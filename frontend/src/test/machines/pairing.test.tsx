/**
 * D2 (issue #92): pairing in the Machines dialog. _orchestration/D2-SIGNING.md S4.
 *
 * GET /api/machines gains `this_fingerprint` and, per machine, `fingerprint`,
 * `require_key`, and `key_changed` ({fingerprint, seen} or null). For each
 * other machine with a recorded key the dialog shows both fingerprints, the
 * compare text, the checkbox "Require this key for <label>" (off by
 * default) with its warning, and a "Pair" button, which sends
 * PUT /api/machines/{id}/trust {require, fingerprint} with the header
 * `X-Claude-Explorer-Action: machines`. A machine with no recorded key shows
 * "No signed data yet" and no pairing controls.
 *
 * Every test here fails on the code before D2: `it.fails`, D2 signing.
 * Synthetic data only.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { http, HttpResponse } from 'msw'
import userEvent from '@testing-library/user-event'

import { render, screen, within, waitFor } from '../utils'
import { server } from '../mocks/server'
import { MachinesSettings } from '../../components/settings/MachinesSettings'
import { serveApp } from '../sources/fakeRegistry'

const ME = '2f6a1b3c-0000-4000-8000-00000000000a'
const OTHER = '9d8e7f6a-0000-4000-8000-00000000000b'
const THIRD = '5c4b3a29-0000-4000-8000-00000000000c'
const ME_FP = '1a2b-3c4d-5e6f-7081-92a3-b4c5-d6e7-f809-1a2b-3c4d-5e6f-7081-92a3-b4c5-d6e7-f809'
const OTHER_FP = 'aaaa-bbbb-cccc-dddd-eeee-ffff-0000-1111-2222-3333-4444-5555-6666-7777-8888-9999'
const OLD_FP = '0123-4567-89ab-cdef-0123-4567-89ab-cdef-0123-4567-89ab-cdef-0123-4567-89ab-cdef'

const COMPARE = 'Compare these with the Machines dialog on Work laptop. They must match.'
const WARNING =
  'When this is on, Explorer refuses data from Work laptop that has another key. ' +
  'If you reinstall Explorer on Work laptop, or its key file is lost, pair again here before its data can come in.'

interface Seen {
  method: string
  url: string
  action: string | null
  body: unknown
}

let seen: Seen[] = []

function serve(other: { require_key?: boolean; key_changed?: { fingerprint: string; seen: string } | null } = {}) {
  seen = []
  server.use(
    http.get('/api/config', () =>
      HttpResponse.json({ data_dir: '/home/test/.claude-explorer/conversations', config_corrupt_reason: null }),
    ),
    http.get('/api/config/stats', () => HttpResponse.json({ conversation_count: 3 })),
    http.get('/api/machines', () =>
      HttpResponse.json({
        this_machine_id: ME,
        this_fingerprint: ME_FP,
        shared_archive_dir: null,
        shared_archive_block: null,
        machines: [
          {
            machine_id: ME,
            label: 'Home Mac',
            is_this_machine: true,
            session_count: 2,
            fingerprint: ME_FP,
            require_key: false,
            key_changed: null,
          },
          {
            machine_id: OTHER,
            label: 'Work laptop',
            is_this_machine: false,
            session_count: 1,
            fingerprint: OTHER_FP,
            require_key: other.require_key ?? false,
            key_changed: other.key_changed ?? null,
          },
          {
            machine_id: THIRD,
            label: 'Old laptop',
            is_this_machine: false,
            session_count: 0,
            fingerprint: null,
            require_key: false,
            key_changed: null,
          },
        ],
      }),
    ),
    http.get('/api/machines/export-rules', () =>
      HttpResponse.json({ version: 1, mode: 'off', allow: [], deny: [], since: null }),
    ),
    http.get('/api/machines/export-preview', () => HttpResponse.json({ files: [], file_count: 0, total_bytes: 0 })),
    http.put('/api/machines/:id/trust', async ({ request, params }) => {
      const body = (await request.clone().json().catch(() => null)) as Record<string, unknown> | null
      seen.push({
        method: request.method,
        url: new URL(request.url).pathname,
        action: request.headers.get('X-Claude-Explorer-Action'),
        body,
      })
      return HttpResponse.json({
        machine_id: params.id,
        fingerprint: body?.fingerprint ?? null,
        require_key: body?.require ?? false,
        key_changed: null,
      })
    }),
  )
}

async function section(): Promise<HTMLElement> {
  render(<MachinesSettings />)
  const el = await screen.findByTestId('machines-settings')
  await within(el).findByTestId(`machine-row-${OTHER}`)
  return el
}

function trustRequests(): Seen[] {
  return seen.filter((s) => s.url === `/api/machines/${OTHER}/trust`)
}

beforeEach(() => {
  serveApp({})
  URL.createObjectURL = vi.fn(() => 'blob:d2-test')
  URL.revokeObjectURL = vi.fn()
})

describe('pairing in the Machines dialog', () => {
  // D2 signing
  it.fails('shows this machine and the other machine fingerprints with the compare text', async () => {
    serve()
    const el = await section()

    await waitFor(() => expect(el).toHaveTextContent(COMPARE))
    expect(el).toHaveTextContent(ME_FP)
    expect(el).toHaveTextContent(OTHER_FP)
  })

  // D2 signing
  it.fails('offers "Require this key", off by default, with its warning', async () => {
    serve()
    const el = await section()

    const box = await within(el).findByRole('checkbox', { name: /Require this key for Work laptop/ })
    expect(box).not.toBeChecked()
    expect(el).toHaveTextContent(WARNING)
  })

  // D2 signing
  it.fails('Pair sends the shown fingerprint and require off, with the action header', async () => {
    serve()
    const user = userEvent.setup()
    const el = await section()

    await user.click(await within(el).findByRole('button', { name: 'Pair' }))

    await waitFor(() => expect(trustRequests()).toHaveLength(1))
    const [req] = trustRequests()
    expect(req.method).toBe('PUT')
    expect(req.action).toBe('machines')
    expect(req.body).toEqual({ require: false, fingerprint: OTHER_FP })
  })

  // D2 signing
  it.fails('Pair with the checkbox on sends require true', async () => {
    serve()
    const user = userEvent.setup()
    const el = await section()

    await user.click(await within(el).findByRole('checkbox', { name: /Require this key for Work laptop/ }))
    await user.click(within(el).getByRole('button', { name: 'Pair' }))

    await waitFor(() => expect(trustRequests()).toHaveLength(1))
    expect(trustRequests()[0].body).toEqual({ require: true, fingerprint: OTHER_FP })
  })

  // D2 signing
  it.fails('a changed key shows the warning, and Pair accepts the new key', async () => {
    serve({ key_changed: { fingerprint: OLD_FP, seen: '2026-11-29T10:00:00+00:00' } })
    const user = userEvent.setup()
    const el = await section()

    await waitFor(() => expect(el).toHaveTextContent('The signing key of Work laptop changed'))
    expect(el).toHaveTextContent(OLD_FP)
    expect(el).toHaveTextContent(OTHER_FP)

    await user.click(within(el).getByRole('button', { name: 'Pair' }))

    await waitFor(() => expect(trustRequests()).toHaveLength(1))
    expect(trustRequests()[0].body).toEqual({ require: false, fingerprint: OTHER_FP })
  })

  // D2 signing
  it.fails('a machine with no recorded key shows "No signed data yet" and no pairing controls', async () => {
    serve()
    const el = await section()

    await waitFor(() => expect(el).toHaveTextContent('No signed data yet'))
    expect(within(within(el).getByTestId(`machine-row-${THIRD}`)).queryByRole('checkbox')).toBeNull()
    expect(within(el).queryByRole('checkbox', { name: /Require this key for Old laptop/ })).toBeNull()
    // Only Work laptop has pairing controls.
    expect(within(el).getAllByRole('button', { name: 'Pair' })).toHaveLength(1)
  })
})
