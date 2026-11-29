//! `get_precheck` (C10): one issue's precheck verdict from its marker comment,
//! or the whole calibration view when called with neither repo nor issue.
//! Built in task 08.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::ToolError;
use crate::tools::not_built;

pub const NAME: &str = "get_precheck";

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {
            "repo": {"type": "string", "description": "The repository, owner/name. Pass with issue, or neither."},
            "issue": {"type": "integer", "minimum": 1, "maximum": 1000000000, "description": "The issue number. Pass with repo, or neither."}
        },
        "additionalProperties": false
    }))
    .expect("static get_precheck schema");
    Tool::new(
        NAME,
        "The issue precheck's verdict on one issue (from its fabro:precheck marker \
         comment, with the evidence), or — with no arguments — the calibration \
         view: how past verdicts matched the runs' outcomes.",
        schema,
    )
}

pub async fn call(_config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    let repo = inputs::repo_arg(args, "repo")?;
    let issue = inputs::issue_arg(args, "issue")?;
    if repo.is_some() != issue.is_some() {
        return Err(inputs::bad("repo", "pass repo and issue together, or neither"));
    }
    Err(not_built(NAME, "task 08"))
}
