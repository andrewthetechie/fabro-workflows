//! `list_issues` (C10): one repository's issues from GitHub, with the factory
//! labels read out — split parent, Held issue, precheck verdict. Built in
//! task 08.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::ToolError;
use crate::tools::not_built;

pub const NAME: &str = "list_issues";

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {
            "repo": {"type": "string", "description": "The repository, owner/name."},
            "labels": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": 10,
                "description": "Only issues carrying every one of these labels."
            },
            "state": {"type": "string", "enum": ["open", "closed", "all"], "description": "Default open."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "Issues to return (default 30)."}
        },
        "required": ["repo"],
        "additionalProperties": false
    }))
    .expect("static list_issues schema");
    Tool::new(
        NAME,
        "One repository's issues (pull requests dropped), each with its labels, \
         whether it is a Split parent, whether it is a Held issue (child or \
         remainder) and its precheck label, plus the repo's open held counts.",
        schema,
    )
}

pub async fn call(_config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    inputs::req_repo_arg(args, "repo")?;
    inputs::labels_arg(args, "labels")?;
    match inputs::str_arg(args, "state")? {
        None | Some("open" | "closed" | "all") => {}
        Some(_) => return Err(inputs::bad("state", "must be open, closed or all")),
    }
    inputs::range_arg(args, "limit", 1, 50)?;
    Err(not_built(NAME, "task 08"))
}
