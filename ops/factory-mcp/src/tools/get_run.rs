//! `get_run` (C10): one run, from Run history when the scheduler has released
//! its lease, from the fabro API while it is live or unleased. Step 1 is the
//! `run_history` source (task 05); step 2, the fabro fallback for a run Run
//! history does not hold — and the C9 degradation when the scheduler is
//! unreachable — is task 06's.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::{Capped, ObjField, ToolError};
use crate::tools::COVERAGE;
use crate::upstream::fabro::{self, Fabro, FabroApi, RunRecord, Stage};
use crate::upstream::scheduler::{self, RunDetail, Scheduler, SchedulerApi, Summary};
use crate::upstream::{UpstreamErrorKind, unexpected_status};

pub const NAME: &str = "get_run";

/// The C8 `see` for a result the drop order could not cut to the cap: the
/// skill's recipe for reading the route directly (task 10 names the heading).
/// The fabro-source result has no C10 drop order and is small by construction,
/// so for it this is unreachable in practice.
const SEE: &str = "the raw run history recipe";

/// C10 step 1: the fields of a `status: "ok"` summary the result carries, in
/// the order they render. (`status` and `terminal_node` are never dropped;
/// the rest leave in the cap order below.)
const SUMMARY_FIELDS: [&str; 14] = [
    "status",
    "terminal_node",
    "refute",
    "refute_escalation",
    "task_validations",
    "dispositions",
    "final_routes",
    "post_iterations",
    "loop_exhausted",
    "task_sources",
    "pre_review_arm",
    "pre_review_verdict",
    "first_round",
    "task_plans",
];

/// C10 step 1's cap order, dropped first to last. `task_reviews` is top-level;
/// the rest are the summary's own fields (C8's one order across both levels).
const DROP_ORDER: [&str; 8] = [
    "task_reviews",
    "task_plans",
    "task_validations",
    "first_round",
    "dispositions",
    "final_routes",
    // The escalation's record leaves just before the Refuter's own verdicts do
    // (refuter-escalation C9): the verdicts are the older, more compared column.
    "refute_escalation",
    "refute",
];

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {
            "run_id": {"type": "string", "description": "The run's 26-character id."}
        },
        "required": ["run_id"],
        "additionalProperties": false
    }))
    .expect("static get_run schema");
    Tool::new(
        NAME,
        format!(
            "One run in full: its Run history row, its summary and its Task reviews \
             once released, or its live status and current stage from fabro. {COVERAGE}"
        ),
        schema,
    )
}

pub async fn call(config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    let scheduler = Scheduler::new(&config.scheduler_url);
    let fabro = Fabro::new(&config.fabro_url, &config.fabro_token);
    let args = args.clone();
    // C4: every upstream call runs in spawn_blocking.
    tokio::task::spawn_blocking(move || run(&scheduler, &fabro, &args))
        .await
        .expect("the get_run blocking task")
}

/// The tool against any [`SchedulerApi`] and [`FabroApi`], so the tests drive
/// it with stubs serving the fixture files.
fn run<S: SchedulerApi, F: FabroApi>(
    scheduler: &S,
    fabro: &F,
    args: &Map<String, Value>,
) -> Result<String, ToolError> {
    let run_id = inputs::run_id_arg(args)?;
    match scheduler.history_run(&run_id) {
        Ok((200, body)) => {
            let detail =
                scheduler::parse_run_detail(&body).map_err(|error| error.tool_error())?;
            Ok(render_detail(&detail))
        }
        Ok((404, _)) => from_fabro(fabro, &run_id, false),
        // C9 degradation: the scheduler is unreachable (a transport failure,
        // not an answer), so fabro alone decides — and the result says the
        // history half is missing rather than pretending there is no row.
        Err(error) if matches!(error.kind, UpstreamErrorKind::Transport(_)) => {
            from_fabro(fabro, &run_id, true)
        }
        Ok((status, body)) => Err(unexpected_status(scheduler::ROUTE_HISTORY_RUN, status, &body)),
        Err(error) => Err(error.tool_error()),
    }
}

