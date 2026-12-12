"""The scheduler's HTTP surface.

The read surfaces are the operator's page (`GET /`), its JSON twins
(`GET /api/queue`, `GET /api/repos`, `GET /api/pools`) and `GET /health`. The write
surfaces are `POST /api/dispatch-once` — the operator's manual override, which
creates and starts exactly one real fabro run — and draft 11's three controls:
bump an issue, drain or undrain a coder instance, and cancel the run on one.

**Drain and cancel are separate routes on purpose.** Draining stops *new* dispatch
to a box and lets its current run finish; cancelling is a second, explicitly-labelled
button that ends that run. Collapsing them would make the word "drain" destroy work
(CONTEXT.md; overview decision 15). Cancel does not release the lease either — it
asks fabro to stop the run and lets draft 09's one release path notice.

**There is no auth, by decision 16**, and the compensating control is that every
mutation is logged with what changed: there is no identity to attribute it to, so
the log is the whole audit trail. Every mutating route is `POST`, so a link preload
cannot trigger one. Nothing here echoes the environment, so the `GITHUB_TOKEN` and
`FABRO_API_TOKEN` the container holds stay out of every response — including
`/health`, which reports only whether each is *configured*, never its value.
`fabro_api_url` is deliberately absent from the payload as well — it is a URL that
could carry a credential in some future form, and it is not worth the risk to
publish it on an unauthenticated endpoint.

The other writer is not a request at all: draft 08's `DispatchLoop` runs on its own
thread, and while it is running this service writes `agent-in-progress` to GitHub
and creates runs without anyone asking. It is off unless `main` turns it on, which
`start_dispatch_loop` is there to make explicit — a test builds the same app with
no thread at all, and an unarmed process still serves the whole read surface.

**Neither missing credential stops the service.** A missing `GITHUB_TOKEN` logs
one error, serves the page with a banner naming the variable, and reports
`github.configured: false` on `/health` for draft 12's monitor to alert on; a
missing `FABRO_API_TOKEN` does the same, makes `/api/dispatch-once` answer `503`,
and keeps the dispatch loop from starting. Exiting instead would fail the
container's healthcheck in a restart loop that says nothing about which variable is
missing, and the page is the surface where that is visible at a glance.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlencode

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, Field
from starlette.requests import Request
from starlette.staticfiles import StaticFiles

from . import __version__, calibration, charts, github, measure, retro, scorecard, sharpen
from .collector import ScorecardCollector
from .background import BackgroundLane
from .config import (
    ConfigError,
    SchedulerConfig,
    box_host,
    load_config,
)
from .dispatch import DispatchLoop
from .disk import DiskGate
from .fabro import FabroClient, FabroError, RunNotStarted
from .inventory import InventoryPoller
from .lease import Lease, LeaseConflict, LeaseStore
from .probe import RunProbe, RunProgress
from .progress import (
    PHASE_NAMES,
    PHASES,
    RALPH_WORKFLOWS,
    Estimate,
    PastRun,
    activity,
    estimate_ralph,
    estimate_remaining,
    past_runs,
    typical,
)
from .queue import (
    QueueItem,
    RepoStatus,
    build_queue,
    rank_tier,
    repo_statuses,
    holding_labels,
)
from .reconcile import ReleasePoller, recover
from .store import DEFAULT_HISTORY_LIMIT, DEFAULT_HISTORY_SORT, HistoryFilter, Store
from .workflow_version import WorkflowVersionError

log = logging.getLogger(__name__)

# Baked into the image at this path by the Dockerfile and overridable with
# `--config` or `SCHEDULER_CONFIG`, so the container needs no bind mount. A
# compose bind mount of a single file silently creates a *directory* when the
# path is missing, which is a failure mode worth not having.
DEFAULT_CONFIG_PATH = Path("/app/repos.toml")

TEMPLATES_DIR = Path(__file__).parent / "templates"

# Fabro's run ids are 26 Crockford base32 characters (factory-mcp C2/C6). No
# `^$` anchors: the one use is `fullmatch`, and a `$` would also match before
# a trailing newline, letting a `%0A` in the path through as a valid id.
RUN_ID_PATTERN = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")

# The four run outcomes (factory-mcp C1, F2). Anything else as `?kind=` is a 400.
HISTORY_KINDS = frozenset({"succeeded", "failed", "dead", "lost"})


class DispatchOnceRequest(BaseModel):
    """The body of `POST /api/dispatch-once`.

    `extra="forbid"` because this is a hand-typed operator call: a misspelled key
    that is silently ignored would dispatch the wrong thing, and the operator
    would have no way to tell from the response.
    """

    model_config = ConfigDict(extra="forbid")

    repo: str
    # An issue number is a positive integer, and it has to arrive as one: the
    # graph guards it with a POSIX `case`, so it must reach fabro as a JSON
    # number rather than a string. `strict=True` because pydantic would otherwise
    # coerce `true` to 1 and `"123"` to 123 — and `true` becoming "dispatch issue
    # #1" is the same silent-mis-dispatch trap AGENTS.md records for `pr_number`.
    issue_number: int = Field(gt=0, strict=True)
    coder_pool: str


class QueueRef(BaseModel):
    """One queue item by `(repo, number)`, for a drag-and-drop reorder."""

    model_config = ConfigDict(extra="forbid")

    repo: str
    # Same strict rules as `DispatchOnceRequest.issue_number`: it must arrive as a
    # number, and `true`/`"123"` must not become an issue #1 / #123.
    issue_number: int = Field(gt=0, strict=True)


class ReorderRequest(BaseModel):
    """The body of `POST /api/queue/reorder`: the queue in the order to persist.

    The whole desired order is sent (not a diff), so the server is stateless
    about what the drag changed and has nothing to reconcile. `extra="forbid"`
    for the same hand-typed reason as `DispatchOnceRequest`.
    """

    model_config = ConfigDict(extra="forbid")

    items: list[QueueRef]


class BoxNoopRequest(BaseModel):
    """`POST /api/background/box-noop`: which repo to spend a gap on."""

    repo: str


@dataclass(frozen=True)
class PoolState:
    """One coder instance's current state, for `GET /api/pools` and the page.

    `drained` and `lease` are independent on purpose. A drained box that is still
    running its last run is the normal mid-drain state (overview decision 15), so
    the page has to be able to say "drained, still busy" without either field
    implying the other.
    """

    coder_pool: str
    drained: bool
    lease: Lease | None


def build_app(
    config: SchedulerConfig,
    store: Store,
    *,
    github_token: str = "",
    fabro_token: str = "",
    fabro_client: FabroClient | None = None,
    run_probe: RunProbe | None = None,
    background_lane: BackgroundLane | None = None,
    disk_gate: DiskGate | None = None,
    start_poller: bool = False,
    start_dispatch_loop: bool = False,
    start_collector: bool = False,
) -> FastAPI:
    """The ASGI app for an already-validated config and an open store.

    `start_poller` and `start_dispatch_loop` are both off by default so a test can
    drive the inventory and the dispatch decisions by hand instead of racing two
    background threads. `main` turns both on.

    `fabro_client` is injected rather than built here, which is what lets a test
    exercise the dispatch path through the HTTP surface with neither a git binary
    nor a live fabro. When it is not supplied, a client is built from
    `fabro_token`; when that is empty too, there is no client and
    `/api/dispatch-once` answers `503`.
    """
    token_configured = bool(github_token.strip())
    client = fabro_client
    if client is None and fabro_token.strip():
        client = FabroClient(config.fabro_api_url, fabro_token)

    # One lease table for the whole process: the dispatch loop writes it and the
    # manual override reads it, which is the only way the override can avoid
    # putting a second run on a box the loop already took.
    leases = LeaseStore(store)

    # The background lane (more-local-inference C7). One instance for the page and the
    # dispatch loop, so the strip renders exactly the state the last tick decided on.
    # With `SCHEDULER_BOX_HEALTH` empty it does nothing and makes no call.
    lane = (
        background_lane
        if background_lane is not None
        else BackgroundLane(
            config,
            store,
            leases,
            client,
            github_token=github_token,
        )
    )

    # The run probe: a background refresher of per-lease task count and current
    # stage. Created whenever it is not injected, so the page always has a
    # `run_progress` view to render (it just shows "—" until a beat fills it). The
    # thread only starts when there is a fabro client to fetch stages from.
    probe = run_probe
    if probe is None:
        probe = RunProbe(
            client,
            leases,
            interval_seconds=config.run_probe_seconds,
        )

    poller: InventoryPoller | None = None
    if start_poller:
        if token_configured:
            poller = InventoryPoller(
                config.schedulable_repos(),
                store,
                github_token,
                interval_seconds=config.github_poll_seconds,
            )
        else:
            log.error(
                "GITHUB_TOKEN is not set: the GitHub inventory will not be polled. "
                "The queue page will show only what the cache already holds."
            )

    dispatcher: DispatchLoop | None = None
    releaser: ReleasePoller | None = None
    if start_dispatch_loop:
        # Both credentials are required and neither is optional: the loop's first
        # act is a label write, and without a fabro token there is no run to
        # dispatch onto. Starting it half-armed would retry a doomed dispatch every
        # 5 seconds forever, which is worse than not starting it and saying so.
        if client is None:
            log.error(
                "FABRO_API_TOKEN is not set: the dispatch loop will not start. "
                "Nothing will be dispatched automatically."
            )
        elif not token_configured:
            log.error(
                "GITHUB_TOKEN is not set: the dispatch loop will not start, because "
                "a dispatch whose label write fails leaves nothing behind. Nothing "
                "will be dispatched automatically."
            )
        else:
            dispatcher = DispatchLoop(
                config, store, leases, client, github_token, lane=lane, disk_gate=disk_gate
            )
            # Draft 09. The same credentials that arm dispatch arm recovery: it
            # reads fabro and writes the same GitHub labels.
            releaser = ReleasePoller(config, store, leases, client, github_token)

    # Issue #22. A read-only observer like the probe: it needs a fabro client to
    # stream events, and reads PRs only when there is a GitHub token.
    collector: ScorecardCollector | None = None
    if start_collector and client is not None:
        collector = ScorecardCollector(
            store,
            client,
            github_token,
            config.automation_author,
            interval_seconds=config.scorecard_seconds,
        )

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.filters["duration"] = humanise_duration
    templates.env.filters["compact_ts"] = compact_timestamp
    templates.env.filters["tokens"] = format_tokens
    templates.env.filters["rough"] = rough_duration
    # A global rather than a filter: it takes the page's whole sort state, not a
    # value being formatted.
    templates.env.globals["sort_link"] = _sort_link
    templates.env.globals["final_state"] = final_state_label

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # The poller and the dispatch loop both run on their own threads; the
        # poller starts first so the loop reads a fresh queue. Draft 09's recovery
        # runs **before either**, synchronously, because a loop that dispatches
        # onto a box it has not yet reconciled is the failure this whole pass
        # exists to prevent. Recovery is best-effort, but only half of it is
        # retried: the 15-second poll re-runs the fabro pass every tick, while the
        # receipt scan is startup-only, so a throw here costs this boot its orphan
        # repair and the next restart is what fixes it. Logged as an exception for
        # exactly that reason.
        if releaser is not None:
            try:
                recover(config, store, leases, client, github_token)
            except Exception:  # noqa: BLE001 - startup must not fail on a blip
                log.exception("recovery failed; the release poll will retry")
        if poller is not None:
            poller.start()
        if releaser is not None:
            releaser.start()
        if dispatcher is not None:
            dispatcher.start()
        # The probe populates the page's task/stage columns. It runs whenever the
        # service has a fabro client — a read-only observer, independent of the
        # dispatch loop, so a page is live even when automatic dispatch is off.
        if probe is not None and client is not None:
            probe.start()
        if collector is not None:
            collector.start()
        try:
            yield
        finally:
            if collector is not None:
                collector.stop()
            if probe is not None and client is not None:
                probe.stop()
            if dispatcher is not None:
                dispatcher.stop()
            if releaser is not None:
                releaser.stop()
            if poller is not None:
                poller.stop()

    app = FastAPI(title="fabro coder scheduler", version=__version__, lifespan=lifespan)

    # The hand-written stylesheet the pages link. Served from the package, so there
    # is no build step and viewers never depend on a CDN.
    app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")

    def current_queue() -> tuple[list[QueueItem], datetime]:
        # Assembled per request rather than cached: it is four indexed SELECTs and
        # a sort over a handful of rows, and a cached copy would be one more thing
        # that can be stale in a way the page does not show.
        now = datetime.now(UTC)
        items = build_queue(
            config.schedulable_repos(), store, now, config.starvation_ceiling
        )
        return items, now

    def pool_states() -> list[PoolState]:
        """Every configured coder instance, its drain flag and its lease.

        One definition for both `GET /api/pools` and the page, so the two can never
        disagree about whether a box is drained. Built per request for the same
        reason the queue is: it is two reads over at most four rows, and "the page
        says drained but the API says not" is exactly the kind of staleness that
        costs an ssh session.
        """
        drained = store.drained_pools()
        held = {lease.coder_pool: lease for lease in leases.active()}
        return [
            PoolState(
                coder_pool=pool,
                drained=pool in drained,
                lease=held.get(pool),
            )
            for pool in config.coder_pools
        ]

    def waiting_counts(now: datetime) -> dict[str, dict[str, LabelTally]]:
        """Each schedulable repo's `agent-held`, `agent-stuck` and `needs-info` counts (issue #95).

        A count never read is `None`, and one not confirmed for several polls is `old`:
        neither may read as a current zero.
        """
        stored = store.label_counts()
        limit = timedelta(seconds=max(COUNT_OLD_FLOOR_SECONDS, config.github_poll_seconds * 5))

        def tally(repo: str, label: str) -> LabelTally:
            row = stored.get((repo, label))
            if row is None:
                return LabelTally(count=None, old=False, url=_label_url([repo], label))
            return LabelTally(
                count=int(row["count"]),
                old=now - datetime.fromisoformat(row["fetched_at"]) > limit,
                url=_label_url([repo], label),
            )

        return {
            repo.name: {
                "held": tally(repo.name, github.HELD_LABEL),
                "stuck": tally(repo.name, github.STUCK_LABEL),
                "needs_info": tally(repo.name, github.NEEDS_INFO_LABEL),
            }
            for repo in config.schedulable_repos()
        }

    def estimate_for(
        lease: Lease,
        progress: RunProgress | None,
        now: datetime,
        past: Sequence[PastRun],
    ) -> Estimate:
        """Time left for one leased run, from whichever model fits its workflow."""
        if lease.target_kind != "issue":
            return Estimate(None, basis="No estimate for this kind of run")
        elapsed = now - lease.dispatched_at
        if lease.workflow in RALPH_WORKFLOWS:
            if progress is None or progress.error or progress.stage_name is None:
                return Estimate(None, basis="The run has not been read yet")
            return estimate_ralph(
                progress.tasks,
                progress.spent,
                progress.phase,
                typical(past, lease.repo, lease.workflow),
            )
        completed = progress.tasks_completed if progress else None
        remaining = estimate_remaining(
            elapsed,
            completed,
            progress.tasks_total if progress else None,
            store.avg_run_duration(lease.repo),
        )
        return Estimate(
            remaining,
            overdue=remaining is not None and remaining <= timedelta(0),
            basis=(
                "This run's pace per Task" if completed
                else "The average run on this repo"
            ),
        )

    def disk_state() -> dict[str, object] | None:
        """The dispatch disk gate's last sample (issue #51), or None when unwired.

        `/health` and the queue page read the same document, so they cannot disagree
        about whether dispatch is paused for disk. Never samples: the dispatch loop's
        5-second tick is the sampler.
        """
        return disk_gate.state() if disk_gate is not None else None

    def displayed_order() -> list[tuple[str, int]]:
        """The queue's `(repo, number)` in dispatch order, as currently shown.

        The reorder controls all start from here, so the order they persist is the
        order the operator sees — not a rank list they have to visualise. No
        argument is taken because the queue is already the `build_queue` output
        over the whole schedulable set; an operator drags what the page shows.
        """
        items, _ = current_queue()
        return [(item.issue.repo, item.issue.number) for item in items]

    def resolve_queued(repo: str, issue_number: int) -> tuple[str, int]:
        """Canonicalise a `(repo, issue)` the operator named, or refuse it.

        Shared by the reorder controls so they cannot rewrite a repo's spelling
        (see `bump_issue`) or address an item the page is not showing. Raises the
        same 404s `bump_issue` does, for the same reasons.
        """
        scheduled = config.repo_named(repo)
        if scheduled is None or not scheduled.enabled:
            raise HTTPException(
                status_code=404,
                detail=f"{repo} is not a schedulable [[repo]] in repos.toml",
            )
        repo = scheduled.name
        if store.get_issue(repo, issue_number) is None:
            raise HTTPException(
                status_code=404,
                detail=f"{repo}#{issue_number} is not in the queue",
            )
        return repo, issue_number

    def reorder_and_persist(
        order: list[tuple[str, int]], what: str
    ) -> dict[str, object]:
        """Write one explicit queue order and return it as the response.

        Everything `displayed_order()` returned is persisted with ranks 0..N-1, so
        the visible order *is* the order `rank()` reproduces. Returning the order
        lets a test (and the page's JSON view) assert the exact result without
        re-reading the store. `what` is the human phrase logged for the audit.
        """
        store.set_queue_order(order)
        payload = [
            {"repo": repo, "issue_number": number} for repo, number in order
        ]
        log.info("override: %s", what)
        return {"queue": payload}

    def require_pool(coder_pool: str) -> None:
        """Refuse an unknown coder instance before it can be written to `pool_state`.

        A 404 rather than creating a row: a `pool_state` row for a name that is not        in `repos.toml` would never be read (the dispatch loop only walks the
        configured pools), so accepting it would report a drain that does nothing.
        """
        if coder_pool not in config.coder_pools:
            raise HTTPException(
                status_code=404,
                detail=(
                    f"{coder_pool} is not a coder instance; expected one of "
                    f"{', '.join(config.coder_pools)}"
                ),
            )

    def peak_state(now: datetime) -> dict[str, object]:
        """The peak-hours block (`peak.py`) at `now`, with the operator's override.

        `blocking` is the one the dispatch loop acts on: inside a block and not
        overridden. The monitor reads it to tell a paused scheduler from a wedged one.
        """
        peak = config.peak_hours
        status = peak.status(now)
        override = store.peak_override()
        return {
            "configured": peak.configured,
            "spec": peak.spec,
            "lead_minutes": int(peak.lead.total_seconds() // 60),
            "in_block": status.in_block,
            "override": override,
            "blocking": status.in_block and not override,
            "until": status.until.astimezone(UTC).isoformat() if status.until else None,
            "next_block": (
                status.next_block.astimezone(UTC).isoformat() if status.next_block else None
            ),
        }

    @app.get("/health")
    def health() -> dict[str, object]:
        return {
            "status": "ok",
            "repos": [
                {
                    "name": repo.name,
                    "priority": repo.priority,
                    "environment_id": repo.environment_id,
                    "enabled": repo.enabled,
                }
                for repo in config.ordered_repos()
            ],
            "coder_pools": list(config.coder_pools),
            "github": {
                "configured": token_configured,
                "poll_seconds": config.github_poll_seconds,
            },
            # A boolean, never the value. Draft 12's monitor alerts on a scheduler
            # that cannot dispatch; the operator reading this page wants to know
            # whether the dispatch path is armed without triggering a dispatch.
            "fabro": {"configured": client is not None},
            "starvation_ceiling_seconds": int(
                config.starvation_ceiling.total_seconds()
            ),
            "peak_hours": peak_state(datetime.now(UTC)),
            "background": {
                "switch": "on" if config.background else "off",
                "jobs": store.background_counts(),
            },
            # The dispatch disk gate (issue #51). Null when the app is built without
            # one (a test); production `main` always passes it.
            "disk": disk_state(),
        }

    @app.get("/api/peak")
    def api_peak() -> dict[str, object]:
        """Whether dispatch is paused for the provider's peak hours, and until when."""
        return peak_state(datetime.now(UTC))

    @app.post("/api/peak/override")
    def peak_override_on() -> dict[str, object]:
        """Let dispatch run through peak hours until the operator restores the block.

        A global switch, not a one-window pass: it stays on across windows and
        restarts until `/api/peak/restore`, and the page shows it while it is on.
        """
        store.set_peak_override(True)
        log.info("peak: override on; dispatch ignores the peak-hours block")
        return peak_state(datetime.now(UTC))

    @app.post("/api/peak/restore")
    def peak_override_off() -> dict[str, object]:
        """Put the peak-hours block back. Takes effect on the next dispatch tick."""
        store.set_peak_override(False)
        log.info("peak: override off; dispatch pauses during peak hours again")
        return peak_state(datetime.now(UTC))

    @app.get("/api/queue")
    def api_queue() -> list[dict[str, object]]:
        """The ranked queue, as JSON, in dispatch order.

        A bare list, not an envelope: the ordering *is* the content, and every
        consumer of this — the page, draft 11's bump control, whatever the
        operator curls — wants it in exactly this order.
        """
        items, _ = current_queue()
        return [
            _queue_item_payload(item, config.starvation_ceiling) for item in items
        ]

    @app.get("/api/repos")
    def api_repos() -> list[dict[str, object]]:
        """Per-repo inventory state: freshness, ETag, cached item count.

        Not part of the plan's named contract, and small enough to justify itself:
        without it, "this repo is stale" or "the ETag stopped changing" is only
        visible in the logs, which means an ssh session to answer a question the
        service already knows.
        """
        waiting = waiting_counts(datetime.now(UTC))
        return [
            {
                **_repo_status_payload(status),
                "held": waiting[status.name]["held"].count,
                "stuck": waiting[status.name]["stuck"].count,
                "needs_info": waiting[status.name]["needs_info"].count,
            }
            for status in repo_statuses(config.schedulable_repos(), store)
        ]

    @app.get("/api/pools")
    def api_pools() -> list[dict[str, object]]:
        """Every coder instance, with its drain flag and its current lease or null.

        Draft 12's wedged-scheduler condition reads exactly this: a non-empty queue
        with every pool idle and none drained is the wedge it alerts on. That is why
        every configured pool appears whether or not it is leased — an absent row
        and an idle box would otherwise be the same answer, and only one of them is
        a problem.
        """
        return [
            {**_pool_payload(state), "box_host": box_host(config.box_health, state.coder_pool)}
            for state in pool_states()
        ]

    @app.get("/api/box-health")
    def api_box_health(hours: int = 24) -> dict[str, object]:
        """How often the box's own stages failed over (E17), which `fabro-monitor.sh` C11 alarms on.

        A provider fallback is not an error: the session continues on the next model in
        `[run.model.fallbacks]`, so nothing in-band reports one. `measure.box_health` counts
        the hops out of the box over the box-stage visits that ran on it, plus arrivals at
        `openai/gpt-6.1-terra`, the chain's last rung, and the Task-review miss rate from the
        window's `run_task_reviews` rows. `hours` is the window (24 by default, which is what
        C11 reads).
        """
        if not 1 <= hours <= 168:
            raise HTTPException(status_code=400, detail="hours must be between 1 and 168")
        now = datetime.now(UTC)
        rows = store.box_health_rows(since=now - timedelta(hours=hours))
        return measure.box_health(
            rows["history"],
            rows["stages"],
            rows["failovers"],
            reviews=rows["reviews"],
            hours=hours,
            now=now,
        )

    @app.get("/api/background")
    def api_background() -> dict[str, object]:
        """The background lane: the switch, each box's state, and the jobs (C7 step 14).

        The same document the queue page's *Background* strip renders, so an operator
        diagnosing "why is this box not filling?" can curl it.
        """
        return lane.state(datetime.now(UTC))

    @app.get("/api/background/measure")
    def api_background_measure(days: int = 14, format: str | None = None):
        """Task 12's Phase 3 and Phase 4 exit numbers, from the store (`measure.py`).

        `?days=` is the window (14 by default, which is the phase's own period), and
        `?format=md` renders the same document as one markdown page to paste into the
        deployment log. Every number states its window, its `n` and what it is compared with:
        Phase 3's is what ADR 0031 is accepted or rejected on.
        """
        if not 1 <= days <= 120:
            raise HTTPException(status_code=400, detail="days must be between 1 and 120")
        now = datetime.now(UTC)
        rows = store.measure_rows(
            since=now - timedelta(days=days),
            baseline_since=now - timedelta(days=days + measure.BASELINE_DAYS),
        )
        document = measure.report(
            measure.Rows(**rows),
            days=days,
            now=now,
            holds_on=config.precheck_holds,
            hold_verdicts=config.precheck_hold_verdicts,
            pre_review_since=config.pre_review_arm_since,
        )
        if (format or "").lower() in ("md", "markdown"):
            return PlainTextResponse(
                measure.as_markdown(document), media_type="text/markdown"
            )
        return document

    @app.get("/api/background/calibration")
    def api_background_calibration() -> dict[str, object]:
        """The precheck calibration: each verdict next to how its run ended.

        One row per calibration job, a verdict x outcome-class confusion matrix, and the
        per-verdict counts D20's holds are waiting for (`ready_unproductive`: runs the precheck
        passed that ended `stuck`, `returned` or `noop`). Read from the store only — the
        calibration posts nothing, so there is nothing on GitHub to read.
        """
        return calibration.report(store.calibration_rows())

    @app.post("/api/background/box-noop")
    def api_background_box_noop(body: BoxNoopRequest) -> dict[str, object]:
        """Queue one `box-noop` job for `body.repo` (C7 step 15).

        The only producer this task ships: it exists so task 12 can measure how fast a
        coder loop's claim takes its box back. No automatic producer enqueues it.
        """
        repo = body.repo.strip()
        row = config.repo_named(repo)
        if row is None or not row.enabled:
            raise HTTPException(
                status_code=404,
                detail=f"{repo} is not a schedulable [[repo]] in repos.toml",
            )
        job_id = lane.enqueue_box_noop(row.name)
        if job_id is None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"a box-noop job for {row.name} is already queued or running, "
                    "or box-noop is not an enabled kind"
                ),
            )
        log.info("background: enqueued box-noop job %s for %s", job_id, row.name)
        return {"job_id": job_id, "repo": row.name, "kind": "box-noop"}

    @app.get("/api/history")
    def api_history(
        sort: str | None = None,
        dir: str | None = None,
        limit: str | None = None,
        since: str | None = None,
        until: str | None = None,
        repo: str | None = None,
        workflow: str | None = None,
        kind: str | None = None,
        issue: str | None = None,
        pr: str | None = None,
        cursor: str | None = None,
    ) -> list[dict[str, object]]:
        """Released runs, newest finished first. The JSON twin of `/history`.

        `limit` is a string rather than an int because `all` is a legal value;
        `_history_query` is what turns it into `None`. The factory-mcp filters
        (C1) also arrive as strings: a bad value is a 400 naming the parameter,
        not FastAPI's 422, because the caller is a machine that asked a precise
        question and must not be handed a silently widened answer.
        """
        column, descending, capped = _history_query(sort, dir, limit)
        filters = _history_filters(
            sort=column,
            since=since,
            until=until,
            repo=repo,
            workflow=workflow,
            kind=kind,
            issue=issue,
            pr=pr,
            cursor=cursor,
        )
        return [
            _history_payload(row)
            for row in store.history_rows(
                sort=column, descending=descending, limit=capped, filters=filters
            )
        ]

    @app.get("/api/history/{run_id}")
    def api_history_run(run_id: str) -> dict[str, object]:
        """One released run: its history row, its summary and its Task reviews (C2).

        Run history holds released leased runs only, so a live, automation-fired,
        background or hand-fired run id is a 404 here even while fabro still has
        the run; the factory-mcp server's `get_run` falls back to fabro on it.
        """
        if not RUN_ID_PATTERN.fullmatch(run_id):
            raise HTTPException(
                status_code=400,
                detail="run_id must be 26 Crockford base32 characters",
            )
        detail = store.run_detail(run_id)
        if detail is None:
            raise HTTPException(
                status_code=404,
                detail=(
                    f"run {run_id} has no run_history row; Run history holds "
                    "released leased runs only"
                ),
            )
        history, summary, reviews = detail
        return {
            "history": _history_payload(history),
            "summary": _summary_payload(summary),
            "task_reviews": [dict(review) for review in reviews],
        }

    @app.get("/api/scorecard", response_model=None)
    def api_scorecard(
        request: Request,
    ) -> dict[str, object] | PlainTextResponse:
        """The scorecard for one window. `?from=&to=` are dates, both inclusive.

        `?format=md` answers the weekly table as Markdown, which is what
        `ops/fabro-scorecard.sh` prints. The default window is the last 7 days.
        `?repo=OWNER/REPO` narrows every series to that repository, which is how the
        womens-fantasy-sports trial window (ADR 0025, C10) is read.
        """
        params = request.query_params
        start, end = _window(params.get("from"), params.get("to"), params.get("days"))
        card = scorecard.compute(
            store.scorecard_rows(start, end), start, end, repo=params.get("repo") or None
        )
        if (params.get("format") or "").lower() in ("md", "markdown"):
            return PlainTextResponse(scorecard.to_markdown(card), media_type="text/markdown")
        return scorecard.to_json(card)

    @app.get("/api/scorecard/workflows", response_model=None)
    def api_scorecard_workflows(
        request: Request,
    ) -> dict[str, object] | PlainTextResponse:
        """Both trial arms over one window (ADR 0029 C12, O3).

        The same window parameters as `/api/scorecard`, and the same `?format=md`
        switch, because it is the same numbers split by `run_history.workflow`: a
        card per arm, the repo x coder-pool strata table, the `ralph` line, and
        (ralph-v2 11) the ralph-v2 trial's two arms with its stop rules and the
        Task review line.
        """
        params = request.query_params
        start, end = _window(params.get("from"), params.get("to"), params.get("days"))
        card = scorecard.by_workflow(store.scorecard_rows(start, end), start, end)
        if (params.get("format") or "").lower() in ("md", "markdown"):
            return PlainTextResponse(
                scorecard.workflows_to_markdown(card), media_type="text/markdown"
            )
        return scorecard.workflows_to_json(card)

    @app.get("/api/scorecard/weeks")
    def api_scorecard_weeks(weeks: str | None = None) -> list[dict[str, object]]:
        """One scorecard per ISO week (Monday 00:00 UTC), oldest first, the last partial."""
        return [
            scorecard.to_json(card)
            for card in _weekly(_weeks(weeks))
        ]

    def _weekly(count: int) -> list[scorecard.Scorecard]:
        return [
            scorecard.compute(store.scorecard_rows(start, end), start, end)
            for start, end in scorecard.week_windows(datetime.now(UTC), count)
        ]

    @app.post("/api/dispatch-once")
    def dispatch_once(body: DispatchOnceRequest) -> dict[str, object]:
        """Create and start one `backlog` run, by hand.

        The operator's override, which draft 07 built to prove the client and draft
        08 keeps. It takes `repo`, `issue_number` and `coder_pool` explicitly and
        does exactly one dispatch; the loop does the rest. It ignores the peak-hours
        block (`peak.py`) and the dispatch disk gate (ADR 0032, issue #51): a run
        started by hand is the operator choosing to spend. The gate's state is on
        `/health` and the page, so a hand-fired run on a full disk is a deliberate act.

        **It takes the lease, and refuses a box that is already leased.** Without
        that, the one write path the loop does not own would be the one way to put
        two runs on a single-slot coder instance — which is the contention the whole
        service exists to remove. It does **not** write labels: the issue a human
        names by hand need not be in the `agent` queue at all, and a rollback would
        have to decide what to restore.

        `environment_id` is **not** a parameter: it comes from the repo's row in
        `repos.toml`, which is the only place it is decided. A wrong one is a
        server-side error the operator gets to read — fabro answers `422`
        `unknown environment id 'nope'`, and that sentence is returned verbatim.
        """
        if client is None:
            raise HTTPException(
                status_code=503,
                detail=(
                    "FABRO_API_TOKEN is not set; the scheduler cannot create runs. "
                    "See `ops/README.md`, *The coder scheduler*."
                ),
            )

        repo = config.repo_named(body.repo)
        if repo is None:
            raise HTTPException(
                status_code=404,
                detail=f"{body.repo} is not a [[repo]] in repos.toml",
            )
        if not repo.enabled:
            raise HTTPException(
                status_code=409,
                detail=f"{repo.name} is disabled in repos.toml",
            )
        if body.coder_pool not in config.coder_pools:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"coder_pool must be one of {', '.join(config.coder_pools)}; "
                    f"got {body.coder_pool!r}"
                ),
            )

        held = next(
            (
                lease
                for lease in leases.active()
                if lease.coder_pool == body.coder_pool
            ),
            None,
        )
        if held is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"{body.coder_pool} is already leased by {held.repo}"
                    f"#{held.issue_number} (run {held.run_id})"
                ),
            )

        try:
            result = client.dispatch(
                repo=repo.name,
                issue_number=body.issue_number,
                coder_pool=body.coder_pool,
                environment_id=repo.environment_id,
            )
        except RunNotStarted as exc:
            # 502, not fabro's own status: the caller asked the scheduler for a
            # run, and it is the scheduler that failed to finish making one.
            log.error("dispatch-once: %s#%s: %s", repo.name, body.issue_number, exc)
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except (FabroError, WorkflowVersionError, OSError) as exc:
            # `WorkflowVersionError` is the fetch-and-read half: git is missing, the
            # clone timed out, `.fabro/` moved. `OSError` is the 2026-10-19 disk-full
            # failure from `tempfile.mkdtemp`. Fabro was never called, so no run
            # exists — but the operator still gets the sentence that says why.
            log.error("dispatch-once: %s#%s: %s", repo.name, body.issue_number, exc)
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        # The primary key is the real guard; the check above is what makes the
        # common case a clean refusal instead of a started run.
        try:
            cached = store.get_issue(repo.name, body.issue_number)
            leases.acquire(
                Lease(
                    coder_pool=body.coder_pool,
                    repo=repo.name,
                    issue_number=body.issue_number,
                    run_id=result.run_id,
                    dispatched_at=datetime.now(UTC),
                    # The manual fire need not name a queue item at all, so the
                    # wait is recorded when there is one to record. This path
                    # writes no labels and so does not itself evict the cache row.
                    queued_since=None if cached is None else cached.first_seen,
                )
            )
        except LeaseConflict as exc:
            log.error(
                "dispatch-once: run %s was started but holds no lease: %s",
                result.run_id,
                exc,
            )
            raise HTTPException(
                status_code=409,
                detail=f"run {result.run_id} was started but has no lease: {exc}",
            ) from exc

        log.info(
            "dispatch-once: %s#%s -> run %s pool=%s env=%s status=%s reused=%s",
            repo.name,
            body.issue_number,
            result.run_id,
            body.coder_pool,
            repo.environment_id,
            result.status,
            result.version_reused,
        )
        # Same rule as the loop's dispatch: a bump means "next", and this item has
        # just stopped waiting. Absent for an issue that was never in the cache,
        # which `clear_override_on_dispatch` reports as `False` rather than failing.
        if store.clear_override_on_dispatch(repo.name, body.issue_number):
            log.info(
                "dispatch-once: %s#%s: cleared the operator override on dispatch",
                repo.name,
                body.issue_number,
            )
        return {
            "run_id": result.run_id,
            "workflow_version_id": result.workflow_version_id,
            "commit_sha": result.commit_sha,
            "version_reused": result.version_reused,
            "status": result.status,
        }

    @app.post("/api/queue/{repo:path}/{issue_number}/bump")
    def bump_issue(repo: str, issue_number: int) -> dict[str, object]:
        """Mark one queued issue to be dispatched next.

        Takes `MIN(override_rank) - 1`, so the most recent bump wins and the newest
        mark sorts above every earlier one. It changes ordering **only**: it never
        pre-empts a running lease. Under decision 6 saturation a bumped issue whose
        repo already has a run in flight is still dispatched once a box frees (a
        second same-repo run), so the bump makes it the next same-repo run to go.

        The mark is cleared when the item is dispatched. It is deliberately not a
        permanent priority and deliberately not editable beyond "next": repo
        priority lives in `repos.toml`, which is reviewed policy, and the two never
        share a field (overview decision 4).
        """
        scheduled = config.repo_named(repo)
        if scheduled is None or not scheduled.enabled:
            raise HTTPException(
                status_code=404,
                detail=f"{repo} is not a schedulable [[repo]] in repos.toml",
            )
        # `scheduled.name`, not the path segment: `repo_named` matches
        # case-insensitively (GitHub resolves `o/Repo` and `o/repo` to one
        # repository), and everything else in the service keys off the spelling in
        # `repos.toml`. Writing the other spelling would create an override that
        # matches no cached row and silently does nothing.
        repo = scheduled.name
        # The page can only offer a row it is showing, so a miss here is a typo or a
        # stale page rather than a normal case — and an override for an item that is
        # not queued is invisible and would never be cleared by a dispatch.
        if store.get_issue(repo, issue_number) is None:
            raise HTTPException(
                status_code=404,
                detail=f"{repo}#{issue_number} is not in the queue",
            )

        rank = store.bump_override(repo, issue_number)
        log.info(
            "override: %s#%s bumped to rank %d; it dispatches next unless its repo "
            "is busy",
            repo,
            issue_number,
            rank,
        )
        return {"override_rank": rank}

    @app.post("/api/queue/{repo:path}/{issue_number}/top")
    def move_to_top(repo: str, issue_number: int) -> dict[str, object]:
        """Move one queued item to the very front of the queue (the old "Next").

        Same ordering-only guarantee as `bump_issue`: it never pre-empts a running
        lease, just sets where the item sits among waiting work. This is the
        full-reorder spelling of "to top", so the whole visible queue is persisted
        as an explicit order with the target first (the operator is taking manual
        control of the front; see `reorder_and_persist`).
        """
        repo, issue_number = resolve_queued(repo, issue_number)
        order = displayed_order()
        key = (repo, issue_number)
        order = [key] + [k for k in order if k != key]
        return reorder_and_persist(order, f"{repo}#{issue_number} to top")

    @app.post("/api/queue/{repo:path}/{issue_number}/up")
    def move_up(repo: str, issue_number: int) -> dict[str, object]:
        """Move one queued item one position earlier in the displayed order.

        No-op when it is already first. The rest of the visible queue keeps its
        order (re-persisted), so the operator sees a clean one-place swap.
        """
        repo, issue_number = resolve_queued(repo, issue_number)
        order = displayed_order()
        key = (repo, issue_number)
        i = order.index(key)
        if i > 0:
            order[i], order[i - 1] = order[i - 1], order[i]
        return reorder_and_persist(order, f"{repo}#{issue_number} up one")

    @app.post("/api/queue/{repo:path}/{issue_number}/down")
    def move_down(repo: str, issue_number: int) -> dict[str, object]:
        """Move one queued item one position later in the displayed order.

        No-op when it is already last.
        """
        repo, issue_number = resolve_queued(repo, issue_number)
        order = displayed_order()
        key = (repo, issue_number)
        i = order.index(key)
        if i < len(order) - 1:
            order[i], order[i + 1] = order[i + 1], order[i]
        return reorder_and_persist(order, f"{repo}#{issue_number} down one")

    @app.post("/api/queue/reorder")
    def reorder_queue(body: ReorderRequest) -> dict[str, object]:
        """Persist an operator-dragged queue order.

        The body is the whole queue in the dragged order. Every item is validated
        as a schedulable, queued item (an unknown one is a 404, not a silent skip),
        so a stale drag can never write a partial order with a missing row.
        """
        order: list[tuple[str, int]] = []
        seen: set[tuple[str, int]] = set()
        for ref in body.items:
            repo, number = resolve_queued(ref.repo, ref.issue_number)
            key = (repo, number)
            if key in seen:
                raise HTTPException(
                    status_code=400,
                    detail=f"duplicate item in reorder: {repo}#{number}",
                )
            seen.add(key)
            order.append(key)
        payload = reorder_and_persist(order, "drag reorder")
        log.info("override: queue reordered to %d items by drag", len(order))
        return payload

    @app.post("/api/pools/{coder_pool}/drain")
    def drain_pool(coder_pool: str) -> dict[str, object]:
        """Stop new dispatch to one coder instance, leaving its current run alone.

        **Drain never destroys work** (CONTEXT.md; overview decision 15). The lease
        already on the box is untouched and runs to completion; only `free_pools`
        stops offering it. Cancelling the run is the separate route below.
        """
        require_pool(coder_pool)
        store.set_drained(coder_pool, True)
        held = next(
            (lease for lease in leases.active() if lease.coder_pool == coder_pool),
            None,
        )
        log.info(
            "drain: %s drained; new dispatch stops%s",
            coder_pool,
            (
                f", its run {held.run_id} ({held.repo}#{held.issue_number}) continues"
                if held is not None
                else "; it holds no lease"
            ),
        )
        return {"drained": True}

    @app.post("/api/pools/{coder_pool}/undrain")
    def undrain_pool(coder_pool: str) -> dict[str, object]:
        """Put one coder instance back in rotation. Takes effect on the next tick.

        No restart and no second step: the flag is read fresh every time the dispatch
        loop asks which pools are free.
        """
        require_pool(coder_pool)
        store.set_drained(coder_pool, False)
        log.info("drain: %s undrained; new dispatch may resume", coder_pool)
        return {"drained": False}

    @app.post("/api/pools/{coder_pool}/cancel")
    def cancel_pool(coder_pool: str) -> dict[str, object]:
        """Cancel the run currently on one coder instance.

        Asks fabro to cancel, and **stops there**. It does not release the lease, and
        it does not touch `pool_state`: the run is only over when fabro says it is
        terminal, which draft 09's release poll observes within 15 seconds, and that
        one release path is the only thing that frees a box. A cancel is asynchronous
        for a live run (fabro answers `202`), so releasing here would free the box
        while the worker was still using it.

        The cancel itself does not un-drain the box: a drained instance stays drained
        after its run is cancelled, which is the point of draining it.
        """
        require_pool(coder_pool)
        # The lease is checked before the credential so an unleased pool always gets
        # the honest 409 — "there is nothing to cancel" — rather than a 503 about a
        # token that is irrelevant to the answer.
        held = next(
            (lease for lease in leases.active() if lease.coder_pool == coder_pool),
            None,
        )
        if held is None:
            raise HTTPException(
                status_code=409,
                detail=f"{coder_pool} has no active lease, so there is no run to cancel",
            )
        if client is None:
            raise HTTPException(
                status_code=503,
                detail=(
                    "FABRO_API_TOKEN is not set; the scheduler cannot cancel run "
                    f"{held.run_id}"
                ),
            )

        try:
            client.cancel_run(held.run_id)
        except FabroError as exc:
            if exc.status_code == 409:
                # Fabro says the run already finished or was already cancelled. That
                # is not a failed cancel — the outcome is the one the operator wanted
                # — but the box is still leased for the next few seconds, so the
                # honest answer is the 409 with what to expect, not a claimed success.
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"run {held.run_id} is already over ({exc}); the release "
                        f"poll will free {coder_pool} shortly"
                    ),
                ) from exc
            log.error(
                "cancel: %s run %s (%s#%s): fabro refused: %s",
                coder_pool,
                held.run_id,
                held.repo,
                held.issue_number,
                exc,
            )
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        log.info(
            "cancel: %s run %s (%s#%s) asked to stop; the release poll frees the box "
            "when fabro reports it terminal",
            coder_pool,
            held.run_id,
            held.repo,
            held.issue_number,
        )
        return {"cancelled_run_id": held.run_id}

    # The pages' theme is the operator's, kept in a cookie rather than in a script:
    # every page renders dark unless this cookie says light, and the masthead's toggle
    # is a real form like every other control here. A GET carries the preference back
    # only in the redirect, so no link preload can flip it.
    @app.post("/theme")
    async def set_theme(request: Request) -> RedirectResponse:
        # The body is parsed here rather than with `request.form()`, which asserts on
        # python-multipart even for a urlencoded body and this service does not carry it.
        fields = parse_qs((await request.body()).decode("utf-8", "replace"))
        theme = "light" if fields.get("theme", [""])[0] == "light" else "dark"
        response = RedirectResponse(_theme_next((fields.get("next") or [""])[0]), status_code=303)
        response.set_cookie(
            "fabro_theme", theme, max_age=365 * 24 * 60 * 60, path="/", samesite="lax"
        )
        log.info("theme: %s", theme)
        return response

    @app.get("/", response_class=HTMLResponse)
    def queue_page(request: Request) -> HTMLResponse:
        items, now = current_queue()
        statuses = repo_statuses(config.schedulable_repos(), store)
        active = leases.active()

        # The "idle worker, queue momentarily blocked" condition: a free
        # (undrained, unleased) coder instance, a non-empty queue, and every queued
        # item belonging to a repo that already has a run in flight. The dispatch
        # loop fills a free box with a second same-repo run rather than idling it
        # (decision 6 as "prefer diversity, never idle a box"), so this is a brief,
        # self-resolving transient: the box waits for the next dispatch tick, or for
        # the GitHub poll to de-list the cached running issues (~60s). It is not the
        # wedged condition draft 12 alerts on (every pool idle, none drained). A
        # banner that lingers past a poll is read as stale inventory, not as a queue
        # the operator must force.
        pools = pool_states()
        idle_pools = [
            p.coder_pool for p in pools if not p.drained and p.lease is None
        ]
        busy_repos = {lease.repo for lease in active}
        blocked_idle = bool(idle_pools) and bool(items) and all(
            item.issue.repo in busy_repos for item in items
        )
        peak = peak_state(now)
        # A held issue is in the cache and out of `items`, so the list and the reason come from
        # the same rows the queue read (D20).
        def sharpening_view(at: datetime) -> dict[str, object]:
            ordered = [row for row, _ in sharpen.queued_in_order(store, config, at, only_due=False)]
            ordered_ids = {int(row["id"]) for row in ordered}
            live = store.sharpen_live_rows()
            return {
                "running": [row for row in live if row["state"] == "running"],
                "queued": ordered + [
                    row for row in live
                    if row["state"] == "queued" and int(row["id"]) not in ordered_ids
                ],
                "recent": store.sharpen_recent(10),
            }

        held_issues = lambda: [
            {
                "issue": issue,
                "why": ", ".join(holding_labels(issue)),
                # The reason behind `precheck-unverifiable`: its sharpening is queued or running.
                "note": sharpen.hold_reason(store, issue.repo, issue.number),
            }
            for issue in store.held_issues()
        ]

        # One card of facts per configured instance: its lease, what the probe last
        # saw of the run, and the estimate of the time left. Read from the probe's cache,
        # so a page load does no API or socket work.
        snapshots = {lease.run_id: probe.snapshot(lease.run_id) for lease in active}
        past = past_runs(store.ralph_stage_rows()) if active else []
        slots = []
        for state in pools:
            lease = state.lease
            progress = snapshots.get(lease.run_id) if lease else None
            slots.append(
                {
                    "pool": state,
                    "host": box_host(config.box_health, state.coder_pool),
                    "progress": progress,
                    "estimate": estimate_for(lease, progress, now, past) if lease else None,
                    "activity": activity(progress.stage_name) if progress else None,
                    "current": next(
                        (t for t in progress.tasks if t.state in ("working", "reviewing")),
                        None,
                    ) if progress else None,
                }
            )

        waiting = waiting_counts(now)
        totals = {}
        for key, label in (
            ("held", github.HELD_LABEL),
            ("stuck", github.STUCK_LABEL),
            ("needs_info", github.NEEDS_INFO_LABEL),
        ):
            tallies = [repo[key] for repo in waiting.values()]
            known = [t.count for t in tallies if t.count is not None]
            totals[key] = LabelTally(
                count=sum(known) if known else None,
                old=any(t.old or t.count is None for t in tallies),
                url=_label_url([repo.name for repo in config.schedulable_repos()], label),
            )

        return templates.TemplateResponse(
            request,
            "queue.html",
            {
                "items": items,
                # The rule that placed each item (`queue.rank_tier`), same order.
                "tiers": [rank_tier(item, config.starvation_ceiling) for item in items],
                "repos": statuses,
                "leases": active,
                "slots": slots,
                "phases": PHASES,
                "phase_names": PHASE_NAMES,
                # Issue #95: the issues out of the queue under `agent-held`,
                # `agent-stuck` and `needs-info`, per repo and in total.
                "waiting": waiting,
                "totals": totals,
                "now": now,
                "ceiling": config.starvation_ceiling,
                "poll_seconds": config.github_poll_seconds,
                "token_configured": token_configured,
                "dispatching": dispatcher is not None,
                "run_probe_seconds": config.run_probe_seconds,
                # `Starvation` in the CONTEXT.md sense — zero queue items across
                # every schedulable repo — which is not the starvation *ceiling*.
                "starvation": not items,
                # The "idle worker, queue momentarily blocked" indicator: a free box
                # idle only because every queued item is from a repo already running.
                # Under decision-6 saturation this self-resolves, so the banner names
                # the idle worker and tells the operator it is transient (or stale
                # inventory if it lingers) rather than urging a manual dispatch.
                "blocked_idle": blocked_idle and not peak["blocking"],
                "idle_pools": idle_pools,
                # The background lane: the switch, per-box state and today's
                # evictions. Read from the lane's cached state, so the page makes no
                # network call of its own.
                "background": lane.state(now),
                # D20: the issues the precheck holds out of the queue, with the label that
                # holds each. Read from the cache, so this is the same list the queue skipped.
                "held": held_issues(),
                "hold_switch": "on" if config.precheck_holds else "off",
                # ADR 0033: the sharpening run, the rows waiting in dispatch order, and the last
                # ten that finished.
                "sharpening": sharpening_view(now),
                # The provider's peak-hours block and the override button.
                "peak": peak,
                "peak_status": config.peak_hours.status(now),
                # The dispatch disk gate (issue #51): a full host pauses new runs
                # before the receipt, instead of claiming issues it cannot start.
                "disk": disk_state(),
                # The fabro web UI root for the run link, derived from the API base
                # by stripping `/api/v1`. Rendered only into the server-side HTML
                # page the operator views, never into a JSON payload.
                "fabro_ui_url": config.fabro_api_url.removesuffix("/api/v1").removesuffix("/"),
            },
        )

    @app.get("/history", response_class=HTMLResponse)
    def history_page(
        request: Request,
        sort: str | None = None,
        dir: str | None = None,
        limit: str | None = None,
    ) -> HTMLResponse:
        """Released runs, newest finished first.

        Deliberately carries no `poll_seconds`: unlike the queue page this one has
        no live data and no meta-refresh (ADR 0008). A released run never changes.
        """
        column, descending, capped = _history_query(sort, dir, limit)
        rows = store.history_rows(sort=column, descending=descending, limit=capped)
        return templates.TemplateResponse(
            request,
            "history.html",
            {
                "views": [_history_view(row) for row in rows],
                "sort": column,
                "descending": descending,
                "limit": capped,
                # The fabro web UI root for the run link, derived from the API
                # base, as on the queue page.
                "fabro_ui_url": config.fabro_api_url.removesuffix("/api/v1").removesuffix("/"),
            },
        )

    @app.get("/metrics", response_class=HTMLResponse)
    def metrics_page(request: Request) -> HTMLResponse:
        """The scorecard as a page: trends by week, then one window in detail.

        No meta-refresh: the numbers move when the collector summarizes a run,
        minutes apart, and a reload would lose the operator's window.
        """
        params = request.query_params
        start, end = _window(params.get("from"), params.get("to"), params.get("days"))
        card = scorecard.compute(store.scorecard_rows(start, end), start, end)
        weekly = _weekly(_weeks(params.get("weeks")))
        return templates.TemplateResponse(
            request,
            "metrics.html",
            {
                "card": card,
                "weekly": weekly,
                "trends": _trend_charts(weekly),
                "detail": _detail_charts(card),
                "window_from": start.date().isoformat(),
                "window_to": (end - timedelta(seconds=1)).date().isoformat(),
                "weeks": len(weekly),
                "collecting": collector is not None,
                "lease_categories": scorecard.LEASE_CATEGORIES,
                "idle_categories": scorecard.IDLE_CATEGORIES,
                "tokens": scorecard.tokens,
            },
        )

    return app


