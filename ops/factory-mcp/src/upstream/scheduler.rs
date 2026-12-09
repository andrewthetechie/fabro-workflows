//! The scheduler client (tasks 05, 07 and 09): typed structs for the C1
//! `/api/history` row, the C2 `/api/history/{run_id}` body, the `/api/queue`
//! item, the `/api/pools` row, the `/health` document and the calibration
//! summary, the GETs that read them, and the three pool POSTs (F7) the two
//! write tools call.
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

use super::{Upstream, UpstreamError, encode_segment, nullable, parse_json, shape_error,
            unexpected_status};
use crate::result::ToolError;

pub const ROUTE_HISTORY: &str = "GET /api/history";
pub const ROUTE_HISTORY_RUN: &str = "GET /api/history/{run_id}";
pub const ROUTE_QUEUE: &str = "GET /api/queue";
pub const ROUTE_POOLS: &str = "GET /api/pools";
pub const ROUTE_BOX_HEALTH: &str = "GET /api/box-health";
pub const ROUTE_HEALTH: &str = "GET /health";
pub const ROUTE_CALIBRATION: &str = "GET /api/background/calibration";
pub const ROUTE_SCORECARD: &str = "GET /api/scorecard";
pub const ROUTE_SCORECARD_WORKFLOWS: &str = "GET /api/scorecard/workflows";
pub const ROUTE_POOL_CANCEL: &str = "POST /api/pools/{pool}/cancel";
pub const ROUTE_POOL_DRAIN: &str = "POST /api/pools/{pool}/drain";
pub const ROUTE_POOL_UNDRAIN: &str = "POST /api/pools/{pool}/undrain";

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
    /// The escalation's record (refuter-escalation C9): NULL on a run summarized
    /// before it existed, `[]` on a run that had none. `default`, unlike the rest:
    /// a scheduler not yet redeployed publishes no such column, and one missing
    /// key must not fail every `get_run` over a field the tool shows as null.
    #[serde(default)]
    pub refute_escalation: Option<Value>,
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
    /// The last `PATH_TAIL` edges of the run as `"from>to"` strings (F4) —
    /// `get_run_routing`'s fallback when fabro no longer has the run (C10).
    /// Not rendered by `get_run`, so it is parsed loose: C2 publishes a JSON
    /// column that fails to parse as `{"unparsed": …}`, and a typed `Vec`
    /// here would fail every `get_run` of that run over a field it never
    /// shows. The fallback checks the shape where it reads it.
    #[serde(deserialize_with = "nullable")]
    pub path: Option<Value>,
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

/// One `/api/queue` item (F3, C3). `rank_tier` is `None` when the key is
/// absent or `null`: the deployed scheduler predates task 01 (task 12
/// deploys), and `get_queue` turns that into its own `upstream_unavailable`
/// naming the tier, so it is the one field not enforced by serde here.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct QueueItem {
    pub repo: String,
    pub number: i64,
    pub title: String,
    pub labels: Vec<String>,
    #[serde(default)]
    pub rank_tier: Option<String>,
    #[serde(deserialize_with = "nullable")]
    pub waited_seconds: Option<f64>,
    #[serde(deserialize_with = "nullable")]
    pub override_rank: Option<i64>,
    pub repo_priority: i64,
}

/// The items of one `/api/queue` answer, or the C9 shape error.
pub fn parse_queue_items(body: &str) -> Result<Vec<QueueItem>, UpstreamError> {
    serde_json::from_str(body).map_err(|error| shape_error(ROUTE_QUEUE, &error))
}

/// One pool's lease, as `/api/pools` publishes it (F6). Passed through whole:
/// it is small and every field is one an operator acts on.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Lease {
    pub repo: String,
    pub issue_number: i64,
    pub run_id: String,
    pub dispatched_at: String,
    pub target_kind: String,
}

/// One `/api/pools` row (F6). `box_host` is required but nullable: a pool
/// whose `box_health` config names no URL groups under `"host": null` (C10).
#[derive(Clone, Debug, Deserialize)]
pub struct PoolRow {
    pub coder_pool: String,
    pub drained: bool,
    #[serde(deserialize_with = "nullable")]
    pub lease: Option<Lease>,
    #[serde(deserialize_with = "nullable")]
    pub box_host: Option<String>,
}

