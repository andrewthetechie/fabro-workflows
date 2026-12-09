"""What a leased run is doing, how far along it is, and how long it has left.

Pure functions over three things the probe already reads: the run's stage list, its
`tasks.json` and (for `backlog` only) its `task_index`. No I/O, so every rule here is
tested without a fabro.

**Two Task conventions.** `ralph` and `ralph-v2` keep a `status` on every Task (`open`,
`reviewing`, `passed`, `blocked`) and that field is the only truth: their `task_index` is
the number of passed Tasks as of the last `record`, which in `ralph-v2` is written before
the Task review decides, so it lags. `backlog` has no `status`; its `task_index` is bumped
when a Task is selected, so `index - 1` Tasks are done.

**The estimate.** A ralph run is a plan, then a loop over Tasks, then a review-and-merge
tail, and the three scale differently: the tail does not shrink as Tasks pass, and the
plan says nothing about the pace of the loop. So the estimate is built from the three
parts, each taken as the median of earlier finished runs, with the loop's per-Task cost
blended toward this run's own pace as Tasks pass. Backtested on 120 finished runs
(2026-11-29), the median error was 29 minutes against 80 for elapsed-per-Task.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from statistics import median

RALPH_WORKFLOWS = ("ralph", "ralph-v2")

# The four steps the queue page draws for a run, in order. `build` is the Task loop;
# `review` and `merge` together are the estimate's tail.
PHASES = ("plan", "build", "review", "merge")
PHASE_NAMES = {"plan": "Plan", "build": "Tasks", "review": "Review", "merge": "Merge"}

_RALPH_NODES = {
    "plan": (
        "start", "claim", "prep", "plan", "plan_gate", "plan_review_prep", "plan_review",
        "plan_review_gate",
    ),
    "build": (
        "pick", "task_plan", "task_plan_gate", "excerpts", "iterate_t1", "iterate_t2",
        "iterate_t3", "iterate_t4", "task_block_gate", "autofix", "check", "record",
        "task_review_prep", "task_refute", "task_refute_check", "task_refute_fb",
        "task_review", "task_review_check", "task_review_fb", "task_review_gate",
        "resolve_merge", "resolve_merge_gate",
    ),
    "review": (
        "final_merge", "final_check", "criterion_checks", "hygiene", "local_review_prep",
        "local_standards", "local_spec", "local_review_gate", "review_prep", "standards",
        "spec", "refute_prep", "refute", "refute_gate", "refute_escalate_prep",
        # The Refuter hold's escalation (refuter-escalation, 2026-12-08): between the gate
        # and the reviews, in both arms.
        "refute_escalate", "refute_escalate_gate", "review_gate",
        # `ralph` before 2026-11-12, so an old run's history still has a tail.
        "pre_review_prep", "pre_review", "pre_review_check",
    ),
    "merge": (
        "open_pr", "file_remainder", "pr_handoff", "merge_prep", "deliver", "merge_gate",
        "watch_checks", "merge", "remerge_base", "resolve_base", "resolve_base_gate",
        "ci_task", "report_merged", "report_blocked", "report_queued", "learn_prep",
        "learn", "learn_post", "mark_needs_human", "mark_stuck", "close_noop",
        "return_to_triage", "stop_reason", "exit",
    ),
}

_BACKLOG_NODES = {
    "plan": ("start", "claim", "prep", "route_lane", "decompose", "decompose_gate"),
    "build": (
        "next_task", "resolve_merge", "resolve_merge_gate", "plan", "improve_gate",
        "excerpts", "coder", "task_block_gate", "autofix", "prep_review", "validate",
        "review", "review_gate", "integrate", "rework_router", "rework_t1", "rework_t2",
        "rework_t3", "rework_t4", "drop_followup", "demote_lane",
    ),
    "review": (
        "pre_review_prep", "pre_review", "pre_review_check", "extra_prep", "standards",
        "standards_gate", "spec", "spec_gate", "quality", "quality_gate",
        "extra_decompose", "extra_gate",
    ),
    "merge": (
        "final_merge", "open_pr_prep", "drop_unreviewed", "final_fix_prep", "open_pr",
        "file_remainder", "pr_handoff", "close_noop", "rescue_brief",
        "partial_remainder", "return_to_triage", "mark_stuck", "record_guidance", "exit",
    ),
}

_NODE_PHASES = {
    workflow: {node: phase for phase, nodes in table.items() for node in nodes}
    for workflow, table in (
        ("ralph", _RALPH_NODES),
        ("ralph-v2", _RALPH_NODES),
        ("backlog", _BACKLOG_NODES),
    )
}

# What a node means to somebody watching the page. A node with no row shows its id.
_ACTIVITY = {
    "claim": "Claiming the issue",
    "prep": "Installing dependencies",
    "plan": "Planning the issue",
    "plan_gate": "Checking the plan",
    "plan_review": "Reviewing the plan",
    "decompose": "Splitting the issue into Tasks",
    "pick": "Picking the next Task",
    "next_task": "Picking the next Task",
    "task_plan": "Planning the Task",
    "excerpts": "Gathering code excerpts",
    "iterate_t1": "Writing code",
    "iterate_t2": "Writing code on glm-5.3-flash",
    "iterate_t3": "Writing code on kimi-for-coding",
    "coder": "Writing code",
    "rework_t1": "Reworking the Task",
    "rework_t2": "Reworking the Task on glm-5.3-flash",
    "rework_t3": "Reworking the Task on kimi-for-coding",
    "rework_t4": "Reworking the Task on glm-5.3",
    "autofix": "Running formatters",
    "check": "Validating the Task",
    "validate": "Validating",
    "record": "Recording the attempt",
    "task_refute": "Refuting the Task",
    "task_refute_fb": "Refuting the Task on the hosted fallback",
    "task_review": "Reviewing the Task",
    "task_review_fb": "Reviewing the Task on the hosted fallback",
    "review": "Reviewing",
    "resolve_merge": "Resolving a merge conflict",
    "resolve_base": "Resolving a conflict with main",
    "final_merge": "Merging main",
    "final_check": "Running final validation",
    "open_pr_prep": "Running final validation",
    "criterion_checks": "Running the criterion checks",
    "local_standards": "Local standards review",
    "local_spec": "Local spec review",
    "standards": "Standards review",
    "spec": "Spec review",
    "quality": "Code quality review",
    "pre_review": "Pre-reviewing the branch",
    "refute": "Refuting the branch",
    "refute_escalate_prep": "Preparing the escalation of the Refuter's hold",
    "refute_escalate": "Judging the Refuter's hold",
    "refute_escalate_gate": "Checking the escalation's rulings",
    "refute_fix": "Fixing the refuter's findings",
    "review_fix": "Fixing review findings",
    "open_pr": "Opening the pull request",
    "watch_checks": "Waiting for GitHub checks",
    "ci_task": "Turning red CI into a Task",
    "ci_fix_t1": "Fixing red CI",
    "ci_fix_t2": "Fixing red CI",
    "merge": "Merging the pull request",
    "learn": "Writing up learnings",
    "draft": "Drafting acceptance criteria",
    "comprehend": "Auditing the draft",
    "verify": "Auditing the draft",
    "preserve": "Auditing the draft",
    "recheck": "Rechecking the new text",
}


def phase_of(workflow: str, node_id: str | None) -> str | None:
    """Which of `PHASES` a node belongs to, or `None` when the workflow draws none."""
    table = _NODE_PHASES.get(workflow)
    if table is None or not node_id:
        return None
    shared = node_id.rpartition(".")[2]
    if "." in node_id:  # the shared review-and-merge phase `backlog` imports
        return "review" if shared in _RALPH_NODES["review"] else "merge"
    return table.get(node_id)


def activity(node_id: str | None) -> str | None:
    """A sentence for the current stage; the node id itself when there is none."""
    if not node_id:
        return None
    return _ACTIVITY.get(node_id.rpartition(".")[2], node_id)


@dataclass(frozen=True)
class Task:
    """One entry of a run's Task list, as the page draws it."""

    id: str
    title: str
    state: str  # "passed" | "working" | "reviewing" | "open" | "blocked"
    source: str


