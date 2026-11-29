//! `cancel_run` (C10): cancel the leased run on a pool, through the scheduler's
//! `/api/pools/{p}/cancel` — never fabro's cancel. Built in task 09.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::ToolError;
use crate::tools::not_built;

pub const NAME: &str = "cancel_run";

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
        "Cancel one leased run: the scheduler frees the pool and the run's Run \
         history row reads outcome failed, reason cancelled. Reaches leased runs \
         only; a run with no lease is not_found.",
        schema,
    )
}

pub async fn call(_config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    inputs::run_id_arg(args)?;
    Err(not_built(NAME, "task 09"))
}
