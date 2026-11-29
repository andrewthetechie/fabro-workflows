# 05 · The scheduler reads run events through one adapter

## Outcome

`ops/scheduler/src/fabro_scheduler/stream.py` reads `GET /runs/{id}/events` on 0.362 and on
0.423, and yields the 0.362-shaped records of contract C1. Every scheduler reader of events uses
it. The summary, calibration, sharpening, measure, retro and reconcile paths give the same
results for a 0.423 run as for a 0.362 run of the same shape. The scheduler deploys with it
before cutover, and on 0.362 it changes nothing.

## Why

0.423 replaced the event list with the Petri run stream: new names, a new cursor and no tail
read (F13, F14). The scheduler reads events in at least six places. One adapter keeps the
change in one module. The readers and their fixtures stay as they are, and a test of the adapter
proves both shapes.

## Read first

- Rule 8 of the overview. The scheduler UI work that was uncommitted on 2026-11-29 must be
  committed or deployed first. Check `git status ops/scheduler`.
- `fixtures/` and `probe-report.md` (task 01), especially U2 (agent events), U4 (requeue facts)
  and U6 (timeouts and cancels).
- These files whole: `fabro.py` (`run_events`, the paged reader near line 440, the failure
  category reader near line 365 and its docstring), `summary.py` (every `event.get("event")`
  branch), `calibration.py` and `sharpen.py` (the `record` node's `context_updates`),
  `reconcile.py` (`should_requeue`, `_last_failure`), `measure.py`, `retro.py`, `collector.py`.
- `grep -rn 'events' ops/scheduler/src/fabro_scheduler/*.py` for any reader this list misses.

## Steps

1. **The adapter.** `stream.py` exposes one iterator, `events(api, token, run_id, *, client,
   timeout)`. It yields dicts in the 0.362 shape: `{seq, ts, event, node_id, properties}`.
   - Page 1 decides the shape (C1, detection). On 0.362, page with `since_seq` as `fabro.py`
     does today, and yield the records unchanged.
   - On 0.423, page with `after=<last stream_seq>` and `limit=1000` while `meta.has_more` is
     true. Apply C1's translation table. Drop every item the table does not name.
   - Keep `fabro.py`'s page cap (`MAX_EVENT_PAGES`) and its error when the cap is reached.
   - Map a failure class to a category with the table in C1, as task 01 finalized it. Log an
     unmapped class once per run at `INFO`.
2. **The readers.** Replace each direct read of `/runs/{id}/events` with `stream.events`:
   - `fabro.py`'s failure-category reader. It cannot read `order=desc` on 0.423. It reads the
     whole stream and keeps the **last** failure, which is the rule its docstring states. If
     task 01 found the category or the class in a platform record or in the run projection,
     read that instead, because one call is cheaper than a whole stream.
   - `summary.py`, `calibration.py`, `sharpen.py` and every other reader the grep finds.
3. **Requeue reasons.** `reconcile.REQUEUE_REASONS` keys on the lifecycle `reason`
   (`terminated`, `cancelled`). Confirm both spellings against U4. If 0.423 spells them
   differently, accept both spellings.
4. **Agent events.** `summary.py` reads tool calls (the Refuter's `criteria` arguments), LLM
   start times and failovers. Use the U2 fixtures to fill the `agent.*` row of C1. Then confirm
   that `summary.py`'s counters give the same values on a 0.423 agent stage as on a 0.362 stage.
   If a 0.362 fact has no 0.423 source, the counter returns `None`. Record the gap in the report
   and in the overview's C1 table. Never return a wrong number.
5. **Tests.**
   - `tests/test_stream.py`: the 0.362 pages that the scheduler tests already use, and the
     0.423 pages from `fixtures/`. For each 0.423 page, assert the translated records that C1
     specifies.
   - For each reader, add a test that feeds a 0.423 fixture through the adapter and checks the
     reader's result. Change no existing test.
6. **Deploy.** `make deploy-scheduler`. Confirm on 0.362 that the next summarized run's
   `run_summary` row is equal in content to the rows from before the deploy (compare one run of
   each workflow).

## Acceptance criteria

- `grep -rn '"/runs/{run_id}/events"\|/events"' ops/scheduler/src` finds only `stream.py`.
- The scheduler's tests pass. The new tests cover each C1 row that a reader uses.
- Deployed before task 09, with one day of 0.362 summaries unchanged.

## Report
