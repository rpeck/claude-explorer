import { test as main, expect } from './fixtures'
import { test } from './subagents-real.helpers'

/**
 * The e2e backends read synthetic data only, also on a machine with a real
 * ~/.claude, ~/.codex, or ~/.claude-explorer (issue #46, P1-22). Each backend
 * reports the roots it uses, and its guard refuses a read in the real ones.
 */

interface Roots {
  roots: Record<string, string>
  repo: string
  guard_works: boolean
  blocked: string[]
}

function expectSynthetic(r: Roots) {
  // Windows gives "C:\\…" paths; the roots and the repo come from one process, so one separator.
  const sep = r.repo.includes('\\') ? '\\' : '/'
  for (const name of ['home', 'app', 'fetcher', 'default_claude', 'data', 'claude', 'desktop_app', 'codex']) {
    expect(r.roots, `the backend reports its ${name} folder`).toHaveProperty(name)
  }
  for (const [name, path] of Object.entries(r.roots)) {
    expect(path.startsWith(r.repo + sep), `the ${name} folder is in the checkout: ${path}`).toBe(true)
  }
  expect(r.guard_works, 'the guard refuses a file in the real ~/.claude').toBe(true)
  expect(r.blocked, 'the backend tried to read real user data').toEqual([])
}

main('the fixture backend: every data folder is in the checkout, and the guard refuses the real ones', async ({ request }) => {
  const api = main.info().config.metadata.apiUrl as string
  await request.get(`${api}/api/conversations`)
  expectSynthetic(await (await request.get(`${api}/api/e2e/roots`)).json())
})

test('the subagent backend: the same, and its list holds only generated sessions', async ({ request }) => {
  const api = test.info().config.metadata.subagentsApiUrl as string
  const rows: { uuid: string }[] = await (await request.get(`${api}/api/conversations`)).json()
  expect(rows.length).toBeGreaterThan(40)
  expect(rows.filter((c) => !/^(46000000-|46c0e000-|019ac460-0000-7000-8000-0000000046)/.test(c.uuid))).toEqual([])
  expectSynthetic(await (await request.get(`${api}/api/e2e/roots`)).json())
})
