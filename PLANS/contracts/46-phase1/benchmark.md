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

Round 1 found the P2 detail too slow, so P1-34 fixed it, and round 2 measured the fix. Each round runs its versions on the same corpus, one after the other in each round. The order rotates, so the machine's load is the same for all.

- **Round 1:** `ec42543a` (the baseline), `d737cc0e` (main), `ca1e74be` (P1-31: the views read archive copies), `39b47a0f` (P1-33: nested agents).
- **Round 2:** `ec42543a`, `39b47a0f` (before the fix), `74283443` (P1-34: one read of a session file serves every view).
- **Date:** 2026-12-10. The same machine, macOS 27.2, Python 3.13.3, Playwright's Chromium headless.
- **Load average** before each of the 10 rounds. Round 1: 8.0, 6.8, 7.4, 6.2, 6.8, 6.8, 6.2, 6.3, 5.8, 5.2. Round 2: 7.7, 7.6, 7.9, 7.9, 7.9, 5.7, 4.9, 5.3, 4.9, 4.7.
- **Corpus:** 4,109 session files (4,020 list rows), 3,051 agent files, 6.25 GB (round 2: 4,112, 4,024, 3,053, and 6.26 GB). The session with the most agents has 341, and its own file is 350 MB.

### Budgets

| Budget (median / p90) | Baseline | Before the fix (P1-33) | P1-34 | Result |
|---|---|---|---|---|
| P1 list, cold | 496 / 523 ms | 404 / 424 ms | 398 / 413 ms | pass |
| P1 list, warm | 352 / 377 ms | 267 / 275 ms | 261 / 273 ms | pass |
| P1 `GET /api/conversations`, cold | 584 / 610 ms | 535 / 546 ms | 539 / 582 ms | pass |
| P1 `GET /api/conversations`, warm | 400 / 410 ms | 348 / 359 ms | 347 / 385 ms | pass |
| P3 list after a `LOGIC_VERSION` change | 3,338 / 3,366 ms | 3,354 / 3,546 ms | 3,338 / 3,492 ms | pass (0 % / +3.7 %) |
| P2 detail of the 341-agent session, cold, after a list | 1,199 / 1,407 ms | 1,841 / 1,929 ms | 1,283 / 1,367 ms | +7 % / -3 % |
| P2 the same, with no list before | 1,237 / 1,463 ms | 2,161 / 2,380 ms | 1,534 / 1,713 ms | **+24 % / +17 %** |
| P2 the same, warm | 41.6 / 46.0 ms | 62.7 / 70.4 ms | 38.0 / 42.5 ms | pass |
| P2 peak RSS of the detail process | 1,001 / 1,002 MB | 1,023 / 1,456 MB | 1,011 / 1,011 MB | pass (+1 %) |
| P2 no agent transcript read past its first user row | | | | pass (`test_subagent_perf.py`) |
| P4 Graph of 200 agents, browser (2026-12-02: 71 ms) | | 68 ms (main) | | pass |
| P5 elements in the tab; view switch (under 2,000; under 100 ms) | | 318; 15 ms (main) | | pass |

- **The plan gives P2 no number of its own,** so the result is the difference from the baseline on the same corpus.
- **The cold detail with no list before** is the one P2 number still well above the baseline. It happens only when the first request of a server is a detail, for example a bookmark. The call then also builds the list of all sessions for the fork links.
- **The list rows** are a second run at a steady load of 4.6 to 5.3 (list: 10 samples, `LOGIC_VERSION`: 6, route: 16), because other work disturbed rounds 1 to 5 of the main run. In the main run the order is the same: list cold 708 / 1,613 ms for the baseline, 497 / 994 ms for P1-34.
- **The RSS:** 20 of 20 P1-34 samples are between 1,010 and 1,014 MB. Before the fix, 8 of 20 were above 1,150 MB (up to 1,483), because the file was parsed twice.

### Round 2: the 341-agent session (median / p90, ms)

| | Live: `ec42543a` | P1-33 | P1-34 | Archive: `ec42543a` | P1-33 | P1-34 |
|---|---|---|---|---|---|---|
| Detail, cold (no list before) | 1,237 / 1,463 | 2,161 / 2,380 | 1,534 / 1,713 | 1,301 / 1,521 | 2,638 / 2,825 | 1,830 / 2,008 |
| Detail after a list, cold | 1,199 / 1,407 | 1,841 / 1,929 | 1,283 / 1,367 | 1,273 / 1,422 | 1,969 / 2,176 | 1,334 / 1,447 |
| Detail after a list, warm | 41.6 / 46.0 | 62.7 / 70.4 | 38.0 / 42.5 | 178.1 / 219.5 | 176.2 / 194.5 | 53.7 / 61.7 |
| First visit ever: the session | 1,203 / 1,335 | 1,840 / 1,974 | 1,315 / 1,470 | 1,267 / 1,357 | 1,968 / 2,078 | 1,350 / 1,495 |
| First visit ever: then an agent page | 31.7 / 34.4 | 1,644 / 1,732 | 192 / 211 | 104 / 125 | 1,705 / 1,802 | 167 / 182 |
| Agent page, cold, its session open | 30.1 / 34.3 | 1,067 / 1,144 | 156 / 193 | 54.7 / 61.4 | 1,213 / 1,352 | 125 / 138 |
| Agent page, cold, opened by its URL | 47.9 / 53.6 | 1,125 / 1,188 | 117 / 120 | 68.1 / 80.6 | 1,180 / 1,279 | 147 / 157 |
| Agent page, warm | 29.0 / 32.5 | 122.7 / 148.1 | 30.8 / 35.6 | 52.0 / 57.8 | 128.5 / 141.9 | 49.6 / 54.2 |

