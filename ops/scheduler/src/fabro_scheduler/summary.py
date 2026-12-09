"""One run's event log reduced to the few facts the scorecard needs (issue #22).

A run's raw events are 5 to 25 MB. The 2026-10-11 retro exported them to the Mac
and filled its disk, so the scheduler now streams them page by page on the host
and keeps only what this module returns, a few hundred bytes per run.

Two sources, each used for what only it answers well:

* **`GET /runs/{id}/events`** (streamed) is where a stage's wall time comes from
  (issue #66). The stage list's `wall_time_ms` records only the final attempt of a
  stage that was retried, so a timed-out + retried stage reads low; the events carry
  one `stage.<terminal>` per attempt, each with its own `properties.timing.wall_time_ms`,
  and those are summed per node. Being an agent, command or human stage is read from
  the stage list's `provider_used` + handler. Provider failovers
  (`agent.route.failover`), the edge path into the end of the run (`edge.selected`) and
  the refuter's verdicts (`review_merge.refute_gate`'s `context_updates`) also exist
  only here.
* **`GET /runs/{id}/stages`** gives every stage visit with its node, handler,
  status, `provider_used` and usage tokens. Visits and cost come from here; the wall
  time does not.

Event shapes, verified live on fabro 0.362 (2026-10-12):

* the discriminator is `event`; the node is the event's top-level `node_id`, or
  `properties.stage` on agent events;
* `stage.failed`: `properties.failure.{message, category, system_actor}`; a
  timeout is `system_actor == "timeout"` (`handler timed out after 900000ms`);
* `agent.route.failover`: `properties.event.RouteFailover.{from, to, error.llm_kind}`,
  e.g. `kimi/kimi-k3` -> `zai/glm-5.3`, `access_denied` on the Kimi weekly quota;
* `edge.selected`: `properties.{from_node, to_node}`;
* `stage.completed`: `properties.context_updates` holds a command node's routing
  keys;
* `agent.tool.started`: `properties.event.ToolCallStarted.tool_name`, with the event's
  top-level `ts`.

The plan trial (#25) added three facts. Each stage visit in the stage list carries
`usage.tokens.{input, output, reasoning, cache_read}`, summed per node here, so the
cost of `plan` (hosted) and `improve` (the box) can be compared. `GET /runs/{id}/usage`
has the same numbers already summed per node, but the stage list is fetched anyway.
The coder's time to first edit is `stage.started` of `coder` to its first
`edit_file`/`write_file`, once per attempt. `improve_gate`'s `task_disposition` is
counted from its `stage.completed`.

Task validation (ADR 0025) added three more. Every `validate` visit is one
`run_summary.task_validations` entry `{mode, reason_class, ok, ms}`: a completed visit
carries the routing keys from its `stage.completed` (`task_validation_mode` and friends),
and a visit with none -- a run from before the change, or a `validate` that failed --
records `legacy`, or `timeout` when its `stage.failed` has `system_actor: "timeout"`. `ms`
is the visit's `properties.timing.wall_time_ms`, the same clock `run_stage_stats` uses.
A red visit with no `stage.completed` is recorded from its `stage.failed`; without that,
the baseline would count only green visits. `task_validation_unchecked` and
`task_validation_untested` are summed into the `RunSummary` fields of the same names.
Each `open_pr_prep` visit appends its `final_route` to `RunSummary.final_routes`, in
order.

Diff-hygiene rulings (#92) added three counts to each refuter verdict: `hygiene_cleared`,
`hygiene_unsure` and `hygiene_tampering`, the hits whose final ruling is `legitimate`, `unsure`
or `tampering`. `refute_gate` publishes them with its verdict in both graphs; a pass from a
run whose gate published none has `None` for each, which is never read as 0.

The `ralph-v2` trial (ralph-v2 11) added three facts. `first_round` is the experiment's quality
measure, read from what `refute`, `standards` and `spec` **submitted** on their first completed
visit (`agent.tool.started`'s `ToolCallStarted.arguments`), never from the gate's verdict: the
Refuter's `not_met` criteria, its defects and its `tampering` rulings, and the two reviewers'
error findings. A stage that never completed leaves its own fields None, so a run that stopped
early is not a run with a perfect first round. `task_reviews` is one entry per
`task_review_gate` round of a `ralph-v2` run, from the thirteen keys the gate publishes plus
the reviewer wall time, the check nodes' tries and whether a reviewer failed over; and
`task_plans` is the plan types, goals and edge cases `task_plan_gate` accepted. Only
`ralph-v2` writes the last two, because only it has those nodes.

Pure: no I/O, so the parsing is tested with fixture event lines.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

# A stage is coder-box work when it ran on the run's own coder pool. Every pool is
# a `coders-<x>` model name, so the name says it without a provider list that goes stale each
# time a pool is added (all four pools are strix-infer slots since the two-slot boxes, and
# `spark` no longer hosts one).
# `coders-` also matches the background lane's `coders-a-bg` / `coders-c-bg` model names
# (more-local-inference C5), and a background stage would then count as coder box time.
# It cannot happen here: a summary is only ever built for a run that held a lease
# (`store.runs_to_summarize` reads `run_history`, which only `archive_and_release_lease`
# writes), and a background job has no lease. The exclusion is the lease table, not this
# prefix, so it must not be loosened without re-checking C8.
CODER_MODEL_PREFIX = "coders-"

# How many edges of the run's end to keep. Enough to show how a run with no PR
# got where it stopped (`... -> human_rescue -> exit`), small enough to store.
PATH_TAIL = 8

@dataclass(frozen=True)
class WorkflowNodes:
    """The node ids one workflow's summary reads (ADR 0029 C12).

    `backlog` and `ralph` share no id: `backlog`'s refute gate is the imported
    phase's `review_merge.refute_gate`, and `ralph`'s is its own `refute_gate`;
    `backlog`'s coder attempts start at `coder`, `ralph`'s at any of the
    `iterate_t*` rungs. `ralph-v2` is v1's graph with a task loop, so its row is
    `ralph`'s with the rungs it has (task 10). A summary that guessed would read
    zeroes and look like a healthy run, so the ids are a table rather than a constant.
    """

    refute_gate: str
    # Every node that opens a coder attempt. A first edit is measured per attempt,
    # so a rung-2 Iteration counts exactly as a rung-1 one does.
    coder_nodes: frozenset[str]
    validate: str
    final_validation: str
    # `backlog`'s decomposer gate publishes the disposition; `ralph` has no
    # per-task decomposition, so it publishes nothing and this is empty.
    disposition_gate: str
    # The Refuter hold's escalation gate (refuter-escalation, C9), which publishes
    # what gpt-6.1-terra ruled on a hold: `ralph` and `ralph-v2` have it, `backlog`
    # does not, so a `backlog` summary reads none and records `[]`.
    refute_escalate_gate: str | None


NODES: dict[str, WorkflowNodes] = {
    "backlog": WorkflowNodes(
        refute_gate="review_merge.refute_gate",
        coder_nodes=frozenset({"coder"}),
        validate="validate",
        final_validation="open_pr_prep",
        disposition_gate="improve_gate",
        refute_escalate_gate=None,
    ),
    "ralph": WorkflowNodes(
        refute_gate="refute_gate",
        coder_nodes=frozenset({"iterate_t1", "iterate_t2", "iterate_t3", "iterate_t4"}),
        validate="check",
        final_validation="final_check",
        disposition_gate="",
        refute_escalate_gate="refute_escalate_gate",
    ),
    # v1 without `iterate_t4`: the trial's ladder is box, `glm-5.3-flash`, `kimi-for-coding`
    # (E16), so rung 3 is the last, and nothing else in the summary table changed.
    "ralph-v2": WorkflowNodes(
        refute_gate="refute_gate",
        coder_nodes=frozenset({"iterate_t1", "iterate_t2", "iterate_t3"}),
        validate="check",
        final_validation="final_check",
        disposition_gate="",
        refute_escalate_gate="refute_escalate_gate",
    ),
}

# The node every terminal `ralph` or `ralph-v2` run routes through before `exit` (C9).
# The edge INTO it names the ending: `report_queued -> learn_prep` says the run handed its
# PR to the merge queue, which is the fact the Retro's ending key wants. Without this every
# ralph run would be classed by `learn_post`, the last node it started.
LEARN_PREP_NODE = "learn_prep"

# The box pre-review's two nodes (pre-review-and-calibration, Part B). Both graphs spell them
# identically, so unlike `NODES` they need no workflow key. `pre_review_prep` publishes the A/B
# arm and `pre_review_check` its verdict; a run that never reached them (a run from before the
# stages existed) records NULL, which the Phase 4 report reads as "not measured", never as
# "arm off" or "unchanged".
PRE_REVIEW_PREP_NODE = "pre_review_prep"
PRE_REVIEW_CHECK_NODE = "pre_review_check"

# The plan criterion-coverage gate (issue #74, shadow) and the Refuter whose `not_met` rulings
# it is measured against. Both `ralph` and `ralph-v2` spell them identically, so like the
# pre-review nodes they need no workflow key; `backlog` has no `plan_gate` and records NULL.
# `plan_gate` publishes `plan_uncovered` on every `ready` plan (the count of acceptance criteria
# no Task's `covers` or `checks` quotes; -1 = not measured) and `plan_uncovered_criteria`, a
# JSON string of those texts.
PLAN_GATE = "plan_gate"
REFUTE_NODE = "refute"

# The plan trial's coder measurements (#25). Superseded by `NODES`, kept because the
# docstrings and the tests below name them.
EDIT_TOOLS = frozenset({"edit_file", "write_file"})

# The workflows whose first hosted round the experiment's quality measure reads (the
# ralph-v2 trial, *The experiment*, measure 2). `backlog` reviews through the imported
# `review_merge.*` nodes and is not an arm, so it records no `first_round`.
QUALITY_WORKFLOWS = ("ralph", "ralph-v2")

# The stages of that round. The Refuter runs last in both arms and sees the whole branch;
# `local_standards` and `local_spec` are box stages and part of neither arm's measure.
QUALITY_STAGES = ("refute", "standards", "spec")

# The tail of every agent stage's submit tool (`submit`, `submit_iteration`, ...). What a
# stage submitted is in `ToolCallStarted.arguments`.
SUBMIT_TOOL = "submit"

# The five counts `FirstRound` holds, in its field order: the list the stored JSON and the
# scorecard both iterate, so a field added here cannot be read by only one of them.
FIRST_ROUND_FIELDS = (
    "refute_not_met",
    "refute_defects",
    "refute_tampering",
    "standards_errors",
    "spec_errors",
)

# `ralph-v2`'s Task review loop (C4, C5): the four reviewers whose wall time, tries and
# failover a round's row carries, the two check nodes that publish the tries, and the two
# gates that open and close a round.
TASK_REVIEW_STAGES = frozenset({"task_refute", "task_refute_fb", "task_review", "task_review_fb"})
TASK_REVIEW_CHECKS = ("task_refute_check", "task_review_check")
TASK_PLAN_GATE = "task_plan_gate"
TASK_REVIEW_GATE = "task_review_gate"


@dataclass(frozen=True)
class TaskValidation:
    """One `validate` visit (ADR 0025): how it ran and how long it took.

    `mode` is `scoped`, `full`, `legacy` (a run summarized before the change, or a
    visit whose `stage.completed` carried no routing keys) or `timeout`. `ok` is
    None when neither a context update nor the stage's own status could say.
    """

    mode: str
    reason_class: str  # the reason text before the first ":", or ""
    ok: bool | None
    ms: int


@dataclass
class StageStat:
    """One node's totals across every visit in one run."""

    node_id: str
    handler: str
    visits: int = 0
    wall_ms: int = 0  # the sum of every attempt's `timing.wall_time_ms` (issue #66)
    # The part of `wall_ms` spent on the run's coder pool (see CODER_MODEL_PREFIX). A
    # node runs on one stylesheet model, so this is the node's wall_ms when it is a
    # box node and 0 otherwise, resolved after both loops (the events carry no provider).
    box_ms: int = 0
    timeouts: int = 0
    failures: Counter[str] = field(default_factory=Counter)  # category -> count
    input_tokens: int = 0
    output_tokens: int = 0  # output plus reasoning
    cache_read_tokens: int = 0


