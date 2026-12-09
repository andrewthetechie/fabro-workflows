# 07. ADR 0013 amendment, invariants and baselines

Read `00-overview-and-contracts.md` first. This task records tasks 01–06 where the next
agent looks. Each invariant row states the rule and why breaking it fails at runtime, in the
house format: a two-column table, rule then reason.

## Steps

1. **ADR 0013** (`docs/adr/0013-merge-gate-hardening.md`). Append a section after the last
   amendment: `## Amendment (2026-12-08): A Refuter hold escalates to gpt-6.1-terra`, with
   `**Status:** accepted (operator, 2026-12-08).`, then:
   - **Why.** 00's *Goal* numbers, in three or four sentences: the holds, the share merged
     by hand unchanged, and the classes of false hold.
   - **Decision.** In `ralph` and `ralph-v2`, a `fail` hold goes to `refute_escalate`, on
     gpt-6.1-terra. It may clear a held finding only on a checked ground (`met`, `wrong`,
     `pre_existing`), and a full clear is a pass. Name the three holds that never escalate,
     the absence of a fallback, and that the shared phase is unchanged. Point to
     `docs/plans/refuter-escalation/` for the contracts.
   - **Also.** ralph-v2's luna fallback is now `orfallback:qwen3.8-27b` alone (D6's family
     rule). The two prompt fixes are in both ralph packages, and their reason is D12.
   - **Consequences.** gpt-6.1-terra is a new hosted cost. Its price per visit is measured in
     the first two weeks (task 08), inside the $100 hosted budget. A cleared finding that
     shipped a real defect reverts this amendment's escalation (task 08's rule). The
     scorecard keeps the Refuter's own verdicts, and escalations are a separate row.

2. **`docs/agents/invariants-ralph.md`, *The Refuter*.** Add rows:
   - **Entry.** Only `refute_route=hold`, `loop_exhausted=false` and `refute_verdict=fail`
     reach `refute_escalate_prep`; an `invalid` hold keeps today's edge. Reason: an invalid
     result has no findings to judge, and an exhausted loop needs a human whatever is ruled.
   - **Fail closed.** `refute_escalate_prep` and `refute_escalate_gate` exit 0 on every path,
     and only a checked full clear writes `refute_verdict` = `pass` and the route `pass`.
     Reason: a non-zero exit routes to `stop_reason`, which ends a run the hold would have
     handed to a human.
   - **The checks.** The gate checks every clear's evidence by its ground, and never runs a
     command from the evidence. Reason: the evidence is model output, and running it would
     execute untrusted text (the reason ADR 0013 refused option 3 in #40).
   - **No fallback.** No `[run.model.fallbacks]` row is keyed `gpt-6.1-terra`. Reason: a
     fallback would hand the decision to a weaker or same-family model, which is the fault
     this stage corrects.
   - **Sealing.** C6's Sealed lists and the `io-guard` matcher entry, and that `refute_prep`
     deletes the three escalation files. Reason: a stale `refute_escalation_checked.json`
     from an earlier round would render as this round's rulings.
   - **The reason text.** A partial clear's `refute_reason.txt` keeps "The refuter could not
     confirm the work is done:". Reason: the scorecard buckets held PRs by the word
     "refuter".

3. **`docs/agents/invariants-ralph-v2.md`.** Add rows:
   - The three escalation nodes are R10 copies of ralph's, and `refute_escalate.md.j2` is in
     `R10_V2_PROMPTS`.
   - The escalation's edges go to `review_gate`, as v2's other hold does.
   - The `gpt-6-luna` fallback is `orfallback:qwen3.8-27b` alone. Reason: GLM is both hosted
     reviewers' family.

4. **`docs/agents/invariants-merge.md`.** Add one row: `rm_setup`'s `render_comment.sh` reads
   `review/refute_escalation_checked.json` only as a JSON array and writes `[]` otherwise, and
   only ralph and ralph-v2 write the file. Reason: a missing file must render every
   `backlog`, `pr-review` and `dependabot` comment byte for byte as before.

5. **`docs/README.md`.** In the `docs/plans/refuter-escalation/` row, replace "**Planned
   2026-12-08; nothing built.**" with "**Planned 2026-12-08, built 2026-12-NN, not pushed.**"
   (NN is the day you finish). In 00's *Status* line, replace "Not built." with "Built
   2026-12-NN, not pushed."

6. **`ops/check-host.sh` `BASELINE`.** Set `[ralph]` and `[ralph-v2]` to the counts C1 gives
   (`62 nodes, 161 edges` and `71 nodes, 182 edges`). If your own count of the graphs'
   node and edge declarations differs from C1, use your count, and say so in the report.

## Done when

- `grep -c 'Amendment (2026-12-08)' docs/adr/0013-merge-gate-hardening.md` is 1.
- `make check` passes.
- Commit: `docs(refuter-escalation): ADR 0013 amendment, invariants and baselines`.
- You have stopped, and reported what *Hard rule for this series* in 00 asks.