/// The rows of one `/api/pools` answer, or the C9 shape error.
pub fn parse_pool_rows(body: &str) -> Result<Vec<PoolRow>, UpstreamError> {
    serde_json::from_str(body).map_err(|error| shape_error(ROUTE_POOLS, &error))
}

/// The `/health` document (F5), the fields `get_scheduler` and the C6 pool
/// rule read. `peak_hours`, `background.jobs` and `disk` pass through whole;
/// `disk` is required but nullable — the route publishes `null` when no disk
/// gate is configured, and the result keeps that `null` (C8).
#[derive(Clone, Debug, Deserialize)]
pub struct Health {
    pub status: String,
    pub repos: Vec<HealthRepo>,
    pub coder_pools: Vec<String>,
    pub github: HealthConfigured,
    pub fabro: HealthConfigured,
    pub starvation_ceiling_seconds: i64,
    pub peak_hours: Value,
    pub background: HealthBackground,
    #[serde(deserialize_with = "nullable")]
    pub disk: Option<Value>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct HealthRepo {
    pub name: String,
    pub priority: i64,
    pub enabled: bool,
}

#[derive(Clone, Debug, Deserialize)]
pub struct HealthConfigured {
    pub configured: bool,
}

#[derive(Clone, Debug, Deserialize)]
pub struct HealthBackground {
    pub switch: String,
    pub jobs: Value,
}

/// One `/health` body, or the C9 shape error.
pub fn parse_health(body: &str) -> Result<Health, UpstreamError> {
    serde_json::from_str(body).map_err(|error| shape_error(ROUTE_HEALTH, &error))
}

/// C6's pool rule (task 07 step 6; task 09's `set_pool_drain` uses it): the
/// pool names the scheduler publishes in `/health`'s `coder_pools`, read per
/// call so a pool the scheduler does not know never reaches a POST.
pub fn coder_pools<S: SchedulerApi>(api: &S) -> Result<Vec<String>, ToolError> {
    let (status, body) = api.health().map_err(|error| error.tool_error())?;
    if status != 200 {
        return Err(unexpected_status(ROUTE_HEALTH, status, &body));
    }
    Ok(parse_health(&body).map_err(|error| error.tool_error())?.coder_pools)
}

/// The calibration summary `get_scheduler` reads (C10): the confusion matrix,
/// the job counts and `ready_unproductive`, passed through whole. The rows and
/// the per-verdict statistics are `get_precheck`'s (task 08), not this tool's.
#[derive(Clone, Debug, Deserialize)]
pub struct Calibration {
    pub matrix: Value,
    pub counts: Value,
    pub ready_unproductive: i64,
}

/// One `/api/background/calibration` body, or the C9 shape error.
pub fn parse_calibration(body: &str) -> Result<Calibration, UpstreamError> {
    serde_json::from_str(body).map_err(|error| shape_error(ROUTE_CALIBRATION, &error))
}

/// A `/api/scorecard` or `/api/scorecard/workflows` body as a loose `Value`:
/// the scorecard's shape is the scheduler's own (`scorecard.to_json`), and the
/// tools keep named keys of it rather than modelling it. A non-JSON body is
/// the C9 shape error. The box-health body is read the same way.
pub fn parse_scorecard(route: &str, body: &str) -> Result<Value, UpstreamError> {
    parse_json(route, body)
}

/// The 200 body of `POST /api/pools/{pool}/cancel` (F7). `cancel_run`
/// compares the id with the one it asked for (C10 step 4).
#[derive(Clone, Debug, Deserialize)]
pub struct CancelAnswer {
    pub cancelled_run_id: String,
}

/// One cancel 200 body, or the C9 shape error.
pub fn parse_cancel_answer(body: &str) -> Result<CancelAnswer, UpstreamError> {
    serde_json::from_str(body).map_err(|error| shape_error(ROUTE_POOL_CANCEL, &error))
}

/// The 200 body of the drain and undrain routes (F7). `set_pool_drain`
/// publishes this value, never the one the request asked for (C10).
#[derive(Clone, Debug, Deserialize)]
pub struct DrainAnswer {
    pub drained: bool,
}

/// One drain or undrain 200 body, or the C9 shape error naming `route`.
pub fn parse_drain_answer(route: &str, body: &str) -> Result<DrainAnswer, UpstreamError> {
    serde_json::from_str(body).map_err(|error| shape_error(route, &error))
}

/// The scheduler routes these tools use — the reads, and the three pool
/// POSTs of F7 that `cancel_run` and `set_pool_drain` are the only callers
/// of — as a trait so a test's stub can serve the fixture files and count
/// what it was asked: no test reaches the network.
pub trait SchedulerApi {
    /// GET `/api/history` with the C1 filters as (name, value) pairs.
    fn history(&self, query: &[(&str, String)]) -> Result<(u16, String), UpstreamError>;
    /// GET `/api/history/{run_id}`.
    fn history_run(&self, run_id: &str) -> Result<(u16, String), UpstreamError>;
    /// GET `/api/queue`.
    fn queue(&self) -> Result<(u16, String), UpstreamError>;
    /// GET `/api/pools`.
    fn pools(&self) -> Result<(u16, String), UpstreamError>;
    /// GET `/api/box-health?hours=`.
    fn box_health(&self, hours: u32) -> Result<(u16, String), UpstreamError>;
    /// GET `/health`.
    fn health(&self) -> Result<(u16, String), UpstreamError>;
    /// GET `/api/background/calibration`.
    fn calibration(&self) -> Result<(u16, String), UpstreamError>;
    /// GET `/api/scorecard` with the window filters as (name, value) pairs.
    fn scorecard(&self, query: &[(&str, String)]) -> Result<(u16, String), UpstreamError>;
    /// GET `/api/scorecard/workflows` with the window filters.
    fn scorecard_workflows(&self, query: &[(&str, String)]) -> Result<(u16, String), UpstreamError>;
    /// POST `/api/pools/{pool}/cancel` (F7): ask the scheduler to cancel the
    /// run holding the pool's lease. Never fabro's own cancel (C10).
    fn cancel(&self, pool: &str) -> Result<(u16, String), UpstreamError>;
    /// POST `/api/pools/{pool}/drain` (F7).
    fn drain(&self, pool: &str) -> Result<(u16, String), UpstreamError>;
    /// POST `/api/pools/{pool}/undrain` (F7).
    fn undrain(&self, pool: &str) -> Result<(u16, String), UpstreamError>;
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

