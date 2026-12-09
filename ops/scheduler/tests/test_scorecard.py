"""The scorecard computation (issue #22) over a store seeded through its real writes."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from fabro_scheduler import scorecard
from fabro_scheduler.prfacts import PrFacts
from fabro_scheduler.store import RunOutcome, Store
from fabro_scheduler.summary import RefuteVerdict, RunSummary, StageStat, TaskValidation
from fabro_scheduler.usage import ModelUsage

REPO = "andrewthetechie/jelly-swipe"
OTHER = "andrewthetechie/writers-app"
T0 = datetime(2026, 10, 5, 0, 0, tzinfo=UTC)  # a Monday
WINDOW = (T0, T0 + timedelta(days=7))


@pytest.fixture
def store(tmp_path) -> Store:
    opened = Store(tmp_path / "scheduler.db")
    yield opened
    opened.close()


def run(store, run_id, *, hours=2.0, at=T0 + timedelta(hours=1), repo=REPO, pr=None,
        merged=None, kind="succeeded", reason="completed", workflow="backlog"):
    store.acquire_lease(
        coder_pool="coders-a", repo=repo, issue_number=1, run_id=run_id, dispatched_at=at,
        workflow=workflow,
    )
    store.archive_and_release_lease(
        run_id,
        RunOutcome(
            kind=kind, reason=reason, finished_at=at + timedelta(hours=hours),
            pr_lookup="found" if pr else "none", pr_number=pr,
            pr_url=f"https://github.com/{repo}/pull/{pr}" if pr else None, merged=merged,
            hosted_tokens=1000, hosted_cost_usd_micros=2_500_000,
        ),
    )


def facts(*, state="open", labels=("agent-authored",), reason=None, report="complete",
          operator=0, approved=False, handoff=False, created="2026-10-05T03:00:00Z",
          merged_at=None):
    return PrFacts(
        state=state, created_at=created, merged_at=merged_at, closed_at=merged_at,
        labels=tuple(labels), additions=1, deletions=1, commits=5, operator_commits=operator,
        report=report, reason=reason, queue_approved=approved, queue_handoff=handoff,
    )


def summary(run_id, stages, *, terminal="exit_node", failovers=None, refute=(),
            task_validations=(), unchecked=0, untested=0, final_routes=(),
            post_iterations=0, loop_exhausted=False, task_sources=None, plan_uncovered=None,
            plan_uncovered_not_met=None, refute_escalation=()):
    return RunSummary(
        run_id=run_id,
        stages={s.node_id: s for s in stages},
        failovers=Counter(failovers or {}),
        path=["a>b"],
        terminal_node=terminal,
        refute=list(refute),
        events=10,
        refute_escalation=list(refute_escalation),
        task_validations=list(task_validations),
        task_validation_unchecked=unchecked,
        task_validation_untested=untested,
        final_routes=list(final_routes),
        post_iterations=post_iterations,
        loop_exhausted=loop_exhausted,
        task_sources=Counter(task_sources or {}),
        plan_uncovered=plan_uncovered,
        plan_uncovered_not_met=plan_uncovered_not_met,
    )


def visit(mode, minutes, *, ok=True, reason=""):
    return TaskValidation(mode=mode, reason_class=reason, ok=ok, ms=int(minutes * 60_000))


def compute(store):
    return scorecard.compute(store.scorecard_rows(*WINDOW), *WINDOW)


def test_plan_coverage_shadow_aggregate(store):
    """Issue #74 (shadow): the window counts the runs with a coverage count, the uncovered ones
    (>0) and the ones that could not be measured (-1), and joins the uncovered runs to their
    PR's workflow merge and to a Refuter `not_met` on an uncovered criterion."""
    run(store, "R1", pr=1, merged=True, workflow="ralph")
    store.save_pr_facts(REPO, 1, facts(state="merged", merged_at="2026-10-05T05:00:00Z"))
    store.save_run_summary(summary("R1", [], plan_uncovered=2, plan_uncovered_not_met=1))
    run(store, "R2", pr=2, merged=False, workflow="ralph")
    store.save_pr_facts(REPO, 2, facts(reason="held", report="blocked"))
    # a not_met on a covered criterion is not the one the measurement asks about
    store.save_run_summary(summary(
        "R2", [], refute=[RefuteVerdict("fail", True, None, None, 1, 0, 0)],
        plan_uncovered=1, plan_uncovered_not_met=0))
    run(store, "R3", pr=3, merged=True, workflow="ralph")
    store.save_pr_facts(REPO, 3, facts(state="merged", merged_at="2026-10-05T05:00:00Z"))
    store.save_run_summary(summary("R3", [], plan_uncovered=0, plan_uncovered_not_met=0))
    run(store, "R4", pr=4, merged=False, workflow="ralph")
    store.save_run_summary(summary("R4", [], plan_uncovered=-1))
    run(store, "R5", pr=5, merged=False, workflow="ralph")
    store.save_run_summary(summary("R5", []))

    card = compute(store)
    assert card.plan_coverage == scorecard.PlanCoverageLine(
        runs=4, uncovered=2, merged=1, not_met=1, unmeasured=1)
    assert ("| Plan coverage (shadow) | runs 4: uncovered 2 (merged 1, Refuter not_met on an"
            " uncovered criterion 1), not measured 1 |") in scorecard.to_markdown(card)
    assert scorecard.to_json(card)["plan_coverage"]["not_met"] == 1


