//! The eleven tools of C10, one file each: `get_factory_map` (task 04),
//! `list_runs` and `get_run` (tasks 05 and 06), `get_run_routing` (task 06),
//! the four scheduler tools `get_queue`, `get_pools`, `get_scheduler` and
//! `get_scorecard` (task 07), `get_precheck`'s calibration view (task 08) and
//! the two writes `cancel_run` and `set_pool_drain` (task 09). Every one reads
//! fabro or the scheduler and nothing else: task 12's review dropped
//! `list_issues` and the per-issue precheck, the two GitHub reads, so the
//! server talks to the factory alone.

pub mod cancel_run;
pub mod get_factory_map;
pub mod get_pools;
pub mod get_precheck;
pub mod get_queue;
pub mod get_run;
pub mod get_run_routing;
pub mod get_scheduler;
pub mod get_scorecard;
pub mod list_runs;
pub mod set_pool_drain;

use rmcp::model::Tool;
use serde_json::{Map, Value};

use crate::config::Config;
use crate::result::ToolError;

/// The C10 coverage sentence. `list_runs` and `get_run` carry it in their tool
/// descriptions, and `list_runs` repeats it in its result (task 05).
pub const COVERAGE: &str = "Run history holds released Coder leases only: the \
backlog, ralph and ralph-v2 issue runs and issue-sharpen leases. \
Automation-fired, background and hand-fired runs have no row.";

/// The eleven tools, in C10's order.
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
    check_argument_names(name, args)?;
    match name {
        get_factory_map::NAME => get_factory_map::call(config, args).await,
        list_runs::NAME => list_runs::call(config, args).await,
        get_run::NAME => get_run::call(config, args).await,
        get_run_routing::NAME => get_run_routing::call(config, args).await,
        get_scorecard::NAME => get_scorecard::call(config, args).await,
        get_queue::NAME => get_queue::call(config, args).await,
        get_pools::NAME => get_pools::call(config, args).await,
        get_scheduler::NAME => get_scheduler::call(config, args).await,
        get_precheck::NAME => get_precheck::call(config, args).await,
        cancel_run::NAME => cancel_run::call(config, args).await,
        set_pool_drain::NAME => set_pool_drain::call(config, args).await,
        _ => Err(ToolError::bad_argument(format!("{name}: no such tool"))),
    }
}

/// C6: an argument the tool's schema does not name is `bad_argument`. Every
/// schema says `additionalProperties: false`, but nothing else enforces it, and
/// an ignored filter widens the answer in silence: `list_runs(kind="failed")`,
/// #83's name before M3, would list every outcome.
fn check_argument_names(name: &str, args: &Map<String, Value>) -> Result<(), ToolError> {
    let Some(tool) = get(name) else {
        return Ok(());
    };
    let known = tool.input_schema.get("properties").and_then(Value::as_object);
    for key in args.keys() {
        if !known.is_some_and(|properties| properties.contains_key(key)) {
            let mut names: Vec<&str> =
                known.map(|properties| properties.keys().map(String::as_str).collect()).unwrap_or_default();
            names.sort_unstable();
            let takes =
                if names.is_empty() { "no arguments".to_string() } else { names.join(", ") };
            return Err(ToolError::bad_argument(format!(
                "{name} has no argument {key:?}; it takes {takes}"
            )));
        }
    }
    Ok(())
}

/// The C9 `read_only` answer of the two write tools when `FACTORY_MCP_READONLY=1`
/// (C7; C10 step 1 of each write): it names the fix, and each write returns it
/// before any upstream request.
pub(crate) fn read_only(tool: &str) -> ToolError {
    ToolError::read_only(format!(
        "the server is read-only (FACTORY_MCP_READONLY=1); set FACTORY_MCP_READONLY=0 \
         and recreate the container to allow {tool}"
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::result::Code;
    use serde_json::json;

    fn args(value: Value) -> Map<String, Value> {
        value.as_object().expect("an object").clone()
    }

    #[test]
    fn an_unknown_argument_is_bad_argument_naming_what_the_tool_takes() {
        let error = check_argument_names(list_runs::NAME, &args(json!({"since": "2026-11-01", "kind": "failed"})))
            .expect_err("kind is not list_runs' name for it");
        assert_eq!(error.code, Code::BadArgument);
        assert!(error.message.contains("\"kind\""), "{}", error.message);
        assert!(error.message.contains("outcome"), "{}", error.message);
    }

    #[test]
    fn a_tool_with_no_inputs_refuses_every_argument() {
        let error = check_argument_names(get_queue::NAME, &args(json!({"limit": 5})))
            .expect_err("get_queue takes none");
        assert!(error.message.contains("no arguments"), "{}", error.message);
    }

    #[test]
    fn every_schema_names_its_inputs_so_known_arguments_pass() {
        for tool in all() {
            let properties = tool.input_schema.get("properties").and_then(Value::as_object);
            let given: Map<String, Value> = properties
                .map(|properties| properties.keys().map(|key| (key.clone(), Value::Null)).collect())
                .unwrap_or_default();
            check_argument_names(&tool.name, &given).expect("its own names pass");
        }
    }
}
