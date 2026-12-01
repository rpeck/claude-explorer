# Issue #46 Phase 1: tasks and their tests

- **Sources:** plan §3 (tasks), §5 (new tests), §9 (binding changes). Test ids A1 to K5 are the 78 tests of `ff1a9422:PLANS/2026.10.24-subagent-viewer-test-cases.md`.
- **Legend:** N = new test; A = adapted test. A test that fails today is a strict xfail (pytest) or `it.fails` (vitest) with the reason of its task, for example "46 P1-01".

| Task | Kind | Tests | Depends on |
|---|---|---|---|
| P1-00 call-site audit, Cowork, fork records | B+F, single | none (findings: owners, Codex `source.subagent` kinds, the Claude Code fork record, Cowork layout, workflow id uniqueness M6, internal-run index cost M8) | none |
| P1-01 contract package | B+F | delivery 1: `backend/tests/test_46_contract_models.py`, `frontend/src/test/subagents/contractTypes.test.ts` (N: models.md examples validate, bad `kind` and edge kind rejected, old fields and defaults kept, today's goldens byte-identical); delivery 2: fixture manifests | none (delivery 2: P1-03) |
| P1-02 baseline | B, single | none (median and p90 of 10 runs) | none |
| P1-03 fixtures | B, testing | the fixture-validation test; P1-03b: fork fixtures, the Codex fixture with fork and spawn evidence (H5) | P1-03b: P1-00 |
| P1-04 count script | B | K4, FX1 part (A) | P1-03 |
| P1-05 Claude Code membership | B | A1 A, A2 A, A3 A, A4 A (reverses `test_internal_runs_are_excluded`), A10 A (sidecar), D4 A (discovery), IR1, WS1; symlinked meta (M7) | P1-00, P1-01, P1-03 |
| P1-06 archive copy | B | AR1, AR2 (its "two runs apart" clause is a guard, not failing-first, M6), AR3 (also symlinked meta and journal), AR4 | P1-05 |
| P1-07 notification parser | B | E3 A (parser), E4 N | P1-00, P1-01 |
| P1-08 Claude Code linkage | B | A5 to A9 N, A10 N (graph), A11 N (graph), A12 N (ownership), A13 N, A14 N, B1 to B5 N, IR2 | P1-05, P1-07 |
| P1-09 Codex subagent graph | B | CX1, CX2, CX4 (counts); `test_codex_history_links.py` stays green | P1-00, P1-01, P1-03 |
| P1-27 forks and continuations | B | FK1 to FK4; the `continued` node and edge (Q2) | P1-08, P1-09 |
| P1-29 fork evidence in the detail | B | FK1 and FK2 detail parts; a detail never scans all sessions | P1-27, P1-10 |
| P1-10 cache and list path | B | C1, C2, C4, C5 N; D6 A; A4 A (count); CX4 (wire) | P1-02, P1-05, P1-09 (P1-08 for the evidence cache) |
| P1-11 steps extractor | B | F1 to F6 N, B6 N, A11 N (steps), A12 N, CX7 | P1-05, P1-08, P1-09 |
| P1-12 enrichment | B | E1 A (`peer_ref` coexists), E2 N, E3 A (wiring), B1/B2/B4 N (refs), C3 N, C7 N, CX5 | P1-07 to P1-10 |
| P1-13 endpoints (and `routers/export.py`, M5) | B | D1 A, D2 N, D3 A, D4 A, D5 N, A7 N (resolve), A10 N (route), A11 N (route), C6 A, IR3, CX3 | P1-11, P1-12 |
| P1-28a toggle: reader, index, query filter | B+F | IR4 A, IR6, IR7; a test that alternates old and new drift passes (H2) | P1-06, P1-05 |
| P1-28b toggle: MCP | B | `get_session_outline` `internal_runs`, `get_messages`, `export_session`, `list_sessions`, with the toggle off and on (H4) | P1-13 |
| P1-14 Activity wiring | F | AT1, AT2, AT4 | P1-00, P1-01, P1-03 |
| P1-15 shared list view (and the search provider, H6) | F | G12 A; AT2 typed-search case | P1-00, P1-14 (`Sidebar.tsx`) |
| P1-16 agent block and notification card | F | G1 N (block), G9 N (blocks), G11 N, H1/H2 unit parts | P1-14 |
| P1-17 agent route view (replaces the `CodexHistoryLinks` rows, H7) | F | H3 unit parts (A), FK5 | P1-14 |
| P1-18 Subagents tab and Tree | F | G1 N, G3 A, G6 N, G7 N, G9 N (Tree), G10 A, AT3, IR5, FK6 (Tree) | P1-14 |
| P1-19 Graph | F | G2, G4, G5, G8 N; G9 N (Graph); P4; FK6 (Graph) | P1-18 |
| P1-20 badge | F | H4 unit part (A) | P1-15 |
| P1-21 list scope | F | G13 A, G9 N (rows), AT5, P5 | P1-10, P1-15, P1-18, P1-19 |
| P1-22 end-to-end | F, testing | H1 N, H2 A, H3 A, H4 A, H5 A, H6 A, H7 A, H8 A, H9 N, H11 A, CX6, AT1, AT2, FK7 | every implementation task |
| P1-23 performance and corpus | B, testing | P1 to P3 N; P4, P5 rechecked; K4 A (corpus); the first drift pass and index size with the toggle on (M8) | P1-02, P1-04, P1-10, P1-12, P1-13 |
| P1-24 compatibility (and the MCPB entries, H3) | B, testing | K1 A (v1.2.0 wheel, M2), K2 A (byte-identical with `9e6d9a55`), K3 A, D7 N, H10 A, IR4; MCPB closure test and bundle smoke test, toggle off and on | P1-12, P1-13, P1-28a, P1-28b |
| P1-25 documents | single | none | P1-16 to P1-21, P1-23, P1-27, P1-28 |
| P1-26 release gate | none | the full suites, a manual check, K5 | P1-22 to P1-25 |

**Dropped clauses (no test is dropped whole):** H5 (toggle visibility, `?panel=agents`); H11 (sidebar "Activity" button, "Activity for this list"); H4 and H7 (`panel` flags); G10 (the tab as a preference: the tab is in the URL; U-h keeps only the last tab for the toolbar button).
