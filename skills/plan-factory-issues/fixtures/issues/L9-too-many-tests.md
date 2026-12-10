# feat(inventory): port the stock rules from the legacy module

The stock rules in the legacy module behave the same in the new inventory service.

## Context

Verified facts at `main` (2026-12-09). Proposals are under *Requirements*.

- `legacy/stock.py:1` holds the rules; `tests/legacy/test_stock.py` has 41 tests that cover them.
- `src/inventory/service.py:5` defines `class StockService`, which has no rules yet.

## Requirements

1. Every rule in `legacy/stock.py` is available on `StockService` with the same results.

## Acceptance criteria

- [ ] `StockService.reserve(sku="A1", qty=3)` on a stock of 2 raises `InsufficientStock`.
- [ ] `StockService.reserve(sku="A1", qty=2)` on a stock of 2 leaves a stock of 0.

## Non-goals

- Removing `legacy/stock.py`.

## Test expectations

- Test count: 41.
- `tests/inventory/test_stock.py` (pytest) ports the 41 tests of `tests/legacy/test_stock.py`.

## Expected files

- `src/inventory/service.py`: the rules.
- `tests/inventory/test_stock.py`: new, the ported tests.

## Task map

1. Reservation rules and their tests (`src/inventory/service.py`, `tests/inventory/test_stock.py`).
2. Adjustment rules and their tests (same files).