/// C10 step 2: the run from fabro, for a run Run history does not hold (a
/// live, automation-fired, background or hand-fired run) or when the
/// scheduler is unreachable. `scheduler_down` marks the C9 degradation.
fn from_fabro<F: FabroApi>(
    fabro: &F,
    run_id: &str,
    scheduler_down: bool,
) -> Result<String, ToolError> {
    let (status, body) = fabro.run(run_id).map_err(|error| error.tool_error())?;
    match status {
        200 => {
            let record = fabro::parse_run_record(&body).map_err(|error| error.tool_error())?;
            let stage = newest_stage(fabro, run_id)?;
            let now = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|since| since.as_secs() as i64)
                .unwrap_or_default();
            Ok(render_fabro(&record, stage, scheduler_down, now))
        }
        // C10 step 3: neither source has the run.
        404 => {
            let message = if scheduler_down {
                format!(
                    "fabro has no run {run_id}, and the scheduler is unreachable so Run \
                     history could not be asked; {COVERAGE}"
                )
            } else {
                format!("run {run_id} is in neither Run history nor fabro; {COVERAGE}")
            };
            Err(ToolError::not_found(message))
        }
        status => Err(unexpected_status(fabro::ROUTE_RUN, status, &body)),
    }
}

/// The run's current stage: the newest with status `running`, else the newest
/// (the probe's rule, `fs/probe.py`: a run spends a moment between stages with
/// none marked running). `None` for a run with no stages yet.
fn newest_stage<F: FabroApi>(fabro: &F, run_id: &str) -> Result<Option<Stage>, ToolError> {
    let (status, body) = fabro.stages(run_id).map_err(|error| error.tool_error())?;
    match status {
        200 => {
            let list = fabro::parse_stages(&body).map_err(|error| error.tool_error())?;
            let newest = |running_only: bool| {
                list.data
                    .iter()
                    .filter(|stage| !running_only || stage.status == "running")
                    .max_by_key(|stage| stage.started_at.clone().unwrap_or_default())
                    .cloned()
            };
            Ok(newest(true).or_else(|| newest(false)))
        }
        status => Err(unexpected_status(fabro::ROUTE_STAGES, status, &body)),
    }
}

/// Seconds since `last_event_at`, or `None` when fabro sent none or sent one
/// that does not parse (C8: absent, never zero). The parser accepts more than
/// six fractional digits — fabro writes nanoseconds (`…08.844946264Z`), which
/// is why `ops/fabro-run-status.sh` trims for python; chrono's RFC 3339 parser
/// takes them as they are.
fn last_event_age_s(last_event_at: Option<&str>, now_epoch_s: i64) -> Option<i64> {
    let at = chrono::DateTime::parse_from_rfc3339(last_event_at?).ok()?;
    Some((now_epoch_s - at.timestamp()).max(0))
}

/// The C10 step-2 result: the run's live status from fabro. The field order
/// is C10's; `pending_control` appears only when non-null. C10 states no drop
/// order for this source — every field is a short value from the run record —
/// so the cap helper gets an empty one and this never truncates in practice.
fn render_fabro(
    record: &RunRecord,
    stage: Option<Stage>,
    scheduler_down: bool,
    now_epoch_s: i64,
) -> String {
    let mut fields = vec![("source".to_string(), json!("fabro"))];
    if scheduler_down {
        fields.push(("history".to_string(), json!("upstream_unavailable")));
    }
    fields.push(("status".to_string(), json!(record.lifecycle.status.kind)));
    fields.push(("reason".to_string(), json!(record.lifecycle.status.reason)));
    fields.push(("error".to_string(), record.lifecycle.error.clone().unwrap_or(Value::Null)));
    if let Some(pending) = &record.lifecycle.pending_control {
        fields.push(("pending_control".to_string(), pending.clone()));
    }
    fields.push(("workflow".to_string(), json!(record.workflow.graph_name)));
    fields.push(("repository".to_string(), json!(record.repository.name)));
    fields.push((
        "last_event_age_s".to_string(),
        json!(last_event_age_s(record.timestamps.last_event_at.as_deref(), now_epoch_s)),
    ));
    fields.push((
        "stage".to_string(),
        match &stage {
            None => Value::Null,
            Some(stage) => json!({
                "node_id": stage.node_id,
                "visit": stage.visit,
                "status": stage.status,
                "started_at": stage.started_at,
            }),
        },
    ));
    Capped::object(fields, &[], SEE)
}