# The default window, and the bounds on `?days=` and `?weeks=`.
DEFAULT_WINDOW_DAYS = 7
MAX_WINDOW_DAYS = 400
DEFAULT_TREND_WEEKS = 12
MAX_TREND_WEEKS = 52


def _theme_next(value: object) -> str:
    """The page a theme change returns to, or `/` for anything that is not local."""
    if isinstance(value, str) and value.startswith("/") and not value.startswith("//"):
        return value
    return "/"


def _window(
    date_from: str | None, date_to: str | None, days: str | None
) -> tuple[datetime, datetime]:
    """`[start, end)` in UTC from URL values. Never raises, like `_history_query`.

    `from` and `to` are dates and both are inclusive, so `to` becomes the next
    midnight. Without `from`, the window is the `days` (default 7) up to and
    including `to` (default today). A value that does not parse is ignored.
    """
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    end = (_parse_date(date_to) or today) + timedelta(days=1)
    start = _parse_date(date_from)
    if start is None or start >= end:
        try:
            span = int(days) if days else DEFAULT_WINDOW_DAYS
        except ValueError:
            span = DEFAULT_WINDOW_DAYS
        span = span if 0 < span <= MAX_WINDOW_DAYS else DEFAULT_WINDOW_DAYS
        start = end - timedelta(days=span)
    return start, end


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.strptime(value.strip(), "%Y-%m-%d")
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC)


