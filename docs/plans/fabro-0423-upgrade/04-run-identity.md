# 04 · The run's identity: `fabro-io run-id` and its callers

## Outcome

`fabro-io run-id` prints the run's ULID on 0.362 and on 0.423 (contract C2). Every hook that
records the run id calls it. `box-claim` and `box-guard` use the same rules internally. Marker
comments keep a real `run=<ULID>`, so the scheduler's pack and flaky accounting keeps matching
its runs.

## Why

On 0.423, `FABRO_RUN_ID` and the hook context's `run_id` are the string `petri` (F11). Five
background packages write `$FABRO_RUN_ID` into `/tmp/fabro/<kind>/run_id` for their marker
comment (`issue-precheck`, `context-pack`, `flaky-investigation`, `repo-orientation`,
`issue-sharpen`). `pack.py` and `flaky.py` read a succeeded run's outcome from the marker only
when the marker's `run=` equals the job's run. With `run=petri`, no marker matches.

## Read first

- `probe-report.md` U1 (task 01). It names the sources that work in a Docker sandbox and in the
  server container. **Do not start before it exists.**
- `ops/fabro-io/src/boxclaim.rs`: `resolve_run_id`, `RunIdSource`, and the summary line's
  `run=` field (task 12 of more-local-inference reads it).
- `ops/fabro-io/src/common.rs`: `hook_context`.
- The `*-run-id` hook blocks in the five `workflow.toml` files and the comment above them.
- `ops/scheduler/src/fabro_scheduler/pack.py`, `flaky.py`, `precheck.py`, `orientation.py`:
  the marker patterns.
- `AGENTS.md` *Deploying*, the D18 rule.

## Steps

1. **The resolver.** Add a `run-id` subcommand to `fabro-io`, in a new `runid.rs`. It applies
   C2's order. It accepts a value only when it is 26 characters of Crockford base32 (upper case,
   no `I`, `L`, `O`, `U`). It prints the first valid value and exits 0. It prints nothing and
   exits 0 when no source gives one, so a hook that calls it never fails a stage. With
   `--source`, it also prints the source's name on stderr.
2. **`box-claim` and `box-guard`.** Replace `resolve_run_id`'s body with a call into `runid.rs`.
   Keep `RunIdSource` and its summary-line tokens, and add one token per new source.
3. **Tests.** Unit tests for each source, including the value `petri`, an empty value, a
   lower-case ULID and a branch that is not `fabro/run/…`. Use the hook context fixtures from
   `fixtures/` (task 01).
4. **Deploy the binary first (D18).** Push `fabro-io`, then run `make deploy-images`, then
   confirm `fabro-io run-id` exists in each profile image (`docker run --rm <image> fabro-io
   run-id; echo $?`). Only then go to step 5.
5. **The hooks.** In each of the five `*-run-id` hooks, replace `printf '%s' "$FABRO_RUN_ID"`
   with `fabro-io run-id`. Keep the hook non-blocking, its `|| true` and its `exit 0`. Update
   the comment above it: the hook exists because a command node cannot see the run id, and on
   0.423 the hook context cannot either, so `fabro-io run-id` reads the sources of C2.
6. **Run branches, only if U1 requires them (approved, D11).** If task 01 found no working source in a sandbox
   with `[run.run_branch] enabled = false`, switch the five packages to `enabled = true` and
   `push = false`. The branch then carries the id. On 0.423 this adds one local checkpoint commit
   per stage (F20) and no push. Record the decision in this task's report and in
   `docs/agents/invariants-graph.md`.
7. **Graph check.** Add a rule to `check-graph-invariants.py` that fails any hook or command
   script that reads `$FABRO_RUN_ID` directly. The resolver is the one reader.

## Verify

- `cargo test` in `ops/fabro-io` passes. `make check` passes.
- On 0.362 (production, after the images deploy): the next `issue-precheck` marker comment
  carries a real `run=<ULID>`. Read it with `gh issue view`.
- On the scratch server: a P1-style probe with the five hook lines prints a real ULID for each
  configuration that the report covers.

## Acceptance criteria

- `grep -rn 'FABRO_RUN_ID' .fabro/workflows/` matches only comments.
- The images carry `run-id` before any hook line calls it. The commit order in `git log` shows
  it.

## Report
