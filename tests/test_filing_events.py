"""Results-call events read from the furnished 6-K releases, the new-filing watcher and how the server uses both."""

from __future__ import annotations

import json
import threading
import time
from datetime import date
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from ticker_visibility.model import Event, load_profile
from ticker_visibility.server import edgar_data, mcp_server, watch
from ticker_visibility.server import filing_events as fe
from ticker_visibility.server import filing_index as fi
from ticker_visibility.server.mcp_server import HEALTH_PATH, build_server

HERE = Path(__file__).resolve().parent
PROFILE = HERE.parent / "company" / "hyft.yaml"
FIXTURES = HERE / "fixtures" / "results_calls"
EDGAR = "https://www.sec.gov/Archives/edgar/data/1715925"


def page(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# --- parsing -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fixture", "day", "period", "time_"),
    [
        ("0001193125-26-490467_hyft-ex99_1.md", date(2026, 12, 14), "Second quarter fiscal year 2027", "5:00 p.m. Eastern Time"),
        ("0001193125-26-384594_hyft-ex99_1.md", date(2026, 9, 14), "First quarter fiscal year 2027", "5:00 p.m. Eastern Time"),
        ("0001193125-26-301754_hyft-ex99_1.md", date(2026, 7, 22), "Fourth quarter and full fiscal year 2026", "5:00 p.m. Eastern Time"),
        ("0000950170-25-113906_ipa-ex99_1.md", date(2025, 9, 15), "First quarter fiscal year 2026", "10:30 a.m. Eastern Time"),
        ("0000950170-25-037629_ipa-ex99_1.md", date(2025, 3, 28), "Third quarter fiscal year 2025", "10:30 a.m. Eastern Time"),
    ],
)
def test_parse_results_call_reads_the_filed_announcements(fixture, day, period, time_):
    call = fe.parse_results_call(page(fixture))
    assert call is not None
    assert (call.date, call.period, call.time) == (day, period, time_)
    assert call.title() == f"{period} financial results, with a conference call and webcast at {time_}"


def test_parse_results_call_ignores_a_results_release_and_prose():
    assert fe.parse_results_call(page("0001193125-26-390719_hyft-ex99_1.md")) is None
    assert fe.parse_results_call("MindWalk Advances a Candidate Toward Efficacy Studies. AUSTIN, Texas, on December 1, 2026.") is None
    assert fe.parse_results_call("") is None


def test_parse_results_call_without_a_time_keeps_the_date():
    text = "MindWalk to Report Financial Results and Recent Business Highlights for Third Quarter Fiscal Year 2027 on March 16, 2027\n\nDetails to follow."
    call = fe.parse_results_call(text)
    assert call is not None
    assert (call.date, call.time) == (date(2027, 3, 16), None)
    assert call.title() == "Third quarter fiscal year 2027 financial results"


@pytest.mark.parametrize(
    "text",
    [
        "MindWalk to Report Financial Results and Recent Business Highlights for Third Quarter Fiscal Year 2027 on Tuesday, March 16, 2027",
        "MindWalk to Report Financial Results and Recent Business Highlights for the Third Quarter Fiscal Year 2027 on Mar. 16, 2027",
        "MindWalk to Report Third Quarter Fiscal 2027 Financial Results on March 16, 2027",
        "MindWalk to Report Financial Results for Third Quarter Fiscal Year 2027 on March\xa016,\xa02027",
        "MindWalk to Announce Financial Results and Recent Business Highlights for Third Quarter FY2027 on March 16, 2027",
    ],
)
def test_parse_results_call_accepts_the_common_wordings(text):
    call = fe.parse_results_call(text)
    assert call is not None and call.date == date(2027, 3, 16)
    assert call.key == ("third", "27")


@pytest.mark.parametrize(
    "text",
    [
        "We continue to report results for Fourth Quarter 2026 and the Board declared a dividend payable on January 5, 2027.",
        "The Company expects to report financial results for the fourth quarter at its usual time; the annual meeting is on June 3, 2027.",
        "MindWalk to Report on its strategy for the coming year on December 14, 2026",
        "MindWalk Reports 21% Revenue Growth in Fiscal First Quarter 2027. Results were discussed on a call on September 14, 2026.",
    ],
)
def test_parse_results_call_refuses_prose_that_only_resembles_an_announcement(text):
    assert fe.parse_results_call(text) is None


