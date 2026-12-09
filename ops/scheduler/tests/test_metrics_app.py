"""`/metrics`, `GET /api/scorecard` and `/api/scorecard/weeks` over `TestClient`."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fabro_scheduler.app import _window, build_app
from fabro_scheduler.config import load_config
from fabro_scheduler.store import RunOutcome, Store

TRACKED_REPOS = Path(__file__).resolve().parents[1] / "repos.toml"
REPO = "andrewthetechie/jelly-swipe"


@pytest.fixture
def store(tmp_path) -> Store:
    opened = Store(tmp_path / "scheduler.db")
    yield opened
    opened.close()


@pytest.fixture
def client(store) -> TestClient:
    return TestClient(build_app(load_config(TRACKED_REPOS, env={}), store))


def seed(store, run_id, at, *, pr=None, merged=None):
    store.acquire_lease(coder_pool="coders-a", repo=REPO, issue_number=1, run_id=run_id,
                        dispatched_at=at)
    store.archive_and_release_lease(
        run_id,
        RunOutcome(kind="succeeded", finished_at=at + timedelta(hours=2),
                   pr_lookup="found" if pr else "none", pr_number=pr, merged=merged),
    )


def test_metrics_page_renders_with_the_three_tab_nav(client, store):
    seed(store, "R1", datetime.now(UTC) - timedelta(days=1), pr=5, merged=True)
    page = client.get("/metrics")
    assert page.status_code == 200
    html = page.text
    assert "Factory metrics" in html
    assert 'href="/"' in html and 'href="/history"' in html
    assert ">Metrics</span>" in html  # the current tab is text, not a link
    assert html.count("<svg") == 5  # four trends and the endings; the rest need summaries
    assert "Share of PRs merged by the workflow" in html
    assert "not running" in html  # no fabro client, so no collector


def test_queue_and_history_link_to_metrics(client):
    assert 'href="/metrics"' in client.get("/history").text


def test_metrics_page_with_nothing_stored(client):
    page = client.get("/metrics?from=2020-01-01&to=2020-01-07&weeks=2")
    assert page.status_code == 200
    assert "Nothing in this window." in page.text
    assert "No runs in this window." in page.text


def test_api_scorecard_json_for_a_window(client, store):
    seed(store, "IN", datetime(2026, 10, 6, 9, tzinfo=UTC), pr=5, merged=True)
    seed(store, "OUT", datetime(2026, 10, 9, 9, tzinfo=UTC))
    body = client.get("/api/scorecard?from=2026-10-06&to=2026-10-08").json()
    assert body["start"] == "2026-10-06T00:00:00+00:00"
    assert body["end"] == "2026-10-09T00:00:00+00:00"
    assert body["runs"] == 1
    assert body["prs"] == 1 and body["merged_workflow"] == 1
    assert body["merge_rate"] == 1.0


def test_api_scorecard_markdown(client, store):
    seed(store, "IN", datetime(2026, 10, 6, 9, tzinfo=UTC), pr=5, merged=True)
    response = client.get("/api/scorecard?from=2026-10-06&to=2026-10-06&format=md")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    assert response.text.startswith("Factory scorecard, 2026-10-06 to 2026-10-06 (1 runs")
    assert "| PRs opened / merged by the workflow | 1 / 1 (100%) |" in response.text


def test_api_scorecard_weeks(client):
    weeks = client.get("/api/scorecard/weeks?weeks=3").json()
    assert len(weeks) == 3
    starts = [datetime.fromisoformat(w["start"]) for w in weeks]
    assert all(s.weekday() == 0 for s in starts)
    assert starts == sorted(starts)
    assert len(client.get("/api/scorecard/weeks?weeks=bogus").json()) == 12


def test_window_parsing_never_raises():
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    start, end = _window(None, None, None)
    assert end == today + timedelta(days=1) and end - start == timedelta(days=7)
    start, end = _window("2026-10-01", "2026-10-03", None)
    assert (start.day, end.day) == (1, 4)
    start, end = _window(None, "2026-10-03", "14")
    assert end - start == timedelta(days=14)
    for junk in (("nope", "nope", "x"), ("2026-10-05", "2026-10-01", None), (None, None, "-3")):
        start, end = _window(*junk)
        assert start < end


def test_metrics_page_shows_tokens_by_model(client, store):
    from fabro_scheduler.summary import RunSummary
    from fabro_scheduler.usage import ModelUsage
    from collections import Counter

    seed(store, "R1", datetime.now(UTC) - timedelta(days=1))
    store.save_run_summary(RunSummary("R1", {}, Counter(), [], None, [], 1))
    store.save_model_usage("R1", [
        ModelUsage("zai", "glm-5.3", 2, 1_500_000, 20_000, 0, 0, 1_250_000),
        ModelUsage("box-a", "deepseek", 4, 3_000_000, 90_000, 0, 0, None),
    ])
    html = client.get("/metrics").text
    assert "Tokens by model" in html
    assert "zai/glm-5.3" in html and "box-a/deepseek" in html
    assert "1.50M" in html and "$1.25" in html
    assert "data-sortable" in html and 'aria-sort="descending"' in html
    assert 'data-value="1500000"' in html  # raw counts to sort by, not "1.50M"
    assert 'data-value=""' in html  # the unpriced box sorts last on Cost
    assert client.get("/api/scorecard").json()["models"][0]["model_id"] == "deepseek"


def test_metrics_page_shows_the_hygiene_rulings_and_lists_the_ruled_merges(client, store):
    """#92: the refuter table carries the three ruling counts, the runs that carry them and
    the ruled-merge count; each ruled merge is listed with its repository, a link to the PR,
    the run id and the cleared count, so it can be opened and read. A window with none says
    so."""
    from collections import Counter

    from fabro_scheduler.summary import RefuteVerdict, RunSummary

    seed(store, "R1", datetime(2026, 10, 6, 9, tzinfo=UTC), pr=5, merged=True)
    store.save_run_summary(RunSummary(
        "R1", {}, Counter(), [], None,
        [RefuteVerdict("fail", True, None, None, 2, 1, 0),
         RefuteVerdict("pass", False, None, None, 1, 0, 0)],
        1,
    ))

    labels = (
        "Hygiene hits cleared by a ruling", "Hygiene hits ruled unsure",
        "Hygiene hits ruled tampering", "Runs that carry the ruling counts", "Ruled merges (PRs)",
    )

    def rendered(label: str, value: int) -> str:
        return f'<td>{label}</td><td class="num">{value}</td></tr>'

    html = client.get("/metrics?from=2026-10-06&to=2026-10-06&weeks=2").text
    for label, value in zip(labels, (3, 1, 0, 1, 1)):  # cleared: 2 in round 1 and 1 in round 2
        assert rendered(label, value) in html, label
    # One row: the repository, a link to the PR, the run that ruled, and the hits it cleared.
    cells = (
        f'<tr><td class="nowrap"><a href="https://github.com/{REPO}">{REPO}</a></td>',
        f'<td class="nowrap"><a href="https://github.com/{REPO}/pull/5">#5</a></td>',
        '<td class="nowrap id">R1</td>',
        '<td class="num nowrap">3</td></tr>',
    )
    assert re.search(r"\s*".join(re.escape(cell) for cell in cells), html)

    empty = client.get("/metrics?from=2020-01-01&to=2020-01-07&weeks=2").text
    for label in labels:
        assert rendered(label, 0) in empty, label
    assert "No merge in this window relied on a hygiene ruling." in empty
    assert "/pull/5" not in empty


def test_api_scorecard_repo_filter(client, store):
    """`?repo=OWNER/REPO` narrows the window to one repository (ADR 0025, C10)."""
    other = "andrewthetechie/writers-app"
    seed(store, "R1", datetime(2026, 10, 6, 9, tzinfo=UTC), pr=5, merged=True)
    store.acquire_lease(
        coder_pool="coders-a", repo=other, issue_number=1, run_id="R2",
        dispatched_at=datetime(2026, 10, 6, 10, tzinfo=UTC),
    )
    store.archive_and_release_lease(
        "R2",
        RunOutcome(kind="succeeded", finished_at=datetime(2026, 10, 6, 12, tzinfo=UTC)),
    )
    body = client.get(
        f"/api/scorecard?from=2026-10-06&to=2026-10-06&repo={other}"
    ).json()
    assert body["runs"] == 1
    assert [line["repo"] for line in body["repos"]] == [other]
    assert body["prs"] == 0
    # Without the filter both runs are in the window.
    assert client.get("/api/scorecard?from=2026-10-06&to=2026-10-06").json()["runs"] == 2


def test_metrics_page_shows_the_escalation_rows(client, store):
    """refuter-escalation task 06: the refuter table carries the escalation's visits by
    outcome, the runs that escalated, the cleared runs, and how many of their PRs merged and
    needed an operator commit; a window with none shows zeroes."""
    from collections import Counter

    from fabro_scheduler.prfacts import PrFacts
    from fabro_scheduler.summary import RefuteEscalation, RunSummary

    seed(store, "R1", datetime(2026, 10, 6, 9, tzinfo=UTC), pr=5, merged=True)
    store.save_pr_facts(REPO, 5, PrFacts(
        state="merged", created_at="2026-10-06T10:00:00Z", merged_at="2026-10-06T11:00:00Z",
        closed_at="2026-10-06T11:00:00Z", labels=("agent-authored",), additions=1, deletions=1,
        commits=5, operator_commits=1, report="complete", reason=None, queue_approved=True,
        queue_handoff=False))
    store.save_run_summary(RunSummary(
        "R1", {}, Counter(), [], None, [], 1,
        refute_escalation=[RefuteEscalation("upheld", 0, 1), RefuteEscalation("cleared", 1, 0)],
    ))

    labels = (
        "Escalation visits", "Escalation visits cleared", "Escalation visits partial",
        "Escalation visits upheld", "Escalation visits invalid", "Runs that escalated",
        "Escalation-cleared runs", "Escalation-cleared runs whose PR merged",
        "Escalation-cleared runs with an operator commit",
    )

    def rendered(label: str, value: int) -> str:
        return f'<td>{label}</td><td class="num">{value}</td></tr>'

    html = client.get("/metrics?from=2026-10-06&to=2026-10-06&weeks=2").text
    for label, value in zip(labels, (2, 1, 0, 1, 0, 1, 1, 1, 1)):
        assert rendered(label, value) in html, label
    empty = client.get("/metrics?from=2020-01-01&to=2020-01-07&weeks=2").text
    for label in labels:
        assert rendered(label, 0) in empty, label
