# Fabro 0.423 bugs found while planning the upgrade

Update 2026-11-29 - all 4 of these have been filed by the operator
https://github.com/fabro-sh/fabro/issues/1133
https://github.com/fabro-sh/fabro/issues/963
https://github.com/fabro-sh/fabro/issues/1132
https://github.com/fabro-sh/fabro/issues/1097


**Status: for the operator's review. Do not file these (D6).** Each report is written so that it
could be filed as it is, if the operator decides to file it later. Before you file a report,
remove the "Effect on this factory" section, because it describes our private setup.

All four were seen on `fabro 0.423.0-nightly.0 (526d61b 2026-11-20)`, the `aarch64-apple-darwin`
release binary, on 2026-11-29. The server runs used the `local` sandbox provider with a fresh
storage directory. `research-evidence.md` has the full commands and outputs.

## 1. A prompt file inside an imported workflow cannot be read when the import path has `..`

**Severity for us: blocker.** Five of our sixteen workflows cannot start a run.

### Summary

A workflow imports another workflow from a sibling directory with `import="../shared/s.fabro"`.
The imported file references a prompt with `prompt="@prompts/p.md"`. On 0.423, run creation
fails with `attractor.file_not_found`. On 0.362 the same files validate and run.

### Steps to reproduce

```sh
mkdir -p .fabro/workflows/a .fabro/workflows/_shared/s/prompts && git init -q .
cat > .fabro/workflows/_shared/s/s.fabro <<'EOF'
digraph S { start [shape=Mdiamond]; exit [shape=Msquare]; work [prompt="@prompts/p.md"]; start -> work -> exit }
EOF
echo hi > .fabro/workflows/_shared/s/prompts/p.md
printf '_version = 1\n[workflow]\ngraph = "workflow.fabro"\n' > .fabro/workflows/a/workflow.toml
cat > .fabro/workflows/a/workflow.fabro <<'EOF'
digraph A { start [shape=Mdiamond]; exit [shape=Msquare]; ph [import="../_shared/s/s.fabro"]; start -> ph -> exit }
EOF
git add -A && git commit -qm repro
fabro validate .fabro/workflows/a/workflow.fabro              # fails
(cd .fabro/workflows/a && fabro validate workflow.fabro)      # passes
fabro run a --dry-run --auto-approve                           # fails at run creation
```

### Expected

The prompt resolves beside the imported file, as Petri's `crates/attractor/FORMAT.md` states
("`@file` references inside it resolve beside the imported file"). 0.362 accepts the same files.

### Actual

```text
error: .fabro/workflows/_shared/s/s.fabro:1:65: node `ph.work` `prompt` refers to
`@../_shared/s/prompts/p.md`, and `.fabro/workflows/a/../_shared/s/prompts/p.md` cannot be read
(attractor.file_not_found)
```

Run creation on the server fails with `run intent could not be compiled: Validation failed:
attractor.file_not_found: …`. The file exists at the path in the message.

`fabro validate` shows a second symptom. It passes when the current directory is the importing
workflow's directory, and fails from every other directory, with a relative or an absolute path.

### Probable cause

Petri rewrites each `@file` reference inside an import to a path relative to the root workflow
file (`crates/attractor/frontend/src/lower/imports.rs`, `relocate_file_references` and
`relative_to`). For a sibling import, the new path starts with `../`. Fabro's workflow file map
does not accept a path with a parent segment, so the lookup fails. The CLI reader resolves the
rewritten path against the current directory, which explains the second symptom.

A possible fix is to resolve the reference to its final path before the lookup, or to keep the
imported file's own base directory with the reference.

### Workaround

Put a copy of the imported workflow inside the importing workflow's directory, and import it
with a path that has no `..` (`import="shared/s/s.fabro"`).

### Effect on this factory

`backlog`, `pr-review` and `dependabot` import `_shared/review-merge/`. `issue-triage` and
`arch-review` import `_shared/triage/`. Task 02 adds generated in-package copies.

## 2. `FABRO_RUN_ID` and the hook context's `run_id` are `petri`, not the run id

**Severity for us: high.** Marker comments, notices and box-claim logs carry a wrong run id.

### Summary

In every hook, `FABRO_RUN_ID` is the string `petri`, and the hook context JSON has
`"run_id":"petri"`. In a command node, `stdin_source="context.internal.run_id"` also reads
`petri`. The run's id is a ULID such as `01M8M5K4F73SVFF6H321A9E9JG`.

### Steps to reproduce

1. Start a server, then add a `stage_start` hook to any workflow:

   ```toml
   [[run.hooks]]
   event = "stage_start"
   sandbox = false
   script = "env | grep ^FABRO_RUN_ID; cat"
   ```

2. Add a command node `n [shape=parallelogram, stdin_source="context.internal.run_id",
   script="cat"]`.