@dataclass(frozen=True)
class RefuteVerdict:
    """One pass of `refute_gate`, in order. `not_met` is None before gate relief.

    The three `hygiene_*` counts (#92) are None on a pass whose gate published none, which
    is every pass of a run summarized from events written before the rulings shipped.
    """

    verdict: str
    not_met: bool | None
    unverifiable_only: bool | None = None
    ci_credited: int | None = None
    hygiene_cleared: int | None = None
    hygiene_unsure: int | None = None
    hygiene_tampering: int | None = None


@dataclass(frozen=True)
class RefuteEscalation:
    """One pass of `refute_escalate_gate` (refuter-escalation, C9): what the escalation
    judge's visit ruled on the Refuter's hold.

    `outcome` is `cleared`, `partial`, `upheld` or `invalid`. `cleared` and `upheld` are
    None on a pass whose gate published no count, never 0: an absent count is not a
    finding. The Refuter's own verdicts stay in `refute`, so the scorecard's Refuter rows
    keep comparing with their history (D10).
    """

    outcome: str
    cleared: int | None
    upheld: int | None


@dataclass(frozen=True)
class FirstRound:
    """The first hosted round's submitted results, for the experiment's quality measure.

    Every field is a count, and every one is None when its stage never completed: a run
    that stopped before the Refuter is not a run that found nothing. A reviewer that
    completed without a submitted result -- a crash, or an `arguments` that is not an
    object -- leaves its own field None for the same reason. `standards_errors` and
    `spec_errors` are error-severity findings; the Refuter's defects are its own list's
    length, so a defect-only fail counts.
    """

    refute_not_met: int | None = None
    refute_defects: int | None = None
    refute_tampering: int | None = None
    standards_errors: int | None = None
    spec_errors: int | None = None

    def total(self) -> int | None:
        """All five summed: the measure's number, or None when the round is incomplete."""
        return _sum_counts(
            self.refute_not_met,
            self.refute_defects,
            self.refute_tampering,
            self.standards_errors,
            self.spec_errors,
        )

    def refuter_total(self) -> int | None:
        """The Refuter's three summed, for the same run read one reviewer narrower."""
        return _sum_counts(self.refute_not_met, self.refute_defects, self.refute_tampering)


