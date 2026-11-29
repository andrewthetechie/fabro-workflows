//! `get_pools` (C10): the coder pools grouped by box, with drains, leases and
//! the box-health window. Built in task 07.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::ToolError;
use crate::tools::not_built;

pub const NAME: &str = "get_pools";

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {
            "hours": {"type": "integer", "minimum": 1, "maximum": 168, "description": "The box-health window in hours (default 24)."}
        },
        "additionalProperties": false
    }))
    .expect("static get_pools schema");
    Tool::new(
        NAME,
        "The coder pools grouped by box: which are drained, which hold a lease and \
         on what, plus the box-health window (failovers, reviews missed). For claim \
         waits, cancellations and overlaps run ops/fabro-box-claims.py.",
        schema,
    )
}

pub async fn call(_config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    inputs::range_arg(args, "hours", 1, 168)?;
    Err(not_built(NAME, "task 07"))
}
