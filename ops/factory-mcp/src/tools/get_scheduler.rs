//! `get_scheduler` (C10): the scheduler's own state — disk gate, peak window,
//! background lane, pools, repos — plus the precheck calibration matrix. Built
//! in task 07.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::result::ToolError;
use crate::tools::not_built;

pub const NAME: &str = "get_scheduler";

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {},
        "additionalProperties": false
    }))
    .expect("static get_scheduler schema");
    Tool::new(
        NAME,
        "The scheduler's state: health, the disk gate, the peak-hours window, the \
         background lane's switch and jobs, the coder pools, the starvation \
         ceiling, the repos, and the precheck calibration matrix.",
        schema,
    )
}

pub async fn call(_config: &Config, _args: &Map<String, Value>) -> Result<String, ToolError> {
    Err(not_built(NAME, "task 07"))
}