"First visit ever" has no stored graph and no stored facts of the session. The other cold rows have both, from an earlier process.

- **The answers did not change.** For all 133 listed sessions with agents, live and with an archive copy, the detail, the graph, the first page of steps, the agent page and `?resolve=` of up to three agents (315 in all), and the counts are equal to those of P1-33: 191,179 messages, 2,900 agents, 3,311 refs, 479 notices, 3,127 nodes, and 3,240 edges. Equal means the same JSON, without the `state` field, which changes with time.
- **In memory:** at most 32 MiB of facts (`_FACTS_MAX_BYTES`). Opening every session with agents reached the limit: 190 entries, 33.2 MB. The largest file's facts are 5.9 MB; the median of a session with agents is 5 KB.
- **In `summary_cache`:** opening every file would add 153 `facts` rows, 47.0 MB in all (median session: none, because its file is under 4 MB). A list with those rows present takes the same time (399 / 416 ms cold). Nothing removes the row of a deleted session until a `LOGIC_VERSION` change.

### The five versions (median / p90, ms)

The first four columns are round 1. The P1-34 column is round 2 (the list and route rows: its second run, live only).

"Live" has no archive copy, as the baseline of 2026-12-01. "Archive" has an archive copy of every session, made by the app's own sync: the state of a real install.

| Live | `ec42543a` | main | P1-31 | P1-33 | P1-34 |
|---|---|---|---|---|---|
| List, cold | 487.6 / 743.1 | 407.4 / 554.1 | 393.4 / 603.6 | 395.5 / 600.5 | 398 / 413 |
| List, warm | 336.8 / 361.6 | 273.0 / 287.6 | 265.6 / 290.5 | 262.0 / 300.0 | 261 / 273 |
| List, `LOGIC_VERSION` change | 3,425 / 3,511 | 3,464 / 3,559 | 3,479 / 3,518 | 3,453 / 3,595 | 3,338 / 3,492 |
| Route, cold | 529.8 / 565.9 | 519.9 / 614.5 | 498.3 / 668.9 | 502.8 / 660.4 | 539 / 582 |
| Route, warm | 377.4 / 402.0 | 344.6 / 387.4 | 345.8 / 371.6 | 347.8 / 377.0 | 347 / 385 |
| Detail, cold (no list before) | 1,247 / 1,357 | 2,095 / 2,316 | 2,072 / 2,252 | 2,106 / 2,296 | 1,534 / 1,713 |
| Detail, warm | 41.8 / 44.7 | 124.1 / 150.6 | 124.0 / 153.4 | 130.7 / 150.4 | 37.4 / 43.2 |
| Detail after a list, cold | 1,228 / 1,358 | 1,878 / 2,088 | 1,885 / 2,037 | 1,878 / 2,048 | 1,283 / 1,367 |
| Detail after a list, warm | 40.9 / 46.4 | 66.6 / 71.6 | 65.8 / 70.8 | 65.5 / 72.0 | 38.0 / 42.5 |
| Agent page, cold | 30.6 / 33.2 | 1,087 / 1,191 | 1,100 / 1,139 | 1,082 / 1,150 | 156 / 193 |
| Agent page, warm | 29.7 / 35.9 | 130.8 / 159.1 | 134.7 / 153.1 | 132.9 / 159.7 | 30.8 / 35.6 |
| Graph, built | | 624.3 / 696.1 | 621.4 / 681.5 | 615.9 / 667.3 | 45.2 / 48.8 |
| Graph, cached | | 27.1 / 30.7 | 28.0 / 30.4 | 27.3 / 30.3 | 14.7 / 18.4 |
| `?resolve=`, cold | | 554.9 / 584.5 | 543.6 / 593.7 | 554.6 / 569.2 | 55.2 / 60.0 |
| `?resolve=` of an agent with no place, cold | | 557.3 / 580.2 | 540.9 / 593.3 | 595.0 / 627.3 | 106 / 117 |
| Steps of the session, first page, cold | | 1,269 / 1,362 | 1,265 / 1,354 | 1,262 / 1,343 | 761 / 852 |

