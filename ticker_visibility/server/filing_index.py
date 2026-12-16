"""Plain-language index of EDGAR filings: what each document inside a filing actually is.

A foreign private issuer's Form 6-K is a one-page cover. The press release, interim financial
statements, MD&A, certifications and meeting materials sit behind it as exhibits that generic
feeds label "EX-99.1", "EX-99.2" and so on. This module reads each filing's EDGAR index page and
the opening of each exhibit and says what the document is, so an assistant can go straight to it.
Everything fetched is public and every item carries its EDGAR link.
"""

from __future__ import annotations

import html as htmlmod
import json
import logging
import re
import threading
import time
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from ticker_visibility.render.surfaces import FILINGS_HISTORY_YEARS
from ticker_visibility.server.edgar_data import extract_headline, filing_url, paced_client

log = logging.getLogger(__name__)

INDEX_TTL_SECONDS = 1800
FEED_RETRY_SECONDS = 60  # after a failed feed refresh the previous list is served and the next try comes soon
NEVER = float("-inf")  # feed age that can never look fresh; 0.0 would, since monotonic time counts from boot
DEFAULT_LIMIT = 10
MAX_LIMIT = 400  # five years of a foreign private issuer's filings fit comfortably
SYNC_DESCRIBE_MAX = 2  # a request reads this many new filings itself; more are read in the background
PENDING_SUMMARY = "Being read from EDGAR; the documents inside this filing will be listed here shortly."
OPENING_CHARS = 2500
FETCH_BYTES = 600_000
COVER_MAX_CHARS = 4000  # a 6-K cover page is shorter than this; a financial statement is far longer
PAUSE_SECONDS = 0.12  # EDGAR asks automated clients to stay under ten requests a second
TIMEOUT = 30

FORM_PLAIN: dict[str, str] = {
    "6-K": "Report of a foreign private issuer. The form itself is a cover page; the substance is in the exhibits.",
    "6-K/A": "Amendment to an earlier Form 6-K.",
    "20-F": "Annual report of a foreign private issuer, the equivalent of a Form 10-K, with audited financial statements.",
    "20-F/A": "Amendment to the annual report on Form 20-F.",
    "F-3": "Shelf registration statement: once the SEC declares it effective the company may sell securities from time to time under it.",
    "F-3/A": "Amendment to a shelf registration statement, usually answering SEC comments before effectiveness.",
    "EFFECT": "SEC notice that a registration statement became effective on the stated date.",
    "424B5": "Prospectus supplement under an effective shelf: the terms of a specific offering or of an at-the-market program.",
    "424B3": "Prospectus or prospectus supplement filed under Rule 424(b)(3).",
    "S-8": "Registration of shares issuable under employee equity plans.",
    "F-10": "Registration statement under the Canada and United States multijurisdictional disclosure system.",
    "SC 13G": "Report by a passive holder of more than 5% of the shares.",
    "SC 13G/A": "Amended report by a passive holder of more than 5% of the shares.",
    "SC 13D": "Report by a holder of more than 5% of the shares who may seek to influence the company.",
    "SC 13D/A": "Amended report by a holder of more than 5% of the shares.",
    "CERT": "Exchange certification of a listing application.",
    "8-A12B": "Registration of a class of securities for listing on a national exchange.",
    "40-F": "Annual report of a Canadian issuer under the multijurisdictional disclosure system, with audited financial statements.",
    "40-F/A": "Amendment to the annual report on Form 40-F.",
    "D": "Notice of an exempt offering of securities (Form D).",
    "CORRESP": "Correspondence from the company to the SEC staff, made public after the review.",
    "UPLOAD": "Letter from the SEC staff to the company, made public after the review.",
    "SCHEDULE 13G": "Report by a passive holder of more than 5% of the shares.",
    "SCHEDULE 13G/A": "Amended report by a passive holder of more than 5% of the shares.",
}
_PRIMARY_KINDS: dict[str, str] = {
    "20-F": "annual_report",
    "40-F": "annual_report",
    "CORRESP": "sec_correspondence",
    "UPLOAD": "sec_correspondence",
    "F-3": "shelf_registration",
    "EFFECT": "effectiveness_notice",
    "424B5": "prospectus_supplement",
    "424B3": "prospectus_supplement",
    "S-8": "plan_registration",
    "F-10": "registration_statement",
    "SC 13G": "ownership_report",
    "SC 13D": "ownership_report",
}

