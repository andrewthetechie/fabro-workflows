"""The run probe: mapping a lease's run to its live task count and stage.

The probe reads two things through the fabro API — the current stage from
`GET /runs/{id}/stages` and the decomposed-task count from
`GET /runs/{id}/sandbox/file` (absolute sandbox paths, H6) — and caches them per
run. These tests drive `RunProbe.tick()` by hand with a fake fabro client,
exactly as `DispatchLoop.tick()` is tested elsewhere.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fabro_scheduler.lease import Lease, LeaseStore
from fabro_scheduler.probe import RunProgress, RunProbe
from fabro_scheduler.store import RunOutcome, Store

NOW = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)

TASKS = "/tmp/fabro/tasks.json"
INDEX = "/tmp/fabro/task_index"


def _lease(store: Store, run_id: str = "01MRUN") -> None:
    LeaseStore(store).acquire(
        Lease(
            coder_pool="coders-a",
            repo="andrewthetechie/writers-app",
            issue_number=42,
            run_id=run_id,
            dispatched_at=datetime.now(UTC),
        )
    )


class FakeFabro:
    """A fabro client that never touches the network.

    `files` maps an absolute sandbox path to its body, or omits it entirely to
    stand in for fabro's `404` (file not found) / `409` (no active sandbox),
    which `read_sandbox_file` turns into `None` — the probe reads that as "—".
    """

    def __init__(self, stages=None, files: dict[str, str] | None = None, kind="running"):
        self.stages = stages or []
        self.files = files or {}
        self.kind = kind
        self.reads: list[str] = []

    def get_run(self, run_id):
        return {"lifecycle": {"status": {"kind": self.kind}}}

    def get_stages(self, run_id):
        return self.stages

    def read_sandbox_file(self, run_id, path):
        self.reads.append(path)
        return self.files.get(path)


def _stages() -> list[dict]:
    return [
        {"node_id": "claim", "visit": 1, "status": "succeeded", "started_at": "t1"},
        {"node_id": "coder", "visit": 1, "status": "running", "started_at": "t2"},
    ]


def test_probe_reads_task_count_and_current_stage(tmp_path):
    store = Store(tmp_path / "scheduler.db")
    _lease(store)
    # tasks.json has 3 entries, task_index 2 → 1 completed of 3 total.
    fabro = FakeFabro(
        stages=_stages(),
        files={TASKS: "[{},{},{}]", INDEX: "2"},
    )

    probe = RunProbe(fabro, LeaseStore(store))
    probe.tick()

    snap = probe.snapshot("01MRUN")
    assert snap is not None
    assert snap.tasks_total == 3
    assert snap.tasks_completed == 1
    assert snap.stage_name == "coder"
    assert snap.stage_visit == 1
    assert snap.status == "running"


def test_probe_counts_completed_as_index_minus_one(tmp_path):
    store = Store(tmp_path / "scheduler.db")
    _lease(store)
    # index 6, total 10 → 5 completed of 10.
    probe = RunProbe(
        FakeFabro(
            stages=_stages(),
            files={TASKS: "[" + ",".join("{}" for _ in range(10)) + "]", INDEX: "6"},
        ),
        LeaseStore(store),
    )

    probe.tick()

    snap = probe.snapshot("01MRUN")
    assert (snap.tasks_completed, snap.tasks_total) == (5, 10)


def test_probe_reports_no_tasks_before_decompose(tmp_path):
    store = Store(tmp_path / "scheduler.db")
    _lease(store)
    # No tasks.json yet (404) — the run is still in prep/decompose.
    probe = RunProbe(FakeFabro(stages=_stages(), files={}), LeaseStore(store))

    probe.tick()

    snap = probe.snapshot("01MRUN")
    assert (snap.tasks_completed, snap.tasks_total) == (None, None)


def test_probe_reports_no_tasks_without_an_active_sandbox(tmp_path):
    store = Store(tmp_path / "scheduler.db")
    _lease(store)
    # 409 in fabro → read_sandbox_file returns None → "—", same as a missing file.
    probe = RunProbe(FakeFabro(stages=_stages(), files={}), LeaseStore(store))

    probe.tick()

    snap = probe.snapshot("01MRUN")
    assert (snap.tasks_completed, snap.tasks_total) == (None, None)


def test_probe_defaults_index_to_zero_when_task_index_missing(tmp_path):
    store = Store(tmp_path / "scheduler.db")
    _lease(store)
    # tasks.json present but no task_index yet → 0 completed of 3.
    probe = RunProbe(
        FakeFabro(stages=_stages(), files={TASKS: "[{},{},{}]"}),
        LeaseStore(store),
    )

    probe.tick()

    snap = probe.snapshot("01MRUN")
    assert (snap.tasks_completed, snap.tasks_total) == (0, 3)


def test_probe_reads_a_malformed_tasks_json_as_no_decompose(tmp_path):
    store = Store(tmp_path / "scheduler.db")
    _lease(store)
    # Not JSON, or not an array → (None, None).
    for bad in ("not json", "{}", '"a string"'):
        probe = RunProbe(
            FakeFabro(stages=_stages(), files={TASKS: bad}),
            LeaseStore(store),
        )
        probe.tick()
        snap = probe.snapshot("01MRUN")
        assert (snap.tasks_completed, snap.tasks_total) == (None, None)


def test_probe_clamps_completed_when_total_shrinks(tmp_path):
    store = Store(tmp_path / "scheduler.db")
    _lease(store)
    # index 8 but total consolidated to 3 → never show 7/3.
    probe = RunProbe(
        FakeFabro(stages=_stages(), files={TASKS: "[{},{},{}]", INDEX: "8"}),
        LeaseStore(store),
    )

    probe.tick()

    snap = probe.snapshot("01MRUN")
    assert (snap.tasks_completed, snap.tasks_total) == (3, 3)


def test_probe_falls_back_when_no_stage_is_running(tmp_path):
    store = Store(tmp_path / "scheduler.db")
    _lease(store)
    stages = [
        {"node_id": "claim", "visit": 1, "status": "succeeded", "started_at": "t1"},
        {"node_id": "prep", "visit": 1, "status": "succeeded", "started_at": "t2"},
    ]
    # tasks.json has 2 entries, no task_index yet → 0 completed of 2.
    probe = RunProbe(
        FakeFabro(stages=stages, files={TASKS: "[{},{}]"}),
        LeaseStore(store),
    )

    probe.tick()

    snap = probe.snapshot("01MRUN")
    assert snap.stage_name == "prep"  # the most recent, even though finished
    assert (snap.tasks_completed, snap.tasks_total) == (0, 2)


def test_probe_prunes_a_released_lease(tmp_path):
    store = Store(tmp_path / "scheduler.db")
    _lease(store, run_id="01MRUN")
    probe = RunProbe(
        FakeFabro(files={TASKS: "[{},{}]", INDEX: "1"}),
        LeaseStore(store),
    )
    probe.tick()
    assert probe.snapshot("01MRUN") is not None

    # Dispatch elsewhere never touches this store again; release ends the lease.
    LeaseStore(store).release("01MRUN")
    probe.tick()

    assert probe.snapshot("01MRUN") is None


def test_probe_never_reads_the_sandbox_of_a_terminal_run(tmp_path):
    # A lease outlives its run by up to one reconcile poll. Reading a file from the
    # stopped sandbox in that window makes fabro start the container again, and
    # nothing stops it: 14 succeeded runs leaked running sandboxes that way.
    for kind in ("succeeded", "failed", "dead"):
        store = Store(tmp_path / f"{kind}.db")
        _lease(store)
        fabro = FakeFabro(stages=_stages(), files={TASKS: "[{},{}]", INDEX: "2"}, kind=kind)

        probe = RunProbe(fabro, LeaseStore(store))
        probe.tick()

        snap = probe.snapshot("01MRUN")
        assert fabro.reads == [], kind
        assert snap is not None and snap.error is None
        assert snap.tasks_total is None and snap.tasks_completed is None
        assert snap.stage_name == "coder"


def test_probe_still_reads_the_sandbox_of_a_live_run(tmp_path):
    store = Store(tmp_path / "scheduler.db")
    _lease(store)
    fabro = FakeFabro(stages=_stages(), files={TASKS: "[{},{}]", INDEX: "2"}, kind="running")

    RunProbe(fabro, LeaseStore(store)).tick()

    assert fabro.reads == [TASKS, INDEX]


# --- the Task list's `source` counts, which the scorecard may only read from the DB --
#
# `collector.py` summarizes RELEASED runs, and reading a file from a stopped sandbox
# makes fabro start it again with nothing left to stop it. So the live beat below is the
# one that counts the sources, and it hands them down the same path `workflow` takes:
# lease -> release -> `run_history`.

SOURCES = '[{"source":"plan"},{"source":"plan"},{"source":"refute"}]'


def _lease_sources(store: Store, run_id: str = "01MRUN") -> str | None:
    """The lease's `task_sources` column, or None when there is no such lease."""
    row = store._conn.execute(
        "SELECT task_sources FROM leases WHERE run_id = ?", (run_id,)
    ).fetchone()
    return None if row is None else row["task_sources"]