def _weeks(value: str | None) -> int:
    try:
        weeks = int(value) if value else DEFAULT_TREND_WEEKS
    except ValueError:
        return DEFAULT_TREND_WEEKS
    return weeks if 0 < weeks <= MAX_TREND_WEEKS else DEFAULT_TREND_WEEKS


def _trend_charts(weekly: Sequence[scorecard.Scorecard]) -> dict[str, object]:
    """The four week-by-week charts, with their legends."""
    labels = [card.start.strftime("%m-%d") for card in weekly]
    rates = [
        charts.Series("all PRs", [c.merge_rate for c in weekly], 1),
        charts.Series("non-architecture", [c.other_merge_rate for c in weekly], 2),
        charts.Series("architecture", [c.architecture_merge_rate for c in weekly], 3),
    ]
    outcomes = [
        charts.Series("merged by the workflow", [c.merged_workflow for c in weekly], 1),
        charts.Series("merged by the operator", [c.merged_operator for c in weekly], 2),
        charts.Series("open", [c.open for c in weekly], 3),
        charts.Series("closed", [c.closed for c in weekly], 4),
        charts.Series("not read yet", [c.unknown for c in weekly], 5),
    ]
    per_merge = [charts.Series("box-hours per merged PR", [c.box_hours_per_merge for c in weekly], 1)]
    lease = [
        charts.Series(name, [c.lease_hours[name] for c in weekly], slot)
        for slot, name in enumerate(scorecard.LEASE_CATEGORIES, start=1)
    ]
    return {
        "labels": labels,
        "rates": charts.line_chart(labels, rates, y_max=1.0, fmt=lambda v: f"{v * 100:.0f}%"),
        "rates_legend": charts.legend(rates),
        "outcomes": charts.stacked_columns(labels, outcomes),
        "outcomes_legend": charts.legend(outcomes),
        "per_merge": charts.line_chart(labels, per_merge, fmt=lambda v: f"{v:.0f}"),
        "lease": charts.stacked_columns(
            labels, lease, normalize=True, fmt=lambda v: f"{v:.1f} h"
        ),
        "lease_legend": charts.legend(lease),
    }


