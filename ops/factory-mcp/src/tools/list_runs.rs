//! `list_runs` (C10): finished runs from the scheduler's Run history
//! (`/api/history`, C1). The `outcome` input is the scheduler's `kind` (O9):
//! mapped on the way out, renamed back on the way in. The tool asks for
//! `limit + 1` rows; the extra row is how it knows the list continues, and
//! the C8 helper cuts the page to the cap with a cursor built from the last
//! row actually shown.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::{Capped, ToolError};
use crate::tools::COVERAGE;
use crate::upstream::scheduler::{self, HistoryRow, Scheduler, SchedulerApi};
use crate::upstream::unexpected_status;

pub const NAME: &str = "list_runs";

/// The C8 `see` for a page nothing fits on: the skill's recipe for reading
/// the route directly (task 10 names the heading).
const SEE: &str = "the raw run history recipe";

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {
            "since": {
                "type": "string",
                "description": "First finished_at to include: YYYY-MM-DD or RFC 3339, UTC when no zone."
            },
            "until": {
                "type": "string",
                "description": "Last finished_at, exclusive: YYYY-MM-DD or RFC 3339."
            },
            "repo": {"type": "string", "description": "One repository, owner/name."},
            "workflow": {"type": "string", "description": "One workflow package name, e.g. backlog."},
            "outcome": {
                "type": "string",
                "enum": ["succeeded", "failed", "dead", "lost"],
                "description": "The Run outcome."
            },
            "issue": {"type": "integer", "minimum": 1, "maximum": 1000000000, "description": "One issue number."},
            "pr": {"type": "integer", "minimum": 1, "maximum": 1000000000, "description": "One PR number."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "Rows to return (default 20)."},
            "cursor": {"type": "string", "description": "The cursor from a previous call's truncated.next."}
        },
        "required": ["since"],
        "additionalProperties": false
    }))
    .expect("static list_runs schema");
    Tool::new(
        NAME,
        format!(
            "List finished runs from Run history, newest first: outcome, reason, \
             tokens, cost, precheck verdict and more, one compact row each. {COVERAGE}"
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
        .expect("the list_runs blocking task")
}

/// The validated arguments (C6: checked before any URL is built).
struct ListArgs {
    since: String,
    until: Option<String>,
    repo: Option<String>,
    workflow: Option<String>,
    outcome: Option<String>,
    issue: Option<i64>,
    pr: Option<i64>,
    limit: usize,
    cursor: Option<String>,
}

fn parse_args(args: &Map<String, Value>) -> Result<ListArgs, ToolError> {
    Ok(ListArgs {
        since: inputs::req_date_arg(args, "since")?,
        until: inputs::date_arg(args, "until")?,
        repo: inputs::repo_arg(args, "repo")?,
        workflow: inputs::workflow_arg(args)?,
        outcome: inputs::outcome_arg(args)?,
        issue: inputs::issue_arg(args, "issue")?,
        pr: inputs::issue_arg(args, "pr")?,
        limit: inputs::range_arg(args, "limit", 1, 50)?.unwrap_or(20) as usize,
        cursor: inputs::cursor_arg(args)?,
    })
}

/// The C1 query. `outcome` is the scheduler's `kind` (O9), and `limit` is the
/// caller's plus one, which tells the tool whether more rows exist (C10). The
/// pairs go through the client's encoder, never `format!`.
fn query_pairs(parsed: &ListArgs) -> Vec<(&'static str, String)> {
    let mut query = vec![("since", parsed.since.clone())];
    if let Some(until) = &parsed.until {
        query.push(("until", until.clone()));
    }
    if let Some(repo) = &parsed.repo {
        query.push(("repo", repo.clone()));
    }
    if let Some(workflow) = &parsed.workflow {
        query.push(("workflow", workflow.clone()));
    }
    if let Some(outcome) = &parsed.outcome {
        query.push(("kind", outcome.clone()));
    }
    if let Some(issue) = parsed.issue {
        query.push(("issue", issue.to_string()));
    }
    if let Some(pr) = parsed.pr {
        query.push(("pr", pr.to_string()));
    }
    if let Some(cursor) = &parsed.cursor {
        query.push(("cursor", cursor.clone()));
    }
    query.push(("limit", (parsed.limit + 1).to_string()));
    query
}

/// The tool's whole behaviour against any [`SchedulerApi`], so the tests drive
/// it with a stub serving the fixture files.
fn run<S: SchedulerApi>(api: &S, args: &Map<String, Value>) -> Result<String, ToolError> {
    let parsed = parse_args(args)?;
    let (status, body) =
        api.history(&query_pairs(&parsed)).map_err(|error| error.tool_error())?;
    if status != 200 {
        return Err(unexpected_status(scheduler::ROUTE_HISTORY, status, &body));
    }
    let rows = scheduler::parse_history_rows(&body).map_err(|error| error.tool_error())?;
    Ok(render_page(&rows, parsed.limit, args))
}

/// The C10 result: `coverage` first, then the rows (the +1 probe row dropped),
/// cut by the C8 cap. `truncated.next` is the same arguments with `cursor` set
/// to the last *shown* row's `finished_at,run_id`.
fn render_page(rows: &[HistoryRow], limit: usize, args: &Map<String, Value>) -> String {
    let more = rows.len() > limit;
    let rows = &rows[..rows.len().min(limit)];
    let next = |shown: usize| {
        let last = &rows[shown - 1];
        let mut next = args.clone();
        next.insert(
            "cursor".to_string(),
            json!(format!("{},{}", last.finished_at, last.run_id)),
        );
        Value::Object(next)
    };
    Capped::list("runs", rows, &[("coverage", json!(COVERAGE))], None, more, Some(&next), SEE)
}

#[cfg(test)]
mod tests {
    use std::cell::RefCell;

    use super::*;
    use crate::result::RESULT_CAP;
    use crate::upstream::UpstreamError;

    const LIST_FIXTURE: &str = include_str!("../../tests/fixtures/scheduler/history-list.json");

    /// The stub the tool is tested against: it records the query it was asked
    /// with and serves a canned body. No test reaches the network.
    struct Stub {
        query: RefCell<Vec<(String, String)>>,
        status: u16,
        body: String,
    }

    impl Stub {
        fn ok(body: &str) -> Self {
            Self { query: RefCell::new(Vec::new()), status: 200, body: body.to_string() }
        }
    }

    impl SchedulerApi for Stub {
        fn history(&self, query: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            *self.query.borrow_mut() =
                query.iter().map(|(k, v)| (k.to_string(), v.clone())).collect();
            Ok((self.status, self.body.clone()))
        }

        fn history_run(&self, _run_id: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("list_runs never calls /api/history/{{run_id}}")
        }

        fn queue(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("list_runs never calls /api/queue")
        }

        fn pools(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("list_runs never calls /api/pools")
        }

        fn box_health(&self, _: u32) -> Result<(u16, String), UpstreamError> {
            unreachable!("list_runs never calls /api/box-health")
        }

        fn health(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("list_runs never calls /health")
        }

        fn calibration(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("list_runs never calls /api/background/calibration")
        }

        fn scorecard(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("list_runs never calls /api/scorecard")
        }

        fn scorecard_workflows(
            &self,
            _: &[(&str, String)],
        ) -> Result<(u16, String), UpstreamError> {
            unreachable!("list_runs never calls /api/scorecard/workflows")
        }
        fn cancel(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("list_runs never POSTs")
        }

        fn drain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("list_runs never POSTs")
        }

        fn undrain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("list_runs never POSTs")
        }
    }

    fn args(value: Value) -> Map<String, Value> {
        value.as_object().expect("object").clone()
    }

    fn call_ok(stub: &Stub, arguments: Value) -> Value {
        let out = run(stub, &args(arguments)).expect("a result, not an error");
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        serde_json::from_str(&out).expect("valid JSON")
    }

    /// One synthetic row in the C1 shape, small and with a distinct cursor.
    fn row(n: usize) -> Value {
        json!({
            "run_id": format!("01J9Z8Y7X6W5V4T3S2R1Q0P{n:03}"),
            "repo": "owner/repo-a",
            "issue_number": n,
            "pr_number": null,
            "workflow": "backlog",
            "target_kind": "issue",
            "coder_pool": "coders-a",
            "dispatched_at": "2026-11-01T00:00:00+00:00",
            "finished_at": format!("2026-11-{:02}T00:00:00+00:00", (n % 28) + 1),
            "kind": "succeeded",
            "reason": "completed",
            "category": null,
            "requeue_attempt": 0,
            "pr_lookup": "none",
            "merged": null,
            "precheck_verdict": null,
            "had_pack": null,
            "had_orientation": null,
            "local_tokens": null,
            "hosted_tokens": null,
            "local_cost_usd_micros": null,
            "hosted_cost_usd_micros": null,
        })
    }

    #[test]
    fn every_filter_reaches_the_query_string() {
        let stub = Stub::ok("[]");
        let arguments = args(json!({
            "since": "2026-11-01",
            "until": "2026-11-28T00:00:00Z",
            "repo": "owner/repo-a",
            "workflow": "ralph-v2",
            "outcome": "failed",
            "issue": 42,
            "pr": 77,
            "limit": 5,
            "cursor": "2026-11-20T10:00:00Z,0123456789ABCDEFGHJKMNPQTV",
        }));
        let out = run(&stub, &arguments).expect("empty page is a result");
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert_eq!(value["coverage"], json!(COVERAGE));
        assert_eq!(value["runs"], json!([]));
        assert!(value.get("truncated").is_none());
        let query: Vec<(String, String)> = stub.query.borrow().clone();
        let expected: Vec<(&str, &str)> = vec![
            ("since", "2026-11-01"),
            ("until", "2026-11-28T00:00:00Z"),
            ("repo", "owner/repo-a"),
            ("workflow", "ralph-v2"),
            ("kind", "failed"), // outcome maps to the scheduler's kind (O9)
            ("issue", "42"),
            ("pr", "77"),
            ("cursor", "2026-11-20T10:00:00Z,0123456789ABCDEFGHJKMNPQTV"),
            ("limit", "6"), // limit + 1
        ];
        assert_eq!(query, expected.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect::<Vec<_>>());
    }

    #[test]
    fn outcome_round_trips_through_kind() {
        let stub = Stub::ok(LIST_FIXTURE);
        let value = call_ok(&stub, json!({"since": "2026-11-01", "outcome": "succeeded"}));
        assert!(
            stub.query.borrow().contains(&("kind".to_string(), "succeeded".to_string())),
            "outcome went out as kind"
        );
        let runs = value["runs"].as_array().expect("runs");
        assert_eq!(runs.len(), 3);
        assert_eq!(runs[0]["outcome"], json!("succeeded"), "kind came back as outcome");
        assert!(runs[0].get("kind").is_none(), "the scheduler's name is not repeated");
        assert_eq!(runs[2]["outcome"], json!("failed"));
    }

    #[test]
    fn the_fixture_rows_keep_their_shape() {
        let stub = Stub::ok(LIST_FIXTURE);
        let value = call_ok(&stub, json!({"since": "2026-11-01"}));
        let runs = value["runs"].as_array().expect("runs");
        assert_eq!(value["coverage"], json!(COVERAGE));
        assert!(value.get("truncated").is_none(), "three rows fit whole");
        // C10's row is exactly these 22 fields — no more (`pr_url` is dropped,
        // `kind` is renamed), no fewer.
        let mut keys: Vec<&str> = runs[0]
            .as_object()
            .expect("a row object")
            .keys()
            .map(String::as_str)
            .collect();
        keys.sort_unstable();
        let mut expected = vec![
            "run_id",
            "repo",
            "issue_number",
            "pr_number",
            "workflow",
            "target_kind",
            "coder_pool",
            "dispatched_at",
            "finished_at",
            "outcome",
            "reason",
            "category",
            "requeue_attempt",
            "pr_lookup",
            "merged",
            "precheck_verdict",
            "had_pack",
            "had_orientation",
            "local_tokens",
            "hosted_tokens",
            "local_cost_usd_micros",
            "hosted_cost_usd_micros",
        ];
        expected.sort_unstable();
        assert_eq!(keys, expected, "the C10 row fields");
        let first = &runs[0];
        assert_eq!(first["run_id"], json!("01J9Z8Y7X6W5V4T3S2R1Q0P9N0"));
        assert_eq!(first["workflow"], json!("backlog"));
        assert_eq!(first["target_kind"], json!("issue"));
        assert_eq!(first["precheck_verdict"], json!("ready"));
        assert_eq!(first["had_pack"], json!(true));
        assert!(first.get("pr_url").is_none(), "pr_url is dropped (C10)");
        assert_eq!(runs[1]["had_pack"], json!(null), "null stays null");
        assert_eq!(runs[2]["merged"], json!(null), "a merged: null row stays null");
    }

    #[test]
    fn the_byte_cap_cut_names_the_last_shown_row_in_next() {
        // 40 rows are ~400 bytes each: the cap cuts long before the row cap.
        let rows: Vec<Value> = (0..40).map(row).collect();
        let stub = Stub::ok(&serde_json::to_string(&rows).expect("rows json"));
        let out = run(&stub, &args(json!({"since": "2026-11-01", "limit": 50})))
            .expect("a cut page is a result");
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        let shown = value["truncated"]["shown"].as_u64().expect("shown") as usize;
        assert!(shown > 0 && shown < 40, "cut by the byte cap: {shown}");
        assert_eq!(value["runs"].as_array().expect("runs").len(), shown, "whole rows only");
        assert_eq!(value["truncated"]["total"], json!(null));
        let last = &rows[shown - 1];
        let expected_cursor =
            format!("{},{}", last["finished_at"].as_str().expect("ts"), last["run_id"].as_str().expect("id"));
        assert_eq!(
            value["truncated"]["next"]["cursor"],
            json!(expected_cursor),
            "the cursor names the last shown row"
        );
        assert_eq!(value["truncated"]["next"]["since"], json!("2026-11-01"), "same arguments");
        assert_eq!(value["truncated"]["next"]["limit"], json!(50));
    }

    #[test]
    fn the_row_cap_cut_is_truncated_with_a_cursor_too() {
        // The stub answers limit+1 rows: more exist, so the result says so
        // even though the page itself fits.
        let rows: Vec<Value> = (0..4).map(row).collect();
        let stub = Stub::ok(&serde_json::to_string(&rows).expect("rows json"));
        let value = call_ok(&stub, json!({"since": "2026-11-01", "limit": 3}));
        assert_eq!(value["runs"].as_array().expect("runs").len(), 3);
        let last = &rows[2];
        assert_eq!(
            value["truncated"]["next"]["cursor"],
            json!(format!(
                "{},{}",
                last["finished_at"].as_str().expect("ts"),
                last["run_id"].as_str().expect("id")
            ))
        );
    }

    #[test]
    fn a_short_page_has_no_truncated_block() {
        let rows: Vec<Value> = (0..3).map(row).collect();
        let stub = Stub::ok(&serde_json::to_string(&rows).expect("rows json"));
        let value = call_ok(&stub, json!({"since": "2026-11-01", "limit": 3}));
        assert!(value.get("truncated").is_none(), "limit+1 rows did not come back");
        assert_eq!(value["runs"].as_array().expect("runs").len(), 3);
    }

    #[test]
    fn limit_51_is_bad_argument() {
        let stub = Stub::ok("[]");
        let error = run(&stub, &args(json!({"since": "2026-11-01", "limit": 51})))
            .expect_err("51 is over the range");
        assert_eq!(error.code.as_str(), "bad_argument");
        assert!(error.message.contains("limit"), "{}", error.message);
        assert!(stub.query.borrow().is_empty(), "a bad argument reaches no upstream");
    }

    #[test]
    fn a_row_missing_run_id_is_upstream_unavailable_naming_it() {
        let stub = Stub::ok(r#"[{"repo": "owner/repo-a", "kind": "succeeded"}]"#);
        let error = run(&stub, &args(json!({"since": "2026-11-01"})))
            .expect_err("run_id is required");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("run_id"), "{}", error.message);
        assert!(error.message.contains("GET /api/history"), "{}", error.message);
    }

    #[test]
    fn the_live_recording_renders_with_null_c1_fields() {
        let stub =
            Stub::ok(include_str!("../../tests/fixtures/scheduler/history-live.json"));
        let value = call_ok(&stub, json!({"since": "2026-11-01"}));
        let runs = value["runs"].as_array().expect("runs");
        assert_eq!(runs.len(), 3);
        assert_eq!(runs[0]["run_id"], json!("01M8J8GWRNAQS86RNK6YD35KEH"));
        assert_eq!(runs[0]["outcome"], json!("succeeded"));
        assert_eq!(runs[0]["workflow"], json!(null), "the old shape has no workflow");
        assert_eq!(runs[0]["had_pack"], json!(null));
    }

    #[test]
    fn a_non_200_is_upstream_unavailable_with_the_detail() {
        let stub = Stub {
            query: RefCell::new(Vec::new()),
            status: 400,
            body: r#"{"detail":"kind must be one of succeeded, failed, dead, lost"}"#.to_string(),
        };
        let error = run(&stub, &args(json!({"since": "2026-11-01"}))).expect_err("400");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("400"), "{}", error.message);
        assert!(error.message.contains("kind must be one of"), "{}", error.message);
    }
}
