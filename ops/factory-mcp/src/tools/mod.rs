//! The twelve tools of C10, one file each. `get_factory_map` (task 04),
//! `list_runs`, `get_run` (tasks 05 and 06), `get_run_routing` (task 06),
//! the four scheduler tools `get_queue`, `get_pools`, `get_scheduler` and
//! `get_scorecard` (task 07) and the two GitHub tools `list_issues` and
//! `get_precheck` (task 08) are built; the rest validate their inputs (C6)
//! before anything else and then answer the not-built placeholder,
//! `upstream_unavailable` (C9), until their numbered task of
//! `docs/plans/factory-mcp` fills the body into this frame.

pub mod cancel_run;
pub mod get_factory_map;
pub mod get_pools;
pub mod get_precheck;
pub mod get_queue;
pub mod get_run;
pub mod get_run_routing;
pub mod get_scheduler;
pub mod get_scorecard;
pub mod list_issues;
pub mod list_runs;
pub mod set_pool_drain;

use rmcp::model::Tool;
use serde_json::{Map, Value};

use crate::config::Config;
use crate::result::ToolError;

/// The C10 coverage sentence. `list_runs` and `get_run` carry it in their tool
/// descriptions, and `list_runs` repeats it in its result (task 05).
pub const COVERAGE: &str = "Run history holds released Coder leases only: the \
backlog, ralph and ralph-v2 issue runs, the pr-review runs the scheduler \
leases, and issue-sharpen leases. Automation-fired, background and hand-fired \
runs have no row.";

/// The twelve tools, in C10's order.
pub fn all() -> Vec<Tool> {
    vec![
        get_factory_map::tool(),
        list_runs::tool(),
        get_run::tool(),
        get_run_routing::tool(),
        get_scorecard::tool(),
        get_queue::tool(),
        get_pools::tool(),
        get_scheduler::tool(),
        list_issues::tool(),
        get_precheck::tool(),
        cancel_run::tool(),
        set_pool_drain::tool(),
    ]
}

/// One tool by name, for `get_tool`.
pub fn get(name: &str) -> Option<Tool> {
    all().into_iter().find(|tool| tool.name.as_ref() == name)
}

/// Dispatch one call. Every failure is a `ToolError` the handler turns into an
/// `is_error` result; nothing here is a JSON-RPC error (C9).
pub async fn call(
    config: &Config,
    name: &str,
    args: &Map<String, Value>,
) -> Result<String, ToolError> {
    match name {
        get_factory_map::NAME => get_factory_map::call(config, args).await,
        list_runs::NAME => list_runs::call(config, args).await,
        get_run::NAME => get_run::call(config, args).await,
        get_run_routing::NAME => get_run_routing::call(config, args).await,
        get_scorecard::NAME => get_scorecard::call(config, args).await,
        get_queue::NAME => get_queue::call(config, args).await,
        get_pools::NAME => get_pools::call(config, args).await,
        get_scheduler::NAME => get_scheduler::call(config, args).await,
        list_issues::NAME => list_issues::call(config, args).await,
        get_precheck::NAME => get_precheck::call(config, args).await,
        cancel_run::NAME => cancel_run::call(config, args).await,
        set_pool_drain::NAME => set_pool_drain::call(config, args).await,
        _ => Err(ToolError::bad_argument(format!("{name}: no such tool"))),
    }
}

/// The placeholder every stub answers once its inputs validate (task 02's goal).
pub(crate) fn not_built(tool: &str, task: &str) -> ToolError {
    ToolError::upstream_unavailable(format!(
        "{tool} is not built yet; it lands in {task} of docs/plans/factory-mcp"
    ))
}
