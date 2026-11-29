/**
 * D1 remote images: the setting `loadRemoteImagesFromOtherMachines`.
 * Contract: _orchestration/D1-REMOTE-IMAGES.md, "The rule" and "Tests".
 *
 *   - default false;
 *   - it persists through the preferences API (`PATCH /api/preferences`
 *     with `{ data: { loadRemoteImagesFromOtherMachines: true } }`), like
 *     the other settings in SettingsContext;
 *   - the Settings page shows the label "Load remote images in sessions from
 *     other machines" and the help text.
 *
 * Expected failures (`it.fails`, "D1 remote images") fail today because the
 * Settings page has no such control.
 */
import { describe, expect, it } from 'vitest'
import { http, HttpResponse } from 'msw'
import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { render } from '../utils'
import { server } from '../mocks/server'
import { serveApp } from '../sources/fakeRegistry'
import { SettingsPage } from '@/routes/SettingsPage'
import { SETTING_HELP, SETTING_KEY, SETTING_LABEL } from './remoteImagesHarness'

function serveSettings(prefs: Record<string, unknown>) {
  serveApp(prefs)
  server.use(
    http.get('/api/config', () =>
      HttpResponse.json({ data_dir: '/home/tester/.claude-explorer/conversations', config_corrupt_reason: null, version: '0.0.0-d1' }),
    ),
    http.get('/api/config/stats', () => HttpResponse.json({ conversation_count: 1 })),
  )
}

/** Record every PATCH /api/preferences body, and merge it like the backend. */
function recordPatches(start: Record<string, unknown>): Record<string, unknown>[] {
  const bodies: Record<string, unknown>[] = []
  const data = { ...start }
  server.use(
    http.patch('/api/preferences', async ({ request }) => {
      const body = (await request.json()) as { data?: Record<string, unknown> }
      bodies.push(body.data ?? {})
      Object.assign(data, body.data)
      return HttpResponse.json({ version: 1, data })
    }),
  )
  return bodies
}

async function control(): Promise<HTMLElement> {
  return screen.findByLabelText(new RegExp(SETTING_LABEL), {}, { timeout: 2000 })
}

function isOn(el: HTMLElement): boolean {
  if (el instanceof HTMLInputElement) return el.checked
  return el.getAttribute('aria-checked') === 'true' || el.getAttribute('data-state') === 'checked'
}

describe('the setting "Load remote images in sessions from other machines"', () => {
  // D1 remote images
  it.fails('shows on the Settings page with its label and help text', async () => {
    serveSettings({})
    render(<SettingsPage />)

    const el = await control()
    expect(el).toBeInTheDocument()
    await waitFor(() => expect(document.body.textContent ?? '').toContain(SETTING_HELP))
  })

  // D1 remote images
  it.fails('is off by default', async () => {
    serveSettings({})
    render(<SettingsPage />)

    const el = await control()
    expect(isOn(el)).toBe(false)
  })

  // D1 remote images
  it.fails('turning it on persists through the preferences API', async () => {
    serveSettings({})
    const bodies = recordPatches({})
    render(<SettingsPage />)

    const el = await control()
    await userEvent.click(el)
    await waitFor(() => expect(bodies.some((b) => b[SETTING_KEY] === true), JSON.stringify(bodies)).toBe(true))
    await waitFor(() => expect(isOn(el)).toBe(true))
  })

  // D1 remote images
  it.fails('shows the saved value from the preferences API', async () => {
    serveSettings({ [SETTING_KEY]: true })
    render(<SettingsPage />)

    const el = await control()
    await waitFor(() => expect(isOn(el)).toBe(true))
  })

  // D1 remote images
  it.fails('turning it off again persists false', async () => {
    serveSettings({ [SETTING_KEY]: true })
    const bodies = recordPatches({ [SETTING_KEY]: true })
    render(<SettingsPage />)

    const el = await control()
    await waitFor(() => expect(isOn(el)).toBe(true))
    await userEvent.click(el)
    await waitFor(() => expect(bodies.some((b) => b[SETTING_KEY] === false), JSON.stringify(bodies)).toBe(true))
  })
})
