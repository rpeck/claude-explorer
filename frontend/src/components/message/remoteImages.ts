/**
 * D1: remote images in sessions from other machines. UX.md → "Machines" →
 * "Remote images".
 *
 * A remote image loads when you view the session, so its server learns that
 * someone opened the session, and when. A session from another machine comes
 * from a bundle or the shared folder, and whoever wrote it can put a tracking
 * image there. This file holds the whole rule; every render site of a session
 * image asks `decideSessionImage` (or renders `<SessionImage>`), so no site
 * can drift.
 */

/** How one conversation view treats remote images.
 *  - `load`: a session from this machine; remote images load as before.
 *  - `no-referrer`: another machine, setting on; they load without a Referer.
 *  - `block`: another machine, setting off; a placeholder shows instead. */
export type RemoteImageMode = 'load' | 'no-referrer' | 'block'

/** The mode of a conversation. A conversation with no `machine_id` (Desktop,
 *  remote Cowork tasks, an archive with one machine) is from this machine.
 *  `thisMachineId` is `undefined` while GET /api/machines loads: the check
 *  fails closed, so no remote image loads before the answer arrives. */
export function remoteImageModeFor(
  machineId: string | null | undefined,
  thisMachineId: string | null | undefined,
  loadFromOtherMachines: boolean,
): RemoteImageMode {
  if (!machineId) return 'load'
  if (thisMachineId && machineId === thisMachineId) return 'load'
  return loadFromOtherMachines ? 'no-referrer' : 'block'
}

function pageOrigin(): string {
  return typeof window !== 'undefined' ? window.location.origin : 'http://localhost'
}

function parse(url: string, origin: string): URL | null {
  try {
    return new URL(url, origin)
  } catch {
    return null
  }
}

/** Schemes that may be an `<img>` source. Anything else (`javascript:`,
 *  `vbscript:`, `file:`, ...) never reaches the DOM. */
const IMAGE_PROTOCOLS = new Set(['http:', 'https:', 'data:', 'blob:'])

/** True for an http(s) URL whose origin is not this server's. `data:` URLs,
 *  relative URLs, and this server's own routes (`/api/cc-image?...`) are not
 *  remote. The URL parser strips tabs and newlines the same way the browser
 *  does, so `java\tscript:` cannot slip past. */
export function isRemoteImageUrl(url: string, origin: string = pageOrigin()): boolean {
  const u = parse(url, origin)
  if (!u || (u.protocol !== 'http:' && u.protocol !== 'https:')) return false
  return u.origin !== parse(origin, origin)?.origin
}

/** An http or https URL: the only kind the placeholder links to. */
export function isHttpUrl(url: string): boolean {
  const u = parse(url, pageOrigin())
  return !!u && (u.protocol === 'http:' || u.protocol === 'https:')
}

export type SessionImageDecision =
  | { kind: 'load'; src: string; referrerPolicy?: 'no-referrer' }
  | { kind: 'blocked'; url: string; host: string }
  | { kind: 'none' }

/** What a render site does with one image URL in one conversation view. */
export function decideSessionImage(
  url: string | null | undefined,
  mode: RemoteImageMode,
  origin: string = pageOrigin(),
): SessionImageDecision {
  if (!url) return { kind: 'none' }
  const u = parse(url, origin)
  if (!u || !IMAGE_PROTOCOLS.has(u.protocol)) return { kind: 'none' }
  if (!isRemoteImageUrl(url, origin)) return { kind: 'load', src: url }
  if (mode === 'block') return { kind: 'blocked', url, host: u.hostname }
  if (mode === 'no-referrer') return { kind: 'load', src: url, referrerPolicy: 'no-referrer' }
  return { kind: 'load', src: url }
}
