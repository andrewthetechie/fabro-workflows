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
    /// upstream's full count when known (`"total": null` otherwise). `more`
    /// says items exist beyond `items` (the tool's row cap cut, e.g.
    /// `list_runs`' limit+1 probe): the `truncated` block is then emitted even
    /// when everything fits, because the caller must learn the list continues.
    /// `next` builds the argument object of the call that continues the list
    /// from the number of items shown — the shown count decides the cursor, so
    /// it cannot be precomputed. When it is `None`, or when not even the first
    /// item fits (so no next call can continue), the `truncated` block points
    /// at the skill's raw recipe `see` instead (C8).
    pub fn list<T: Serialize>(
        key: &str,
        items: &[T],
        fixed: &[(&str, Value)],
        total: Option<usize>,
        more: bool,
        next: Option<&dyn Fn(usize) -> Value>,
        see: &str,
    ) -> String {
        Self::list_window(key, items, fixed, total, more, next, see, false)
    }

    /// [`Capped::list`] for a list in oldest-first order whose newest items
    /// matter most (`get_run_routing`'s edges: a wrong route shows at the
    /// end). A cut keeps the last whole items that fit, and drops from the
    /// front. `next` gets the shown count, as for `list`.
    pub fn list_tail<T: Serialize>(
        key: &str,
        items: &[T],
        fixed: &[(&str, Value)],
        total: Option<usize>,
        see: &str,
    ) -> String {
        Self::list_window(key, items, fixed, total, false, None, see, true)
    }

    #[allow(clippy::too_many_arguments, reason = "the private body of list and list_tail")]
    fn list_window<T: Serialize>(
        key: &str,
        items: &[T],
        fixed: &[(&str, Value)],
        total: Option<usize>,
        more: bool,
        next: Option<&dyn Fn(usize) -> Value>,
        see: &str,
        tail: bool,
    ) -> String {
        let items: Vec<String> = items.iter().map(compact).collect();
        // The n items a cut to n shows: the first n, or for a tail the last n.
        let window = |n: usize| -> &[String] {
            if tail { &items[items.len() - n..] } else { &items[..n] }
        };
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
            let items_len: usize = window(n).iter().map(String::len).sum();
            prefix.len() + items_len + n.saturating_sub(1) + 1
        };
        let render = |n: usize, truncated: Option<&str>| -> String {
            let mut out = String::with_capacity(body_len(n) + 64);
            out.push_str(&prefix);
            out.push_str(&window(n).join(","));
            out.push(']');
            if let Some(block) = truncated {
                out.push(',');
                out.push_str(block);
            }
            out.push('}');
            out
        };

        let whole = body_len(items.len()) + 1;
        if !more && whole <= RESULT_CAP {
            return render(items.len(), None);
        }
        let mut shown = items.len();
        loop {
            let next = if shown > 0 { next.map(|f| f(shown)) } else { None };
            let block = list_truncated(shown, total, next.as_ref(), see);
            let cut = body_len(shown) + block.len() + 2;
            if cut <= RESULT_CAP || shown == 0 {
                // At shown == 0 nothing fits; the block says so and the fixed
                // fields are the tool's own design budget.
                return render(shown, Some(&block));
            }
            shown -= 1;
        }
    }

    /// An object result cut to the cap: fields are dropped in `drop_order`
    /// (first name dropped first) until the rest fits, and the dropped names are
    /// listed in `"truncated": {"omitted": […], "see": …}`. When dropping every
    /// name in `drop_order` still does not fit, every remaining field is dropped
    /// too — the byte cap wins over any row cap (C8).
    pub fn object(fields: Vec<(String, Value)>, drop_order: &[&str], see: &str) -> String {
        let fields = fields.into_iter().map(|(name, value)| ObjField::Value(name, value)).collect();
        Self::object_fields(fields, drop_order, see)
    }

    /// [`Capped::object`] with nested objects: a drop-order name no top-level
    /// field carries is looked up inside the nested objects, so one order can
    /// span both levels (`get_run` drops `task_reviews`, then the summary's
    /// own `task_plans`, …). Names must be unique across the levels.
    pub fn object_fields(fields: Vec<ObjField>, drop_order: &[&str], see: &str) -> String {
        let mut fields: Vec<(String, Slot)> = fields
            .into_iter()
            .map(|field| match field {
                ObjField::Value(name, value) => (name, Slot::Plain(compact(&value))),
                ObjField::Object(name, inner) => (
                    name,
                    Slot::Nested(inner.into_iter().map(|(k, v)| (k, compact(&v))).collect()),
                ),
            })
            .collect();
        let mut omitted: Vec<String> = Vec::new();
        let render = |fields: &[(String, Slot)], omitted: &[String]| -> String {
            let mut out = String::from("{");
            for (name, slot) in fields {
                out.push_str(&compact(name));
                out.push(':');
                out.push_str(&slot.render());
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
            // A top-level field with the name, else the first nested object
            // holding it. A name neither level carries drops nothing.
            if let Some(position) = fields.iter().position(|(key, _)| key == name) {
                fields.remove(position);
                omitted.push((*name).to_string());
            } else {
                // A nested field: the first nested object holding the name
                // loses it.
                let found = fields.iter_mut().find_map(|(_, slot)| match slot {
                    Slot::Nested(inner) => inner
                        .iter()
                        .position(|(key, _)| key == name)
                        .map(|position| (inner, position)),
                    Slot::Plain(_) => None,
                });
                if let Some((inner, position)) = found {
                    inner.remove(position);
                    omitted.push((*name).to_string());
                }
            }
            let candidate = render(&fields, &omitted);
            if candidate.len() <= RESULT_CAP {
                return candidate;
            }
        }
        for (name, slot) in fields.drain(..) {
            omitted.push(name);
            if let Slot::Nested(inner) = slot {
                omitted.extend(inner.into_iter().map(|(key, _)| key));
            }
        }
        render(&[], &omitted)
    }
}

