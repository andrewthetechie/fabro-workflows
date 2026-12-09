"""The run summarizer (issue #22) over fixture event lines.

Each fixture line is the shape `GET /runs/{id}/events` returned on fabro 0.362 on
2026-10-12, cut down to the fields the summarizer reads plus some it must ignore.
"""

from __future__ import annotations

import json
from dataclasses import replace

from fabro_scheduler.summary import (
    NODES,
    PATH_TAIL,
    RefuteEscalation,
    RefuteVerdict,
    summarize,
)

STAGES = [
    {"node_id": "start", "handler": "start", "status": "succeeded", "visit": 1, "wall_time_ms": 0},
    {"node_id": "claim", "handler": "command", "status": "succeeded", "visit": 1, "wall_time_ms": 5407},
    {
        "node_id": "improve", "handler": "agent", "status": "succeeded", "visit": 1,
        "wall_time_ms": 600_000,
        "provider_used": {"mode": "agent", "provider": "box-b", "model": "coders-b"},
    },
    {
        "node_id": "improve", "handler": "agent", "status": "succeeded", "visit": 2,
        "wall_time_ms": 2_700_000,
        "provider_used": {"mode": "agent", "provider": "freellm", "model": "coders-d"},
    },
    {
        "node_id": "spec", "handler": "agent", "status": "succeeded", "visit": 1,
        "wall_time_ms": 120_000,
        "provider_used": {"mode": "agent", "provider": "zai", "model": "glm-5.3"},
    },
    {
        "node_id": "review_merge.review_fix", "handler": "agent", "status": "failed",
        "visit": 1, "wall_time_ms": 900_075,
        "provider_used": {"mode": "agent", "provider": "box-a", "model": "coders-a"},
    },
    {"node_id": "human_rescue", "handler": "human", "status": "succeeded", "visit": 1, "wall_time_ms": 3_600_000},
    {"handler": "command", "status": "succeeded"},  # no node_id: skipped
]

EVENT_LINES = """
{"seq": 1, "event": "run.created", "properties": {"title": "Backlog"}}
{"seq": 2, "event": "stage.started", "node_id": "start", "properties": {"index": 0}}
{"seq": 3, "event": "edge.selected", "properties": {"from_node": "start", "to_node": "claim", "reason": "unconditional", "stage_status": "succeeded", "is_jump": false}}
{"seq": 4, "event": "stage.started", "node_id": "claim", "properties": {"index": 1}}
{"seq": 5, "event": "stage.completed", "node_id": "claim", "properties": {"status": "succeeded", "timing": {"wall_time_ms": 5407}}}
{"seq": 6, "event": "stage.started", "node_id": "improve", "properties": {"index": 2}}
{"seq": 7, "event": "stage.completed", "node_id": "improve", "properties": {"status": "succeeded", "timing": {"wall_time_ms": 600000}}}
{"seq": 8, "event": "stage.started", "node_id": "improve", "properties": {"index": 2}}
{"seq": 9, "event": "stage.completed", "node_id": "improve", "properties": {"status": "succeeded", "timing": {"wall_time_ms": 2700000}}}
{"seq": 10, "event": "stage.started", "node_id": "spec", "properties": {"index": 3}}
{"seq": 11, "event": "agent.error", "node_id": "spec", "properties": {"stage": "spec", "visit": 1, "event": {"Error": {"error": {"kind": "llm", "llm_kind": "access_denied", "provider": "kimi"}}}}}
{"seq": 12, "event": "agent.route.failover", "node_id": "spec", "properties": {"stage": "spec", "visit": 1, "event": {"RouteFailover": {"from": "kimi/kimi-k3", "to": "zai/glm-5.3", "attempt": 1, "error": {"kind": "llm", "llm_kind": "access_denied", "provider": "kimi", "status": 403}}}}}
{"seq": 13, "event": "agent.route.failover", "properties": {"stage": "spec", "visit": 2, "event": {"RouteFailover": {"from": "kimi/kimi-k3", "to": "zai/glm-5.3", "error": {"llm_kind": "access_denied"}}}}}
{"seq": 14, "event": "stage.started", "node_id": "review_merge.review_fix", "properties": {"index": 88}}
{"seq": 15, "event": "stage.failed", "node_id": "review_merge.review_fix", "properties": {"index": 88, "failure": {"message": "handler timed out after 900000ms", "category": "transient_infra", "system_actor": "timeout"}, "will_retry": true}}
{"seq": 16, "event": "stage.retrying", "node_id": "review_merge.review_fix", "properties": {"index": 88, "attempt": 1, "max_attempts": 2}}
{"seq": 17, "event": "stage.failed", "node_id": "review_merge.review_fix", "properties": {"index": 88, "failure": {"message": "handler timed out after 900000ms", "category": "transient_infra", "system_actor": "timeout"}, "will_retry": false}}
{"seq": 18, "event": "stage.failed", "node_id": "validate", "properties": {"failure": {"message": "Script failed with exit code: 1", "category": "deterministic"}}}
{"seq": 19, "event": "stage.completed", "node_id": "review_merge.refute_gate", "properties": {"status": "succeeded", "context_updates": {"refute_verdict": "fail", "refute_not_met": true, "refute_fix_attempts": 0}}}
{"seq": 20, "event": "stage.completed", "node_id": "review_merge.refute_gate", "properties": {"status": "succeeded", "context_updates": {"refute_verdict": "pass", "refute_not_met": "false"}}}
{"seq": 21, "event": "stage.completed", "node_id": "review_merge.refute_gate", "properties": {"status": "succeeded", "context_updates": {"refute_verdict": "fail"}}}
{"seq": 22, "event": "stage.completed", "node_id": "review_merge.standards_gate", "properties": {"context_updates": {"refute_verdict": "pass"}}}
{"seq": 23, "event": "stage.started", "node_id": "human_rescue", "properties": {}}
{"seq": 24, "event": "edge.selected", "properties": {"from_node": "review_merge.review_fix", "to_node": "review_merge.mark_needs_human", "reason": "unconditional", "stage_status": "failed"}}
{"seq": 25, "event": "stage.started", "node_id": "exit", "properties": {}}
{"seq": 26, "event": "stage.failed", "node_id": "validate", "properties": "not an object"}
{"seq": 27, "event": "agent.route.failover", "properties": {"stage": "spec", "event": "not an object"}}
{"seq": 28, "event": "edge.selected", "properties": {"from_node": "x"}}
"""


