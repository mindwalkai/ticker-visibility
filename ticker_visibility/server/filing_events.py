"""Upcoming results calls read from the company's own filings.

When a company announces the date of its results call it furnishes the press release on Form 6-K.
This module reads those releases (already converted to text by the exhibit cache) and turns each
"to report financial results ... on <date>" announcement into a confirmed event with the exhibit
as its source, so the events list follows the filings without anyone editing the profile. A later
announcement for the same period (a rescheduling) replaces the earlier one; past dates fall away
through the profile's own upcoming filter. Nothing is inferred: no date is listed that the company
did not file, and a scan that could not read every release says so instead of passing for complete.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Protocol

from ticker_visibility.model import Event
from ticker_visibility.server.filing_text import document_slug

log = logging.getLogger(__name__)

RESULTS_SCAN_FILINGS = 12  # the newest 6-K filings looked at; a call date is announced days, not years, ahead
EVENTS_TTL_SECONDS = 1800
RETRY_SECONDS = 60  # after an incomplete or failed scan (a crawl still running, EDGAR refusing), look again soon
HEAD_CHARS = 2500  # the announcement is in the headline and the first paragraph, never deep in the text
SUPERSEDE_DAYS = 45  # a filed, confirmed call date replaces an unconfirmed profile estimate this close to it
RESULTS_KINDS = frozenset({"earnings_release"})

_MONTHS = {
    m[:3].lower(): i
    for i, m in enumerate(("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"), 1)
}
_MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
_WEEKDAY = r"(?:(?:Mon|Tues?|Wed(?:nes)?|Thu(?:rs)?|Fri|Sat(?:ur)?|Sun)day,?\s+)?"
_DATE = rf"{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}"
# The period is a short run of known words: "Second Quarter Fiscal Year 2027", "Fourth Quarter and Full Fiscal Year 2026",
# "Third Quarter Fiscal 2025", "Fiscal Year 2026". No free text, so a sentence about something else cannot pass for one.
_PERIOD_WORD = r"(?:the|First|Second|Third|Fourth|Quarter|and|Full|Fiscal|Year|End|FY\s?\d{2,4}|\d{4})"
_PERIOD = rf"{_PERIOD_WORD}(?:\s+{_PERIOD_WORD}){{0,7}}"
_VERB = r"\bto\s+(?:Report|Reschedule|Release|Announce)\b"
_HEADLINES = (
    # "to Report Financial Results and Recent Business Highlights for Second Quarter Fiscal Year 2027 on December 14, 2026"
    re.compile(rf"{_VERB}(?:\s+[^\s.;:!?]+){{0,8}}?\s+for\s+(?P<period>{_PERIOD})\s+on\s+{_WEEKDAY}(?P<date>{_DATE})", re.I),
    # "to Report Second Quarter Fiscal 2027 Financial Results on December 14, 2026"
    re.compile(rf"{_VERB}\s+(?:its\s+)?(?P<period>{_PERIOD})\s+(?:Financial\s+)?Results\b(?:\s+[^\s.;:!?]+){{0,6}}?\s+on\s+{_WEEKDAY}(?P<date>{_DATE})", re.I),
)
# "December 14, 2026, at 5:00 p.m. Eastern Time", "March 28, 2025, at 10:30AM ET"
_DATE_TIME = re.compile(rf"(?P<date>{_DATE}),?\s+at\s+(?P<time>\d{{1,2}}(?::\d{{2}})?\s?(?:a\.m\.|p\.m\.|am|pm))\s*(?:Eastern Time|Eastern|ET)\b", re.I)
_DATE_PARTS = re.compile(rf"({_MONTH})\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})", re.I)
_QUARTER = re.compile(r"\b(first|second|third|fourth|full|fiscal)\b", re.I)
_YEAR = re.compile(r"\b(?:FY\s?)?(\d{2,4})\b", re.I)


@dataclass(frozen=True)
class ResultsCall:
    date: date
    period: str  # "Second quarter fiscal year 2027"
    time: str | None  # "5:00 p.m. Eastern Time"

    def title(self) -> str:
        head = f"{self.period} financial results"
        return f"{head}, with a conference call and webcast at {self.time}" if self.time else head

    @property
    def key(self) -> tuple[str, str]:
        """(quarter word, year): the same call announced twice, in two wordings, has one key."""
        q = _QUARTER.search(self.period)
        years = _YEAR.findall(self.period)
        year = years[-1] if years else ""
        return (q.group(1).lower() if q else "", year[-2:] if year else "")


def _parse_date(text: str) -> date | None:
    m = _DATE_PARTS.fullmatch(" ".join(text.split()))
    if not m:
        return None
    try:
        return date(int(m.group(3)), _MONTHS[m.group(1)[:3].lower()], int(m.group(2)))
    except KeyError, ValueError:
        return None


def _normalise_time(raw: str) -> str:
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s?(a\.m\.|p\.m\.|am|pm)", raw.strip(), re.I)
    if not m:
        return raw.strip()
    hour, minute, meridiem = m.group(1), m.group(2) or "00", m.group(3).lower().replace(".", "")
    return f"{int(hour)}:{minute} {meridiem[0]}.m. Eastern Time"


def parse_results_call(text: str) -> ResultsCall | None:
    """The results call a release announces, or None when the release announces no such date."""
    if not text:
        return None
    head_text = " ".join(text[:HEAD_CHARS].split())
    head = next((m for rx in _HEADLINES for m in [rx.search(head_text)] if m), None)
    if not head:
        return None
    day = _parse_date(head.group("date"))
    if day is None:
        return None
    period = re.sub(r"^the\s+", "", head.group("period").strip(), flags=re.I)
    period = period[0].upper() + period[1:].lower()
    body = " ".join(text.split())
    when = next((m for m in _DATE_TIME.finditer(body) if _parse_date(m.group("date")) == day), None)
    return ResultsCall(date=day, period=period, time=_normalise_time(when.group("time")) if when else None)


class _Index(Protocol):
    def get(self, limit: int, form: str | None = None) -> list[dict[str, Any]]: ...


class _Texts(Protocol):
    def get(self, accession: str, slug: str) -> str | None: ...


@dataclass
class Scan:
    """What one pass over the newest releases found, and whether every release could be read."""

    events: list[Event] = field(default_factory=list)
    complete: bool = True
    skipped: int = 0


def scan_results_calls(index: _Index, texts: _Texts, limit: int = RESULTS_SCAN_FILINGS) -> Scan:
    """Confirmed results-call events from the newest 6-K earnings releases, newest first, one per period.
    A filing still being read, an index error or an unreadable exhibit marks the scan incomplete."""
    scan = Scan()
    keys: set[tuple[str, str]] = set()
    for filing in index.get(limit, "6-K"):
        if filing.get("pending") or "documents" not in filing:
            scan.complete, scan.skipped = False, scan.skipped + 1
            continue
        for doc in filing["documents"]:
            if doc.get("kind") not in RESULTS_KINDS:
                continue
            try:
                page = texts.get(filing["accession"], document_slug(doc["url"]))
            except Exception as exc:  # noqa: BLE001 - one unreadable exhibit must not hide the others, but it does mark the scan
                log.warning("results call scan could not read %s: %s", doc.get("url"), exc)
                scan.complete, scan.skipped = False, scan.skipped + 1
                continue
            call = parse_results_call(page or "")
            if call is None or call.key in keys:
                continue
            if call.date.isoformat() < filing["date"]:
                continue  # an announcement precedes its call; an earlier date is prose about a past call
            keys.add(call.key)
            scan.events.append(Event(date=call.date, title=call.title(), kind="earnings", confirmed=True, url=doc["url"]))
    return scan


def detect_results_calls(index: _Index, texts: _Texts, limit: int = RESULTS_SCAN_FILINGS) -> list[Event]:
    return scan_results_calls(index, texts, limit).events


def merge_events(profile_events: list[Event], detected: list[Event]) -> list[Event]:
    """The profile's own events plus the filed ones. A filed event steps aside when the profile already has that date
    and kind; an unconfirmed profile earnings estimate steps aside when a filed, confirmed call is within SUPERSEDE_DAYS."""
    taken = {(e.date, e.kind) for e in profile_events}
    extra = [e for e in detected if (e.date, e.kind) not in taken]
    window = timedelta(days=SUPERSEDE_DAYS)

    def superseded(e: Event) -> bool:
        return not e.confirmed and e.kind == "earnings" and any(d.kind == "earnings" and abs(d.date - e.date) <= window for d in extra)

    kept = [e for e in profile_events if not superseded(e)]
    return sorted([*kept, *extra], key=lambda e: e.date)


class ResultsCallCache:
    """The detected events. ``get`` never waits on EDGAR once a first list exists: it returns the current list and,
    when that list is due for a refresh, starts one in the background (one at a time). ``refresh`` does it now."""

    def __init__(self, index: _Index | None, texts: _Texts | None, ttl: float = EVENTS_TTL_SECONDS, retry: float = RETRY_SECONDS) -> None:
        self._index = index
        self._texts = texts
        self._ttl = ttl
        self._retry = retry
        self._lock = threading.Lock()
        self._events: list[Event] | None = None
        self._next_at = 0.0
        self._refreshing = False
        self._thread: threading.Thread | None = None
        self.last_scan: Scan | None = None

    def get(self) -> list[Event]:
        with self._lock:
            first = self._events is None
            start = time.monotonic() >= self._next_at and not self._refreshing
            if start:
                self._refreshing = True
        if start and first:
            self._run()  # the first list is read by whoever asks first (the warm-up, normally)
        elif start:
            self._thread = threading.Thread(target=self._run, name="results-calls", daemon=True)
            self._thread.start()
        return self.peek()

    def peek(self) -> list[Event]:
        with self._lock:
            return list(self._events or [])

    def refresh(self) -> None:
        """Scan now, in this thread, unless another thread is already scanning."""
        with self._lock:
            if self._refreshing:
                return
            self._refreshing = True
        self._run()

    def join(self, timeout: float = 30) -> None:
        if self._thread:
            self._thread.join(timeout)

    def invalidate(self) -> None:
        with self._lock:
            self._next_at = 0.0

    def _run(self) -> None:
        try:
            scan = scan_results_calls(self._index, self._texts)  # type: ignore[arg-type]
            with self._lock:
                self.last_scan = scan
                if scan.complete or self._events is None:
                    self._events = scan.events
                self._next_at = time.monotonic() + (self._ttl if scan.complete else self._retry)
            if not scan.complete:
                log.info("results call scan incomplete (%d skipped); will look again in %d s", scan.skipped, self._retry)
        except Exception as exc:  # noqa: BLE001 - the last good list beats an empty one
            log.warning("results call detection failed: %s", exc)
            with self._lock:
                if self._events is None:
                    self._events = []
                self._next_at = time.monotonic() + self._retry
        finally:
            with self._lock:
                self._refreshing = False
