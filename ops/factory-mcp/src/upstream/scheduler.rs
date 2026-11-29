//! The scheduler client (task 05): typed structs for the C1 `/api/history`
//! row and the C2 `/api/history/{run_id}` body, and the two GETs.
//!
//! Every field a tool reads is a required key — a missing one is
//! `upstream_unavailable` naming the route and the field (C9) — while a `null`
//! value stays `null` (C8). The five C1 fields the route gained in task 01 are
//! the one exception: the deployed scheduler predates them (task 12 deploys),
//! so they default to `None` and the result carries `null`. Every other field
//! of the upstream row (`pr_url`, the summary's measurement columns) is
//! ignored: no tool reads it.

use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::{Upstream, UpstreamError, encode_segment, shape_error};

pub const ROUTE_HISTORY: &str = "GET /api/history";
pub const ROUTE_HISTORY_RUN: &str = "GET /api/history/{run_id}";

/// Deserialize a required-but-nullable field. The `deserialize_with` (with no
/// `default`) is what makes a *missing* key the serde "missing field" error
/// while a `null` value still parses to `None` — serde would otherwise default
/// a missing `Option` silently.
fn nullable<'de, D, T>(deserializer: D) -> Result<Option<T>, D::Error>
where
    D: serde::Deserializer<'de>,
    T: Deserialize<'de>,
{
    Option::deserialize(deserializer)
}

/// One `/api/history` row (C1, F1). Serialized back in this field order, which
/// is C10's `list_runs` row order; `kind` is renamed to `outcome` (O9) and
/// `pr_url` is deliberately not read, because it follows from repo and PR.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct HistoryRow {
    pub run_id: String,
    pub repo: String,
    #[serde(deserialize_with = "nullable")]
    pub issue_number: Option<i64>,
    #[serde(deserialize_with = "nullable")]
    pub pr_number: Option<i64>,
    #[serde(default)]
    pub workflow: Option<String>,
    #[serde(default)]
    pub target_kind: Option<String>,
    #[serde(deserialize_with = "nullable")]
    pub coder_pool: Option<String>,
    pub dispatched_at: String,
    pub finished_at: String,
    /// The scheduler's `kind` (F2); the tools' word for it is `outcome` (O9),
    /// which is also the name the result serializes.
    #[serde(rename(deserialize = "kind", serialize = "outcome"))]
    pub outcome: String,
    #[serde(deserialize_with = "nullable")]
    pub reason: Option<String>,
    #[serde(deserialize_with = "nullable")]
    pub category: Option<String>,
    #[serde(deserialize_with = "nullable")]
    pub requeue_attempt: Option<i64>,
    #[serde(deserialize_with = "nullable")]
    pub pr_lookup: Option<String>,
    #[serde(deserialize_with = "nullable")]
    pub merged: Option<bool>,
    #[serde(default)]
    pub precheck_verdict: Option<String>,
    #[serde(default)]
    pub had_pack: Option<bool>,
    #[serde(default)]
    pub had_orientation: Option<bool>,
    #[serde(deserialize_with = "nullable")]
    pub local_tokens: Option<i64>,
    #[serde(deserialize_with = "nullable")]
    pub hosted_tokens: Option<i64>,
    #[serde(deserialize_with = "nullable")]
    pub local_cost_usd_micros: Option<i64>,
    #[serde(deserialize_with = "nullable")]
    pub hosted_cost_usd_micros: Option<i64>,
}

/// The `run_summary` fields `get_run` carries (C10 step 1). The other
/// `run_summary` columns (F4) are the scheduler's own measurements; no tool
/// reads them, so they are ignored. JSON TEXT columns arrive already parsed
/// (C2), so they are held as `Value`.
#[derive(Clone, Debug, Deserialize)]
pub struct Summary {
    pub status: String,
    #[serde(deserialize_with = "nullable")]
    pub error: Option<String>,
    #[serde(deserialize_with = "nullable")]
    pub terminal_node: Option<String>,
    #[serde(deserialize_with = "nullable")]
    pub refute: Option<Value>,
    #[serde(deserialize_with = "nullable")]
    pub task_validations: Option<Value>,
    #[serde(deserialize_with = "nullable")]
    pub dispositions: Option<Value>,
    #[serde(deserialize_with = "nullable")]
    pub final_routes: Option<Value>,
    #[serde(deserialize_with = "nullable")]
    pub post_iterations: Option<i64>,
    /// A 0/1 INTEGER column, passed through as the int the route publishes.
    #[serde(deserialize_with = "nullable")]
    pub loop_exhausted: Option<i64>,
    #[serde(deserialize_with = "nullable")]
    pub task_sources: Option<Value>,
    #[serde(deserialize_with = "nullable")]
    pub pre_review_arm: Option<String>,
    #[serde(deserialize_with = "nullable")]
    pub pre_review_verdict: Option<String>,
    #[serde(deserialize_with = "nullable")]
    pub first_round: Option<Value>,
    #[serde(deserialize_with = "nullable")]
    pub task_plans: Option<Value>,
}

