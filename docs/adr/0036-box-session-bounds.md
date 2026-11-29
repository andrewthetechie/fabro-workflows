# Box sessions end on a soft deadline, and the plan splits a Task by its test count

**Status:** accepted (2026-11-29, issues #96, #97, #98). The operator asked for both fixes to keep
the work on the box, and for the plan to split an oversized Task rather than measure it in shadow.

A box session that is not converging is bounded only by its node's wall-clock timeout, which fires
after the loss is complete and keeps nothing the session found. Two shapes cost the most:

- **Reviewers that reason past their budget** (#94, #97). From 2026-11-17 to 11-29, 40 of 472 box
  `plan_review`, `local_standards` and `local_spec` sessions timed out, and every one lost its whole
  review. Those that submitted did so at p95 29.2 to 30.7 minutes. A `stage-end` re-run (#93) is a
  full-length session too: in `01M889QH` the re-run of `local_standards` and its retry reasoned 151k
  and 153k tokens each to the 60m timeout, two hours with no result.
- **Oversized Tasks** (#96, #98). The same run's Task `t4`, "Port the 22 TestBlockedTimeLifecycle
  functions", took 120 lost minutes and 92 more. By files (1), acceptance statements (2) and plan
  steps (3) it was the smallest Task in its plan.

## D1. A soft deadline on the box reviewers and planners

`fabro-io deadline` (0.11.0) is a blocking `pre_tool_use` hook, `io-deadline`. Once the attempt has
run MIN minutes (`stage.json`'s `started`, rewritten on every attempt), every tool but `submit` and
`inputs` is refused, and the model reads *Time is up: ... Call submit now with what you have already
shown*. The minutes are on the hook line, so no manifest field and no `min_binary` change: an older
image exits 64 and the wrapper proceeds. R20 holds the hook: box agent stages only, each MIN at least
10 minutes under its node's timeout, the matcher exactly the listed nodes.

| Package | Stage | MIN / re-run | Timeout |
|---|---|---|---|
| both | `plan_review` | 30 / 15 | 40m |
| both | `local_standards` | 30 / 15 | 45m (was 60m) |
| both | `local_spec` | 30 / 15 | 40m |
| `ralph-v2` | `task_refute` | 30 / 15 | 45m |
| `ralph-v2` | `task_review` | 25 / 12 | 40m |
| `ralph-v2` | `task_plan` | 20 / 10 | 30m |

Rejected:

- **A lower `reasoning_effort`.** It is already `medium`, and the spiralling sessions still made
  3.8k to 18.5k reasoning tokens a call. It slows a spiral without ending it.
- **A tool-call budget alone.** It is in every prompt since #94, and most timeouts after it were
  under their call count with over 100k reasoning tokens.
- **A per-call token cap (`max_tokens`).** The losses are aggregate: 75 calls at 2k each, not one
  long call. A cap that cut a call short would also risk a malformed tool call, which is #93.
- **A shorter timeout.** It fires after the loss, and a cap under the slow-but-good sessions (p99
  36.6 to 40.0 minutes) kills them too.
- **A hosted fallback for the local reviewers.** It moves work off the box; `ralph-v2`'s Task
  reviewers keep the twins they already had.

## D2. A `stage-end` re-run gets half the minutes

A re-run recovers a result a malformed call lost. It is recognised by `stage-end`'s own
`.io/stage-end/<node>.tries` counter, and gets RERUN_MIN. Re-runs that submitted took a median 9.6
minutes.

## D3. The retries stay

`max_retries=1` stays on the local reviewers and `plan_review`: of the retries after a timeout,
`plan_review` 16 of 20, `local_standards` 4 of 7 and `local_spec` 4 of 6 submitted. With the deadline
a timeout needs a session that never calls a tool in its last 10 to 15 minutes.

## D4. The planner counts tests, and the plan review splits

Every Task in `task_list` declares `tests`, the number of test functions it writes or ports. The
limit is 8 a Task. `plan_gate` writes `plan_size.json` with the Tasks over it, among the eight the
run works. `plan_review_gate` sends them back in the plan's one repair turn, as `SIZE-<id>` findings
that only a split resolves, beside the reviewer's own errors; the second review then reads the split
plan. The plan reviewer also sees `tests`, and an undercount is its existing *test count that is
off* error.

It is enforcing from the start, not shadow as #98 proposed: the operator's call. It is bounded by
the one repair turn: a plan still over the limit on the second review goes on as written, recorded.
A split that pushes the list past eight sends the last Tasks to the Remainder.

The evidence for the test count is in `docs/box-session-bounds/baseline-2026-11-29.md`. Over 879
plan Tasks from 2026-10-30 to 11-29, a Task's `iterate_t1` minutes correlate weakly with its files
(Spearman 0.20), acceptance statements (0.14) and context length (0.28). The 40 plan Tasks whose
title ports or moves tests took a median 57.1 minutes, and 16 of them (40%) passed 60, against 11%
of plan Tasks overall. The 8 whose title states a test count took a median 67.0.

Rejected: a size heuristic over files, acceptance or plan steps (the correlations above, and run
`01M889QH`), a time estimate from the planner (no model of the box's speed to check it against),
and a second repair turn of its own (a plan gets one). Post-PR CI Tasks (`ci<N>`) are the slowest
kind (p50 41.3 minutes, 30% over 60) and the plan cannot split them; they are out of scope here.

## D5. No deadline on `iterate_t1`

An Iteration cut off by a deadline submits `progress`, which is a miss, and two misses move the Task
to a hosted rung. Today a timed-out attempt's retry stays on the box and works from the same tree.
The Task size in D4 is the bound on the Iteration instead.

## Measuring

Read after about 100 box reviewer sessions dispatched after the deploy:

- Timeouts per stage against the table in D1's preamble (40 of 472 before).
- Sessions the deadline cut (a tool result starting *Time is up*), and whether each then submitted.
- Findings and errors per review, against #94's baseline: a deadline that cuts real findings shows
  as fewer errors per review in sessions that ran long.
- `plan_oversized` per run, the repair share, and `iterate_t1` minutes per Task before and after.