def has_statuses(raw: Sequence[object]) -> bool:
    """Whether this Task list carries its own state (`ralph`), or needs `task_index`."""
    return any(isinstance(task, Mapping) and task.get("status") for task in raw)


def parse_tasks(raw: Sequence[object], index: int = 0) -> tuple[Task, ...]:
    """The Task list with one display state each.

    With statuses, the state is the Task's own, and the Task the loop is on -- the first
    `reviewing` one, else the first `open` one, which is `pick`'s order -- reads as
    `working` or `reviewing`. Without them, `index` is `backlog`'s: Tasks before `index - 1`
    are passed and the one at it is being worked.
    """
    stated = has_statuses(raw)
    done = max(min(index - 1, len(raw)), 0)
    entries: list[tuple[Mapping[str, object], str]] = []
    for position, item in enumerate(raw):
        task = item if isinstance(item, Mapping) else {}
        if stated:
            state = str(task.get("status") or "open")
            if state not in ("passed", "reviewing", "blocked"):
                state = "open"
        elif position < done:
            state = "passed"
        elif position == done and index > 0:
            state = "working"
        else:
            state = "open"
        entries.append((task, state))
    if stated and not any(state == "reviewing" for _, state in entries):
        for position, (task, state) in enumerate(entries):
            if state == "open":
                entries[position] = (task, "working")
                break
    return tuple(
        Task(
            id=str(task.get("id") or position + 1),
            title=str(task.get("title") or ""),
            state=state,
            source=str(task.get("source") or ""),
        )
        for position, (task, state) in enumerate(entries)
    )