# --- scanning the filings ----------------------------------------------------------------------------------------


def _filing(accession: str, filed: str, name: str, kind: str = "earnings_release") -> dict:
    folder = accession.replace("-", "")
    return {
        "form": "6-K",
        "date": filed,
        "accession": accession,
        "index_url": f"{EDGAR}/{folder}/{accession}-index.htm",
        "documents": [
            {"seq": "1", "type": "6-K", "kind": "cover_page", "what": "Cover page", "title": None, "url": f"{EDGAR}/{folder}/cover.htm"},
            {"seq": "2", "type": "EX-99.1", "kind": kind, "what": "Press release", "title": "x", "url": f"{EDGAR}/{folder}/{name}.htm"},
        ],
    }


class FakeIndex:
    def __init__(self, filings: list[dict]) -> None:
        self.filings = filings
        self.calls: list[tuple[int, str | None]] = []

    def get(self, limit: int, form: str | None = None) -> list[dict]:
        self.calls.append((limit, form))
        return self.filings[:limit]


class FakeTexts:
    def __init__(self) -> None:
        self.fetched: list[tuple[str, str]] = []

    def get(self, accession: str, slug: str) -> str | None:
        self.fetched.append((accession, slug))
        path = FIXTURES / f"{accession}_{slug}.md"
        return path.read_text(encoding="utf-8") if path.exists() else None


def test_scan_reads_only_earnings_releases_and_lets_a_reschedule_win():
    index = FakeIndex(
        [
            _filing("0001193125-26-490467", "2026-12-08", "hyft-ex99_1"),
            _filing("0001193125-26-483128", "2026-12-01", "hyft-ex99_1", kind="press_release"),
            _filing("0001193125-26-390719", "2026-09-14", "hyft-ex99_1"),
            _filing("0001193125-26-384594", "2026-09-08", "hyft-ex99_1"),
            _filing("0000950170-25-037629", "2025-03-12", "ipa-ex99_1"),
        ]
    )
    texts = FakeTexts()
    scan = fe.scan_results_calls(index, texts)
    assert scan.complete and scan.skipped == 0
    assert index.calls == [(fe.RESULTS_SCAN_FILINGS, "6-K")]
    assert ("0001193125-26-483128", "hyft-ex99_1") not in texts.fetched
    assert [(e.date.isoformat(), e.kind, e.confirmed) for e in scan.events] == [
        ("2026-12-14", "earnings", True),
        ("2026-09-14", "earnings", True),
        ("2025-03-28", "earnings", True),
    ]
    assert str(scan.events[0].url) == f"{EDGAR}/000119312526490467/hyft-ex99_1.htm"
    assert scan.events[0].title == "Second quarter fiscal year 2027 financial results, with a conference call and webcast at 5:00 p.m. Eastern Time"
    assert fe.detect_results_calls(index, texts) == scan.events


def test_scan_keeps_the_newest_announcement_per_period():
    first = page("0001193125-26-490467_hyft-ex99_1.md")
    moved = first.replace("December 14, 2026", "December 16, 2026")

    class Texts:
        def get(self, accession: str, slug: str) -> str:
            return moved if accession == "0001193125-26-499999" else first

    index = FakeIndex([_filing("0001193125-26-499999", "2026-12-11", "hyft-ex99_1"), _filing("0001193125-26-490467", "2026-12-08", "hyft-ex99_1")])
    assert [e.date.isoformat() for e in fe.scan_results_calls(index, Texts()).events] == ["2026-12-16"]


def test_scan_drops_a_date_before_the_filing_and_dedupes_one_call_worded_two_ways():
    first = page("0001193125-26-490467_hyft-ex99_1.md")
    reworded = first.replace("Second Quarter Fiscal Year 2027 on December 14, 2026", "the Second Quarter of Fiscal 2027 on December 14, 2026")
    past = first.replace("December 14, 2026", "November 14, 2026")

    class Texts:
        def get(self, accession: str, slug: str) -> str:
            return {"0001193125-26-000001": reworded, "0001193125-26-000002": first, "0001193125-26-000003": past}[accession]

    index = FakeIndex(
        [
            _filing("0001193125-26-000001", "2026-12-09", "a"),
            _filing("0001193125-26-000002", "2026-12-08", "b"),
            _filing("0001193125-26-000003", "2026-12-08", "c"),
        ]
    )
    scan = fe.scan_results_calls(index, Texts())
    assert scan.complete and [e.date.isoformat() for e in scan.events] == ["2026-12-14"]


