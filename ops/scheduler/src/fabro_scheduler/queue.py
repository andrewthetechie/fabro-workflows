"""The queue: what is waiting, and in what order.

`rank()` is the whole point of this module. The order it produces is the order
the page shows **and** the order draft 08 dispatches from, so there is exactly one
definition of "next" in the system.

The order, from overview decisions 4 and 5:

1. **Override** — an item the operator bumped to the front (draft 11). Ascending
   rank, so repeated bumps put the newest first. Read from the `overrides` table,
   which is the operator's click and not repo policy: it lives in the scheduler's
   database, is one issue wide, and is cleared when the item is dispatched.
1b. **`priority` label** — an item carrying the GitHub label `priority`, oldest
   `first_seen` first (ADR 0011). Unlike an Override it lives on the issue, so it is
   visible on GitHub, survives a scheduler rebuild, and can be set by the remainder
   promoter as well as by the operator. It is not repo priority.
2. **Starvation ceiling** — anything that has waited longer than `T` (default 4h)
   jumps ahead of everything that has not, oldest first. Deliberately a cliff and
   not an aging score: the claim the operator can check by looking is "nothing
   waits more than `T`", and a score cannot be checked by looking.
3. Everyone else, by **repo priority ascending** — a signed integer where
   *smaller is more urgent*, so `-99` beats `0` beats `7` — then by issue number
   ascending.

Note what tier 2 does **not** do: it does not re-sort within itself by priority.
Once an item is past the ceiling, its repo's priority is irrelevant to it, because
the ceiling is the "nothing waits longer than this" guarantee and letting priority
reorder that tier would let a low-priority repo's item wait longer than `T`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from .config import PRECHECK_HOLD_PREFIX, RepoConfig
from .github import PRIORITY_LABEL, Issue
from .store import Store


# Decision 5's `T`. Anything waiting strictly longer than this jumps the front.
DEFAULT_STARVATION_CEILING = timedelta(hours=4)


@dataclass(frozen=True)
class QueueItem:
    """One issue, with the two facts that decide where it sorts."""

    issue: Issue
    repo_priority: int
    override_rank: int | None  # the operator's "next" mark, or None
    waited: timedelta


@dataclass(frozen=True)
class RepoStatus:
    """One schedulable repo's config plus the state of its inventory.

    The page and `GET /api/repos` render `stale` and `pending` from here, which is
    why the two flags are properties rather than template conditionals: an empty
    queue and an unreachable GitHub must not look the same to the operator.
    """

    name: str
    priority: int
    enabled: bool
    item_count: int
    etag: str | None
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None

    @property
    def stale(self) -> bool:
        """Its most recent fetch failed. It still shows the items it had."""
        return self.last_error is not None

    @property
    def pending(self) -> bool:
        """Never fetched successfully yet — a cold start, not a failure."""
        return self.last_success_at is None and self.last_error is None


def repo_statuses(
    repos: Sequence[RepoConfig], store: Store
) -> list[RepoStatus]:
    """Inventory state for each schedulable repo, in scheduling order."""
    counts = store.issue_counts()
    statuses = []
    for repo in repos:
        state = store.fetch_state(repo.name)
        statuses.append(
            RepoStatus(
                name=repo.name,
                priority=repo.priority,
                enabled=repo.enabled,
                item_count=counts.get(repo.name, 0),
                etag=state.etag if state else None,
                last_attempt_at=state.last_attempt_at if state else None,
                last_success_at=state.last_success_at if state else None,
                last_error=state.last_error if state else None,
            )
        )
    return statuses


# The four rank tiers (factory-mcp C3, O8), in dispatch order, highest first.
# `rank` builds its groups by calling `rank_tier`, so the tier an item is
# published with and the group it sorts in cannot disagree.
RANK_TIERS = ("override", "priority_label", "past_ceiling", "repo_priority")


def rank_tier(item: QueueItem, ceiling: timedelta) -> str:
    """The one tier `item` sorts in: the rule that placed it in dispatch order.

    The precedence is `rank`'s own: an Override beats the `priority` label, the
    label beats the ceiling, and everything else waits on repo priority. Each
    item is in exactly one tier.
    """
    if item.override_rank is not None:
        return "override"
    if PRIORITY_LABEL in item.issue.labels:
        return "priority_label"
    if item.waited > ceiling:
        return "past_ceiling"
    return "repo_priority"


def rank(items: Sequence[QueueItem], ceiling: timedelta) -> list[QueueItem]:
    """Return `items` in dispatch order. Does not mutate its argument."""
    tiers: dict[str, list[QueueItem]] = {name: [] for name in RANK_TIERS}
    for item in items:
        tiers[rank_tier(item, ceiling)].append(item)
    overridden = sorted(
        tiers["override"],
        key=lambda item: (item.override_rank, item.issue.number),
    )
    prioritized = sorted(
        tiers["priority_label"],
        key=lambda item: (item.issue.first_seen, item.issue.number),
    )
    past_ceiling = sorted(
        tiers["past_ceiling"],
        key=lambda item: (item.issue.first_seen, item.issue.number),
    )
    by_repo_priority = sorted(
        tiers["repo_priority"],
        key=lambda item: (item.repo_priority, item.issue.number),
    )
    return overridden + prioritized + past_ceiling + by_repo_priority


def holding_labels(issue: Issue) -> list[str]:
    """The `precheck-*` labels an issue carries, sorted. `[]` when it is not held.

    A held issue is one the precheck said not to run (`already_done`, `contradiction`, `unclear`
    or `blocked`) and a human has not released (D20). The label decides, not the scheduler's
    switch: a switch turned off stops *new* holds, and must never silently release the ones
    already on an issue. Removing one is the operator's, except `precheck-blocked`, which the
    inventory drops when its blocker closes (`precheck.release_blocked`).
    """
    return sorted(
        name for name in issue.labels
        if isinstance(name, str) and name.startswith(PRECHECK_HOLD_PREFIX)
        and len(name) > len(PRECHECK_HOLD_PREFIX)
    )


def build_queue(
    repos: Sequence[RepoConfig],
    store: Store,
    now: datetime,
    ceiling: timedelta = DEFAULT_STARVATION_CEILING,
) -> list[QueueItem]:
    """The ranked queue over `repos`, from whatever the store currently holds.

    `repos` must already be the schedulable set (`enabled = false` rows excluded —
    `SchedulerConfig.schedulable_repos()`), because this is what draft 08 will
    dispatch from. Any cached item whose repo is not in `repos` is dropped: an
    issue in a repo that is no longer scheduled for, or that has been disabled,
    must not appear as work waiting.
    """
    priorities = {repo.name: repo.priority for repo in repos}
    # One SELECT for every override, keyed by `(repo, number)`. A cached issue with
    # no row is simply not overridden. Deliberately **not** filtered by repo here:
    # an override for an issue that has since left the cache is unreachable anyway,
    # because only cached issues become items.
    overrides = store.override_ranks()

    items = []
    for issue in store.issues():
        priority = priorities.get(issue.repo)
        if priority is None:
            continue
        if holding_labels(issue):
            # Held by the precheck (D20): out of the queue until a human removes the label. Not
            # counted, not ranked, and not dispatched — the page lists it with the label as the
            # reason (`Store.held_issues`).
            continue
        items.append(
            QueueItem(
                issue=issue,
                repo_priority=priority,
                override_rank=overrides.get((issue.repo, issue.number)),
                waited=now - issue.first_seen,
            )
        )

    return rank(items, ceiling)
