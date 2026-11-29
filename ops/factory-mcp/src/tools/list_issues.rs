//! `list_issues` (C10): one repository's issues from GitHub, with the factory
//! labels read out — Split parent, Held issue, precheck label — plus the
//! repository's open held counts. Pull requests are dropped: the issues
//! endpoint lists them beside the issues, told apart by their `pull_request`
//! key. `held` is the glossary's **Held issue**: `agent-held` is a child,
//! `agent-remainder` a remainder (O10). `held_count` counts the repository's
//! open issues from two search calls, never this page's.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::{Capped, ToolError};
use crate::upstream::github::{
    Github, GithubApi, ROUTE_ISSUES, ROUTE_SEARCH, IssueRow, parse_issue_rows, parse_search_count,
};
use crate::upstream::unexpected_status;

pub const NAME: &str = "list_issues";

/// The C8 `see` for a result the cap cut: the tool has no page or cursor
/// input, so no next call can continue the list and the skill's raw recipe
/// is the way on (task 10 names the heading).
const SEE: &str = "the raw issue list recipe";

/// C10: the title is cut to 100 characters.
const TITLE_CHARS: usize = 100;

const DEFAULT_LIMIT: i64 = 30;

/// The page asked of GitHub, whatever `limit` is: the issues route lists pull
/// requests too, and on a factory repository there is about one PR per
/// issue, so asking for `limit` rows and dropping the PRs would come up short
/// with nothing to say so.
const GITHUB_PAGE: usize = 100;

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

pub async fn call(config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    // C6: every input is checked before any URL is built.
    let repo = inputs::req_repo_arg(args, "repo")?;
    let labels = inputs::labels_arg(args, "labels")?;
    let state = match inputs::str_arg(args, "state")? {
        None => "open".to_string(),
        Some(state @ ("open" | "closed" | "all")) => state.to_string(),
        Some(_) => return Err(inputs::bad("state", "must be open, closed or all")),
    };
    let limit = inputs::range_arg(args, "limit", 1, 50)?.unwrap_or(DEFAULT_LIMIT);
    let api = Github::new(&config.github_token);
    // C4: every upstream call runs in spawn_blocking.
    tokio::task::spawn_blocking(move || run(&api, &repo, labels.as_deref(), &state, limit))
        .await
        .expect("the list_issues blocking task")
}

/// The tool's whole behaviour against any [`GithubApi`], so the tests drive
/// it with a stub serving the fixture files.
fn run<G: GithubApi>(
    api: &G,
    repo: &str,
    labels: Option<&[String]>,
    state: &str,
    limit: i64,
) -> Result<String, ToolError> {
    let mut query: Vec<(&str, String)> =
        vec![("state", state.to_string()), ("per_page", GITHUB_PAGE.to_string())];
    if let Some(labels) = labels.filter(|labels| !labels.is_empty()) {
        // GitHub's `labels` parameter is one comma-separated value.
        query.push(("labels", labels.join(",")));
    }
    let (status, body) = api.issues(repo, &query).map_err(|error| error.tool_error())?;
    if status == 404 {
        return Err(ToolError::not_found(format!(
            "{repo} was not found on GitHub; check the owner/name"
        )));
    }
    if status != 200 {
        return Err(unexpected_status(ROUTE_ISSUES, status, &body));
    }
    let rows = parse_issue_rows(&body).map_err(|error| error.tool_error())?;
    let mut items: Vec<Value> =
        rows.iter().filter(|row| row.pull_request.is_none()).map(issue_item).collect();
    // More issues exist past this answer when the page held more than `limit`
    // of them, or when GitHub's page was full (the next page may hold more).
    // The tool has no page input, so the `truncated` block names the recipe.
    let limit = usize::try_from(limit).unwrap_or(usize::MAX);
    let more = items.len() > limit || rows.len() == GITHUB_PAGE;
    items.truncate(limit);

    Ok(Capped::list(
        "issues",
        &items,
        &[("held_count", held_count(api, repo)?)],
        None,
        more,
        None,
        SEE,
    ))
}