impl Capped {
    /// C8 for an object with one long text field that is *cut* rather than
    /// dropped (`get_precheck`'s evidence, task 08): the `fields` render in
    /// order, then `"<text_name>": "<text>"`. When the whole does not fit,
    /// the text is cut at the last char boundary that does and the result
    /// carries `"truncated": {"shown": <bytes kept>, "total": <bytes>, "see":
    /// see}`. At a cut of zero the block is emitted even when the fixed
    /// fields alone are over — they are the tool's own design budget, as in
    /// [`Capped::list`].
    pub fn object_cut_text(
        fields: Vec<(String, Value)>,
        text_name: &str,
        text: &str,
        see: &str,
    ) -> String {
        let head = || {
            let mut out = String::from("{");
            for (name, value) in &fields {
                out.push_str(&compact(name));
                out.push(':');
                out.push_str(&compact(value));
                out.push(',');
            }
            out.push_str(&compact(&text_name));
            out.push(':');
            out
        };
        let render = |kept: &str, truncated: Option<&str>| -> String {
            let mut out = head();
            out.push_str(&compact(&kept));
            if let Some(block) = truncated {
                out.push(',');
                out.push_str(block);
            }
            out.push('}');
            out
        };

        let whole = render(text, None);
        if whole.len() <= RESULT_CAP {
            return whole;
        }
        // The block for a given cut, and whether that cut fits. Escaping
        // makes the fitting length non-obvious, so it is found by binary
        // search over the char boundaries rather than estimated.
        let block = |shown: usize| {
            format!("\"truncated\":{}", json!({"shown": shown, "total": text.len(), "see": see}))
        };
        let fits = |shown: usize| render(&text[..shown], Some(&block(shown))).len() <= RESULT_CAP;
        let mut lo = 0usize;
        let mut hi = text.len(); // with the block added, this does not fit
        while lo < hi {
            // Floor, so `mid < hi` always: with `hi - lo == 1` there is no
            // index left between them and `lo` is the answer (`hi` never
            // fits — the block only adds bytes to the whole that didn't).
            let mut mid = lo + (hi - lo) / 2;
            while !text.is_char_boundary(mid) {
                mid -= 1; // `lo` is always a boundary, so this stops at `lo`
            }
            if mid == lo {
                break;
            }
            if fits(mid) {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        render(&text[..lo], Some(&block(lo)))
    }
}

/// One field of a [`Capped::object_fields`] result: a plain value, or a nested
/// object whose own fields the same drop order can name.
pub enum ObjField {
    Value(String, Value),
    Object(String, Vec<(String, Value)>),
}

/// A field's already-compacted value, or a nested object's compacted fields.
enum Slot {
    Plain(String),
    Nested(Vec<(String, String)>),
}

impl Slot {
    fn render(&self) -> String {
        match self {
            Slot::Plain(text) => text.clone(),
            Slot::Nested(inner) => {
                let mut out = String::from("{");
                for (name, value) in inner {
                    out.push_str(&compact(name));
                    out.push(':');
                    out.push_str(value);
                    out.push(',');
                }
                if !inner.is_empty() {
                    out.pop();
                }
                out.push('}');
                out
            }
        }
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
        Capped::list("runs", &["x".repeat(pad)], &[], None, false, None, "raw-recipe")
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
        let next_fn = |_: usize| next.clone();
        let out = Capped::list("runs", &items, &[("coverage", json!("the sentence"))], Some(40), false, Some(&next_fn), "raw-recipe");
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
        let empty = |_: usize| json!({});
        let with_one_more = Capped::list("runs", &items[..shown + 1], &[("coverage", json!("the sentence"))], Some(40), false, Some(&empty), "raw-recipe");
        let again = serde_json::from_str::<Value>(&with_one_more).expect("valid JSON");
        assert_eq!(again["truncated"]["shown"].as_u64().expect("shown") as usize, shown);
    }

    #[test]
    fn a_tail_list_keeps_the_last_whole_items_that_fit() {
        let items: Vec<String> = (0..9).map(|i| format!("{i}{}", "x".repeat(999))).collect();
        let out = Capped::list_tail("edges", &items, &[("total_edges", json!(9))], Some(9), "raw-recipe");
        assert!(out.len() <= RESULT_CAP);
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        let shown = value["truncated"]["shown"].as_u64().expect("shown") as usize;
        assert!(shown > 0 && shown < 9, "cut, not emptied: {shown}");
        let edges = value["edges"].as_array().expect("array");
        assert_eq!(edges.len(), shown);
        assert_eq!(edges[shown - 1], json!(items[8]), "the newest item is kept");
        assert_eq!(edges[0], json!(items[9 - shown]), "the oldest are dropped");
        assert_eq!(value["truncated"]["see"], json!("raw-recipe"));
    }

    #[test]
    fn the_next_arguments_come_from_the_shown_count() {
        // The cursor of a cut page must name the last *shown* item, so `next`
        // is a function of the shown count, never a precomputed value.
        let items: Vec<String> = (0..9).map(|i| format!("{i}{}", "x".repeat(999))).collect();
        let next = |shown: usize| json!({"cursor": format!("after item {shown}")});
        let out = Capped::list("runs", &items, &[], None, false, Some(&next), "raw-recipe");
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        let shown = value["truncated"]["shown"].as_u64().expect("shown");
        assert!(shown > 0 && shown < 9);
        assert_eq!(value["truncated"]["next"]["cursor"], json!(format!("after item {shown}")));
    }

    #[test]
    fn a_row_cap_cut_is_truncated_even_when_the_bytes_fit() {
        // `more`: the tool's row cap cut the list (list_runs' limit+1 probe),
        // so the truncated block appears although nothing was byte-cut.
        let next = |shown: usize| json!({"cursor": format!("row {shown}")});
        let out = Capped::list("runs", &["a", "b"], &[], None, true, Some(&next), "raw-recipe");
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert_eq!(value["runs"], json!(["a", "b"]));
        assert_eq!(value["truncated"]["shown"], json!(2));
        assert_eq!(value["truncated"]["next"]["cursor"], json!("row 2"));
        // The block itself is inside the cap.
        assert!(out.len() <= RESULT_CAP);
    }

    #[test]
    fn a_first_item_over_the_cap_points_at_see() {
        let big = "x".repeat(9000);
        let next = |_: usize| json!({"cursor": "c"});
        let out = Capped::list("runs", &[big], &[], None, false, Some(&next), "raw-recipe");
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
    fn one_drop_order_spans_a_nested_object() {
        // get_run's order: a top-level field first, then the summary's own
        // fields, each dropped by its bare name.
        let fields = vec![
            ObjField::Value("source".to_string(), json!("run_history")),
            ObjField::Object(
                "summary".to_string(),
                vec![
                    ("status".to_string(), json!("ok")),
                    ("task_plans".to_string(), json!("p".repeat(5000))),
                    ("refute".to_string(), json!("r".repeat(4000))),
                ],
            ),
            ObjField::Value("task_reviews".to_string(), json!("t".repeat(2000))),
        ];
        let out = Capped::object_fields(
            fields,
            &["task_reviews", "task_plans", "refute"],
            "raw-recipe",
        );
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        // Dropping task_reviews (2 kB) leaves ~9 kB — still over — so
        // task_plans goes too and the rest fits.
        assert_eq!(value["truncated"]["omitted"], json!(["task_reviews", "task_plans"]));
        assert_eq!(value["source"], json!("run_history"));
        assert_eq!(value["summary"]["status"], json!("ok"));
        assert_eq!(value["summary"]["refute"], json!("r".repeat(4000)));
        assert!(value["summary"].get("task_plans").is_none());
        assert!(value.get("task_reviews").is_none());
    }

    #[test]
    fn a_nested_object_with_every_field_dropped_renders_empty() {
        let fields = vec![
            ObjField::Value("keep".to_string(), json!("k".repeat(9000))),
            ObjField::Object(
                "summary".to_string(),
                vec![("a".to_string(), json!("x".repeat(100)))],
            ),
        ];
        let out = Capped::object_fields(fields, &["a", "keep"], "raw-recipe");
        assert!(out.len() <= RESULT_CAP);
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        // Dropping the nested `a` leaves the 9 kB `keep`, so `keep` goes too.
        assert_eq!(value["truncated"]["omitted"], json!(["a", "keep"]));
        let fields = vec![ObjField::Object("summary".to_string(), Vec::new())];
        let out = Capped::object_fields(fields, &[], "raw-recipe");
        assert_eq!(out, "{\"summary\":{}}");
    }

    #[test]
    fn a_text_field_is_cut_at_the_last_boundary_that_fits() {
        let fields = vec![("verdict".to_string(), json!("ready"))];
        // Fits whole: no truncated block.
        let out = Capped::object_cut_text(fields.clone(), "evidence", "short text", "raw-recipe");
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert_eq!(value["evidence"], json!("short text"));
        assert!(value.get("truncated").is_none());

        // Over the cap: the text is a prefix, the block counts the bytes.
        let text = "x".repeat(9000);
        let out = Capped::object_cut_text(fields.clone(), "evidence", &text, "raw-recipe");
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        let kept = value["evidence"].as_str().expect("a string");
        assert!(!kept.is_empty() && text.starts_with(kept), "a prefix of the text");
        assert_eq!(value["truncated"]["shown"], json!(kept.len()));
        assert_eq!(value["truncated"]["total"], json!(9000));
        assert_eq!(value["truncated"]["see"], json!("raw-recipe"));
        assert_eq!(value["verdict"], json!("ready"));

        // A multi-byte character at the cut survives whole.
        let text = "\u{e9}".repeat(9000);
        let out = Capped::object_cut_text(fields.clone(), "evidence", &text, "raw-recipe");
        assert!(out.len() <= RESULT_CAP);
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        let kept = value["evidence"].as_str().expect("a string");
        assert!(kept.chars().all(|c| c == '\u{e9}'), "char-boundary cut");

        // A text that escapes heavily still converges under the cap.
        let text = "\"\n".repeat(9000);
        let out = Capped::object_cut_text(fields, "evidence", &text, "raw-recipe");
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert!(value["truncated"]["shown"].as_u64().expect("shown") > 0);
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