def events():
    return [json.loads(line) for line in EVENT_LINES.strip().splitlines()]


def test_stage_time_and_visits_come_from_the_stage_list():
    summary = summarize("R1", STAGES, events())
    improve = summary.stages["improve"]
    assert improve.visits == 2
    assert improve.wall_ms == 3_300_000
    # Both visits ran on a coder pool, whichever provider backs it.
    assert improve.box_ms == 3_300_000
    assert summary.stages["spec"].box_ms == 0
    assert summary.stages["human_rescue"].handler == "human"
    assert summary.stages["claim"].wall_ms == 5407


def test_every_timed_out_attempt_counts_even_when_retried():
    summary = summarize("R1", STAGES, events())
    review_fix = summary.stages["review_merge.review_fix"]
    assert review_fix.timeouts == 2
    assert review_fix.failures == {"transient_infra": 2}


def test_a_retried_stage_counts_both_attempts_wall_time():
    """Issue #66: the stage list's `wall_time_ms` records only the final attempt of a
    retried stage, so its time comes from the events instead -- the sum of both attempts.
    The first attempt times out (still counted), the second succeeds."""
    stages = [
        # the stage list's `wall_time_ms` is only the successful attempt (the bug)
        {"node_id": "coder", "handler": "agent", "wall_time_ms": 340_000,
         "provider_used": {"model": "coders-b"}},
    ]
    lines = [
        # attempt 1: times out after 30 minutes
        {"event": "stage.started", "node_id": "coder", "ts": "2026-10-27T15:28:36Z"},
        {"event": "stage.failed", "node_id": "coder",
         "properties": {"failure": {"system_actor": "timeout", "category": "transient_infra"},
                        "timing": {"wall_time_ms": 1_800_000}}},
        {"event": "stage.retrying", "node_id": "coder", "properties": {"attempt": 1}},
        # attempt 2: succeeds
        {"event": "stage.started", "node_id": "coder", "ts": "2026-10-27T15:58:43Z"},
        {"event": "stage.completed", "node_id": "coder",
         "properties": {"status": "succeeded", "timing": {"wall_time_ms": 340_000}}},
    ]
    summary = summarize("R1", stages, lines)
    coder = summary.stages["coder"]
    assert coder.wall_ms == 1_800_000 + 340_000
    assert coder.timeouts == 1
    # both attempts ran on the box, so its corrected wall time is all box time
    assert coder.box_ms == coder.wall_ms


def test_a_failure_on_a_node_missing_from_the_stage_list_is_still_counted():
    summary = summarize("R1", STAGES, events())
    validate = summary.stages["validate"]
    assert validate.handler == "unknown"
    assert validate.timeouts == 0
    assert validate.failures == {"deterministic": 1}