# (kind, plain label, pattern tested against the EDGAR description, filename and opening text). First match wins.
_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("certifications", "Officer certifications of the filing (Canadian Form 52-109)", re.compile(r"52-109|certification of (?:interim|annual|refiled)", re.I)),
    ("mdna", "Management's discussion and analysis (MD&A)", re.compile(r"management.{0,3}s discussion and analysis|\bMD&A\b", re.I)),
    (
        "interim_financial_statements",
        "Interim (quarterly) financial statements",
        re.compile(r"interim (?:condensed )?(?:consolidated )?financial statements|condensed (?:consolidated )?interim", re.I),
    ),
    (
        "annual_financial_statements",
        "Audited annual financial statements",
        re.compile(r"consolidated financial statements.{0,200}(?:years? ended|auditor)", re.I | re.S),
    ),
    (
        "voting_results_report",
        "Report of voting results (Canadian National Instrument 51-102)",
        re.compile(r"report of voting results|51-102.{0,40}voting", re.I),
    ),
    ("material_change_report", "Material change report (Canadian Form 51-102F3)", re.compile(r"material change report|51-102F3", re.I)),
    (
        "notice_of_record_date",
        "Notice of meeting date and record date",
        re.compile(r"notice of (?:meeting|annual general meeting) and record date|record date and meeting", re.I),
    ),
    (
        "circular",
        "Management information circular (proxy statement) for a shareholder meeting",
        re.compile(r"information circular|proxy statement|proxy circular", re.I),
    ),
    ("notice_of_meeting", "Notice of a shareholder meeting", re.compile(r"notice of (?:the )?(?:annual|special|annual general|annual and special)", re.I)),
    ("proxy_form", "Form of proxy or voting instruction form", re.compile(r"form of proxy|voting instruction form|\bproxy form\b", re.I)),
    ("insider_report", "Insider trading report (SEDI) for a director or officer", re.compile(r"\bSEDI\b|insider report|insider trading report", re.I)),
    ("auditor_consent", "Consent of the independent auditor", re.compile(r"consent of (?:the )?independent|auditor.{0,3}s consent", re.I)),
    ("legal_opinion", "Legal opinion on the validity of the securities", re.compile(r"opinion of .{0,60}(?:LLP|counsel)|legality opinion", re.I)),
    (
        "sales_or_underwriting_agreement",
        "Sales, underwriting or placement agreement",
        re.compile(r"sales agreement|underwriting agreement|placement agen|equity distribution agreement", re.I),
    ),
)
_WIRE = re.compile(r"\((?:GLOBE NEWSWIRE|BUSINESS WIRE|PRNewswire|ACCESSWIRE|Newsfile)\)|today announced|announced today|is pleased to announce", re.I)
_EARNINGS = re.compile(
    r"financial results|results for the (?:first|second|third|fourth) quarter|(?:first|second|third|fourth) quarter (?:fiscal )?(?:20\d\d )?results|fiscal (?:year|20\d\d) results",
    re.I,
)
_VOTING = re.compile(r"voting results|results of (?:its |the )?annual (?:general )?(?:and special )?meeting|shareholders? (?:approved|elected)", re.I)
_LISTING = re.compile(r"\bNasdaq\b.{0,200}(?:compliance|notification letter|bid price|listing rule|transfer to the nasdaq)", re.I | re.S)
_IDENTIFIER = re.compile(r"\bCUSIP\b|\bISIN\b|ticker symbol|name change|change of name", re.I)
_APPOINTMENT = re.compile(r"appoint(?:s|ed|ment)\b|joins (?:the )?board|names .{0,40}(?:chief|officer|director)", re.I)
_PERIOD = re.compile(r"((?:three|six|nine|twelve) months ended [A-Z][a-z]+ \d{1,2}, \d{4}|(?:fiscal )?year ended [A-Z][a-z]+ \d{1,2}, \d{4})", re.I)
_MATERIAL_CONTRACT = re.compile(r"^EX-10(?![0-9])", re.I)  # EX-10.x contracts, not EX-101 XBRL
_SKIP_FILE = re.compile(
    r"(?:^|/)(?:R\d+\.htm|Financial_Report\.xlsx|FilingSummary\.xml|MetaLinks\.json|.*\.(?:xml|xsd|jpg|jpeg|gif|png|json|zip|txt|paper))$", re.I
)
_TAG = re.compile(r"<[^>]+>")