@dataclass(frozen=True)
class Spent:
    """Wall time a live run has used, by estimate part, from its stage list."""

    plan: timedelta = timedelta(0)
    build: timedelta = timedelta(0)
    tail: timedelta = timedelta(0)
    # The build time since the last `pick`: what the Task in flight has used.
    current_task: timedelta = timedelta(0)


def time_spent(workflow: str, stages: Sequence[Mapping[str, object]]) -> Spent:
    """Sum each stage's `wall_time_ms` (a running stage's grows live) into `Spent`."""
    totals = {"plan": 0, "build": 0, "tail": 0}
    current = 0
    for stage in sorted(stages, key=lambda s: str(s.get("started_at") or "")):
        node = stage.get("node_id")
        node = node if isinstance(node, str) else None
        phase = phase_of(workflow, node)
        if phase is None:
            continue
        wall = stage.get("wall_time_ms")
        wall = wall if isinstance(wall, int) else 0
        part = "tail" if phase in ("review", "merge") else phase
        totals[part] += wall
        if node in ("pick", "next_task"):
            current = 0
        elif part == "build":
            current += wall
    return Spent(
        plan=timedelta(milliseconds=totals["plan"]),
        build=timedelta(milliseconds=totals["build"]),
        tail=timedelta(milliseconds=totals["tail"]),
        current_task=timedelta(milliseconds=current),
    )


@dataclass(frozen=True)
class PastRun:
    """One finished ralph run, reduced to what the estimate takes from it."""

    repo: str
    workflow: str
    tasks: int
    plan: timedelta
    build: timedelta
    tail: timedelta


@dataclass(frozen=True)
class Typical:
    """Medians over the past runs the estimate chose."""

    runs: int
    scope: str  # words for the page: whose runs these are
    total: timedelta
    plan: timedelta
    per_task: timedelta
    tail: timedelta
    tasks: float


def past_runs(rows: Sequence[Mapping[str, object]]) -> list[PastRun]:
    """`Store.ralph_stage_rows` (one row per run and node) as one `PastRun` per run.

    Keeps the rows' order, newest run first. A run with no Task count or no loop time
    says nothing about a Task's cost and is dropped.
    """
    runs: dict[str, dict[str, object]] = {}
    for row in rows:
        run = runs.setdefault(
            str(row["run_id"]),
            {"row": row, "plan": 0, "build": 0, "tail": 0},
        )
        phase = phase_of(str(row["workflow"]), str(row["node_id"]))
        if phase is not None:
            part = "tail" if phase in ("review", "merge") else phase
            run[part] += int(row["wall_ms"] or 0)
    result = []
    for run in runs.values():
        row = run["row"]
        try:
            sources = json.loads(str(row["task_sources"] or ""))
            tasks = sum(int(count) for count in sources.values())
        except (ValueError, TypeError, AttributeError):
            continue
        if tasks <= 0 or not run["build"]:
            continue
        result.append(
            PastRun(
                repo=str(row["repo"]),
                workflow=str(row["workflow"]),
                tasks=tasks,
                plan=timedelta(milliseconds=run["plan"]),
                build=timedelta(milliseconds=run["build"]),
                tail=timedelta(milliseconds=run["tail"]),
            )
        )
    return result


# Fewer earlier runs than this and a narrower group says less than a wider one.
MIN_SAMPLE = 3
MAX_SAMPLE = 30


