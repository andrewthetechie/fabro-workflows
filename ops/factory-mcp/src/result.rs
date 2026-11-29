//! C8 (the 8192-byte cap and its `truncated` block) and C9 (the one error type).
//!
//! One result is one text content item holding compact JSON, at most
//! [`RESULT_CAP`] bytes. [`Capped`] is the one helper that owns the cap: each
//! tool hands it its items or its fields in priority order, and no tool measures
//! bytes itself. A field the upstream did not send is absent or `null` in a
//! result, never `0`, `false` or `""` (C8) — that rule binds the tools, and the
//! helper never invents a value.

use rmcp::model::{CallToolResult, ContentBlock};
use serde::Serialize;
use serde_json::{Value, json};

/// C8: the byte cap on one result's text.
pub const RESULT_CAP: usize = 8192;

/// The five C9 error codes.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Code {
    NotFound,
    BadArgument,
    Conflict,
    UpstreamUnavailable,
    ReadOnly,
}

impl Code {
    pub fn as_str(self) -> &'static str {
        match self {
            Code::NotFound => "not_found",
            Code::BadArgument => "bad_argument",
            Code::Conflict => "conflict",
            Code::UpstreamUnavailable => "upstream_unavailable",
            Code::ReadOnly => "read_only",
        }
    }
}

/// C9: a tool failure. It becomes an `is_error` tool result holding
/// `{"error":"<code>","message":"<one sentence that names the fix>"}` — never a
/// JSON-RPC error, because a protocol error ends the client's session.
#[derive(Clone, Debug)]
pub struct ToolError {
    pub code: Code,
    pub message: String,
}

impl ToolError {
    pub fn new(code: Code, message: impl Into<String>) -> Self {
        Self { code, message: message.into() }
    }

    pub fn not_found(message: impl Into<String>) -> Self {
        Self::new(Code::NotFound, message)
    }

    pub fn bad_argument(message: impl Into<String>) -> Self {
        Self::new(Code::BadArgument, message)
    }

    pub fn conflict(message: impl Into<String>) -> Self {
        Self::new(Code::Conflict, message)
    }

    pub fn upstream_unavailable(message: impl Into<String>) -> Self {
        Self::new(Code::UpstreamUnavailable, message)
    }

    pub fn read_only(message: impl Into<String>) -> Self {
        Self::new(Code::ReadOnly, message)
    }

    /// The C9 error object as compact JSON text.
    pub fn text(&self) -> String {
        json!({"error": self.code.as_str(), "message": self.message}).to_string()
    }

    /// The error as an `is_error` tool result.
    pub fn result(&self) -> CallToolResult {
        CallToolResult::error(vec![ContentBlock::text(self.text())])
    }
}

/// A successful tool result: one text item of compact JSON.
pub fn ok(text: String) -> CallToolResult {
    CallToolResult::success(vec![ContentBlock::text(text)])
}

fn compact<T: Serialize>(value: &T) -> String {
    serde_json::to_string(value).expect("result values serialize")
}

/// C8: the one cap helper. See the module docs.
pub struct Capped;

impl Capped {
    /// A list result: `{<fixed fields>…, "<key>": [<items>…]}` cut at the last
    /// whole item that fits.
    ///
    /// `fixed` are the fields before the array (e.g. `coverage`). `total` is the
    /// upstream's full count when known (`"total": null` otherwise). `next` is
    /// the argument object of the call that continues the list; when it is
    /// `None`, or when not even the first item fits (so no next call can
    /// continue), the `truncated` block points at the skill's raw recipe `see`
    /// instead (C8).
    pub fn list<T: Serialize>(
        key: &str,
        items: &[T],
        fixed: &[(&str, Value)],
        total: Option<usize>,
        next: Option<Value>,
        see: &str,
    ) -> String {
        let items: Vec<String> = items.iter().map(compact).collect();
        let mut prefix = String::from("{");
        for (name, value) in fixed {
            prefix.push_str(&compact(name));
            prefix.push(':');
            prefix.push_str(&compact(value));
            prefix.push(',');
        }
        prefix.push_str(&compact(&key));
        prefix.push_str(":[");

        // Bytes of "{fixed…, "key":[<n items>]}" — commas between items only.
        let body_len = |n: usize| -> usize {
            let items_len: usize = items[..n].iter().map(String::len).sum();
            prefix.len() + items_len + n.saturating_sub(1) + 1
        };
        let render = |n: usize, truncated: Option<&str>| -> String {
            let mut out = String::with_capacity(body_len(n) + 64);
            out.push_str(&prefix);
            out.push_str(&items[..n].join(","));
            out.push(']');
            if let Some(block) = truncated {
                out.push(',');
                out.push_str(block);
            }
            out.push('}');
            out
        };

        let whole = body_len(items.len()) + 1;
        if whole <= RESULT_CAP {
            return render(items.len(), None);
        }
        let mut shown = items.len();
        loop {
            shown = shown.saturating_sub(1);
            let next = if shown > 0 { next.as_ref() } else { None };
            let block = list_truncated(shown, total, next, see);
            let cut = body_len(shown) + block.len() + 2;
            if cut <= RESULT_CAP || shown == 0 {
                // At shown == 0 nothing fits; the block says so and the fixed
                // fields are the tool's own design budget.
                return render(shown, Some(&block));
            }
        }
    }

