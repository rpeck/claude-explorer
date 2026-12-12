# Issue #46 Phase 1: the `/activity` URL grammar

- **Plan:** §4, with the binding changes §9 M4 (`scope` and `focus` apply only to `tab=subagents`) and U-h (the last tab used).
- **Owners:** P1-14 writes `frontend/src/lib/activityUrl.ts` (parse and build) and the toolbar button; P1-18 and P1-21 read `scope` and `focus`.

## 1. Parameters

| Parameter | Values | Applies to | Rule |
|---|---|---|---|
| `tab` | `messages`, `code_mode`, `subagents` | the page | Without `tab`, or with an unknown value, the page shows Messages. So every #91 link keeps working |
| `center` | a conversation uuid | every tab | The session scope. A Codex center on a child thread opens its root's graph with `focus=<child>`. Leaving the focus sets `center=<root>` and no `focus` |
| `scope` | `list` | `tab=subagents` only | Without `center`, or with `scope=list`, the Subagents tab shows the list scope. With `scope=list` the center stays, for "This session" |
| `focus` | an agent id, a workflow run id, a Codex thread uuid, a fork uuid, or a continued uuid (a `SubagentNode.id` or a `WorkflowNode.run_id`) | `tab=subagents` only | `scope=list` removes `focus`. A value must `fullmatch` its id pattern (§9 M7); else it is ignored |
| `project` or `path`, `q`, `title`, `filterMode`, `pin` | as in the sidebar | the list scope | Copied from `window.location` by every link into `/activity` |

- **M4:** on `tab=messages` and `tab=code_mode`, the page ignores `scope` and `focus`, and a tab change to them drops both from the URL.
- **The list scope with a hidden center:** when the sidebar's filters hide the center, the list scope shows the empty-state text ("This session is hidden by the Conversation List filters", ui-words.md) and no exception for the open conversation.

## 2. History

- A change of `tab`, `scope`, or `focus` on `/activity` pushes a history entry. Back, Forward, and reload restore the tab.
- A change of project or path replaces the entry.

## 3. The links into `/activity`

| Link | URL it builds |
|---|---|
| Conversation toolbar "Activity", on a session route | `/activity?center=<uuid>` plus `tab=<last tab used>` (U-h) plus the list parameters |
| Conversation toolbar "Activity", on an agent route | `/activity?tab=subagents&center=<uuid>&focus=<agentId>` plus the list parameters |
| Sidebar footer link | `/activity` (no center: the list scope) plus the list parameters |
| `PeerSessionsRow` | `/activity?center=<uuid>` plus the list parameters (Messages, as on `main`) |
| List badge (P1-20) | `/activity?tab=subagents&center=<uuid>` plus the list parameters |

- On `/projects/<slug>`, a link adds `project=<slug>` only when the slug supplied the filter.

## 4. The last tab used (U-h, choice C)

- The Activity page stores the tab that the user last opened in the preferences (`preferences.json`, through the preferences API), like the other settings.
- The toolbar button on a session route opens that tab. The first time (no stored value), it opens Messages.
- **A `tab=` in the URL wins:** a link that sets `tab` opens that tab, whatever the preference. Opening it still updates the stored last tab.
- On an agent transcript, the button always opens `tab=subagents` with `focus=<agentId>`.
- A stored value that is not a known tab counts as no value.

## 5. Examples

| URL | Shows |
|---|---|
| `/activity?center=11111111-1111-4111-8111-111111111111` | Messages tab, session scope |
| `/activity?tab=subagents&center=11111111-1111-4111-8111-111111111111&focus=a47f122549f03fce6` | Subagents tab, session scope, focused on the agent |
| `/activity?tab=subagents&center=11111111-1111-4111-8111-111111111111&scope=list` | Subagents tab, list scope; "This session" goes back to the center |
| `/activity?tab=subagents&project=parser&title=parse*&filterMode=glob` | Subagents tab, list scope of the filtered list |
| `/activity?tab=code_mode&center=11111111-1111-4111-8111-111111111111&focus=a47f122549f03fce6` | Code Mode tab; `focus` is ignored and dropped |
| `/activity?tab=nonsense&center=11111111-1111-4111-8111-111111111111` | Messages tab |
