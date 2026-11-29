"""A run's progress and time left, from its stages and Task list (`progress.py`)."""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

import pytest

from fabro_scheduler.progress import (
    PastRun,
    Spent,
    activity,
    estimate_ralph,
    parse_tasks,
    past_runs,
    phase_of,
    time_spent,
    typical,
)

REPO = "andrewthetechie/writers-app"
M = timedelta(minutes=1)
WORKFLOWS = Path(__file__).resolve().parents[3] / ".fabro" / "workflows"


def states(tasks) -> list[str]:
    return [task.state for task in tasks]


# --- the Task list ------------------------------------------------------------------


def test_a_ralph_list_is_read_from_its_statuses_not_from_task_index():
    # Run 01M8H10Z on 2026-11-29: eight Tasks passed and one in review, while
    # `task_index` still read 7. The page showed 6/9.
    raw = [{"id": f"t{n}", "status": "passed"} for n in range(1, 9)]
    raw.append({"id": "r2d1", "status": "reviewing", "source": "refute"})

    tasks = parse_tasks(raw, index=7)

    assert states(tasks) == ["passed"] * 8 + ["reviewing"]


def test_the_first_open_task_is_the_one_being_worked():
    raw = [{"status": "passed"}, {"status": "blocked"}, {"status": "open"}, {"status": "open"}]
    assert states(parse_tasks(raw)) == ["passed", "blocked", "working", "open"]


def test_a_review_in_progress_leaves_no_open_task_marked_as_worked():
    raw = [{"status": "reviewing"}, {"status": "open"}]
    assert states(parse_tasks(raw)) == ["reviewing", "open"]


def test_a_backlog_list_is_read_from_task_index():
    raw = [{}, {}, {}, {}]
    assert states(parse_tasks(raw, index=3)) == ["passed", "passed", "working", "open"]
    assert states(parse_tasks(raw, index=0)) == ["open"] * 4


# --- phases -------------------------------------------------------------------------


@pytest.mark.parametrize("workflow", ["ralph", "ralph-v2", "backlog"])
def test_every_node_of_a_graph_has_a_phase(workflow):
    # A node with no phase is left out of the run's spent time and draws no step.
    source = (WORKFLOWS / workflow / "workflow.fabro").read_text()
    nodes = set(re.findall(r"^    ([a-z_0-9]+) \[label=", source, re.MULTILINE))
    assert len(nodes) > 25, "the graph's node declarations were not found"

    assert sorted(node for node in nodes if phase_of(workflow, node) is None) == []


def test_phases_differ_by_workflow_and_shared_nodes_count_as_the_tail():
    assert phase_of("ralph-v2", "plan") == "plan"
    assert phase_of("backlog", "plan") == "build"  # backlog plans each task in its loop
    assert phase_of("backlog", "review_merge.standards") == "review"
    assert phase_of("backlog", "review_merge.watch_checks") == "merge"
    assert phase_of("issue-sharpen", "draft") is None


def test_an_unknown_node_shows_its_own_id():
    assert activity("iterate_t1") == "Writing code"
    assert activity("review_merge.watch_checks") == "Waiting for GitHub checks"
    assert activity("brand_new_node") == "brand_new_node"


def stage(node: str, minutes: int, at: int) -> dict:
    return {"node_id": node, "wall_time_ms": minutes * 60_000, "started_at": f"{at:03d}"}


def test_time_spent_splits_by_part_and_restarts_the_current_task_at_pick():
    spent = time_spent(
        "ralph",
        [
            # Out of order on purpose: the split follows `started_at`.
            stage("iterate_t1", 7, 5),
            stage("plan", 20, 1),
            stage("pick", 0, 2),
            stage("iterate_t1", 30, 3),
            stage("pick", 0, 4),
            stage("standards", 11, 6),
        ],
    )
    assert spent == Spent(plan=20 * M, build=37 * M, tail=11 * M, current_task=7 * M)


# --- what finished runs usually take ------------------------------------------------


