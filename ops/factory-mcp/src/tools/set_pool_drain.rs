//! `set_pool_drain` (C10): mark a coder pool ineligible for new dispatch while
//! its current run finishes — deliberately not a cancellation. Built in task 09.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::ToolError;
use crate::tools::not_built;

pub const NAME: &str = "set_pool_drain";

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
        "Drain or undrain one coder pool: a drained pool gets no new dispatch but \
         its current run finishes. This never cancels anything — cancel_run is the \
         separate, explicit control.",
        schema,
    )
}

pub async fn call(_config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    inputs::pool_arg(args)?;
    if inputs::bool_arg(args, "drained")?.is_none() {
        return Err(inputs::bad("drained", "is required"));
    }
    Err(not_built(NAME, "task 09"))
}