3. Run the workflow, then read the hook output and the node's stdout.

### Expected

`FABRO_RUN_ID=<the run ULID>`, `"run_id":"<the run ULID>"`, and the node prints the ULID.
`FORMAT.md` says that the start stage "writes `internal.run_id`, the run's identity Fabro sets
at run creation". 0.362 set `FABRO_RUN_ID` to the run's id.

### Actual

`FABRO_RUN_ID=petri`. The context has `"run_id":"petri"`. The node prints `petri`. This is the
same for host hooks (`sandbox = false`) and sandbox hooks.

The coordinator record `run.started` has `"key": "<the run ULID>"`, so Petri has the correct id.
The workspace branch is `fabro/run/<the run ULID>`.

### Probable cause

The value is the base name of the run directory that Fabro gives Petri: `run_dir.join("petri")`
in `lib/apps/fabro-cli/src/commands/run/petri_worker.rs:256` and
`lib/apps/fabro-server/src/server/petri_runs.rs:497`. In the standalone runner the run
directory's name is the run id, so the local hook service reads the name as the id. Under Fabro
the name is always `petri`.

### Workaround

Read the id from the workspace branch (`git rev-parse --abbrev-ref HEAD`, which gives
`fabro/run/<ULID>`) when run branches are on. A hook context's `cwd` also contains the ULID on
the `local` provider.

### Effect on this factory

Task 04 adds `fabro-io run-id`, which skips the `petri` value and reads the next source.

## 3. Regression: a `checkpoint_saved` hook never runs

**Severity for us: high.** Five Discord notices depend on it.

### Summary

`docs/public/agents/hooks.mdx` at 0.423 lists `checkpoint_saved` ("After a checkpoint is written
to disk") in its lifecycle event table. On 0.423 such a hook is accepted, and then it never runs.
`fabro validate` warns about it, but the docs do not say so.

### Steps to reproduce

Add this hook, run any workflow with run branches on, and look for the file:

```toml
[[run.hooks]]
event = "checkpoint_saved"
sandbox = false
script = "touch /tmp/checkpoint-hook-ran"
```

### Expected

The hook runs after each checkpoint, as on 0.362 and as the hooks page says.

### Actual

The file is never created, though the run stream holds a `checkpoint` platform record after each
stage. `fabro validate` prints:

```text
warning: … listens for `checkpoint_saved`, a Fabro platform event; Petri does not write
checkpoints, so this hook never runs (fabro.hooks.checkpoint_saved)
```

### Probable cause

Fabro never connected the event to the Petri engine. Petri's warning is correct for Petri alone,
because Petri does not make checkpoints. Under Fabro, though, Fabro makes them: they are its
`checkpoint` platform records and its run branch commits. Petri's integration checklist
(`crates/fabro/HANDOFF.md`, "The integration checklist", item 3) names every other Fabro hook
event as already running through Petri's local hook service: `run_start`, `sandbox_ready`,
`stage_*`, `edge_selected`, `parallel_*`, `run_*` and `sandbox_cleanup`. It names checkpoint
commits as Fabro's own work, in the transition adapter. `checkpoint_saved` is in neither list.
Fabro 0.423 still accepts the event in its settings types (`HookEvent::CheckpointSaved` in
`lib/foundation/fabro-types/src/settings/run.rs`) and in its API client, but no code runs it.

### Suggestion

Run the configured `checkpoint_saved` hooks from Fabro's checkpoint adapter, after the commit and
the `checkpoint` platform record are written. That gives 0.362's order: the stage's record is
stored, then the hook runs. Until then, remove the event from the hooks page, and refuse the
hook at run creation, so a configured hook does not stop with only a warning.

### Effect on this factory

The report hooks move to `stage_complete` (task 08, task 11).

## 4. `fabro events -p` shows a hook override as a matched condition

**Severity for us: low.** It misleads a person who reads a run's routing.

### Summary

When a blocking `edge_selected` hook overrides the route to a conditional edge, `fabro events -p`
prints the edge with its condition, as if the condition had matched.

### Steps to reproduce

A node `flaky` has the edges `flaky -> flaky [condition="context.never_set=yes"]` and
`flaky -> next`. Nothing sets `never_set`. A blocking `edge_selected` hook prints
`{"decision":"override","edge_to":"flaky"}` once.

### Expected

A line that says the hook overrode the route, for example `flaky → flaky (hook override)`.

### Actual

```text
flaky → flaky continue (loop) when context.never_set=yes
```

Petri records each hook report as a `hook` note (`crates/core/execution/HOOKS.md`,
"Recording"). The pretty printer shows the edge's condition from the node's metadata instead.

### Effect on this factory

Contract C4's self-edges use the condition `context.fabro_io_rerun=hook-only`, so the printed
line still tells a reader that only a hook takes the edge.
