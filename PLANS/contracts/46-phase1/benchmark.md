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