def _live_probe(store: Store, files: dict[str, str]) -> RunProbe:
    return RunProbe(
        FakeFabro(stages=_stages(), files=files, kind="running"), LeaseStore(store)
    )


def test_probe_records_the_task_sources_on_the_lease(tmp_path):
    store = Store(tmp_path / "scheduler.db")
    _lease(store)

    _live_probe(store, {TASKS: SOURCES, INDEX: "2"}).tick()

    assert _lease_sources(store) == '{"plan": 2, "refute": 1}'


def test_the_recorded_counts_survive_the_release_into_history(tmp_path):
    # The release copies the lease's column into `run_history`, where the collector is
    # allowed to find it. Without that copy the C12 line would go back to a sandbox read.
    store = Store(tmp_path / "scheduler.db")
    _lease(store)
    _live_probe(store, {TASKS: SOURCES, INDEX: "2"}).tick()

    LeaseStore(store).archive_and_release("01MRUN", RunOutcome(kind="succeeded"))

    assert store.history_task_sources("01MRUN") == {"plan": 2, "refute": 1}


def test_probe_records_nothing_for_a_terminal_run(tmp_path):
    # Same rule as the read above, one layer further down: a beat that landed after the
    # terminal state must leave no state behind for the release to carry.
    for kind in ("succeeded", "failed", "dead"):
        store = Store(tmp_path / f"{kind}.db")
        _lease(store)
        RunProbe(
            FakeFabro(stages=_stages(), files={TASKS: SOURCES}, kind=kind),
            LeaseStore(store),
        ).tick()

        assert _lease_sources(store) is None, kind


