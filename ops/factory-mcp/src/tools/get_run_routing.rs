//! `get_run_routing` (C10): which edges a run took and why, from fabro's event
//! pages, with the Run summary's `path` as the fallback. Built in task 06.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::ToolError;
use crate::tools::not_built;

pub const NAME: &str = "get_run_routing";

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {
            "run_id": {"type": "string", "description": "The run's 26-character id."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 200, "description": "Edges to return, newest last (default 40)."}
        },
        "required": ["run_id"],
        "additionalProperties": false
    }))
    .expect("static get_run_routing schema");
    Tool::new(
        NAME,
        "The edges one run selected, with the reason each was chosen: where a \
         wrong-route bug surfaces. For a finished run fabro no longer holds, the \
         last 8 edges from its Run summary.",
        schema,
    )
}

pub async fn call(_config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    inputs::run_id_arg(args)?;
    inputs::range_arg(args, "limit", 1, 200)?;
    Err(not_built(NAME, "task 06"))
}
