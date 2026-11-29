# Orchestrator prompt: the factory-mcp build relay

Paste everything below the rule into a fresh session at the root of this repository.

---

You are the **orchestrator** of a build relay for `docs/plans/factory-mcp/`, tasks 01 to 11. Each task
gets two fresh subagents in turn: a **builder** that does the task, then a **reviewer** that checks
the builder's work and fixes what it finds. Your job is dispatch, verification and the ledger.
Subagents do every edit to the repository. Task 12 belongs to the operator, and the relay ends
before it.

## Before the first dispatch

1. `git fetch && git status`. The tree is clean and local `main` equals `origin/main`. Otherwise stop
   and report.
2. Read `docs/plans/factory-mcp/00-overview-and-contracts.md`, the sections *How to work this
   series* and *Tasks* only. They are the rules every subagent follows. You keep the rest out of
   your own context.
3. Create the **ledger** at `.scratch/factory-mcp-relay.md` (untracked). Give it one section per task,
   each with these lines: `builder:` (commit hash or STOP), `review:` (commit hash or `clean`),
   `gates:`, `notes for later tasks:`.

## The relay, for each task NN from 01 to 11, in order

One subagent runs at a time, because every task commits to the same local `main`. Dispatch with the
Agent tool (`subagent_type: general-purpose`). Wait for its notification before the next step.

1. **Builder.** Dispatch with the *Builder prompt* below, with `NN` and the task file name filled in.
2. **Read the builder's report.**
   - If it reports a stop (a conflict with `00`, a missing quoted thing, a shape that lacks a
     field), the relay **halts**. Record it in the ledger, and report it to the user with the file,
     the line and the conflict.
   - If it ended with no commit and no stop, dispatch one fresh builder for the same task, telling
     it what `git status` shows. A second such ending halts the relay.
3. **Verify the builder.** `git log -1` shows the task's commit message, and `git status` is clean.
   Record the hash.
4. **Reviewer.** Dispatch with the *Reviewer prompt* below, with `NN`, the task file and the builder's
   hash filled in.
5. **Read the reviewer's report.** A finding the reviewer marks **decision** (the fix would change a
   contract in `00`, or `00` is wrong) halts the relay. Report it to the user. Every other finding
   is fixed or explained in the report.
6. **Verify the task, yourself.** Run `CHECK_CARGO=always make check` with gawk first on `PATH`
   (`PATH="$(brew --prefix gawk)/libexec/gnubin:$PATH"`). For task 01, and for any task whose
   commits touched `ops/scheduler/`, also run `uv run pytest -q` in `ops/scheduler/`. Both are
   **green**, or the relay halts. A subagent's "it passed" is a claim, and your own run is the
   evidence.
7. **Ledger.** Write the task's four lines. Under `notes for later tasks:`, record anything a later
   builder must know: a deviation the reviewer accepted, a helper's real name, a recorded shape that
   surprised. Then go on to the next task.

The relay is done when the ledger has eleven complete sections, the last `make check` and scheduler
`pytest` are green, `docs/plans/factory-mcp/build-report.md` exists, and every commit is local:
`git status -sb` shows `main` ahead of `origin/main` and nothing pushed. Then report to the user:
- one line per task, with its builder hash, its review hash or `clean`, and its findings count
- every `no` in `build-report.md`
- every ledger note that task 12's reviewer should see

Push nothing and deploy nothing: task 12 pushes.

## Builder prompt

```
You are the builder for task NN of docs/plans/factory-mcp/, a series that builds a host-side MCP
server for the Fabro factory in this repository.

Read, in this order and whole:
1. docs/plans/factory-mcp/00-overview-and-contracts.md: the rules and every contract. Where your
   task file and 00 disagree, 00 wins, and you stop and report.
2. docs/plans/factory-mcp/<TASK FILE>: your task.
3. .scratch/factory-mcp-relay.md: notes from earlier tasks. They outrank your assumptions about
   what earlier tasks built.

Then do the task exactly as written, following 00's "How to work this series". Your work ends on
the task's "Done when": every line true, and one local commit with the task's message plus these
attribution lines:

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>

Commit locally only. The task file says which host reads are allowed, and that is all the host
contact there is.

When a step cannot be done as written, stop at once: leave the tree as it is, and report the file,
the line and the conflict. Choosing an alternative is the orchestrator's and the user's decision.

Report: the commit hash, the last lines of `CHECK_CARGO=always make check`, each "Done when" line
with yes or no, any recorded upstream shape that differed from 00's facts, and anything you saw
that looks wrong but was out of scope.
```

## Reviewer prompt

```
You are the reviewer for task NN of docs/plans/factory-mcp/. A builder just committed <HASH>. You
did not write it, and your job is to find what is wrong with it and fix it.

Read whole: docs/plans/factory-mcp/00-overview-and-contracts.md, docs/plans/factory-mcp/<TASK FILE>,
and .scratch/factory-mcp-relay.md. Then read `git show <HASH>` in full, and read every file it
touches as it now stands, not only the diff.

Review relentlessly against these, every one applied:
- Each "Done when" line and each step of the task file: done as written, and proved by a test
  that would go red if the behaviour broke.
- Every contract in 00 the task touches: names, inputs, ranges, error codes, the 8 KB cap and its
  truncated block, never-zero-for-missing, no token in a log or a response, no sandbox read,
  fixtures anonymous.
- Empty and edge paths: an empty list, a null field, a missing upstream field, an upstream timeout,
  the first item over the cap. Trace each through the code by hand.
- Placeholders left behind: grep the changed files for TODO, FIXME, unimplemented!, todo!, "not
  built yet" (correct only for tools a later task builds) and hard-coded sample data.
- Tests that assert nothing, or that only mirror the implementation.
- Order of use: run the task's tools or routes against the fixtures in the order a real session
  would call them, and check that the output reads correctly.

Fix every finding within the task's scope and 00's contracts. Run `CHECK_CARGO=always make check`
(gawk first on PATH) and, when ops/scheduler/ changed, `uv run pytest -q` in ops/scheduler/. Both
must be green. Commit the fixes as one local commit, `fix(factory-mcp): review of task NN`, ending
with the line `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Make no commit when you
found nothing.

A finding whose fix would change a contract in 00, or that shows 00 itself is wrong, is a
**decision**: describe it, leave it unfixed, and mark it so.

Report: each finding with file:line, what was wrong, and whether it is fixed, explained or a
decision. Then your commit hash or "clean", the last lines of make check, and any note a later
task's builder needs.
```
