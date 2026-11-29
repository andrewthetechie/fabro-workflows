"""The run probe: cached per-lease task count and current stage for the page.

The queue page's "Coder instances" table shows two live facts about a running
run that fabro's run projection does not carry directly on the page render:

* the run's Task list and each Task's state (`/tmp/fabro/tasks.json`; see
  `progress.py` for the two conventions), and
* the workflow stage currently in progress (`review_merge.validate` etc.), linked
  to `.../runs/{id}/stages/{node}@{visit}`.

Both are read through the fabro API — the current stage from `GET /runs/{id}/
/stages`, the Task list from `GET /runs/{id}/sandbox/file?path=/tmp/fabro/
tasks.json` and, for a list with no statuses, its sibling `task_index`. The endpoint survives the fabro version
change (identical in 0.354 and 0.362), so this is the one channel that works on
both; it replaces an earlier design that `docker exec`'d into the sandbox over
the mounted Docker socket, which the scheduler no longer has (H6,
docs/fabro-upgrade/03).

Both sources are awkward to query per page load, and the operator wants them to
advance without hammering either fabro or a busy browser. So this is a
**background updater**: one thread refreshes an in-memory cache of per-run
`RunProgress` on a fixed beat, and the page renders from the cache synchronously
with no API work of its own.

This module is the **only reader of a sandbox in this service**, and that is
load-bearing rather than tidy: see the terminal-run rule below.

The sandbox files are read only while the run is live. Fabro's docker provider
answers `sandbox/file` on a STOPPED sandbox by starting the container again, and
nothing stops it a second time. A lease outlives its run by up to one reconcile
poll, so a beat that lands between the run's terminal state and the release
restarted the sandbox it read: 14 succeeded runs between 2026-09-26 and
2026-10-01 left `fabro-run-*` containers up for days, each started again 0.3-11s
after fabro stopped it, and `fabro-sandbox-sweep.sh` never removes a running
container. So `_probe` reads the run's status kind first and skips both file
reads once it is terminal.

The same rule is why the **scorecard** does not read the Task list itself. A
released run is what the collector summarizes, so every one of its reads would land
on a stopped sandbox, and the collector's 2-minute settle window is exactly when the
restart landed: 34 succeeded `ralph` runs on 2026-11-11 alone. So the beat below
counts the sources too and hands them to `LeaseStore.set_task_sources`, the release
carries them into `run_history`, and `collector` reads them from SQLite.

Interval guidance: stages last tens of seconds to minutes each, so a 30-second
beat keeps the display visibly current while making only ~4 API calls per beat
per leased coder instance (the stage list, the run status, and one or two sandbox
files), and there are at most four instances. That is a rounding error on a localhost
fabro API.
"""

from __future__ import annotations

import json
import logging
import threading
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from .fabro import FabroClient, status_kind
from .lease import LeaseStore
from .progress import Spent, Task, has_statuses, parse_tasks, phase_of, time_spent
from .reconcile import TERMINAL

log = logging.getLogger(__name__)

# The default beat. Configurable via SCHEDULER_RUN_PROBE_SECONDS so an operator
# can thin it out if it ever matters: at two boxes this is ~8 API calls a minute.
DEFAULT_INTERVAL_SECONDS = 30.0


@dataclass(frozen=True)
class RunProgress:
    """One run's live view, as of `fetched_at`.

    `stage_name`/`stage_visit` are the current stage's node_id and visit
    (`review_merge.validate` / `1`); the page links to
    `.../stages/{stage_name}@{stage_visit}`. `tasks_total` is the decomposed-task
    count or `None` when the sandbox is not ready or not reachable. `tasks` is the same
    list one entry per Task, `phase` the step the current stage belongs to, and `spent`
    the stage list's wall time by estimate part (`progress.time_spent`).
    """

    run_id: str
    status: str | None  # the current stage's status ("running"/"succeeded"/...)
    stage_name: str | None
    stage_visit: int | None
    tasks_completed: int | None  # completed / `tasks_total`, as `fabro-run-status.sh`
    tasks_total: int | None  # the decomposed-task count; can grow with extra review
    fetched_at: datetime
    error: str | None = None
    tasks: tuple[Task, ...] = ()
    phase: str | None = None
    spent: Spent = Spent()


