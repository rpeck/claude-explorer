# MCPB build contracts

Read this reference before changing the relevant subsystem. Paths in code spans are relative to the repository root unless stated otherwise. The always-loaded rules live in [AGENTS.md](../../AGENTS.md).

## MCPB bundle (Claude Desktop extension)

`scripts/build-mcpb.py` produces `dist/claude-explorer-${VERSION}.mcpb` —
the drag-drop Claude Desktop extension that wraps `mcp_server.server`'s
5 tools. Pipeline:

1. `scripts/mcpb_import_closure.py` walks the eager-import graph of
   `mcp_server.server` (skips function bodies — that's the supported
   escape hatch for lazy-importing heavy deps like `weasyprint` inside
   `create_pdf`).
2. Build script copies only the closed-over `.py` files into the
   bundle. It adds the modules of `DYNAMIC_IMPORT_MODULES`, which the MCP
   code imports inside a function, so the analyzer cannot see them:
   - `backend.cowork_reader`, `backend.summary_cache`, `backend.search_index`
   - `backend.cc_subagent_graph`, `backend.cc_subagent_enrich` (subagents)
   - `backend.cc_image_cache`, `backend.watcher_status` (images)

   A new import inside a function needs an entry there.
   `mcp_server/tests/test_subagent_compat.py` fails when one is missing.
   The Codex and Antigravity sources need none: the registry imports them eagerly.
3. Writes a stripped `pyproject.toml` with ONLY the deps the MCP
   path uses: the 5 that the analyzer finds (`fastmcp`, `pydantic`,
   `orjson`, `platformdirs`, `portalocker`; the last one is the archive
   lock), plus `zstandard>=0.23; python_version < '3.14'` by hand.
   `backend/codex/zstd.py` imports it inside a function (Python 3.14+
   uses `compression.zstd`), so the analyzer cannot see it, and
   `EXPECTED_EXTERNAL_DEPS` does not list it.
4. Writes `manifest.json` with `manifest_version: "0.4"` +
   `server.type: "uv"` — Claude Desktop ships Node but not Python,
   so UV resolves + installs on the user's machine on first launch.
5. Runs `mcpb pack` (`npm install -g @anthropic-ai/mcpb` if missing).

**Closure-canary invariant.** `mcp_server/tests/test_mcpb_closure.py`
fails the suite if a future PR pulls FastAPI / weasyprint / mitmproxy
/ watchdog into the MCP code path. If the canary fires, DO NOT loosen
the test — find the import and either move it inside a function body
(lazy) or remove it from the MCP code path. The bundle is supposed to
stay around ~500 KB; pulling in even one of those would balloon it
past 30 MB.

CI release wiring (`.github/workflows/release.yml` `build-mcpb` job)
runs the same script on every `v*` tag push and attaches the artifact
to the GitHub Release alongside the wheel.
