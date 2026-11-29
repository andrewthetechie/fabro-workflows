# 13 · What 0.423 makes possible: the adoption backlog

**Status: proposals.** None of these is part of the upgrade. Each needs its own issue, and a
graph change needs its own series or task. The order is the recommended order, from value per
effort and from the factory's two constraints: the merge rate first, and local inference as the
tie-breaker (`docs/ralph-enhancements-11-12/`).

Start no proposal before task 12 is done. Each one changes behaviour, and the canary watch must
compare 0.423 with 0.362 alone.

## A. Resume an infrastructure failure instead of restarting it

**What 0.423 adds.** `POST /runs/{id}/fork` and `POST /runs/{id}/rewind` seed a new run from a
checkpoint of a finished run (Petri `FORK.md`, `HANDOFF.md` "Forks"). `POST /runs/{id}/retry`
restarts a finished run from the start in a new run that records `retried_from`. The CLI has
`fabro fork`, `rewind`, `retry` and `timeline`. `docs/factory-roadmap/B8` named this "a gain":
the scheduler could fork a run that died of infrastructure after five of seven Tasks, instead of
requeuing it from zero.

**Proposal.** In `reconcile.py`, a run that `should_requeue` for an infrastructure reason, and
that has a checkpoint after its first Task, is forked at its last checkpoint before the failing
stage instead of being requeued. The lease moves to the fork. Measure the wall time and the box
minutes saved per requeue with `fabro-change-compare.py`.

**Risks.** A fork needs the source's run branch on origin (`checkpoints.mdx`: "requires run-branch
pushes to be enabled"). Our packages set `push = false` (ADR 0011 D1). Check first whether a fork
works with an unpushed branch on the same host. If it does not, the proposal needs a push policy
change, which has its own cost (CI runs on checkpoint pushes, the reason for ADR 0011 D1).

**Smaller first step.** Use `retry` for every requeue, so the scorecard links the attempts by
`retried_from`.

## B. Fan the hosted reviews out in parallel

**What 0.423 adds.** Petri's `component` fork and `tripleoctagon` fan-in are documented and tested
(`FORMAT.md`, "Parallel"), including `for_each`. A fan-in can publish the ordered branch results
or run one prompt over them.

**Proposal.** `_shared/review-merge/`'s `standards` and `spec` reviews run one after the other on
hosted models. They read the same diff and write separate results. Run them as two branches of
one fork, joined before `review_fix`. Expected gain: the shorter review's wall time per merge
phase.

**Risks.** A branch runs at most at `summary:high` fidelity, and a thread cannot continue into a
branch (`parallel_branch_inert_attribute`). The gates after the reviews read both results, so the
join must publish both. The hosted budget does not change, because the calls are the same.

## C. A deadline on the rescue gate

**What 0.423 adds.** A human gate has a `timeout`, and `human.default_choice` names the choice it
takes when the timeout passes (`FORMAT.md`, `attractor/human`). The expiry is recorded in the
stream.

**Proposal.** `backlog`'s `human_rescue` gate (the one `hexagon`) holds a run, and with it a coder
slot, until a person answers. Give it a timeout (for example 12 hours) and a default choice that
releases the issue with a comment. Decide the default with the operator.

## D. Cap a box stage's output

**What 0.423 adds.** Agent and prompt nodes take `max_tokens` (`FORMAT.md`, "Nodes").

**Proposal.** A runaway box generation holds a slot until the stage's timeout. Set `max_tokens` on
the box agent stages from the measured output sizes (`ops/fabro-agent-tools.py` and the usage
rows). It is a bound, not a cut: set it above the largest observed good output.

## E. Use the `x.` attribute namespace for factory metadata

**What 0.423 adds.** Petri refuses unknown attributes, except under `x.` (F7). Tooling and hosts
use `x.` for attributes that Petri carries without reading.

**Proposal.** Several R-rules of `check-graph-invariants.py` find their facts in comments or in
naming rules (box stages, the review family, R10's copy tables). Moving such facts into `x.`
attributes on the nodes makes them visible in `fabro validate --json`, in the run graph
(`RunSpec.graph`) and in `subject.node.meta` in the stream. The scheduler and the MCP could then
read a node's role without a table of node names.

**Risk.** Each attribute is one more thing to keep in sync. Move a fact only when a reader needs
it at run time.

## F. The run id in a command node, after an upstream fix

`stdin_source="context.internal.run_id"` gives a command node its run id (`FORMAT.md`,
`attractor/stage`). On 0.423 it reads `petri` (F11). If upstream fixes the run id, the five
`*-run-id` hooks and `fabro-io run-id`'s fallbacks can go, and `trigger_review`'s branch-name
derivation (dead end #7) too. Watch the upstream releases for it.

## G. Free improvements to use in reviews

No change is needed to get these. Use them in runbooks and in the `/factory-ops` skill:

- The web UI says why a failed run stopped, above its tabs (0.400), and previews Markdown run
  files (0.389).
- `fabro model test` returns lithos-llm probe reports (0.407). `check-host` can print the reason a
  model failed.
- An agent stage's usage includes its subagents' usage (0.385).
- Steering can name a stage (`SteerRunRequest.stage`), and `POST /runs/{id}/interrupt` stops an
  agent's current model turn and keeps its session. A Factory MCP write tool for either needs an
  ADR 0035 amendment, because D7 of that ADR allows two writes.
- The `compact` and `summary:*` preambles list the files a native agent stage wrote. Our graphs
  use `truncate`, so this needs a fidelity trial before it helps.

## Not usable here

- **Agent permission levels** (`permissions="read-only"`): MCP tools need `full`, and every agent
  stage calls `submit` (F22).
- **`on_failure="partially_succeed"`**: a Petri extension that fabro's own validator refuses. Our
  gates read `outcome=` values that this would change. No current need.
- **Petri's standalone runner** (`petri run --dry-run`) as an offline routing test: it is not in
  the fabro image, and `fabro run --dry-run` needs a server. The gate tests stay the routing test.