@dataclass(frozen=True)
class TaskReview:
    """One round of `ralph-v2`'s Task review loop (C5 step 9), plus what it cost.

    The first thirteen are the keys `task_review_gate` publishes on every path. `ms` is the
    wall time of the four reviewer visits since the previous round, `tries` the tries their
    two check nodes counted (the fallback ladder, E13 and A3), and `failover` whether a
    reviewer ran on a fallback model -- a box failover is an incident (E17, C11), so a round
    records it.
    """

    task: str
    source: str
    round: int
    verdict: str  # pass, missed, rework or blocked
    errors: int
    warnings: int
    disputed: int
    withdrawn: int
    dropped: int
    refute_served: str  # box, fallback or missed
    review_served: str
    edges: int  # the Task's edge cases, from its plan
    edges_covered: int  # how many of them the reviewers found covered
    tries: int
    ms: int
    failover: bool


@dataclass(frozen=True)
class TaskPlans:
    """The Task plans one `ralph-v2` run wrote, over `task_plan_gate`'s accepted visits.

    `types` counts the plan types (`planned` or `fallback`) the gate accepted, and `goals`
    and `edges` sum its `task_plan_goals` and `task_plan_edges`. A rejected visit wrote no
    plan and is not counted: it routes `retry`, never `go`.
    """

    types: Counter[str] = field(default_factory=Counter)
    goals: int = 0
    edges: int = 0


