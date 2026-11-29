/**
 * D2: the coder's checks of the pairing rows in the Machines settings
 * (UX.md → "Signed data and pairing"). The tester's suite is
 * src/test/machines/pairing.test.tsx.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { http, HttpResponse } from 'msw'
import userEvent from '@testing-library/user-event'

import { render, screen, waitFor, within } from '../utils'
import { server } from '../mocks/server'
import { MachinesSettings } from '../../components/settings/MachinesSettings'
import { serveApp } from '../sources/fakeRegistry'

const ME = '2f6a1b3c-0000-4000-8000-00000000000a'
const OTHER = '9d8e7f6a-0000-4000-8000-00000000000b'
const NEW = '9d8e7f6a-0000-4000-8000-00000000000c'
const FP_ME = 'aaaa-1111-aaaa-1111-aaaa-1111-aaaa-1111-aaaa-1111-aaaa-1111-aaaa-1111-aaaa-1111'
const FP_OTHER = 'bbbb-2222-bbbb-2222-bbbb-2222-bbbb-2222-bbbb-2222-bbbb-2222-bbbb-2222-bbbb-2222'
const FP_OLD = 'cccc-3333-cccc-3333-cccc-3333-cccc-3333-cccc-3333-cccc-3333-cccc-3333-cccc-3333'

let puts: { url: string; action: string | null; body: unknown }[] = []

function serve(other: Record<string, unknown>) {
  puts = []
  server.use(
    http.get('/api/config', () => HttpResponse.json({ data_dir: '/home/test/x', config_corrupt_reason: null })),
    http.get('/api/machines', () =>
      HttpResponse.json({
        this_machine_id: ME,
        this_fingerprint: FP_ME,
        shared_archive_dir: null,
        shared_archive_block: null,
        machines: [
          { machine_id: ME, label: 'Home Mac', is_this_machine: true, session_count: 2, fingerprint: FP_ME },
          { machine_id: OTHER, label: 'Work laptop', is_this_machine: false, session_count: 1, ...other },
          { machine_id: NEW, label: 'Fresh box', is_this_machine: false, session_count: 0, fingerprint: null },
        ],
      }),
    ),
    http.get('/api/machines/export-rules', () => HttpResponse.json({ version: 1, mode: 'off', allow: [], deny: [] })),
    http.get('/api/machines/export-preview', () => HttpResponse.json({ files: [], file_count: 0, total_bytes: 0 })),
    http.put('/api/machines/:id/trust', async ({ request }) => {
      puts.push({
        url: new URL(request.url).pathname,
        action: request.headers.get('X-Claude-Explorer-Action'),
        body: await request.json(),
      })
      return HttpResponse.json({ machine_id: OTHER, label: 'Work laptop', is_this_machine: false, session_count: 1 })
    }),
  )
}

beforeEach(() => {
  serveApp({})
})

describe('pairing rows', () => {
  it('shows both fingerprints, the compare text, an unchecked box, and pairs the shown key', async () => {
    serve({ fingerprint: FP_OTHER, require_key: false, key_changed: null })
    render(<MachinesSettings />)
    const row = await screen.findByTestId(`machine-pairing-${OTHER}`)
    expect(within(row).getByText(FP_ME)).toBeInTheDocument()
    expect(within(row).getByText(FP_OTHER)).toBeInTheDocument()
    expect(within(row).getByText('Compare these with the Machines dialog on Work laptop. They must match.')).toBeInTheDocument()
    const box = within(row).getByRole('checkbox', { name: 'Require this key for Work laptop' })
    expect(box).not.toBeChecked()
    expect(row.textContent).toContain(
      'When this is on, Explorer refuses data from Work laptop that has another key. If you reinstall Explorer on Work laptop, or its key file is lost, pair again here before its data can come in.',
    )
    expect(screen.getByTestId(`machine-no-key-${NEW}`)).toHaveTextContent('No signed data yet')

    await userEvent.click(box)
    await userEvent.click(within(row).getByRole('button', { name: 'Pair' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts).toEqual([
      { url: `/api/machines/${OTHER}/trust`, action: 'machines', body: { require: true, fingerprint: FP_OTHER } },
    ])
  })

  it('shows the changed-key warning', async () => {
    serve({ fingerprint: FP_OTHER, require_key: false, key_changed: { fingerprint: FP_OLD, seen: '2026-11-29T00:00:00Z' } })
    render(<MachinesSettings />)
    const warning = await screen.findByTestId(`machine-key-changed-${OTHER}`)
    expect(warning).toHaveTextContent(`The signing key of Work laptop changed (old ${FP_OLD}, new ${FP_OTHER}).`)
  })

  it('with a refused key, shows and pairs the refused key', async () => {
    serve({ fingerprint: FP_OLD, require_key: true, key_changed: { fingerprint: FP_OTHER, seen: null } })
    render(<MachinesSettings />)
    const row = await screen.findByTestId(`machine-pairing-${OTHER}`)
    expect(within(row).getByRole('alert')).toHaveTextContent('Explorer refused data from Work laptop')
    expect(within(row).getByRole('checkbox')).toBeChecked()
    await userEvent.click(within(row).getByRole('button', { name: 'Pair' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts.map((p) => p.body)).toEqual([{ require: true, fingerprint: FP_OTHER }])
  })
})
