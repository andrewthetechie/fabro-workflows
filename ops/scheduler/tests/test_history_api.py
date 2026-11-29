"""factory-mcp task 01: the `/api/history` filters (C1) and `/api/history/{run_id}` (C2).

C1's filters are machine-facing, so unlike `sort`/`dir`/`limit` (which forgive a
typo for the operator's page) a bad value is a 400 naming the parameter. The
cursor is the `(finished_at, run_id)` key of the last row already seen, legal
only with the default sort, and must walk a table in either direction without
skipping or repeating a row -- including across a `finished_at` tie.

The file also holds the fixture writer (C13): with `FACTORY_MCP_FIXTURES=1` it
writes the three task-01 shapes, from this test client's own responses and
synthetic `owner/repo-*` data, into `ops/factory-mcp/tests/fixtures/scheduler/`.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fabro_scheduler.app import build_app
from fabro_scheduler.config import load_config
from fabro_scheduler.github import Issue
from fabro_scheduler.store import RunOutcome, Store
from fabro_scheduler.summary import RefuteVerdict, RunSummary, StageStat, TaskReview

DISPATCHED = datetime(2026, 9, 20, 12, 0, tzinfo=UTC)
REPO_A = "o/repo-a"
REPO_B = "o/repo-b"

# 26 Crockford base32 characters, as fabro's run ids are (C2's route validates).
RUN_A = "01J9Z8Y7X6W5V4T3S2R1Q0P9N0"
RUN_B = "01J9Z8Y7X6W5V4T3S2R1Q0P9N1"
RUN_C = "01J9Z8Y7X6W5V4T3S2R1Q0P9N2"


@pytest.fixture
def config(tmp_path):
    path = tmp_path / "repos.toml"
    path.write_text(
        '[[repo]]\nname = "o/repo-a"\npriority = 0\nenvironment_id = "python"\n'
        '[[repo]]\nname = "o/repo-b"\npriority = 10\nenvironment_id = "python"\n'
    )
    return load_config(path, env={})


@pytest.fixture
def store(tmp_path) -> Store:
    opened = Store(tmp_path / "scheduler.db")
    yield opened
    opened.close()


@pytest.fixture
def client(config, store) -> TestClient:
    return TestClient(build_app(config, store, github_token="ghp_test"))


def _archive(
    store: Store,
    run_id: str,
    *,
    finished: str,
    repo: str = REPO_A,
    number: int = 350,
    workflow: str = "backlog",
    target_kind: str = "issue",
    **outcome,
) -> None:
    store.acquire_lease(
        coder_pool="coders-a",
        repo=repo,
        issue_number=number,
        run_id=run_id,
        dispatched_at=DISPATCHED,
        workflow=workflow,
        target_kind=target_kind,
    )
    store.archive_and_release_lease(
        run_id,
        RunOutcome(
            kind=outcome.pop("kind", "succeeded"),
            finished_at=datetime.fromisoformat(finished),
            **outcome,
        ),
    )


def _summarize(store: Store, run_id: str, *, task_reviews=()) -> None:
    store.save_run_summary(
        RunSummary(
            run_id=run_id,
            stages={"validate": StageStat("validate", "command", 1, 1, 0)},
            failovers=Counter(),
            path=["claim>prep", "prep>decompose"],
            terminal_node="open_pr",
            refute=[RefuteVerdict("pass", False)],
            events=42,
            task_reviews=list(task_reviews),
        )
    )


def _review(task: str, verdict: str) -> TaskReview:
    return TaskReview(
        task=task, source="plan", round=1, verdict=verdict, errors=0,
        warnings=0, disputed=0, withdrawn=0, dropped=0, refute_served="box",
        review_served="box", edges=2, edges_covered=2, tries=0, ms=60_000,
        failover=False,
    )


# --- C1: each filter alone -----------------------------------------------------------


def test_since_keeps_runs_finished_at_or_after(client, store):
    _archive(store, "A", finished="2026-09-20T10:00:00+00:00")
    _archive(store, "B", finished="2026-09-20T12:00:00+00:00")
    _archive(store, "C", finished="2026-09-21T09:00:00+00:00")

    body = client.get("/api/history", params={"since": "2026-09-20T12:00:00Z"}).json()
    assert [r["run_id"] for r in body] == ["C", "B"]


def test_since_accepts_a_date_as_its_midnight_utc(client, store):
    _archive(store, "A", finished="2026-09-20T23:59:59+00:00")
    _archive(store, "B", finished="2026-09-21T00:00:00+00:00")

    body = client.get("/api/history", params={"since": "2026-09-21"}).json()
    assert [r["run_id"] for r in body] == ["B"]


def test_since_reads_a_zoneless_timestamp_as_utc(client, store):
    _archive(store, "A", finished="2026-09-20T10:00:00+00:00")
    _archive(store, "B", finished="2026-09-20T12:00:00+00:00")

    body = client.get("/api/history", params={"since": "2026-09-20T11:00:00"}).json()
    assert [r["run_id"] for r in body] == ["B"]


def test_until_keeps_runs_finished_before_it(client, store):
    _archive(store, "A", finished="2026-09-20T10:00:00+00:00")
    _archive(store, "B", finished="2026-09-20T12:00:00+00:00")
    _archive(store, "C", finished="2026-09-21T09:00:00+00:00")

    body = client.get("/api/history", params={"until": "2026-09-21"}).json()
    assert [r["run_id"] for r in body] == ["B", "A"]


def test_repo_matches_exactly(client, store):
    _archive(store, "A", finished="2026-09-20T10:00:00+00:00", repo=REPO_A)
    _archive(store, "B", finished="2026-09-20T12:00:00+00:00", repo=REPO_B)

    body = client.get("/api/history", params={"repo": REPO_B}).json()
    assert [r["run_id"] for r in body] == ["B"]


def test_workflow_matches_the_runs_arm(client, store):
    _archive(store, "A", finished="2026-09-20T10:00:00+00:00", workflow="backlog")
    _archive(store, "B", finished="2026-09-20T12:00:00+00:00", workflow="ralph")

    body = client.get("/api/history", params={"workflow": "ralph"}).json()
    assert [r["run_id"] for r in body] == ["B"]


def test_kind_matches_the_run_outcome(client, store):
    _archive(store, "A", finished="2026-09-20T10:00:00+00:00", kind="succeeded")
    _archive(store, "B", finished="2026-09-20T12:00:00+00:00", kind="failed",
             reason="cancelled")

    body = client.get("/api/history", params={"kind": "failed"}).json()
    assert [r["run_id"] for r in body] == ["B"]
    assert body[0]["reason"] == "cancelled"


def test_issue_matches_the_issue_number(client, store):
    _archive(store, "A", finished="2026-09-20T10:00:00+00:00", number=350)
    _archive(store, "B", finished="2026-09-20T12:00:00+00:00", number=351)

    body = client.get("/api/history", params={"issue": "351"}).json()
    assert [r["run_id"] for r in body] == ["B"]


def test_pr_matches_the_pr_number(client, store):
    _archive(store, "A", finished="2026-09-20T10:00:00+00:00")
    _archive(store, "B", finished="2026-09-20T12:00:00+00:00",
             pr_lookup="found", pr_number=388)

    body = client.get("/api/history", params={"pr": "388"}).json()
    assert [r["run_id"] for r in body] == ["B"]


def test_two_filters_combine_with_and(client, store):
    _archive(store, "A", finished="2026-09-20T10:00:00+00:00", repo=REPO_A, kind="failed")
    _archive(store, "B", finished="2026-09-20T12:00:00+00:00", repo=REPO_A, kind="succeeded")
    _archive(store, "C", finished="2026-09-20T13:00:00+00:00", repo=REPO_B, kind="failed")

    body = client.get("/api/history", params={"repo": REPO_A, "kind": "failed"}).json()
    assert [r["run_id"] for r in body] == ["A"]


def test_no_filters_answers_every_row(client, store):
    _archive(store, "A", finished="2026-09-20T10:00:00+00:00")
    _archive(store, "B", finished="2026-09-20T12:00:00+00:00")

    assert len(client.get("/api/history").json()) == 2


# --- C1: every 400 -------------------------------------------------------------------


@pytest.mark.parametrize(
    "params,param",
    [
        ({"since": "nonsense"}, "since"),
        ({"until": "2026-13-40"}, "until"),
        ({"kind": "ok"}, "kind"),
        ({"issue": "abc"}, "issue"),
        ({"pr": "1.5"}, "pr"),
        ({"cursor": "no-comma-here"}, "cursor"),
        ({"cursor": ",RUN"}, "cursor"),
        ({"cursor": "2026-09-20T12:00:00Z,"}, "cursor"),
        ({"cursor": "not-a-time,RUN"}, "cursor"),
    ],
)
def test_a_bad_filter_value_is_a_400_naming_the_parameter(client, params, param):
    response = client.get("/api/history", params=params)
    assert response.status_code == 400
    assert param in response.json()["detail"]


def test_a_cursor_with_any_other_sort_is_a_400(client, store):
    _archive(store, "A", finished="2026-09-20T10:00:00+00:00")
    response = client.get(
        "/api/history",
        params={"sort": "repo", "cursor": "2026-09-20T10:00:00+00:00,A"},
    )
    assert response.status_code == 400
    assert "cursor" in response.json()["detail"]


# --- C1: the cursor walks a table ----------------------------------------------------


def test_the_cursor_walks_a_table_in_pages_descending(client, store):
    # Five rows; B and C tie on `finished_at`, so the tie-break on `run_id` is
    # what keeps the pages from skipping or repeating one of them.
    _archive(store, "A", finished="2026-09-20T10:00:00+00:00")
    _archive(store, "C", finished="2026-09-20T12:00:00+00:00")
    _archive(store, "B", finished="2026-09-20T12:00:00+00:00")
    _archive(store, "D", finished="2026-09-20T11:00:00+00:00")
    _archive(store, "E", finished="2026-09-20T09:00:00+00:00")

    seen = []
    cursor = None
    while True:
        params = {"limit": 2}
        if cursor is not None:
            params["cursor"] = cursor
        page = client.get("/api/history", params=params).json()
        seen.extend(r["run_id"] for r in page)
        if len(page) < 2:
            break
        cursor = f"{page[-1]['finished_at']},{page[-1]['run_id']}"

    assert seen == ["C", "B", "D", "A", "E"]


def test_the_cursor_walks_a_table_in_pages_ascending(client, store):
    _archive(store, "A", finished="2026-09-20T10:00:00+00:00")
    _archive(store, "C", finished="2026-09-20T12:00:00+00:00")
    _archive(store, "B", finished="2026-09-20T12:00:00+00:00")
    _archive(store, "D", finished="2026-09-20T11:00:00+00:00")
    _archive(store, "E", finished="2026-09-20T09:00:00+00:00")

    seen = []
    cursor = None
    while True:
        params = {"limit": 2, "dir": "asc"}
        if cursor is not None:
            params["cursor"] = cursor
        page = client.get("/api/history", params=params).json()
        seen.extend(r["run_id"] for r in page)
        if len(page) < 2:
            break
        cursor = f"{page[-1]['finished_at']},{page[-1]['run_id']}"

    assert seen == ["E", "A", "D", "B", "C"]


# --- C2: GET /api/history/{run_id} ---------------------------------------------------


def test_a_run_with_a_summary(client, store):
    _archive(store, RUN_A, finished="2026-09-20T16:00:00+00:00")
    _summarize(store, RUN_A, task_reviews=[_review("T1", "pass"), _review("T2", "rework")])

    body = client.get(f"/api/history/{RUN_A}").json()

    assert body["history"]["run_id"] == RUN_A
    assert body["history"]["workflow"] == "backlog"
    summary = body["summary"]
    assert summary["status"] == "ok"
    assert summary["terminal_node"] == "open_pr"
    # JSON TEXT columns are parsed, not passed through as strings.
    assert summary["path"] == ["claim>prep", "prep>decompose"]
    assert summary["refute"][0]["verdict"] == "pass"
    # A NULL column stays null: a run summarized before first_round existed was
    # not measured, and must never read as 0.
    assert summary["first_round"] is None
    assert summary["pre_review_arm"] is None
    assert summary["error"] is None
    # The Task reviews arrive in `seq` order.
    assert [(r["seq"], r["task"], r["verdict"]) for r in body["task_reviews"]] == [
        (1, "T1", "pass"),
        (2, "T2", "rework"),
    ]


def test_a_run_without_a_summary(client, store):
    _archive(store, RUN_A, finished="2026-09-20T16:00:00+00:00")

    body = client.get(f"/api/history/{RUN_A}").json()

    assert body["history"]["run_id"] == RUN_A
    assert body["summary"] is None
    assert body["task_reviews"] == []


def test_an_unknown_run_is_a_404_with_the_c2_sentence(client):
    response = client.get(f"/api/history/{RUN_A}")
    assert response.status_code == 404
    assert response.json()["detail"] == (
        f"run {RUN_A} has no run_history row; Run history holds "
        "released leased runs only"
    )


@pytest.mark.parametrize(
    "bad",
    [
        "R1",  # too short
        "a" * 26,  # lowercase is not Crockford base32 as fabro emits it
        "O" * 26,  # O is not in the alphabet
        "1" * 27,  # too long
    ],
)
def test_a_malformed_run_id_is_a_400(client, bad):
    response = client.get(f"/api/history/{bad}")
    assert response.status_code == 400
    assert "run_id" in response.json()["detail"]


def test_a_run_id_with_a_trailing_newline_is_a_400_not_a_404(client):
    # `%0A` decodes into the path parameter, and the regex's `$` matches before
    # a trailing newline: only `fullmatch` keeps this C2's 400 rather than a 404
    # for a run that was never looked up.
    response = client.get(f"/api/history/{RUN_A}%0A")
    assert response.status_code == 400
    assert "run_id" in response.json()["detail"]


def test_an_unparseable_json_column_is_published_as_unparsed(client, store):
    _archive(store, RUN_A, finished="2026-09-20T16:00:00+00:00")
    _summarize(store, RUN_A)
    store._conn.execute(
        "UPDATE run_summary SET path = 'not json' WHERE run_id = ?", (RUN_A,)
    )
    store._conn.commit()

    body = client.get(f"/api/history/{RUN_A}").json()

    assert body["summary"]["path"] == {"unparsed": "not json"}
    # The other JSON columns still parse; one bad column does not fail the read.
    assert body["summary"]["refute"][0]["verdict"] == "pass"


def test_the_list_route_still_resolves_beside_the_per_run_route(client, store):
    _archive(store, RUN_A, finished="2026-09-20T16:00:00+00:00")

    assert [r["run_id"] for r in client.get("/api/history").json()] == [RUN_A]
    assert client.get(f"/api/history/{RUN_A}").status_code == 200


# --- C13: the task-01 fixtures ---------------------------------------------------------
#
# The three shapes are not live until task 12 deploys the scheduler, so they are
# written here from this test client's responses, with synthetic data that is
# already anonymous (C13, O2). The writer runs only under `FACTORY_MCP_FIXTURES=1`:
# a normal `uv run pytest` must not rewrite committed files.

FIXTURE_DIR = (
    Path(__file__).resolve().parents[2] / "factory-mcp" / "tests" / "fixtures" / "scheduler"
)


def _issue(repo: str, number: int, *, labels=("agent",), waited=timedelta(0)) -> Issue:
    return Issue(
        repo, number, f"Title {number}", frozenset(labels), datetime.now(UTC) - waited
    )


def _write(name: str, payload) -> None:
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    (FIXTURE_DIR / name).write_text(text)


@pytest.mark.skipif(
    os.environ.get("FACTORY_MCP_FIXTURES") != "1",
    reason="rewrites committed fixtures; run with FACTORY_MCP_FIXTURES=1",
)
def test_write_factory_mcp_fixtures(tmp_path):
    store = Store(tmp_path / "scheduler.db")
    try:
        _archive(
            store, RUN_A, finished="2026-11-27T14:05:11+00:00",
            repo="owner/repo-a", number=101, workflow="backlog", target_kind="issue",
            reason="completed", pr_lookup="found", pr_number=202,
            pr_url="https://github.com/owner/repo-a/pull/202", merged=True,
            local_tokens=12000, hosted_tokens=8000,
            local_cost_usd_micros=100_000, hosted_cost_usd_micros=200_000,
        )
        _archive(
            store, RUN_B, finished="2026-11-27T11:30:00+00:00",
            repo="owner/repo-a", number=202, workflow="pr-review", target_kind="pr",
            reason="completed", pr_lookup="found", pr_number=202,
            pr_url="https://github.com/owner/repo-a/pull/202", merged=True,
            local_tokens=3000, hosted_tokens=1500,
            local_cost_usd_micros=0, hosted_cost_usd_micros=40_000,
        )
        _archive(
            store, RUN_C, finished="2026-11-26T09:00:00+00:00",
            repo="owner/repo-b", number=77, workflow="issue-sharpen",
            target_kind="sharpen", kind="failed", reason="cancelled",
            category="canceled",
        )
        # The background lane's notes at dispatch, set directly: the lane's own
        # tables are another task's fixture, and the shape is what matters here.
        store._conn.execute(
            "UPDATE run_history SET precheck_verdict = 'ready', had_pack = 1,"
            " had_orientation = 1 WHERE run_id = ?",
            (RUN_A,),
        )
        store._conn.commit()

        _summarize(store, RUN_A, task_reviews=[_review("T1", "pass")])

        config_path = tmp_path / "repos.toml"
        config_path.write_text(
            '[[repo]]\nname = "owner/repo-a"\npriority = 0\nenvironment_id = "python"\n'
            '[[repo]]\nname = "owner/repo-b"\npriority = 10\nenvironment_id = "python"\n'
        )
        config = load_config(config_path, env={})
        client = TestClient(build_app(config, store, github_token="ghp_test"))

        # The queue, one item per rank tier, in dispatch order (C3).
        store.set_override("owner/repo-a", 11, -1)
        store.upsert_issue(_issue("owner/repo-a", 11))
        store.upsert_issue(_issue("owner/repo-a", 12, labels=("agent", "priority")))
        store.upsert_issue(_issue("owner/repo-b", 13, waited=timedelta(hours=5)))
        store.upsert_issue(_issue("owner/repo-b", 14))

        listing = client.get("/api/history")
        assert listing.status_code == 200
        assert {row["target_kind"] for row in listing.json()} == {"issue", "pr", "sharpen"}
        _write("history-list.json", listing.json())

        summarized = client.get(f"/api/history/{RUN_A}")
        assert summarized.status_code == 200
        assert summarized.json()["summary"] is not None
        _write("history-run-summarized.json", summarized.json())

        unsummarized = client.get(f"/api/history/{RUN_B}")
        assert unsummarized.status_code == 200
        assert unsummarized.json()["summary"] is None
        _write("history-run-unsummarized.json", unsummarized.json())

        queue = client.get("/api/queue")
        assert queue.status_code == 200
        assert [item["rank_tier"] for item in queue.json()] == [
            "override", "priority_label", "past_ceiling", "repo_priority",
        ]
        _write("queue-tiers.json", queue.json())
    finally:
        store.close()