    /// An object result cut to the cap: fields are dropped in `drop_order`
    /// (first name dropped first) until the rest fits, and the dropped names are
    /// listed in `"truncated": {"omitted": […], "see": …}`. When dropping every
    /// name in `drop_order` still does not fit, every remaining field is dropped
    /// too — the byte cap wins over any row cap (C8).
    pub fn object(fields: Vec<(String, Value)>, drop_order: &[&str], see: &str) -> String {
        let mut fields: Vec<(String, String)> =
            fields.into_iter().map(|(name, value)| (name, compact(&value))).collect();
        let mut omitted: Vec<String> = Vec::new();
        let render = |fields: &[(String, String)], omitted: &[String]| -> String {
            let mut out = String::from("{");
            for (name, value) in fields {
                out.push_str(&compact(name));
                out.push(':');
                out.push_str(value);
                out.push(',');
            }
            if !omitted.is_empty() {
                out.push_str(&object_truncated(omitted, see));
            } else if !fields.is_empty() {
                out.pop();
            }
            out.push('}');
            out
        };

        let whole = render(&fields, &[]);
        if whole.len() <= RESULT_CAP {
            return whole;
        }
        for name in drop_order {
            if let Some(position) = fields.iter().position(|(key, _)| key == name) {
                fields.remove(position);
                omitted.push((*name).to_string());
            }
            let candidate = render(&fields, &omitted);
            if candidate.len() <= RESULT_CAP {
                return candidate;
            }
        }
        for (name, _) in fields.drain(..) {
            omitted.push(name);
        }
        render(&[], &omitted)
    }
}

/// The `truncated` member of a cut list (C8): `next` when a next call can
/// continue the list, `see` when none can.
fn list_truncated(shown: usize, total: Option<usize>, next: Option<&Value>, see: &str) -> String {
    let inner = match next {
        Some(args) => json!({"shown": shown, "total": total, "next": args}),
        None => json!({"shown": shown, "total": total, "see": see}),
    };
    format!("\"truncated\":{inner}")
}