def _detail_charts(card: scorecard.Scorecard) -> dict[str, object]:
    """The one-window charts: what held PRs, where runs timed out or stopped."""
    return {
        "held": charts.bars([(name, n, str(n)) for name, n in card.held.items()], slot=2),
        "timeouts": charts.bars([(node, n, str(n)) for node, n in card.timeouts.items()], slot=4),
        "no_pr": charts.bars(
            [(line.terminal_node, line.box_hours, f"{line.box_hours:.1f} h, {line.runs} runs")
             for line in card.no_pr],
            slot=8,
        ),
        "endings": charts.bars([(name, n, str(n)) for name, n in card.endings.items()], slot=1),
    }


# A label count unconfirmed for longer than this (or five polls) is shown as old.
COUNT_OLD_FLOOR_SECONDS = 600


@dataclass(frozen=True)
class LabelTally:
    """Open issues under one label, and where to read them on GitHub."""

    count: int | None  # `None`: never read, which is not zero
    old: bool
    url: str


def _label_url(repos: Sequence[str], label: str) -> str:
    """GitHub's issue list for `label`: one repo's own page, or a search across several."""
    if len(repos) == 1:
        query = urlencode({"q": f"is:issue is:open label:{label}"})
        return f"https://github.com/{repos[0]}/issues?{query}"
    terms = " ".join(f"repo:{repo}" for repo in repos)
    query = urlencode({"q": f"is:issue is:open label:{label} {terms}", "type": "issues"})
    return f"https://github.com/search?{query}"