@dataclass
class RunSummary:
    run_id: str
    stages: dict[str, StageStat]
    # (node, from model, to model, error kind) -> times it happened in this run
    failovers: Counter[tuple[str, str, str, str]]
    path: list[str]  # the last PATH_TAIL edges, "from>to"
    terminal_node: str | None  # the last node the run started, other than exit
    refute: list[RefuteVerdict]
    events: int  # how many events were read; 0 means the log was empty
    # Per coder attempt that made an edit, ms from its start to the first edit, in order.
    first_edit_ms: list[int] = field(default_factory=list)
    dispositions: Counter[str] = field(default_factory=Counter)  # improve_gate's verdicts
    # Task validation (ADR 0025): every `validate` visit in order, the summed counts of
    # unchecked and untested files, and every `open_pr_prep` visit's final route in order.
    task_validations: list[TaskValidation] = field(default_factory=list)
    task_validation_unchecked: int = 0
    task_validation_untested: int = 0
    final_routes: list[str] = field(default_factory=list)
    # --- ralph only (ADR 0029 C12). Zero/empty for a backlog run. ---------------
    # Iterations that ran after `pr_handoff`: the loop's post-PR budget is 2 (O13),
    # and how often it is spent is a trial number.
    post_iterations: int = 0
    # Whether the loop ever published `loop=exhausted`: the run ran out of rungs,
    # rounds or budget rather than finishing.
    loop_exhausted: bool = False
    # Task id -> `source` (`plan`, `refute`, `review`, `final_fix`, `ci`). Filled by the
    # collector from the counts the live probe stored on the lease: nothing here reads
    # a sandbox, because a released run's sandbox is stopped and must stay that way.
    task_sources: Counter[str] = field(default_factory=Counter)
    # --- the box pre-review (pre-review-and-calibration, Part B). ------------------
    # The A/B arm `pre_review_prep` decided (`on` or `off`), and the verdict
    # `pre_review_check` reached (`unchanged`, `kept`, `no_receipt`, `forbidden_path`,
    # `unscoped`, `red`, `check_timeout`, `check_error`, `no_base`). Both None on a run that
    # never reached the node, which is every run from before the stage existed.
    pre_review_arm: str | None = None
    pre_review_verdict: str | None = None
    # --- plan criterion coverage (issue #74, shadow). ---------------------------
    # The last `ready` plan_gate visit's `plan_uncovered`: how many acceptance criteria no
    # Task covers. None on a run with no ready plan (or from before the gate published it),
    # -1 when the criteria could not be measured. Routes nothing; a measurement only.
    plan_uncovered: int | None = None
    # How many of those uncovered criteria any Refuter submit ruled `not_met`, matched by the
    # gate's own containment: approximate both ways. None when `plan_uncovered` is None or -1.
    plan_uncovered_not_met: int | None = None
    # --- the ralph-v2 trial's measures (ralph-v2 11). ---------------------------
    # The first hosted round's submitted results (see `FirstRound`): None on a workflow
    # that is not an arm, and None fields on an arm that stopped before a reviewer.
    first_round: FirstRound | None = None
    # One entry per `task_review_gate` round, in order: `ralph-v2` only.
    task_reviews: list[TaskReview] = field(default_factory=list)
    # The Task plans its planner gate accepted: `ralph-v2` only.
    task_plans: TaskPlans = field(default_factory=TaskPlans)
    # --- the Refuter hold's escalation (refuter-escalation, C9). ------------------
    # One entry per `refute_escalate_gate` visit that published an outcome, in order:
    # `ralph` and `ralph-v2` only. Empty for a `backlog` run and for a run summarized
    # from events written before the escalation existed, which stores as `[]`.
    refute_escalation: list[RefuteEscalation] = field(default_factory=list)