/// The C10 step-1 result: the history row as `list_runs` renders it, the
/// summary in one of its three shapes, and the Task reviews — cut by the C8
/// cap in `DROP_ORDER`.
fn render_detail(detail: &RunDetail) -> String {
    let mut fields = vec![
        ObjField::Value("source".to_string(), json!("run_history")),
        ObjField::Value(
            "history".to_string(),
            serde_json::to_value(&detail.history).expect("a history row serializes"),
        ),
    ];
    match &detail.summary {
        None => {
            fields.push(ObjField::Value("summary".to_string(), Value::Null));
            fields.push(ObjField::Value("note".to_string(), json!("not summarized yet")));
        }
        Some(summary) if summary.status != "ok" => {
            fields.push(ObjField::Value(
                "summary".to_string(),
                json!({"status": summary.status, "error": summary.error}),
            ));
        }
        Some(summary) => {
            fields.push(ObjField::Object("summary".to_string(), summary_fields(summary)));
        }
    }
    fields.push(ObjField::Value("task_reviews".to_string(), json!(detail.task_reviews)));
    Capped::object_fields(fields, &DROP_ORDER, SEE)
}

/// The `status: "ok"` summary's carried fields, in C10's order; a column the
/// scheduler published as `null` stays `null` (C8).
fn summary_fields(summary: &Summary) -> Vec<(String, Value)> {
    let by_name = |name: &str| -> Value {
        match name {
            "status" => json!(summary.status),
            "terminal_node" => json!(summary.terminal_node),
            "refute" => json!(summary.refute),
            "refute_escalation" => json!(summary.refute_escalation),
            "task_validations" => json!(summary.task_validations),
            "dispositions" => json!(summary.dispositions),
            "final_routes" => json!(summary.final_routes),
            "post_iterations" => json!(summary.post_iterations),
            "loop_exhausted" => json!(summary.loop_exhausted),
            "task_sources" => json!(summary.task_sources),
            "pre_review_arm" => json!(summary.pre_review_arm),
            "pre_review_verdict" => json!(summary.pre_review_verdict),
            "first_round" => json!(summary.first_round),
            "task_plans" => json!(summary.task_plans),
            other => unreachable!("SUMMARY_FIELDS is the closed list: {other}"),
        }
    };
    SUMMARY_FIELDS.iter().map(|name| (name.to_string(), by_name(name))).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::result::RESULT_CAP;
    use crate::upstream::UpstreamError;
    use crate::upstream::fabro::FabroApi;

    const SUMMARIZED: &str =
        include_str!("../../tests/fixtures/scheduler/history-run-summarized.json");
    const UNSUMMARIZED: &str =
        include_str!("../../tests/fixtures/scheduler/history-run-unsummarized.json");
    const RUN_LIVE: &str = include_str!("../../tests/fixtures/fabro/run-live.json");
    const RUN_FINISHED: &str = include_str!("../../tests/fixtures/fabro/run-finished.json");
    const RUN_NOT_FOUND: &str = include_str!("../../tests/fixtures/fabro/run-not-found.json");
    const STAGES_LIVE: &str = include_str!("../../tests/fixtures/fabro/stages-live.json");
    const RUN_ID: &str = "01J9Z8Y7X6W5V4T3S2R1Q0P9N0";

    /// The scheduler stub: one canned answer for `/api/history/{run_id}`, or a
    /// transport failure for the scheduler-is-down case. No test reaches the
    /// network.
    enum Stub {
        Answer(u16, String),
        Down,
    }

    impl Stub {
        fn ok(body: &str) -> Self {
            Self::Answer(200, body.to_string())
        }

        fn no_row() -> Self {
            Self::Answer(404, r#"{"detail":"no row"}"#.to_string())
        }
    }

    impl SchedulerApi for Stub {
        fn history(&self, _query: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run never calls /api/history")
        }

        fn history_run(&self, _run_id: &str) -> Result<(u16, String), UpstreamError> {
            match self {
                Stub::Answer(status, body) => Ok((*status, body.clone())),
                Stub::Down => Err(UpstreamError {
                    route: scheduler::ROUTE_HISTORY_RUN.to_string(),
                    kind: UpstreamErrorKind::Transport("connection failed".to_string()),
                }),
            }
        }

        fn queue(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run never calls /api/queue")
        }

        fn pools(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run never calls /api/pools")
        }

        fn box_health(&self, _: u32) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run never calls /api/box-health")
        }

        fn health(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run never calls /health")
        }

        fn calibration(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run never calls /api/background/calibration")
        }

        fn scorecard(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run never calls /api/scorecard")
        }

        fn scorecard_workflows(
            &self,
            _: &[(&str, String)],
        ) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run never calls /api/scorecard/workflows")
        }
        fn cancel(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run never POSTs")
        }

        fn drain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run never POSTs")
        }

        fn undrain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run never POSTs")
        }
    }

    /// The fabro stub: canned answers for the run record and the stage list.
    struct FabroStub {
        run: (u16, String),
        stages: (u16, String),
    }

    impl FabroStub {
        fn ok(run: &str, stages: &str) -> Self {
            Self { run: (200, run.to_string()), stages: (200, stages.to_string()) }
        }

        fn no_run() -> Self {
            Self { run: (404, RUN_NOT_FOUND.to_string()), stages: (404, RUN_NOT_FOUND.to_string()) }
        }
    }

    impl FabroApi for FabroStub {
        fn run(&self, _run_id: &str) -> Result<(u16, String), UpstreamError> {
            Ok(self.run.clone())
        }

        fn stages(&self, _run_id: &str) -> Result<(u16, String), UpstreamError> {
            Ok(self.stages.clone())
        }

        fn events(
            &self,
            _run_id: &str,
            _since_seq: u64,
            _limit: u32,
        ) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run never pages events")
        }
    }

    fn args(value: Value) -> Map<String, Value> {
        value.as_object().expect("object").clone()
    }

    fn call(stub: &Stub, fabro: &FabroStub) -> Result<String, ToolError> {
        run(stub, fabro, &args(json!({"run_id": RUN_ID})))
    }

    fn call_ok(stub: &Stub) -> Value {
        // The step-1 paths never touch fabro.
        let out = call(stub, &FabroStub::no_run()).expect("a result, not an error");
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        serde_json::from_str(&out).expect("valid JSON")
    }

    #[test]
    fn a_summarized_run_renders_the_whole_detail() {
        let value = call_ok(&Stub::ok(SUMMARIZED));
        assert_eq!(value["source"], json!("run_history"));
        assert_eq!(value["history"]["run_id"], json!(RUN_ID));
        assert_eq!(value["history"]["outcome"], json!("succeeded"), "kind renamed");
        assert!(value["history"].get("kind").is_none());
        assert!(value["history"].get("pr_url").is_none());
        let summary = &value["summary"];
        assert_eq!(summary["status"], json!("ok"));
        assert_eq!(summary["terminal_node"], json!("open_pr"));
        assert_eq!(summary["refute"][0]["verdict"], json!("pass"));
        // The recorded run predates the escalation: its column is NULL, and C8 passes
        // a NULL through rather than inventing an empty list (refuter-escalation C9).
        assert_eq!(summary["refute_escalation"], json!(null));
        assert_eq!(summary["task_plans"]["edges"], json!(0));
        assert_eq!(summary["loop_exhausted"], json!(0), "the 0/1 int passes through");
        for name in SUMMARY_FIELDS {
            assert!(summary.get(name).is_some(), "summary carries {name}");
        }
        assert!(summary.get("path").is_none(), "path is the routing fallback, not rendered");
        assert_eq!(value["task_reviews"].as_array().expect("reviews").len(), 1);
        assert_eq!(value["task_reviews"][0]["task"], json!("T1"));
        assert!(value.get("note").is_none());
        assert!(value.get("truncated").is_none(), "the fixture fits whole");
    }

    /// C2 publishes a column that failed to parse as `{"unparsed": …}`;
    /// `path` is never rendered here, so it must not fail the call.
    #[test]
    fn an_unparsed_path_does_not_fail_get_run() {
        let mut detail: Value = serde_json::from_str(SUMMARIZED).expect("fixture");
        detail["summary"]["path"] = json!({"unparsed": "claim>prep,"});
        let value = call_ok(&Stub::ok(&serde_json::to_string(&detail).expect("body")));
        assert_eq!(value["summary"]["status"], json!("ok"));
    }

    #[test]
    fn an_unsummarized_run_says_so() {
        let value = call_ok(&Stub::ok(UNSUMMARIZED));
        assert_eq!(value["source"], json!("run_history"));
        assert_eq!(value["summary"], json!(null));
        assert_eq!(value["note"], json!("not summarized yet"));
        assert_eq!(value["task_reviews"], json!([]));
    }

    #[test]
    fn a_summary_that_is_not_ok_carries_status_and_error_only() {
        let mut detail: Value = serde_json::from_str(SUMMARIZED).expect("fixture");
        detail["summary"] =
            json!({"status": "error", "error": "events page 3 timed out", "refute": null,
                   "terminal_node": null, "task_validations": null, "dispositions": null,
                   "final_routes": null, "post_iterations": null, "loop_exhausted": null,
                   "task_sources": null, "pre_review_arm": null, "pre_review_verdict": null,
                   "first_round": null, "task_plans": null, "path": null});
        let value = call_ok(&Stub::ok(&serde_json::to_string(&detail).expect("body")));
        let summary = value["summary"].as_object().expect("summary object");
        let mut keys: Vec<&str> = summary.keys().map(String::as_str).collect();
        keys.sort_unstable();
        assert_eq!(keys, ["error", "status"], "status and error only: {summary:?}");
        assert_eq!(value["summary"]["status"], json!("error"));
        assert_eq!(value["summary"]["error"], json!("events page 3 timed out"));
        assert_eq!(value["task_reviews"].as_array().expect("reviews").len(), 1);
    }

    /// refuter-escalation C9: a summarized run that escalated carries one entry per
    /// `refute_escalate_gate` visit, in order, with its outcome and counts; a run with
    /// none carries `[]`, which is what the scheduler stores for it.
    #[test]
    fn the_escalation_record_renders_in_order_or_as_an_empty_list() {
        let mut detail: Value = serde_json::from_str(SUMMARIZED).expect("fixture");
        detail["summary"]["refute_escalation"] = json!([
            {"outcome": "upheld", "cleared": 0, "upheld": 2},
            {"outcome": "cleared", "cleared": 1, "upheld": 0},
        ]);
        let value = call_ok(&Stub::ok(&serde_json::to_string(&detail).expect("body")));
        assert_eq!(value["summary"]["refute_escalation"], json!([
            {"outcome": "upheld", "cleared": 0, "upheld": 2},
            {"outcome": "cleared", "cleared": 1, "upheld": 0},
        ]));
        let names: Vec<&str> = value["summary"].as_object().expect("object").keys().map(String::as_str).collect();
        let at = |name: &str| names.iter().position(|n| *n == name).expect("carried");
        assert!(at("refute") < at("refute_escalation") && at("refute_escalation") < at("task_validations"));

        detail["summary"]["refute_escalation"] = json!([]);
        let value = call_ok(&Stub::ok(&serde_json::to_string(&detail).expect("body")));
        assert_eq!(value["summary"]["refute_escalation"], json!([]));
    }

    /// refuter-escalation C9: `refute_escalation` leaves just before `refute`, so a result
    /// over the cap drops the escalation's record first and keeps the verdicts.
    #[test]
    fn an_oversized_detail_drops_the_escalation_before_the_verdicts() {
        let mut detail: Value = serde_json::from_str(SUMMARIZED).expect("fixture");
        detail["summary"]["refute"] = json!([{"pad": "r".repeat(5000)}]);
        detail["summary"]["refute_escalation"] = json!([{"pad": "e".repeat(3000)}]);
        let value = call_ok(&Stub::ok(&serde_json::to_string(&detail).expect("body")));
        let omitted = value["truncated"]["omitted"].as_array().expect("omitted");
        let omitted: Vec<&str> = omitted.iter().map(|v| v.as_str().expect("name")).collect();
        assert_eq!(
            omitted,
            ["task_reviews", "task_plans", "task_validations", "first_round", "dispositions", "final_routes", "refute_escalation"]
        );
        assert!(value["summary"].get("refute_escalation").is_none());
        assert_eq!(value["summary"]["refute"][0]["pad"], json!("r".repeat(5000)));
    }

    #[test]
    fn an_oversized_detail_drops_in_the_c10_order() {
        let mut detail: Value = serde_json::from_str(SUMMARIZED).expect("fixture");
        // Each ~4000 bytes: dropping task_reviews, task_plans and
        // task_validations brings the rest under the cap; dropping two does
        // not.
        detail["summary"]["task_plans"] = json!({"pad": "p".repeat(4000)});
        detail["summary"]["task_validations"] = json!([["v".repeat(4000)]]);
        detail["summary"]["first_round"] = json!({"pad": "f".repeat(4000)});
        detail["task_reviews"] = json!([{"pad": "t".repeat(4000)}]);
        let value = call_ok(&Stub::ok(&serde_json::to_string(&detail).expect("body")));
        let omitted = value["truncated"]["omitted"].as_array().expect("omitted");
        let omitted: Vec<&str> = omitted.iter().map(|v| v.as_str().expect("name")).collect();
        assert_eq!(omitted, ["task_reviews", "task_plans", "task_validations"]);
        assert!(value.get("task_reviews").is_none());
        assert!(value["summary"].get("task_plans").is_none());
        assert!(value["summary"].get("task_validations").is_none());
        // The rest of the summary survived, in order.
        assert_eq!(value["summary"]["first_round"]["pad"], json!("f".repeat(4000)));
        assert_eq!(value["summary"]["status"], json!("ok"));
    }

    #[test]
    fn a_history_row_missing_run_id_is_upstream_unavailable_naming_it() {
        let mut detail: Value = serde_json::from_str(SUMMARIZED).expect("fixture");
        detail["history"].as_object_mut().expect("object").remove("run_id");
        let error = call(&Stub::ok(&serde_json::to_string(&detail).expect("body")), &FabroStub::no_run())
            .expect_err("run_id is required");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("run_id"), "{}", error.message);
        assert!(error.message.contains("GET /api/history/{run_id}"), "{}", error.message);
    }

    // ---- step 2: the fabro source (task 06) ----

    #[test]
    fn a_live_run_answers_from_fabro() {
        let value: Value = call(&Stub::no_row(), &FabroStub::ok(RUN_LIVE, STAGES_LIVE))
            .map(|out| serde_json::from_str(&out).expect("valid JSON"))
            .expect("a result, not an error");
        assert_eq!(value["source"], json!("fabro"));
        assert!(value.get("history").is_none(), "no degradation marker on a 404");
        assert_eq!(value["status"], json!("running"));
        assert_eq!(value["reason"], json!(null));
        assert_eq!(value["error"], json!(null));
        assert!(value.get("pending_control").is_none(), "only when non-null");
        assert_eq!(value["workflow"], json!("Ralph"));
        assert_eq!(value["repository"], json!("owner/repo-a"));
        assert!(value["last_event_age_s"].is_i64(), "an age: {value}");
        // The newest running stage of the fixture.
        assert_eq!(value["stage"]["node_id"], json!("local_spec"));
        assert_eq!(value["stage"]["visit"], json!(1));
        assert_eq!(value["stage"]["status"], json!("running"));
        assert_eq!(value["stage"]["started_at"], json!("2026-11-29T08:03:44.164388282Z"));
    }

    #[test]
    fn a_finished_run_with_no_lease_answers_from_fabro() {
        // A stages list with no running stage: the newest stage wins.
        let mut stages: Value = serde_json::from_str(STAGES_LIVE).expect("fixture");
        stages["data"].as_array_mut().expect("data").pop();
        let fabro =
            FabroStub::ok(RUN_FINISHED, &serde_json::to_string(&stages).expect("body"));
        let value: Value = call(&Stub::no_row(), &fabro)
            .map(|out| serde_json::from_str(&out).expect("valid JSON"))
            .expect("a result, not an error");
        assert_eq!(value["source"], json!("fabro"));
        assert_eq!(value["status"], json!("succeeded"));
        assert_eq!(value["reason"], json!("completed"));
        assert_eq!(value["repository"], json!("owner/repo-b"));
        assert_eq!(value["stage"]["node_id"], json!("local_standards"), "the newest stage");
        assert_eq!(value["stage"]["status"], json!("failed"));
    }

    #[test]
    fn a_non_null_pending_control_passes_through() {
        // C10: `pending_control` appears only when non-null — pin the non-null
        // half too, so dropping the field entirely cannot stay green.
        let mut record: Value = serde_json::from_str(RUN_LIVE).expect("fixture");
        record["lifecycle"]["pending_control"] = json!({"kind": "cancel"});
        let fabro =
            FabroStub { run: (200, record.to_string()), stages: (200, STAGES_LIVE.to_string()) };
        let value: Value = call(&Stub::no_row(), &fabro)
            .map(|out| serde_json::from_str(&out).expect("valid JSON"))
            .expect("a result, not an error");
        assert_eq!(value["pending_control"], json!({"kind": "cancel"}));
    }

    #[test]
    fn a_run_in_neither_source_is_not_found_with_the_coverage_sentence() {
        let error = call(&Stub::no_row(), &FabroStub::no_run()).expect_err("no run anywhere");
        assert_eq!(error.code.as_str(), "not_found");
        assert!(error.message.contains(RUN_ID), "{}", error.message);
        assert!(
            error.message.contains("Run history holds released Coder leases only"),
            "the message carries COVERAGE: {}",
            error.message
        );
    }

    #[test]
    fn a_down_scheduler_still_answers_from_fabro_with_the_degradation_marker() {
        let value: Value = call(&Stub::Down, &FabroStub::ok(RUN_LIVE, STAGES_LIVE))
            .map(|out| serde_json::from_str(&out).expect("valid JSON"))
            .expect("a result, not an error");
        assert_eq!(value["source"], json!("fabro"));
        assert_eq!(value["history"], json!("upstream_unavailable"));
        assert_eq!(value["status"], json!("running"));
    }

    #[test]
    fn a_down_scheduler_and_a_fabro_404_is_not_found_saying_so() {
        let error = call(&Stub::Down, &FabroStub::no_run()).expect_err("no run anywhere");
        assert_eq!(error.code.as_str(), "not_found");
        assert!(error.message.contains("unreachable"), "{}", error.message);
        assert!(
            error.message.contains("Run history holds released Coder leases only"),
            "{}",
            error.message
        );
    }

    #[test]
    fn a_run_record_missing_lifecycle_is_upstream_unavailable_naming_it() {
        let mut record: Value = serde_json::from_str(RUN_LIVE).expect("fixture");
        record.as_object_mut().expect("object").remove("lifecycle");
        let fabro =
            FabroStub { run: (200, record.to_string()), stages: (200, STAGES_LIVE.to_string()) };
        let error = call(&Stub::no_row(), &fabro).expect_err("lifecycle is required");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("lifecycle"), "{}", error.message);
        assert!(error.message.contains("GET /runs/{id}"), "{}", error.message);
    }

    #[test]
    fn the_age_parser_takes_more_than_six_fractional_digits() {
        // The recorded nanosecond timestamp; python's fromisoformat rejects
        // this (ops/fabro-run-status.sh:84), chrono does not.
        let at = "2026-11-29T08:04:08.844946264Z";
        let epoch = chrono::DateTime::parse_from_rfc3339(at).expect("chrono parses").timestamp();
        assert_eq!(last_event_age_s(Some(at), epoch + 90), Some(90));
        assert_eq!(last_event_age_s(Some(at), epoch - 5), Some(0), "never negative");
        assert_eq!(last_event_age_s(None, epoch), None, "absent, never zero");
        assert_eq!(last_event_age_s(Some("not a timestamp"), epoch), None);
    }
}