def test_failovers_are_counted_by_node_route_and_error_kind():
    summary = summarize("R1", STAGES, events())
    assert summary.failovers == {
        ("spec", "kimi/kimi-k3", "zai/glm-5.3", "access_denied"): 2,
    }


def test_path_keeps_the_last_edges_and_skips_incomplete_ones():
    summary = summarize("R1", STAGES, events())
    assert summary.path == [
        "start>claim",
        "review_merge.review_fix>review_merge.mark_needs_human",
    ]


def test_path_is_capped():
    many = [
        {"event": "edge.selected", "properties": {"from_node": f"n{i}", "to_node": f"n{i + 1}"}}
        for i in range(PATH_TAIL + 5)
    ]
    summary = summarize("R1", [], many)
    assert len(summary.path) == PATH_TAIL
    assert summary.path[-1] == f"n{PATH_TAIL + 4}>n{PATH_TAIL + 5}"


def test_terminal_node_is_the_last_node_started_other_than_exit():
    assert summarize("R1", STAGES, events()).terminal_node == "human_rescue"


def test_refute_verdicts_in_order_with_not_met_when_known():
    summary = summarize("R1", STAGES, events())
    assert summary.refute == [
        RefuteVerdict("fail", True),
        RefuteVerdict("pass", False),
        RefuteVerdict("fail", None),
    ]


def test_refute_verdict_reads_the_new_field_keys():
    # #40: unverifiable_only arrives as a bool or "true"/"false"; ci_credited as an
    # int or a digit string. Absent keys stay None.
    evs = [
        {"seq": 1, "event": "stage.completed", "node_id": "review_merge.refute_gate",
         "properties": {"status": "succeeded", "context_updates": {
             "refute_verdict": "fail", "refute_not_met": False,
             "refute_unverifiable_only": True, "refute_ci_credited": 3}}},
        {"seq": 2, "event": "stage.completed", "node_id": "review_merge.refute_gate",
         "properties": {"status": "succeeded", "context_updates": {
             "refute_verdict": "fail", "refute_not_met": False,
             "refute_unverifiable_only": "false", "refute_ci_credited": "2"}}},
        {"seq": 3, "event": "stage.completed", "node_id": "review_merge.refute_gate",
         "properties": {"status": "succeeded", "context_updates": {"refute_verdict": "pass"}}},
    ]
    assert summarize("R1", [], evs).refute == [
        RefuteVerdict("fail", False, True, 3),
        RefuteVerdict("fail", False, False, 2),
        RefuteVerdict("pass", None),
    ]


def test_refute_verdict_reads_the_hygiene_rulings():
    # #92: with every verdict `refute_gate` publishes how many diff-hygiene hits ended in each
    # ruling. An int or a digit string is read; an absent key stays None, never 0, and so does
    # anything that is not a count. A verdict from a run before the change is as it was.
    def completed(updates):
        return {"event": "stage.completed", "node_id": "review_merge.refute_gate",
                "properties": {"context_updates": updates}}

    evs = [
        completed({"refute_verdict": "pass", "refute_not_met": False,
                   "hygiene_cleared": 2, "hygiene_unsure": "1", "hygiene_tampering": 0}),
        completed({"refute_verdict": "fail", "refute_not_met": True,
                   "hygiene_cleared": "many", "hygiene_unsure": 1.5, "hygiene_tampering": True}),
        completed({"refute_verdict": "fail", "refute_not_met": True}),
    ]
    assert summarize("R1", [], evs).refute == [
        RefuteVerdict("pass", False, None, None, 2, 1, 0),
        RefuteVerdict("fail", True),
        RefuteVerdict("fail", True),
    ]



def test_refute_escalation_rows_follow_each_visit_that_published_an_outcome():
    """refuter-escalation C9: one row per `refute_escalate_gate` visit that published an
    outcome, in order, with the two counts as an int or a digit string. An absent count, or
    anything that is not a count, stays None; a visit that published no outcome is no row;
    and the Refuter's own verdicts are untouched by any of it (D10)."""
    def completed(updates):
        return {"event": "stage.completed", "node_id": "refute_escalate_gate",
                "properties": {"context_updates": updates}}

    evs = [
        {"event": "stage.completed", "node_id": "refute_gate",
         "properties": {"context_updates": {"refute_verdict": "fail", "refute_not_met": True}}},
        completed({"refute_escalation": "upheld", "refute_escalation_cleared": 0,
                   "refute_escalation_upheld": 2}),
        completed({"refute_escalation": "cleared", "refute_escalation_cleared": "1",
                   "refute_escalation_upheld": 0}),
        completed({"refute_escalation": "invalid"}),
        completed({"refute_route": "hold"}),
        completed({"refute_escalation": "partial", "refute_escalation_cleared": 1.5,
                   "refute_escalation_upheld": True}),
    ]
    summary = summarize("R1", [], evs, workflow="ralph")
    assert summary.refute_escalation == [
        RefuteEscalation("upheld", 0, 2),
        RefuteEscalation("cleared", 1, 0),
        RefuteEscalation("invalid", None, None),
        RefuteEscalation("partial", None, None),
    ]
    assert summary.refute == [RefuteVerdict("fail", True)]


