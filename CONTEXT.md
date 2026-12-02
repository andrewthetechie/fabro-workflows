# Fabro Workflows

Sixteen Fabro workflow packages and the ops tooling for the single-tenant host that runs them
against six target repositories.

## Language

**Run**:
One execution of a workflow graph on the fabro server. Holds at most one LLM session at
a time; all three workflows are sequential graphs.
_Avoid_: job, execution, pipeline

**Session**:
One live conversation between fabro and a model endpoint, held by the stage a run is
currently executing. Provider concurrency limits (e.g. GLM 5.3 × 3) count sessions, not
runs.
_Avoid_: connection, request

**Cap**:
`server.scheduler.max_concurrent_runs`, fabro's only concurrency control and a single
global integer — there is no per-pool or per-label variant. Runs fired beyond it queue;
they are not rejected (verified 2026-09-16). It is **4** as of 2026-09-18, raised from 2
when the **Scheduler** took over admission (ADR 0005), and it is now a backstop rather
than the thing shaping behaviour: it stops a runaway, it does not allocate. Still 4, and
still in force, on 2026-09-19: the container's `StartedAt` (23:13:39Z on the 18th) is later
than the settings overlay's mtime (21:47:03Z), which is the only way to check a value the
server copies out once at startup. Not to be confused with a **Coder lease**, which is
the control that actually matters.
_Avoid_: limit, throttle

**Quiet-exit** *(retired)*:
Was a backlog run that found no `agent`-labeled issue and routed `acquire → exit` in
seconds, having spawned a sandbox and cloned the repo but started no LLM session. Draft
10 collapsed `acquire`/`claim`: a backlog run now works exactly the `issue_number` it is
given and fails closed rather than choosing (or skipping) work, so there is no
quiet-exit path left. Kept here only so the word is not reused for something else.