| Archive | `ec42543a` | main | P1-31 | P1-33 | P1-34 |
|---|---|---|---|---|---|
| List, cold | 840.2 / 1,486 | 667.2 / 877.0 | 664.5 / 888.3 | 678.3 / 889.3 | 728 / 966 |
| List, warm | 707.2 / 741.4 | 530.6 / 582.3 | 531.1 / 571.0 | 534.3 / 578.7 | 530 / 595 |
| Route, cold | 881.3 / 962.0 | 873.0 / 1,043 | 870.2 / 1,044 | 862.4 / 1,030 | 921 / 1,102 |
| Route, warm | 743.2 / 787.3 | 731.5 / 776.4 | 733.9 / 806.2 | 725.8 / 778.0 | 722 / 790 |
| Detail after a list, cold | 1,303 / 1,424 | 1,956 / 2,103 | 1,965 / 2,138 | 1,947 / 2,127 | 1,334 / 1,447 |
| Detail after a list, warm | 189.2 / 205.0 | 169.0 / 179.8 | 178.9 / 188.5 | 176.5 / 186.9 | 53.7 / 61.7 |
| Agent page, cold | 55.9 / 57.5 | 1,175 / 1,281 | 1,207 / 1,297 | 1,206 / 1,306 | 125 / 138 |
| Agent page, warm | 53.5 / 60.0 | 111.0 / 121.0 | 125.0 / 132.6 | 123.2 / 134.3 | 49.6 / 54.2 |
| Graph, cached | | 50.2 / 54.4 | 54.8 / 58.7 | 54.0 / 58.1 | 23.2 / 26.3 |
| `?resolve=` of an agent with no place, warm | | 52.9 / 59.3 | 126.2 / 153.6 | 121.0 / 149.9 | 29.8 / 35.4 |

- **The answers are complete:** every Phase 1 sample of round 1 had 4,020 rows, 2,897 agents in the badges, 341 agents and 420 refs in the detail, and 407 graph nodes.
- **P1-31 on a full archive copy:** the warm agent page takes 14 ms more (+13 %), and the cached graph 5 ms more (+9 %). Cold times grow 3 % or less. A warm `?resolve=` in one other session, the one with the most agents that has an unplaced one, goes from 53 to 126 ms.
- **P1-33:** resolving an agent with no place takes about 50 ms more. The first agent page of a session whose graph is not cached also builds the plain graph, so it reads the session file once more. The tables do not show that, because the graph was cached; P1-34 removes it.

### A typical session

The 350 MB session is the worst case. Of the 133 listed sessions with agents, the median file is 2.4 MB with 3 agents, and the p90 is 32 MB with 57 agents. 40 of them, evenly spaced by size, with one sample of each:

| First open after a list, ms (p50 / p75 / p90 / max) | `ec42543a` | main | P1-31 | P1-33 | P1-34 |
|---|---|---|---|---|---|
| Session, live | 50 / 104 / 412 / 1,969 | 103 / 264 / 635 / 3,090 | 97 / 238 / 645 / 2,979 | 98 / 207 / 578 / 3,138 | 63 / 126 / 422 / 1,919 |
| Agent page, live | 28 / 43 / 49 / 198 | 114 / 170 / 316 / 1,438 | 110 / 175 / 369 / 1,412 | 103 / 167 / 343 / 1,423 | 28 / 85 / 94 / 100 |
| Agent page, live, graph not cached (round 1 at load 16 to 30) | 29 / 44 / 46 / 114 | 109 / 168 / 310 / 1,397 | 110 / 169 / 309 / 1,418 | 130 / 221 / 523 / 2,128 | 31 / 106 / 114 / 128 |

The P1-34 column is round 2 (load 4 to 5). There, the baseline took 47 / 99 / 395 / 1,855 for the session and 25 / 39 / 41 / 85 for the agent page, and P1-33 took 118 / 192 / 476 / 2,048 for the agent page with no cached graph.

### Where the time went before P1-34 (cProfile, main, the 341-agent session)

- **The session, cold:** 0.66 of 2.8 s was `cc_subagent_graph._build`, which read and parsed the whole session file a second time.
- **The agent page, cold:** 1.3 of 1.5 s was two `_build` calls, each with a full read of the session file.
- **Warm:** each request listed all 4,109 session files twice to find one, about 50 ms each.

P1-34 removed all three.

### Where the time goes now (cProfile, P1-34)

- **The session, cold (2.0 s under the profiler):** 1.0 s reads and parses the session file, 0.8 s builds the detail and its JSON, and 0.11 s is the enrichment. The baseline does the first two too, so there is little left to win here.
- **The same, with no list before:** 0.67 s more, the list of every session that `store._links` needs for the fork links.
- **The agent page, cold (0.17 s):** 0.11 s is two `_build` calls (`_cc_node`, then `_enrich`), and 0.08 s in all is three `_scan` calls. `_scan` resolves the real path of every agent file of the session, and of every legacy agent file in its project folder.
- **Typical sessions:** the same `_scan` is why a quarter of the agent pages take 85 ms or more against 40. The slow ones are in project folders with 358 or 726 legacy agent files, and each page checks all of them three times (0.14 of 0.19 s).
- **The steps of the session (0.94 s):** they still read and parse the whole session file. The baseline has no steps.

**The most useful next change:** one `_scan` per agent page, and no real-path check of a plain file in the project folder itself. `cc_subagents._legacy_files` has that rule already (only a link needs `realpath`).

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