def test_scan_reports_a_missing_or_failing_page_as_incomplete():
    class Texts:
        def get(self, accession: str, slug: str):
            if accession.endswith("1"):
                raise httpx.ConnectError("EDGAR down")
            return None

    index = FakeIndex(
        [
            _filing("0001193125-26-000001", "2026-12-08", "a"),
            _filing("0001193125-26-000002", "2026-12-01", "b"),
            {"form": "6-K", "date": "2026-11-01", "accession": "0001193125-26-000003", "pending": True},
            {"error": "filing index temporarily unavailable from EDGAR"},
        ]
    )
    scan = fe.scan_results_calls(index, Texts())
    assert scan.events == [] and scan.complete is False and scan.skipped == 3


def test_merge_events_keeps_profile_entries_and_adds_what_the_filings_say():
    manual = Event(date=date(2026, 12, 14), title="Manual entry", kind="earnings", confirmed=True)
    other = Event(date=date(2027, 1, 11), title="JPM", kind="conference")
    detected = [
        Event(date=date(2026, 12, 14), title="Detected duplicate", kind="earnings", confirmed=True),
        Event(date=date(2027, 3, 16), title="Third quarter", kind="earnings", confirmed=True),
    ]
    merged = fe.merge_events([manual, other], detected)
    assert [(e.date.isoformat(), e.title) for e in merged] == [("2026-12-14", "Manual entry"), ("2027-01-11", "JPM"), ("2027-03-16", "Third quarter")]


def test_merge_events_lets_a_filed_call_replace_an_unconfirmed_estimate_but_not_a_confirmed_entry():
    estimate = Event(date=date(2027, 3, 10), title="Q3 results (estimate)", kind="earnings", confirmed=False)
    confirmed = Event(date=date(2027, 6, 1), title="Annual meeting", kind="conference", confirmed=True)
    filed = [Event(date=date(2027, 3, 16), title="Third quarter fiscal year 2027 financial results", kind="earnings", confirmed=True)]
    merged = fe.merge_events([estimate, confirmed], filed)
    assert [e.title for e in merged] == ["Third quarter fiscal year 2027 financial results", "Annual meeting"]


# --- the cache ---------------------------------------------------------------------------------------------------


def test_results_call_cache_refreshes_on_ttl_and_on_invalidate_without_blocking(monkeypatch):
    calls: list[int] = []

    def fake(index, texts, limit=fe.RESULTS_SCAN_FILINGS):
        calls.append(1)
        if len(calls) == 2:
            time.sleep(0.2)  # a slow EDGAR read: the request that triggered it must not wait for it
        return fe.Scan(events=[Event(date=date(2027, 3, 16), title=f"Q3 #{len(calls)}", kind="earnings", confirmed=True)])

    monkeypatch.setattr(fe, "scan_results_calls", fake)
    cache = fe.ResultsCallCache(index=None, texts=None, ttl=3600)
    assert [e.title for e in cache.get()] == ["Q3 #1"]  # the first list is read on the spot
    cache.get()
    assert len(calls) == 1
    cache.invalidate()
    assert [e.title for e in cache.get()] == ["Q3 #1"]  # a due refresh answers with the current list and reads in the background
    cache.join()
    assert len(calls) == 2
    assert [e.title for e in cache.peek()] == ["Q3 #2"]
    cache.refresh()
    assert len(calls) == 3


def test_results_call_cache_serves_the_last_good_list_when_detection_fails(monkeypatch):
    good = [Event(date=date(2027, 3, 16), title="Q3", kind="earnings", confirmed=True)]
    answers = iter([fe.Scan(events=good), RuntimeError("boom")])

    def fake(index, texts, limit=fe.RESULTS_SCAN_FILINGS):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(fe, "scan_results_calls", fake)
    cache = fe.ResultsCallCache(index=None, texts=None, ttl=0, retry=0)
    assert cache.get() == good
    cache.get()
    cache.join()
    assert cache.peek() == good