def test_a_backlog_run_records_no_escalation_and_both_arms_read_their_own_gate():
    """`backlog` has no `refute_escalate_gate`, so the same events give it `[]`; `ralph-v2`
    reads its own gate exactly as `ralph` does (the nodes are R10 copies). A run whose events
    carry no escalation, in any workflow, records `[]`, which is what the collector stores."""
    evs = [
        {"event": "stage.completed", "node_id": "review_merge.refute_gate",
         "properties": {"context_updates": {"refute_verdict": "pass"}}},
        {"event": "stage.completed", "node_id": "refute_escalate_gate",
         "properties": {"context_updates": {"refute_escalation": "cleared",
                                            "refute_escalation_cleared": 1,
                                            "refute_escalation_upheld": 0}}},
    ]
    assert summarize("R1", [], evs).refute_escalation == []
    assert NODES["backlog"].refute_escalate_gate is None
    for workflow in ("ralph", "ralph-v2"):
        assert summarize("R1", [], evs, workflow=workflow).refute_escalation == [
            RefuteEscalation("cleared", 1, 0)
        ]
    quiet = [{"event": "stage.completed", "node_id": "refute_gate",
              "properties": {"context_updates": {"refute_verdict": "pass"}}}]
    assert summarize("R1", [], quiet, workflow="ralph").refute_escalation == []
    assert summarize("R1", [], quiet, workflow="ralph").task_reviews == []  # the default list, like this one


def test_counts_every_event_and_survives_an_empty_log():
    assert summarize("R1", STAGES, events()).events == 28
    empty = summarize("R1", [], [])
    assert empty.events == 0
    assert empty.stages == {}
    assert empty.terminal_node is None


def test_events_are_consumed_once_from_a_generator():
    summary = summarize("R1", STAGES, (event for event in events()))
    assert summary.events == 28


# --- the plan trial (#25): tokens per node, the coder's first edit, dispositions -----


def test_tokens_are_summed_per_node_with_reasoning_as_output():
    stages = [
        {"node_id": "plan", "handler": "agent", "wall_time_ms": 60_000,
         "provider_used": {"provider": "zai", "model": "glm-5.3"},
         "usage": {"tokens": {"input": 100, "output": 10, "reasoning": 5, "cache_read": 1000}}},
        {"node_id": "plan", "handler": "agent", "wall_time_ms": 60_000,
         "usage": {"tokens": {"input": 50, "output": 1, "reasoning": 0, "cache_read": 500}}},
        {"node_id": "claim", "handler": "command", "wall_time_ms": 10, "usage": "not an object"},
    ]
    summary = summarize("R1", stages, [])
    plan = summary.stages["plan"]
    assert (plan.input_tokens, plan.output_tokens, plan.cache_read_tokens) == (150, 16, 1500)
    assert summary.stages["claim"].input_tokens == 0


def test_first_edit_is_timed_once_per_coder_attempt():
    lines = [
        {"event": "stage.started", "node_id": "coder", "ts": "2026-10-13T10:00:00.000000000Z"},
        {"event": "agent.tool.started", "node_id": "coder", "ts": "2026-10-13T10:01:00Z",
         "properties": {"event": {"ToolCallStarted": {"tool_name": "read_file"}}}},
        {"event": "agent.tool.started", "node_id": "coder", "ts": "2026-10-13T10:03:30Z",
         "properties": {"event": {"ToolCallStarted": {"tool_name": "edit_file"}}}},
        {"event": "agent.tool.started", "node_id": "coder", "ts": "2026-10-13T10:04:00Z",
         "properties": {"event": {"ToolCallStarted": {"tool_name": "edit_file"}}}},
        # a rework edit is not the coder's
        {"event": "stage.started", "node_id": "rework_t1", "ts": "2026-10-13T11:00:00Z"},
        {"event": "agent.tool.started", "node_id": "rework_t1", "ts": "2026-10-13T11:00:10Z",
         "properties": {"event": {"ToolCallStarted": {"tool_name": "edit_file"}}}},
        # a coder attempt that never edits records nothing; the next one starts its own clock
        {"event": "stage.started", "node_id": "coder", "ts": "2026-10-13T12:00:00Z"},
        {"event": "stage.started", "node_id": "coder", "ts": "2026-10-13T13:00:00Z"},
        {"event": "agent.tool.started", "properties": {"stage": "coder",
         "event": {"ToolCallStarted": {"tool_name": "write_file"}}}, "ts": "2026-10-13T13:00:45Z"},
        {"event": "agent.tool.started", "node_id": "coder", "ts": "not a time",
         "properties": {"event": {"ToolCallStarted": {"tool_name": "edit_file"}}}},
    ]
    assert summarize("R1", [], lines).first_edit_ms == [210_000, 45_000]


