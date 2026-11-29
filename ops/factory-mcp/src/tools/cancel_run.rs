//! `cancel_run` (C10): cancel the leased run on a pool, through the
//! scheduler's pool-cancel route — never fabro's own cancel (step 3). The
//! pool is resolved from the lease, so "no lease" is `not_found` before any
//! POST (M7), both 409s are `conflict` quoting the scheduler's `detail`
//! (O11), and the read-only switch stops the call before any upstream
//! request (C10 step 1).

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::{Capped, ToolError};
use crate::tools::read_only;
use crate::upstream::scheduler::{self, Scheduler, SchedulerApi};
use crate::upstream::{detail_of, unexpected_status};

pub const NAME: &str = "cancel_run";

/// The C8 `see` for a result the cap cut: the skill's recipe for reading the
/// pools directly. The result is three short fields with no drop order, so
/// this is unreachable in practice.
const SEE: &str = "the raw pools recipe";

/// C10 step 6: what the operator should expect after a successful cancel.
const EXPECT: &str = "the release poll frees the pool; the run's Run history \
row will read outcome failed, reason cancelled";

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {
            "run_id": {"type": "string", "description": "The run's 26-character id. It must hold a Coder lease."}
        },
        "required": ["run_id"],
        "additionalProperties": false
    }))
    .expect("static cancel_run schema");
    Tool::new(
        NAME,
        "Cancel one leased run through the scheduler: the run ends outcome \
         failed, reason cancelled, and the cancel cannot be undone. Reaches \
         leased runs only; a run with no lease is not_found.",
        schema,
    )
}

pub async fn call(config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    let api = Scheduler::new(&config.scheduler_url);
    let read_only = config.read_only;
    let args = args.clone();
    // C4: every upstream call runs in spawn_blocking.
    tokio::task::spawn_blocking(move || run(&api, read_only, &args))
        .await
        .expect("the cancel_run blocking task")
}

/// The tool against any [`SchedulerApi`], so the tests drive it with a
/// counting stub serving the fixture files.
fn run<S: SchedulerApi>(
    api: &S,
    read_only_switch: bool,
    args: &Map<String, Value>,
) -> Result<String, ToolError> {
    // C10 step 1: the switch stops the call before any upstream request.
    if read_only_switch {
        return Err(read_only(NAME));
    }
    let run_id = inputs::run_id_arg(args)?;

    // C10 step 2: the pool is the one whose lease holds the run — the caller
    // never names a pool, and a run with no lease never reaches a POST.
    let (status, body) = api.pools().map_err(|error| error.tool_error())?;
    if status != 200 {
        return Err(unexpected_status(scheduler::ROUTE_POOLS, status, &body));
    }
    let rows = scheduler::parse_pool_rows(&body).map_err(|error| error.tool_error())?;
    let pool = rows
        .iter()
        .find(|row| row.lease.as_ref().is_some_and(|lease| lease.run_id == run_id))
        .map(|row| row.coder_pool.clone())
        .ok_or_else(|| {
            ToolError::not_found(format!(
                "run {run_id} holds no lease; cancel_run reaches leased runs only"
            ))
        })?;

    // C10 step 3: the scheduler's cancel, never fabro's.
    let (status, body) = api.cancel(&pool).map_err(|error| error.tool_error())?;
    match status {
        200 => {
            let answer =
                scheduler::parse_cancel_answer(&body).map_err(|error| error.tool_error())?;
            // C10 step 4: the lease can change hands between the lookup and
            // the POST; a different id is a conflict naming what was
            // cancelled, never a claimed success.
            if answer.cancelled_run_id != run_id {
                return Err(ToolError::conflict(format!(
                    "the scheduler cancelled run {cancelled} instead of {run_id}: the \
                     lease on {pool} changed between the lookup and the cancel",
                    cancelled = answer.cancelled_run_id
                )));
            }
            Ok(Capped::object(
                vec![
                    ("cancelled_run_id".to_string(), json!(answer.cancelled_run_id)),
                    ("pool".to_string(), json!(pool)),
                    ("expect".to_string(), json!(EXPECT)),
                ],
                &[],
                SEE,
            ))
        }
        // C10 step 5 (O11, M7): both 409s — no active lease, and the run
        // already over — are one `conflict` quoting the scheduler's detail.
        409 => Err(ToolError::conflict(quoted(status, &body))),
        // A 404 means the pool vanished between the lookup and the POST.
        404 => Err(ToolError::bad_argument(quoted(status, &body))),
        // A 502 (fabro refused) or 503 (no fabro token) quotes the detail
        // through the shared helper.
        status => Err(unexpected_status(scheduler::ROUTE_POOL_CANCEL, status, &body)),
    }
}

