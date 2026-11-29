//! `set_pool_drain` (C10): mark a coder pool ineligible for new dispatch
//! while its current run finishes — a **Drain**, deliberately not a
//! cancellation (CONTEXT.md). The pool is validated against the scheduler's
//! own `coder_pools` (C6, task 07's function) before any POST, the result
//! reflects the response body rather than the request, and the read-only
//! switch stops the call before any upstream request (C10 step 1).

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::{Capped, ToolError};
use crate::tools::read_only;
use crate::upstream::scheduler::{self, Scheduler, SchedulerApi};
use crate::upstream::unexpected_status;

pub const NAME: &str = "set_pool_drain";

/// The C8 `see` for a result the cap cut: the skill's recipe for reading the
/// pools directly. The result is two short fields with no drop order, so
/// this is unreachable in practice.
const SEE: &str = "the raw pools recipe";

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {
            "pool": {"type": "string", "description": "The pool's name, as the scheduler's /health lists it."},
            "drained": {"type": "boolean", "description": "true drains the pool, false undrains it."}
        },
        "required": ["pool", "drained"],
        "additionalProperties": false
    }))
    .expect("static set_pool_drain schema");
    Tool::new(
        NAME,
        "Drain or undrain one coder pool. A drain lets the current run finish \
         — only new dispatch stops — and never cancels anything; cancel_run \
         is the separate, explicit control. Undrain puts the pool back in \
         rotation.",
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
        .expect("the set_pool_drain blocking task")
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
    let pool = inputs::pool_arg(args)?;
    let drained = inputs::bool_arg(args, "drained")?
        .ok_or_else(|| inputs::bad("drained", "is required"))?;

    // C10 step 2 (C6's pool rule): membership in the scheduler's own
    // `coder_pools`, read per call, before any POST.
    let known = scheduler::coder_pools(api)?;
    if !known.iter().any(|name| name == &pool) {
        return Err(ToolError::bad_argument(format!(
            "pool: '{pool}' is not a coder pool; expected one of {}",
            known.join(", ")
        )));
    }

    let (route, answer) = if drained {
        (scheduler::ROUTE_POOL_DRAIN, api.drain(&pool))
    } else {
        (scheduler::ROUTE_POOL_UNDRAIN, api.undrain(&pool))
    };
    let (status, body) = answer.map_err(|error| error.tool_error())?;
    if status != 200 {
        return Err(unexpected_status(route, status, &body));
    }
    let answer = scheduler::parse_drain_answer(route, &body).map_err(|error| error.tool_error())?;
    // C10 step 3: the result is the response's word, never the request's.
    Ok(Capped::object(
        vec![
            ("pool".to_string(), json!(pool)),
            ("drained".to_string(), json!(answer.drained)),
        ],
        &[],
        SEE,
    ))
}

#[cfg(test)]
mod tests {
    use std::cell::{Cell, RefCell};

    use super::*;
    use crate::result::Code;
    use crate::upstream::UpstreamError;
    use crate::upstream::scheduler::{
        ROUTE_BOX_HEALTH, ROUTE_CALIBRATION, ROUTE_HISTORY, ROUTE_HISTORY_RUN, ROUTE_POOLS,
        ROUTE_QUEUE, ROUTE_SCORECARD, ROUTE_SCORECARD_WORKFLOWS,
    };

    const HEALTH: &str = include_str!("../../tests/fixtures/scheduler/health.json");
    const DRAIN_OK: &str = include_str!("../../tests/fixtures/scheduler/pool-drain-ok.json");
    const UNDRAIN_OK: &str = include_str!("../../tests/fixtures/scheduler/pool-undrain-ok.json");
    const UNKNOWN_POOL: &str =
        include_str!("../../tests/fixtures/scheduler/pool-cancel-unknown-pool.json");

    /// The counting stub (task 09 step 3): canned answers for `/health` and
    /// the two drain POSTs, and a record of every request it gets.
    struct Stub {
        health: (u16, String),
        drain: (u16, String),
        undrain: (u16, String),
        health_calls: Cell<usize>,
        posts: RefCell<Vec<(String, bool)>>,
    }

    impl Stub {
        fn ok() -> Self {
            Self {
                health: (200, HEALTH.to_string()),
                drain: (200, DRAIN_OK.to_string()),
                undrain: (200, UNDRAIN_OK.to_string()),
                health_calls: Cell::new(0),
                posts: RefCell::new(Vec::new()),
            }
        }
    }

    impl SchedulerApi for Stub {
        fn health(&self) -> Result<(u16, String), UpstreamError> {
            self.health_calls.set(self.health_calls.get() + 1);
            Ok(self.health.clone())
        }

        fn drain(&self, pool: &str) -> Result<(u16, String), UpstreamError> {
            self.posts.borrow_mut().push((pool.to_string(), true));
            Ok(self.drain.clone())
        }

        fn undrain(&self, pool: &str) -> Result<(u16, String), UpstreamError> {
            self.posts.borrow_mut().push((pool.to_string(), false));
            Ok(self.undrain.clone())
        }

        fn history(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("set_pool_drain never calls {ROUTE_HISTORY}")
        }

        fn history_run(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("set_pool_drain never calls {ROUTE_HISTORY_RUN}")
        }

        fn queue(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("set_pool_drain never calls {ROUTE_QUEUE}")
        }

        fn pools(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("set_pool_drain never calls {ROUTE_POOLS}")
        }