def typical(past: Sequence[PastRun], repo: str, workflow: str) -> Typical | None:
    """The medians for one lease: its repo and workflow, else its repo, else every run.

    `past` is newest first. `None` when there is no finished run at all.
    """
    short = repo.rpartition("/")[2]
    groups = (
        (f"{workflow} runs on {short}",
         [r for r in past if r.repo == repo and r.workflow == workflow]),
        (f"ralph runs on {short}", [r for r in past if r.repo == repo]),
        ("ralph runs on every repo", list(past)),
    )
    for scope, runs in groups:
        if len(runs) >= MIN_SAMPLE or (scope == groups[-1][0] and runs):
            sample = runs[:MAX_SAMPLE]
            seconds = lambda values: timedelta(seconds=median(v.total_seconds() for v in values))
            return Typical(
                runs=len(sample),
                scope=scope,
                total=seconds([r.plan + r.build + r.tail for r in sample]),
                plan=seconds([r.plan for r in sample]),
                per_task=seconds([r.build / r.tasks for r in sample]),
                tail=seconds([r.tail for r in sample]),
                tasks=median(r.tasks for r in sample),
            )
    return None


@dataclass(frozen=True)
class Estimate:
    """How much longer a run is likely to take, and what that rests on."""

    remaining: timedelta | None  # `None`: nothing to extrapolate from
    overdue: bool = False  # past what such a run usually takes; `remaining` is a floor
    basis: str = ""


# The floors keep a run that has used its usual time from reading as finished.
_TAIL_FLOOR = 0.25
_TASK_FLOOR = 0.25


def estimate_ralph(
    tasks: Sequence[Task],
    spent: Spent,
    phase: str | None,
    usual: Typical | None,
) -> Estimate:
    """Time left for a `ralph` or `ralph-v2` run: what remains of plan, Tasks and tail."""
    if usual is None:
        return Estimate(None, basis="No finished run to compare with yet")
    comparison = f"{usual.runs} finished {usual.scope}"
    if not tasks and phase not in (None, "plan"):
        return Estimate(None, basis="The Task list cannot be read")
    if not tasks:
        left = usual.total - spent.plan
        overdue = left <= usual.tail
        return Estimate(
            max(left, usual.tail),
            overdue=spent.plan > usual.plan * 2 and overdue,
            basis=f"No Task list yet. Typical length of {comparison}",
        )

    passed = sum(1 for t in tasks if t.state == "passed")
    pending = sum(1 for t in tasks if t.state in ("open", "working", "reviewing"))
    tail_left = max(usual.tail - spent.tail, usual.tail * _TAIL_FLOOR)
    if not pending:
        return Estimate(
            tail_left,
            overdue=spent.tail >= usual.tail,
            basis=f"Review and merge, as in {comparison}",
        )

    per_task = usual.per_task
    if passed and phase != "plan":
        # This run's own pace, the Task in flight counted as half done, weighted by how
        # many Tasks it has shown it on against one Task's weight of history.
        observed = spent.build / (passed + 0.5)
        per_task = (observed * passed + usual.per_task) / (passed + 1)
    in_flight = max(per_task - spent.current_task, per_task * _TASK_FLOOR)
    if phase == "plan":
        in_flight = per_task + max(usual.plan - spent.plan, timedelta(0))
    return Estimate(
        in_flight + per_task * (pending - 1) + tail_left,
        basis=(
            f"{pending} Task{'' if pending == 1 else 's'} left at about "
            f"{round(per_task.total_seconds() / 60)} min each, then review and merge. "
            f"Compared with {comparison}"
        ),
    )


def estimate_remaining(
    elapsed: timedelta,
    tasks_completed: int | None,
    tasks_total: int | None,
    repo_avg: timedelta | None,
) -> timedelta | None:
    """Time left for a run that is not a ralph run, or `None` unknown.

    Two estimates, most-specific wins. When the sandbox has decomposed the issue
    and at least one task is done, the rate so far (elapsed per completed task)
    is projected over the tasks still to go. Before decomposition, or with zero
    completed, the repo's own historical average run (from `run_history`) nets out
    against the time already spent. Both return `None` when there is nothing to
    extrapolate from; the page renders a dash, never a made-up number.
    """
    if tasks_total is not None and tasks_completed and tasks_completed > 0:
        if tasks_total <= 0 or tasks_completed > tasks_total:
            return None
        per_task = elapsed / tasks_completed
        return per_task * (tasks_total - tasks_completed)
    if repo_avg is not None:
        remaining = repo_avg - elapsed
        return remaining if remaining > timedelta(0) else timedelta(0)
    return None