def rough_duration(delta: timedelta) -> str:
    """An estimate's own precision: `2h 10m`, `45m`, `under 5m`. Never seconds."""
    minutes = int(delta.total_seconds() // 60)
    if minutes < 5:
        return "under 5m"
    minutes = 5 * round(minutes / 5)
    hours, minutes = divmod(minutes, 60)
    if hours >= 24:
        days, hours = divmod(hours, 24)
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"


def format_tokens(count: int | None, short: bool = True) -> str:
    """`12345` → `12.3k`, `1_234_567` → `1.2m`, else a plain number.

    `None` is `` (unknown). Runs here are in the millions of tokens, so the
    high end of the scale matters most; thousands still render as `k` so a
    short run does not read as a tenth of a million.
    """
    if count is None:
        return ""
    if short and count >= 1_000_000:
        return f"{count / 1_000_000:.1f}m"
    if short and count >= 1000:
        return f"{count / 1000:.1f}k"
    return str(count)


def humanise_duration(delta: timedelta) -> str:
    """`3h 12m`, `2m 05s`, `4s` — the units the operator thinks in."""
    seconds = max(0, int(delta.total_seconds()))
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if days:
        return f"{days}d {hours:02d}h"
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {seconds:02d}s"
    return f"{seconds}s"


def compact_timestamp(iso: str | datetime) -> str:
    """`2026-09-20T14:05:11+00:00` → `09-20 14:05`, for dense table cells.

    Drops the year and the seconds so a run-history row's start/finish fit one
    narrow cell; a run never spans a year, so the month-day still disambiguates
    at a glance. Any value that does not parse is returned unchanged rather than
    hiding the raw record.

    A `datetime` is formatted as it is: the queue page's *Held* table passes an
    `Issue.first_seen`, and a string-only filter there was a 500 on every page load
    for as long as any issue was held (2026-11-03).
    """
    if isinstance(iso, datetime):
        return iso.strftime("%m-%d %H:%M")
    try:
        normalised = iso[:-1] + "+00:00" if iso.endswith("Z") else iso
        dt = datetime.fromisoformat(normalised)
    except (TypeError, ValueError):
        return iso
    return dt.strftime("%m-%d %H:%M")


def final_state_label(row: sqlite3.Row) -> str:
    """What a released run's ending means, in the operator's vocabulary.

    Derived, never stored (ADR 0008): the raw facts are the record and this is
    presentation, so rewording a label is this function plus its test and nothing
    else. That matters more than usual here, because `run_history` cannot gain a
    column after it ships.

    The ordering below is the whole logic, and two steps in it are not obvious:

    * `succeeded` is checked against `merged` BEFORE anything else, because a
      run whose PR was deliberately not auto-merged -- a risk-4 block -- also
      ends `succeeded`. `kind` alone cannot tell shipping from blocking.
    * a failure's REASON is checked before its CATEGORY, because the canonical
      infra failure lies about its category: a fabro restart ends every in-flight
      run `failed/terminated` with category `deterministic`, and a cancel carries
      no category in the projection at all.
    """
    kind = row["kind"]
    reason = row["reason"]

    if kind == "lost":
        return _with_requeues("lost (fabro 404)", row)

    if kind == "succeeded":
        if row["pr_lookup"] == "failed":
            return _with_requeues("succeeded, PR unknown", row)
        if row["pr_lookup"] == "none":
            return _with_requeues("succeeded, no PR", row)
        return _with_requeues("merged" if row["merged"] else "not merged", row)

    if kind == "failed":
        if reason == "terminated":
            return _with_requeues("failed (fabro restart)", row)
        if reason == "cancelled":
            return _with_requeues("cancelled", row)
        if row["category"] == "transient_infra":
            return _with_requeues("failed (infra)", row)
        return _with_requeues(f"failed ({reason})" if reason else "failed", row)

    if kind == "dead":
        return _with_requeues("dead", row)

    return _with_requeues(f"{kind}/{reason}" if reason else str(kind), row)


def _with_requeues(label: str, row: sqlite3.Row) -> str:
    """Append the requeue count, when there was one.

    A run that took three attempts to get here is a different fact from one that
    took none, and it is the fact that precedes a human being called -- the
    requeue budget is `MAX_REQUEUES = 3`.
    """
    attempts = row["requeue_attempt"] or 0
    return f"{label} ×{attempts + 1}" if attempts else label


def _queue_item_payload(item: QueueItem, ceiling: timedelta) -> dict[str, object]:
    return {
        "repo": item.issue.repo,
        "number": item.issue.number,
        "title": item.issue.title,
        "labels": sorted(item.issue.labels),
        "repo_priority": item.repo_priority,
        "override_rank": item.override_rank,
        # The rule that placed the item in dispatch order (factory-mcp C3),
        # from the same `rank_tier` that `rank()` sorts by, so the tier the
        # payload names and the position the item holds never disagree.
        "rank_tier": rank_tier(item, ceiling),
        "first_seen": item.issue.first_seen.isoformat(),
        "waited_seconds": round(item.waited.total_seconds(), 1),
    }


def _repo_status_payload(status: RepoStatus) -> dict[str, object]:
    return {
        "repo": status.name,
        "priority": status.priority,
        "enabled": status.enabled,
        "items": status.item_count,
        "stale": status.stale,
        "pending": status.pending,
        "etag": status.etag,
        "last_attempt_at": _iso(status.last_attempt_at),
        "last_success_at": _iso(status.last_success_at),
        "last_error": status.last_error,
    }


def _pool_payload(state: PoolState) -> dict[str, object]:
    """`GET /api/pools`'s documented shape: the lease as a flat object, or `null`.

    `issue_number` and `run_id` are what the page and the operator need to act; the
    lease's `queued_since` is deliberately not published, because it is an internal
    detail of the starvation accounting and nothing outside reads it.
    """
    lease = state.lease
    return {
        "coder_pool": state.coder_pool,
        "drained": state.drained,
        "lease": (
            None
            if lease is None
            else {
                "repo": lease.repo,
                "issue_number": lease.issue_number,
                "run_id": lease.run_id,
                "dispatched_at": lease.dispatched_at.isoformat(),
                # 'issue' | 'sharpen' | 'pr': the page links a PR lease to /pull/, never
                # /issues/ (more-local-inference 06), and a 'sharpen' lease is the factory
                # rewriting that issue's criteria, not an issue run (ADR 0033).
                "target_kind": lease.target_kind,
            }
        ),
    }


def _history_query(
    sort: str | None, direction: str | None, limit: str | None
) -> tuple[str, bool, int | None]:
    """Three URL values into `(sort, descending, limit)`. Never raises.

    Shared by `/api/history` and `/history` so the two can never disagree about
    what a query string means.

    Everything here arrives as text from a URL and ends up shaping SQL, so the
    rule is "turn anything into a valid triple", not "reject the invalid". A
    typo shows the operator the ordinary page rather than a 422:

    * an unknown sort column is left for `Store.history_rows`, whose whitelist
      is the actual guard and which falls back to `finished_at`;
    * any direction other than the literal `"asc"` means descending, which is
      the useful default for a history;
    * `limit="all"` means every row; a non-integer or a non-positive value means
      the default page.
    """
    descending = (direction or "").lower() != "asc"

    if (limit or "").lower() == "all":
        capped: int | None = None
    else:
        try:
            parsed = int(limit) if limit else DEFAULT_HISTORY_LIMIT
        except ValueError:
            parsed = DEFAULT_HISTORY_LIMIT
        capped = parsed if parsed > 0 else DEFAULT_HISTORY_LIMIT

    return (sort or DEFAULT_HISTORY_SORT), descending, capped


def _history_filters(
    *,
    sort: str,
    since: str | None,
    until: str | None,
    repo: str | None,
    workflow: str | None,
    kind: str | None,
    issue: str | None,
    pr: str | None,
    cursor: str | None,
) -> HistoryFilter | None:
    """The C1 query parameters as one typed filter, or None when none were given.

    Unlike `_history_query`, which turns any typo into a usable default for the
    operator's page, these are machine-facing (factory-mcp): a bad value is a
    400 whose `detail` names the parameter, because a silently widened window
    would answer a question nobody asked. `cursor` is legal only with the
    default sort: its "rows after this key" comparison is the `finished_at,
    run_id` tie-break, and any other sort has no such key.
    """
    if all(
        value is None
        for value in (since, until, repo, workflow, kind, issue, pr, cursor)
    ):
        return None
    if cursor is not None and sort != DEFAULT_HISTORY_SORT:
        raise HTTPException(
            status_code=400,
            detail="cursor is only legal with the default sort (finished_at)",
        )
    return HistoryFilter(
        since=_history_time("since", since),
        until=_history_time("until", until),
        repo=repo,
        workflow=workflow,
        kind=_history_kind(kind),
        issue=_history_int("issue", issue),
        pr=_history_int("pr", pr),
        cursor=_history_cursor(cursor),
    )


def _history_time(name: str, value: str | None) -> str | None:
    """An ISO 8601 date or timestamp, normalized to UTC. A date is its midnight."""
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"{name} must be an ISO 8601 date or timestamp",
        ) from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def _history_kind(value: str | None) -> str | None:
    if value is None:
        return None
    if value not in HISTORY_KINDS:
        raise HTTPException(
            status_code=400,
            detail=f"kind must be one of {', '.join(sorted(HISTORY_KINDS))}",
        )
    return value


