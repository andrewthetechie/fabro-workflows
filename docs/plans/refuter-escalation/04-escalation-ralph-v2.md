# 04. Escalate a Refuter hold to gpt-6.1-terra in ralph-v2

Read `00-overview-and-contracts.md` first: C1, C3, C6 and C7. ralph-v2 runs the same
escalation as ralph, as copies that R10 holds to ralph's text.

## Steps

1. **Nodes.** Copy `refute_escalate_prep`, `refute_escalate` and `refute_escalate_gate` from
   `.fabro/workflows/ralph/workflow.fabro` into `.fabro/workflows/ralph-v2/workflow.fabro`
   after v2's `refute_gate`, scripts byte for byte. Above each one put a `// copy:
   ralph.<node>` line, as the file's other copies have.

2. **Stylesheet.** Add the `.refute-escalate` line after v2's `.refute` line, and a one-line
   entry in v2's class table: `.refute-escalate  gpt-6.1-terra: judges a Refuter hold, no
   fallback (refuter-escalation D3, D4)`.

3. **Edges.** Make C1's change with `<hold target>` = `review_gate`, next to v2's
   `refute_gate` edges (`:3659-3662`).

4. **Prompt.** Copy `.fabro/workflows/ralph/prompts/refute_escalate.md.j2` to
   `.fabro/workflows/ralph-v2/prompts/refute_escalate.md.j2`.

5. **Manifest** (`workflows.ralph-v2.stages`):
   - Add `refute_escalate`: C3's inputs and output, prompt path
     `.fabro/workflows/ralph-v2/prompts/refute_escalate.md.j2`, and C6's Sealed list built
     from v2's `refute` list.
   - Add C6's three files to v2's `refute` and to every v2 stage whose Sealed list names
     `/tmp/fabro/review/refute.json`.
   - Run `python3.11 ops/fabro-io-manifest.py generate`.

6. **`io-guard`.** Add `refute_escalate` to the matcher at `ralph-v2/workflow.toml:281`.

7. **R10** (`ops/check-graph-invariants.py`):
   - Add `"refute_escalate_prep"` and `"refute_escalate_gate"` to the tuple of nodes copied
     with no replacement in `R10_V2_COPIES` (`:1737-1746`).
   - Add `"refute_escalate"` to `R10_V2_PROMPTS` (`:1772`).

8. **Gate tests** in `ops/gate_tests/test_ralph_v2.py`:
   - **`C7_EDGES` (`:2478`).**
     - Replace `refute_gate`'s block with C1's: `refute_escalate_prep` on a fail hold,
       `review_gate` on an invalid hold, and the other edges as they are.
     - Add blocks for the three new nodes.
     - Extend the docstring of `test_the_issue_level_order_edges` with one sentence on the
       escalation.
   - **`IssueRound` (`:2634`).**
     - Add `refute_escalate_prep` and `refute_escalate_gate` to `self.nodes`.
     - Add a fixture method `escalation(*clear_ids)` that writes `refute_escalation.json` at
       the stage's visit: `clear` with ground `met` and evidence `src/a.txt:1` for each id
       named, `uphold` for the rest.
     - Add it to `fixtures()` under `refute_escalate`.
   - **The held-PR walk.** Update its expected visit order: after `refute_gate` it now runs
     `refute_escalate_prep,refute_escalate,refute_escalate_gate`, then `review_gate`. With no
     clear, the hold is as before.
   - **New walk: a held round-3 PR that the escalation clears.** The walk ends the round as a
     Refuter `pass` does: `review_gate` routes `pass`, or `tasks` with `rvx` ids when a review
     error exists, and `open_pr` finds `refute_verdict` = `pass`.
   - **New walk: an exhausted run.** It never reaches `refute_escalate_prep`.

## Done when

- `cmp` finds v2's three nodes' scripts (via R10) and the prompt identical to ralph's: `make
  check` passes, with R10, R11 and every gate test.
- `grep -c 'refute_escalate' .fabro/workflows/ralph-v2/workflow.fabro` is at least 10.
- Commit: `feat(ralph-v2): escalate a Refuter hold to gpt-6.1-terra`.
