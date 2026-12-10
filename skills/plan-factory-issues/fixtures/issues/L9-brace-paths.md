# feat(reports): scheduled report exports in three formats

Operators schedule a report and receive it as CSV, JSON or XLSX.

## Context

Verified facts at `main` (2026-12-09). Proposals are under *Requirements*.

- `src/reports/service.py:12` defines `run_report(session, report_id)`, which returns rows.
- `tests/reports/test_service.py:8` is the pattern for service tests.

## Requirements

1. A report can be exported as CSV, JSON or XLSX, on demand and on a schedule.

## Acceptance criteria

- [ ] `GET /reports/3/export.csv` returns status 200 and `Content-Type: text/csv`.
- [ ] `GET /reports/3/export.json` returns status 200 and `Content-Type: application/json`.
- [ ] A schedule with `cron = "0 6 * * *"` creates one export a day.

## Non-goals

- Emailing the export.

## Test expectations

- Test count: 9.
- `tests/reports/test_export.py` (pytest): a report with rows `("a", 1)` and `("b", 2)` exports to
  `a,1` / `b,2` as CSV.

## Expected files

The files below are expected, each with its reason; the coder may also edit what the change needs.

- `src/reports/export/{base,csv,json,xlsx}.py`: one exporter per format, and their base class.
- `src/reports/{routes,schedule,service}.py`: the routes, the schedule and the dispatch.
- `src/reports/routes.py`: the same file, named again on its own; it counts once.

## Task map

1. The exporters and their base class, requirement 1.
2. The routes and the dispatch (`src/reports/routes.py`, `src/reports/service.py`), requirement 1.
3. The schedule (`src/reports/schedule.py`), requirement 1.