    fn queue(&self) -> Result<(u16, String), UpstreamError> {
        self.upstream.get(ROUTE_QUEUE, &format!("{}/api/queue", self.base), None)
    }

    fn pools(&self) -> Result<(u16, String), UpstreamError> {
        self.upstream.get(ROUTE_POOLS, &format!("{}/api/pools", self.base), None)
    }

    fn box_health(&self, hours: u32) -> Result<(u16, String), UpstreamError> {
        self.upstream.get_query(
            ROUTE_BOX_HEALTH,
            &format!("{}/api/box-health", self.base),
            &[("hours", hours.to_string())],
            None,
        )
    }

    fn health(&self) -> Result<(u16, String), UpstreamError> {
        self.upstream.get(ROUTE_HEALTH, &format!("{}/health", self.base), None)
    }

    fn calibration(&self) -> Result<(u16, String), UpstreamError> {
        self.upstream.get(
            ROUTE_CALIBRATION,
            &format!("{}/api/background/calibration", self.base),
            None,
        )
    }

    fn scorecard(&self, query: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
        self.upstream.get_query(
            ROUTE_SCORECARD,
            &format!("{}/api/scorecard", self.base),
            query,
            None,
        )
    }

    fn scorecard_workflows(&self, query: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
        self.upstream.get_query(
            ROUTE_SCORECARD_WORKFLOWS,
            &format!("{}/api/scorecard/workflows", self.base),
            query,
            None,
        )
    }

    fn cancel(&self, pool: &str) -> Result<(u16, String), UpstreamError> {
        let url = format!("{}/api/pools/{}/cancel", self.base, encode_segment(pool));
        self.upstream.post_empty(ROUTE_POOL_CANCEL, &url, None)
    }

    fn drain(&self, pool: &str) -> Result<(u16, String), UpstreamError> {
        let url = format!("{}/api/pools/{}/drain", self.base, encode_segment(pool));
        self.upstream.post_empty(ROUTE_POOL_DRAIN, &url, None)
    }