def visible_text(html: str) -> str:
    """The text a reader would see: hidden inline-XBRL header, scripts and styles removed, whitespace collapsed."""
    t = re.sub(r"(?is)<ix:header>.*?</ix:header>", " ", html)
    t = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", t)
    t = htmlmod.unescape(_TAG.sub(" ", t)).replace("\xa0", " ")
    return re.sub(r"\s+", " ", t).strip()


def parse_index(html: str) -> list[dict[str, str]]:
    """Rows of an EDGAR filing index table: seq, description, filename, type and the document URL."""
    rows: list[dict[str, str]] = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        cells = [re.sub(r"\s+", " ", htmlmod.unescape(_TAG.sub(" ", c))).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        links = re.findall(r'href="([^"]+)"', row)
        if len(cells) < 4 or not links or not cells[2]:
            continue
        href = links[0].replace("/ix?doc=", "")
        rows.append(
            {
                "seq": cells[0],
                "description": cells[1],
                "filename": cells[2],
                "type": cells[3],
                "url": "https://www.sec.gov" + href if href.startswith("/") else href,
            }
        )
    return rows


def _classify_release(opening: str, names: tuple[str, ...]) -> tuple[str, str, str | None]:
    head = opening[:1500]
    if _EARNINGS.search(head):
        kind, what = "earnings_release", "Press release: quarterly or annual financial results"
    elif _VOTING.search(head):
        kind, what = "voting_results_release", "Press release: results of a shareholder meeting"
    elif _LISTING.search(head):
        kind, what = "listing_notice_release", "Press release: Nasdaq listing or compliance notice"
    elif _IDENTIFIER.search(head):
        kind, what = "corporate_identity_release", "Press release: name, ticker, CUSIP or ISIN change"
    elif _APPOINTMENT.search(opening[:800]):
        kind, what = "appointment_release", "Press release: board or management appointment"
    elif _WIRE.search(opening):
        kind, what = "press_release", "Press release"
    else:
        kind, what = "exhibit_99", "Exhibit 99 document (announcement or report furnished to the SEC)"
    headline = extract_headline(opening, names) if opening else None
    return kind, what, headline or None


def _classify_primary(form: str, opening: str, total_chars: int) -> tuple[str, str, str | None]:
    f = form.upper()
    if f.startswith("6-K"):
        if total_chars > COVER_MAX_CHARS:
            for kind, what, rx in _RULES:
                if rx.search(opening):
                    return kind, f"{what}, filed as the body of the Form 6-K", None
        return "cover_page", "Form 6-K cover page. It lists the exhibits; the content is in them.", None
    return _PRIMARY_KINDS.get(f.split("/")[0], "primary_document"), FORM_PLAIN.get(f, f"Primary document of the {form}"), None


# The confidential-treatment legend some filers print before a redacted agreement (Regulation S-K Item 601(b)(10)(iv) and 601(a)(6)).
_LEGEND_SENTENCE = re.compile(r"^(?=[^.]*\bINFORMATION\b)(?=[^.]*\b(?:EXCLUDED|OMITTED|REDACTED)\b)[^.]*\.\s*", re.I)
_LEGEND_MAX_SENTENCES = 5
_EXHIBIT_HEADER = re.compile(r"^(?:EX-\d+(?:\.\d+)?\s+\d+\s+\S+\s+)?(?:EX-\d+(?:\.\d+)?\s+)*(?:Exhibit\s+)?(?:\d+\.\d+\s+)?", re.I)
TITLE_CHARS = 120


def _contract_title(row: Mapping[str, str], opening: str) -> str | None:
    """EDGAR's description when the filer gave one; otherwise the opening words of the agreement."""
    description = row.get("description", "").strip()
    if description and description.upper() != row.get("type", "").upper():
        return description
    text = _EXHIBIT_HEADER.sub("", opening, count=1).strip()
    text, redacted = _strip_redaction_legend(text)
    if len(text) > TITLE_CHARS:
        text = text[:TITLE_CHARS].rsplit(" ", 1)[0] + "..."
    if redacted:
        text = (text + " " if text else "") + "(portions redacted under Regulation S-K Item 601)"
    return text or None


def _strip_redaction_legend(text: str) -> tuple[str, bool]:
    """Drop the leading redaction legend so the title is the heading of the agreement itself, and say whether one was there.

    Left in, the legend becomes the title of the exhibit in every index and search result and draws attention to the redaction rather than the contract.
    """
    redacted = False
    for _ in range(_LEGEND_MAX_SENTENCES):
        m = _LEGEND_SENTENCE.match(text)
        if not m:
            break
        text = text[m.end() :].lstrip()
        redacted = True
    return text, redacted


def classify_document(row: Mapping[str, str], opening: str, total_chars: int, form: str, names: tuple[str, ...] = ()) -> tuple[str, str, str | None]:
    """(kind, plain-language description, title) for one document listed in a filing index."""
    dtype = row.get("type", "").upper()
    if dtype == form.upper():
        return _classify_primary(form, opening, total_chars)
    if _MATERIAL_CONTRACT.match(dtype):
        return "material_contract", "Material contract filed as an exhibit", _contract_title(row, opening)
    if _WIRE.search(opening[:1500]):  # a press release can mention the circular or the 51-102 report it accompanies
        return _classify_release(opening, names)
    hay = " ".join((row.get("description", ""), row.get("filename", ""), opening))
    for kind, what, rx in _RULES:
        if rx.search(hay):
            return kind, what, None
    if dtype.startswith("EX-99"):
        return _classify_release(opening, names)
    if dtype.startswith("EX-101"):
        return "xbrl", "XBRL data files: machine-readable tags of the financial statements", None
    return "other", row.get("description") or dtype or "Document", None


def summarize_filing(form: str, filed: str, documents: list[dict[str, Any]]) -> str:
    """One sentence saying what the filing contains."""
    whats: list[str] = []
    for d in documents:
        if d["kind"] in ("cover_page", "xbrl", "other"):
            continue
        label = d["what"].split(":")[0] if d["kind"].endswith("_release") or d["kind"] == "press_release" else d["what"].split(",")[0]
        if d.get("title"):
            label = f"{label} ({d['title']})"
        if label not in whats:
            whats.append(label)
    if whats:
        verb = "furnished" if form.upper().startswith("6-K") else "filed"
        return f"Form {form} {verb} {filed} containing: " + "; ".join(whats) + "."
    return FORM_PLAIN.get(form.upper(), f"Form {form} filed {filed}.")


def _fetch_opening(client: httpx.Client, url: str) -> tuple[str, int]:
    """The first OPENING_CHARS of visible text and the visible length of what was read (capped at FETCH_BYTES)."""
    with client.stream("GET", url) as r:
        r.raise_for_status()
        buf = bytearray()
        for chunk in r.iter_bytes():
            buf += chunk
            if len(buf) >= FETCH_BYTES:
                break
    text = visible_text(buf.decode("utf-8", "replace"))
    return text[:OPENING_CHARS], len(text)


def describe_filing(
    client: httpx.Client, cik: str, form: str, filed: str, accession: str, names: tuple[str, ...] = (), pause: float = PAUSE_SECONDS
) -> dict[str, Any]:
    """Read one filing's index and exhibits and return the filing with each document explained."""
    index_url = f"{filing_url(cik, accession)}{accession}-index.htm"
    r = client.get(index_url)
    r.raise_for_status()
    time.sleep(pause)
    documents: list[dict[str, Any]] = []
    period: str | None = None
    for row in parse_index(r.text):
        if _SKIP_FILE.search(row["filename"]):
            continue
        opening, total = "", 0
        if row["url"].lower().endswith((".htm", ".html")):
            try:
                opening, total = _fetch_opening(client, row["url"])
            except httpx.HTTPError as exc:
                log.warning("exhibit fetch failed for %s: %s", row["url"], exc)
            time.sleep(pause)
        kind, what, title = classify_document(row, opening, total, form, names)
        if period is None and kind != "cover_page":
            m = _PERIOD.search(opening)
            period = m.group(1) if m else None
        documents.append(
            {"seq": row["seq"], "type": row["type"], "edgar_description": row["description"], "kind": kind, "what": what, "title": title, "url": row["url"]}
        )
    return {
        "form": form,
        "date": filed,
        "accession": accession,
        "index_url": index_url,
        "form_explained": FORM_PLAIN.get(form.upper(), f"Form {form}"),
        "period": period,
        "summary": summarize_filing(form, filed, documents),
        "documents": documents,
    }


def history_start(today: date | None = None, years: int = FILINGS_HISTORY_YEARS) -> str:
    """ISO date ``years`` before ``today``: the oldest filing the index covers."""
    t = today or date.today()
    try:
        return t.replace(year=t.year - years).isoformat()
    except ValueError:  # February 29
        return t.replace(year=t.year - years, day=28).isoformat()


def fetch_feed(client: httpx.Client, cik: str) -> list[dict[str, str]]:
    """Every filing in EDGAR's recent feed, newest first: form, filing date, accession number."""
    sub = client.get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json")
    sub.raise_for_status()
    recent = sub.json()["filings"]["recent"]
    return [{"form": f, "date": d, "accession": a} for f, d, a in zip(recent["form"], recent["filingDate"], recent["accessionNumber"], strict=True)]


def select_feed(feed: list[dict[str, str]], limit: int, form: str | None = None, since: str | None = None) -> list[dict[str, str]]:
    """The newest ``limit`` feed rows of one form (optional) filed on or after ``since`` (optional)."""
    rows = [r for r in feed if (form is None or r["form"].upper() == form.upper()) and (since is None or r["date"] >= since)]
    return rows[:limit]


def fetch_filing_index(
    cik: str,
    limit: int = DEFAULT_LIMIT,
    form: str | None = None,
    names: tuple[str, ...] = (),
    known: Mapping[str, dict[str, Any]] | None = None,
    pause: float = PAUSE_SECONDS,
    since: str | None = None,
) -> list[dict[str, Any]]:
    """The most recent ``limit`` filings (optionally one form type, optionally since a date) with every document explained.
    Filings already in ``known`` (keyed by accession number) are reused without touching EDGAR."""
    known = known or {}
    with paced_client(timeout=TIMEOUT, follow_redirects=True) as client:
        feed = fetch_feed(client, cik)
        return [
            known.get(r["accession"]) or describe_filing(client, cik, r["form"], r["date"], r["accession"], names, pause)
            for r in select_feed(feed, limit, form, since)
        ]


class FilingIndexCache:
    """Explained filings for the last FILINGS_HISTORY_YEARS, each read from EDGAR once and kept in memory and, when a
    store directory is given, on disk. The filing list refreshes every INDEX_TTL_SECONDS. A request that finds one or
    two unread filings reads them itself; a larger backlog (first start) is read by a background crawl while requests
    are answered with placeholders for the filings not yet read."""

    def __init__(
        self,
        cik: str,
        names: tuple[str, ...],
        ttl: float = INDEX_TTL_SECONDS,
        since: str | None = None,
        store: Path | None = None,
        pause: float = PAUSE_SECONDS,
    ) -> None:
        self._cik = cik
        self._names = names
        self._ttl = ttl
        self._since = since or history_start()
        self._store = store
        self._pause = pause
        self._lock = threading.Lock()
        self._known: dict[str, dict[str, Any]] = self._load_store()
        self._feed: list[dict[str, str]] | None = None
        self._feed_at = NEVER
        self._generation = 0  # bumped by invalidate(); a fetch that started before the bump does not count as fresh
        self._crawling = False

    @property
    def since(self) -> str:
        return self._since

    @property
    def crawling(self) -> bool:
        return self._crawling

    def invalidate(self) -> None:
        """Forget the feed's age so the next call reads the filing list again (a new filing was noticed)."""
        with self._lock:
            self._feed_at = NEVER
            self._generation += 1

    def get(self, limit: int = DEFAULT_LIMIT, form: str | None = None) -> list[dict[str, Any]]:
        limit = max(1, min(limit, MAX_LIMIT))
        try:
            feed = self._current_feed()
        except Exception as exc:  # noqa: BLE001 - EDGAR down and nothing cached yet
            log.warning("filing feed unavailable: %s", exc)
            return [
                {
                    "error": "filing index temporarily unavailable from EDGAR",
                    "source": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={self._cik}",
                }
            ]
        rows = select_feed(feed, limit, form, self._since)
        missing = [r for r in rows if r["accession"] not in self._known]
        if 0 < len(missing) <= SYNC_DESCRIBE_MAX:
            self._describe_many(missing)
        elif missing:
            self._start_crawl(select_feed(feed, MAX_LIMIT, None, self._since))
        return [self._known.get(r["accession"]) or self._placeholder(r) for r in rows]

    def find(self, accession: str) -> dict[str, Any] | None:
        """One filing by accession number, read on the spot when it is in the window but not yet known."""
        hit = self._known.get(accession)
        if hit:
            return hit
        try:
            feed = self._current_feed()
        except Exception as exc:  # noqa: BLE001
            log.warning("filing feed unavailable: %s", exc)
            return None
        row = next((r for r in select_feed(feed, MAX_LIMIT, None, self._since) if r["accession"] == accession), None)
        if row is None:
            return None
        self._describe_many([row])
        return self._known.get(accession)

    def _current_feed(self) -> list[dict[str, str]]:
        with self._lock:
            feed = self._feed
            generation = self._generation
            fresh = feed is not None and time.monotonic() - self._feed_at < self._ttl
        if fresh:
            return feed  # type: ignore[return-value]
        try:
            with paced_client(timeout=TIMEOUT, follow_redirects=True) as client:
                fetched = fetch_feed(client, self._cik)
        except Exception as exc:  # noqa: BLE001 - a stale feed beats a failed call
            if feed is None:
                raise
            log.warning("filing feed refresh failed, serving the previous list: %s", exc)
            with self._lock:
                self._feed_at = time.monotonic() - self._ttl + min(FEED_RETRY_SECONDS, self._ttl)  # try again soon, not in a full TTL
            return feed
        with self._lock:
            self._feed = fetched
            if self._generation == generation:  # an invalidate() during the fetch keeps the next call reading again
                self._feed_at = time.monotonic()
        return fetched

    def _describe_many(self, rows: list[dict[str, str]]) -> None:
        with paced_client(timeout=TIMEOUT, follow_redirects=True) as client:
            for r in rows:
                if r["accession"] in self._known:
                    continue
                try:
                    filing = describe_filing(client, self._cik, r["form"], r["date"], r["accession"], self._names, self._pause)
                except Exception as exc:  # noqa: BLE001 - one unreadable filing must not stop the rest
                    log.warning("could not describe filing %s: %s", r["accession"], exc)
                    continue
                self._remember(filing)

    def _remember(self, filing: dict[str, Any]) -> None:
        with self._lock:
            self._known = {**self._known, filing["accession"]: filing}
        if self._store is None:
            return
        try:
            self._store.mkdir(parents=True, exist_ok=True)
            target = self._store / f"{filing['accession']}.json"
            tmp = target.with_suffix(".tmp")
            tmp.write_text(json.dumps(filing, ensure_ascii=False), encoding="utf-8")
            tmp.replace(target)
        except OSError as exc:
            log.warning("could not store filing %s: %s", filing["accession"], exc)

    def _load_store(self) -> dict[str, dict[str, Any]]:
        if self._store is None or not self._store.is_dir():
            return {}
        known: dict[str, dict[str, Any]] = {}
        for path in sorted(self._store.glob("*.json")):
            try:
                filing = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                log.warning("ignoring unreadable stored filing %s: %s", path.name, exc)
                continue
            if isinstance(filing, dict) and filing.get("accession") == path.stem:
                known[path.stem] = filing
        if known:
            log.info("loaded %d explained filings from %s", len(known), self._store)
        return known

    def _start_crawl(self, rows: list[dict[str, str]]) -> None:
        with self._lock:
            if self._crawling:
                return
            self._crawling = True

        def run() -> None:
            try:
                log.info("reading %d filings from EDGAR in the background", sum(r["accession"] not in self._known for r in rows))
                self._describe_many(rows)
            finally:
                with self._lock:
                    self._crawling = False
                log.info("background filing crawl finished")

        threading.Thread(target=run, name="filing-crawl", daemon=True).start()

    def _placeholder(self, row: dict[str, str]) -> dict[str, Any]:
        return {
            "form": row["form"],
            "date": row["date"],
            "accession": row["accession"],
            "index_url": f"{filing_url(self._cik, row['accession'])}{row['accession']}-index.htm",
            "form_explained": FORM_PLAIN.get(row["form"].upper(), f"Form {row['form']}"),
            "period": None,
            "summary": PENDING_SUMMARY,
            "documents": [],
            "pending": True,
        }


KIND_LABELS: dict[str, str] = {
    "cover_page": "Cover page",
    "body": "Filing body",
    "press_release": "Press release",
    "earnings_release": "Earnings release",
    "voting_results_release": "Voting results release",
    "listing_notice_release": "Nasdaq notice release",
    "corporate_identity_release": "Corporate identity release",
    "appointment_release": "Appointment release",
    "exhibit_99": "Exhibit 99",
    "interim_financial_statements": "Interim financial statements",
    "annual_financial_statements": "Annual financial statements",
    "annual_report": "Annual report",
    "shelf_registration": "Shelf registration statement",
    "prospectus_supplement": "Prospectus supplement",
    "sec_correspondence": "SEC correspondence",
    "mdna": "Management's discussion and analysis",
    "certifications": "Officer certifications",
    "material_contract": "Material contract",
    "circular": "Management information circular",
    "notice_of_meeting": "Notice of meeting",
    "proxy_form": "Form of proxy",
    "insider_report": "Insider report",
    "voting_results_report": "Voting results report",
    "material_change_report": "Material change report",
    "notice_of_record_date": "Notice of record date",
    "auditor_consent": "Auditor consent",
    "legal_opinion": "Legal opinion",
    "sales_or_underwriting_agreement": "Sales or underwriting agreement",
    "xbrl": "XBRL data",
    "other": "Other document",
}


def kind_label(kind: str) -> str:
    return KIND_LABELS.get(kind, kind.replace("_", " ").capitalize())


def render_filings_markdown(filings: list[dict[str, Any]], profile: Any, base_url: str, since: str | None = None) -> str:
    """A page a person or an assistant can read: every filing, every document inside it, what it is, where it is, and the
    full text of each document that carries prose, served from this host."""
    base = base_url.rstrip("/")
    window = f"Every filing on EDGAR since {since}" if since else "Every recent filing on EDGAR"
    lines = [
        f"# {profile.legal_name} ({profile.listing.exchange_display}: {profile.ticker}): SEC filings explained",
        "",
        f"{window} with each document inside it identified in plain language, so a 6-K cover page no longer hides "
        "what was filed. Press releases, shareholder letters, financial statements, MD&A and meeting materials are also served here "
        "in full, word for word as filed (the text links). Read live from EDGAR (CIK "
        f"{profile.listing.cik}) and refreshed every {INDEX_TTL_SECONDS // 60} minutes. Machine-readable copy: {base}/filings.json "
        "(query parameters limit and form). MCP tools: filing_index and filing_text. Public information only, no investment advice.",
        "",
    ]
    for f in filings:
        if "error" in f:
            lines += [f"Filings list unavailable: {f['error']} (source {f.get('source', 'EDGAR')}).", ""]
            continue
        lines += [f"## {f['date']} Form {f['form']}", "", f"{f['summary'].rstrip('.')}."]
        if f.get("period"):
            lines.append(f"Period: {f['period']}.")
        lines += [f"{f.get('form_explained', '')} EDGAR index: {f['index_url']}".strip(), ""]
        for d in f.get("documents", []):
            what = d.get("title") or d.get("what") or d.get("edgar_description") or ""
            text = f" | text {d['text_url']}" if d.get("text_url") else ""
            lines.append(f"- {kind_label(d['kind'])}: {what} ({d['type']}){text} | EDGAR {d['url']}")
        lines.append("")
    lines += ["Source: SEC EDGAR, https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=" + profile.listing.cik, ""]
    return "\n".join(lines)