def test_results_call_cache_keeps_the_previous_list_after_an_incomplete_scan_and_retries_soon(monkeypatch):
    """A crawl still running or EDGAR refusing must not replace the known call date with nothing for a whole TTL."""
    good = [Event(date=date(2027, 3, 16), title="Q3", kind="earnings", confirmed=True)]
    answers = iter([fe.Scan(events=good), fe.Scan(events=[], complete=False, skipped=3), fe.Scan(events=good)])
    calls: list[int] = []

    def fake(index, texts, limit=fe.RESULTS_SCAN_FILINGS):
        calls.append(1)
        return next(answers)

    monkeypatch.setattr(fe, "scan_results_calls", fake)
    cache = fe.ResultsCallCache(index=None, texts=None, ttl=3600, retry=0)
    assert cache.get() == good
    cache.invalidate()
    cache.refresh()
    assert cache.peek() == good and cache.last_scan.complete is False
    cache.refresh()  # retry is 0 here; with the default it is due in a minute, not thirty
    assert len(calls) == 3 and cache.last_scan.complete

    monkeypatch.setattr(fe, "scan_results_calls", lambda i, t, limit=0: fe.Scan(events=[], complete=False, skipped=1))
    assert fe.ResultsCallCache(index=None, texts=None, ttl=3600, retry=0).get() == []  # nothing known yet: an incomplete list beats none


# --- the filing index under invalidation -------------------------------------------------------------------------


def _feed(*rows: tuple[str, str, str]) -> list[dict[str, str]]:
    return [{"form": f, "date": d, "accession": a} for f, d, a in rows]


def _described(*a, **k) -> dict:
    return {"form": "6-K", "date": "2026-12-08", "accession": "a", "documents": []}


def test_filing_index_invalidate_during_a_fetch_keeps_the_next_call_reading_again(monkeypatch):
    cache = fi.FilingIndexCache("1", ("X",), since="2021-01-01", pause=0)
    reads: list[int] = []

    def fake_feed(client, cik):
        reads.append(1)
        if len(reads) == 2:
            cache.invalidate()  # a new filing is noticed while this read is in flight
        return _feed(("6-K", "2026-12-08", "a"))

    monkeypatch.setattr(fi, "fetch_feed", fake_feed)
    monkeypatch.setattr(fi, "describe_filing", _described)
    cache.get(1)
    cache.invalidate()
    cache.get(1)  # read 2: invalidated mid-flight, so it must not be stamped fresh
    cache.get(1)  # read 3
    assert len(reads) == 3
    cache.get(1)  # fresh now
    assert len(reads) == 3


def test_filing_index_invalidate_works_on_a_freshly_booted_host(monkeypatch):
    """Monotonic time counts from boot; an age sentinel of 0.0 looked fresh for the first TTL after a deploy, so invalidate() did nothing."""
    monkeypatch.setattr(fi.time, "monotonic", lambda: 10.0)
    reads: list[int] = []

    def fake_feed(client, cik):
        reads.append(1)
        return _feed(("6-K", "2026-12-08", "a"))

    monkeypatch.setattr(fi, "fetch_feed", fake_feed)
    monkeypatch.setattr(fi, "describe_filing", _described)
    cache = fi.FilingIndexCache("1", ("X",), since="2021-01-01", pause=0, ttl=3600)
    cache.get(1)
    cache.invalidate()
    cache.get(1)
    assert len(reads) == 2


def test_filing_index_retries_a_failed_feed_refresh_soon(monkeypatch):
    answers = iter([_feed(("6-K", "2026-12-08", "a")), RuntimeError("down"), _feed(("6-K", "2026-12-08", "a")), _feed(("6-K", "2026-12-08", "a"))])
    reads: list[int] = []

    def fake_feed(client, cik):
        reads.append(1)
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(fi, "fetch_feed", fake_feed)
    monkeypatch.setattr(fi, "describe_filing", _described)
    monkeypatch.setattr(fi, "FEED_RETRY_SECONDS", 0)
    cache = fi.FilingIndexCache("1", ("X",), since="2021-01-01", pause=0, ttl=3600)
    cache.get(1)
    cache.invalidate()
    assert cache.get(1)[0]["accession"] == "a"  # the read failed: served from the previous list
    assert cache.get(1)[0]["accession"] == "a"  # retried at once (retry 0 here), not in an hour
    assert len(reads) == 3
    cache.get(1)
    assert len(reads) == 3  # the retry succeeded and was stamped fresh


