//! C6: every input is checked before any URL is built. A failed rule is
//! `bad_argument` and reaches no upstream. Path segments are also percent-encoded
//! (see `upstream::encode_segment`).

use serde_json::{Map, Value};

use crate::result::ToolError;

/// A `bad_argument` error naming the argument and the rule it broke.
pub fn bad(arg: &str, why: &str) -> ToolError {
    ToolError::bad_argument(format!("{arg}: {why}"))
}

// ---- argument extraction ----

/// An optional string argument. Present but not a string is `bad_argument`.
pub fn str_arg<'a>(args: &'a Map<String, Value>, name: &str) -> Result<Option<&'a str>, ToolError> {
    match args.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(s)) => Ok(Some(s)),
        Some(_) => Err(bad(name, "must be a string")),
    }
}

/// A required string argument.
pub fn req_str<'a>(args: &'a Map<String, Value>, name: &str) -> Result<&'a str, ToolError> {
    str_arg(args, name)?.ok_or_else(|| bad(name, "is required"))
}

/// An optional integer argument (a JSON number with no fraction).
pub fn int_arg(args: &Map<String, Value>, name: &str) -> Result<Option<i64>, ToolError> {
    match args.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Number(n)) => {
            n.as_i64().map(Some).ok_or_else(|| bad(name, "must be an integer"))
        }
        Some(_) => Err(bad(name, "must be an integer")),
    }
}

/// An optional boolean argument.
pub fn bool_arg(args: &Map<String, Value>, name: &str) -> Result<Option<bool>, ToolError> {
    match args.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Bool(b)) => Ok(Some(*b)),
        Some(_) => Err(bad(name, "must be a boolean")),
    }
}

// ---- the C6 rules ----

/// `^[0-9A-HJKMNP-TV-Z]{26}$`: 26 Crockford base32 characters, no I, L, O or U.
pub fn is_run_id(s: &str) -> bool {
    s.len() == 26
        && s.bytes().all(|b| {
            matches!(b, b'0'..=b'9' | b'A'..=b'H' | b'J' | b'K' | b'M' | b'N' | b'P'..=b'T' | b'V'..=b'Z')
        })
}

/// `^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$`, and the name is not `.` or `..`.
pub fn is_repo(s: &str) -> bool {
    let Some((owner, name)) = s.split_once('/') else {
        return false;
    };
    let owner_ok = (1..=39).contains(&owner.len())
        && owner
            .bytes()
            .all(|b| matches!(b, b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-'));
    let name_ok = (1..=100).contains(&name.len())
        && name != "."
        && name != ".."
        && name
            .bytes()
            .all(|b| matches!(b, b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'.' | b'_' | b'-'));
    owner_ok && name_ok
}

/// An `issue` or `pr`: 1 to 1,000,000,000.
pub fn is_issue_or_pr(n: i64) -> bool {
    (1..=1_000_000_000).contains(&n)
}

/// `YYYY-MM-DD` or RFC 3339.
pub fn is_date(s: &str) -> bool {
    if is_ymd_shape(s) {
        return chrono::NaiveDate::parse_from_str(s, "%Y-%m-%d").is_ok();
    }
    chrono::DateTime::parse_from_rfc3339(s).is_ok()
}

/// Exactly ten characters, digits and two dashes, so `%Y-%m-%d` parses strictly.
fn is_ymd_shape(s: &str) -> bool {
    let b = s.as_bytes();
    b.len() == 10
        && b[4] == b'-'
        && b[7] == b'-'
        && b.iter().enumerate().all(|(i, c)| i == 4 || i == 7 || c.is_ascii_digit())
}

/// `^[a-z0-9-]{1,40}$`.
pub fn is_workflow(s: &str) -> bool {
    (1..=40).contains(&s.len())
        && s.bytes()
            .all(|b| matches!(b, b'a'..=b'z' | b'0'..=b'9' | b'-'))
}

/// One of the four Run outcomes (F2).
pub fn is_outcome(s: &str) -> bool {
    matches!(s, "succeeded" | "failed" | "dead" | "lost")
}

/// At most 10 labels, each `^[A-Za-z0-9:._ -]{1,50}$`.
pub fn labels_arg(args: &Map<String, Value>, name: &str) -> Result<Option<Vec<String>>, ToolError> {
    match args.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Array(items)) => {
            if items.len() > 10 {
                return Err(bad(name, "at most 10 labels"));
            }
            let mut out = Vec::with_capacity(items.len());
            for item in items {
                let Value::String(label) = item else {
                    return Err(bad(name, "each label must be a string"));
                };
                let ok = (1..=50).contains(&label.len())
                    && label.bytes().all(|b| {
                        matches!(b, b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b':' | b'.' | b'_' | b' ' | b'-')
                    });
                if !ok {
                    return Err(bad(name, "each label matches ^[A-Za-z0-9:._ -]{1,50}$"));
                }
                out.push(label.clone());
            }
            Ok(Some(out))
        }
        Some(_) => Err(bad(name, "must be an array of strings")),
    }
}

