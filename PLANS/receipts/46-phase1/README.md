# Receipts: issue #46 Phase 1, the subagent viewer

Raw material for the articles and announcements after the 1.3.0 release (old
plan §13, at `ff1a9422`). It is a list of facts with links. It tells no story.

## Reference points

| Item | Value |
|---|---|
| The release before the feature | v1.2.0 (2026-11-21) |
| `main` before Phase 1 | `9e6d9a55` (2026-11-29), the base of the plan; `ec42543a` (2026-12-01), the base of the benchmark |
| The release with the feature | v1.3.0. Not made on 2026-12-14 |
| Demo data | Synthetic: `backend/tests/fixtures/subagents_gen.py` and `subagents_e2e.py`. Revision: `162963ac` |

## Timeline

| Date | What | Where |
|---|---|---|
| 2026-10-23 | The first plan, with a council review | `ff1a9422`, `PLANS/2026.10.23-subagent-viewer-and-dag.md` |
| 2026-11-29 | The plan for `main`, the council review, the user's decisions | [The plan](../../2026.11.29-subagent-viewer-phase1-on-main.md), #127 |
| 2026-12-01 | The audit, the contract, the fixtures, the baseline, and the first readers | #128 to #137 |
| 2026-12-02 | The Claude Code graph, the archive fix, the agent block, Cowork, the Tree, and the agent page | #138 to #149 |
| 2026-12-03 | Forks, the badge, the Graph, and the routes | #150 to #155 |
| 2026-12-10 | Fork links, the list scope | #156, #157 |
| 2026-12-12 to 2026-12-14 | MCP, archive copies, end-to-end tests, CI time limits, versioned files, nested agents, speed | #158 to #164, #166 |

## Screenshots

All from synthetic fixtures, on the `pr-assets` branch
(`https://github.com/rpeck/claude-explorer/raw/pr-assets/<path>`).

| Feature | Before | After |
|---|---|---|
| The call to an agent | `pr-141/before-01-agent-calls.png` | `pr-141/after-01-agent-calls.png` |
| The "Subagent finished" card | `pr-141/before-02-finished-card.png` | `pr-141/after-02-finished-card.png` |
| The agent page | `pr-147/before-01-agent-route.png` | `pr-147/after-01-agent-route.png` |
| A ghost, an internal run | | `pr-147/after-03-ghost.png`, `pr-147/after-04-internal.png` |
| The Subagents tab, Tree | `pr-148/before-01-subagents-tab.png` | `pr-148/after-01-subagents-tab.png`, `pr-148/after-02-focus-chips.png` |
| The Graph | `pr-153/before-01-graph.png` | `pr-153/after-01-graph.png`, `pr-153/after-02-graph-calls.png` |
| The badge | `pr-152/before-01-list.png` | `pr-152/after-01-list.png` |
| Forks | `pr-156/before-01-codex.png` | `pr-156/after-01-codex.png`, `pr-156/after-02-cc-fork.png` |
| The list scope | `pr-157/before-01-list-scope.png` | `pr-157/after-01-list-scope.png`, `pr-157/after-02-expanded.png` |
| Nested agents (#163) | `pr-163/before-01-tree.png`, `pr-163/before-02-graph.png` | `pr-163/after-01-tree.png`, `pr-163/after-02-graph.png` |

- The "before" of each pull request is `main` at that time, not v1.2.0.
- Not made yet: screenshots of v1.2.0 and of the release candidate with one
  demo data set. #156 to #163 changed the pages after some of these pictures.

## Measurements

- The numbers, the machine, and the dates:
  [benchmark.md](../../contracts/46-phase1/benchmark.md).
- The counts of a real archive, checked with an independent script: the same
  file, "K4: the counts".

## Tests

- The plan's test ids: [task-tests.md](../../contracts/46-phase1/task-tests.md).
- The end-to-end tests run on any machine: `testing/playwright.md`.

## Rules

- The repository is public: no real session name, path, or text goes into a
  receipt. Do not use the screenshots of 2026-10-23, because they show real
  session names.
- Compare with another tool only with evidence of that day, with its version
  and source.