        fn box_health(&self, _: u32) -> Result<(u16, String), UpstreamError> {
            unreachable!("set_pool_drain never calls {ROUTE_BOX_HEALTH}")
        }

        fn calibration(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("set_pool_drain never calls {ROUTE_CALIBRATION}")
        }

        fn scorecard(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("set_pool_drain never calls {ROUTE_SCORECARD}")
        }

        fn scorecard_workflows(
            &self,
            _: &[(&str, String)],
        ) -> Result<(u16, String), UpstreamError> {
            unreachable!("set_pool_drain never calls {ROUTE_SCORECARD_WORKFLOWS}")
        }

        fn cancel(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("set_pool_drain never cancels")
        }
    }

    fn args(pool: &str, drained: bool) -> Map<String, Value> {
        json!({"pool": pool, "drained": drained}).as_object().expect("object").clone()
    }

    /// C10 step 1: the read-only switch answers `read_only` before any
    /// upstream request — the stub counts zero.
    #[test]
    fn read_only_stops_the_call_before_any_request() {
        let stub = Stub::ok();
        let error = run(&stub, true, &args("coders-a", true)).expect_err("read-only");
        assert_eq!(error.code, Code::ReadOnly);
        assert!(error.message.contains("FACTORY_MCP_READONLY"), "{}", error.message);
        assert_eq!(stub.health_calls.get(), 0, "no GET");
        assert!(stub.posts.borrow().is_empty(), "no POST");
    }

    /// C6: bad inputs are `bad_argument` before any upstream request.
    #[test]
    fn bad_inputs_reach_no_upstream() {
        let stub = Stub::ok();
        let error = run(&stub, false, &args("", true)).expect_err("empty pool");
        assert_eq!(error.code, Code::BadArgument);
        assert!(error.message.contains("pool"), "{}", error.message);
        let missing = json!({"pool": "coders-a"}).as_object().expect("object").clone();
        let error = run(&stub, false, &missing).expect_err("drained is required");
        assert_eq!(error.code, Code::BadArgument);
        assert!(error.message.contains("drained"), "{}", error.message);
        assert_eq!(stub.health_calls.get(), 0, "no GET");
        assert!(stub.posts.borrow().is_empty(), "no POST");
    }

    /// C10 step 2: a pool the scheduler does not list is `bad_argument`
    /// after the one membership GET, and no POST leaves.
    #[test]
    fn an_unknown_pool_is_bad_argument_with_no_post() {
        let stub = Stub::ok();
        let error = run(&stub, false, &args("coders-x", true)).expect_err("unknown pool");
        assert_eq!(error.code, Code::BadArgument);
        assert!(error.message.contains("coders-x"), "{}", error.message);
        assert!(error.message.contains("coders-a"), "lists the known pools: {}", error.message);
        assert_eq!(stub.health_calls.get(), 1, "the membership GET");
        assert!(stub.posts.borrow().is_empty(), "no POST");
    }

    /// C10 step 2: `drained: true` posts the drain route, `false` the
    /// undrain route.
    #[test]
    fn drain_posts_drain_and_undrain_posts_undrain() {
        let stub = Stub::ok();
        let out = run(&stub, false, &args("coders-a", true)).expect("drain");
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert_eq!(value["pool"], json!("coders-a"));
        assert_eq!(value["drained"], json!(true));
        let mut keys: Vec<&str> =
            value.as_object().expect("object").keys().map(String::as_str).collect();
        keys.sort_unstable();
        assert_eq!(keys, ["drained", "pool"], "exactly C10 step 3's fields");

        let out = run(&stub, false, &args("coders-b", false)).expect("undrain");
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert_eq!(value["pool"], json!("coders-b"));
        assert_eq!(value["drained"], json!(false));

        assert_eq!(
            stub.posts.borrow().as_slice(),
            [("coders-a".to_string(), true), ("coders-b".to_string(), false)]
        );
    }

    /// C10 step 3: the result reflects the response body, not the request —
    /// a drain the scheduler answered `{"drained": false}` reports false.
    #[test]
    fn the_result_reflects_the_response_body() {
        let stub = Stub { drain: (200, UNDRAIN_OK.to_string()), ..Stub::ok() };
        let out = run(&stub, false, &args("coders-a", true)).expect("a result");
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert_eq!(value["drained"], json!(false), "the response's word, not the request's");
    }

    /// A non-200 from the POST is `upstream_unavailable` naming the route
    /// and quoting the detail.
    #[test]
    fn a_failing_post_is_upstream_unavailable() {
        let stub = Stub { drain: (404, UNKNOWN_POOL.to_string()), ..Stub::ok() };
        let error = run(&stub, false, &args("coders-a", true)).expect_err("404");
        assert_eq!(error.code, Code::UpstreamUnavailable);
        assert!(error.message.contains("POST /api/pools/{pool}/drain"), "{}", error.message);
        assert!(error.message.contains("is not a coder instance"), "{}", error.message);
    }

    /// C9's shape rule: a 200 without `drained` names the route and field.
    #[test]
    fn a_200_without_drained_names_the_field() {
        let stub = Stub { undrain: (200, "{}".to_string()), ..Stub::ok() };
        let error = run(&stub, false, &args("coders-a", false)).expect_err("shape");
        assert_eq!(error.code, Code::UpstreamUnavailable);
        assert!(error.message.contains("POST /api/pools/{pool}/undrain"), "{}", error.message);
        assert!(error.message.contains("drained"), "{}", error.message);
    }
}
