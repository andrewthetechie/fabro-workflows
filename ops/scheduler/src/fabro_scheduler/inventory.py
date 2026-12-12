"""The 60-second inventory loop: GitHub → the ETag-aware cache.

Decision 8: poll GitHub, no push, no webhook. The whole cost of that choice is one
conditional request per repo per minute, and a `304` spends none of the 5,000/hour
budget — so four repos is ~240 requests an hour that are almost all free.

The loop is a single thread, not one per repo, because SQLite has one writer here
and the reads are trivial; a thread per repo would buy nothing and cost a lock
that is harder to reason about. The repos are **staggered**, though: repo *i* runs
at `start + i*3s` and then every 60s, so four requests never land in the same
second. Three seconds and not `interval/n` (which would be 15s) because the page
must be populated on a cold start: a 15s spread means the operator stares at an
empty queue for 45 seconds after every deploy, and the thing the stagger protects
against — a same-second burst — is equally well handled by 3s.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Sequence
from datetime import UTC, datetime

import httpx

from .config import RepoConfig
from .github import (
    HELD_LABEL,
    NEEDS_INFO_LABEL,
    REQUEST_TIMEOUT_SECONDS,
    STUCK_LABEL,
    GitHubError,
    add_label,
    count_label,
    fetch_issues,
    remove_label,
)
from .precheck import release_blocked
from .remainder import promote_remainders
from .sharpen import reconcile_repo
from .split import close_parents, promote_held
from .store import Store

log = logging.getLogger(__name__)

DEFAULT_INTERVAL_SECONDS = 60.0

# How far apart the first pass's four requests are. See the module docstring.
DEFAULT_STAGGER_SECONDS = 3.0


class InventoryPoller:
    """Refreshes the cached inventory for a fixed set of repos, forever."""

    def __init__(
        self,
        repos: Sequence[RepoConfig],
        store: Store,
        token: str,
        *,
        interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
        stagger_seconds: float = DEFAULT_STAGGER_SECONDS,
    ) -> None:
        self._repos = tuple(repos)
        self._store = store
        self._token = token
        self._interval = interval_seconds
        self._stagger = stagger_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._client: httpx.Client | None = None
        # The repositories whose start-up back-fill (D17) has run: once per start, after the
        # first poll.
        self._backfilled: set[str] = set()

    @property
    def repos(self) -> tuple[RepoConfig, ...]:
        return self._repos

    def start(self) -> None:
        """Start polling. Idempotent."""
        if self._thread is not None:
            return
        self._client = httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS)
        self._thread = threading.Thread(
            target=self._run, name="fabro-scheduler-inventory", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        """Stop polling and close the HTTP client. Safe to call twice."""
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout)
        if self._client is not None:
            self._client.close()
            self._client = None

    def refresh_all(self) -> None:
        """Poll every repo once, in order, without the stagger or the thread.

        The testing seam, and the shape a "refresh now" control would take. It is
        deliberately not wired to an endpoint: forcing a re-poll is a non-goal of
        this draft, and an unauthenticated LAN endpoint that burns rate-limit
        quota on demand is not worth having before something needs it.
        """
        for repo in self._repos:
            self.poll_repo(repo)

    def poll_repo(self, repo: RepoConfig) -> None:
        """One conditional request for one repo, and whatever it implies.

        **Never raises.** A single repo's bad day — a malformed payload, a bug in
        the parse, a full disk — must not stop the loop for the other three, and it
        must not stop this one forever either. The failure is recorded against the
        repo and the page shows it as stale, which is louder than a poller thread
        that died without saying so while `/health` kept answering `ok`.
        """
        try:
            self._poll(repo)
        except Exception as exc:  # noqa: BLE001 - see the docstring
            log.exception("inventory: %s: unexpected failure", repo.name)
            self._note_failure(repo.name, f"unexpected error: {exc}")
        self._promote(repo)
        # After the promotions, so a child promoted on this poll is not still counted.
        self._count_waiting(repo)

    def _count_waiting(self, repo: RepoConfig) -> None:
        """Count the open `agent-held`, `agent-stuck` and `needs-info` issues (issue #95).

        **Never raises**, and a failure keeps the last count rather than marking the
        inventory stale: the queue itself is fine. The page shows a count that has not
        been confirmed for a while as old.
        """
        for label in (HELD_LABEL, STUCK_LABEL, NEEDS_INFO_LABEL):
            try:
                stored = self._store.label_counts().get((repo.name, label))
                result = count_label(
                    repo.name,
                    label,
                    self._token,
                    stored["etag"] if stored else None,
                    client=self._client,
                )
                now = datetime.now(UTC)
                if result.count is None:
                    self._store.touch_label_count(repo.name, label, now)
                else:
                    self._store.set_label_count(
                        repo.name, label, result.count, result.etag, now
                    )
            except Exception as exc:  # noqa: BLE001 - see the docstring
                log.warning(
                    "inventory: %s %s count failed: %s", repo.name, label, exc
                )

    def _promote(self, repo: RepoConfig) -> None:
        """Promote held work, close finished parents and release spent holds (ADR 0011 D6,
        ADR 0015 C5, D20).

        Runs five independent passes -- remainder promotion, held-child promotion,
        split-parent closing, the precheck's `blocked` release and the sharpen queue -- each in its own `try`, so
        one failure never stops the others. **Never raises.** Deliberately outside `_poll`'s error
        handling: a promotion failure is logged, and it must not mark the repo's
        inventory stale, because the inventory itself is fine. Each pass is
        retried on the next poll.
        """
        try:
            for number, action in promote_remainders(
                repo.name, self._token, client=self._client
            ):  # ADR 0011 D6
                log.info("inventory: %s#%s remainder %s", repo.name, number, action)
        except Exception:  # noqa: BLE001 - see the docstring
            log.exception("inventory: %s: remainder promotion failed", repo.name)
        try:
            for number, action in promote_held(
                repo.name, self._token, client=self._client
            ):
                log.info("inventory: %s#%s held child %s", repo.name, number, action)
        except Exception:  # noqa: BLE001 - see the docstring
            log.exception("inventory: %s: held-child promotion failed", repo.name)
        try:
            for number, action in close_parents(
                repo.name, self._token, client=self._client
            ):
                log.info("inventory: %s#%s split parent %s", repo.name, number, action)
        except Exception:  # noqa: BLE001 - see the docstring
            log.exception("inventory: %s: split-parent close failed", repo.name)
        # D20: a `blocked` hold ends when its blocker closes, and nothing else releases it. This
        # pass removes that one label and never another `precheck-*` one.
        try:
            for number, action in release_blocked(
                repo.name, self._token, client=self._client
            ):
                log.info("inventory: %s#%s precheck hold %s", repo.name, number, action)
        except Exception:  # noqa: BLE001 - see the docstring
            log.exception("inventory: %s: precheck hold release failed", repo.name)
        # Issue sharpening (ADR 0033): hold what the precheck found unverifiable, supersede a
        # queued sharpening whose text changed, release a hold whose sharpening is over. The
        # first pass of a start is the back-fill (D17).
        try:
            # The back-fill counts as done only once every cached issue of the repo has a hash:
            # an issue with none is skipped, and would otherwise miss the back-fill until the
            # next start.
            backfill = repo.name not in self._backfilled
            hashed = not self._unhashed(repo.name)
            for number, action in reconcile_repo(
                repo.name,
                self._store,
                lambda r, n, label: add_label(r, n, label, self._token, client=self._client),
                lambda r, n, label: remove_label(r, n, label, self._token, client=self._client),
                backfill=backfill,
            ):
                log.info("inventory: %s#%s sharpen %s", repo.name, number, action)
            if hashed:
                self._backfilled.add(repo.name)
        except Exception:  # noqa: BLE001 - see the docstring
            log.exception("inventory: %s: sharpen reconcile failed", repo.name)

    def _poll(self, repo: RepoConfig) -> None:
        state = self._store.fetch_state(repo.name)
        etag = state.etag if state is not None else None
        if etag and self._unhashed(repo.name):
            # A cache row written before issue-sharpening 04 has no body hash, and a `304` would
            # keep it that way until the repo's list happens to change, holding nothing and
            # back-filling nothing (D17). One full read fills every hash.
            etag = None

        try:
            issues, new_etag, changed = fetch_issues(
                repo.name, self._token, etag, client=self._client
            )
        except GitHubError as exc:
            # Keep the cached items and the ETag; record the failure so the page
            # can say "stale" rather than "no work".
            self._note_failure(repo.name, str(exc))
            log.warning(
                "inventory: %s fetch failed, keeping cached items: %s", repo.name, exc
            )
            return

        now = datetime.now(UTC)
        if changed:
            self._store.sync_repo(repo.name, issues, new_etag, now)
            log.info(
                "inventory: %s cache replaced with %d queue item(s)", repo.name, len(issues)
            )
        else:
            # The 200/304 line itself is logged by `fetch_issues`, next to the
            # response headers that justify it.
            self._store.note_not_modified(repo.name, new_etag, now)

    def _unhashed(self, repo: str) -> bool:
        """Whether a cached issue of `repo` has no body hash yet."""
        return any(issue.repo == repo and not issue.body_hash for issue in self._store.issues())

    def _note_failure(self, repo: str, error: str) -> None:
        """Record a failure, and never let the recording be what stops the loop."""
        try:
            self._store.note_failure(repo, datetime.now(UTC), error)
        except Exception:  # noqa: BLE001 - a broken database must not be fatal here
            log.exception("inventory: %s: could not record the failure", repo)

    # --- the loop ---------------------------------------------------------------

    def _run(self) -> None:
        repos = self._repos
        if not repos:
            return

        start = time.monotonic()
        due = [start + index * self._stagger for index in range(len(repos))]

        while not self._stop.is_set():
            index = min(range(len(repos)), key=lambda i: due[i])
            wait = due[index] - time.monotonic()
            if wait > 0 and self._stop.wait(wait):
                return
            self.poll_repo(repos[index])
            # Anchored on completion, not on the previous due time: a slow GitHub
            # must not queue up a backlog of immediate retries.
            due[index] = time.monotonic() + self._interval
