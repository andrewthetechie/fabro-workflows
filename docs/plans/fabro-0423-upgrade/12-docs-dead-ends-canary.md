# 12 · Documentation, the dead-end re-check, and the canary watch

## Outcome

The repository describes 0.423. The ten dead ends are re-checked against the 0.423 source. The
canary runs passed, so auto-merge and the background lane are on again. The deployment log has its
entry. The scratch server is gone.

## Read first

The overview: the definition of done, D5–D8. Every task report in this folder.

## Part A: `AGENTS.md`

- The opening paragraph of *Writing, changing, or diagnosing a workflow*: Petri's
  `crates/attractor/FORMAT.md` is the language reference on 0.423, beside the `/fabro-workflow`
  skill (F1).
- *Validating*: C6, and "there is no `fabro parse`". The baseline table from task 11.
- *The server*: `fabro events -p` shows the Petri stream, and its edge lines read
  `<from> → <to> continue [when <condition>]`. The `/runs/{id}/events` cursor is `after`.
- *Layout*: the `shared/` copies (task 02).
- *Deploying*: the upgrade line names `docs/plans/fabro-0423-upgrade/` beside
  `docs/fabro-upgrade/`.

## Part B: `docs/agents/`

Update each file that a task touched: `invariants-graph.md` (imports, stage-end self-edges, run
identity, hook events and their 0.423 mapping, the 500-firing budget, unknown attributes),
`invariants-host.md` (the overlay rewrites, the vault, run identity in host hooks),
`invariants-mcp.md`, `validating.md`, `server.md`, `deploying.md`. Each fact goes in one file
only. The others link to it.

## Part C: `skills/`

- `skills/factory-ops/SKILL.md`: the raw recipes (task 07).
- The `/fabro-workflow` skill lives outside this repository (`~/.claude/skills/fabro-workflow`).
  Do not edit it. Its update is separate work (D13). Write the differences that matter to this
  factory into `docs/agents/invariants-graph.md`, and list them in the report as input for that
  work.

## Part D: `docs/research_improvements/04-confirmed-dead-ends.md` on 0.423

For each of the ten entries, add a `**0.423 (<date>):**` line with the file and line in the 0.423
fabro source or the Petri source (`aaa924f`), as the 0.362 lines did. Expected results, to check
and not to copy:

| # | Entry | Expected on 0.423 |
|---|---|---|
| 1 | Discord as an HTTP hook | still holds: the HTTP executor posts the context JSON (`steps/src/hooks/executors.rs`) |
| 2 | `[run.notifications]` for Discord | re-check `run.rs` for providers other than `slack` |
| 3 | `fabro_tools` for the review bridge | re-check. `[run.agent] fabro_tools` is a platform section (`crates/fabro/FORMAT.md`, "other sections"). |
| 4 | The automation `description` hack | re-check `struct Automation` |
| 5 | A wait node instead of polling | still holds: `attractor/wait` sleeps and only stops on a cancel |
| 6 | `import=` per reviewer pair | still holds: the boundary rules are fabro's (`FORMAT.md`, "Imports"). Add the C3 copies. |
| 7 | `FABRO_RUN_ID` in commands | **worse**: hooks get `petri` too (F11). Point to C2. |
| 8 | `[[run.prepare.steps]]` | moot: `run.prepare` is removed (0.396) |
| 9 | Built-in PR creation | re-check `[run.pull_request]` |
| 10 | Skip empty checkpoint commits | still holds (F20) |

Add an eleventh entry for F22 (agent permission levels cannot be used while MCP tools need
`full`).

## Part E: the roadmap and the index

- `docs/factory-roadmap/B8-fabro-upgrades.md`: step 2 applied, with the date and this folder.
- `docs/README.md`: this folder's row says **Live**, with the cutover date.

## Part F: the canary watch (host and GitHub)

Watch until each item below holds, for at most seven days:

- On each coder box, the first two `ralph` or `backlog` runs, and one `ralph-v2` run, reach
  `open_pr` or a legitimate block, with no failure that this upgrade caused. Compare each run's
  route with a 0.362 run of the same package (`get_run_routing`).
- One `pr-review` run and one `dependabot` run finish their merge phase. The fast lane's queue
  mode ran once, if a `fast-path` issue exists.
- A #93 re-run fired on a real stage, or a forced probe on the scratch server proved it (task 03).
- The scheduler's summary of each canary is `ok`. The scorecard, the calibration report and the
  `measure` endpoint show 0.423 runs.
- The Discord notices arrived with links and enrichment.
- Auto-merge stayed on (D5). Confirm that at least one PR auto-merged on 0.423, and that its
  merge gate read the same checks as on 0.362. Then set the background lane on again (D8), and
  confirm one run of each enabled kind.

For any failure, decide: a fix forward (record it in the overview's findings and in this report)
or the reversal runbook (D2).

## Part G: close out

- `docker compose -p fabro-scratch-0423 down -v`, and remove `~/fabro-scratch-0423/`.
- Append a dated section to `~/.fabro-deploy/docs/FABRO-DEPLOYMENT-LOG.md` on the Mac: what was
  done, the cutover moment, the cancelled runs, the canaries, the forward fixes.
- Update `upstream-bugs.md` with anything the canaries found that is fabro's, for the
  operator's review. Do not file anything (D6).

## Acceptance criteria

- Every item of the overview's definition of done holds.
- `docs/README.md` says **Live**.

## Report