def test_dispositions_come_from_improve_gate():
    lines = [
        {"event": "stage.completed", "node_id": "improve_gate",
         "properties": {"context_updates": {"task_disposition": "ready", "task_count": 3}}},
        {"event": "stage.completed", "node_id": "improve_gate",
         "properties": {"context_updates": {"task_disposition": "split"}}},
        {"event": "stage.completed", "node_id": "improve_gate",
         "properties": {"context_updates": {"task_disposition": "ready"}}},
        {"event": "stage.completed", "node_id": "next_task",
         "properties": {"context_updates": {"task_disposition": "none"}}},
        {"event": "stage.failed", "node_id": "improve_gate", "properties": {}},
    ]
    assert dict(summarize("R1", [], lines).dispositions) == {"ready": 2, "split": 1}


# --- task validation (ADR 0025): validate visits, unchecked files, final routes -------


def test_task_validation_visits_from_completions_and_failures():
    lines = [
        {"event": "stage.completed", "node_id": "validate",
         "properties": {"status": "succeeded", "timing": {"wall_time_ms": 120_000},
                        "context_updates": {
                            "task_validation_mode": "scoped", "task_validation_ok": True,
                            "task_validation_reason": "", "task_validation_unchecked": 3}}},
        {"event": "stage.completed", "node_id": "validate",
         "properties": {"status": "succeeded", "timing": {"wall_time_ms": 900_000},
                        "context_updates": {
                            "task_validation_mode": "full", "task_validation_ok": "false",
                            "task_validation_reason": "full_glob:backend/uv.lock",
                            "task_validation_unchecked": 0}}},
        # a green legacy visit: a completion with no routing keys, from before the change
        {"event": "stage.completed", "node_id": "validate",
         "properties": {"status": "succeeded", "timing": {"wall_time_ms": 60_000},
                        "context_updates": {"command.output": "blob://x"}}},
        # a red legacy visit has no completion at all; only its stage.failed says so
        {"event": "stage.failed", "node_id": "validate",
         "properties": {"timing": {"wall_time_ms": 450_000},
                        "failure": {"category": "deterministic"}}},
        {"event": "stage.failed", "node_id": "validate",
         "properties": {"timing": {"wall_time_ms": 1_800_000},
                        "failure": {"category": "transient_infra", "system_actor": "timeout"}}},
        # the merge phase's validate is a different node and must not be counted
        {"event": "stage.completed", "node_id": "review_merge.validate",
         "properties": {"status": "succeeded",
                        "context_updates": {"task_validation_mode": "scoped"}}},
    ]
    summary = summarize("R1", [], lines)
    assert [(v.mode, v.reason_class, v.ok, v.ms) for v in summary.task_validations] == [
        ("scoped", "", True, 120_000),
        ("full", "full_glob", False, 900_000),
        ("legacy", "", True, 60_000),
        ("legacy", "", False, 450_000),
        ("timeout", "", False, 1_800_000),
    ]
    assert summary.task_validation_unchecked == 3


def test_task_validation_ok_falls_back_to_the_stage_status():
    lines = [
        {"event": "stage.completed", "node_id": "validate",
         "properties": {"status": "failed", "context_updates": {"task_validation_mode": "scoped"}}},
        {"event": "stage.completed", "node_id": "validate",
         "properties": {"status": "succeeded", "context_updates": {}}},
    ]
    summary = summarize("R1", [], lines)
    assert [(v.mode, v.ok, v.ms) for v in summary.task_validations] == [
        ("scoped", False, 0), ("legacy", True, 0),
    ]


