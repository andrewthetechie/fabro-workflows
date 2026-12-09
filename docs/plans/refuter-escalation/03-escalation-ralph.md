# 03. Escalate a Refuter hold to gpt-6.1-terra in ralph

Read `00-overview-and-contracts.md` first: D1–D8 and D14, and contracts C1–C6. This task
builds the escalation in `ralph` only, plus the one line of ralph-v2 that R10 forces (step 6).
Task 04 copies the rest into ralph-v2.

## Steps

1. **Schema.** Copy `docs/plans/refuter-escalation/assets/refute_escalation.schema.json` to
   `.fabro/workflows/_io/schemas/refute_escalation.schema.json`, byte for byte.

2. **Prompt.** Copy `docs/plans/refuter-escalation/assets/refute_escalate.md.j2` to
   `.fabro/workflows/ralph/prompts/refute_escalate.md.j2`, byte for byte.

3. **Manifest** (`.fabro/workflows/_io/manifest.json`, `workflows.ralph.stages`):
   - Add stage `refute_escalate` with C3's inputs, output and prompt, and C6's Sealed list.
   - Add C6's three files to the Sealed list of `refute` and of every ralph stage whose list
     names `/tmp/fabro/review/refute.json`.
   - Run `python3.11 ops/fabro-io-manifest.py generate`, so the `FABRO_IO_MANIFEST` blocks
     follow. `python3.11 ops/fabro-io-manifest.py check` then passes.

4. **The graph** (`.fabro/workflows/ralph/workflow.fabro`):
   - **Stylesheet.** Add C3's `.refute-escalate` line after `.refute`. Add a class-table
     comment entry after `.refute`'s, saying: gpt-6.1-terra, `reasoning_effort: high`; it
     judges only the Refuter's held findings and may clear one it shows is wrong; there is no
     fallback row, so a failure leaves the hold standing (ADR 0013, the 2026-12-08 amendment).
   - **Nodes.** Add `refute_escalate_prep` (C2), `refute_escalate` (C3) and
     `refute_escalate_gate` (C4, C5) after `refute_gate`. Each gets a `//` comment block in
     the file's style: what the node does, the contract it implements (name C2–C5 and
     `docs/plans/refuter-escalation/`), and why it always exits 0 (D8). The gate's comment
     says it never runs a command from the evidence, and why: the evidence is model output.
   - **Edges.** Make C1's change with `<hold target>` = `review_prep`, next to the existing
     `refute_gate` edges.
   - Write the shell for `/bin/sh` (dash): no bashisms. Read every JSON file with `jq`. Keep
     each `jq` program free of `any(g; cond)` with a multi-output `cond`: the images ship
     jq 1.6, where that form is false.

5. **`refute_prep`.** Append `$R/refute_held.json $R/refute_escalation.json
   $R/refute_escalation_checked.json` to its `rm -f $R/refute.json ...` line (C6).

6. **ralph-v2's `refute_prep`.** Make the same edit to the same line in
   `.fabro/workflows/ralph-v2/workflow.fabro`. It is an R10 copy of ralph's with no
   replacement, so `make check` fails until both match.

7. **`io-guard`.** Add `refute_escalate` to the matcher at `ralph/workflow.toml:265`.

8. **Gate tests** in `ops/gate_tests/test_ralph.py`. Build them from the existing Refuter
   tests at `:690-800`: real git in a scratch repository, with an `origin/main`; scripts staged
   from the graph; the visit stamped into `.io/stage.json`. The cases:
   - **Edges.** Every C1 edge is present, `refute_gate->review_prep context.refute_route=hold
     && context.loop_exhausted=false` is gone, and each new node has an unconditional edge.
   - **`refute_escalate_prep`.**
     - It skips with `tampering` when a `tampering` ruling exists, with `nothing_held` when
       every survivor is `met` and there is no defect, and with `no_survivors` when the
       survivors file is missing.
     - Otherwise it writes `refute_held.json`: ids `c1..`, `d1..` in file order, `round` from
       `refute_visits`, and no `met` criterion.
     - Every case exits 0.
   - **`refute_escalate_gate`: clears that hold.**
     - `met` with an existing `path:N`.
     - `met` with a backticked `grep` and with a backticked `git ls-files`.
     - `wrong` on a defect.
     - `pre_existing` with an `origin/main:path:N` that exists only on `origin/main`.
     - Together these give `cleared`: verdict `pass`, `refute_reason.txt` deleted, route file
       `pass`, and the published keys per C5.
   - **`refute_escalate_gate`: clears that fail and become upholds**, each with its `check`
     reason:
     - A path that does not exist.
     - A line past the file's end.
     - `met` on a defect, and `wrong` on a criterion.
     - `clear` with ground `none`.
     - A path with `..`.
     - A backticked command that is not in the read-only set.
   - **`refute_escalate_gate`: the evidence is never run.** Plant a clear whose evidence holds
     a backticked command that would create a file in the sandbox. Assert the file does not
     exist after the gate, and that the clear is upheld.
   - **`refute_escalate_gate`: the remaining outcomes.**
     - **`partial`.** The reason starts with "The refuter could not confirm the work is
       done: ", names only upheld items, and ends ` (1 cleared on escalation).`. The verdict
       stays `fail` and the route `hold`.
     - **Two different rulings for one id, and a held id with no ruling.** Both are upheld.
     - **An unknown id.** It is ignored.
     - **`invalid` (a receipt with the wrong visit).** Every item is upheld, the verdict and
       reason are untouched, and the route is `hold`.
     - Every case exits 0.
   - **One round in node order.** `refute_gate` on a fixture `refute.json` that holds on
     round 3, then `refute_escalate_prep`, a fixture escalation result clearing everything,
     then `refute_escalate_gate`. Then `review_gate`, with fixture reviews that report one
     error, routes as it does after a Refuter `pass` on round 3: the extra pass, ids `rvx*`.

## Done when

- The schema and prompt files equal their assets (`cmp` prints nothing).
- `make check` passes, including R10, R11, R12, the manifest check and the new gate tests.
- `grep -c 'refute_escalate' .fabro/workflows/ralph/workflow.fabro` is at least 10.
- Commit: `feat(ralph): escalate a Refuter hold to gpt-6.1-terra`.