/// One item of the result (C10). `held` and `precheck` are `null`, never
/// absent or fabricated, when no label says otherwise (C8).
fn issue_item(row: &IssueRow) -> Value {
    let names: Vec<&str> = row.labels.iter().map(|label| label.name.as_str()).collect();
    let held = if names.contains(&"agent-held") {
        json!("child")
    } else if names.contains(&"agent-remainder") {
        json!("remainder")
    } else {
        Value::Null
    };
    let precheck =
        names.iter().find(|name| name.starts_with("precheck-")).map_or(Value::Null, |name| {
            json!(name)
        });
    json!({
        "number": row.number,
        "title": row.title.chars().take(TITLE_CHARS).collect::<String>(),
        "labels": names,
        "split_parent": names.contains(&"agent-split"),
        "held": held,
        "precheck": precheck,
    })
}

/// C10's `held_count`: the repository's open held issues by kind, from two
/// search calls — never a count of this page.
fn held_count<G: GithubApi>(api: &G, repo: &str) -> Result<Value, ToolError> {
    let child = search_total(api, &format!("repo:{repo} is:issue is:open label:agent-held"))?;
    let remainder =
        search_total(api, &format!("repo:{repo} is:issue is:open label:agent-remainder"))?;
    Ok(json!({"child": child, "remainder": remainder}))
}