def test_final_routes_are_recorded_in_order_for_open_pr_prep_only():
    lines = [
        {"event": "stage.completed", "node_id": "open_pr_prep",
         "properties": {"context_updates": {"final_route": "fix"}}},
        {"event": "stage.completed", "node_id": "open_pr_prep",
         "properties": {"context_updates": {"final_route": "pr"}}},
        {"event": "stage.completed", "node_id": "open_pr",
         "properties": {"context_updates": {"final_route": "pr"}}},
        {"event": "stage.completed", "node_id": "open_pr_prep",
         "properties": {"context_updates": {}}},
    ]
    assert summarize("R1", [], lines).final_routes == ["fix", "pr"]


def test_untested_files_are_summed_over_validate_visits():
    lines = [
        {"event": "stage.completed", "node_id": "validate",
         "properties": {"status": "succeeded", "context_updates": {
             "task_validation_mode": "scoped", "task_validation_ok": True,
             "task_validation_untested": 2}}},
        {"event": "stage.completed", "node_id": "validate",
         "properties": {"status": "succeeded", "context_updates": {
             "task_validation_mode": "scoped", "task_validation_ok": True,
             "task_validation_untested": 1}}},
    ]
    assert summarize("R1", [], lines).task_validation_untested == 3


# --- the trial's second workflow (ADR 0029 C12) ------------------------------------


def test_a_ralph_summary_reads_its_own_node_ids():
    """`ralph`'s first edit comes from `iterate_t1`, its Refuter is its own
    `refute_gate`, and its Task validation is `check` -- none of which `backlog`'s
    ids would ever match."""
    stages = [
        {"node_id": "iterate_t1", "handler": "agent", "wall_time_ms": 60_000},
        {"node_id": "refute_gate", "handler": "command", "wall_time_ms": 1_000},
        {"node_id": "check", "handler": "command", "wall_time_ms": 30_000},
    ]
    events = [
        {"event": "stage.started", "node_id": "iterate_t1", "ts": "2026-10-21T10:00:00Z"},
        {
            "event": "agent.tool.started",
            "node_id": "iterate_t1",
            "ts": "2026-10-21T10:00:30Z",
            "properties": {"event": {"ToolCallStarted": {"tool_name": "edit_file"}}},
        },
        {
            "event": "stage.completed",
            "node_id": "refute_gate",
            "properties": {
                "context_updates": {
                    "refute_verdict": "fail",
                    "refute_not_met": True,
                    "refute_unverifiable_only": False,
                    "refute_ci_credited": 2,
                }
            },
        },
        {
            "event": "stage.completed",
            "node_id": "refute_gate",
            "properties": {
                "context_updates": {"refute_verdict": "pass", "refute_not_met": False}
            },
        },
        {
            "event": "stage.completed",
            "node_id": "check",
            "properties": {
                "context_updates": {
                    "task_validation_mode": "scoped",
                    "task_validation_ok": True,
                    "task_validation_untested": 1,
                }
            },
        },
        {
            "event": "stage.completed",
            "node_id": "pick",
            "properties": {"context_updates": {"phase": "post", "loop_exhausted": True}},
        },
        {"event": "stage.started", "node_id": "iterate_t2", "ts": "2026-10-21T11:00:00Z"},
        {
            "event": "edge.selected",
            "properties": {"from_node": "mark_stuck", "to_node": "learn_prep"},
        },
        {"event": "stage.started", "node_id": "learn_post", "ts": "2026-10-21T11:30:00Z"},
    ]

    summary = summarize("R1", stages, events, workflow="ralph")

    assert summary.first_edit_ms == [30_000]
    assert [v.verdict for v in summary.refute] == ["fail", "pass"]
    assert summary.refute[0].ci_credited == 2
    assert [v.mode for v in summary.task_validations] == ["scoped"]
    assert summary.task_validation_untested == 1
    assert summary.post_iterations == 1
    assert summary.loop_exhausted is True
    # The ending is the node that routed into `learn_prep`, not `learn_post`.
    assert summary.terminal_node == "mark_stuck"


def test_a_backlog_summary_ignores_ralphs_ids():
    """The table is a lookup, not a union: a stray `iterate_t1` row in a backlog run
    must not be read as a coder attempt."""
    stages = [{"node_id": "iterate_t1", "handler": "agent", "wall_time_ms": 1_000}]
    events = [
        {"event": "stage.started", "node_id": "iterate_t1", "ts": "2026-10-21T10:00:00Z"},
        {
            "event": "agent.tool.started",
            "node_id": "iterate_t1",
            "ts": "2026-10-21T10:00:30Z",
            "properties": {"event": {"ToolCallStarted": {"tool_name": "edit_file"}}},
        },
    ]
    summary = summarize("R1", stages, events)
    assert summary.first_edit_ms == []


