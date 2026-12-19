/**
 * #170 G4b test helpers (PLANS/2026.12.16-antigravity-source.md; the G4 brief).
 *
 * This branch has no Antigravity descriptor in `sources.generated.json`; G4a
 * adds it. The tests put the brief's descriptor into the registry with
 * `setRegistry`, as the Codex tests did (`../codex/codexHelpers.ts`).
 * Synthetic data only.
 */
import { REAL, setRegistry, type Descriptor } from '../sources/fakeRegistry'
import { detail } from '../codex/codexHelpers'

export { clearLocalStorage, importModule } from '../codex/codexHelpers'

/** The descriptor of the G4 brief ("G4a: the backend adapter"). */
export const ANTIGRAVITY: Descriptor & { assistant_label: string } = {
  id: 'ANTIGRAVITY',
  label: 'Antigravity',
  short_label: 'Antigravity',
  chronological: true,
  has_projects: true,
  has_archive_state: false,
  has_organizations: false,
  refetchable: false,
  messages_change_in_place: true,
  assistant_label: 'Antigravity',
}

/** The real registry plus ANTIGRAVITY last (it registers after CODEX). */
export function setAntigravityRegistry(): void {
  setRegistry([...REAL.filter((d) => d.id !== ANTIGRAVITY.id).map((d) => ({ ...d })), { ...ANTIGRAVITY }])
}

export const CONVERSATION_ID = '7c1e2d3f-4a5b-4c6d-8e7f-90a1b2c3d4e5'
export const CLI_HOME_SHOWN = '~/.gemini/antigravity-cli'
export const CLI_HOME_ABS = '/home/fixture/.gemini/antigravity-cli'
export const DESKTOP_HOME_SHOWN = '~/.gemini/antigravity'
export const DESKTOP_HOME_ABS = '/home/fixture/.gemini/antigravity'
export const MODEL = 'gemini-4-neon-high'

/** A detail payload of an Antigravity CLI conversation; the G4a fields in the overrides. */
export function antigravityDetail(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return detail({
    uuid: CONVERSATION_ID,
    name: 'Plan the raised beds',
    source: 'ANTIGRAVITY',
    model: MODEL,
    project_path: '/home/fixture/garden',
    project_name: 'garden',
    file_path: `/data/antigravity/abc123def456/${CONVERSATION_ID}/transcript_full.jsonl`,
    source_name: 'Plan the raised beds',
    source_home: CLI_HOME_SHOWN,
    source_home_abs: CLI_HOME_ABS,
    source_interface: 'CLI',
    notices: [],
    parent_uuid: null,
    ...overrides,
  })
}