def summarize(
    run_id: str,
    stages: Iterable[Mapping[str, object]],
    events: Iterable[Mapping[str, object]],
    workflow: str = "backlog",
) -> RunSummary:
    """Reduce one run's stage list and event stream to a `RunSummary`.

    `events` is consumed once, in order, and never held: the caller passes a
    generator that pages through the API, so memory stays at one page.
    Malformed rows are skipped rather than raised on. A summary missing one
    event is still worth having, and a raise would retry the whole run forever.
    """
    nodes = NODES.get(workflow, NODES["backlog"])
    stats: dict[str, StageStat] = {}
    # Whether each node is a coder-box stage, read from the stage list's
    # `provider_used.model`. A node runs on one stylesheet model, so its visits share
    # one answer; it is `True` if any visit ran on a coder pool. `box_ms` is resolved
    # from this after the events, because the events carry per-attempt timing but not
    # the provider.
    box_of: dict[str, bool] = {}
    for stage in stages:
        node = _str(stage.get("node_id"))
        if not node:
            continue
        stat = stats.get(node)
        if stat is None:
            stat = stats[node] = StageStat(node, _str(stage.get("handler")) or "unknown")
        stat.visits += 1
        provider = stage.get("provider_used")
        if isinstance(provider, Mapping):
            box_of[node] = box_of.get(node, False) or _str(
                provider.get("model")
            ).startswith(CODER_MODEL_PREFIX)
        usage = stage.get("usage")
        tokens = usage.get("tokens") if isinstance(usage, Mapping) else None
        if isinstance(tokens, Mapping):
            stat.input_tokens += _int(tokens.get("input"))
            stat.output_tokens += _int(tokens.get("output")) + _int(tokens.get("reasoning"))
            stat.cache_read_tokens += _int(tokens.get("cache_read"))

    failovers: Counter[tuple[str, str, str, str]] = Counter()
    path: list[str] = []
    terminal: str | None = None
    refute: list[RefuteVerdict] = []
    refute_escalation: list[RefuteEscalation] = []
    first_edit: list[int] = []
    coder_started: datetime | None = None  # the open coder attempt that has not edited yet
    dispositions: Counter[str] = Counter()
    task_validations: list[TaskValidation] = []
    task_validation_unchecked = 0
    task_validation_untested = 0
    final_routes: list[str] = []
    post_iterations = 0
    loop_exhausted = False
    pre_review_arm: str | None = None
    pre_review_verdict: str | None = None
    plan_uncovered: int | None = None
    uncovered_criteria: list[str] = []  # that same visit's uncovered texts
    refuter_not_met: list[str] = []  # criterion texts ruled `not_met`, over every submit
    # The `ralph-v2` trial (ralph-v2 11): the first hosted round's five counts, the Task
    # review rounds, and the planner gate's accepted plans. Each is filled only for the
    # workflow that has the nodes, so a `backlog` run records none of them.
    is_quality_arm = workflow in QUALITY_WORKFLOWS
    is_v2 = workflow == "ralph-v2"
    first_not_met: int | None = None
    first_defects: int | None = None
    first_tampering: int | None = None
    first_standards: int | None = None
    first_spec: int | None = None
    submitted: dict[str, Mapping[str, object] | None] = {}  # node -> its last submit's arguments
    quality_done: set[str] = set()  # the QUALITY_STAGES whose first completion was read
    task_reviews: list[TaskReview] = []
    review_ms = 0  # reviewer wall time since the previous `task_review_gate`
    review_failover = False
    review_tries: dict[str, int] = {}  # `task_refute_tries` / `task_review_tries`, last seen
    plan_types: Counter[str] = Counter()
    plan_goals = 0
    plan_edges = 0
    phase = "pre"
    ending: str | None = None
    count = 0

    for event in events:
        count += 1
        name = event.get("event") or event.get("type")
        props = event.get("properties")
        if not isinstance(props, Mapping):
            props = {}
        node = _str(event.get("node_id")) or _str(props.get("stage"))

        # A stage's wall time is the sum of every attempt's own duration, read from the
        # events' per-attempt `timing.wall_time_ms` rather than the stage list, which
        # records only the final attempt of a stage that was retried (issue #66). Both
        # `stage.completed` and `stage.failed` carry the attempt's timing; `timeouts`
        # still comes from `stage.failed` below. A terminal event with no timing (an old
        # run, or a zero-duration node) adds nothing, which the tests' fixture rows rely
        # on, so only a nonzero timing is accumulated.
        if name in ("stage.completed", "stage.failed") and node:
            wall = _timing_ms(props)
            if wall:
                stat = stats.get(node)
                if stat is None:
                    stat = stats[node] = StageStat(node, "unknown")
                stat.wall_ms += wall
            if is_v2 and node in TASK_REVIEW_STAGES:
                review_ms += _timing_ms(props)

        # The quality measure reads what a reviewer submitted, not the verdict its gate
        # reached: the last `submit` before the stage's first `stage.completed` is the
        # result that counted, and a submit whose `arguments` is not an object is not a
        # result at all (see `FirstRound`).
        if name == "agent.tool.started" and is_quality_arm and node in QUALITY_STAGES:
            inner = props.get("event")
            call = inner.get("ToolCallStarted") if isinstance(inner, Mapping) else None
            if (
                isinstance(call, Mapping)
                and _str(call.get("tool_name")).endswith(SUBMIT_TOOL)
                and node not in quality_done
            ):
                args = call.get("arguments")
                submitted[node] = args if isinstance(args, Mapping) else None
        elif (
            name == "stage.completed"
            and is_quality_arm
            and node in QUALITY_STAGES
            and node not in quality_done
        ):
            quality_done.add(node)
            args = submitted.get(node)
            if args is not None:
                if node == "refute":
                    first_not_met = _count_where(args.get("criteria"), "status", "not_met")
                    first_defects = _length(args.get("defects"))
                    first_tampering = _count_where(args.get("hygiene"), "ruling", "tampering")
                elif node == "standards":
                    first_standards = _count_where(args.get("findings"), "severity", "error")
                elif node == "spec":
                    first_spec = _count_where(args.get("findings"), "severity", "error")

        # Every `not_met` the Refuter submitted, for the coverage join (issue #74). Not only a
        # completed stage's: `refute_gate` also accepts a receipted verdict from a failed one.
        if node == REFUTE_NODE and name == "agent.tool.started":
            refuter_not_met += _not_met_criteria(_submit_arguments(props))

        if name == "agent.route.failover" and is_v2 and node in TASK_REVIEW_STAGES:
            review_failover = True

        if name == "stage.completed" and is_v2 and node in TASK_REVIEW_CHECKS:
            updates = props.get("context_updates")
            if isinstance(updates, Mapping):
                for key in ("task_refute_tries", "task_review_tries"):
                    tries = _int_or_none(updates.get(key))
                    if tries is not None:
                        review_tries[key] = tries

        # One row per round, from the keys the gate publishes on every completed path (C5 step
        # 9). A gate that crashed, or completed with no verdict, publishes nothing and leaves
        # no row: the Task stays `reviewing`, and `pick` sends it round again (C1 step 3).
        # The round is over however its gate ended, so what the four reviewers spent since the
        # previous gate belongs to that gate and never to the next row: a recovery round
        # rebuilds `in/`, `out/` and both checks' state (C3 step 1), and its row is its own.
        # The crashed round's time is not lost: it stays on the run's reviewer stage rows.
        if name in ("stage.completed", "stage.failed") and node == TASK_REVIEW_GATE and is_v2:
            updates = props.get("context_updates")
            if name == "stage.completed" and isinstance(updates, Mapping):
                verdict = _str(updates.get("task_review_verdict"))
                if verdict:
                    task_reviews.append(
                        TaskReview(
                            task=_str(updates.get("task_review_task")),
                            source=_str(updates.get("task_review_source")),
                            round=_int(updates.get("task_review_round")),
                            verdict=verdict,
                            errors=_int(updates.get("task_review_errors")),
                            warnings=_int(updates.get("task_review_warnings")),
                            disputed=_int(updates.get("task_review_disputed")),
                            withdrawn=_int(updates.get("task_review_withdrawn")),
                            dropped=_int(updates.get("task_review_dropped")),
                            refute_served=_str(updates.get("task_review_refute_served")),
                            review_served=_str(updates.get("task_review_review_served")),
                            edges=_int(updates.get("task_review_edges")),
                            edges_covered=_int(updates.get("task_review_edges_covered")),
                            tries=sum(review_tries.values()),
                            ms=review_ms,
                            failover=review_failover,
                        )
                    )
            review_ms = 0
            review_failover = False
            review_tries = {}

        if name == "stage.started":
            if node and node != "exit":
                terminal = node
            if node in nodes.coder_nodes:
                coder_started = _ts(event.get("ts"))
                if phase == "post":
                    post_iterations += 1
        elif name == "agent.tool.started" and node in nodes.coder_nodes and coder_started is not None:
            inner = props.get("event")
            call = inner.get("ToolCallStarted") if isinstance(inner, Mapping) else None
            if isinstance(call, Mapping) and _str(call.get("tool_name")) in EDIT_TOOLS:
                at = _ts(event.get("ts"))
                if at is not None and at >= coder_started:
                    first_edit.append(int((at - coder_started).total_seconds() * 1000))
                coder_started = None
        elif name == "stage.failed":
            failure = props.get("failure")
            if node and isinstance(failure, Mapping):
                stat = stats.get(node)
                if stat is None:
                    stat = stats[node] = StageStat(node, "unknown")
                timeout = failure.get("system_actor") == "timeout"
                if timeout:
                    stat.timeouts += 1
                stat.failures[_str(failure.get("category")) or "unknown"] += 1
                if node == nodes.validate:
                    # A red legacy visit has no `stage.completed` (verified live on 0.362);
                    # recording it here keeps the baseline's visit count whole.
                    task_validations.append(
                        TaskValidation(
                            mode="timeout" if timeout else "legacy",
                            reason_class="",
                            ok=False,
                            ms=_timing_ms(props),
                        )
                    )
        elif name == "agent.route.failover":
            inner = props.get("event")
            route = inner.get("RouteFailover") if isinstance(inner, Mapping) else None
            if isinstance(route, Mapping):
                error = route.get("error")
                kind = _str(error.get("llm_kind")) if isinstance(error, Mapping) else ""
                failovers[
                    (node or "unknown", _str(route.get("from")), _str(route.get("to")), kind or "unknown")
                ] += 1
        elif name == "edge.selected":
            src, dst = _str(props.get("from_node")), _str(props.get("to_node"))
            if src and dst:
                path.append(f"{src}>{dst}")
                if len(path) > PATH_TAIL:
                    del path[0]
                if dst == LEARN_PREP_NODE and src:
                    ending = src
        elif name == "stage.completed" and node == "pick":
            # `ralph`'s and `ralph-v2`'s loop head: it publishes the phase it is about to
            # run in and whether the loop has ever run out. Both are read here rather than
            # from a file, because a summary must come from the run's own event stream.
            updates = props.get("context_updates")
            if isinstance(updates, Mapping):
                here = _str(updates.get("phase"))
                if here in ("pre", "post"):
                    phase = here
                exhausted = updates.get("loop_exhausted")
                if exhausted is True or _bool_text(exhausted) is True:
                    loop_exhausted = True
        elif name == "stage.completed" and node == nodes.disposition_gate and nodes.disposition_gate:
            updates = props.get("context_updates")
            if isinstance(updates, Mapping):
                disposition = _str(updates.get("task_disposition"))
                if disposition:
                    dispositions[disposition] += 1
        elif name == "stage.completed" and node == nodes.validate:
            updates = props.get("context_updates")
            if not isinstance(updates, Mapping):
                updates = {}
            mode = _str(updates.get("task_validation_mode")) or "legacy"
            ok = updates.get("task_validation_ok")
            if not isinstance(ok, bool):
                ok = _bool_text(ok)
            if ok is None:
                # Before the change `validate` published nothing; its own status is left.
                ok = _str(props.get("status")) == "succeeded"
            task_validations.append(
                TaskValidation(
                    mode=mode,
                    reason_class=_reason_class(_str(updates.get("task_validation_reason"))),
                    ok=ok,
                    ms=_timing_ms(props),
                )
            )
            task_validation_unchecked += _int(updates.get("task_validation_unchecked"))
            task_validation_untested += _int(updates.get("task_validation_untested"))
        elif name == "stage.completed" and node == nodes.final_validation:
            updates = props.get("context_updates")
            if isinstance(updates, Mapping):
                route = _str(updates.get("final_route"))
                if route:
                    final_routes.append(route)
        elif name == "stage.completed" and node == PRE_REVIEW_PREP_NODE:
            # The pre-review's A/B arm (`on` or `off`), published on every visit, the ones that
            # route past the review included, so a run's arm is never inferred from its edits.
            updates = props.get("context_updates")
            if isinstance(updates, Mapping):
                arm = _str(updates.get("pre_review_arm"))
                if arm:
                    pre_review_arm = arm
        elif name == "stage.completed" and node == PRE_REVIEW_CHECK_NODE:
            # The pre-review's verdict. A run that reached the check without publishing one is
            # left NULL rather than read as `unchanged`, which is a different fact.
            updates = props.get("context_updates")
            if isinstance(updates, Mapping):
                verdict = _str(updates.get("pre_review_verdict"))
                if verdict:
                    pre_review_verdict = verdict
        elif name == "stage.completed" and node == nodes.refute_gate:
            updates = props.get("context_updates")
            if isinstance(updates, Mapping):
                verdict = _str(updates.get("refute_verdict"))
                if verdict:
                    not_met = updates.get("refute_not_met")
                    unverifiable_only = updates.get("refute_unverifiable_only")
                    ci_credited = updates.get("refute_ci_credited")
                    refute.append(
                        RefuteVerdict(
                            verdict,
                            not_met if isinstance(not_met, bool) else _bool_text(not_met),
                            unverifiable_only if isinstance(unverifiable_only, bool) else _bool_text(unverifiable_only),
                            ci_credited if isinstance(ci_credited, int) else _int_or_none(ci_credited),
                            _int_or_none(updates.get("hygiene_cleared")),
                            _int_or_none(updates.get("hygiene_unsure")),
                            _int_or_none(updates.get("hygiene_tampering")),
                        )
                    )
        elif name == "stage.completed" and node == nodes.refute_escalate_gate:
            # refuter-escalation C9: one row per escalation visit that published an
            # outcome. An int or a digit string is read for the counts; an absent key
            # stays None. The Refuter's own `refute` rows are untouched (D10).
            updates = props.get("context_updates")
            if isinstance(updates, Mapping):
                outcome = _str(updates.get("refute_escalation"))
                if outcome:
                    refute_escalation.append(
                        RefuteEscalation(
                            outcome,
                            _int_or_none(updates.get("refute_escalation_cleared")),
                            _int_or_none(updates.get("refute_escalation_upheld")),
                        )
                    )
        elif name == "stage.completed" and node == TASK_PLAN_GATE and is_v2:
            # A rejected visit routes `retry` and wrote no plan, so only `go` is counted.
            updates = props.get("context_updates")
            if isinstance(updates, Mapping) and _str(updates.get("task_plan_route")) == "go":
                plan_types[_str(updates.get("task_plan_type")) or "none"] += 1
                plan_goals += _int(updates.get("task_plan_goals"))
                plan_edges += _int(updates.get("task_plan_edges"))
        elif name == "stage.completed" and node == PLAN_GATE:
            # Issue #74 (shadow): the coverage count of the plan that went forward. Only a
            # `ready` visit counts, and the last one wins (a repair turn re-validates). Both
            # arms publish it; a run from before the gate did records None, not 0.
            updates = props.get("context_updates")
            if isinstance(updates, Mapping) and _str(updates.get("plan_status")) == "ready":
                raw = updates.get("plan_uncovered")
                plan_uncovered = -1 if raw == "-1" else _int_or_none(raw)
                uncovered_criteria = _json_strings(updates.get("plan_uncovered_criteria"))

    # A node's box time is its corrected wall time when the node is a coder box, so a
    # retried box stage's both attempts count as box time (issue #66).
    for stat in stats.values():
        if box_of.get(stat.node_id):
            stat.box_ms = stat.wall_ms

    return RunSummary(
        run_id=run_id,
        stages=stats,
        failovers=failovers,
        path=path,
        # A `ralph` run's last started node is always `learn_post`; the ending is the
        # node that routed into `learn_prep` (see LEARN_PREP_NODE).
        terminal_node=ending or terminal,
        refute=refute,
        events=count,
        refute_escalation=refute_escalation,
        first_edit_ms=first_edit,
        dispositions=dispositions,
        task_validations=task_validations,
        task_validation_unchecked=task_validation_unchecked,
        task_validation_untested=task_validation_untested,
        final_routes=final_routes,
        post_iterations=post_iterations,
        loop_exhausted=loop_exhausted,
        pre_review_arm=pre_review_arm,
        pre_review_verdict=pre_review_verdict,
        plan_uncovered=plan_uncovered,
        plan_uncovered_not_met=(
            None
            if plan_uncovered is None or plan_uncovered < 0
            else _matched(uncovered_criteria, refuter_not_met)
        ),
        # A `backlog` run has neither an arm's hosted round nor a Task review loop, and
        # `first_round=None` is what tells it from an arm that never reached a reviewer.
        first_round=(
            FirstRound(
                refute_not_met=first_not_met,
                refute_defects=first_defects,
                refute_tampering=first_tampering,
                standards_errors=first_standards,
                spec_errors=first_spec,
            )
            if is_quality_arm
            else None
        ),
        task_reviews=task_reviews,
        task_plans=TaskPlans(types=plan_types, goals=plan_goals, edges=plan_edges),
    )


