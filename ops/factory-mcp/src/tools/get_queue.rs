//! `get_queue` (C10): the dispatch queue in order, each item with its Rank tier
//! as the scheduler published it. Built in task 07.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::result::ToolError;
use crate::tools::not_built;

pub const NAME: &str = "get_queue";

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {},
        "additionalProperties": false
    }))
    .expect("static get_queue schema");
    Tool::new(
        NAME,
        "The dispatch queue in order: every Queue item with its labels, its Rank \
         tier (override, priority_label, past_ceiling or repo_priority), how long \
         it has waited and its repo's priority.",
        schema,
    )
}

pub async fn call(_config: &Config, _args: &Map<String, Value>) -> Result<String, ToolError> {
    Err(not_built(NAME, "task 07"))
}