def test_edgar_pacer_spaces_requests_across_threads(monkeypatch):
    monkeypatch.setattr(edgar_data, "PACE_SECONDS", 0.02)
    stamps: list[float] = []

    def hit() -> None:
        for _ in range(5):
            edgar_data.pace()
            stamps.append(time.monotonic())

    threads = [threading.Thread(target=hit) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    ordered = sorted(stamps)
    assert min(b - a for a, b in zip(ordered[:-1], ordered[1:], strict=True)) >= 0.015


def test_paced_client_paces_every_request(monkeypatch):
    hits: list[int] = []
    monkeypatch.setattr(edgar_data, "pace", lambda: hits.append(1))
    client = edgar_data.paced_client(timeout=5, transport=httpx.MockTransport(lambda request: httpx.Response(200, text="ok")))
    client.get("https://www.sec.gov/x")
    client.get("https://www.sec.gov/y")
    assert hits == [1, 1]
    assert client.headers["user-agent"]


# --- the new-filing watcher ---------------------------------------------------------------------------------------


def test_watcher_fires_the_hooks_once_per_new_filing_and_never_on_the_first_look():
    feeds = iter(
        [
            _feed(("6-K", "2026-12-08", "0001193125-26-490467"), ("6-K", "2026-12-01", "0001193125-26-483128")),
            _feed(("6-K", "2026-12-08", "0001193125-26-490467"), ("6-K", "2026-12-01", "0001193125-26-483128")),
            _feed(("6-K", "2026-12-14", "0001193125-26-500001"), ("6-K", "2026-12-14", "0001193125-26-500000"), ("6-K", "2026-12-08", "0001193125-26-490467")),
            _feed(("6-K", "2026-12-14", "0001193125-26-500001"), ("6-K", "2026-12-14", "0001193125-26-500000"), ("6-K", "2026-12-08", "0001193125-26-490467")),
        ]
    )
    fired: list[str] = []
    watcher = watch.FilingWatcher("1715925", hooks=[lambda: fired.append("a"), lambda: fired.append("b")], fetch=lambda cik: next(feeds))
    assert watcher.check() == []
    assert fired == []
    assert watcher.check() == []
    new = watcher.check()
    assert [r["accession"] for r in new] == ["0001193125-26-500001", "0001193125-26-500000"]
    assert fired == ["a", "b"]
    assert watcher.check() == []
    assert fired == ["a", "b"]
    status = watcher.status()
    assert status["newest"] == {"form": "6-K", "date": "2026-12-14", "accession": "0001193125-26-500001"}
    assert status["new_filings_seen"] == 2
    assert status["checked_at"] and status["last_new_at"]


def test_watcher_keeps_going_when_a_hook_or_the_feed_fails():
    feeds = iter([_feed(("6-K", "2026-12-08", "a")), RuntimeError("EDGAR down"), _feed(("6-K", "2026-12-14", "b"), ("6-K", "2026-12-08", "a"))])

    def fetch(cik: str):
        answer = next(feeds)
        if isinstance(answer, Exception):
            raise answer
        return answer

    fired: list[str] = []

    def bad() -> None:
        raise ValueError("hook failed")

    watcher = watch.FilingWatcher("1715925", hooks=[bad, lambda: fired.append("ok")], fetch=fetch)
    assert watcher.check() == []
    assert watcher.check() == []
    assert watcher.status()["last_error"] == "EDGAR down"
    assert [r["accession"] for r in watcher.check()] == ["b"]
    assert fired == ["ok"]
    assert watcher.status()["last_error"] is None


def test_watcher_default_fetch_asks_the_edgar_submissions_feed(monkeypatch):
    seen: list[str] = []

    def fake_feed(client, cik):
        seen.append(cik)
        return _feed(("6-K", "2026-12-08", "a"))

    monkeypatch.setattr(watch, "fetch_feed", fake_feed)
    watcher = watch.FilingWatcher("1715925", hooks=[])
    watcher.check()
    assert seen == ["1715925"]


def test_watcher_later_runs_the_part_after_each_delay():
    done = threading.Event()
    hits: list[int] = []

    def part() -> None:
        hits.append(1)
        if len(hits) == 2:
            done.set()

    watch.later(part, delays=(0.01, 0.02))
    assert done.wait(2)
    assert hits == [1, 1]


# --- the server --------------------------------------------------------------------------------------------------


def test_server_events_and_surfaces_carry_the_detected_results_call(monkeypatch):
    detected = [
        Event(date=date(2099, 3, 16), title="Third quarter fiscal year 2099 financial results", kind="earnings", confirmed=True, url=f"{EDGAR}/x/y.htm")
    ]
    monkeypatch.setattr(fe, "scan_results_calls", lambda index, texts, limit=fe.RESULTS_SCAN_FILINGS: fe.Scan(events=detected))
    server = build_server(PROFILE, "https://agent.example.com", ask_enabled=False, gated=True)
    client = TestClient(server.streamable_http_app())
    assert not any(e["date"] == "2099-03-16" for e in client.get("/facts.json").json()["upcoming_events"])  # a request never waits on a scan
    server.tv_events.refresh()  # what the warm-up and the watcher do
    facts = client.get("/facts.json").json()
    assert any(e["date"] == "2099-03-16" and e["confirmed"] for e in facts["upcoming_events"])
    assert "Third quarter fiscal year 2099 financial results" in client.get("/facts.md").text
    health = client.get(HEALTH_PATH).json()
    assert health["status"] == "ok"
    assert set(health["filings"]) >= {"newest", "checked_at", "new_filings_seen", "last_new_at", "last_error"}


async def test_upcoming_events_tool_merges_profile_and_filings(monkeypatch):
    detected = [Event(date=date(2099, 3, 16), title="Q3 2099", kind="earnings", confirmed=True)]
    monkeypatch.setattr(fe, "scan_results_calls", lambda index, texts, limit=fe.RESULTS_SCAN_FILINGS: fe.Scan(events=detected))
    server = build_server(PROFILE, "https://agent.example.com", ask_enabled=False, gated=True)
    server.tv_events.refresh()
    result = await server.call_tool("upcoming_events", {})
    rows = [json.loads(c.text) for c in result.content] if hasattr(result, "content") else list(result)  # one content block per event
    titles = {r["title"] for r in rows}
    assert "Q3 2099" in titles
    for e in load_profile(PROFILE).upcoming_events(date.today()):
        assert e.title in titles


def test_new_filing_hooks_invalidate_every_cache_before_the_warm_parts():
    order: list[str] = []

    class Part:
        def __init__(self, name: str) -> None:
            self.name = name

        def invalidate(self) -> None:
            order.append(self.name)

    hooks = mcp_server.new_filing_hooks(
        caches=[Part("index"), Part("recent"), Part("press"), Part("financials"), Part("events")],
        after=[lambda: order.append("warm"), lambda: order.append("ping")],
    )
    for h in hooks:
        h()
    assert order == ["index", "recent", "press", "financials", "events", "warm", "ping"]


def test_server_wires_the_watcher_with_the_warm_parts_in_the_right_order(monkeypatch):
    """The watcher seeds itself first at start; on a new filing the events and figures come before the slow text conversion."""
    warm: list = []
    monkeypatch.setattr(mcp_server, "_warm_up", lambda *parts: warm.extend(parts))
    monkeypatch.setattr(mcp_server, "_repeat", lambda *a, **k: None)
    server = build_server(PROFILE, "https://agent.example.com", ask_enabled=False, gated=True, warm=True)
    assert warm[0] == server.tv_watcher.check
    names = [getattr(p, "__name__", "") or getattr(getattr(p, "__self__", None), "__class__", type(None)).__name__ for p in warm[1:]]
    assert "refresh" in names and names.index("refresh") < names.index("prefetch")
    hooks = server.tv_watcher.hooks
    assert len(hooks) == 5 + len(warm) - 1
    assert [h.__self__.__class__.__name__ for h in hooks[:5]] == ["FilingIndexCache", "_FilingsCache", "_PressCache", "_FinancialsCache", "ResultsCallCache"]
