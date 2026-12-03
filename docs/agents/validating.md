# Validating: why each gate exists

The commands are in `AGENTS.md`, *Validating*. This file is the reasoning behind them: what
each gate covers, what it misses, and why the warnings are deliberate.

There is no `fabro` binary on this Mac, and the host CLI resolves `@prompts`
differently from the server, so graphs are validated in the container.

## Baselines and the deliberate warnings

Each package's node and edge count is the `BASELINE` table in `ops/check-host.sh`, the one
place it lives (fabro 0.362.0-nightly.0). A commit that adds or removes a node or an edge
updates its row; `make check-host` fails until the count matches. `IssueTriage` and
`ArchReview` both include the 13 nodes of `_shared/triage/`; `Backlog`, `PrReview` and
`Dependabot` include the ~25 nodes of `_shared/review-merge/`, which `fabro validate` splices
in. `fabro parse` shows the unexpanded placeholder instead, so node counts only match after
validate.

`make check-host` checks the counts and `Validation: OK`, not the warnings. Every warning is an
input left unbound in `[run.inputs]` on purpose:

| Package | Expected warning | Folded into it |
|---|---|---|
| `backlog` | `issue_number` unbound in `claim` | `coder_pool` |
| `ralph`, `ralph-v2` | `issue_number` unbound in `claim` | `coder_pool` |
| `pr-review` | `pr_number` unbound in `validate_input`; `coder_pool` unbound in `claim` | `auto_merge` (in the first) |
| `box-noop`, `repo-orientation` | `coder_pool` unbound in `claim` | |
| `issue-precheck`, `context-pack`, `flaky-investigation` | `coder_pool` unbound in `claim` | `issue_number` |
| `precheck-calibration` | `coder_pool` unbound in `claim` | `issue_number`, `at` |
| `issue-sharpen` | `coder_pool` unbound in `claim` | `issue_number`, `model_pool` |
| `issue-triage`, `arch-review`, `dependabot`, `merge-queue`, `scout` | none | |

fabro emits one undefined-input diagnostic per node **attribute**, so a second unbound input in
the same attribute is folded into the first. Supplying the input at fire time does not silence
it: `pr_number` is supplied that way and still warns. To prove a folded input exists, validate
a scratch copy with the first one literalised: it then warns about the second.

**Never bind one of these inputs.** `issue_number` and `pr_number` are the fail-closed inputs of
draft 10: binding `[run.inputs] pr_number` would silence the warning and let a run fired with no
input review PR #1 instead of failing at admission. `coder_pool` and `model_pool` name the box
the fire holds, and the claim's box file must not default to one (more-local-inference C2, C4):
bound, they pin every hand-fired run to one slot and let a fire without one claim nothing.

## What the offline gates cover

`fabro validate` does NOT catch a routing-schema mismatch on a command node, in
either direction, and both fail only at runtime. `ops/check-graph-invariants.py` (R8)
checks it offline, in `make check`: a node that declares `output_schema="routing"` and
prints no routing object fails deterministically with no retry, which cost run
`01M2R057XAWN8ZG0A7ZV7YPJXK` at `pr_handoff` with the PR already open.

`ops/check-graph-invariants.py` (ADR 0019) reads every package's graph and the two `_shared/`
phases with its own stdlib reader, splices the imports and checks R1-R21 offline, in `make
check`; its module docstring says what each rule holds, and each rule's docstring names its row
in `docs/agents/invariants-*.md`. `make check-host` proves that its reader agrees with `fabro
parse` on all eighteen files. It does not run a script, judge a prompt, or check the rows of the
invariants files that carry no `Checked by` line; those still need a run or a review.

`skills/setup-repo-for-factory/tests` runs in both `make check` and `make check-fast`. Its rule tests use a frozen fixture, so onboarding a repository cannot fail its own push; its edit tests apply every registration edit to copies of the real `ops/` files, and its catalog test reads the graphs and the scheduler. It fails when an edit's anchor has moved or a fixed label is missing from `data/labels.toml`. It runs no onboarding step against GitHub or the host.

The Agent profile (ADR 0017) is checked the same way, against the tracked template — and
in `make verify-host`, against the live overlay.

The Stage manifest (ADR 0016) is generated, never hand-edited. `fabro validate`
is blind to a manifest that has drifted from `_io/manifest.json`, so a pre-push
check regenerates it in memory and fails on any drift or contract break.

It also fails when a stage id is not an agent node, when an `imports` entry names a
node that is not in the graph, when a live stage's prompt names one of its Sealed
paths, and when a stage that is not yet live names a `/tmp/fabro/` path outside its
inputs/output/`also`. Python 3.11+ (macOS ships 3.9, which the `tomllib` check below
also needs). The schema side is checked in Rust: `cargo test` in `ops/fabro-io/`
compiles every `_io/schemas/*.schema.json` under draft 2020-12. The manifest is JSON
inside a TOML literal, so it needs no escaping — `check` also fails if it ever
contains `'''`.

The factory MCP server (ADR 0035) is gated twice in `make check`, on the same two
patterns. `python3.11 ops/factory-mcp/catalogue.py check` regenerates `catalogue.json`
in memory and fails on drift from its four sources (`packages.toml`, `labels.toml`,
`CONTEXT.md`, `docs/adr/`) or on a package directory with no row — the Stage-manifest
gate's shape, for the same reason: the crate embeds the file, so a source change that
skipped `generate` would ship a stale `get_factory_map`. It checks presence and
derivation, not truth: nothing reads the hand-written `does` and `fired_by` prose.
`cargo test` in `ops/factory-mcp/` shares step 7 and the `CHECK_CARGO` rule with
`fabro-io`'s (the diff now covers both crates and `_io/schemas`): auth and the token
rules, the C6 input patterns, the 8192-byte cap, every tool against recorded fixtures,
and four whole-tree gates (no fixture carries a real repository name or a credential
shape, no `src/` file names the sandbox-file endpoint, no fabro cancel call exists, and
every `see` value in the tools is a heading in `skills/factory-ops/SKILL.md`). All of
it is offline against fixtures: it proves the tools read the *recorded* shapes, not
that the live upstreams still answer them. The live half is `make check-host`'s last
step, `ops/factory-mcp/smoke.py` — `/health`, a 401 without a token, and one
authenticated session over the LAN — plus the scheduler pytest suite for the routes
the server reads, which `make check` does not run.

