//! `get_run` (C10): one run, from Run history when the scheduler has released
//! its lease, from the fabro API while it is live. Built in tasks 05 and 06.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::ToolError;
use crate::tools::{COVERAGE, not_built};

pub const NAME: &str = "get_run";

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

pub async fn call(_config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    inputs::run_id_arg(args)?;
    Err(not_built(NAME, "tasks 05 and 06"))
}
