//! `get_run` (C10): one run, from Run history when the scheduler has released
//! its lease, from the fabro API while it is live. This file is step 1 (the
//! `run_history` source); step 2, the fabro fallback for a run Run history
//! does not hold, is task 06's — see [`fabro_hand_over`].

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::{Capped, ObjField, ToolError};
use crate::tools::COVERAGE;
use crate::upstream::scheduler::{self, RunDetail, Scheduler, SchedulerApi, Summary};
use crate::upstream::unexpected_status;

pub const NAME: &str = "get_run";

/// The C8 `see` for a result the drop order could not cut to the cap: the
/// skill's recipe for reading the route directly (task 10 names the heading).
const SEE: &str = "the raw run history recipe";

/// C10 step 1: the fields of a `status: "ok"` summary the result carries, in
/// the order they render. (`status` and `terminal_node` are never dropped;
/// the rest leave in the cap order below.)
const SUMMARY_FIELDS: [&str; 13] = [
    "status",
    "terminal_node",
    "refute",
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
const DROP_ORDER: [&str; 7] = [
    "task_reviews",
    "task_plans",
    "task_validations",
    "first_round",
    "dispositions",
    "final_routes",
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
    let api = Scheduler::new(&config.scheduler_url);
    let args = args.clone();
    // C4: every upstream call runs in spawn_blocking.
    tokio::task::spawn_blocking(move || run(&api, &args))
        .await
        .expect("the get_run blocking task")
}

/// The tool's step 1 against any [`SchedulerApi`], so the tests drive it with
/// a stub serving the fixture files.
fn run<S: SchedulerApi>(api: &S, args: &Map<String, Value>) -> Result<String, ToolError> {
    let run_id = inputs::run_id_arg(args)?;
    let (status, body) = api.history_run(&run_id).map_err(|error| error.tool_error())?;
    match status {
        200 => {
            let detail =
                scheduler::parse_run_detail(&body).map_err(|error| error.tool_error())?;
            Ok(render_detail(&detail))
        }
        404 => Err(fabro_hand_over(&run_id)),
        status => Err(unexpected_status(scheduler::ROUTE_HISTORY_RUN, status, &body)),
    }
}

/// The hand-over to step 2 of `get_run` (C10), which task 06 builds: the
/// lookup, in the fabro API, of a run Run history does not hold — a live,
/// automation-fired, background or hand-fired run (and, per C9's degradation
/// rule, any run while the scheduler is unreachable). Until task 06 the answer
/// is `not_found` carrying COVERAGE.
fn fabro_hand_over(run_id: &str) -> ToolError {
    ToolError::not_found(format!(
        "run {run_id} has no Run history row, and the fabro lookup for live and \
         unleased runs is not built yet (it lands in task 06 of \
         docs/plans/factory-mcp); {COVERAGE}"
    ))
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

    const SUMMARIZED: &str =
        include_str!("../../tests/fixtures/scheduler/history-run-summarized.json");
    const UNSUMMARIZED: &str =
        include_str!("../../tests/fixtures/scheduler/history-run-unsummarized.json");
    const RUN_ID: &str = "01J9Z8Y7X6W5V4T3S2R1Q0P9N0";

    /// The stub the tool is tested against: it serves one canned answer for
    /// `/api/history/{run_id}`. No test reaches the network.
    struct Stub {
        status: u16,
        body: String,
    }

    impl Stub {
        fn ok(body: &str) -> Self {
            Self { status: 200, body: body.to_string() }
        }
    }

    impl SchedulerApi for Stub {
        fn history(&self, _query: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run never calls /api/history")
        }

        fn history_run(&self, _run_id: &str) -> Result<(u16, String), UpstreamError> {
            Ok((self.status, self.body.clone()))
        }
    }

    fn args(value: Value) -> Map<String, Value> {
        value.as_object().expect("object").clone()
    }

    fn call(stub: &Stub) -> Result<String, ToolError> {
        run(stub, &args(json!({"run_id": RUN_ID})))
    }

    fn call_ok(stub: &Stub) -> Value {
        let out = call(stub).expect("a result, not an error");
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
        assert_eq!(summary["task_plans"]["edges"], json!(0));
        assert_eq!(summary["loop_exhausted"], json!(0), "the 0/1 int passes through");
        for name in SUMMARY_FIELDS {
            assert!(summary.get(name).is_some(), "summary carries {name}");
        }
        assert_eq!(value["task_reviews"].as_array().expect("reviews").len(), 1);
        assert_eq!(value["task_reviews"][0]["task"], json!("T1"));
        assert!(value.get("note").is_none());
        assert!(value.get("truncated").is_none(), "the fixture fits whole");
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
                   "first_round": null, "task_plans": null});
        let value = call_ok(&Stub::ok(&serde_json::to_string(&detail).expect("body")));
        let summary = value["summary"].as_object().expect("summary object");
        let mut keys: Vec<&str> = summary.keys().map(String::as_str).collect();
        keys.sort_unstable();
        assert_eq!(keys, ["error", "status"], "status and error only: {summary:?}");
        assert_eq!(value["summary"]["status"], json!("error"));
        assert_eq!(value["summary"]["error"], json!("events page 3 timed out"));
        assert_eq!(value["task_reviews"].as_array().expect("reviews").len(), 1);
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
    fn a_404_hands_over_to_the_fabro_step() {
        let stub = Stub { status: 404, body: r#"{"detail":"no row"}"#.to_string() };
        let error = call(&stub).expect_err("no run");
        assert_eq!(error.code.as_str(), "not_found");
        assert!(error.message.contains(RUN_ID), "{}", error.message);
        assert!(
            error.message.contains("Run history holds released Coder leases only"),
            "the message carries COVERAGE: {}",
            error.message
        );
    }

    #[test]
    fn a_history_row_missing_run_id_is_upstream_unavailable_naming_it() {
        let mut detail: Value = serde_json::from_str(SUMMARIZED).expect("fixture");
        detail["history"].as_object_mut().expect("object").remove("run_id");
        let error = call(&Stub::ok(&serde_json::to_string(&detail).expect("body")))
            .expect_err("run_id is required");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("run_id"), "{}", error.message);
        assert!(error.message.contains("GET /api/history/{run_id}"), "{}", error.message);
    }
}
