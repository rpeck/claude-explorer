/**
 * #170 G4b: the Antigravity entry in SOURCE_PRESETS and the source filter
 * (G4 brief, "G4b"; plan 4, "Frontend: the source filter item, the icon").
 *
 *   - The filter item "Antigravity" comes from the registry, last (it
 *     registers after Codex), and choosing it sets the filter.
 *   - Antigravity has its own preset: an icon and a row color that no other
 *     source has, never the Desktop fallback.
 *
 * Each `it.fails` (comment "170 G4b coder") fails today for the reason in its
 * comment; the coder turns it into `it`.
 */
import { createElement } from 'react'
import { beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { REAL, serveApp } from '../sources/fakeRegistry'
import { ANTIGRAVITY, clearLocalStorage, importModule, setAntigravityRegistry } from './antigravityHelpers'

interface Preset {
  Icon: unknown
  label: string
  title: string
  groupBadge: boolean
  rowIconClass: string
}

type BadgeModule = { SOURCE_PRESETS: Record<string, Preset | undefined> }

const loadBadge = () => importModule<BadgeModule>('@/components/conversation/SourceBadge')
const OTHERS = REAL.filter((d) => d.id !== ANTIGRAVITY.id)

beforeAll(() => {
  // Radix Select needs these to open in jsdom.
  Element.prototype.hasPointerCapture = () => false
  Element.prototype.releasePointerCapture = () => {}
})

beforeEach(() => {
  clearLocalStorage()
  setAntigravityRegistry()
})

describe('SOURCE_PRESETS has an Antigravity entry', () => {
  // 170 G4b coder: SOURCE_PRESETS has no ANTIGRAVITY key today.
  it('SOURCE_PRESETS.ANTIGRAVITY exists, with "Antigravity" labels and no group badge', async () => {
    const { SOURCE_PRESETS } = await loadBadge()
    const preset = SOURCE_PRESETS.ANTIGRAVITY
    expect(preset).toBeDefined()
    expect(preset?.label).toBe('Antigravity')
    expect(preset?.title).toBe('Antigravity')
    expect(preset?.groupBadge).toBe(false)
  })

  // 170 G4b coder: SOURCE_PRESETS has no ANTIGRAVITY key today.
  it('the Antigravity icon and row color differ from every other preset', async () => {
    const { SOURCE_PRESETS } = await loadBadge()
    const own = SOURCE_PRESETS.ANTIGRAVITY
    expect(own).toBeDefined()
    for (const [id, other] of Object.entries(SOURCE_PRESETS)) {
      if (id === 'ANTIGRAVITY' || !other) continue
      expect(own?.Icon, `icon same as ${id}`).not.toBe(other.Icon)
      expect(own?.rowIconClass, `row color same as ${id}`).not.toBe(other.rowIconClass)
    }
  })
})

describe('Sidebar source filter: Antigravity', { timeout: 20_000 }, () => {
  async function renderSidebar(sourceFilter: string) {
    const { AppProviders } = await importModule<typeof import('../sources/harness')>('@/test/sources/harness')
    const { Sidebar } = await importModule<typeof import('@/components/layout/Sidebar')>('@/components/layout/Sidebar')
    serveApp({ sourceFilter, sidebarFiltersOpen: true })
    render(createElement(AppProviders, null, createElement(Sidebar)))
    return screen.findByTestId('source-filter-select')
  }

  async function openItems(trigger: HTMLElement) {
    await userEvent.setup().click(trigger)
    return screen.findAllByRole('option')
  }

  it('"Antigravity" is the last item, after every other registry source', async () => {
    const items = await openItems(await renderSidebar('all'))
    expect(items.map((o) => o.textContent)).toEqual(['All Agents', ...OTHERS.map((d) => d.label), 'Antigravity'])
  })

  it('choosing "Antigravity" sets the filter to it', async () => {
    const trigger = await renderSidebar('all')
    const item = (await openItems(trigger)).find((o) => o.textContent === 'Antigravity')
    expect(item).toBeDefined()
    await userEvent.setup().click(item as HTMLElement)
    await waitFor(() => expect(trigger.textContent).toBe('Antigravity'))
  })

  it('a saved Antigravity filter shows as "Antigravity"', async () => {
    const trigger = await renderSidebar('ANTIGRAVITY')
    expect(trigger.textContent).toBe('Antigravity')
  })

  // 170 G4b coder: with no preset the item falls back to the Desktop icon and color.
  it('the "Antigravity" item has its own icon, not the Desktop one', async () => {
    const items = await openItems(await renderSidebar('all'))
    const iconOf = (label: string) => {
      const cls = items.find((o) => o.textContent === label)?.querySelector('svg')?.getAttribute('class') ?? ''
      return cls.split(' ').find((c) => c.startsWith('lucide-') && c !== 'lucide-icon')
    }
    const own = iconOf('Antigravity')
    expect(own).toBeDefined()
    for (const d of OTHERS) expect(own, d.id).not.toBe(iconOf(d.label))
  })
})