def test_a_ralph_v2_summary_reads_ralphs_ids_without_the_fourth_rung():
    """The trial's ladder ends at `iterate_t3` (E16), so `iterate_t4` is not one of its
    coder attempts — and its Refuter is still `refute_gate`, not `backlog`'s imported
    gate: a missing row falls back to `backlog` and would read neither."""

    def edit(node: str) -> list[dict]:
        return [
            {"event": "stage.started", "node_id": node, "ts": "2026-11-24T10:00:00Z"},
            {
                "event": "agent.tool.started",
                "node_id": node,
                "ts": "2026-11-24T10:00:30Z",
                "properties": {"event": {"ToolCallStarted": {"tool_name": "edit_file"}}},
            },
        ]

    stages = [
        {"node_id": "iterate_t3", "handler": "agent", "wall_time_ms": 60_000},
        {"node_id": "iterate_t4", "handler": "agent", "wall_time_ms": 60_000},
    ]
    events = edit("iterate_t3") + edit("iterate_t4") + [
        {
            "event": "stage.completed",
            "node_id": "refute_gate",
            "properties": {"context_updates": {"refute_verdict": "pass"}},
        },
    ]

    summary = summarize("R1", stages, events, workflow="ralph-v2")

    assert summary.first_edit_ms == [30_000], "iterate_t3 counts, iterate_t4 does not"
    assert [v.verdict for v in summary.refute] == ["pass"]


def test_the_ralph_v2_row_is_ralphs_row_without_the_fourth_rung():
    """ralph-v2 10, step 5, as a diff against the original: `NODES["ralph-v2"]` is
    `ralph`'s row with one difference, `coder_nodes`.

    The test above drives `refute_gate` and the rungs through events. The other three
    fields are pinned by nothing else, and `backlog`'s ids for `validate` or
    `final_validation` would record no Task validation and no final route for every v2
    run, and read as a run that simply had none.
    """
    assert NODES["ralph-v2"] == replace(
        NODES["ralph"],
        coder_nodes=frozenset({"iterate_t1", "iterate_t2", "iterate_t3"}),
    )


def test_the_pre_reviews_arm_and_verdict_come_from_their_two_nodes():
    """`pre_review_prep` publishes the A/B arm and `pre_review_check` its verdict
    (pre-review-and-calibration Part B). Both graphs spell the ids identically, so a ralph
    run reads them too."""
    events = [
        {
            "event": "stage.completed",
            "node_id": "pre_review_prep",
            "properties": {"context_updates": {"pre_review_go": True, "pre_review_arm": "on"}},
        },
        {
            "event": "stage.completed",
            "node_id": "pre_review_check",
            "properties": {
                "context_updates": {"pre_review_kept": True, "pre_review_verdict": "kept"}
            },
        },
    ]
    for workflow in ("backlog", "ralph"):
        summary = summarize("R1", [], events, workflow=workflow)
        assert summary.pre_review_arm == "on"
        assert summary.pre_review_verdict == "kept"


def test_a_run_that_routes_past_the_review_records_its_arm_and_no_verdict():
    """The arm is published on the visit that routes past the review; the check never runs,
    so the verdict stays NULL rather than reading as `unchanged`."""
    events = [
        {
            "event": "stage.completed",
            "node_id": "pre_review_prep",
            "properties": {"context_updates": {"pre_review_go": False, "pre_review_arm": "off"}},
        }
    ]
    summary = summarize("R1", [], events)
    assert summary.pre_review_arm == "off"
    assert summary.pre_review_verdict is None


def test_the_last_pre_review_verdict_wins():
    events = [
        {
            "event": "stage.completed",
            "node_id": "pre_review_check",
            "properties": {"context_updates": {"pre_review_verdict": "red"}},
        },
        {
            "event": "stage.completed",
            "node_id": "pre_review_check",
            "properties": {"context_updates": {"pre_review_verdict": "no_base"}},
        },
    ]
    assert summarize("R1", [], events).pre_review_verdict == "no_base"


def test_plan_uncovered_comes_from_the_ready_plan_gate_visit():
    """Issue #74 (shadow): `plan_gate` publishes `plan_uncovered` on a ready plan. Both arms
    spell the id identically, so one collector reads them."""
    events = [
        {
            "event": "stage.completed",
            "node_id": "plan_gate",
            "properties": {"context_updates": {"plan_status": "ready", "plan_uncovered": 2}},
        }
    ]
    for workflow in ("ralph", "ralph-v2"):
        assert summarize("R1", [], events, workflow=workflow).plan_uncovered == 2


