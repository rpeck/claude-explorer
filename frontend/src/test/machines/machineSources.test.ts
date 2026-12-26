/**
 * #170 G6: the source list of the export rules (`SOURCES` in
 * `components/settings/machinesFormat.ts`) comes from the source registry
 * (`sources.generated.json`), and keeps the three sources it had.
 *
 * The backend names a machine's sources by their archive folders
 * (`claude-code`, `cowork`, `codex`, and now `antigravity`). Claude Desktop
 * conversations are not a machine's files, so the list never names them.
 *
 * Each `it.fails` (comment "170 G6 coder") fails today because `SOURCES` is
 * the fixed list of three; the coder turns it into `it`.
 */
import { afterEach, describe, expect, it } from 'vitest'
import { REAL, setRealRegistry, setRegistry } from '../sources/fakeRegistry'

type Format = typeof import('@/components/settings/machinesFormat')

const THREE = ['claude-code', 'cowork', 'codex']

async function load(): Promise<Format> {
  return import('@/components/settings/machinesFormat')
}

afterEach(() => {
  setRealRegistry()
})

describe('the export rules source list', () => {
  it('still holds the three existing sources, in their order, and no Desktop', async () => {
    setRealRegistry()
    const { SOURCES } = await load()
    expect(SOURCES.filter((s) => THREE.includes(s))).toEqual(THREE)
    expect(SOURCES).not.toContain('claude-ai')
    expect(SOURCES).not.toContain('CLAUDE_AI')
  })

  // 170 G6 coder: SOURCES is the fixed list of three; "antigravity" is not in it.
  it('with the real registry it is the three sources, then antigravity', async () => {
    setRealRegistry()
    const { SOURCES } = await load()
    expect(SOURCES).toEqual([...THREE, 'antigravity'])
  })

  // 170 G6 coder: "antigravity" is missing with the real registry.
  it('follows the registry: antigravity is there only while the registry has ANTIGRAVITY', async () => {
    setRegistry(REAL.filter((d) => d.id !== 'ANTIGRAVITY').map((d) => ({ ...d })))
    const without = (await load()).SOURCES
    expect(without).not.toContain('antigravity')
    expect(without.filter((s) => THREE.includes(s))).toEqual(THREE)

    setRealRegistry()
    const withIt = (await load()).SOURCES
    expect(withIt).toContain('antigravity')
  })

  // 170 G6 coder: parseAllow reads "antigravity" as a project glob today.
  it('an allow rule line "antigravity <glob>" names the antigravity source', async () => {
    setRealRegistry()
    const { parseAllow, formatAllow } = await load()
    const rules = parseAllow('antigravity ~/Source/garden/**')
    expect(rules).toEqual([{ source: 'antigravity', project: '~/Source/garden/**' }])
    expect(formatAllow(rules)).toBe('antigravity ~/Source/garden/**')
  })

  it('the existing source lines parse as before', async () => {
    setRealRegistry()
    const { parseAllow } = await load()
    expect(parseAllow('claude-code ~/Source/personal/**\ncowork\ncodex ~/w\n* ~/all\n~/bare/**')).toEqual([
      { source: 'claude-code', project: '~/Source/personal/**' },
      { source: 'cowork', project: null },
      { source: 'codex', project: '~/w' },
      { source: null, project: '~/all' },
      { source: null, project: '~/bare/**' },
    ])
  })
})