class RunProbe:
    """The cache and its updater thread.

    Split for the same reason `DispatchLoop` is: `tick()` never touches a thread,
    so a test drives one refresh by hand with fake fabro/docker objects, and
    `start()`/`stop()` own the thread.
    """

    def __init__(
        self,
        fabro: FabroClient | None,
        leases: LeaseStore,
        *,
        interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
    ) -> None:
        # `fabro` may be None: the page still renders (columns show "—"), it just
        # never fills. There is no separate transport object: both the stage list
        # and the sandbox files come from the fabro API.
        self._fabro = fabro
        self._leases = leases
        self._interval = interval_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # Written only under `_lock`; the page reads via `_lock`.
        self._lock = threading.Lock()
        self._snapshots: dict[str, RunProgress] = {}
        # The last Task-source JSON written per leased run, so a beat that saw no
        # change writes nothing. Same lifetime as `_snapshots`.
        self._sources_written: dict[str, str] = {}

    @property
    def interval_seconds(self) -> float:
        return self._interval

    def snapshot(self, run_id: str) -> RunProgress | None:
        with self._lock:
            return self._snapshots.get(run_id)

    # -- one beat ------------------------------------------------------------

    def tick(self) -> None:
        """Refresh every active lease's view, then prune ones that ended."""
        active = self._leases.active()
        active_ids = {lease.run_id for lease in active}

        with self._lock:
            for run_id in list(self._snapshots):
                if run_id not in active_ids:
                    del self._snapshots[run_id]
            for run_id in list(self._sources_written):
                if run_id not in active_ids:
                    del self._sources_written[run_id]

        for lease in active:
            try:
                progress = self._probe(lease.run_id, lease.workflow)
            except Exception as exc:  # noqa: BLE001 - one run must not block the beat
                log.warning("run-probe: %s: %s", lease.run_id, exc)
                progress = RunProgress(
                    run_id=lease.run_id,
                    status=None,
                    stage_name=None,
                    stage_visit=None,
                    tasks_completed=None,
                    tasks_total=None,
                    fetched_at=datetime.now(UTC),
                    error=str(exc),
                )
            with self._lock:
                self._snapshots[lease.run_id] = progress

    def _probe(self, run_id: str, workflow: str) -> RunProgress:
        stages = self._fabro.get_stages(run_id) if self._fabro is not None else []
        stage_name, stage_visit, status = self._current_stage(stages)
        completed, total, tasks = None, None, ()
        if self._run_is_live(run_id):
            completed, total, sources, tasks = self._task_progress(run_id)
            self._record_task_sources(run_id, sources)
        return RunProgress(
            run_id=run_id,
            status=status,
            stage_name=stage_name,
            stage_visit=stage_visit,
            tasks_completed=completed,
            tasks_total=total,
            fetched_at=datetime.now(UTC),
            tasks=tasks,
            phase=phase_of(workflow, stage_name),
            spent=time_spent(workflow, stages),
        )

    def _run_is_live(self, run_id: str) -> bool:
        """Whether the run is not yet terminal, so its sandbox may be read.

        A terminal run's sandbox is stopped, and reading a file from it would start
        it again (see the module docstring). A `get_run` error propagates to
        `tick`, which records it for this run alone.
        """
        if self._fabro is None:
            return False
        return status_kind(self._fabro.get_run(run_id)) not in TERMINAL

    def _current_stage(
        self, stages: list[dict]
    ) -> tuple[str | None, int | None, str | None]:
        """The most recent not-finished stage: in progress if any, else the last.

        A run spends a moment between stages with none marked `running`, so the
        fallback (last by `started_at`) keeps the column from flickering to "—".
        """
        if not stages:
            return None, None, None
        running = [s for s in stages if s.get("status") == "running"]
        pool = running or stages
        current = max(pool, key=lambda s: s.get("started_at") or "")
        visit = current.get("visit")
        return (
            current.get("node_id"),
            visit if isinstance(visit, int) else None,
            current.get("status"),
        )

    def _task_progress(
        self, run_id: str
    ) -> tuple[int | None, int | None, Counter[str], tuple[Task, ...]]:
        """`(completed, total, sources, tasks)`, all empty before there is a Task list.

        `total` is the length of `tasks.json` — the authority on the task list, so
        it reflects any growth from an extra review. `completed` counts the Tasks
        marked `passed` when the list carries statuses (`ralph`, `ralph-v2`), and
        otherwise comes from `task_index` (`backlog`, which bumps it as a Task is
        selected, so `index - 1` are done); `task_index` is read only then.
        `sources` counts the same list by each Task's `source` field, which is what
        the scorecard's "Tasks by source" line wants and what `_record_task_sources`
        carries to the release. Both files are read through the fabro API by absolute
        sandbox path (verified against 0.354; a relative path resolves under the
        working dir and 404s). A missing file (404/409 → `None`), an unparsable
        `tasks.json`, or a `tasks.json` that is not a JSON array reads as "—" and an
        empty Counter.
        """
        nothing: tuple[None, None, Counter[str], tuple[Task, ...]] = (
            None, None, Counter(), ()
        )
        if self._fabro is None:
            return nothing
        raw_tasks = self._fabro.read_sandbox_file(run_id, "/tmp/fabro/tasks.json")
        if raw_tasks is None:
            return nothing  # not found, or no active sandbox: no Task list yet
        try:
            raw = json.loads(raw_tasks)
        except ValueError:
            return nothing
        if not isinstance(raw, list):
            return nothing
        sources = Counter(
            str(task.get("source") or "unknown")
            for task in raw
            if isinstance(task, Mapping)
        )
        index = 0
        if not has_statuses(raw):
            raw_index = self._fabro.read_sandbox_file(run_id, "/tmp/fabro/task_index")
            try:
                index = int((raw_index or "").strip())
            except ValueError:
                index = 0
        tasks = parse_tasks(raw, index)
        completed = sum(1 for task in tasks if task.state == "passed")
        return completed, len(raw), sources, tasks

    def _record_task_sources(self, run_id: str, sources: Mapping[str, int]) -> None:
        """Hand the live Task-source counts to the lease, once per change.

        Never an empty write: no counts means this beat read no `tasks.json`, and
        storing `{}` would replace an earlier real read with a loss. The list grows as
        the loop adds Refute and review Tasks, so the last live beat wins.
        """
        if not sources:
            return
        encoded = json.dumps(dict(sources), sort_keys=True)
        if self._sources_written.get(run_id) == encoded:
            return
        if self._leases.set_task_sources(run_id, sources):
            self._sources_written[run_id] = encoded

    # -- the thread ----------------------------------------------------------

    def start(self) -> None:
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="fabro-scheduler-runprobe", daemon=True
        )
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                log.exception("run-probe beat failed; will retry next interval")
            self._stop.wait(self._interval)

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None