def test_plan_uncovered_is_none_without_a_ready_plan():
    """A non-ready disposition publishes no coverage; a run from before the gate records
    None, never 0."""
    non_ready = [
        {
            "event": "stage.completed",
            "node_id": "plan_gate",
            "properties": {"context_updates": {"plan_status": "redundant", "plan_uncovered": 0}},
        }
    ]
    assert summarize("R1", [], non_ready, workflow="ralph").plan_uncovered is None
    assert summarize("R1", [], [], workflow="ralph").plan_uncovered is None


def test_plan_uncovered_keeps_the_parse_failure_sentinel():
    """-1 is a coverage parse failure, distinct from None (not measured) and 0 (all covered),
    whether it arrives as a number or a digit string."""
    for value in (-1, "-1"):
        events = [
            {
                "event": "stage.completed",
                "node_id": "plan_gate",
                "properties": {"context_updates": {"plan_status": "ready", "plan_uncovered": value}},
            }
        ]
        assert summarize("R1", [], events, workflow="ralph").plan_uncovered == -1


def test_the_last_ready_plan_gate_visit_wins():
    """A repair turn re-validates; the plan that went forward is the last ready one."""
    events = [
        {
            "event": "stage.completed",
            "node_id": "plan_gate",
            "properties": {"context_updates": {"plan_status": "ready", "plan_uncovered": 3}},
        },
        {
            "event": "stage.completed",
            "node_id": "plan_gate",
            "properties": {"context_updates": {"plan_status": "ready", "plan_uncovered": 0}},
        },
    ]
    assert summarize("R1", [], events, workflow="ralph").plan_uncovered == 0


def _gate(uncovered, texts="[]"):
    return {"event": "stage.completed", "node_id": "plan_gate",
            "properties": {"context_updates": {"plan_status": "ready", "plan_uncovered": uncovered,
                                               "plan_uncovered_criteria": texts}}}


def _refuter(*rulings):
    """One `refute` visit: its submit, then its completion."""
    criteria = [{"criterion": text, "status": status, "evidence": "e"} for text, status in rulings]
    return [
        {"event": "agent.tool.started", "node_id": "refute",
         "properties": {"event": {"ToolCallStarted": {
             "tool_name": "mcp__io__submit", "arguments": {"criteria": criteria}}}}},
        {"event": "stage.completed", "node_id": "refute", "properties": {}},
    ]


def test_a_not_met_ruling_on_an_uncovered_criterion_is_counted():
    """Issue #74's measurement: did the Refuter later rule `not_met` on a criterion no Task
    covered? Both sides are compared as the gate compares them, across every Refuter visit."""
    texts = json.dumps(["The gate writes `x`.", "Docs name the row.", "Nobody rules on this."])
    events = [
        _gate(3, texts),
        *_refuter(("A covered criterion.", "not_met"), ("Docs name the row.", "met")),
        # a later round: another whitespace and case, quoted with its list markup
        *_refuter(("- [ ] the gate  writes `x`.", "not_met"), ("Docs name the row.", "unverifiable")),
    ]
    for workflow in ("ralph", "ralph-v2"):
        assert summarize("R1", [], events, workflow=workflow).plan_uncovered_not_met == 1


def test_a_not_met_ruling_elsewhere_is_not_the_uncovered_one():
    events = [_gate(1, json.dumps(["Docs name the row."])),
              *_refuter(("A covered criterion.", "not_met"))]
    assert summarize("R1", [], events, workflow="ralph").plan_uncovered_not_met == 0


def test_the_not_met_join_is_none_when_coverage_was_not_measured():
    refuted = _refuter(("Anything.", "not_met"))
    for events in ([_gate(-1), *refuted], refuted):
        assert summarize("R1", [], events, workflow="ralph").plan_uncovered_not_met is None
    assert summarize("R1", [], [_gate(0), *refuted], workflow="ralph").plan_uncovered_not_met == 0


def test_the_join_reads_the_last_ready_plan():
    events = [
        _gate(1, json.dumps(["Docs name the row."])),
        _gate(0),
        *_refuter(("Docs name the row.", "not_met")),
    ]
    assert summarize("R1", [], events, workflow="ralph").plan_uncovered_not_met == 0


def test_a_ruling_submitted_by_a_visit_that_then_failed_still_counts():
    """`refute_gate` accepts a receipted verdict from a stage that failed after submitting."""
    events = [_gate(1, json.dumps(["Docs name the row."])),
              _refuter(("Docs name the row.", "not_met"))[0],
              {"event": "stage.failed", "node_id": "refute", "properties": {}}]
    assert summarize("R1", [], events, workflow="ralph").plan_uncovered_not_met == 1