def test_a_beat_that_reads_nothing_keeps_the_earlier_counts(tmp_path):
    # `tasks.json` is missing until decompose writes it, and the list only grows after
    # that. An empty read is "no information", so it must not clear what was stored.
    store = Store(tmp_path / "scheduler.db")
    _lease(store)
    _live_probe(store, {TASKS: SOURCES}).tick()

    _live_probe(store, {}).tick()

    assert _lease_sources(store) == '{"plan": 2, "refute": 1}'


def test_probe_writes_the_counts_only_when_they_change(tmp_path):
    # Two boxes, a beat every 30 seconds, all day: the beat writes when the Task list
    # grew and not when it did not. One long-lived probe, because the whole point is
    # that the memory of what it already wrote lives in the updater thread.
    store = Store(tmp_path / "scheduler.db")
    _lease(store)
    writes: list[str] = []

    class Counting(LeaseStore):
        def set_task_sources(self, run_id, sources):
            writes.append(run_id)
            return super().set_task_sources(run_id, sources)

    fabro = FakeFabro(stages=_stages(), files={TASKS: '[{"source":"plan"}]'}, kind="running")
    probe = RunProbe(fabro, Counting(store))

    beats = [
        ("[{\"source\":\"plan\"}]", 1),  # first real read
        ("[{\"source\":\"plan\"}]", 1),  # unchanged
        ("[{\"source\":\"plan\"},{\"source\":\"refute\"}]", 2),  # the list grew
        ("[{\"source\":\"plan\"},{\"source\":\"refute\"}]", 2),  # unchanged again
    ]
    for body, expected in beats:
        fabro.files = {TASKS: body}
        probe.tick()
        assert len(writes) == expected, body

    assert _lease_sources(store) == '{"plan": 1, "refute": 1}'