/// A one-sentence message quoting the scheduler's `detail` verbatim, for the
/// statuses the tool maps to `conflict` and `bad_argument` (C10 step 5).
fn quoted(status: u16, body: &str) -> String {
    match detail_of(body) {
        Some(detail) => format!("the scheduler answered {status}: {detail}"),
        None => format!("the scheduler answered {status} with no detail"),
    }
}

#[cfg(test)]
mod tests {
    use std::cell::{Cell, RefCell};

    use super::*;
    use crate::result::Code;
    use crate::upstream::UpstreamError;
    use crate::upstream::scheduler::{
        ROUTE_BOX_HEALTH, ROUTE_CALIBRATION, ROUTE_HEALTH, ROUTE_HISTORY, ROUTE_HISTORY_RUN,
        ROUTE_QUEUE, ROUTE_SCORECARD, ROUTE_SCORECARD_WORKFLOWS,
    };

    /// The lease `pools.json` records on coders-a.
    const LEASED_RUN: &str = "01M8H10ZN04TRCBRC9T767881D";
    /// A valid run id no fixture lease holds.
    const UNLEASED_RUN: &str = "0123456789ABCDEFGHJKMNPQTV";

    const POOLS: &str = include_str!("../../tests/fixtures/scheduler/pools.json");
    const CANCEL_OK: &str = include_str!("../../tests/fixtures/scheduler/pool-cancel-ok.json");
    const NO_LEASE: &str =
        include_str!("../../tests/fixtures/scheduler/pool-cancel-no-lease.json");
    const RUN_OVER: &str =
        include_str!("../../tests/fixtures/scheduler/pool-cancel-run-over.json");
    const NO_TOKEN: &str =
        include_str!("../../tests/fixtures/scheduler/pool-cancel-no-token.json");
    const FABRO_ERROR: &str =
        include_str!("../../tests/fixtures/scheduler/pool-cancel-fabro-error.json");
    const UNKNOWN_POOL: &str =
        include_str!("../../tests/fixtures/scheduler/pool-cancel-unknown-pool.json");

    /// The counting stub (task 09 step 2): canned answers for `/api/pools`
    /// and the cancel POST, and a count of every request it gets.
    struct Stub {
        pools: (u16, String),
        cancel: (u16, String),
        pools_calls: Cell<usize>,
        cancel_calls: RefCell<Vec<String>>,
    }

    impl Stub {
        fn ok() -> Self {
            Self {
                pools: (200, POOLS.to_string()),
                cancel: (200, CANCEL_OK.to_string()),
                pools_calls: Cell::new(0),
                cancel_calls: RefCell::new(Vec::new()),
            }
        }
    }

    impl SchedulerApi for Stub {
        fn pools(&self) -> Result<(u16, String), UpstreamError> {
            self.pools_calls.set(self.pools_calls.get() + 1);
            Ok(self.pools.clone())
        }

        fn cancel(&self, pool: &str) -> Result<(u16, String), UpstreamError> {
            self.cancel_calls.borrow_mut().push(pool.to_string());
            Ok(self.cancel.clone())
        }

        fn history(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("cancel_run never calls {ROUTE_HISTORY}")
        }

        fn history_run(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("cancel_run never calls {ROUTE_HISTORY_RUN}")
        }

