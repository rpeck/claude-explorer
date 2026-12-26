/**
 * Issue #170 G6: the export rules' source names come from the source
 * registry (`machine_folder` in `sources.generated.json`), UX.md "Machines".
 */
import { afterEach, describe, expect, it } from 'vitest'
import { FAKE, REAL, setRealRegistry, setRegistry } from '../sources/fakeRegistry'

afterEach(() => setRealRegistry())

describe('machinesFormat SOURCES', () => {
  it('lists the real registry sources with a machine folder, in registry order', async () => {
    setRealRegistry()
    const { SOURCES, parseAllow } = await import('@/components/settings/machinesFormat')
    expect(SOURCES).toEqual(['claude-code', 'cowork', 'codex', 'antigravity'])
    expect(parseAllow('antigravity ~/Source/**')).toEqual([{ source: 'antigravity', project: '~/Source/**' }])
  })

  it('follows the registry: a new source with a machine folder is a rule name', async () => {
    const fake = { ...FAKE, machine_folder: 'fake-src' }
    setRegistry([...REAL, fake])
    const { SOURCES, parseAllow } = await import('@/components/settings/machinesFormat')
    expect(SOURCES).toEqual(['claude-code', 'cowork', 'codex', 'antigravity', 'fake-src'])
    expect(parseAllow('fake-src')).toEqual([{ source: 'fake-src', project: null }])
  })

  it('a source with no machine folder is not a rule name', async () => {
    setRegistry([...REAL, FAKE])
    const { SOURCES, parseAllow } = await import('@/components/settings/machinesFormat')
    expect(SOURCES).not.toContain('FAKE_SRC')
    expect(parseAllow('desktop ~/x')).toEqual([{ source: null, project: 'desktop ~/x' }])
  })
})