    fn undrain(&self, pool: &str) -> Result<(u16, String), UpstreamError> {
        let url = format!("{}/api/pools/{}/undrain", self.base, encode_segment(pool));
        self.upstream.post_empty(ROUTE_POOL_UNDRAIN, &url, None)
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

    /// The live `/api/queue` recording (task 07 step 1): the deployed
    /// scheduler predates task 01, so no item carries `rank_tier` — the parse
    /// keeps it `None` and `get_queue` turns that into its own error. The
    /// other fields of the item are the recorded shape.
    #[test]
    fn the_queue_live_recording_parses_without_rank_tier() {
        let items = parse_queue_items(include_str!("../../tests/fixtures/scheduler/queue-live.json"))
            .expect("the recorded shape parses");
        assert_eq!(items.len(), 3);
        for item in &items {
            assert_eq!(item.rank_tier, None, "the old shape has no rank_tier");
            assert!(!item.repo.is_empty());
            assert!(item.number > 0);
            assert!(!item.title.is_empty());
            assert!(!item.labels.is_empty());
            assert!(item.waited_seconds.is_some());
            assert_eq!(item.override_rank, None, "null stays None");
        }
        assert_eq!(items[0].repo, "owner/repo-f");
        assert_eq!(items[0].repo_priority, 20);
    }

    #[test]
    fn the_pools_fixture_parses_leases_and_drains() {
        let rows = parse_pool_rows(include_str!("../../tests/fixtures/scheduler/pools.json"))
            .expect("the recorded shape parses");
        assert_eq!(rows.len(), 3);
        let lease = rows[0].lease.as_ref().expect("a lease");
        assert_eq!(lease.repo, "owner/repo-c");
        assert_eq!(lease.target_kind, "issue");
        assert!(!rows[0].drained);
        assert!(rows[1].drained, "one drained pool");
        assert!(rows[1].lease.is_none(), "null lease stays None");
        assert_eq!(rows[0].box_host.as_deref(), Some("10.10.0.29"));
    }

    #[test]
    fn the_health_fixture_parses() {
        let health = parse_health(include_str!("../../tests/fixtures/scheduler/health.json"))
            .expect("the recorded shape parses");
        assert_eq!(health.status, "ok");
        assert_eq!(health.coder_pools, ["coders-a", "coders-b", "coders-c", "coders-d"]);
        assert_eq!(health.repos.len(), 3);
        assert!(health.repos[0].enabled);
        assert!(health.github.configured && health.fabro.configured);
        assert_eq!(health.starvation_ceiling_seconds, 14400);
        assert_eq!(health.background.switch, "on");
        assert!(health.disk.is_some(), "the recording has a disk gate");
        assert!(health.peak_hours.is_object());
    }

    #[test]
    fn a_health_without_coder_pools_names_it() {
        let mut health: Value = serde_json::from_str(include_str!(
            "../../tests/fixtures/scheduler/health.json"
        ))
        .expect("fixture");
        health.as_object_mut().expect("object").remove("coder_pools");
        let error = parse_health(&health.to_string()).expect_err("coder_pools is required");
        let message = error.tool_error().message;
        assert!(message.contains("GET /health"), "{message}");
        assert!(message.contains("coder_pools"), "{message}");
    }

    #[test]
    fn the_calibration_fixture_parses() {
        let calibration =
            parse_calibration(include_str!("../../tests/fixtures/scheduler/calibration.json"))
                .expect("the recorded shape parses");
        assert!(calibration.matrix.is_object());
        assert!(calibration.counts.is_object());
        assert_eq!(calibration.ready_unproductive, 58);
    }

    /// The C6 pool rule's source (task 07 step 6): `coder_pools` reads the
    /// names from `/health` per call, and a missing key is the C9 shape error.
    #[test]
    fn coder_pools_reads_the_health_document() {
        struct Stub;
        impl SchedulerApi for Stub {
            fn history(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
            fn history_run(&self, _: &str) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
            fn queue(&self) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
            fn pools(&self) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
            fn box_health(&self, _: u32) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
            fn health(&self) -> Result<(u16, String), UpstreamError> {
                Ok((200, include_str!("../../tests/fixtures/scheduler/health.json").to_string()))
            }
            fn calibration(&self) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
            fn scorecard(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
            fn scorecard_workflows(
                &self,
                _: &[(&str, String)],
            ) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
            fn cancel(&self, _: &str) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
            fn drain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
            fn undrain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
        }
        let pools = coder_pools(&Stub).expect("the fixture's pools");
        assert_eq!(pools, ["coders-a", "coders-b", "coders-c", "coders-d"]);
    }

    /// The three pool POSTs (F7) on the wire: each hits its own route with an
    /// empty body. The trait-level tests see method calls; this is the one
    /// test that watches the request line, so `drain` and `undrain` cannot
    /// silently swap.
    #[test]
    fn the_pool_posts_hit_their_own_routes() {
        use std::io::{BufRead, BufReader, Write};
        use std::net::TcpListener;

        fn one_post(call: impl Fn(&Scheduler) -> Result<(u16, String), UpstreamError>) -> String {
            let listener = TcpListener::bind("127.0.0.1:0").expect("bind");
            let port = listener.local_addr().expect("addr").port();
            let server = std::thread::spawn(move || {
                let (mut conn, _) = listener.accept().expect("accept");
                let mut reader = BufReader::new(conn.try_clone().expect("clone"));
                let mut request_line = String::new();
                reader.read_line(&mut request_line).expect("request line");
                let mut content_length = 0usize;
                loop {
                    let mut line = String::new();
                    reader.read_line(&mut line).expect("header");
                    if let Some(value) = line.to_ascii_lowercase().strip_prefix("content-length:") {
                        content_length = value.trim().parse().expect("content-length");
                    }
                    if line.trim().is_empty() {
                        break;
                    }
                }
                let mut body = vec![0u8; content_length];
                std::io::Read::read_exact(&mut reader, &mut body).expect("body");
                assert!(body.is_empty(), "the pool POSTs carry no body (F7)");
                let body = "{}";
                conn.write_all(
                    format!(
                        "HTTP/1.1 200 OK\r\nContent-Length: {}\r\n\
                         Content-Type: application/json\r\n\r\n{body}",
                        body.len()
                    )
                    .as_bytes(),
                )
                .expect("write");
                request_line
            });
            let api = Scheduler::new(&format!("http://127.0.0.1:{port}"));
            let (status, _) = call(&api).expect("the stub answers");
            assert_eq!(status, 200);
            server.join().expect("the stub read one request")
        }

        assert!(
            one_post(|api| api.cancel("coders-a"))
                .starts_with("POST /api/pools/coders-a/cancel HTTP/1.1"),
        );
        assert!(
            one_post(|api| api.drain("coders-a"))
                .starts_with("POST /api/pools/coders-a/drain HTTP/1.1"),
        );
        assert!(
            one_post(|api| api.undrain("coders-a"))
                .starts_with("POST /api/pools/coders-a/undrain HTTP/1.1"),
        );
    }

    /// The 200 bodies of the three POSTs (written from the route code, task
    /// 09 step 1) parse; a missing field is the C9 shape error naming it.
    #[test]
    fn the_post_answers_parse() {
        let cancel = parse_cancel_answer(include_str!(
            "../../tests/fixtures/scheduler/pool-cancel-ok.json"
        ))
        .expect("the cancel 200 body parses");
        assert_eq!(cancel.cancelled_run_id, "01M8H10ZN04TRCBRC9T767881D");
        let drain = parse_drain_answer(
            ROUTE_POOL_DRAIN,
            include_str!("../../tests/fixtures/scheduler/pool-drain-ok.json"),
        )
        .expect("the drain 200 body parses");
        assert!(drain.drained);
        let undrain = parse_drain_answer(
            ROUTE_POOL_UNDRAIN,
            include_str!("../../tests/fixtures/scheduler/pool-undrain-ok.json"),
        )
        .expect("the undrain 200 body parses");
        assert!(!undrain.drained);

        let error = parse_cancel_answer("{}").expect_err("cancelled_run_id is required");
        let message = error.tool_error().message;
        assert!(message.contains("POST /api/pools/{pool}/cancel"), "{message}");
        assert!(message.contains("cancelled_run_id"), "{message}");
        let error = parse_drain_answer(ROUTE_POOL_DRAIN, "{}").expect_err("drained is required");
        let message = error.tool_error().message;
        assert!(message.contains("POST /api/pools/{pool}/drain"), "{message}");
        assert!(message.contains("drained"), "{message}");
    }
}
