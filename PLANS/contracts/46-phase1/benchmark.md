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