A **version's payload** is the other half: `ops/check-payload.py` rebuilds the body
`package_paths` sends for each package — the entrypoint's own package plus
`workflows/_shared/`, as compact canonical JSON — and fails when one is over 1,500,000
bytes or carries a file over 512 KiB. A version over the server's 2 MiB limit is refused
for **every** workflow, not only the package that grew, so the gate prices the growth of
any one package against all of them. It also prints one line per package, which is what an
operator reading a new package's size uses.

Neither gate runs the command nodes' shell. `backlog`'s task queue is several hundred
bytes of `jq` spread across `decompose_gate`, `improve_gate` and `next_task`, and a
cursor off-by-one there silently skips a task rather than failing — the same class of
bug, one layer down. `ops/test-gates.sh` runs the gate tests in `ops/gate_tests/`
(pytest, in parallel under pytest-xdist): they extract those `script` attributes from the
graph verbatim, rebase `/tmp/fabro` onto a scratch directory and run them under dash
against fixtures (about 2,400 checks, ~35s on the Mac; offline). `ops/gate_tests/README.md`
has the layout and the rules for writing one; the most important is to call the real `jq`
and `grep` with the filter you would write in shell, because a translated pattern that
matches nothing makes every check expecting `"0"` pass.

They replaced `ops/test-task-gates.sh`, a serial bash suite that had grown to 3-5 minutes,
on 2026-10-22. Every check kept its name, and the port was verified against that suite's
own record of all 2,420 checks and against a mutated copy of the graphs. One thing was
lost: the bash suite needed only `jq`, `awk` and `git`, so it could also run inside a
profile image, against the sandbox's own mawk and jq (`jq 1.6` in `fabro-python-node`).
The gate tests need python3.11 and uv, and run on the Mac only, against its jq and awk.

They cover the task-queue gates, `open_pr`, `claim`, `mark_stuck` and the shared
review-merge graph's `merge`; `open_pr_prep`'s empty-diff floor, which uses the REAL
`git`: it builds an actual repo and clones it over `file://`, because what is under test
is whether `git diff --quiet origin/main HEAD` tells the truth about a branch carrying
nothing but checkpoint commits. A stub would only test the stub. They also cover the
merge phase's diff-hygiene counters, each with a real-git fixture, and `refute_prep`,
`refute_gate`, `merge_gate` checks 13, 13b and 14, and the review comment's Refuter and
hygiene sections (ADR 0013); the code-index lines of every workflow's entry node
(`backlog` `prep`, `pr-review` `claim`, `arch-review` `prep`, `issue-triage` `acquire`),
each with and without `fabro-code` on `PATH`; `excerpts` (ranges, merging, the byte cap,
and single lines with and without `fabro-code`); `rework_router`'s exemption lookup,
`drop_followup` (real git), the `needs_human_review` route from `decompose_gate` to
`mark_stuck`, the rescue gate's `rescue_brief` summary and `partial_remainder`'s move of
the unfinished tasks; and the `triage`, `arch-review`, `dependabot`, `merge-queue`,
`scout` and `ralph` packages. `test_fabro_code` runs the `fabro-code` wrapper against a
real-git fixture only where `codegraph` exists, so on the Mac it is skipped, and the
`fabro-io` tests are skipped unless `fabro-io` is on `PATH`.
It says nothing about whether an agent fills a contract correctly.

**`claim` is in there because leaving it out cost the cutover.** Draft 10 deleted
`acquire`, `acquire` was the only node that ran `mkdir -p /tmp/fabro`, and `claim`
— now the run's first node — still redirected into that directory. Every `backlog`
run died at its second node and parked on `human_rescue` for four hours holding a
coder box; `fabro-fire-backlog.sh` failed identically; both offline gates stayed
green throughout, because neither runs a node's shell. `claim` is staged against a
sandbox path that *does not exist*, which is the only way a test can observe that a
node creates it — every other gate rebases onto a directory the harness already
made. If you add a node that writes before `prep`, stage it the same way.

`fabro validate` does not parse `workflow.toml` strictly. A dotted model key that loses
its quotes becomes a nested table and the automation fire returns 422, with nothing
reported until then. Check it separately, on 3.11+ — macOS ships 3.9, which has no
`tomllib`.

`fabro preflight` is **not** an offline check: its `LLM` check makes a real completion —
its detail line reads `Probe: basic generation` — so it fails with `server request timed
out after 30s` whenever a coder box is busy, which on this host is most of the time. The
summary it prints for that check is the model it probed, so preflight *is* the way to see
which model a stylesheet rule resolved to at real run time. Read a timeout there as
congestion, not as a graph fault; `fabro validate` and the routing checker are the gates
that need no box, and they are the ones to run before every push. Two gotchas when
preflighting `pr-review`: supply `-I pr_number=1` or it stops on the deliberate unbound
`pr_number`, `-I auto_merge=0` as well or it then stops on the second unbound input in
the same `script` attribute, and `-I coder_pool=coders-a` for `claim`'s box file (since
2026-10-28).
