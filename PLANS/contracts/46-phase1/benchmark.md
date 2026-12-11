# #46 Phase 1: P1-02 performance baseline

Later Phase 1 tasks must keep the list path within 5% of these numbers (plan §7, item 3): median and p90 of 10 runs.

## Setup

- **Machine:** Apple M3 Max, 14 cores, 96 GiB RAM, macOS 27.2.1.
- **Python:** 3.13.3 (the project venv).
- **Code:** `ec42543a` (origin/main), plus the script itself.
- **Date:** 2026-12-01.
- **Load average:** 6.10 before the run, 7.85 after it (the script's own worker processes add to it). Desktop apps were open; no other benchmark or test suite ran.

## Corpus

The real Claude Code corpus in `~/.claude/projects`, read in place. It was live: sessions grew during the run.

| Item | Value |
|---|---|
| Sessions | 3,976 |
| Agent files (user agents, both layouts) | 2,705 |
| Total bytes (sessions + agent files) | 5,909,636,619 (5.5 GiB) |
| Agent files of the largest session | 341 |

The plan names a 295-agent session. The session with the most agent files now has 341, so the detail numbers use that one.

## Results (10 runs, each sample in a fresh process)

| Measurement | Median | p90 |
|---|---|---|
| List, cold (new process, summary cache filled) | 629.6 ms | 655.3 ms |
| List, warm (second call, same process) | 365.2 ms | 379.5 ms |
| List, first call after a `LOGIC_VERSION` change (empty summary cache) | 3,467.1 ms | 3,554.3 ms |
| Detail of the 341-agent session, cold | 1,448.8 ms | 1,478.4 ms |
| Detail of the 341-agent session, warm | 46.9 ms | 49.9 ms |
| Peak RSS, list process | 101.6 MB | 102.8 MB |
| Peak RSS, detail process | 1,001.8 MB | 1,003.2 MB |

- **List** is `ConversationStore().list_conversations(source="CLAUDE_CODE")`, the store call of `GET /api/conversations`. It does not include the route's `ConversationListItem` projection or the HTTP layer.
- **Detail** is `ConversationStore().get_conversation_dict(uuid)`, the store call of `GET /api/conversations/{uuid}`, with `subagents_found`.
- **Cold** means a new process. The OS file cache stays warm.
- **Peak RSS** is the measuring process only. The summary-cache fill runs in a process pool, whose workers are not counted.

## Isolation and limits

- The script sets `HOME` to a scratch folder, so the app reads and writes no `~/.claude-explorer` file (config, machine keys, caches).
- The data dir is in the scratch folder, and with it the summary cache and the search index (`<data_dir>/../search-index.sqlite`).
- `CODEX_HOME` and `CLAUDE_DESKTOP_APP_DIR` point to empty folders. `CLAUDE_DIR` points to the real `~/.claude`.
- The data dir holds no archive copies. The real app also lists archived Claude Code copies from its data dir, so its list can be slower than this number.
- The search index in the scratch folder is empty. The detail path reads ticket fields from it, so the real app's detail can differ by that lookup.
- The output holds timings, counts, and sizes only: no ids, titles, or paths.

## Rerun

```bash
uv run python scripts/bench_subagents.py --runs 10 --scratch /private/tmp/claude-501/p102 --json
```

Check `uptime` first; wait while the load average is above 8. Compare medians and p90s with the table above, on the same machine.

## P4: the Graph (P1-19)

The render time of the Subagents Graph on synthetic data. The real-corpus check (the 295-agent session, the 426-call agent, the 14,485-call root) is P1-23's recheck.

- **Machine:** the Apple M3 Max above, macOS 27.2.1, Chromium from Playwright 1.64.1, headless.
- **Code:** `783d915d` plus the P1-19 change. **Date:** 2026-12-02.
- **Load average:** about 265 during the run (other test suites ran on the machine), so the numbers are an upper bound.
- **Data:** 200 agents in three levels (every 10th agent spawns the next nine), each with an outcome; the session root makes 201 nodes and 200 `spawned` edges. 200 agents is above the R18 limit of 50, so the page opens in the Tree.

| Measurement | Samples (ms) | Median |
|---|---|---|
| Browser: a click on "Graph" until 201 nodes are in the DOM and the next frame runs (5 runs, `e2e/subagents-graph.spec.ts`) | 68, 70, 71, 89, 152 | 71 ms |
| jsdom: `buildTreeModel` plus `layoutAgentGraph` (dagre) alone | 62.7 | — |
| jsdom: layout plus the first React render (`src/test/subagentsGraph/AgentGraph.p119.test.tsx`) | 321.6 | — |

- The limits hold: at most one scope shows its calls, one page of 50 calls, and never more than 200 call nodes (`MAX_STEP_NODES`). The Graph mounts one button per visible node, with no virtualization; 201 nodes take under 100 ms in the browser, so the R18 limit of 50 is a readability limit, not a speed limit.
- The numbers above are with Tool calls off. With Tool calls on, one page of calls (at most 50; never more than 200 call nodes) joins the dagre input, hung from its scope node; P1-23 rechecks that case on the 426-call agent and the 14,485-call root.

### Rerun

```bash
cd frontend
npx playwright test --project=chromium e2e/subagents-graph.spec.ts --workers=1 --reporter=line   # prints "P4 browser: ..."
npx vitest run src/test/subagentsGraph -t P4                                                    # prints "P4 jsdom: ..."
```

## P5: the list scope (P1-21)

The Subagents tab's list scope with 3,100 synthetic Claude Code sessions and "Last:" set to Forever, in the Tree and the Graph. The real-corpus recheck is P1-23's.

- **Machine:** the Apple M3 Max above, macOS 27.2.1, Chromium from Playwright 1.64.1, headless.
- **Code:** `702c2b43` plus the P1-21 change. **Date:** 2026-12-03.
- **Load average:** about 250 during the run (other test suites ran on the machine), so the numbers are an upper bound.
- **Data:** 3,100 sessions in 40 projects; every 5th has 3 subagents, every 50th 1 internal run. No session is expanded, and the run makes no graph request.

| Measurement | Tree | Graph |
|---|---|---|
| A click on the view until 50 session roots are drawn and the next frame runs (5 runs, ms) | 7, 22, 5, 6, 6 (median 6) | 8, 7, 20, 6, 13 (median 8) |
| Elements in the Subagents tab | 318 | 318 |
| Elements in the page (the sidebar list is virtualized) | 739 | 739 |

| Measurement | Value |
|---|---|
| A sidebar search keystroke ("parser", then "") until the list scope's totals change, next frame included (ms) | 41, 63 |
| JS heap after the run | 64.8 MiB |

- **Budgets** (a later run must meet them): at most 2,000 elements in the tab with no session expanded (the spec asserts it), and a median view switch under 100 ms. A page holds 50 roots whatever the list size, so the element count does not grow with the list.
- An expanded session adds its own Tree or Graph, under the P4 numbers and limits.

### Rerun

```bash
cd frontend
npx playwright test --project=chromium e2e/subagents-list-scope.spec.ts --workers=1 --reporter=line   # prints "P5 browser: ..."
```

## P1-23: the recheck of P1 to P5, M8, and K4

Four versions on the same corpus, one after the other in each round. The order rotates, so the machine's load is the same for all.

- **Versions:** `ec42543a` (the baseline), `d737cc0e` (main), `ca1e74be` (P1-31: the views read archive copies), `39b47a0f` (P1-33: nested agents).
- **Date:** 2026-12-10. The same machine, macOS 27.2, Python 3.13.3, Playwright's Chromium headless.
- **Load average** before each of the 10 rounds: 8.0, 6.8, 7.4, 6.2, 6.8, 6.8, 6.2, 6.3, 5.8, 5.2.
- **Corpus:** 4,109 session files (4,020 list rows), 3,051 agent files, 6.25 GB. The session with the most agents has 341, and its own file is 350 MB.

### Budgets

| Budget | Baseline (median / p90) | main (median / p90) | Result |
|---|---|---|---|
| P1 list, cold | 487.6 / 743.1 ms | 407.4 / 554.1 ms | pass |
| P1 list, warm | 336.8 / 361.6 ms | 273.0 / 287.6 ms | pass |
| P1 `GET /api/conversations`, cold | 529.8 / 565.9 ms | 519.9 / 614.5 ms | median pass, **p90 +8.6 %** (see below) |
| P1 `GET /api/conversations`, warm | 377.4 / 402.0 ms | 344.6 / 387.4 ms | pass |
| P3 list after a `LOGIC_VERSION` change | 3,425 / 3,511 ms | 3,464 / 3,559 ms | pass (+1.1 % / +1.4 %) |
| P2 detail of the 341-agent session, cold | 1,247 / 1,357 ms | 2,095 / 2,316 ms | **fail (+68 %)** |
| P2 the same, warm | 41.8 / 44.7 ms | 124.1 / 150.6 ms | **fail** |
| P2 peak RSS of the detail process | 1,001 / 1,002 MB | 1,003 / 1,422 MB | median pass, **p90 fail** |
| P2 no agent transcript read past its first user row | | | pass (`test_subagent_perf.py`) |
| P4 Graph of 200 agents, browser (2026-12-02: 71 ms) | | 68 ms | pass |
| P5 elements in the tab; view switch (under 2,000; under 100 ms) | | 318; 15 ms | pass |

- **The plan gives P2 no number of its own,** so "fail" means slower than the baseline on the same corpus.
- **The route's p90** comes from two slow samples in the first three rounds. A second run of 16 interleaved samples (load 23 to 27) gave 737 / 908 ms for the baseline and 682 / 852 ms for main, so main is not slower there.
- **The RSS p90:** 9 of the 30 Phase 1 samples peak at 1,270 to 1,480 MB; the baseline never does.

### The four versions (median / p90, ms)

"Live" has no archive copy, as the baseline of 2026-12-01. "Archive" has an archive copy of every session, made by the app's own sync: the state of a real install.

| Live | `ec42543a` | main | P1-31 | P1-33 |
|---|---|---|---|---|
| List, cold | 487.6 / 743.1 | 407.4 / 554.1 | 393.4 / 603.6 | 395.5 / 600.5 |
| List, warm | 336.8 / 361.6 | 273.0 / 287.6 | 265.6 / 290.5 | 262.0 / 300.0 |
| List, `LOGIC_VERSION` change | 3,425 / 3,511 | 3,464 / 3,559 | 3,479 / 3,518 | 3,453 / 3,595 |
| Route, cold | 529.8 / 565.9 | 519.9 / 614.5 | 498.3 / 668.9 | 502.8 / 660.4 |
| Route, warm | 377.4 / 402.0 | 344.6 / 387.4 | 345.8 / 371.6 | 347.8 / 377.0 |
| Detail, cold (no list before) | 1,247 / 1,357 | 2,095 / 2,316 | 2,072 / 2,252 | 2,106 / 2,296 |
| Detail, warm | 41.8 / 44.7 | 124.1 / 150.6 | 124.0 / 153.4 | 130.7 / 150.4 |
| Detail after a list, cold | 1,228 / 1,358 | 1,878 / 2,088 | 1,885 / 2,037 | 1,878 / 2,048 |
| Detail after a list, warm | 40.9 / 46.4 | 66.6 / 71.6 | 65.8 / 70.8 | 65.5 / 72.0 |
| Agent page, cold | 30.6 / 33.2 | 1,087 / 1,191 | 1,100 / 1,139 | 1,082 / 1,150 |
| Agent page, warm | 29.7 / 35.9 | 130.8 / 159.1 | 134.7 / 153.1 | 132.9 / 159.7 |
| Graph, built | | 624.3 / 696.1 | 621.4 / 681.5 | 615.9 / 667.3 |
| Graph, cached | | 27.1 / 30.7 | 28.0 / 30.4 | 27.3 / 30.3 |
| `?resolve=`, cold | | 554.9 / 584.5 | 543.6 / 593.7 | 554.6 / 569.2 |
| `?resolve=` of an agent with no place, cold | | 557.3 / 580.2 | 540.9 / 593.3 | 595.0 / 627.3 |
| Steps of the session, first page, cold | | 1,269 / 1,362 | 1,265 / 1,354 | 1,262 / 1,343 |

| Archive | `ec42543a` | main | P1-31 | P1-33 |
|---|---|---|---|---|
| List, cold | 840.2 / 1,486 | 667.2 / 877.0 | 664.5 / 888.3 | 678.3 / 889.3 |
| List, warm | 707.2 / 741.4 | 530.6 / 582.3 | 531.1 / 571.0 | 534.3 / 578.7 |
| Route, cold | 881.3 / 962.0 | 873.0 / 1,043 | 870.2 / 1,044 | 862.4 / 1,030 |
| Route, warm | 743.2 / 787.3 | 731.5 / 776.4 | 733.9 / 806.2 | 725.8 / 778.0 |
| Detail after a list, cold | 1,303 / 1,424 | 1,956 / 2,103 | 1,965 / 2,138 | 1,947 / 2,127 |
| Detail after a list, warm | 189.2 / 205.0 | 169.0 / 179.8 | 178.9 / 188.5 | 176.5 / 186.9 |
| Agent page, cold | 55.9 / 57.5 | 1,175 / 1,281 | 1,207 / 1,297 | 1,206 / 1,306 |
| Agent page, warm | 53.5 / 60.0 | 111.0 / 121.0 | 125.0 / 132.6 | 123.2 / 134.3 |
| Graph, cached | | 50.2 / 54.4 | 54.8 / 58.7 | 54.0 / 58.1 |
| `?resolve=` of an agent with no place, warm | | 52.9 / 59.3 | 126.2 / 153.6 | 121.0 / 149.9 |

- **The answers are complete:** every Phase 1 sample had 4,020 rows, 2,897 agents in the badges, 341 agents and 420 refs in the detail, and 407 graph nodes.
- **P1-31 on a full archive copy:** the warm agent page takes 14 ms more (+13 %), and the cached graph 5 ms more (+9 %). Cold times grow 3 % or less. A warm `?resolve=` in one other session, the one with the most agents that has an unplaced one, goes from 53 to 126 ms.
- **P1-33:** resolving an agent with no place takes about 50 ms more. The first agent page of a session whose graph is not cached also builds the plain graph, so it reads the session file once more. These tables do not show that, because the graph was cached.

### A typical session

The 350 MB session is the worst case. Of the 133 listed sessions with agents, the median file is 2.4 MB with 3 agents, and the p90 is 32 MB with 57 agents. 40 of them, evenly spaced by size, with one sample of each:

| First open after a list, ms (p50 / p75 / p90 / max) | `ec42543a` | main | P1-31 | P1-33 |
|---|---|---|---|---|
| Session, live | 50 / 104 / 412 / 1,969 | 103 / 264 / 635 / 3,090 | 97 / 238 / 645 / 2,979 | 98 / 207 / 578 / 3,138 |
| Agent page, live | 28 / 43 / 49 / 198 | 114 / 170 / 316 / 1,438 | 110 / 175 / 369 / 1,412 | 103 / 167 / 343 / 1,423 |
| Agent page, live, graph not cached (load 16 to 30) | 29 / 44 / 46 / 114 | 109 / 168 / 310 / 1,397 | 110 / 169 / 309 / 1,418 | 130 / 221 / 523 / 2,128 |

### Where the time goes (cProfile, main, the 341-agent session)

- **The session, cold (2.8 s under the profiler):** 1.13 s finds and parses the session file, 0.86 s builds the detail and its JSON, and 0.72 s is the enrichment. Of the enrichment, 0.66 s is `cc_subagent_graph._build`, which reads and parses the whole session file a second time (`_load`). A process that listed nothing before also builds the fork-link index from a full list (about 0.2 s).
- **The agent page, cold (1.5 s):** 1.3 s is two `_build` calls, one in `_cc_node` (the node) and one in `_enrich` (the refs). Each reads the whole session file. The agent's own transcript takes almost nothing.
- **Warm (0.16 s under the profiler):** `_claude_code_session_paths` and `_cc_session_files` list all 4,109 session files to find one, twice per request (about 50 ms each, and about twice that with an archive copy). `_scan` resolves the real path of each agent file (about 30 ms each).

**The most useful change:** keep the parsed `_Transcript` of a session file (its agent calls, results, and notices) in memory under the file's fingerprint. The detail, the graph, `?resolve=`, and the agent page then share one read. **The second:** find a session's files without listing every session.

### P4 and P5

- **P4** (load 7): 64, 64, 68, 70, 99 ms, median 68. jsdom: layout 35.0 ms, layout plus the first render 123.1 ms.
- **P5** (load 7): Tree 12 to 18 ms (median 15), Graph 8 to 15 ms (median 14); 318 elements in the tab, 739 in the page; a keystroke 33 and 25 ms; JS heap 61.0 MiB.
- **P4 with Tool calls on.** The browser draws one page of 50 calls whatever the total, so the number of agents decides the time, not the 426 or 14,485 calls. Synthetic, with a mocked page of a 14,485-call root (a one-time spec, not kept):

| Agents | Click on Graph, median | Tool calls on | "Earlier", median of 5 | Elements in the page |
|---|---|---|---|---|
| 60 | 22 ms | 246 ms | 174 ms | 1,513 |
| 200 | 71 ms | 320 ms | 295 ms | 3,781 |
| 400 | 138 ms | 531 ms | 483 ms | 7,021 |

### M8: the internal-runs toggle

Main, in a scratch index of the same corpus (load 18 to 27).

| Measurement | Off | On |
|---|---|---|
| Full build | 149.8 s | 161.8 s |
| Files / rows | 7,156 / 568,117 | 7,191 / 573,050 |
| Index size | 2,100.0 MB | 2,119.1 MB (+0.9 %) |
| First drift pass after the switch (3 runs) | 1.05, 1.12, 1.14 s | 1.32, 1.37, 1.75 s |
| A drift pass with nothing to do | 0.22 s | 0.22 s |

35 internal runs (30 compactions, 5 side questions) give 4,931 rows. The other 2 new rows are the corpus growing.

### K4: the counts

`count_subagents.py` equals the app's discovery for every Claude Code row, with the same counts before and after:

| Legacy | Current | Workflow | Compact | Side question | Unknown owner | Forks | Continued | isFork agents | Unknown layout |
|---|---|---|---|---|---|---|---|---|---|
| 1,478 | 1,300 | 273 | 30 | 5 | 0 | 0 | 3 | 14 | 0 |

- **The list's badges add up to 2,897 agents, not 3,051.** The other 154 belong to 77 session files that the list does not show: the reader finds no message of their own in 73, and no conversation in 4. The baseline lists the same 4,020 rows, so this is not new in Phase 1.
- Codex and Cowork were not counted (`~/.codex` and the Desktop folder stayed closed).

### Rerun

```bash
uv run python scripts/bench_subagents.py --runs 10 --archive --max-load 8 --scratch <folder> --json \
  --repo base=<worktree of ec42543a> --repo main=<this checkout>
```

`--archive` leaves a copy of the sessions in the scratch folder: delete the folder afterwards.