fn search_total<G: GithubApi>(api: &G, q: &str) -> Result<i64, ToolError> {
    let (status, body) = api.search(&[("q", q.to_string())]).map_err(|error| error.tool_error())?;
    if status != 200 {
        return Err(unexpected_status(ROUTE_SEARCH, status, &body));
    }
    Ok(parse_search_count(&body).map_err(|error| error.tool_error())?.total_count)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::result::RESULT_CAP;
    use crate::upstream::UpstreamError;

    const ISSUES: &str = include_str!("../../tests/fixtures/github/issues-list.json");
    const SEARCH_HELD: &str = include_str!("../../tests/fixtures/github/search-count.json");

    /// The stub the tool is tested against: the recorded issues list, and the
    /// recorded search count for the `agent-held` query with a zeroed copy
    /// for `agent-remainder`. No test reaches the network.
    struct Stub {
        issues: (u16, String),
        searches: std::cell::RefCell<Vec<String>>,
        issues_queries: std::cell::RefCell<Vec<Vec<(String, String)>>>,
    }

    impl Stub {
        fn ok() -> Self {
            Self {
                issues: (200, ISSUES.to_string()),
                searches: std::cell::RefCell::new(Vec::new()),
                issues_queries: std::cell::RefCell::new(Vec::new()),
            }
        }
    }

    impl GithubApi for Stub {
        fn issues(
            &self,
            _repo: &str,
            query: &[(&str, String)],
        ) -> Result<(u16, String), UpstreamError> {
            self.issues_queries.borrow_mut().push(
                query.iter().map(|(k, v)| (k.to_string(), v.clone())).collect(),
            );
            Ok(self.issues.clone())
        }

        fn issue(&self, _: &str, _: i64) -> Result<(u16, String), UpstreamError> {
            unreachable!("list_issues never reads one issue")
        }

        fn comments(&self, _: &str, _: i64, _: u32) -> Result<(u16, String), UpstreamError> {
            unreachable!("list_issues never reads comments")
        }

        fn search(&self, query: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            let q = query
                .iter()
                .find(|(name, _)| *name == "q")
                .map(|(_, value)| value.clone())
                .expect("a q pair");
            self.searches.borrow_mut().push(q.clone());
            if q.contains("label:agent-remainder") {
                let mut count: Value = serde_json::from_str(SEARCH_HELD).expect("fixture");
                count["total_count"] = json!(0);
                count["items"] = json!([]);
                Ok((200, count.to_string()))
            } else {
                Ok((200, SEARCH_HELD.to_string()))
            }
        }
    }

    fn call_ok(stub: &Stub, labels: Option<&[String]>, state: &str, limit: i64) -> Value {
        let out = run(stub, "owner/repo-a", labels, state, limit).expect("a result, not an error");
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        serde_json::from_str(&out).expect("valid JSON")
    }

    /// C10's flags, each on the recorded item that carries it: the pull
    /// request is dropped, the held issue reads `child`, the remainder
    /// `remainder`, the split parent `split_parent`, and the precheck label
    /// comes through; everything else is `null` or `false`, never fabricated.
    #[test]
    fn each_flag_is_read_from_the_recorded_items() {
        let value = call_ok(&Stub::ok(), None, "open", 30);
        let issues = value["issues"].as_array().expect("issues");
        assert_eq!(issues.len(), 4, "the pull request (#306) is dropped");
        assert!(issues.iter().all(|issue| issue["number"] != json!(306)));

        let held = issues.iter().find(|i| i["number"] == json!(304)).expect("the held issue");
        assert_eq!(held["held"], json!("child"));
        assert_eq!(held["split_parent"], json!(false));
        assert_eq!(held["precheck"], json!(null));
        assert_eq!(held["title"], json!("Title B"));

        let remainder = issues.iter().find(|i| i["number"] == json!(301)).expect("the remainder");
        assert_eq!(remainder["held"], json!("remainder"));

        let split = issues.iter().find(|i| i["number"] == json!(283)).expect("the split parent");
        assert_eq!(split["split_parent"], json!(true));
        assert_eq!(split["held"], json!(null));

        let prechecked = issues.iter().find(|i| i["number"] == json!(36)).expect("the prechecked");
        assert_eq!(prechecked["precheck"], json!("precheck-blocked"));
        assert_eq!(prechecked["held"], json!(null));
        assert_eq!(
            prechecked["labels"],
            json!(["enhancement", "agent", "precheck-blocked"]),
            "the labels pass through"
        );

        // C10's item is exactly these six keys: a seventh, or one lost, is a
        // contract change, not a detail.
        for issue in issues {
            let mut keys: Vec<&str> = issue
                .as_object()
                .expect("an object")
                .keys()
                .map(String::as_str)
                .collect();
            keys.sort_unstable();
            assert_eq!(
                keys,
                ["held", "labels", "number", "precheck", "split_parent", "title"],
                "C10's item keys"
            );
        }
    }

    /// C10: `held_count` comes from the two search calls' `total_count` —
    /// the repository's open issues, not this page.
    #[test]
    fn held_count_comes_from_the_two_searches() {
        let stub = Stub::ok();
        let value = call_ok(&stub, None, "open", 30);
        assert_eq!(value["held_count"], json!({"child": 16, "remainder": 0}));
        assert_eq!(
            *stub.searches.borrow(),
            [
                "repo:owner/repo-a is:issue is:open label:agent-held",
                "repo:owner/repo-a is:issue is:open label:agent-remainder"
            ],
            "the C10 queries, verbatim"
        );
    }

    /// The `labels` argument reaches GitHub as one comma-separated value,
    /// with the state and the page size beside it; the defaults are open/30.
    #[test]
    fn labels_are_joined_comma_separated() {
        let stub = Stub::ok();
        let labels = vec!["agent".to_string(), "precheck-ready".to_string()];
        call_ok(&stub, Some(&labels), "all", 5);
        let queries = stub.issues_queries.borrow();
        assert_eq!(
            queries[0],
            [
                ("state".to_string(), "all".to_string()),
                ("per_page".to_string(), "100".to_string()),
                ("labels".to_string(), "agent,precheck-ready".to_string()),
            ]
        );

        let stub = Stub::ok();
        call_ok(&stub, None, "open", 30);
        let queries = stub.issues_queries.borrow();
        assert!(
            queries[0].iter().all(|(name, _)| name != "labels"),
            "no labels pair without the argument: {:?}",
            queries[0]
        );
    }

    /// `limit` counts issues, after the PRs are dropped: GitHub is asked
    /// for a full page, and a cut says so.
    #[test]
    fn limit_counts_issues_not_rows_and_a_cut_says_so() {
        let stub = Stub::ok();
        let value = call_ok(&stub, None, "all", 2);
        assert_eq!(value["issues"].as_array().expect("issues").len(), 2);
        assert_eq!(value["truncated"]["shown"], json!(2));
        assert_eq!(value["truncated"]["see"], json!(SEE));

        let whole = call_ok(&Stub::ok(), None, "all", 30);
        assert_eq!(whole["issues"].as_array().expect("issues").len(), 4, "the PR is dropped");
        assert!(whole.get("truncated").is_none(), "a short page is the whole list");
    }

    /// C10: a title is cut to 100 characters.
    #[test]
    fn a_title_is_cut_to_100_characters() {
        let mut rows: Value = serde_json::from_str(ISSUES).expect("fixture");
        rows[1]["title"] = json!("t".repeat(150));
        let stub = Stub { issues: (200, rows.to_string()), ..Stub::ok() };
        let value = call_ok(&stub, None, "open", 30);
        let issues = value["issues"].as_array().expect("issues");
        let cut = issues[0]["title"].as_str().expect("title");
        assert_eq!(cut.chars().count(), 100);
    }

    #[test]
    fn a_404_is_not_found_and_names_the_repo() {
        let stub = Stub { issues: (404, r#"{"message":"Not Found"}"#.to_string()), ..Stub::ok() };
        let error = run(&stub, "owner/repo-a", None, "open", 30).expect_err("a 404");
        assert_eq!(error.code.as_str(), "not_found");
        assert!(error.message.contains("owner/repo-a"), "{}", error.message);
    }

    #[test]
    fn a_missing_read_field_names_route_and_field() {
        let mut rows: Value = serde_json::from_str(ISSUES).expect("fixture");
        rows[0].as_object_mut().expect("object").remove("labels");
        let stub = Stub { issues: (200, rows.to_string()), ..Stub::ok() };
        let error = run(&stub, "owner/repo-a", None, "open", 30).expect_err("labels is read");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("labels"), "{}", error.message);
        assert!(error.message.contains("GET /repos/{repo}/issues"), "{}", error.message);
    }

    #[test]
    fn a_search_failure_names_the_search_route() {
        struct SearchDown;
        impl GithubApi for SearchDown {
            fn issues(&self, _: &str, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
                Ok((200, ISSUES.to_string()))
            }
            fn issue(&self, _: &str, _: i64) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
            fn comments(&self, _: &str, _: i64, _: u32) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
            fn search(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
                Ok((403, r#"{"message":"API rate limit exceeded"}"#.to_string()))
            }
        }
        let error = run(&SearchDown, "owner/repo-a", None, "open", 30).expect_err("search down");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("GET /search/issues"), "{}", error.message);
        assert!(error.message.contains("403"), "{}", error.message);
    }

    /// C8: a page that does not fit is cut at the last whole item, with `see`
    /// — the tool has no page input, so no next call can continue the list.
    #[test]
    fn a_page_over_the_cap_is_cut_with_see() {
        let big: Vec<Value> = (0..50)
            .map(|n| {
                let labels: Vec<Value> =
                    (0..40).map(|_| json!({"name": "x".repeat(50)})).collect();
                json!({"number": n, "title": "t", "labels": labels, "state": "open"})
            })
            .collect();
        let stub = Stub { issues: (200, json!(big).to_string()), ..Stub::ok() };
        let value = call_ok(&stub, None, "open", 50);
        let issues = value["issues"].as_array().expect("issues");
        assert!(!issues.is_empty() && issues.len() < 50, "cut: {}", issues.len());
        assert_eq!(value["truncated"]["shown"], json!(issues.len()));
        assert_eq!(value["truncated"]["see"], json!(SEE));
        assert!(value["truncated"].get("next").is_none(), "no next call can continue");
    }
}