def test_history_task_sources_reads_a_missing_or_broken_value_as_empty(tmp_path):
    # Never a crash and never a fake zero: "not measured" is what the scorecard shows.
    store = Store(tmp_path / "scheduler.db")
    cases = {
        "01NULLVAL": None,
        "01EMPTYV": "",
        "01SPACES1": "   ",
        "01NOTJSON": "not json",
        "01ANARRAY": "[]",
        "01NOTINTS": '{"plan": "two"}',
        "01NOTDICT": "3",
    }
    for i, (run_id, raw) in enumerate(cases.items()):
        store.acquire_lease(
            coder_pool=f"pool{i}",
            repo="andrewthetechie/writers-app",
            issue_number=i + 1,
            run_id=run_id,
            dispatched_at=NOW,
        )
        store.archive_and_release_lease(run_id, RunOutcome(kind="succeeded"))
        store._conn.execute(
            "UPDATE run_history SET task_sources = ? WHERE run_id = ?", (raw, run_id)
        )
    store._conn.commit()

    for run_id in cases:
        assert store.history_task_sources(run_id) == {}, run_id
    # A run with no `run_history` row at all is the same answer.
    assert store.history_task_sources("01NEVERDISPATCHED") == {}


def test_a_released_lease_stops_being_written(tmp_path):
    # The de-duplication cache must not outlive the lease, or a re-dispatched run id
    # would be compared against a value from its previous life.
    store = Store(tmp_path / "scheduler.db")
    _lease(store)
    probe = _live_probe(store, {TASKS: SOURCES})
    probe.tick()
    LeaseStore(store).release("01MRUN")

    probe.tick()

    assert probe._sources_written == {}


# --- ralph's Task statuses ----------------------------------------------------------


def test_probe_counts_a_ralph_list_by_status_and_does_not_read_the_index(tmp_path):
    store = Store(tmp_path / "scheduler.db")
    LeaseStore(store).acquire(
        Lease(
            coder_pool="coders-a",
            repo="andrewthetechie/writers-app",
            issue_number=42,
            run_id="01MRUN",
            dispatched_at=datetime.now(UTC),
            workflow="ralph-v2",
        )
    )
    fabro = FakeFabro(
        stages=[
            {"node_id": "plan", "status": "succeeded", "started_at": "t1", "wall_time_ms": 60000},
            {"node_id": "task_review", "status": "running", "started_at": "t2", "wall_time_ms": 30000},
        ],
        # The index lags in ralph-v2: `record` writes it before the review decides.
        files={
            TASKS: '[{"id":"t1","status":"passed"},{"id":"t2","status":"passed"},'
            '{"id":"t3","title":"third","status":"reviewing"}]',
            INDEX: "1",
        },
    )

    probe = RunProbe(fabro, LeaseStore(store))
    probe.tick()

    snap = probe.snapshot("01MRUN")
    assert (snap.tasks_completed, snap.tasks_total) == (2, 3)
    assert [task.state for task in snap.tasks] == ["passed", "passed", "reviewing"]
    assert snap.phase == "build"
    assert snap.spent.plan.total_seconds() == 60
    assert snap.spent.build.total_seconds() == 30
    assert INDEX not in fabro.reads