**Manual fire**:
The operator's escape hatch when the **Scheduler** is down: `ops/fabro-fire-backlog.sh
<owner/repo> <issue_number>`, deployed to `~/bin/fabro-fire-backlog.sh`. It creates one
`backlog` run for exactly that issue with `coder_pool: "coders-a"` (a pinned box — the
both-boxes `coders` group was retired with the LiteLLM provider, task 04). The graph's
`claim` swaps the labels
as a fallback for what the scheduler does at dispatch, so a manual run needs no lease.
It was broken for nine hours on 2026-09-19 — `claim` wrote into `/tmp/fabro` and nothing
created the directory after `acquire` was deleted — and `5fa974d` fixed it; the same class
of regression is now caught offline by the gate tests (`ops/gate_tests/`).
_Avoid_: manually, by hand (the adverb, not the noun)

**Automation**:
A server-side row binding a workflow package to a target repo and environment, with
triggers (`api:manual`, `schedule:every-15m`, `schedule:hourly`, `schedule:twice-weekly`,
`schedule:daily`, `schedule:sweep`). Seven per repo, twenty-eight total. The `arch-review`
(ADR 0012) and `dependabot` (ADR 0022 D10) schedules are enabled; the `scout` and
`merge-queue` schedules are created disabled (ADR 0027 D16) and turned on one repository at a
time; the `backlog` and `issue-triage` schedules stay disabled.
_Avoid_: schedule, cron, job

**Bridge** *(retired)*:
Was the `trigger_review` stage of `backlog`, which fired a separate `pr-review` run on
the PR it had just opened. Commit `54c21be` moved review-and-merge into the backlog run
itself through the shared `_shared/review-merge/` import, so the stage no longer exists
and no second run is created. `backlog` now runs `open_pr -> pr_handoff -> review_merge
-> exit`. Kept here only so the word is not reused for something else.

**Coder instance**:
One strix-infer server serving `qwen3.8-flash-next` — `10.10.0.29` and `10.10.0.56` today.
Each serves **two concurrent sessions** behind its one endpoint (the two-slot boxes), so an
instance holds two pools; its `/health` says only whether the machine is busy, never which slot
is free. That is why the claim, the guard and the background lane treat a box as one unit.
_Avoid_: coder agent, GPU, worker (a fabro worker is a different thing)

**Box**:
One coder machine — the set of **Coder pools** that share a `/health` URL. It is declared by
that sharing, never by a name or a separate variable, so the two health variables are the one
source of truth for which pools are siblings. A box is a *precedence* unit: the background lane
fills one per box, and the claim cancels across all of them. A box whose pools are listed on
distinct URLs is a one-slot box, which is how every box was before the two-slot boxes.

**Coder pool**:
One **slot** of a coder instance, and the model row the scheduler pins a run to: `coders-a` and
`coders-b` are the two slots of `10.10.0.29`, `coders-c` and `coders-d` the two of
`10.10.0.56` (before that series `coders-c` was the spark box's vLLM slot and `coders-d` the
freellm router's `auto` route). Two pools sharing one `/health` URL *is* the declaration that
they are one box — `FABRO_BOX_HEALTH` and `SCHEDULER_BOX_HEALTH` say so in `pool=url` pairs,
and both `fabro-io` and the scheduler derive the sibling set from it. Leasing is per pool, so a
box may hold two runs at once. `coders` — the old load-balanced LiteLLM group — is retired
(ADR 0007).

**Coder lease**:
A scheduler-held claim on one **Coder instance** for one **Queue item**, recorded as
`(box, repo, issue, run_id, dispatched_at)`. Runs from dispatch to the run's terminal
state and is released by nothing else — not by a human gate, not by a hosted-model
stage. See ADR 0006.
_Avoid_: lock, pin, reservation

**Coder loop**:
A `backlog`, `ralph` or `ralph-v2` run that holds a
**Coder lease** and therefore has absolute precedence on its box. It keeps that precedence
one **Stage** at a time: the box changes hands only between stages, because each stage
starts a fresh session and a handover therefore costs nothing in the KV cache (ADR 0031 D1).
_Avoid_: coder run (when the precedence is what is meant), worker

**Background run**:
A run of a box-only package (`box-noop`, `issue-precheck`, `context-pack`,
`precheck-calibration`, `flaky-investigation` and `repo-orientation`) that the
**Scheduler** starts in a **Coder loop**'s gap. At most one per box, every stage on the box's
own `coders-?-bg` model, no hosted credits, and always cancellable: it writes to GitHub only
in its last node, and that node writes its marker first (ADR 0031, more-local-inference D9).
_Avoid_: job (a job is the Scheduler's queue entry — a `background_jobs` row — not the run),
background task

**Claim**:
The `box-claim` hook, `fabro-io box-claim`, which a **Coder loop** runs before each box
**Stage**: it cancels the **Background run** on its box through fabro's run API, then waits
for strix-infer to report the box idle. It exits 0 on every path of its own, so it can delay
a stage by seconds but never stop one (ADR 0031 D2, more-local-inference C3).
_Avoid_: lock, reservation, preempt (it cancels one kind of run, not any run)

**Guard**:
The `box-guard` hook, `fabro-io box-guard`, which a **Background run** runs before each of
its own agent stages. It cancels its own run when the box's **Coder loop** is in a box stage
or the box is busy, and blocks only when it cannot cancel itself. It is the third layer that
closes the window the **Claim** cannot see: a loop stage that begins after the claim ran
(more-local-inference C10, D17).
_Avoid_: check, heartbeat

**Run history**:
One row per released **Coder lease**, in the scheduler's own `run_history` table: which
box ran it, which issue, how it ended, and whether its PR had merged at that instant.
Written inside the transaction that deletes the lease, so it survives the crash that
would otherwise lose both. A point-in-time record — it says what the ending *was*, not
what became of the PR later. It covers every leased run and nothing else: the `backlog`,
`ralph` and `ralph-v2` issue runs and the `issue-sharpen` leases (the PR doctor's leased
`pr-review` runs went with it, e193cbf; none ever reached the table). An automation-fired run, a **Background run** and a **Manual fire**
hold no lease and appear nowhere in it. Read at `GET /history`. See ADR 0008.
_Avoid_: audit log, run log (fabro has its own), archive

**Run outcome**:
How a released run ended, as its **Run history** row records it: `succeeded`, `failed`,
`dead` or `lost`. A cancelled run is `failed`. The scheduler's column and API call it
`kind`; everything else says outcome, because a "kind" is a background job type.
_Avoid_: kind (outside the scheduler's own API), status (fabro's run state), result

**Queue item**:
One open, `agent`-labelled issue that is neither `agent-in-progress` nor `agent-stuck`.
Becomes exactly one `backlog` run, which may decompose into many tasks and produces one
PR. The unit the queue orders and the web UI reorders.
_Avoid_: job, task (a task is what `decompose` produces *inside* a run)

**Scheduler**:
`ops/scheduler/`, a service in the `~/fabro` compose project that owns admission to the
coder instances: it inventories work from GitHub, orders it, and creates one fabro run
at a time. Distinct from fabro's own scheduler, which only promotes `runnable` runs FIFO
and cannot be steered.
_Avoid_: dispatcher, orchestrator, queue manager

**Factory MCP**:
`ops/factory-mcp/`, a service in the `~/fabro` compose project that answers an operator's
agent questions about the factory (runs, the queue, the pools, the precheck's calibration,
the vocabulary) in one compact tool result each, over HTTP with a bearer token. It reads the
fabro API and the **Scheduler**'s API, never GitHub, and its only writes are a cancel and a
**Drain**. Not
`fabro-io`, the in-sandbox Stage I/O MCP server (ADR 0016). See ADR 0035.
_Avoid_: the MCP (ambiguous), ops server, factory API

**Drain**:
Marking a coder instance ineligible for new dispatch while letting its current run
finish. Deliberately *not* cancellation — cancelling the run on a box is a separate,
explicitly-labelled control, because the word "drain" should never destroy work.
_Avoid_: disable, cordon

**Override**:
An operator's "dispatch this next" mark on one **Queue item**, set from the web UI and
held in the scheduler's database. It outranks both the **Starvation ceiling** and repo
priority, it is cleared the moment the item is dispatched, and it is never a permanent
priority — repo priority lives in `repos.toml` and is reviewed policy, not a click. Not
a **Manual fire**, which starts a run immediately and takes no queue position.
_Avoid_: priority (that is the repo's), pin, jump

**Starvation ceiling**:
`T`, default 4h. Any queue item waiting longer than `T` jumps the front regardless of
priority. The whole anti-starvation mechanism — chosen over a continuous aging score
because "nothing waits more than T" is verifiable by looking at the queue.
_Avoid_: aging, decay

**Rank tier**:
The rule that placed a **Queue item** in dispatch order, one of four, highest first:
`override` (an **Override**), `priority_label` (the **Priority label**), `past_ceiling`
(waited longer than the **Starvation ceiling**) and `repo_priority` (everything else, by repo
priority). Each tier is ordered within itself; no item is in two.
_Avoid_: starved (that is **Starvation**, the opposite sense), priority tier, bucket

**Double-fire guard** *(retired)*:
Was the `/tmp/fabro/review_triggered` marker file that stopped `trigger_review` firing a
second time when `open_pr` was revisited through the `human_rescue` path. Nothing writes or
reads it any more: the **Bridge** is gone and no node in any graph names the marker, so a
reopen of `open_pr` has nothing left to guard. Kept here only so the word is not reused for
something else.

**User guide**:
`docs/USER-GUIDE.md`, the public, secrets-free operating manual: adding work, watching
runs, expected timings, attention signals. Never carries an IP, path, or token.
_Avoid_: manual, README

**Operator runbook**:
`~/.fabro-deploy/docs/OPERATOR-RUNBOOK.md`, the private companion to the user guide,
holding host addresses, paths, and credential-retrieval commands. Lives outside git.
_Avoid_: playbook, cheatsheet

**Monitor**:
`ops/fabro-monitor.sh`, deployed to `~/bin` on the host: the out-of-band health layer,
cron every 15 minutes. It never alerts on a failed run — failure alerting is hook-owned.
_Avoid_: watchdog, alerting (the hooks alert; the monitor watches)

**Starvation**:
Zero open `agent`-labeled issues across every target repo — the factory is out of
work. A monitor condition, not a run state. Note this is the *opposite* sense to the
**Starvation ceiling**, which is about a queued item never being picked: here there is
nothing to pick.
_Avoid_: idle, empty queue

**Heartbeat**:
The external dead-man's ping `fabro-monitor.sh` is *able* to send once per run
(`FABRO_HEARTBEAT_URL`), whose absence would mean the host itself is silent — which no
in-band or on-host signal can report. **Declined and not configured** (turn-it-on task 03,
2026-09-16; the crontab sets no such variable), so host death currently looks like silence
and the operator runbook carries the manual disambiguation. Corrected 2026-09-19: the
mechanism exists in the script, the signal does not exist in production.
_Avoid_: healthcheck (the compose container already has one, and it is a different thing)

**Steering**:
A message injected into a running agent's conversation as a user-role turn, via
`POST /runs/{id}/steer`; delivered asynchronously before the next LLM call, or immediately
when sent with `interrupt=true`, which cancels the active round first. Fabro's own term for
mid-run guidance.
_Avoid_: correction, feedback, nudge (that is a *kind* of steering, below)

**Nudge**:
One **Steering** message sent by the **Task nudger** from a fixed template: name the
observed symptom, give one directive, and invite the agent to say what blocks it. A kind of
steering, not a synonym for it.
_Avoid_: steering (the general mechanism), prompt, hint

**Task nudger**:
The out-of-band service (proposed, not built) that watches running coder stages, detects a
**Livelock**, and sends a **Nudge**; escalates nudge → interrupt+nudge → Discord alert, and
never cancels a run or touches labels. ADR 0009.
_Avoid_: watchdog, steerer, supervisor

**Livelock**:
A coder stage making tool calls with no net file change for ~15 min (or ~20 read-only
calls) — the "gathering context then looping" failure. Distinct from a **Stall** (no
tokens) and an **Oversized task** (real work over the wall clock).
_Avoid_: loop (overloaded), thrash, spin

**Stall**:
An active LLM call that produces no first token for ~10 min — a hung round, not slow
generation. The glm-5.3 hang was a **Stall**. Distinct from a **Livelock**.
_Avoid_: hang, timeout, wedge

**Oversized task**:
A task whose real work exceeds a stage's 180m wall clock while the agent is genuinely
generating — not a **Livelock** or **Stall**, so steering cannot help; the lever is task
size (`docs/perf/04`).
_Avoid_: stuck, too-big, runaway

**Draft turn**:
A turn in which the coder writes code in its reasoning before its first edit: more than
2,000 output tokens that hold a code fence. A visit with one is a draft visit. The design
the turn holds is never checked by a compiler (ADR 0021).
_Avoid_: planning turn, thinking (reasoning is normal; a draft turn is the oversized kind)

**Core skeleton**:
The first task of a typed shared abstraction: its types, traits and signatures with stub
bodies, passing the repository's checks, plus what each port needs from it. The bodies come
in the next task, and each port uses the skeleton's interface unchanged (ADR 0021).
_Avoid_: stub task, scaffold, interface task

**Task**:
One unit of a **Run**'s work, small enough for one coder session to implement and check.
Counted against the **Task budget**. Every workflow that implements an issue uses the same
word, however its tasks are produced.
_Avoid_: story (Ralph's word for the same thing), step, sub-task

**Task list**:
The ordered **Tasks** a `ralph` or `ralph-v2` run's plan writes for one issue, each with its
acceptance checks and whether it has passed. The run works from it and appends to it. It lives in
the run, never on the issue, which is what separates it from triage's **Task map**.
_Avoid_: PRD, plan (the stage that writes it), backlog

**Task plan**:
What one `ralph-v2` **Task** is worked from: a dossier refreshed against the checkout, one to four
goals that together cover every acceptance statement, the edge cases to test, and, for a **Task**
that fixes a finding, the class of the bug. The box writes it once, before that Task's first
**Iteration**; a gate accepts it, or falls back to one goal per acceptance statement.
_Avoid_: **Task list** (that is the whole run's), plan (the stage that writes the **Task list**),
dossier

**Iteration**:
One fresh coder session in a `ralph` or `ralph-v2` run that takes the first unpassed **Task** from
the **Task list**, works it, and leaves what it learned for the next. It carries no
conversation from the one before. One task may take several iterations.
_Avoid_: loop (overloaded, see **Livelock**), turn (a turn is one model reply), pass

**Rework**:
A **Task**'s next **Iteration** in a `ralph-v2` run after its **Task review** found an error: one
Iteration answers every finding that review kept, and it counts against the rework counter, not
the run's Iteration cap. A Task gets its first review and up to three reworks; an error left after
the fourth review blocks it.
_Avoid_: rework round (a **Refute round** is the issue-level loop), fix pass

**Task review**:
The box review of one `ralph-v2` **Task** after its mechanical check passed: a refuter session and
a standards/spec session, in that order, on the run's own box, each unable to read the other's
result. No error passes the Task; an error sends it to a **Rework**.
_Avoid_: **Refute round** (that is the issue-level Refuter on the whole branch), code review,
pre-review

**Dispute**:
A coder's answer to one **Task review** finding, written in the **Rework** that claims it: a
`path:N`, or a command in backticks, showing the finding does not hold. The next reviewer
withdraws it or cites something new; an unchanged repeat is dropped for the rest of the run.
_Avoid_: rebuttal, appeal

**Refute round**:
One visit of the **Refuter** to a `ralph` or `ralph-v2` run whose every **Task** has passed. Each
finding it can prove becomes a new task and the iterations resume. A run has a fixed
number of rounds; the last unproven findings are reported as **Unmet criteria**.
_Avoid_: refute loop, re-review

**Learning**:
A rule a `ralph` or `ralph-v2` run proposes from its own **Iterations**, with the evidence that
showed it and where it would belong. It waits for a human to accept it, and the run never applies it.
Not a **Failure class**, which the **Retro** derives across many runs from enumerable keys.
_Avoid_: lesson, insight, memory

**Task budget**:
The most tasks one **Run** implements, from any source: the decomposition, a split, or a
follow-up from the extra review. Work beyond it becomes a **Remainder issue**. It limits
the size of a run's PR. An **Oversized task** is a different problem: one task that is too
large (ADR 0011).
_Avoid_: task cap, max tasks

**Remainder issue**:
The issue a **Run** files for the tasks it did not start because its **Task budget** was
spent. It continues the parent issue. It is a kind of **Held issue**: it becomes a **Queue item** only after the
run's PR merges.
_Avoid_: follow-up issue, child issue (a **Child issue** is a different thing), overflow

**Priority label**:
The `priority` issue label. The **Scheduler** ranks a **Queue item** carrying it ahead of
every other item except an **Override**. The scheduler adds it to a **Remainder issue**
when that issue's parent PR merges, and the operator can add it to any issue that should
be worked next. It does not make an issue eligible for the queue. Only `agent` does that.
Not repo priority, the `repos.toml` integer that orders repositories. "Priority" alone
still means repo priority. The label is always "the `priority` label".
_Avoid_: urgent, do-next (an unrelated label already in some repositories)

**Architecture review**:
One run of the `arch-review` workflow against one target repository. It scans the
codebase for **Deepening candidates**, files the strongest as **Architecture issues**,
then triages the repository's waiting issues toward the `agent` label. Runs on a fixed
schedule, twice a week per repository, or when the operator fires it. ADR 0012.
_Avoid_: project improvement, improve (the `improve` nodes in `issue-triage` and
`backlog` are unrelated), audit

**Deepening candidate**:
One refactor an **Architecture review** proposes: a shallow module that would become a
deep one. Each carries a strength of `Strong`, `Worth exploring` or `Speculative`. Only the
first two are ever filed. A candidate is not an issue until it is filed.
_Avoid_: finding, suggestion, recommendation

**Architecture issue**:
A **Deepening candidate** filed as an issue, labelled `architecture`. The label is
permanent: it is how later reviews recognise a candidate as already filed, and a closed
"not planned" one as rejected so it is never filed again.
_Avoid_: refactor issue, improvement issue

**Tamper counter**:
A count, made by code and not by a model, of a change in a PR's diff that makes the tests
test less: a deleted test file, an added skip, a removed assertion, an assertion that
cannot fail. Any non-zero tamper counter stops the PR from being auto-merged (ADR 0013).
_Avoid_: test smell, lint finding

**Erosion counter**:
A count, made by code, of a change in a PR's diff that makes the code harder to maintain
without making the tests weaker: a broad exception handler, an escape from the type
checker, a disabled lint rule, an unlinked TODO. A repository chooses whether erosion
counters only report or also block (ADR 0013).
_Avoid_: code smell, tech debt

**Contradiction**:
An acceptance criterion that the same issue's non-goals make impossible to meet: the
criterion needs a surface (a backend, an external API, a secret, a migration) that a
non-goal excludes. It is a defect in the issue, and only a human can resolve it, by
changing either the criterion or the non-goal. It is never resolved by the work.
_Avoid_: blocker, conflict (too broad), ambiguity

**Unmet criterion**:
An acceptance criterion that the delivered work does not satisfy as written, whether the
work is missing, partial, or a **Substitution**. A run reports it openly; it never hides it
inside a criterion it calls met.
_Avoid_: blocker, gap, deviation

**Substitution**:
Delivering a different behaviour in place of an acceptance criterion and presenting the
work as done: for example, a "Resend email" criterion delivered as a button that only
re-checks verification. It is the failure that an **Unmet criterion** report exists to
expose. A criterion that cannot be met as written is reported, never substituted.
_Avoid_: closest form, workaround, honest relabel

**Command criterion**:
An acceptance criterion whose whole content is that a named command succeeds on the change,
such as "`bunx tsc --noEmit` passes". It is checked by running the command, not by reading
the code, which is what separates it from a behavioural criterion, one that says what the
software does. A criterion that names no command ("tests pass unchanged") is not one.
_Avoid_: CI criterion (GitHub's checks are a different thing), lint criterion (too narrow)

**Refuter**:
The reviewer that runs last before a PR is delivered. It sees only the issue, the diff and
the counters, never the coder's or the other reviewers' work, and it is told to prove the
work is **not** done. Its result is a checklist, one line per acceptance criterion plus
the blocking defects, and never a score. It is not one of the merge-phase reviewers
(standards, spec), and it never fixes anything (ADR 0013).
_Avoid_: verifier, judge, second reviewer

**Code index**:
A **Run**'s own queryable graph of the symbols, calls and imports in its checkout. It is
built from the run's working tree, never from `main`, so it includes the run's own edits.
It knows calls and imports, not every usage. It is never proof that a name is unused
(ADR 0014).
_Avoid_: codegraph (the tool, not the concept), knowledge graph, code search

**Repo map**:
A ranked, size-capped outline of a checkout, rendered from the **Code index**: the
most-referenced files and their top-level symbols. It is handed to agents as a file.
_Avoid_: repomap, codebase summary

**Task dossier**:
What the `plan` stage found about one task: the files and symbols it touches, the test
to extend, the governing text, the known traps, and the ordered edit plan the coder
follows in a fresh session. It is written for the stages that implement and review that
task. It is not the task's spec. The task's body is the spec.
_Avoid_: task context, brief, handoff notes, improve (the node it replaced, ADR 0030)

**Canary** *(retired)*:
Was to be the first repo whose `backlog` schedule is enabled at turn-on — `jelly-swipe`,
because it has branch protection and no deploy-on-merge. No canary turn-on ever happened:
the four `backlog` schedules have been off since 2026-09-14 and draft 13 turned them off for
good (2026-09-19), and the **Scheduler** replaced the staggered-schedule rollout with a
four-repos-at-once cutover (scheduler overview decision 18). Kept here only so the word is
not reused for something else.

**Observation window** *(retired)*:
Was the five-day, human-verified period between canary turn-on and full-fleet expansion,
with a daily checklist and explicit exit and stop conditions. Superseded: there was no
canary and no schedule-driven expansion to gate, so the period never began. Its successor
is draft 14's 24-hour scheduler shakedown — a measurement window with a written recipe
rather than a daily checklist, and as of 2026-09-19 an unstarted one.

**Task map**:
Triage's proposed decomposition of one issue, stored on the issue: ordered tasks, each with
its files and the requirements it covers. `backlog`'s decomposer reads it as a hint and
always decomposes for itself. It is not the run's task list, and it is not a **Task
dossier**.
_Avoid_: plan, prefetch, pre-decomposition

**Split parent**:
An issue that triage divided into **Child issues** because its **Task map** was too large
for one run. It tracks its children and is never worked itself. It closes when every child
has closed as completed.
_Avoid_: epic, tracking issue, umbrella

**Child issue**:
One slice of a **Split parent**, created by triage already ready to work, with its own
**Task map**. It may name one earlier child that must land first. Not a **Remainder
issue**, which a run files for work it did not start.
_Avoid_: sub-task, sub-issue (GitHub's name for the link, not for the concept)

**Held issue**:
An issue that is ready to work but is in neither the queue nor progress, because it waits
on another piece of work to land first: a **Child issue** waits on its predecessor child, and a
**Remainder issue** waits on its parent's PR. The first carries `agent-held` and the second
`agent-remainder`, so a count of held issues counts both labels. Not a `precheck-*` hold, which
is the precheck's verdict that an issue should not run at all.
_Avoid_: blocked, parked, deferred

**Stage manifest**:
For each agent stage, the inputs it receives, the output contract it produces and the files
it must not see. It belongs to the graph, not to the sandbox image, so it changes when a
prompt changes. See ADR 0016.
_Avoid_: stage config, tool config

**Sealed path**:
A file in the sandbox that one stage must not read, because it holds another agent's
opinion about the same work. It is sealed for that stage only.
_Avoid_: hidden file, forbidden file, secret (a secret is a credential)

**Input receipt**:
The stamp on a stage's output that proves the stage received all of its inputs in the
current visit. A contract without a valid receipt is not accepted, whatever it says.
_Avoid_: nonce, marker, proof of read

**Length bound**:
The largest number of characters that one text field of an output contract accepts. The
field's description names the reader whose budget it protects. Not the **Cap**, which is the
**Scheduler**'s concurrency control.
_Avoid_: cap, limit, maxLength (the schema keyword that writes it down)

**Target**:
The number that a prompt asks a model to stay under for one field. It is at most half that
field's **Length bound**.
_Avoid_: limit, budget

**Repairable violation**:
A violation of an output contract that is valid to fix without new content from the model: a
text field past its **Length bound** that is marked for cutting.
_Avoid_: warning, soft error

**Refused violation**:
A violation of an output contract that needs content the model did not send, such as a missing
field, a wrong type or an uncited evidence field.
_Avoid_: error, rejection

**Kept output**:
The refused output of a stage, held after a **Refused violation** so that the next call sends
only what changed.
_Avoid_: draft (a **Draft turn** is an oversized reasoning turn), cache

**Agent guide**:
The tool-use guidance every agent **Session** receives in its system prompt: which tool
answers which kind of question, and which git commands are allowed. There is one text for
every stage of every workflow.
_Avoid_: instructions file, system prompt (the guide is one part of it)

**Agent profile**:
The prompt, tool set and instruction files an agent **Session** runs with, chosen per
model. The factory runs every session on one profile, whatever model or provider serves it,
so every session receives the **Agent guide** and offers the same tools.
_Avoid_: harness, codec (the codec is the wire format, a separate choice)

**Test environment**:
What a target repository's tests need before any test command works: the services to
start, the one-off preparation (migrations, seed data) and the environment variables. A
repository declares it once. Validation and an agent's narrow test run both use the same
declaration, so a test that passes for the agent ran under the conditions validation will
use. A repository that declares none needs nothing.
_Avoid_: test setup (confused with `setup.sh`, which installs dependencies), test config

**Test target**:
A named, narrow test command a repository declares with its **Test environment**. An agent
picks a target and adds only the paths or selectors to run. The command itself comes from
the repository.
_Avoid_: test suite (a target is deliberately narrower), test script

**Task validation**:
The gate a `backlog` task passes before review: the repository's checks and the tests that
cover the files the task changed, chosen from the diff by the gate and never by the agent.
It falls back to the full suite when the change is too broad or too unfamiliar to scope.
Not **Final validation**, which is the net for whatever task validation did not select.
_Avoid_: scoped CI, fast validate, per-task CI

**Final validation**:
The full `setup.sh && ci.sh` a `backlog` run passes once, on the merged branch, before it
opens its PR. Every test the repository has runs here, including those no task's diff
selected.
_Avoid_: full CI (GitHub's checks are a different thing), final check

**Retro**:
The weekly review of the previous ISO week's `backlog` runs, which files an issue in this
repository for each new **Failure class**. Weekly by design, so it never pings per run.
_Avoid_: report, digest, monitor (the **Monitor** watches health, not failures)

**Failure class**:
One recurring way runs fail or lose time, named by a key built only from enumerable values:
an ending node and category, a held-PR reason bucket, a timed-out node, or a provider
failover. Two runs share a class exactly when they share its key.
_Avoid_: failure mode, error type, bucket (a bucket is one input to a key)

**Scout**:
The per-repository job that looks for defects nobody filed and files each one as an issue
for the coders, without a model. It reads only what a tool or GitHub reports, and it files
straight to the queue because each issue it writes is mechanical to check.
_Avoid_: scanner, linter (a linter is one tool the scout runs), bug finder

**Ratchet rule**:
A lint rule that a target repository declares for the **Scout** because CI does not enforce it
yet. Its findings are worked down until none are left, and then CI enforces it, so the rule
only ever tightens.
_Avoid_: strict rule, extra lint, warning

**Flaky job**:
A CI job that failed and then passed on a rerun of the same commit. Counted per workflow and
job, not per test: which test failed is evidence inside the issue, not part of its identity. In
a repository FlakeRadar covers, only its **unexplained** flakes count: one whose failed job
FlakeRadar explains with a failing test is that **Flaky test**'s (ADR 0028).
_Avoid_: flaky test (for the job), flake (as a noun for the issue)

**Flaky test**:
A test FlakeRadar rates `flaky` with at least one proven flake (it failed and passed on the
same commit), filed by the scout as its own issue, keyed by FlakeRadar's fingerprint (ADR 0028).
_Avoid_: flaky job (for the test)

**Known flaky**:
Said of a red check whose every failing test FlakeRadar rates `flaky`, or `suspect` with a
proven flake. A red PR that fails only on known flaky checks gets a second rerun, then a hold,
never `ci_fix` (ADR 0028 F8, F9).
_Avoid_: flaky (alone, for a check FlakeRadar has not judged)
