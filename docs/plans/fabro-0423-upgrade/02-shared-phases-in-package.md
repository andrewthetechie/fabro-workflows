# 02 · Shared phases become generated copies inside each importing package

## Outcome

The five importing packages import their shared phase from a byte-identical copy inside the
package (contract C3). `ops/fabro-shared-sync.py` writes the copies, and `make check` fails on
drift. The server on 0.423 then compiles all five packages (F4). The change is valid on 0.362 and
ships before cutover.

## Why

On 0.423 the server refuses `backlog`, `pr-review`, `dependabot`, `issue-triage` and `arch-review`
at run creation. The reason is that Petri rewrites an `@file` reference inside an import to
`@../_shared/…`, and fabro's workflow file map forbids `..` (F4). An import path with no `..`
avoids the rewrite to a parent path. This was verified on the 0.423 server with a copy at
`backlog/shared/review-merge/` and on the 0.362 binary with `fabro validate`.

Other workarounds were rejected:

- Inline prompts (`prompt="…"` with the text) remove the `@file` but make 9 prompts unreadable
  and lose the `.md.j2` include structure.
- A symlink is not followed by the scheduler's directory walk or by every packer, and git on the
  host checkouts would need `core.symlinks`.
- Waiting for an upstream fix: upstream `main` has not moved since 0.423, and D6 files nothing upstream.

## Read first

- `ops/scheduler/src/fabro_scheduler/workflow_version.py` whole: `package_paths`, the 2 MiB
  payload note (ralph-v2 01), and the entrypoint rooting.
- `ops/check-graph-invariants.py`: every rule that names `_shared/` (R7, R10, R18 and the
  reader's file list). `grep -n '_shared' ops/check-graph-invariants.py ops/check.sh
  ops/check-host.sh ops/gate_tests/*.py ops/fabro-io-manifest.py`.
- `ops/fabro-io-manifest.py`: the generator and drift check to copy the shape of.
- `docs/agents/invariants-graph.md` and `invariants-merge.md`: what they say about imports.
- `AGENTS.md` *Layout*, the `_shared/` sentence.

## Steps

1. **Generator.** Add `ops/fabro-shared-sync.py` with two modes:
   - `write`: for each row of C3, delete `<pkg>/shared/<phase>/`, then copy the source tree into
     it byte for byte.
   - `check`: build the same copies in memory and compare them with the files on disk. Print
     every differing, missing or extra path, and exit 1 on any difference.

   Keep the importer table in the script as data (C3), with a comment that names C3.
2. **Copies.** Run `write`. Commit the copies.
3. **Imports.** In each importer's `workflow.fabro`, change the placeholder to
   `import="shared/<phase>/<phase>.fabro"`. Change nothing else on the placeholder line.
4. **`make check`.** Add `ops/fabro-shared-sync.py check` to `ops/check.sh`, next to the manifest
   drift check, in both `check` and `check-fast`.
5. **Checkers.** Update every place that reads the shared phase:
   - `check-graph-invariants.py` reads its rules from `_shared/` (the source). It must also
     accept the copies and must not count an imported node twice. If a rule walks every
     `.fabro` file under `.fabro/workflows/`, exclude `*/shared/` from that walk. The drift check
     already proves the copies equal the source.
   - The R10 tables (`ralph` and `ralph-v2` copy nodes from `_shared/review-merge/`) keep
     `_shared/` as their source.
   - `ops/gate_tests/` tests that load `_shared/…` paths keep them.
6. **Scheduler payload.** In `workflow_version.package_paths`, stop adding `workflows/_shared/`
   when the entrypoint's package has a `shared/` directory. Keep the old behaviour for a package
   without one, so a checkout from before this change still registers. Update the module
   docstring, and add a test for both cases. Check the largest payload (`backlog`) against the
   2 MiB cap and record its size.
7. **Hand-fire scripts.** `ops/fabro-fire-backlog.sh`, `fabro-fire-ralph.sh` and the
   `pr-review` fire script build payloads too. Apply the same rule. `grep -n '_shared'
   ops/*.sh`.
8. **ADR.** Write `docs/adr/0037-shared-phases-in-package.md` (proposed): the decision, F4 as the
   reason, the rejected options above, and the rule "edit `_shared/`, then run
   `ops/fabro-shared-sync.py write`".
9. **Docs.** `AGENTS.md` *Layout*: `_shared/` is the source and `<pkg>/shared/` is generated,
   never edited by hand. `docs/agents/invariants-graph.md`: the same rule, and that `make check`
   fails on drift.

## Verify

- `make check` passes. Edit one byte in a copy and confirm that `make check-fast` fails and names
  the file. Revert it.
- On the 0.423 binary (C6): all five packages validate with the F2 counts.
- On 0.362: `make check-host` passes with the `AGENTS.md` baselines.
- On the scratch server (task 01, P4 repeated): all five packages compile.
- The scheduler's tests pass, including the new payload test.

## Acceptance criteria

- No `import=` attribute in `.fabro/workflows/*/workflow.fabro` contains `..`.
- `ops/fabro-shared-sync.py check` runs in `make check` and `make check-fast`.
- The commit is pushed and the scheduler is deployed (`make deploy-scheduler`) before task 09.

## Report