def test_merge_attribution_and_held_reasons(store):
    run(store, "R1", pr=1, merged=True)  # the merge phase merged it
    run(store, "R2", pr=2, merged=False)  # queued, then the merge queue merged it
    run(store, "R3", pr=3, merged=False)  # queued, handed off, merged by hand
    run(store, "R4", pr=4, merged=False)  # architecture, held, merged by hand
    run(store, "R5", pr=5, merged=False)  # held by the refuter, still open
    run(store, "R6", pr=6, merged=False)  # facts not read yet
    run(store, "R7", pr=5, merged=False)  # a second run on PR 5: one PR, not two
    store.save_pr_facts(REPO, 1, facts(state="merged", merged_at="2026-10-05T05:00:00Z"))
    store.save_pr_facts(REPO, 2, facts(state="merged", approved=True, report="queued",
                                       merged_at="2026-10-05T04:00:00Z"))
    store.save_pr_facts(REPO, 3, facts(state="merged", approved=True, handoff=True,
                                       report="queued", reason="CI is red",
                                       merged_at="2026-10-05T13:00:00Z"))
    store.save_pr_facts(REPO, 4, facts(state="merged", labels=("architecture",),
                                       reason="This PR implements an Architecture issue (label architecture).",
                                       operator=2, merged_at="2026-10-05T23:00:00Z"))
    store.save_pr_facts(REPO, 5, facts(reason="The refuter could not confirm the work is done.",
                                       report="blocked", operator=1))

    card = compute(store)
    assert card.runs == 7
    assert card.prs == 6
    assert card.merged_workflow == 2
    assert card.merged_operator == 2
    assert card.open == 1
    assert card.unknown == 1
    assert card.architecture_prs == 1 and card.architecture_merged_workflow == 0
    assert card.other_prs == 5 and card.other_merged_workflow == 2
    assert card.held == {"CI": 1, "architecture": 1, "refuter": 1, "not read yet": 1}
    assert card.operator_commit_prs == 2 and card.operator_commits == 3
    assert card.merge_rate == pytest.approx(2 / 6)
    assert card.box_hours == pytest.approx(14.0)
    assert card.box_hours_per_merge == pytest.approx(7.0)
    assert card.time_to_merge_hours["architecture"].count == 1
    assert card.time_to_merge_hours["architecture"].p50 == pytest.approx(20.0)
    other = card.time_to_merge_hours["other"]
    assert other.count == 3
    assert other.p50 == pytest.approx(2.0)  # 1, 2 and 10 hours
    assert other.p90 == pytest.approx(8.4)
    assert card.hosted_tokens == 7000
    assert card.hosted_cost_usd == pytest.approx(17.5)


@pytest.mark.parametrize(
    ("reason", "bucket"),
    [
        ("This PR implements an Architecture issue (label architecture). ADR 0012 requires a human to merge it.", "architecture"),
        ("The PR carries the do-not-merge label, so a human merges it.", "do-not-merge"),
        ("The refuter wrote an invalid result twice", "refuter"),
        ("Diff hygiene blocked: test_deleted", "diff hygiene"),
        ("The risk rating is missing or above 3; a human must merge this PR.", "risk"),
        ("A commit on this PR was not authored by the automation; a human must merge it.", "authorship"),
        ("There are unfixed findings; a human must merge this PR.", "unfixed findings"),
        ("The review did not end in a mergeable state.", "review needs human"),
        ("The review did not end in a mergeable state (needs_human): the loop ran out with Tasks unpassed.", "review needs human"),
        ("The review did not end in a mergeable state (needs_human): the Refuter held the merge.", "refuter"),
        ("The review did not end in a mergeable state (needs_human): 2 checks failed.", "review needs human"),
        ("Reviewers have requested changes on this PR.", "review threads"),
        ("Auto-merge is off for this repository.", "auto-merge off"),
        ("git push --force-with-lease was rejected: the PR branch moved", "branch moved"),
        ("CI failed twice after fixes", "CI"),
        ("retryable: standards failed (transient_infra)", "stage failed"),
        ("retryable: review_fix failed (transient_infra): timed out", "timeout"),
        ("The merge was blocked, but no reason was recorded.", "unspecified"),
        ("unspecified", "unspecified"),
        ("Something new entirely", "other"),
        # #92: the counters' reason can end with what the Refuter's rulings cleared, and
        # refute_prep's says they were dropped. Both are hygiene holds.
        (
            "Diff hygiene blocks the merge: asserts_removed=1. Samples: tests/test_a.py:2"
            " asserts_removed `assert f()` (2 hit(s) cleared by refuter rulings)",
            "diff hygiene",
        ),
        (
            "Diff hygiene blocks the merge: tests_deleted=1. The refuter rulings were dropped,"
            " because the checkout changed after the counters ran, so no hit is cleared.",
            "diff hygiene",
        ),
        (
            "The CI fix was not pushed: after it, the diff-hygiene counters block the merge. Diff"
            " hygiene blocks the merge: asserts_removed=1 (1 hit(s) cleared by refuter rulings)",
            "diff hygiene",
        ),
        (
            "The refuter could not confirm the work is done: not_met: the diff hygiene note is kept.",
            "refuter",
        ),
    ],
)
def test_reason_buckets(store, reason, bucket):
    run(store, "R1", pr=1, merged=False)
    store.save_pr_facts(REPO, 1, facts(reason=reason))
    assert compute(store).held == {bucket: 1}


def test_held_without_a_reason(store):
    run(store, "R1", pr=1)
    run(store, "R2", pr=2)
    run(store, "R3", pr=3)
    store.save_pr_facts(REPO, 1, facts(report=None))
    store.save_pr_facts(REPO, 2, facts(report="queued", approved=True))
    store.save_pr_facts(REPO, 3, facts(report="complete"))
    assert compute(store).held == {"no report": 1, "queued": 1, "no reason recorded": 1}