def _sum_counts(*counts: int | None) -> int | None:
    """Counts summed, or None as soon as one is unmeasured: half a round is not a score."""
    measured = [count for count in counts if count is not None]
    return sum(measured) if len(measured) == len(counts) else None


def _count_where(value: object, key: str, wanted: str) -> int:
    """How many entries of a submitted list are objects whose `key` is `wanted`."""
    if not isinstance(value, list):
        return 0
    return sum(
        1 for entry in value if isinstance(entry, Mapping) and _str(entry.get(key)) == wanted
    )


def _length(value: object) -> int:
    """A submitted list's length; 0 for anything else, so a missing list is no defects."""
    return len(value) if isinstance(value, list) else 0


def _timing_ms(props: Mapping[str, object]) -> int:
    """A stage event's `properties.timing.wall_time_ms`, the clock `run_stage_stats` uses."""
    timing = props.get("timing")
    return _int(timing.get("wall_time_ms")) if isinstance(timing, Mapping) else 0


def _reason_class(reason: str) -> str:
    """A fallback reason's class: the text before the first `:` (`full_glob:path`)."""
    return reason.split(":", 1)[0]


def _ts(value: object) -> datetime | None:
    """An event's ISO-8601 `ts`. fabro writes nanoseconds, which 3.11 accepts and truncates."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _str(value: object) -> str:
    return value if isinstance(value, str) else ""


def _int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, float):
        return max(0, int(value))
    return 0


def _bool_text(value: object) -> bool | None:
    """Context values can arrive as the strings "true"/"false"."""
    if value == "true":
        return True
    if value == "false":
        return False
    return None


def _int_or_none(value: object) -> int | None:
    """A context value that is an int or a digit string; None otherwise."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _submit_arguments(props: Mapping[str, object]) -> Mapping[str, object] | None:
    """The arguments of an `agent.tool.started` event that is a `submit` call, else None."""
    inner = props.get("event")
    call = inner.get("ToolCallStarted") if isinstance(inner, Mapping) else None
    if not isinstance(call, Mapping) or not _str(call.get("tool_name")).endswith(SUBMIT_TOOL):
        return None
    args = call.get("arguments")
    return args if isinstance(args, Mapping) else None