def _history_int(name: str, value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        raise HTTPException(
            status_code=400, detail=f"{name} must be an integer"
        ) from None


def _history_cursor(value: str | None) -> tuple[str, str] | None:
    """`<finished_at>,<run_id>`: the key of the last row of the previous page."""
    if value is None:
        return None
    finished, comma, run_id = value.partition(",")
    if not comma or not finished or not run_id:
        raise HTTPException(
            status_code=400, detail="cursor must be <finished_at>,<run_id>"
        )
    return (_history_time("cursor", finished) or "", run_id)


# The `run_summary` TEXT columns that hold JSON, per the DDL in `store.py`.
# `model_usage` is TEXT but a status word, not JSON, and is published as stored.
SUMMARY_JSON_COLUMNS = frozenset({
    "path",
    "refute",
    "refute_escalation",
    "first_edit_ms",
    "dispositions",
    "task_validations",
    "final_routes",
    "task_sources",
    "first_round",
    "task_plans",
})


def _summary_payload(row: sqlite3.Row | None) -> dict[str, object] | None:
    """One `run_summary` row as JSON, its JSON TEXT columns parsed (C2).

    A NULL column stays `null`: a run summarized before a column existed was
    not measured, and defaulting it to `0` would invent a measurement. A JSON
    column that does not parse is published as `{"unparsed": <text>}` rather
    than failing the whole read -- the row is the record, and dropping it
    would hide the run.
    """
    if row is None:
        return None
    payload: dict[str, object] = {}
    for key in row.keys():
        value = row[key]
        if value is not None and key in SUMMARY_JSON_COLUMNS:
            try:
                value = json.loads(value)
            except ValueError:
                value = {"unparsed": value}
        payload[key] = value
    return payload


def _history_payload(row: sqlite3.Row) -> dict[str, object]:
    """One `run_history` row as JSON.

    `merged` is stored as 0/1/NULL because SQLite has no boolean, and is
    published as a real `true`/`false`/`null` -- a consumer should not have to
    know about the storage type. `pr_lookup` is published as-is: it is the field
    that says whether `merged` means anything, and flattening it into the null
    would lose exactly the distinction it exists to make.
    """
    merged = row["merged"]
    return {
        "run_id": row["run_id"],
        "coder_pool": row["coder_pool"],
        "repo": row["repo"],
        "issue_number": row["issue_number"],
        "dispatched_at": row["dispatched_at"],
        "finished_at": row["finished_at"],
        "kind": row["kind"],
        "reason": row["reason"],
        "category": row["category"],
        "requeue_attempt": row["requeue_attempt"],
        "pr_lookup": row["pr_lookup"],
        "pr_number": row["pr_number"],
        "pr_url": row["pr_url"],
        "merged": None if merged is None else bool(merged),
        # factory-mcp C1: the run's arm, its target and the background lane's
        # notes at dispatch. `had_pack`/`had_orientation` are 0/1/NULL columns,
        # published as true/false/null exactly as `merged` is.
        "workflow": row["workflow"],
        "target_kind": row["target_kind"],
        "precheck_verdict": row["precheck_verdict"],
        "had_pack": None if row["had_pack"] is None else bool(row["had_pack"]),
        "had_orientation": (
            None if row["had_orientation"] is None else bool(row["had_orientation"])
        ),
        "local_tokens": row["local_tokens"],
        "hosted_tokens": row["hosted_tokens"],
        "local_cost_usd_micros": row["local_cost_usd_micros"],
        "hosted_cost_usd_micros": row["hosted_cost_usd_micros"],
    }


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _sort_link(column: str, *, active: str, descending: bool, limit: int | None) -> str:
    """The href for one sortable header.

    Clicking the column that is already active flips the direction; clicking any
    other column starts it descending, which is the useful default for every one
    of them -- newest, longest, most requeues first.

    `?limit=all` -- `limit=None` here -- is the one value carried through, because
    an operator who asked for every row still means it after a re-sort. A numeric
    limit is deliberately dropped: the default is the default, and a link that
    pinned a page size would make `?limit=5` sticky with nothing on the page to
    undo it.
    """
    flip = not descending if column == active else True
    query = f"sort={column}&dir={'desc' if flip else 'asc'}"
    if limit is None:
        query += "&limit=all"
    return f"/history?{query}"


@dataclass(frozen=True)
class HistoryView:
    """One `run_history` row, with the two things the template cannot compute.

    `row` is passed through whole rather than unpacked, because the template
    reads it by column name and a second field list here would be one more thing
    to keep in step with a schema that cannot change.
    """

    row: sqlite3.Row
    elapsed: timedelta | None      # finished_at - dispatched_at, when both parse


def _history_view(row: sqlite3.Row) -> HistoryView:
    """Attach the run's elapsed time. Never raises on a malformed timestamp."""
    try:
        started = datetime.fromisoformat(row["dispatched_at"])
        ended = datetime.fromisoformat(row["finished_at"])
    except (TypeError, ValueError):
        return HistoryView(row=row, elapsed=None)
    return HistoryView(row=row, elapsed=ended - started)


def create_app(
    config_path: Path | None = None,
    env: Mapping[str, str] | None = None,
    *,
    store: Store | None = None,
    github_token: str | None = None,
    fabro_token: str | None = None,
    fabro_client: FabroClient | None = None,
    run_probe: RunProbe | None = None,
    background_lane: BackgroundLane | None = None,
    disk_gate: DiskGate | None = None,
    start_poller: bool = False,
    start_dispatch_loop: bool = False,
) -> FastAPI:
    """Build the app from a config file.

    Kept separate from `main` so tests and `uvicorn --factory` can build an app
    without the process exiting on a bad config. `store` defaults to the
    configured database path, which a test almost always wants to override with a
    `tmp_path` — `/data` does not exist off the host.
    """
    environ: Mapping[str, str] = os.environ if env is None else env
    path = config_path or Path(
        os.environ.get("SCHEDULER_CONFIG") or DEFAULT_CONFIG_PATH
    )
    config = load_config(path, environ)
    token = environ.get("GITHUB_TOKEN", "") if github_token is None else github_token
    fabro = environ.get("FABRO_API_TOKEN", "") if fabro_token is None else fabro_token
    return build_app(
        config,
        store if store is not None else Store(config.db_path),
        github_token=token,
        fabro_token=fabro,
        fabro_client=fabro_client,
        run_probe=run_probe,
        disk_gate=disk_gate,
        start_poller=start_poller,
        start_dispatch_loop=start_dispatch_loop,
    )


def _resummarize(argv: Sequence[str]) -> int:
    """`python -m fabro_scheduler resummarize --from D --to D`: rebuild a window.

    Both dates are inclusive, like `/api/scorecard`'s. It deletes only the window's
    `run_summary`, `run_stage_stats` and `run_task_reviews` rows and prints how many
    of the first two; the collector's next ticks stream the events again and write the
    current fields (ADR 0025, C9).
    """
    parser = argparse.ArgumentParser(
        prog="fabro-scheduler resummarize",
        description="Delete a window's summaries so the collector rebuilds them.",
    )
    parser.add_argument("--from", dest="date_from", required=True, help="first date, inclusive")
    parser.add_argument("--to", dest="date_to", required=True, help="last date, inclusive")
    parser.add_argument("--config", type=Path, default=None, help="path to repos.toml")
    args = parser.parse_args(argv)

    start = _parse_date(args.date_from)
    end = _parse_date(args.date_to)
    if start is None or end is None or start > end:
        print(
            f"scheduler: resummarize: both dates must be YYYY-MM-DD and --from must not"
            f" be after --to (got {args.date_from!r}, {args.date_to!r})",
            file=sys.stderr,
        )
        return 2

    path = args.config or Path(os.environ.get("SCHEDULER_CONFIG") or DEFAULT_CONFIG_PATH)
    try:
        config = load_config(path)
    except ConfigError as exc:
        print(f"scheduler: cannot start: {exc}", file=sys.stderr)
        return 1
    try:
        store = Store(config.db_path)
    except sqlite3.Error as exc:
        print(f"scheduler: cannot start: {config.db_path}: {exc}", file=sys.stderr)
        return 1

    try:
        runs, summaries, stages = store.resummarize_window(start, end + timedelta(days=1))
    finally:
        store.close()
    print(
        f"resummarize: deleted {summaries} run_summary and {stages} run_stage_stats rows"
        f" for {runs} runs dispatched {args.date_from} to {args.date_to}"
    )
    return 0


def _retro(
    argv: Sequence[str],
    *,
    now: datetime | None = None,
    environ: Mapping[str, str] | None = None,
    client: httpx.Client | None = None,
) -> int:
    """`python -m fabro_scheduler retro …`: one weekly retro (issue #33, ADR 0026).

    The only part of the retro that does I/O: the store, the clock and GitHub. The
    logic (`retro.classify`, `plan`, `discord_text`) is pure and does not know this
    function exists. stdout carries **only** the Discord text (C6), because the cron
    wrapper posts exactly stdout; diagnostics go to stderr and the exit code says
    what happened (C9): 0 success, 1 config/database/token, 2 bad arguments, 3 a
    GitHub read or write failed.
    """
    parser = argparse.ArgumentParser(
        prog="fabro-scheduler retro",
        description="Report one week's failure classes to Discord, and file issues for them.",
    )
    window = parser.add_mutually_exclusive_group(required=True)
    window.add_argument("--last-week", action="store_true", help="the previous ISO week")
    window.add_argument("--week-of", dest="week_of", help="the ISO week containing this date")
    parser.add_argument("--dry-run", action="store_true", help="read GitHub, write nothing")
    parser.add_argument("--repo", default=retro.RETRO_REPO, help="where issues are filed")
    parser.add_argument("--min-runs", type=int, default=retro.DEFAULT_MIN_RUNS)
    parser.add_argument("--min-box-hours", type=float, default=retro.DEFAULT_MIN_BOX_HOURS)
    parser.add_argument("--cap", type=int, default=retro.DEFAULT_CAP)
    parser.add_argument("--config", type=Path, default=None, help="path to repos.toml")
    args = parser.parse_args(argv)

    now = now or datetime.now(UTC)
    if args.last_week:
        this_monday = (now - timedelta(days=now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        start = this_monday - timedelta(days=7)
    else:
        day = _parse_date(args.week_of)
        if day is None:
            print(
                f"scheduler: retro: --week-of must be YYYY-MM-DD (got {args.week_of!r})",
                file=sys.stderr,
            )
            return 2
        start = day - timedelta(days=day.weekday())
    end = start + timedelta(days=7)
    previous_start = start - timedelta(days=7)

    path = args.config or Path(os.environ.get("SCHEDULER_CONFIG") or DEFAULT_CONFIG_PATH)
    try:
        config = load_config(path)
    except ConfigError as exc:
        print(f"scheduler: cannot start: {exc}", file=sys.stderr)
        return 1
    try:
        store = Store(config.db_path)
    except sqlite3.Error as exc:
        print(f"scheduler: cannot start: {config.db_path}: {exc}", file=sys.stderr)
        return 1

    environ = os.environ if environ is None else environ
    token = environ.get("GITHUB_TOKEN", "")
    if not token.strip():
        print("scheduler: retro: GITHUB_TOKEN is not set", file=sys.stderr)
        store.close()
        return 1

    try:
        rows = store.scorecard_rows(start, end)
        previous_rows = store.scorecard_rows(previous_start, start)
        card = scorecard.compute(rows, start, end)
        previous_card = scorecard.compute(previous_rows, previous_start, start)
        current = retro.classify(rows)
        previous = retro.classify(previous_rows)
        still_leased = sum(
            1 for row in store.lease_rows() if _in_window(row["dispatched_at"], start, end)
        )
        week_start = start.date()

        try:
            issues = github.fetch_label_all_states(
                args.repo, retro.RETRO_LABEL, token, client=client
            )
        except github.GitHubError as exc:
            print(
                retro.discord_text(
                    card, previous_card, [], week_start=week_start, dry_run=args.dry_run,
                    still_leased=still_leased, unsummarized=current.unsummarized,
                    previous=previous, failure=f"cannot list retro issues: {exc}",
                    cap=args.cap, repo=args.repo,
                )
            )
            return 3

        actions = retro.plan(
            current,
            previous,
            retro.known_classes(issues),
            week_start=week_start,
            repos=[repo.name for repo in config.repos],
            aliases=[alias for repo in config.repos for alias in repo.aliases],
            min_runs=args.min_runs,
            min_box_hours=args.min_box_hours,
            cap=args.cap,
        )
        for rank, action in enumerate(actions, 1):
            # Every class over the threshold, so the cron log has the whole list
            # when the Discord message has to shorten it.
            log.info(
                "retro: %d. %s %s (%d runs, %.1f box-h)",
                rank, action.kind, action.key, len(action.stat.runs), action.stat.box_hours,
            )
            if action.kind == "withheld":
                # The title and body are kept on the action for this line only; the
                # operator has to see what was suppressed, and it must not reach GitHub
                # or Discord. Never a token, and here never a body either.
                log.warning("retro: withheld %s: %s", action.key, action.why)

        done: set[int] = set()
        issued: dict[int, int] = {}
        failure: str | None = None
        if not args.dry_run:
            for index, action in enumerate(actions):
                try:
                    if action.kind == "comment" and action.issue is not None:
                        github.comment(
                            args.repo, action.issue, action.body or "", token, client=client
                        )
                        log.info("retro: commented on #%s for %s", action.issue, action.key)
                    elif action.kind in ("file", "regression"):
                        created = github.create_issue(
                            args.repo,
                            action.title or "",
                            action.body or "",
                            retro.ISSUE_LABELS,
                            token,
                            client=client,
                        )
                        issued[index] = created.number
                        log.info("retro: filed #%s for %s", created.number, action.key)
                    else:
                        continue
                except github.GitHubError as exc:
                    failure = str(exc)
                    break
                done.add(index)

        print(
            retro.discord_text(
                card,
                previous_card,
                actions,
                week_start=week_start,
                dry_run=args.dry_run,
                still_leased=still_leased,
                unsummarized=current.unsummarized,
                previous=previous,
                failure=failure,
                done=None if args.dry_run else done,
                issued=issued,
                cap=args.cap,
                repo=args.repo,
            )
        )
        return 3 if failure else 0
    finally:
        store.close()


def _in_window(stamp: str | None, start: datetime, end: datetime) -> bool:
    """Whether a stored ISO-8601 timestamp falls in `[start, end)`."""
    if not stamp:
        return False
    try:
        at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    return start <= at < end


def main(argv: Sequence[str] | None = None) -> int:
    """Entrypoint: validate the config first, then serve.

    A bad config is reported as one line naming the key and the process exits
    non-zero *before* binding the port, so a broken file fails the container's
    healthcheck instead of producing a service that is up and wrong. The database
    gets the same treatment: an unopenable `/data` is reported the same way, since
    a service that cannot persist what it sees should not claim to be healthy.

    `argv[0] == "resummarize"` dispatches to the offline rebuild instead of serving,
    so `python -m fabro_scheduler resummarize …` works inside the container with no
    second console script. `argv[0] == "retro"` does the same for the weekly retro
    (`docs/factory-retro/`), which the host cron wrapper runs. Logging is configured
    before either dispatch, so their `retro: ...` lines reach stderr and the cron log.
    """
    args_list = list(sys.argv[1:] if argv is None else argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    logging.getLogger("fabro_scheduler").setLevel(logging.INFO)
    # httpx logs every request at INFO, which duplicates this service's own line
    # for the same fetch; four repos a minute is ~11k lines a day of noise in
    # `docker compose logs`. The `github:` line carries the repo, the status, the
    # ETag and the rate limit, which is everything the request line had.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    if args_list[:1] == ["resummarize"]:
        return _resummarize(args_list[1:])
    if args_list[:1] == ["retro"]:
        return _retro(args_list[1:])
    parser = argparse.ArgumentParser(
        prog="fabro-scheduler",
        description="Owns admission to the coder instances.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help=(
            "path to repos.toml (default: $SCHEDULER_CONFIG, else "
            f"{DEFAULT_CONFIG_PATH})"
        ),
    )
    args = parser.parse_args(args_list)

    path = args.config or Path(
        os.environ.get("SCHEDULER_CONFIG") or DEFAULT_CONFIG_PATH
    )
    try:
        config = load_config(path)
    except ConfigError as exc:
        print(f"scheduler: cannot start: {exc}", file=sys.stderr)
        return 1

    try:
        store = Store(config.db_path)
    except sqlite3.Error as exc:
        print(
            f"scheduler: cannot start: {config.db_path}: {exc} "
            "(is the data volume mounted?)",
            file=sys.stderr,
        )
        return 1

    uvicorn.run(
        build_app(
            config,
            store,
            github_token=os.environ.get("GITHUB_TOKEN", ""),
            fabro_token=os.environ.get("FABRO_API_TOKEN", ""),
            disk_gate=DiskGate(
                config.dispatch_disk_paths,
                min_free_gb=config.dispatch_min_free_gb,
                hysteresis_gb=config.dispatch_disk_hysteresis_gb,
            ),
            start_poller=True,
            start_dispatch_loop=True,
            start_collector=True,
        ),
        host="0.0.0.0",  # decision 16: LAN-only, published by compose
        port=config.port,
        log_level="info",
    )
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised by `python -m`
    raise SystemExit(main())