def test_lease_share_splits_box_and_idle_time(store):
    run(store, "R1", hours=10.0)
    hour = 3_600_000
    store.save_run_summary(summary("R1", [
        StageStat("coder", "agent", 2, 3 * hour, 3 * hour),
        StageStat("improve", "agent", 2, 2 * hour, 2 * hour),
        StageStat("spec", "agent", 1, hour // 2, 0),
        StageStat("validate", "command", 2, hour, 0),
        StageStat("review_merge.standards", "agent", 1, hour // 2, 0),
        StageStat("review_merge.review_fix", "agent", 1, hour, hour // 2),
        StageStat("human_rescue", "human", 1, hour, 0),
        StageStat("prep", "command", 1, hour // 2, 0),
    ]))
    run(store, "R2", hours=5.0)  # not summarized: excluded from the share

    card = compute(store)
    assert card.runs_summarized == 1
    assert card.lease_hours_summarized == pytest.approx(10.0)
    assert card.lease_hours == pytest.approx({
        "writing code": 3.5, "improve": 2.0, "hosted agents": 0.5, "validate": 1.0,
        "merge phase": 1.0, "human gates": 1.0, "other commands": 0.5, "overhead": 0.5,
    })
    assert sum(card.lease_share().values()) == pytest.approx(1.0)


def test_timeouts_failovers_and_runs_with_no_pr(store):
    run(store, "R1", hours=3.0)
    run(store, "R2", hours=1.0, kind="failed", reason="cancelled")
    run(store, "R3", hours=1.0)
    run(store, "R4", pr=9)
    store.save_run_summary(summary(
        "R1",
        [StageStat("improve", "agent", 3, 1, 1, timeouts=2)],
        terminal="human_rescue",
        failovers={("spec", "kimi/kimi-k3", "zai/glm-5.3", "access_denied"): 3},
    ))
    store.save_run_summary(summary(
        "R3",
        [StageStat("improve", "agent", 1, 1, 1, timeouts=1)],
        terminal="human_rescue",
        failovers={("spec", "kimi/kimi-k3", "zai/glm-5.3", "access_denied"): 1},
    ))
    store.save_summary_failure("R2", "missing", "404")

    card = compute(store)
    assert card.timeouts == {"improve": 3}
    assert card.failovers == [
        scorecard.FailoverLine("spec", "kimi/kimi-k3", "zai/glm-5.3", "access_denied", 2)
    ]
    assert card.no_pr == [
        scorecard.NoPrLine("human_rescue", 2, pytest.approx(4.0)),
        scorecard.NoPrLine("not summarized", 1, pytest.approx(1.0)),
    ]
    assert card.endings == {"no PR": 2, "cancelled": 1, "PR opened": 1}


def test_refuter_line(store):
    verdicts = {
        "R1": [RefuteVerdict("pass", False)],
        "R2": [RefuteVerdict("fail", True), RefuteVerdict("pass", False)],
        "R3": [RefuteVerdict("fail", True), RefuteVerdict("fail", True)],
        "R4": [RefuteVerdict("fail", False)],
        "R5": [RefuteVerdict("fail", None)],
        "R6": [RefuteVerdict("invalid", False)],
        "R7": [],
        "R8": [RefuteVerdict("fail", False), RefuteVerdict("pass", False)],  # a defect-only fix turn (#36)
    }
    for run_id, refute in verdicts.items():
        run(store, run_id)
        store.save_run_summary(summary(run_id, [], refute=refute))
    assert compute(store).refute == scorecard.RefuteLine(
        runs=7, first_pass=1, first_fail_not_met=2, first_fail_defects=0,
        first_fail_unverifiable_only=0, first_fail_other_unknown=2,
        first_fail_unknown=1, first_invalid=1, fix_turns=3, fix_cleared=2,
        first_ci_credited=0, first_ci_credited_runs=0,
    )


def test_refuter_line_three_buckets():
    # #40: a not_met-False fail is unverifiable-only when unverifiable_only is true,
    # defects when it is false, and other (unknown) when it is absent.
    line = scorecard._refute_line([
        '[{"verdict": "fail", "not_met": false, "unverifiable_only": true}]',
        '[{"verdict": "fail", "not_met": false, "unverifiable_only": false}]',
        '[{"verdict": "fail", "not_met": false}]',
    ])
    assert line.first_fail_unverifiable_only == 1
    assert line.first_fail_defects == 1
    assert line.first_fail_other_unknown == 1
    assert line.first_fail_unknown == 0


def test_refuter_line_old_row_lands_in_other():
    # A row stored before #40 carried only {verdict, not_met}; its fail with not_met
    # False has no unverifiable_only, so it lands in "other", never unverifiable-only.
    line = scorecard._refute_line(['[{"verdict": "fail", "not_met": false}]'])
    assert line.first_fail_other_unknown == 1
    assert line.first_fail_unverifiable_only == 0
    assert line.first_fail_defects == 0


def test_refuter_line_ci_credited_sums():
    # #40: first_ci_credited sums the per-run ci_credited counts, over first verdicts
    # that carry one (None or absent is skipped).
    line = scorecard._refute_line([
        '[{"verdict": "pass", "not_met": false, "unverifiable_only": false, "ci_credited": 3}]',
        '[{"verdict": "fail", "not_met": false, "unverifiable_only": false, "ci_credited": 2}]',
        '[{"verdict": "fail", "not_met": false, "unverifiable_only": true}]',
        '[{"verdict": "fail", "not_met": false, "unverifiable_only": false}]',
    ])
    assert line.first_ci_credited == 5
    assert line.first_ci_credited_runs == 2


def test_refuter_line_sums_the_hygiene_rulings_over_every_verdict(store):
    """#92: the three ruling counts are summed over ALL of a run's verdicts, because in `ralph`
    a later round rules again. A run that carries the counts on any verdict is a carrying run;
    a run from before the rulings adds nothing to any count."""
    verdicts = {
        "R1": [RefuteVerdict("pass", False, None, None, 2, 1, 0),
               RefuteVerdict("fail", True, None, None, 0, 2, 0)],
        "R2": [RefuteVerdict("pass", False, None, None, 0, 0, 1)],
        "R3": [RefuteVerdict("pass", False)],  # summarized before the rulings
        "R4": [RefuteVerdict("fail", True)],
    }
    for run_id, refute in verdicts.items():
        run(store, run_id)
        store.save_run_summary(summary(run_id, [], refute=refute))
    refute = compute(store).refute
    assert (refute.hygiene_cleared, refute.hygiene_unsure, refute.hygiene_tampering) == (2, 3, 1)
    assert refute.hygiene_runs == 2
    assert refute.ruled_merges == 0 and refute.ruled_merge_runs == []



def test_the_escalation_rows_count_visits_by_outcome_and_what_became_of_cleared_prs(store):
    """refuter-escalation task 06: visits by outcome over every run's escalation rows, and the
    runs with a `cleared` one joined to `pr_facts` the way the PR rows join it: merged (by
    the workflow or by hand) and with an operator commit. A run with a NULL column is from
    before the escalation and is not one of the runs; the Refuter's own rows do not move."""
    from fabro_scheduler.summary import RefuteEscalation

    def escalations(run_id, pr=None, merged=None, *, fact=None, passes=(), workflow="ralph"):
        run(store, run_id, pr=pr, merged=merged, workflow=workflow)
        if fact is not None:
            store.save_pr_facts(REPO, pr, fact)
        store.save_run_summary(summary(run_id, [], refute_escalation=list(passes)))

    escalations("R1", pr=1, merged=True,
                fact=facts(state="merged", operator=2, merged_at="2026-10-05T05:00:00Z"),
                passes=[RefuteEscalation("upheld", 0, 2), RefuteEscalation("cleared", 1, 0)])
    escalations("R2", pr=2, fact=facts(),
                passes=[RefuteEscalation("partial", 1, 1), RefuteEscalation("invalid", None, None)])
    escalations("R3", passes=[RefuteEscalation("cleared", 2, 0)])  # no PR
    escalations("R4", pr=4, merged=False,  # merged by hand, no operator commit
                fact=facts(state="merged", merged_at="2026-10-05T06:00:00Z"),
                passes=[RefuteEscalation("cleared", 1, 0), RefuteEscalation("cleared", 1, 0)])
    escalations("R5", pr=5)  # a run with no escalation visit: []
    run(store, "R6", pr=6)  # summarized before the escalation: a NULL column
    store._conn.execute(
        "INSERT INTO run_summary (run_id, status, summarized_at, terminal_node, refute)"
        " VALUES ('R6', 'ok', ?, 'x', '[]')", (T0.isoformat(),))
    store._conn.commit()

    card = compute(store)
    e = card.escalation
    assert (e.visits, e.cleared, e.partial, e.upheld, e.invalid, e.runs) == (7, 4, 1, 1, 1, 4)
    assert (e.cleared_runs, e.cleared_merged, e.cleared_operator_commit) == (3, 2, 1)

    text = scorecard.to_markdown(card)
    assert "| Refuter escalations: visits / cleared / partial / upheld / invalid | 7 / 4 / 1 / 1 / 1 over 4 run(s) |" in text
    assert ("| Escalation-cleared runs: merged / with an operator commit | 2 of 3 cleared run(s)' PRs"
            " merged, 1 with an operator commit |") in text
    out = scorecard.to_json(card)
    assert out["escalation"] == {
        "visits": 7, "cleared": 4, "partial": 1, "upheld": 1, "invalid": 1, "runs": 4,
        "cleared_runs": 3, "cleared_merged": 2, "cleared_operator_commit": 1,
    }
    # D10: the Refuter's own verdicts are read from `refute` alone, which is empty here.
    assert card.refute.runs == 0 and card.refute.ruled_merges == 0


def test_a_window_before_the_escalation_says_so(store):
    """No run with an escalation row: zero everywhere, and the markdown says no run
    escalated rather than showing a bare `0 run(s)`."""
    run(store, "R1", pr=1, merged=True)
    store.save_run_summary(summary("R1", []))
    card = compute(store)
    assert card.escalation == scorecard.EscalationLine()
    assert ("| Refuter escalations: visits / cleared / partial / upheld / invalid | 0 / 0 / 0 / 0 / 0"
            " over 0 run(s); no run in this window escalated |" in scorecard.to_markdown(card))
    assert ("| Escalation-cleared runs: merged / with an operator commit | 0 of 0 cleared run(s)' PRs"
            " merged, 0 with an operator commit |" in scorecard.to_markdown(card))


def test_a_ruled_merge_is_counted_and_listed_with_its_link_and_run_id(store):
    """#92: a PR the workflow merged whose run cleared a hygiene hit is a ruled merge, and is
    listed with its repository, PR number, PR link, run id and cleared count in the markdown
    and the JSON."""
    run(store, "R1", pr=1, merged=True)
    store.save_pr_facts(REPO, 1, facts(state="merged", merged_at="2026-10-05T05:00:00Z"))
    store.save_run_summary(summary("R1", [], refute=[
        RefuteVerdict("fail", True, None, None, 2, 1, 0),  # round 1 cleared two, one unsure
        RefuteVerdict("pass", False, None, None, 1, 0, 0),  # round 2 cleared one more
    ]))
    card = compute(store)
    assert card.refute.ruled_merges == 1
    assert card.refute.ruled_merge_runs == [scorecard.RuledMergeRun(REPO, 1, "R1", 3)]

    text = scorecard.to_markdown(card)
    assert (f"| {REPO} | [#1](https://github.com/{REPO}/pull/1) | `R1` | 3 |" in text)
    assert "| Ruled merges | 1 PR(s) the workflow merged on a cleared hit (1 run(s)) |" in text

    out = scorecard.to_json(card)
    assert out["refute"]["ruled_merges"] == 1
    assert out["refute"]["ruled_merge_runs"] == [{
        "repo": REPO, "pr_number": 1, "run_id": "R1", "cleared": 3,
        "url": f"https://github.com/{REPO}/pull/1",
    }]


def test_a_ruled_pr_the_operator_merged_is_not_a_ruled_merge(store):
    """#92: the clear still counts as a cleared hit, but a PR the operator merged by hand is
    not a merge that relied on a ruling, so it is neither counted nor listed."""
    run(store, "R1", pr=1, merged=False)
    store.save_pr_facts(
        REPO, 1, facts(state="merged", reason="Diff hygiene blocked: tests_deleted",
                       merged_at="2026-10-05T05:00:00Z"),
    )
    store.save_run_summary(summary("R1", [], refute=[RefuteVerdict("pass", False, None, None, 1, 0, 0)]))
    card = compute(store)
    assert card.refute.hygiene_cleared == 1
    assert card.refute.ruled_merges == 0 and card.refute.ruled_merge_runs == []
    assert "pull/1" not in scorecard.to_markdown(card)


def test_a_ruled_merge_needs_a_cleared_hit_on_a_summarized_run_of_the_pr(store):
    """#92: an open PR with a cleared hit, a merged PR whose hits were all `unsure` or
    `tampering`, and a merged PR from before the rulings are none of them ruled merges."""
    run(store, "R1", pr=1)  # still open
    run(store, "R2", pr=2, merged=True)  # nothing cleared
    run(store, "R3", pr=3, merged=True)  # before the rulings
    for run_id, verdict in (
        ("R1", RefuteVerdict("pass", False, None, None, 1, 0, 0)),
        ("R2", RefuteVerdict("pass", False, None, None, 0, 1, 1)),
        ("R3", RefuteVerdict("pass", False)),
    ):
        store.save_run_summary(summary(run_id, [], refute=[verdict]))
    card = compute(store)
    assert card.refute.ruled_merges == 0 and card.refute.ruled_merge_runs == []


def test_a_pr_two_runs_ruled_on_is_one_ruled_merge_and_two_lines(store):
    """#92: the count is PRs, the list is runs, so a second run on the same PR is found too.
    The list is ordered by repository, PR and run, not by when the runs were dispatched."""
    run(store, "R3", repo=OTHER, pr=9, merged=True, at=T0 + timedelta(minutes=30))
    run(store, "R1", pr=5, merged=False, at=T0 + timedelta(hours=1))
    run(store, "R2", pr=5, merged=True, at=T0 + timedelta(hours=5))  # the run that merged it
    store.save_run_summary(summary("R1", [], refute=[RefuteVerdict("fail", True, None, None, 1, 0, 0)]))
    store.save_run_summary(summary("R2", [], refute=[RefuteVerdict("pass", False, None, None, 2, 0, 0)]))
    store.save_run_summary(summary("R3", [], refute=[RefuteVerdict("pass", False, None, None, 4, 0, 0)]))
    card = compute(store)
    assert card.refute.ruled_merges == 2
    assert card.refute.ruled_merge_runs == [
        scorecard.RuledMergeRun(REPO, 5, "R1", 1),
        scorecard.RuledMergeRun(REPO, 5, "R2", 2),
        scorecard.RuledMergeRun(OTHER, 9, "R3", 4),
    ]
    assert "| Ruled merges | 2 PR(s) the workflow merged on a cleared hit (3 run(s)) |" in (
        scorecard.to_markdown(card)
    )


def test_a_window_with_no_carrying_run_shows_zero_rulings_and_no_list(store):
    run(store, "R1", pr=1, merged=True)
    store.save_run_summary(summary("R1", [], refute=[RefuteVerdict("pass", False)]))
    card = compute(store)
    assert (card.refute.hygiene_cleared, card.refute.hygiene_unsure, card.refute.hygiene_tampering) == (0, 0, 0)
    assert card.refute.hygiene_runs == 0
    assert card.refute.ruled_merges == 0 and card.refute.ruled_merge_runs == []
    text = scorecard.to_markdown(card)
    assert ("| Refuter hygiene rulings: hits cleared / unsure / tampering | 0 / 0 / 0 over 0 runs"
            " that carry them; no run in this window publishes them |") in text
    assert "| Ruled merges | 0 PR(s) the workflow merged on a cleared hit (0 run(s)) |" in text
    assert "Ruled merges (" not in text and "| Hits cleared |" not in text


def test_window_is_by_dispatch_time_and_repos_are_listed(store):
    run(store, "IN", at=T0 + timedelta(days=1), repo=OTHER, hours=4.0, pr=3, merged=True)
    run(store, "IN2", at=T0 + timedelta(days=2), hours=1.0)
    run(store, "BEFORE", at=T0 - timedelta(hours=1))
    run(store, "AFTER", at=T0 + timedelta(days=7))
    card = compute(store)
    assert card.runs == 2
    assert card.repos == [
        scorecard.RepoLine(OTHER, 1, pytest.approx(4.0), 1, 1),
        scorecard.RepoLine(REPO, 1, pytest.approx(1.0), 0, 0),
    ]


def test_empty_window(store):
    card = compute(store)
    assert card.runs == 0 and card.prs == 0
    assert card.merge_rate is None and card.box_hours_per_merge is None
    assert all(v == 0 for v in card.lease_share().values())
    assert "| PRs opened / merged by the workflow | 0 / 0 (n/a) |" in scorecard.to_markdown(card)


def test_markdown_carries_every_metric_row(store):
    run(store, "R1", pr=1, merged=True)
    store.save_pr_facts(REPO, 1, facts(state="merged", merged_at="2026-10-05T05:00:00Z"))
    text = scorecard.to_markdown(compute(store))
    for heading in (
        "PRs opened / merged by the workflow",
        "Non-architecture merged by the workflow",
        "Held PRs, by reason",
        "PRs with operator commits before merge",
        "Box-hours per merged PR",
        "Lease share: writing code / improve / idle",
        "Idle by phase",
        "Timeouts by node",
        "Provider failovers by node and reason",
        "Runs with no PR, by terminal node",
        "Refuter first verdicts",
        "Refuter hygiene rulings",
        "Ruled merges",
        "Open to merge",
    ):
        assert f"| {heading}" in text
    assert "not summarized yet" in text  # R1 has no summary
    assert text.startswith("Factory scorecard, 2026-10-05 to 2026-10-11 (1 runs, 0 summarized)")


def test_json_is_serializable(store):
    import json

    run(store, "R1", pr=1, merged=True)
    out = scorecard.to_json(compute(store))
    json.dumps(out)
    assert out["merge_rate"] == 1.0
    assert out["start"] == T0.isoformat()


def test_week_windows_are_iso_weeks_oldest_first():
    now = datetime(2026, 10, 14, 15, 0, tzinfo=UTC)  # a Wednesday
    windows = scorecard.week_windows(now, 3)
    assert [start.date().isoformat() for start, _ in windows] == [
        "2026-09-28", "2026-10-05", "2026-10-12",
    ]
    assert all(end - start == timedelta(days=7) for start, end in windows)


def test_tokens_by_model(store):
    run(store, "R1")
    run(store, "R2")
    run(store, "R3")  # summarized, model usage not read yet
    run(store, "OUT", at=T0 - timedelta(days=1))  # outside the window
    for run_id in ("R1", "R2", "R3", "OUT"):
        store.save_run_summary(summary(run_id, [StageStat("coder", "agent", visits=1)]))
    glm = lambda i, o, c: ModelUsage("zai", "glm-5.3", 2, i, o, 0, 0, c)
    box = ModelUsage("box-a", "deepseek", 3, 9000, 500, 400, 100, None)
    store.save_model_usage("R1", [box, glm(1000, 100, 2_000_000)])
    store.save_model_usage("R2", [glm(500, 50, 1_000_000)])
    store.save_model_usage("OUT", [glm(10**9, 0, 9)])
    card = compute(store)
    assert card.models_runs == 2
    by_name = {m.name: m for m in card.models}
    assert [m.name for m in card.models] == ["box-a/deepseek", "zai/glm-5.3"]
    assert by_name["box-a/deepseek"].local and not by_name["zai/glm-5.3"].local
    g = by_name["zai/glm-5.3"]
    assert (g.runs, g.stages, g.input_tokens, g.output_tokens, g.total_tokens) == (2, 4, 1500, 150, 1650)
    assert g.cost_usd == 3.0 and by_name["box-a/deepseek"].cost_usd is None
    assert abs(sum(m.share for m in card.models) - 1.0) < 1e-9
    text = scorecard.to_markdown(card)
    assert "Tokens by model (2 of 3 runs read)" in text
    assert "| zai/glm-5.3 | hosted | 2 | 4 | 1.50k | 150 | 0 | 1.65k | 14% | $3.00 |" in text
    assert "| box-a/deepseek | local | 1 | 3 | 9.00k | 500 | 500 | 10.0k | 86% | n/a |" in text


def test_token_formatting():
    assert [scorecard.tokens(n) for n in (0, 950, 12_345, 4_560_000, 1_200_000_000)] == [
        "0", "950", "12.3k", "4.56M", "1.20B"]


# --- task validation and final validation (ADR 0025, C9) -----------------------------


def test_task_validation_row_and_red_final_rate(store):
    run(store, "R1")
    run(store, "R2")
    run(store, "R3")  # not summarized: not counted anywhere
    store.save_run_summary(summary(
        "R1",
        [StageStat("validate", "command", 2, 0, 0), StageStat("open_pr_prep", "command", 1, 0, 0)],
        task_validations=[visit("scoped", 3.0), visit("scoped", 5.0, ok=False)],
        unchecked=4,
        final_routes=["pr"],
    ))
    store.save_run_summary(summary(
        "R2",
        [StageStat("validate", "command", 3, 0, 0), StageStat("open_pr_prep", "command", 2, 0, 0)],
        task_validations=[
            visit("full", 20.0, ok=False, reason="unowned_test"),
            visit("legacy", 24.0),
            visit("timeout", 30.0, ok=False),
        ],
        final_routes=["fix", "pr"],  # open_pr_prep was visited twice: the first counts
    ))
    card = compute(store)
    row = card.task_validation
    assert row.visits == 5
    assert row.by_mode == {"scoped": 2, "full": 1, "legacy": 1, "timeout": 1}
    assert row.mode_minutes["scoped"].p50 == pytest.approx(4.0)
    assert row.mode_minutes["full"].p50 == pytest.approx(20.0)
    assert row.all_minutes.p50 == pytest.approx(20.0)  # 3, 5, 20, 24, 30 minutes
    assert row.full_reasons == {"unowned_test": 1}
    assert row.red == {"scoped": 1, "full": 1, "timeout": 1}
    assert row.unchecked == 4  # 4 over 2 scoped visits
    final = card.final_validation
    assert final.reached == 2
    assert final.routes == {"pr": 1, "fix": 1}
    assert final.red_rate == pytest.approx(0.5)
    text = scorecard.to_markdown(card)
    assert "| Task validation: visits by mode" in text
    assert "| Task validation: full visits by reason | unowned_test 1 |" in text
    assert "| Task validation: unchecked files | 4 (2.0 per scoped visit) |" in text
    assert "| Final validation: verdicts / first route | 2 / pr 1, fix 1 (red 50%) |" in text


def test_task_validation_row_is_empty_without_summaries(store):
    run(store, "R1")
    card = compute(store)
    assert card.task_validation.visits == 0
    assert card.task_validation.all_minutes.p50 is None
    assert card.final_validation.reached == 0
    assert card.final_validation.red_rate is None
    text = scorecard.to_markdown(card)
    assert "| Task validation: visits by mode (p50/p90 min) | none; all 0 (n/a/n/a min) |" in text
    assert "| Task validation: red visits by mode | none |" in text


def test_repo_filter_narrows_every_series(store):
    run(store, "R1", repo=REPO, pr=1)
    run(store, "R2", repo=OTHER, pr=2)
    store.save_run_summary(summary(
        "R1", [StageStat("validate", "command", 1, 0, 0)],
        task_validations=[visit("scoped", 3.0)], final_routes=["pr"],
    ))
    store.save_run_summary(summary(
        "R2", [StageStat("validate", "command", 1, 0, 0)],
        task_validations=[visit("full", 30.0, ok=False, reason="no_config")],
        final_routes=["draft"],
    ))
    store.save_model_usage("R1", [ModelUsage("zai", "glm-5.3", 1, 1, 1, 0, 0, None)])
    store.save_model_usage("R2", [ModelUsage("box-a", "deepseek", 1, 5, 5, 0, 0, None)])
    card = scorecard.compute(store.scorecard_rows(*WINDOW), *WINDOW, repo=OTHER)
    assert card.runs == 1
    assert [line.repo for line in card.repos] == [OTHER]
    assert [m.name for m in card.models] == ["box-a/deepseek"]
    assert card.task_validation.by_mode == {"full": 1}
    assert card.task_validation.full_reasons == {"no_config": 1}
    assert card.final_validation.routes == {"draft": 1}


def test_a_run_with_no_recorded_route_is_not_a_red_final(store):
    # Before #35 (2026-10-13 22:13Z) open_pr_prep published no final_route. Such a run
    # reached Final validation but says nothing about its verdict, so it must not count
    # as red: a baseline window before #35 read "red 100%" (live, 2026-10-14).
    run(store, "R1")
    run(store, "R2")
    store.save_run_summary(summary(
        "R1", [StageStat("open_pr_prep", "command", 1, 0, 0)], final_routes=["pr"],
    ))
    store.save_run_summary(summary(
        "R2", [StageStat("open_pr_prep", "command", 1, 0, 0)], final_routes=[],
    ))
    final = compute(store).final_validation
    assert final.reached == 1
    assert final.unrouted == 1
    assert final.red_rate == pytest.approx(0.0)
    text = scorecard.to_markdown(compute(store))
    assert "| Final validation: verdicts / first route | 1 / pr 1 (red 0%); 1 more with no route recorded |" in text


def test_untested_files_are_counted_per_scoped_visit(store):
    run(store, "R1")
    store.save_run_summary(summary(
        "R1", [StageStat("validate", "command", 2, 0, 0)],
        task_validations=[visit("scoped", 3.0), visit("scoped", 4.0)],
        untested=3,
    ))
    card = compute(store)
    assert card.task_validation.untested == 3
    assert "| Task validation: untested files | 3 (1.5 per scoped visit) |" in scorecard.to_markdown(card)


# --- the trial's two arms (ADR 0029 C12) -------------------------------------------


def stage(node, visits=1, handler="command"):
    return StageStat(node, handler, visits=visits, wall_ms=60_000 * visits)


def test_a_window_splits_into_one_card_per_workflow_and_a_strata_table(store):
    run(store, "B1", pr=1, merged=True)
    run(store, "B2", repo=OTHER, pr=2, merged=False)
    run(store, "B3", merged=False)  # no PR
    run(store, "R1", pr=3, merged=True, workflow="ralph")
    run(store, "R2", repo=OTHER, pr=4, merged=False, workflow="ralph")
    run(store, "V1", pr=5, merged=True, workflow="ralph-v2")
    store.save_pr_facts(REPO, 1, facts(state="merged", merged_at="2026-10-05T05:00:00Z"))
    store.save_pr_facts(OTHER, 2, facts())
    store.save_pr_facts(REPO, 3, facts(state="merged", merged_at="2026-10-05T05:00:00Z"))
    store.save_pr_facts(OTHER, 4, facts())
    store.save_pr_facts(REPO, 5, facts(state="merged", merged_at="2026-10-05T05:00:00Z"))

    card = scorecard.by_workflow(store.scorecard_rows(*WINDOW), *WINDOW)

    assert set(card.cards) == {"backlog", "ralph", "ralph-v2"}
    assert card.cards["backlog"].runs == 3
    assert card.cards["ralph"].runs == 2
    assert card.cards["ralph-v2"].runs == 1
    assert card.cards["backlog"].merged_workflow == 1
    assert card.cards["ralph"].merged_workflow == 1
    assert card.cards["ralph-v2"].merged_workflow == 1
    # A row per repo x pool, per arm, with each arm's own counts.
    assert {(row.repo, row.workflow): row.runs for row in card.strata} == {
        (REPO, "backlog"): 2,
        (OTHER, "backlog"): 1,
        (REPO, "ralph"): 1,
        (OTHER, "ralph"): 1,
        (REPO, "ralph-v2"): 1,
    }
    cell = next(
        row for row in card.strata if row.repo == REPO and row.workflow == "backlog"
    )
    assert (cell.prs, cell.merged) == (1, 1)
    assert cell.box_hours == pytest.approx(4.0)
    assert cell.box_hours_per_merge == pytest.approx(4.0)


def test_a_pr_row_is_not_a_scorecard_run(store):
    """F7 of the Phase 2 review: a `pr` row in `run_history` (the removed PR doctor's
    follow-up review) would give the PR a second "PR opened" and its merge to the issue arms."""
    run(store, "B1", pr=7, merged=False)
    store.acquire_lease(
        coder_pool="coders-b", repo=REPO, issue_number=7, run_id="REV1",
        dispatched_at=T0 + timedelta(hours=5), workflow="pr-review", target_kind="pr",
    )
    store.archive_and_release_lease(
        "REV1",
        RunOutcome(kind="succeeded", reason="completed",
                   finished_at=T0 + timedelta(hours=6), pr_lookup="found", pr_number=7,
                   merged=True),
    )
    store.save_pr_facts(REPO, 7, facts(state="merged", merged_at="2026-10-05T06:00:00Z"))

    rows = store.scorecard_rows(*WINDOW)
    assert [row["run_id"] for row in rows.history] == ["B1"]
    card = scorecard.by_workflow(rows, *WINDOW)
    assert set(card.cards) == {"backlog", "ralph", "ralph-v2"}
    assert card.cards["backlog"].runs == 1
    assert card.cards["backlog"].merged_workflow == 0


def test_a_window_with_no_ralph_run_keeps_the_column_at_zero(store):
    run(store, "B1", pr=1, merged=True)
    card = scorecard.by_workflow(store.scorecard_rows(*WINDOW), *WINDOW)
    assert card.cards["ralph"].runs == 0
    # The trial's column too, before its switch is ever turned on: a table that grows a
    # column on the first v2 run is a table nobody can compare weeks across.
    assert card.cards["ralph-v2"].runs == 0
    assert card.ralph.runs == 0
    assert card.ralph.iterations.count == 0


def test_the_ralph_line_reads_its_own_stage_rows(store):
    """Iterations, Refute visits, sources, exhaustion, the post-PR budget and the
    queued hand-offs, from the arm's own rows (C12)."""
    run(store, "R1", pr=1, merged=True, workflow="ralph")
    run(store, "R2", merged=False, workflow="ralph")  # ran out, no PR
    store.save_run_summary(
        summary(
            "R1",
            [stage("iterate_t1", 3), stage("iterate_t2", 2), stage("refute", 2)],
            post_iterations=1,
            task_sources={"plan": 4, "ci": 1},
        )
    )
    store.save_run_summary(
        summary(
            "R2",
            [stage("iterate_t1", 1)],
            terminal="report_queued",
            loop_exhausted=True,
            post_iterations=1,
            task_sources={"plan": 2, "refute": 2},
        )
    )
    store.save_pr_facts(REPO, 1, facts(state="merged", merged_at="2026-10-05T05:00:00Z"))

    card = scorecard.by_workflow(store.scorecard_rows(*WINDOW), *WINDOW)
    r = card.ralph

    assert r.runs == 2
    assert r.iterations.count == 2
    assert (r.iterations.p50, r.iterations.p90) == (3.0, pytest.approx(4.6))
    assert r.refute_visits.count == 2
    assert r.refute_visits.p50 == 1.0
    assert r.tasks_by_source == {"ci": 1, "plan": 6, "refute": 2}
    assert r.runs_exhausted == 1
    assert r.post_iterations == 2
    assert r.queued_handoffs == 1


def test_the_workflows_markdown_names_both_arms_and_the_strata(store):
    run(store, "R1", pr=1, merged=True, workflow="ralph")
    run(store, "V1", pr=3, merged=False, workflow="ralph-v2")
    run(store, "B1", pr=2, merged=True)
    card = scorecard.by_workflow(store.scorecard_rows(*WINDOW), *WINDOW)
    text = scorecard.workflows_to_markdown(card)
    assert "|  | backlog | ralph | ralph-v2 |" in text
    assert "## Strata: repo x coder pool" in text
    # `## ralph` stays v1's own line; task 11 adds the trial's.
    assert "## ralph" in text
    payload = scorecard.workflows_to_json(card)
    assert set(payload["workflows"]) == {"backlog", "ralph", "ralph-v2"}
    assert payload["workflows"]["ralph-v2"]["runs"] == 1
    assert payload["ralph"]["runs"] == 1


# --- the ralph-v2 trial leaves the v1 column alone (ralph-v2 11) --------------------

# `by_workflow`'s `ralph` card over the fixture above, captured from the code before task 11
# added the trial's arms, trial line and Task review section. The task's rule is that the v1
# column does not change shape, and byte for byte is the only version of that a diff cannot
# argue with.
RALPH_CARD_BEFORE_TASK_11 = """Factory scorecard, 2026-10-05 to 2026-10-11 (2 runs, 0 summarized)

| Metric | Value |
|---|---|
| PRs opened / merged by the workflow | 2 / 1 (50%) |
| Non-architecture merged by the workflow | 1 of 2 (50%) |
| Architecture merged by the workflow | 0 of 0 (n/a) |
| Held PRs, by reason | no reason recorded 1 |
| PRs with operator commits before merge | 0 of 2 (0%), 0 commits |
| Box-hours per merged PR | 4.0 (4 box-hours in all) |
| Lease share: writing code / improve / idle | 0% / 0% / 0% |
| Idle by phase: hosted agents / validate / merge phase / human gates / other / overhead | 0% / 0% / 0% / 0% / 0% / 0% |
| Timeouts by node | none |
| Provider failovers by node and reason | none |
| Runs with no PR, by terminal node | 0 runs, 0 box-hours: none |
| Refuter first verdicts: pass / not_met / defects / unverifiable-only / other / invalid | 0 / 0 / 0 / 0 / 0 / 0; fix turns 0, cleared 0 |
| Sharpened | applied 0, released unapplied 0; applied issues' PRs merged 0 of 0 |
| Plan coverage (shadow) | runs 0: uncovered 0 (merged 0, Refuter not_met on an uncovered criterion 0), not measured 0 |
| Refuter CI-credited criteria (first verdicts) | 0 over 0 runs |
| Refuter hygiene rulings: hits cleared / unsure / tampering | 0 / 0 / 0 over 0 runs that carry them; no run in this window publishes them |
| Ruled merges | 0 PR(s) the workflow merged on a cleared hit (0 run(s)) |
| Refuter escalations: visits / cleared / partial / upheld / invalid | 0 / 0 / 0 / 0 / 0 over 0 run(s); no run in this window escalated |
| Escalation-cleared runs: merged / with an operator commit | 0 of 0 cleared run(s)' PRs merged, 0 with an operator commit |
| Open to merge, p50 / p90 hours: architecture / other | n/a / n/a (n=0) / 2.0 / 2.0 (n=1) |
| Task validation: visits by mode (p50/p90 min) | none; all 0 (n/a/n/a min) |
| Task validation: full visits by reason | none |
| Task validation: red visits by mode | none |
| Task validation: unchecked files | 0 |
| Task validation: untested files | 0 |
| Final validation: verdicts / first route | 0 / none (red n/a) |

Tokens by model (0 of 2 runs read)

| Model | Where | Runs | Visits | Input | Output | Cache read | Total | Share | Cost |
|---|---|---|---|---|---|---|---|---|---|
| none | | | | | | | | | |

2 run(s) are not summarized yet: the lease share, timeouts, failovers and terminal nodes count only summarized runs.
"""

# The header and summary rows of the split table, which the arm columns share.
SPLIT_BEFORE_TASK_11 = """|  | backlog | ralph | ralph-v2 |
|---|---|---|---|
| runs | 3 | 2 | 1 |
| PRs | 2 | 2 | 1 |
| merged by the workflow | 1 | 1 | 1 |
| merge rate | 50% | 50% | 100% |
| box-hours | 6.0 | 4.0 | 2.0 |
| box-hours per merge | 6.00 | 4.00 | 2.00 |
"""


def test_the_v1_column_of_by_workflow_is_unchanged(store):
    """ralph-v2 11: the trial's own lines were added beside v1's, and nothing existing changed
    shape. The `ralph` card and the split table's columns are byte for byte what they were."""
    run(store, "B1", pr=1, merged=True)
    run(store, "B2", repo=OTHER, pr=2, merged=False)
    run(store, "B3", merged=False)  # no PR
    run(store, "R1", pr=3, merged=True, workflow="ralph")
    run(store, "R2", repo=OTHER, pr=4, merged=False, workflow="ralph")
    run(store, "V1", pr=5, merged=True, workflow="ralph-v2")
    store.save_pr_facts(REPO, 1, facts(state="merged", merged_at="2026-10-05T05:00:00Z"))
    store.save_pr_facts(OTHER, 2, facts())
    store.save_pr_facts(REPO, 3, facts(state="merged", merged_at="2026-10-05T05:00:00Z"))
    store.save_pr_facts(OTHER, 4, facts())
    store.save_pr_facts(REPO, 5, facts(state="merged", merged_at="2026-10-05T05:00:00Z"))

    card = scorecard.by_workflow(store.scorecard_rows(*WINDOW), *WINDOW)

    assert scorecard.to_markdown(card.cards["ralph"]) == RALPH_CARD_BEFORE_TASK_11
    text = scorecard.workflows_to_markdown(card)
    assert text.startswith(SPLIT_BEFORE_TASK_11)
    # The two new sections come after the strata table, and `## ralph` keeps its own rows.
    assert text.index("## Strata: repo x coder pool") < text.index("## ralph")
    assert text.index("## ralph") < text.index("## ralph-v2 trial")
    assert text.index("## ralph-v2 trial") < text.index("## Task reviews")
