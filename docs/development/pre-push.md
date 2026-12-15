# Pre-push checks and static-analysis reference

Read this reference before changing the relevant subsystem. Paths in code spans are relative to the repository root unless stated otherwise. The always-loaded rules live in [AGENTS.md](../../AGENTS.md).

## Static-analysis tooling

Three layers run alongside the manual pre-push checklist. Neither replaces it — they cover different failure modes (greps find leaked credentials; LLM/AST tools find logic bugs).

### React Doctor (`millionco/react-doctor`)

Oxlint-based AST scanner for React (~250 rules across architecture, state-and-effects, performance, a11y, correctness). Catches things `eslint-plugin-react-hooks` doesn't, e.g. inline `<Provider value={{...}}>` literals via `jsx-no-constructed-context-values` — directly relevant to the [performance rules](../../AGENTS.md) invariant #2.

Two npm scripts:

```bash
cd frontend
npm run lint:react        # full-codebase informational scan; never fails CI
npm run lint:react:diff   # pre-push gate: scan files changed vs main, fail on errors
```

**Baseline as of 2026-05-27**: 71/100, 346 issues (4 architecture errors + 2 state-and-effects errors + 340 warnings across a11y/perf/correctness). Do not block a push on pre-existing baseline. Pre-push gate is `lint:react:diff` — fails only if YOUR change introduces a new error.

Known gap: React Doctor does NOT catch [performance rules](../../AGENTS.md) invariant #1 (`useContext` of churning provider in list-rendered components). No public linter does — that one stays a human-review / postmortem rule.

### `security-guidance` plugin (Anthropic, user-scope; Claude Code only, optional)

Real-time `PreToolUse` hook that intercepts `Write`/`Edit`/`MultiEdit` and warns about `eval`, `pickle`, `dangerouslySetInnerHTML`, `child_process.exec`, GHA injection, command injection patterns. Free; runs at the harness level (~0 token cost). Installed via `claude plugin install security-guidance@claude-plugins-official`. Verify with `claude plugin list`.

If a hook fires during normal editing, READ the warning — don't paper over it with a config override. The hook fires on a curated list of known-bad patterns, not on style preferences.

### `/security-review` slash command (Claude Code only, optional)

Diff-based LLM security review of pending changes on the current branch. If you use another agent, any LLM security review of the diff serves the same purpose; the pre-push gate cares that one ran, not which. Same engine as the `anthropics/claude-code-security-review` GitHub Action. Covers SQLi, XSS, authn/authz, IDOR, SSRF, weak crypto, RCE/deserialization, hardcoded secrets, supply-chain. Manual invocation only — see the pre-push checklist.

## Pre-push checklist (runs before every push that affects the public repo)

Public-flip is a one-way door: once a commit is on `origin/main` and the repo is public, secrets, personal paths, and AI attribution become permanently public-cached (search-indexed, mirrored by archivers, scraped by training-data crawlers). Run this scan before pushing to a public repo. **Every step MUST return clean (or only known-OK matches the maintainer has eyeballed) before push.**

```bash
# 1. Secrets in unpushed commit diffs
git log -p origin/main..HEAD | grep -nE 'sk-ant-[A-Za-z0-9_-]{10,}|Bearer [A-Za-z0-9_.-]{20,}|"password"\s*:\s*"[^"]+"'

# 2. Personal /Users/<name>/ paths in committed files (excluding docs/PLANS)
git grep -nE '/Users/[a-zA-Z]+/|/home/[a-zA-Z]+/' -- ':!PLANS/' ':!*.md'

# 3. Real session keys / cookies in test fixtures (only "fake-test-key" literals should match)
git grep -nE 'sessionKey.{0,5}[A-Za-z0-9+/_-]{30,}' -- 'backend/tests/' 'fetcher/tests/'

# 4. AI attribution across ALL unpushed commits (NOT just the most recent — check the whole batch)
git log origin/main..HEAD --format='%H %B' | grep -inE 'co-authored-by:.*claude|🤖 generated'

# 5. Accidentally-tracked credential / cache / local files
git ls-files | grep -E '(^|/)\.env$|\.env\.[^.]+$|credentials\.json$|\.sqlite$|\.local$|\.local\.json$'

# 6. Real email addresses outside known-OK list
git grep -nE '[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}' -- ':!*.md' ':!PROCESS/' | \
  grep -v -E 'raymondpeckiii@gmail\.com|noreply@|@example\.(com|org)|user@host'

# 7. ~/.claude or /Users/rpeck/ in files shipped to PyPI sdist
uv build --sdist
mkdir -p /tmp/sdist-check && tar xzf dist/*.tar.gz -C /tmp/sdist-check
grep -rnE '/Users/rpeck|~/\.claude(?!-explorer)' /tmp/sdist-check | grep -v PKG-INFO  # PKG-INFO ~/.claude refs are legitimate README content
rm -rf /tmp/sdist-check

# 8. IP addresses outside known-OK list (127.0.0.1, RFC1918, link-local)
git grep -nE '\b([0-9]{1,3}\.){3}[0-9]{1,3}\b' -- ':!*.md' ':!PROCESS/' | \
  grep -v -E '127\.0\.0\.1|0\.0\.0\.0|169\.254\.|192\.168\.|10\.[0-9]+\.|255\.255'

# 9. Private-infra URLs (internal., grafana, slack channels, linear, etc.)
git grep -nE '(internal\.|\.local/|linear\.app/|slack\.com/archives|grafana\.|datadog\.)' -- ':!PROCESS/'

# 10. TODO/FIXME/XXX in user-facing code (samples below should be intentional documented tech debt only)
git grep -nE 'TODO|FIXME|XXX' -- 'frontend/src/' 'backend/' ':!**/tests/**'

# 11. React Doctor diff-gate — fails on NEW errors in files changed vs main
(cd frontend && npm run lint:react:diff)

# 12. LLM security review of the diff (e.g. /security-review in Claude Code, or your agent's equivalent)
#     /security-review

# 13. Article image/link formats must render on GitHub (co-equal surface with Medium)
#     Fails on Obsidian ![[...]] / [[...]] (literal text on GitHub), spaces or %20 in
#     local image/link paths (GitHub's blob renderer mangles %20), and referenced
#     images that aren't git-committed (404). Earned 2026-06-01 when a public push
#     shipped broken images on every Part 2 screenshot.
python3 scripts/check-article-formats.py
```

**Known-OK matches** (won't fail the scan but worth re-eyeballing):

- `fake-test-key` and `sk-ant-sid01-fake-test-key` in `backend/tests/`, `fetcher/tests/` — deliberate fake fixtures.
- `/Users/rpeck/` in test fixtures under `frontend/e2e/` — deliberate test data shape mirroring real CC session paths.
- `~/.claude` in `PKG-INFO` (README copy) and source code — describing the actual home-directory paths the app reads from.
- `claude-exporter` (the legacy pre-V1 name) in `.gitignore` (backwards-compat) and `PROCESS/a70251a5/outline.jsonl` (frozen historical conversation snapshots).
- `http://claude-explorer.local/` in `backend/export.py` — base URL for relative-resource resolution in PDF export; not a real infrastructure reference.

**Things this checklist does NOT cover** (and that you should still think about before flipping visibility):

- The `PROCESS/` directory exposes development-session conversation snapshots. Some maintainers want this; some don't. Decide before flip.
- The `.github/workflows/*.yml` reference org-scoped secrets (`PYPI_API_TOKEN`, OIDC trusted publishing config). On the public repo, these need to be configured under repo Settings → Secrets and variables → Actions BEFORE the first release workflow run.
