# 08. Review, deploy, watch, read

The reviewer's and the operator's. The builder stops after task 07.

## Review (before any push)

1. Read every commit of tasks 01–07 against 00. For each contract C1–C9, find the code that
   implements it, and the gate test that would go red without it.
2. Run `make check` (gawk first on `PATH`), `make check-host` (the `BASELINE` rows must match
   `fabro validate`), and the gate tests in a `python:3.11-slim-bookworm` container, for jq 1.6
   and dash: `make check` on the Mac passed three run-breaking bugs in an earlier series.
3. Trace a held run by hand through both graphs, in real node order: `refute_gate` (fail, round
   3) → `refute_escalate_prep` → `refute_escalate` → `refute_escalate_gate` → the hold target,
   for `cleared`, `partial`, `upheld`, `invalid` and a crashed gate. Confirm that `merge_gate`
   check 14 and `review_gate` see what C5 says.
4. On the host, confirm terra answers through fabro:
   `ssh andrew@10.10.0.32 'cd ~/fabro && docker compose exec -T fabro fabro model test -m gpt-6.1-terra'`
   must report provider `openai`.

## Deploy

1. Push to `main`. The workflow changes are live at the next fire.
2. From the deploy checkout at `origin/main`, run `make deploy-scheduler` and `make
   deploy-mcp`, so the first escalations are summarized with the new field.
3. Append a dated section to `~/.fabro-deploy/docs/FABRO-DEPLOYMENT-LOG.md`: the commits,
   the push time (the window start), and gpt-6.1-terra's per-million prices from the OpenAI
   console.

## Watch the first escalation

- Find it with `get_run` (a `refute_escalation` entry) or the scorecard row.
- Read its routing (`get_run_routing`, or `fabro events <run> -p`). Confirm:
  - `refute_gate` → `refute_escalate_prep` → `refute_escalate` → `refute_escalate_gate`, then
    the hold target;
  - terra served the stage, with no failover row;
  - the PR comment shows the *Escalation* block.
- A cleared escalation must leave a PR that the merge gates judged as a Refuter pass.

## The read: after 20 escalations or two weeks, whichever comes first

**Escalation numbers:**
- Escalations: cleared, partial, upheld and invalid.
- Terra failures and timeouts.
- `refute_escalate` wall time p50/p90/max. Re-derive D14's 20m from these.
- Cost per visit, from the OpenAI usage for gpt-6.1-terra over the window.

**Every cleared PR:**
- Did it merge?
- Did any operator commit or revert in the next 7 days touch a cleared finding's file or
  behaviour?

**Against the 2026-11-10..12-08 baseline:**
- Final Refuter holds with a PR: ralph 35, 33 merged by hand and 11 with an operator commit;
  ralph-v2 7, 6 merged by hand and 4 with an operator commit.
- Unverifiable-only first verdicts: ralph 10 of 248, ralph-v2 4 of 37. This shows the
  search-criteria fix.
- Refuter Tasks per run: ralph 148 in 83 runs, ralph-v2 22 in 13.

**Revert rule.** One cleared finding that was a real defect, and shipped, reverts the
escalation commits (tasks 03–05) while the grounds are re-examined. Record the case in the
deployment log and on the tracking issue. The prompt fixes (02) and the fallback (01) stand
on their own.
