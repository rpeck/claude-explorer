import { test, expect, makeSummary, makeMessage, makeDetail, withNetRetry, type Page, type Route } from './fixtures'
import type { Message } from '../src/lib/types'

/**
 * D1 remote images (_orchestration/D1-REMOTE-IMAGES.md, "Tests"): a session
 * imported from another machine holds a remote Markdown image.
 *
 *   - With the setting "Load remote images in sessions from other machines"
 *     off (the default), the browser sends no request to the image's host,
 *     and the placeholder "Remote image not loaded (<host>)" shows.
 *   - After the user turns the setting on in Settings, the session sends
 *     one request to that host, with no Referer (referrerpolicy
 *     "no-referrer").
 *
 * The session, the list row, and `GET /api/machines` are synthetic:
 * `mockBackend` serves the session with `machine_id` = OTHER, and the
 * machines route says this machine is ME. So no fixture generator change
 * is needed. Every request to the remote host goes through `page.route`,
 * so no request leaves the machine. The console gate of TESTING.md §5.15
 * runs for this test.
 */

const ME = '3a1b2c3d-0000-4000-8000-0000000000e1'
const OTHER = '7e6f5a4b-0000-4000-8000-0000000000e2'
const C = 'd1e2e000-0000-4000-8000-0000000000c1'
const HOST = 'beacon.example'
const IMAGE = `https://${HOST}/pixel.png?viewer=d1`
const LABEL = 'Load remote images in sessions from other machines'
const PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=',
  'base64',
)

async function serveMachines(page: Page) {
  await page.route('**/api/machines', (route: Route) =>
    route.fulfill({
      json: {
        this_machine_id: ME,
        shared_archive_dir: null,
        shared_archive_block: null,
        machines: [
          { machine_id: ME, label: 'Home Mac', is_this_machine: true, session_count: 0 },
          { machine_id: OTHER, label: 'Work laptop', is_this_machine: false, session_count: 1 },
        ],
      },
    }),
  )
}

/** Count every request to the remote host, and keep its Referer header. */
async function watchHost(page: Page): Promise<{ count: () => number; referers: () => (string | undefined)[] }> {
  const referers: (string | undefined)[] = []
  await page.route(`https://${HOST}/**`, async (route: Route) => {
    referers.push(route.request().headers()['referer'])
    await route.fulfill({ status: 200, contentType: 'image/png', body: PNG })
  })
  return { count: () => referers.length, referers: () => referers }
}

test('D1: a remote Markdown image in a session from another machine loads only after the setting is on', async ({ page, mockBackend }) => {
  // D1 remote images: today the image loads at once, and there is no
  // placeholder and no setting.
  test.fail(true, 'D1 remote images')

  const summary = makeSummary({
    uuid: C,
    name: 'Imported session with a remote image',
    source: 'CLAUDE_CODE',
    message_count: 1,
    project_path: '/home/tester/Source/d1',
    project_name: 'd1',
    ...({ machine_id: OTHER, machine_label: 'Work laptop', machine_labels: ['Work laptop'] } as object),
  })
  const m = makeMessage({
    uuid: 'd1-md-1',
    sender: 'assistant',
    text: `D1 remote chart: ![chart](${IMAGE}) end of message.`,
    content: [{ type: 'text', text: `D1 remote chart: ![chart](${IMAGE}) end of message.` }],
  } as Partial<Message> & { uuid: string })
  const detail = makeDetail(summary, [m], {
    ...({ machine_id: OTHER, machine_label: 'Work laptop', machine_labels: ['Work laptop'] } as object),
  })

  await mockBackend({ conversations: [summary], details: { [C]: detail } })
  await serveMachines(page)
  const host = await watchHost(page)

  // 1. Setting off (the default): no request to the host.
  await withNetRetry(page, () => page.goto(`/conversations/${C}`))
  const bubble = page.locator('[data-message-uuid="d1-md-1"]')
  await expect(bubble).toContainText('end of message.')
  // The settle signal: the page has decided, and shows the placeholder.
  const placeholder = bubble.getByTestId('remote-image-blocked')
  await expect(placeholder).toBeVisible()
  await expect(placeholder).toContainText(`Remote image not loaded (${HOST})`)
  const link = placeholder.getByRole('link', { name: 'Open in a new tab' })
  await expect(link).toHaveAttribute('href', IMAGE)
  await expect(link).toHaveAttribute('target', '_blank')
  expect((await link.getAttribute('rel'))?.split(/\s+/).sort()).toEqual(expect.arrayContaining(['noopener', 'noreferrer']))
  await expect(bubble.locator(`img[src="${IMAGE}"]`)).toHaveCount(0)
  expect(host.count(), 'requests to the remote host while the setting is off').toBe(0)

  // 2. Turn the setting on in Settings.
  await withNetRetry(page, () => page.goto('/settings'))
  const control = page.getByLabel(LABEL)
  await expect(control).toBeVisible()
  await expect(control).not.toBeChecked()
  const patch = page.waitForResponse(
    (r) => r.url().endsWith('/api/preferences') && r.request().method() === 'PATCH',
  )
  await control.click()
  const sent = await patch
  expect(JSON.parse(sent.request().postData() ?? '{}')).toMatchObject({
    data: { loadRemoteImagesFromOtherMachines: true },
  })
  await expect(control).toBeChecked()
  expect(host.count(), 'the Settings page loads no session image').toBe(0)

  // 3. Back in the session: the image loads once, with no Referer.
  await withNetRetry(page, () => page.goto(`/conversations/${C}`))
  const img = page.locator(`[data-message-uuid="d1-md-1"] img[src="${IMAGE}"]`)
  await expect(img).toBeVisible()
  await expect(img).toHaveAttribute('referrerpolicy', 'no-referrer')
  await expect(page.getByTestId('remote-image-blocked')).toHaveCount(0)
  await expect.poll(() => host.count(), { message: 'requests to the remote host after the setting is on' }).toBe(1)
  expect(host.referers(), 'the image request sends no Referer').toEqual([undefined])
})