/// An RFC 3339 timestamp, a comma, then a `run_id`.
pub fn is_cursor(s: &str) -> bool {
    let Some((ts, run_id)) = s.split_once(',') else {
        return false;
    };
    chrono::DateTime::parse_from_rfc3339(ts).is_ok() && is_run_id(run_id)
}

/// One of the four catalogue sections.
pub fn is_section(s: &str) -> bool {
    matches!(s, "packages" | "labels" | "terms" | "adrs")
}

/// A pool name's shape. C6's pool rule is membership in the scheduler's
/// `coder_pools`, read per call; that check belongs to the tool that has the
/// upstream (tasks 07 and 09). This only keeps an empty or oversized segment out
/// of the URL.
pub fn is_pool_name(s: &str) -> bool {
    !s.is_empty() && s.len() <= 64
}

/// An integer inside the tool's stated range (`limit`, `hours`).
pub fn in_range(n: i64, min: i64, max: i64) -> bool {
    (min..=max).contains(&n)
}

// ---- composed, per-input validators the tools call ----

/// `run_id` (required).
pub fn run_id_arg(args: &Map<String, Value>) -> Result<String, ToolError> {
    let value = req_str(args, "run_id")?;
    if is_run_id(value) {
        Ok(value.to_string())
    } else {
        Err(bad("run_id", "must be 26 Crockford base32 characters"))
    }
}

/// An optional `repo`-shaped argument.
pub fn repo_arg(args: &Map<String, Value>, name: &str) -> Result<Option<String>, ToolError> {
    match str_arg(args, name)? {
        None => Ok(None),
        Some(value) if is_repo(value) => Ok(Some(value.to_string())),
        Some(_) => Err(bad(name, "must be owner/name")),
    }
}

/// A required `repo`-shaped argument.
pub fn req_repo_arg(args: &Map<String, Value>, name: &str) -> Result<String, ToolError> {
    repo_arg(args, name)?.ok_or_else(|| bad(name, "is required"))
}

/// An optional `issue` or `pr`: an integer from 1 to 1,000,000,000.
pub fn issue_arg(args: &Map<String, Value>, name: &str) -> Result<Option<i64>, ToolError> {
    match int_arg(args, name)? {
        None => Ok(None),
        Some(value) if is_issue_or_pr(value) => Ok(Some(value)),
        Some(_) => Err(bad(name, "must be an integer from 1 to 1000000000")),
    }
}

/// An optional date (`since`, `until`, `from`, `to`): `YYYY-MM-DD` or RFC 3339.
pub fn date_arg(args: &Map<String, Value>, name: &str) -> Result<Option<String>, ToolError> {
    match str_arg(args, name)? {
        None => Ok(None),
        Some(value) if is_date(value) => Ok(Some(value.to_string())),
        Some(_) => Err(bad(name, "must be YYYY-MM-DD or RFC 3339")),
    }
}

/// An optional whole day, `YYYY-MM-DD` only: for a route that counts whole
/// days and silently ignores any other form (the scorecard's `from`/`to`,
/// whose `_parse_date` falls back to the default window on a timestamp).
pub fn day_arg(args: &Map<String, Value>, name: &str) -> Result<Option<String>, ToolError> {
    match str_arg(args, name)? {
        None => Ok(None),
        Some(value) if is_ymd_shape(value) && is_date(value) => Ok(Some(value.to_string())),
        Some(_) => Err(bad(name, "must be YYYY-MM-DD: the scorecard counts whole days")),
    }
}

/// A required date.
pub fn req_date_arg(args: &Map<String, Value>, name: &str) -> Result<String, ToolError> {
    date_arg(args, name)?.ok_or_else(|| bad(name, "is required"))
}

/// An optional `workflow` name.
pub fn workflow_arg(args: &Map<String, Value>) -> Result<Option<String>, ToolError> {
    match str_arg(args, "workflow")? {
        None => Ok(None),
        Some(value) if is_workflow(value) => Ok(Some(value.to_string())),
        Some(_) => Err(bad("workflow", "must match ^[a-z0-9-]{1,40}$")),
    }
}

/// An optional `outcome`.
pub fn outcome_arg(args: &Map<String, Value>) -> Result<Option<String>, ToolError> {
    match str_arg(args, "outcome")? {
        None => Ok(None),
        Some(value) if is_outcome(value) => Ok(Some(value.to_string())),
        Some(_) => Err(bad("outcome", "must be succeeded, failed, dead or lost")),
    }
}

/// An optional `limit` or `hours` inside the tool's stated range.
pub fn range_arg(
    args: &Map<String, Value>,
    name: &str,
    min: i64,
    max: i64,
) -> Result<Option<i64>, ToolError> {
    match int_arg(args, name)? {
        None => Ok(None),
        Some(value) if in_range(value, min, max) => Ok(Some(value)),
        Some(_) => Err(bad(name, &format!("must be an integer from {min} to {max}"))),
    }
}

/// An optional `cursor`.
pub fn cursor_arg(args: &Map<String, Value>) -> Result<Option<String>, ToolError> {
    match str_arg(args, "cursor")? {
        None => Ok(None),
        Some(value) if is_cursor(value) => Ok(Some(value.to_string())),
        Some(_) => Err(bad("cursor", "must be an RFC 3339 timestamp, a comma, then a run_id")),
    }
}