/// The C2 body: one run's history row, its summary (`null` until the
/// summarizer has run) and its Task reviews. The reviews are passed through
/// whole — no tool reads a field of one — so they stay `Value`.
#[derive(Clone, Debug, Deserialize)]
pub struct RunDetail {
    pub history: HistoryRow,
    #[serde(deserialize_with = "nullable")]
    pub summary: Option<Summary>,
    pub task_reviews: Vec<Value>,
}

/// The rows of one `/api/history` answer, or the C9 shape error.
pub fn parse_history_rows(body: &str) -> Result<Vec<HistoryRow>, UpstreamError> {
    serde_json::from_str(body).map_err(|error| shape_error(ROUTE_HISTORY, &error))
}

/// One `/api/history/{run_id}` body, or the C9 shape error.
pub fn parse_run_detail(body: &str) -> Result<RunDetail, UpstreamError> {
    serde_json::from_str(body).map_err(|error| shape_error(ROUTE_HISTORY_RUN, &error))
}

/// The two scheduler routes these tools read, as a trait so a test's stub can
/// serve the fixture files — no test reaches the network.
pub trait SchedulerApi {
    /// GET `/api/history` with the C1 filters as (name, value) pairs.
    fn history(&self, query: &[(&str, String)]) -> Result<(u16, String), UpstreamError>;
    /// GET `/api/history/{run_id}`.
    fn history_run(&self, run_id: &str) -> Result<(u16, String), UpstreamError>;
}

/// The real client. The scheduler's routes have no auth (F7, decision 16).
pub struct Scheduler {
    upstream: Upstream,
    base: String,
}

impl Scheduler {
    pub fn new(base: &str) -> Self {
        Self { upstream: Upstream::new(), base: base.trim_end_matches('/').to_string() }
    }
}

impl SchedulerApi for Scheduler {
    fn history(&self, query: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
        self.upstream.get_query(ROUTE_HISTORY, &format!("{}/api/history", self.base), query, None)
    }

    fn history_run(&self, run_id: &str) -> Result<(u16, String), UpstreamError> {
        let url = format!("{}/api/history/{}", self.base, encode_segment(run_id));
        self.upstream.get(ROUTE_HISTORY_RUN, &url, None)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The live recording (task 05 step 2): the deployed scheduler predates
    /// task 01, so its rows lack the five C1 fields. The old fields must
    /// still parse; the new ones come back `None` and the tools publish them
    /// as `null` (C8).
    #[test]
    fn the_live_recording_parses_with_the_c1_fields_absent() {
        let body = include_str!("../../tests/fixtures/scheduler/history-live.json");
        let rows = parse_history_rows(body).expect("the recorded shape parses");
        assert_eq!(rows.len(), 3);
        for row in &rows {
            assert!(!row.run_id.is_empty());
            assert!(!row.outcome.is_empty(), "kind was read");
            assert!(row.workflow.is_none(), "C1 field absent in the old shape");
            assert!(row.target_kind.is_none());
            assert!(row.precheck_verdict.is_none());
            assert!(row.had_pack.is_none());
            assert!(row.had_orientation.is_none());
        }
    }

    /// Task 01's fixture (the shape task 12 deploys): the five C1 fields
    /// parse, including their true/false/null distinction.
    #[test]
    fn the_c1_fixture_parses_with_the_new_fields() {
        let body = include_str!("../../tests/fixtures/scheduler/history-list.json");
        let rows = parse_history_rows(body).expect("the C1 shape parses");
        assert_eq!(rows.len(), 3);
        assert_eq!(rows[0].workflow.as_deref(), Some("backlog"));
        assert_eq!(rows[0].target_kind.as_deref(), Some("issue"));
        assert_eq!(rows[0].precheck_verdict.as_deref(), Some("ready"));
        assert_eq!(rows[0].had_pack, Some(true));
        assert_eq!(rows[1].had_pack, None, "null stays None");
        assert_eq!(rows[2].merged, None, "a null merged stays None");
    }

    #[test]
    fn a_row_missing_a_required_field_names_it() {
        let body = r#"[{"repo": "owner/repo-a", "kind": "succeeded"}]"#;
        let error = parse_history_rows(body).expect_err("run_id is required");
        assert!(
            matches!(error.kind, super::super::UpstreamErrorKind::MissingField(ref f) if f == "run_id"),
            "{error:?}"
        );
        let message = error.tool_error().message;
        assert!(message.contains("GET /api/history"), "{message}");
        assert!(message.contains("run_id"), "{message}");
    }

    #[test]
    fn a_missing_c2_member_names_it() {
        let mut detail: Value = serde_json::from_str(include_str!(
            "../../tests/fixtures/scheduler/history-run-unsummarized.json"
        ))
        .expect("fixture");
        detail.as_object_mut().expect("object").remove("task_reviews");
        let error =
            parse_run_detail(&detail.to_string()).expect_err("task_reviews is required");
        let message = error.tool_error().message;
        assert!(message.contains("GET /api/history/{run_id}"), "{message}");
        assert!(message.contains("task_reviews"), "{message}");
    }
}