        fn queue(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("cancel_run never calls {ROUTE_QUEUE}")
        }

        fn box_health(&self, _: u32) -> Result<(u16, String), UpstreamError> {
            unreachable!("cancel_run never calls {ROUTE_BOX_HEALTH}")
        }

        fn health(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("cancel_run never calls {ROUTE_HEALTH}")
        }

        fn calibration(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("cancel_run never calls {ROUTE_CALIBRATION}")
        }

        fn scorecard(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("cancel_run never calls {ROUTE_SCORECARD}")
        }

        fn scorecard_workflows(
            &self,
            _: &[(&str, String)],
        ) -> Result<(u16, String), UpstreamError> {
            unreachable!("cancel_run never calls {ROUTE_SCORECARD_WORKFLOWS}")
        }

        fn drain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("cancel_run never drains")
        }

        fn undrain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("cancel_run never undrains")
        }
    }

    fn args(run_id: &str) -> Map<String, Value> {
        json!({"run_id": run_id}).as_object().expect("object").clone()
    }

    fn detail_of_fixture(fixture: &str) -> String {
        detail_of(fixture).expect("the fixture carries a detail")
    }

    /// C10 step 1: the read-only switch answers `read_only` before any
    /// upstream request — the stub counts zero.
    #[test]
    fn read_only_stops_the_call_before_any_request() {
        let stub = Stub::ok();
        let error = run(&stub, true, &args(LEASED_RUN)).expect_err("read-only");
        assert_eq!(error.code, Code::ReadOnly);
        assert!(error.message.contains("FACTORY_MCP_READONLY"), "{}", error.message);
        assert_eq!(stub.pools_calls.get(), 0, "no GET");
        assert!(stub.cancel_calls.borrow().is_empty(), "no POST");
    }

    /// C6: a bad run_id is `bad_argument` and reaches no upstream.
    #[test]
    fn a_bad_run_id_reaches_no_upstream() {
        let stub = Stub::ok();
        let error = run(&stub, false, &args("not-a-run-id")).expect_err("bad run_id");
        assert_eq!(error.code, Code::BadArgument);
        assert!(error.message.contains("run_id"), "{}", error.message);
        assert_eq!(stub.pools_calls.get(), 0);
        assert!(stub.cancel_calls.borrow().is_empty());
    }

    /// C10 step 2: a run whose id no lease holds is `not_found` after one
    /// GET, and no POST leaves.
    #[test]
    fn a_run_in_no_lease_is_not_found_with_no_post() {
        let stub = Stub::ok();
        let error = run(&stub, false, &args(UNLEASED_RUN)).expect_err("no lease");
        assert_eq!(error.code, Code::NotFound);
        assert!(error.message.contains("holds no lease"), "{}", error.message);
        assert!(error.message.contains("leased runs only"), "{}", error.message);
        assert_eq!(stub.pools_calls.get(), 1, "one GET");
        assert!(stub.cancel_calls.borrow().is_empty(), "no POST");
    }

    /// C10 step 6: a 200 whose id matches is the success result, and the
    /// POST went to the pool the lease named.
    #[test]
    fn a_matching_cancel_succeeds() {
        let stub = Stub::ok();
        let out = run(&stub, false, &args(LEASED_RUN)).expect("success");
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert_eq!(value["cancelled_run_id"], json!(LEASED_RUN));
        assert_eq!(value["pool"], json!("coders-a"));
        assert_eq!(value["expect"], json!(EXPECT));
        let mut keys: Vec<&str> =
            value.as_object().expect("object").keys().map(String::as_str).collect();
        keys.sort_unstable();
        assert_eq!(keys, ["cancelled_run_id", "expect", "pool"], "exactly C10 step 6's fields");
        assert_eq!(stub.cancel_calls.borrow().as_slice(), ["coders-a".to_string()]);
    }

    /// C10 step 4: a 200 naming a different run is a `conflict` that names
    /// the run that was cancelled.
    #[test]
    fn a_200_with_a_different_id_is_a_conflict_naming_it() {
        let other = "01M8JGWBW4Q5X6ECA21YKGY2N7";
        let stub = Stub {
            cancel: (200, json!({"cancelled_run_id": other}).to_string()),
            ..Stub::ok()
        };
        let error = run(&stub, false, &args(LEASED_RUN)).expect_err("mismatched id");
        assert_eq!(error.code, Code::Conflict);
        assert!(error.message.contains(other), "names the cancelled run: {}", error.message);
        assert!(error.message.contains(LEASED_RUN), "{}", error.message);
    }

    /// C10 step 5 (O11): both 409s — no active lease, and the run already
    /// over — are `conflict` quoting the scheduler's `detail` verbatim.
    #[test]
    fn both_409s_are_conflicts_quoting_the_detail() {
        for fixture in [NO_LEASE, RUN_OVER] {
            let stub = Stub { cancel: (409, fixture.to_string()), ..Stub::ok() };
            let error = run(&stub, false, &args(LEASED_RUN)).expect_err("409");
            assert_eq!(error.code, Code::Conflict, "{fixture}");
            let detail = detail_of_fixture(fixture);
            assert!(error.message.contains(&detail), "quotes {detail}: {}", error.message);
        }
    }

    /// C10 step 5: a 404 is `bad_argument` (the pool vanished between the
    /// lookup and the POST), quoting the detail.
    #[test]
    fn a_404_is_bad_argument() {
        let stub = Stub { cancel: (404, UNKNOWN_POOL.to_string()), ..Stub::ok() };
        let error = run(&stub, false, &args(LEASED_RUN)).expect_err("404");
        assert_eq!(error.code, Code::BadArgument);
        let detail = detail_of_fixture(UNKNOWN_POOL);
        assert!(error.message.contains(&detail), "{}", error.message);
    }

    /// C10 step 5: a 502 (fabro refused) and a 503 (no fabro token) are
    /// `upstream_unavailable` quoting the detail.
    #[test]
    fn a_502_and_a_503_are_upstream_unavailable() {
        for (status, fixture) in [(502, FABRO_ERROR), (503, NO_TOKEN)] {
            let stub = Stub { cancel: (status, fixture.to_string()), ..Stub::ok() };
            let error = run(&stub, false, &args(LEASED_RUN)).expect_err("502/503");
            assert_eq!(error.code, Code::UpstreamUnavailable, "{status}");
            let detail = detail_of_fixture(fixture);
            assert!(error.message.contains(&detail), "quotes {detail}: {}", error.message);
            assert!(
                error.message.contains("POST /api/pools/{pool}/cancel"),
                "names the route: {}",
                error.message
            );
        }
    }

    /// C9's shape rule: a 200 without `cancelled_run_id` is
    /// `upstream_unavailable` naming the route and the field.
    #[test]
    fn a_200_without_the_id_names_the_field() {
        let stub = Stub { cancel: (200, "{}".to_string()), ..Stub::ok() };
        let error = run(&stub, false, &args(LEASED_RUN)).expect_err("shape");
        assert_eq!(error.code, Code::UpstreamUnavailable);
        assert!(error.message.contains("cancelled_run_id"), "{}", error.message);
        assert!(error.message.contains("POST /api/pools/{pool}/cancel"), "{}", error.message);
    }

    /// A failing pool lookup is `upstream_unavailable` naming the GET, and
    /// no POST leaves.
    #[test]
    fn a_failing_pool_lookup_never_posts() {
        let stub = Stub {
            pools: (500, r#"{"detail":"store is gone"}"#.to_string()),
            ..Stub::ok()
        };
        let error = run(&stub, false, &args(LEASED_RUN)).expect_err("pools 500");
        assert_eq!(error.code, Code::UpstreamUnavailable);
        assert!(error.message.contains("GET /api/pools"), "{}", error.message);
        assert!(stub.cancel_calls.borrow().is_empty(), "no POST");
    }
}