def _not_met_criteria(args: Mapping[str, object] | None) -> list[str]:
    """The criterion texts a Refuter submit ruled `not_met`; none for any other call."""
    criteria = args.get("criteria") if args is not None else None
    if not isinstance(criteria, Sequence) or isinstance(criteria, str):
        return []
    return [
        _str(row.get("criterion"))
        for row in criteria
        if isinstance(row, Mapping) and row.get("status") == "not_met"
    ]


def _json_strings(value: object) -> list[str]:
    """A context value holding a JSON array of strings; empty for anything else."""
    try:
        parsed = json.loads(_str(value))
    except ValueError:
        return []
    return [item for item in parsed if isinstance(item, str)] if isinstance(parsed, list) else []


def _normal_criterion(text: str) -> str:
    """`plan_gate`'s `norm`: one-line, no list or checkbox markup, lower case."""
    text = " ".join(text.split())
    text = re.sub(r"^([-*+]|[0-9]+[.)]) ", "", text)
    text = re.sub(r"^\[[ xX]?\]( |$)", "", text)
    return text.strip().lower()


def _matched(criteria: Sequence[str], rulings: Sequence[str]) -> int:
    """How many `criteria` some ruling quotes, by containment in either direction."""
    quotes = [quote for quote in map(_normal_criterion, rulings) if quote]
    return sum(
        1
        for criterion in map(_normal_criterion, criteria)
        if criterion and any(quote in criterion or criterion in quote for quote in quotes)
    )