/// An optional `section`.
pub fn section_arg(args: &Map<String, Value>) -> Result<Option<String>, ToolError> {
    match str_arg(args, "section")? {
        None => Ok(None),
        Some(value) if is_section(value) => Ok(Some(value.to_string())),
        Some(_) => Err(bad("section", "must be packages, labels, terms or adrs")),
    }
}

/// A required `pool`, shape-checked (membership is the tool's, per call — see
/// `is_pool_name`).
pub fn pool_arg(args: &Map<String, Value>) -> Result<String, ToolError> {
    let value = req_str(args, "pool")?;
    if is_pool_name(value) {
        Ok(value.to_string())
    } else {
        Err(bad("pool", "must be a pool name from the scheduler's /health"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    const RUN_ID: &str = "0123456789ABCDEFGHJKMNPQTV";

    fn args(value: Value) -> Map<String, Value> {
        value.as_object().expect("object").clone()
    }

    #[test]
    fn run_id_is_26_crockford_characters() {
        assert!(is_run_id(RUN_ID));
        assert!(!is_run_id(&RUN_ID[..25]));
        assert!(!is_run_id("0123456789ABCDEFGHJKMNPQTVX"), "27 characters");
        assert!(!is_run_id("0123456789ABCDEFGHJKMNPQTI"), "I is not Crockford");
        assert!(!is_run_id("0123456789abcdefghjkmnpqtv"), "lowercase");
    }

    #[test]
    fn repo_is_owner_slash_name() {
        assert!(is_repo("owner/repo-a"));
        assert!(is_repo("a-1/x.y_z-9"));
        assert!(!is_repo("ow.ner/name"), "no dot in the owner");
        assert!(!is_repo("noslash"));
        assert!(!is_repo("owner/a/b"));
        assert!(!is_repo("owner/."));
        assert!(!is_repo("owner/.."));
        assert!(!is_repo("/name"));
        assert!(!is_repo("owner/"));
        assert!(!is_repo("owner/repo name"));
    }

    #[test]
    fn issue_and_pr_are_bounded() {
        assert!(is_issue_or_pr(1));
        assert!(is_issue_or_pr(1_000_000_000));
        assert!(!is_issue_or_pr(0));
        assert!(!is_issue_or_pr(1_000_000_001));
        assert!(!is_issue_or_pr(-3));
    }

    #[test]
    fn dates_are_ymd_or_rfc3339() {
        assert!(is_date("2026-11-28"));
        assert!(is_date("2026-11-28T10:00:00Z"));
        assert!(is_date("2026-11-28T10:00:00.123+01:00"));
        assert!(!is_date("2026-13-01"), "no thirteenth month");
        assert!(!is_date("2026-11-28 10:00"));
        assert!(!is_date("last Tuesday"));
        assert!(!is_date("2026-1-1"), "not zero-padded");
    }

    #[test]
    fn workflow_outcome_section() {
        assert!(is_workflow("ralph-v2"));
        assert!(!is_workflow("Ralph"));
        assert!(!is_workflow(""));
        assert!(is_outcome("succeeded") && is_outcome("lost"));
        assert!(!is_outcome("ok"));
        assert!(is_section("terms"));
        assert!(!is_section("everything"));
    }

    #[test]
    fn labels_are_bounded_in_count_and_charset() {
        let ok = args(json!({"labels": ["agent", "precheck-ready", "a b:c.d_e-f"]}));
        assert!(labels_arg(&ok, "labels").is_ok());
        let too_many = args(json!({"labels": ["a","b","c","d","e","f","g","h","i","j","k"]}));
        assert!(labels_arg(&too_many, "labels").is_err());
        let bad_char = args(json!({"labels": ["no<good"]}));
        assert!(labels_arg(&bad_char, "labels").is_err());
        let not_strings = args(json!({"labels": [1]}));
        assert!(labels_arg(&not_strings, "labels").is_err());
    }

    #[test]
    fn cursor_is_timestamp_comma_run_id() {
        assert!(is_cursor(&format!("2026-11-28T10:00:00Z,{RUN_ID}")));
        assert!(!is_cursor(RUN_ID), "no timestamp");
        assert!(!is_cursor(&format!("2026-11-28T10:00:00Z,{RUN_ID}x")));
        assert!(!is_cursor(&format!("last Tuesday,{RUN_ID}")));
    }

    #[test]
    fn extraction_rejects_wrong_types() {
        let a = args(json!({"limit": "twenty", "drained": "yes", "since": 5}));
        assert!(int_arg(&a, "limit").is_err());
        assert!(bool_arg(&a, "drained").is_err());
        assert!(str_arg(&a, "since").is_err());
        let a = args(json!({"limit": 2.5}));
        assert!(int_arg(&a, "limit").is_err(), "no fractions");
    }

    #[test]
    fn pool_shape() {
        assert!(is_pool_name("coders-a"));
        assert!(!is_pool_name(""));
        assert!(!is_pool_name(&"x".repeat(65)));
    }
}