/// The `truncated` member of a cut object (C8).
fn object_truncated(omitted: &[String], see: &str) -> String {
    format!("\"truncated\":{}", json!({"omitted": omitted, "see": see}))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// One list whose full result is exactly `target` bytes: a single string
    /// item padded to size. `{"runs":["…"]}` with an empty item is 13 bytes.
    fn list_of(target: usize) -> String {
        let pad = target - 13;
        Capped::list("runs", &["x".repeat(pad)], &[], None, None, "raw-recipe")
    }

    #[test]
    fn a_result_at_8191_and_8192_bytes_is_untouched() {
        for target in [8191, 8192] {
            let out = list_of(target);
            assert_eq!(out.len(), target);
            assert!(!out.contains("truncated"), "{target} bytes fits whole");
        }
    }

    #[test]
    fn a_result_at_8193_bytes_is_cut() {
        let out = list_of(8193);
        assert!(out.len() <= RESULT_CAP);
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert_eq!(value["runs"], json!([]), "the one oversized item was cut");
        assert_eq!(value["truncated"]["shown"], json!(0));
        assert_eq!(value["truncated"]["total"], json!(null));
        assert_eq!(value["truncated"]["see"], json!("raw-recipe"));
        assert!(value["truncated"].get("next").is_none(), "no next call can continue");
    }

    #[test]
    fn a_list_is_cut_at_the_last_whole_item_that_fits() {
        let items: Vec<String> = (0..9).map(|i| format!("{i}{}", "x".repeat(999))).collect();
        let next = json!({"since": "2026-11-01", "cursor": "…"});
        let out = Capped::list("runs", &items, &[("coverage", json!("the sentence"))], Some(40), Some(next.clone()), "raw-recipe");
        assert!(out.len() <= RESULT_CAP);
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        let shown = value["truncated"]["shown"].as_u64().expect("shown") as usize;
        assert!(shown > 0 && shown < 9, "cut, not emptied: {shown}");
        assert_eq!(value["runs"].as_array().expect("array").len(), shown);
        assert_eq!(value["runs"][0], json!(items[0]), "whole items only");
        assert_eq!(value["truncated"]["total"], json!(40));
        assert_eq!(value["truncated"]["next"], next);
        assert_eq!(value["coverage"], json!("the sentence"));
        // One more item would not have fit.
        let with_one_more = Capped::list("runs", &items[..shown + 1], &[("coverage", json!("the sentence"))], Some(40), Some(json!({})), "raw-recipe");
        let again = serde_json::from_str::<Value>(&with_one_more).expect("valid JSON");
        assert_eq!(again["truncated"]["shown"].as_u64().expect("shown") as usize, shown);
    }

    #[test]
    fn a_first_item_over_the_cap_points_at_see() {
        let big = "x".repeat(9000);
        let out = Capped::list("runs", &[big], &[], None, Some(json!({"cursor": "c"})), "raw-recipe");
        assert!(out.len() <= RESULT_CAP);
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert_eq!(value["truncated"]["shown"], json!(0));
        assert_eq!(value["truncated"]["see"], json!("raw-recipe"));
        assert!(value["truncated"].get("next").is_none());
    }

    #[test]
    fn an_object_drops_two_fields_in_order() {
        // Dropping `first` alone still leaves `second` + `note` over the cap;
        // dropping `second` too makes it fit.
        let fields = vec![
            ("id".to_string(), json!("0123")),
            ("first".to_string(), json!("x".repeat(1000))),
            ("second".to_string(), json!("y".repeat(4000))),
            ("note".to_string(), json!("n".repeat(5000))),
        ];
        let out = Capped::object(fields, &["first", "second", "note"], "raw-recipe");
        assert!(out.len() <= RESULT_CAP);
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert_eq!(value["truncated"]["omitted"], json!(["first", "second"]));
        assert_eq!(value["truncated"]["see"], json!("raw-recipe"));
        assert_eq!(value["id"], json!("0123"));
        assert_eq!(value["note"], json!("n".repeat(5000)));
    }

    #[test]
    fn an_object_that_fits_keeps_every_field() {
        let fields = vec![
            ("a".to_string(), json!(1)),
            ("b".to_string(), json!(null)),
        ];
        let out = Capped::object(fields, &["a", "b"], "raw-recipe");
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert_eq!(value, json!({"a": 1, "b": null}), "null is kept, never zeroed");
    }

    #[test]
    fn the_cap_wins_when_the_drop_order_runs_out() {
        let fields = vec![
            ("keep".to_string(), json!("x".repeat(9000))),
            ("drop".to_string(), json!(1)),
        ];
        let out = Capped::object(fields, &["drop"], "raw-recipe");
        assert!(out.len() <= RESULT_CAP);
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert_eq!(value["truncated"]["omitted"], json!(["drop", "keep"]));
    }

    #[test]
    fn an_error_result_is_is_error_with_the_c9_shape() {
        let error = ToolError::bad_argument("run_id: must be 26 Crockford base32 characters");
        let result = error.result();
        assert_eq!(result.is_error, Some(true));
        let text = error.text();
        let value: Value = serde_json::from_str(&text).expect("valid JSON");
        assert_eq!(value["error"], json!("bad_argument"));
        assert_eq!(value["message"], json!("run_id: must be 26 Crockford base32 characters"));
        for code in [
            Code::NotFound,
            Code::BadArgument,
            Code::Conflict,
            Code::UpstreamUnavailable,
            Code::ReadOnly,
        ] {
            assert!(matches!(
                code.as_str(),
                "not_found" | "bad_argument" | "conflict" | "upstream_unavailable" | "read_only"
            ));
        }
    }
}