def past(n: int, repo: str = REPO, workflow: str = "ralph", per: int = 30, tail: int = 60):
    return [PastRun(repo, workflow, 4, 40 * M, 4 * per * M, tail * M) for _ in range(n)]


def test_the_narrowest_group_with_enough_runs_wins():
    history = past(3, workflow="ralph-v2", per=50) + past(5, per=10)
    assert typical(history, REPO, "ralph-v2").per_task == 50 * M
    assert typical(history, REPO, "ralph").per_task == 10 * M


def test_too_few_runs_of_a_kind_widen_to_the_repo_then_to_everything():
    history = past(1, workflow="ralph-v2", per=50) + past(4, per=10)
    assert typical(history, REPO, "ralph-v2").scope == "ralph runs on writers-app"
    elsewhere = typical(history, "o/new", "ralph")
    assert (elsewhere.scope, elsewhere.runs) == ("ralph runs on every repo", 5)
    assert typical([], REPO, "ralph") is None


def test_past_runs_sums_stage_rows_and_drops_runs_with_no_tasks():
    def row(run: str, node: str, minutes: int, sources: str | None = '{"plan": 2}'):
        return {
            "run_id": run, "repo": REPO, "workflow": "ralph", "task_sources": sources,
            "node_id": node, "wall_ms": minutes * 60_000,
        }

    runs = past_runs([
        row("A", "plan", 20), row("A", "iterate_t1", 50), row("A", "check", 10),
        row("A", "standards", 5), row("A", "watch_checks", 15),
        row("B", "iterate_t1", 9, None),
        row("C", "plan", 9),  # never reached the loop
    ])

    assert runs == [PastRun(REPO, "ralph", 2, 20 * M, 60 * M, 20 * M)]


# --- the estimate -------------------------------------------------------------------

USUAL = typical(past(3, per=30, tail=60), REPO, "ralph")  # plan 40, 4 Tasks, total 220


def tasks(*statuses: str):
    return parse_tasks([{"status": status} for status in statuses])


def test_before_a_task_list_the_estimate_is_the_usual_run_less_the_plan_so_far():
    estimate = estimate_ralph((), Spent(plan=25 * M), "plan", USUAL)
    assert estimate.remaining == 195 * M and not estimate.overdue


def test_tasks_left_are_priced_at_this_runs_pace_and_the_tail_is_added():
    # Two passed and the third in flight for 10 of its minutes. Observed pace is
    # 100 / 2.5 = 40; blended with one Task of history: (40*2 + 30) / 3 = 36.67.
    spent = Spent(build=100 * M, current_task=10 * M)
    estimate = estimate_ralph(tasks("passed", "passed", "open", "open"), spent, "build", USUAL)

    per = timedelta(minutes=110) / 3
    assert estimate.remaining == (per - 10 * M) + per + 60 * M
    assert "2 Tasks left" in estimate.basis


def test_review_and_merge_remain_after_the_last_task_passes():
    # Elapsed-per-Task said zero here; the review and merge are still to come.
    spent = Spent(build=120 * M, tail=20 * M)
    estimate = estimate_ralph(tasks("passed", "passed"), spent, "review", USUAL)
    assert estimate.remaining == 40 * M and not estimate.overdue


def test_a_tail_past_its_usual_length_is_overdue_and_never_zero():
    spent = Spent(tail=90 * M)
    estimate = estimate_ralph(tasks("passed"), spent, "merge", USUAL)
    assert estimate.overdue and estimate.remaining == 15 * M


def test_a_blocked_task_is_not_waited_for():
    estimate = estimate_ralph(tasks("passed", "blocked"), Spent(), "review", USUAL)
    assert estimate.remaining == 60 * M


def test_no_history_and_an_unreadable_list_are_unknown_not_guessed():
    assert estimate_ralph(tasks("open"), Spent(), "build", None).remaining is None
    assert estimate_ralph((), Spent(), "merge", USUAL).remaining is None
