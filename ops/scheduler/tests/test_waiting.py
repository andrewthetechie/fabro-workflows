"""The `agent-held`, `agent-stuck` and `needs-info` counts (issue #95), from GitHub to the page."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from fabro_scheduler.app import build_app
from fabro_scheduler.config import RepoConfig, load_config
from fabro_scheduler.github import GitHubError, count_label
from fabro_scheduler.inventory import InventoryPoller
from fabro_scheduler.store import Store

from test_app import TRACKED_REPOS

URL = "https://api.github.com/repos/o/a/issues"
REPO = RepoConfig("o/a", 0, "python")


@pytest.fixture
def store(tmp_path) -> Store:
    opened = Store(tmp_path / "scheduler.db")
    yield opened
    opened.close()


def labelled(number: int, label: str, **extra) -> dict:
    return {"number": number, "labels": [{"name": label}], **extra}


@respx.mock
def test_the_count_drops_pull_requests_and_follows_every_page():
    respx.get(URL, params={"page": "2"}).mock(
        return_value=httpx.Response(200, json=[labelled(3, "agent-held")])
    )
    respx.get(URL).mock(
        return_value=httpx.Response(
            200,
            json=[labelled(1, "agent-held"), labelled(2, "agent-held", pull_request={})],
            headers={"etag": '"one"', "link": f'<{URL}?page=2>; rel="next"'},
        )
    )

    result = count_label("o/a", "agent-held", "ghp_test")

    assert result.count == 2
    assert result.etag is None, "a first page's ETag says nothing about the second"


@respx.mock
def test_an_unchanged_list_answers_304_and_keeps_the_etag():
    route = respx.get(URL).mock(return_value=httpx.Response(304))

    result = count_label("o/a", "agent-stuck", "ghp_test", '"one"')

    assert (result.count, result.etag) == (None, '"one"')
    assert route.calls.last.request.headers["if-none-match"] == '"one"'


@respx.mock
def test_a_refusal_raises():
    respx.get(URL).mock(return_value=httpx.Response(403, json={"message": "no"}))
    with pytest.raises(GitHubError):
        count_label("o/a", "agent-stuck", "ghp_test")


@respx.mock
def test_the_poll_stores_every_count_and_a_failure_keeps_the_last_one(store):
    answers = {
        "agent-held": [labelled(1, "agent-held"), labelled(2, "agent-held")],
        "needs-info": [labelled(5, "needs-info")],
    }

    def reply(request):
        label = request.url.params.get("labels")
        if label == "agent-stuck" and "agent-stuck" not in answers:
            return httpx.Response(500)
        return httpx.Response(200, json=answers.get(label, []), headers={"etag": f'"{label}"'})

    respx.get(URL).mock(side_effect=reply)
    respx.route().mock(return_value=httpx.Response(200, json=[]))
    store.set_label_count("o/a", "agent-stuck", 4, None, datetime(2026, 1, 1, tzinfo=UTC))

    InventoryPoller([REPO], store, "ghp_test").poll_repo(REPO)

    counts = store.label_counts()
    assert counts[("o/a", "agent-held")]["count"] == 2
    assert counts[("o/a", "agent-stuck")]["count"] == 4
    assert counts[("o/a", "needs-info")]["count"] == 1
    assert store.fetch_state("o/a").last_error is None


def test_the_page_and_the_api_show_each_repos_counts_and_the_total(store):
    config = load_config(TRACKED_REPOS, env={})
    now = datetime.now(UTC)
    for repo in config.schedulable_repos():
        store.set_label_count(repo.name, "agent-held", 2, None, now)
        store.set_label_count(repo.name, "agent-stuck", 0, None, now)
        store.set_label_count(repo.name, "needs-info", 1, None, now)
    store.set_label_count("andrewthetechie/writers-app", "agent-stuck", 3, None, now)
    store.set_label_count("andrewthetechie/writers-app", "needs-info", 4, None, now)
    client = TestClient(build_app(config, store, github_token="ghp_test"))

    rows = {row["repo"] if "repo" in row else row["name"]: row for row in client.get("/api/repos").json()}
    html = client.get("/").text

    assert rows["andrewthetechie/writers-app"]["stuck"] == 3
    assert rows["andrewthetechie/writers-app"]["held"] == 2
    assert rows["andrewthetechie/writers-app"]["needs_info"] == 4
    assert f">{2 * len(config.schedulable_repos())}</a>" in html
    assert (
        "https://github.com/andrewthetechie/writers-app/issues?q=is%3Aissue+is%3Aopen+label%3Aagent-stuck"
        in html
    )
    assert "label%3Aneeds-info" in html
    assert "Needs info" in html
    assert f">{len(config.schedulable_repos()) + 3}</a>" in html, "the total sums every repo"
    assert "Not confirmed recently" not in html


def test_a_count_never_read_is_unknown_and_an_old_one_is_marked(store):
    config = load_config(TRACKED_REPOS, env={})
    client = TestClient(build_app(config, store, github_token="ghp_test"))

    assert client.get("/api/repos").json()[0]["held"] is None
    assert client.get("/api/repos").json()[0]["needs_info"] is None
    assert "unknown" in client.get("/").text

    old = datetime.now(UTC) - timedelta(hours=2)
    for repo in config.schedulable_repos():
        store.set_label_count(repo.name, "agent-held", 1, None, old)
    assert "Not confirmed recently" in client.get("/").text
