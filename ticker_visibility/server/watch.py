"""Notice a new filing on EDGAR and refresh everything that depends on the filing list.

Every cache on the server refreshes on its own timer. That is enough on a quiet day, but on a
results day the figures, the press release, the filing index, the verbatim texts, the events and the
search engines should all follow the filing within minutes, together. The watcher asks EDGAR's
submissions feed (one small JSON request) for the newest accession numbers and, when it sees one it
has not seen, runs the hooks the server gave it: cache invalidation first, then the warm-up that
reads the new filing, then the IndexNow submission. Its status is reported on /healthz.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from ticker_visibility.server.edgar_data import paced_client
from ticker_visibility.server.filing_index import TIMEOUT, fetch_feed

log = logging.getLogger(__name__)

WATCH_SECONDS = 600  # EDGAR asks automated clients to be gentle; one feed request every ten minutes is
FEED_HEAD = 50  # how many of the newest feed rows are compared; a results day brings a handful, not fifty
RECHECK_SECONDS = (600, 1800)  # the XBRL behind a results 6-K can reach the API after the filing; look again at these offsets


def _default_fetch(cik: str) -> list[dict[str, str]]:
    with paced_client(timeout=TIMEOUT, follow_redirects=True) as client:
        return fetch_feed(client, cik)


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def later(part: Callable[[], None], delays: Sequence[float] = RECHECK_SECONDS) -> None:
    """Run ``part`` once after each delay, on daemon timers, logging rather than raising when it fails."""

    def run() -> None:
        try:
            part()
        except Exception as exc:  # noqa: BLE001 - a missed re-check only means the next TTL does the work
            log.warning("delayed step %s failed: %s", getattr(part, "__name__", part), exc)

    for delay in delays:
        timer = threading.Timer(delay, run)
        timer.daemon = True
        timer.start()


class FilingWatcher:
    """Remembers the accession numbers it has seen and runs the hooks once for each batch of new ones."""

    def __init__(self, cik: str, hooks: Sequence[Callable[[], None]], fetch: Callable[[str], list[dict[str, str]]] | None = None) -> None:
        self._cik = cik
        self.hooks = list(hooks)
        self._fetch = fetch or _default_fetch
        self._lock = threading.Lock()
        self._seen: set[str] | None = None
        self._newest: dict[str, str] | None = None
        self._checked_at: str | None = None
        self._last_new_at: str | None = None
        self._last_error: str | None = None
        self._new_count = 0

    def check(self) -> list[dict[str, str]]:
        """Look once. Returns the filings not seen before (newest first); the first look only records what is there."""
        try:
            feed = self._fetch(self._cik)[:FEED_HEAD]
        except Exception as exc:  # noqa: BLE001 - a missed look is caught up by the next one
            log.warning("filing watch could not read the EDGAR feed: %s", exc)
            with self._lock:
                self._last_error = str(exc)
                self._checked_at = _now()
            return []
        with self._lock:
            self._last_error = None
            self._checked_at = _now()
            if feed:
                self._newest = dict(feed[0])
            first = self._seen is None
            seen = self._seen or set()
            new = [] if first else [r for r in feed if r["accession"] not in seen]
            self._seen = {r["accession"] for r in feed}  # the head of the feed is the whole memory; older rows never come back
            if new:
                self._new_count += len(new)
                self._last_new_at = self._checked_at
        if new:
            log.info("new filing(s) on EDGAR: %s", ", ".join(f"{r['form']} {r['date']} {r['accession']}" for r in new))
            self._run_hooks()
        return new

    def _run_hooks(self) -> None:
        for hook in list(self.hooks):
            try:
                hook()
            except Exception as exc:  # noqa: BLE001 - one failed refresh must not stop the others
                log.warning("new-filing hook %s failed: %s", getattr(hook, "__name__", hook), exc)

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "newest": dict(self._newest) if self._newest else None,
                "checked_at": self._checked_at,
                "new_filings_seen": self._new_count,
                "last_new_at": self._last_new_at,
                "last_error": self._last_error,
                "interval_seconds": WATCH_SECONDS,
            }
