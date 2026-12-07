"""Headline financials read straight from a filing's XBRL instance document.

EDGAR's company facts API can lag a filing by months (and sometimes never ingests a period). Every
XBRL-tagged 20-F or 6-K on EDGAR also carries an "extracted XBRL instance document", a plain XML file
with the same facts. This module finds that file, reads the consolidated figures for the period the
filing reports on, and merges them into the company facts summary, so the agent serves the latest
filed numbers rather than the API's view of them. Everything is cited back to the filing.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from io import BytesIO
from typing import Any

import httpx

from ticker_visibility.server.edgar_data import ANNUAL_DAYS, CONCEPTS, DURATION_FIELDS, EDGAR_ARCHIVE, QUARTER_DAYS, _user_agent, filing_url
from ticker_visibility.server.filing_index import parse_index

log = logging.getLogger(__name__)

XBRLI = "http://www.xbrl.org/2003/instance"
ANNUAL_FORMS = frozenset({"20-F", "20-F/A", "10-K", "10-K/A", "40-F", "40-F/A"})
INTERIM_FORMS = frozenset({"6-K", "6-K/A", "10-Q", "10-Q/A"})
INSTANCE_DESCRIPTION = "XBRL INSTANCE"
INSTANCE_SUFFIX = "_htm.xml"
MAX_INSTANCE_BYTES = 40_000_000
PAUSE_SECONDS = 0.12
COMPARATIVE_DAYS = (350, 380)  # the comparative period ends about a year before the current one
INSTANCE_SOURCE = "filing XBRL instance document"
API_SOURCE = "EDGAR company facts API"
INSTANCE_NOTE = (
    f"Periods marked data_source '{INSTANCE_SOURCE}' were read from the filing's own XBRL instance document because "
    "the company facts API had not processed that filing yet; the figures are the ones the company filed."
)
COMPARATIVE_NOTE = (
    "Prior-period comparative as presented in this filing; a later filing can restate an earlier period, for example for discontinued operations."
)
_PREFIXES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ifrs-full", re.compile(r"xbrl\.ifrs\.org/taxonomy/[^/]+/ifrs-full/?$")),
    ("us-gaap", re.compile(r"fasb\.org/us-gaap")),
    ("dei", re.compile(r"xbrl\.sec\.gov/dei")),
)
_DEI = "dei:"


@dataclass(frozen=True)
class Fact:
    """One tagged value with its period. ``end`` is the instant for balance items."""

    concept: str
    value: str
    unit: str | None
    start: str | None
    end: str | None
    instant: bool
    dimensional: bool
    decimals: str | None


def canonical_prefix(uri: str) -> str | None:
    """'ifrs-full', 'us-gaap' or 'dei' for the year-stamped namespace URIs filings use, else None."""
    return next((prefix for prefix, rx in _PREFIXES if rx.search(uri)), None)


def _contexts(root: ET.Element) -> dict[str, tuple[str | None, str | None, bool, bool]]:
    out: dict[str, tuple[str | None, str | None, bool, bool]] = {}
    for c in root.iter(f"{{{XBRLI}}}context"):
        period = c.find(f"{{{XBRLI}}}period")
        if period is None:
            continue
        instant = period.findtext(f"{{{XBRLI}}}instant")
        dimensional = c.find(f".//{{{XBRLI}}}segment") is not None or c.find(f".//{{{XBRLI}}}scenario") is not None
        if instant:
            out[c.get("id", "")] = (None, instant, True, dimensional)
        else:
            out[c.get("id", "")] = (period.findtext(f"{{{XBRLI}}}startDate"), period.findtext(f"{{{XBRLI}}}endDate"), False, dimensional)
    return out


def _units(root: ET.Element) -> dict[str, str]:
    out: dict[str, str] = {}
    for u in root.iter(f"{{{XBRLI}}}unit"):
        measure = u.findtext(f".//{{{XBRLI}}}measure") or ""
        out[u.get("id", "")] = measure.split(":")[-1]
    return out


def parse_instance(data: bytes) -> tuple[Fact, ...]:
    """Every IFRS, US GAAP and dei fact in an instance document, with its context resolved."""
    namespaces: dict[str, str] = {}
    root: ET.Element | None = None
    for event, payload in ET.iterparse(BytesIO(data), events=("start-ns", "end")):
        if event == "start-ns":
            _, uri = payload
            prefix = canonical_prefix(uri)
            if prefix:
                namespaces[uri] = prefix
        else:
            root = payload
    if root is None:
        return ()
    contexts = _contexts(root)
    units = _units(root)
    facts: list[Fact] = []
    for el in root:
        if not el.tag.startswith("{"):
            continue
        uri, name = el.tag[1:].split("}", 1)
        prefix = namespaces.get(uri)
        ctx = contexts.get(el.get("contextRef", ""))
        if prefix is None or ctx is None or el.text is None:
            continue
        start, end, instant, dimensional = ctx
        facts.append(Fact(f"{prefix}:{name}", el.text.strip(), units.get(el.get("unitRef", "")), start, end, instant, dimensional, el.get("decimals")))
    return tuple(facts)


def dei_values(facts: Iterable[Fact]) -> dict[str, str]:
    """Cover-page values keyed by local name, consolidated contexts only."""
    return {f.concept[len(_DEI) :]: f.value for f in facts if f.concept.startswith(_DEI) and not f.dimensional}


def fiscal_year_for(period_end: str, fiscal_year_end: str) -> int:
    """The calendar year the fiscal year containing ``period_end`` ends in (MM-DD fiscal year end)."""
    end = date.fromisoformat(period_end)
    return end.year if period_end[5:] <= fiscal_year_end else end.year + 1


def _precision(fact: Fact) -> float:
    if fact.decimals in (None, "INF"):
        return float("inf")
    try:
        return float(fact.decimals)
    except ValueError:
        return float("-inf")


def _days(fact: Fact) -> int | None:
    if not fact.start or not fact.end:
        return None
    return (date.fromisoformat(fact.end) - date.fromisoformat(fact.start)).days


def _pick(facts: Iterable[Fact], concepts: tuple[str, ...], *, end: str, duration: bool, window: tuple[int, int] | None) -> Fact | None:
    """The consolidated fact for ``end`` among the candidate concepts, most precise first, first concept wins."""
    for concept in concepts:
        matches = [
            f
            for f in facts
            if f.concept == concept
            and not f.dimensional
            and f.end == end
            and f.instant is not duration
            and (window is None or _days(f) is not None and window[0] <= _days(f) <= window[1])
        ]
        if matches:
            return max(matches, key=_precision)
    return None


def _figures(facts: tuple[Fact, ...], end: str, window: tuple[int, int]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    currency = None
    start = None
    for field, concepts in CONCEPTS.items():
        duration = field in DURATION_FIELDS
        fact = _pick(facts, concepts, end=end, duration=duration, window=window if duration else None)
        if fact is None:
            continue
        out[field] = int(float(fact.value))
        currency = currency or fact.unit
        if duration and fact.start:
            start = fact.start
    if not out:
        return {}
    return {"period_end": end, **({"period_start": start} if start else {}), "currency": currency, **out}


def _comparative_end(facts: tuple[Fact, ...], end: str, window: tuple[int, int]) -> str | None:
    """End date of the prior-period comparative: the latest consolidated duration fact ending about a year before ``end``."""
    target = date.fromisoformat(end)
    ends = {
        f.end
        for f in facts
        if f.end
        and not f.instant
        and not f.dimensional
        and (d := _days(f)) is not None
        and window[0] <= d <= window[1]
        and COMPARATIVE_DAYS[0] <= (target - date.fromisoformat(f.end)).days <= COMPARATIVE_DAYS[1]
    }
    return max(ends) if ends else None


def shares_from_instance(facts: Iterable[Fact], *, form: str, filed: str) -> dict[str, Any] | None:
    picks = [f for f in facts if f.concept == "dei:EntityCommonStockSharesOutstanding" and not f.dimensional and f.end]
    if not picks:
        return None
    s = max(picks, key=lambda f: f.end or "")
    return {"value": int(float(s.value)), "as_of": s.end, "form": form, "filed": filed}


def summarize_instance(facts: tuple[Fact, ...], *, form: str, filed: str, url: str, instance_url: str) -> dict[str, Any] | None:
    """The reported period in the same shape as the company facts summary, plus its prior-period comparative."""
    dei = dei_values(facts)
    doc_form = dei.get("DocumentType", form)
    annual = doc_form in ANNUAL_FORMS or form in ANNUAL_FORMS
    window = ANNUAL_DAYS if annual else QUARTER_DAYS
    end = dei.get("DocumentPeriodEndDate") or max((f.end for f in facts if f.end and not f.dimensional), default=None)
    if not end:
        return None
    current = _figures(facts, end, window)
    if not current:
        return None
    fye = dei.get("CurrentFiscalYearEndDate", "").lstrip("-") or end[5:]
    out: dict[str, Any] = {
        **current,
        "form": form,
        "filed": filed,
        "fiscal_period": dei.get("DocumentFiscalPeriodFocus") or ("FY" if annual else None),
        "fiscal_year": fiscal_year_for(end, fye),
        "url": url,
        "instance_url": instance_url,
        "data_source": INSTANCE_SOURCE,
        "shares_outstanding": shares_from_instance(facts, form=form, filed=filed),
    }
    prior_end = _comparative_end(facts, end, window)
    if prior_end:
        comparative = _figures(facts, prior_end, window)
        if comparative:
            out["comparative"] = {**comparative, "note": COMPARATIVE_NOTE}
    return out


def find_instance_url(index_html: str) -> str | None:
    """The extracted XBRL instance document listed on an EDGAR filing index page."""
    for row in parse_index(index_html):
        if row["type"].upper() == "XML" and (INSTANCE_DESCRIPTION in row["description"].upper() or row["filename"].lower().endswith(INSTANCE_SUFFIX)):
            return row["url"]
    return None


def xbrl_filings(submissions: dict[str, Any]) -> list[dict[str, Any]]:
    """Periodic filings that carry XBRL, newest first, from the EDGAR submissions feed."""
    recent = submissions.get("filings", {}).get("recent", {})
    rows: list[dict[str, Any]] = []
    for form, filed, report, acc, tagged in zip(
        recent.get("form", []),
        recent.get("filingDate", []),
        recent.get("reportDate", []),
        recent.get("accessionNumber", []),
        recent.get("isXBRL", []),
        strict=True,
    ):
        if not tagged:
            continue
        kind = "annual" if form in ANNUAL_FORMS else "interim" if form in INTERIM_FORMS else None
        if kind:
            rows.append({"form": form, "filed": filed, "report_date": report, "accession": acc, "kind": kind})
    return sorted(rows, key=lambda r: (r["report_date"], r["filed"]), reverse=True)


def _fetch_bytes(client: httpx.Client, url: str) -> bytes | None:
    with client.stream("GET", url) as r:
        r.raise_for_status()
        declared = int(r.headers.get("content-length") or 0)
        if declared > MAX_INSTANCE_BYTES:
            log.warning("instance document too large (%d bytes): %s", declared, url)
            return None
        buf = bytearray()
        for chunk in r.iter_bytes():
            buf += chunk
            if len(buf) > MAX_INSTANCE_BYTES:
                log.warning("instance document exceeded %d bytes: %s", MAX_INSTANCE_BYTES, url)
                return None
    return bytes(buf)


def fetch_filing_financials(client: httpx.Client, cik: str, filing: dict[str, Any]) -> dict[str, Any] | None:
    """Index page, then instance document, then the summarised period. None when the filing has no usable instance."""
    base = filing_url(cik, filing["accession"])
    index_url = f"{base}{filing['accession']}-index.htm"
    try:
        index = client.get(index_url)
        index.raise_for_status()
        instance_url = find_instance_url(index.text)
        if not instance_url:
            return None
        data = _fetch_bytes(client, instance_url)
        if data is None:
            return None
        facts = parse_instance(data)
    except (httpx.HTTPError, ET.ParseError, ValueError) as exc:
        log.warning("could not read XBRL instance for %s: %s", filing["accession"], exc)
        return None
    return summarize_instance(facts, form=filing["form"], filed=filing["filed"], url=base, instance_url=instance_url)


def _newer(filing: dict[str, Any], period: dict[str, Any] | None) -> bool:
    if period is None:
        return True
    return (filing["report_date"], filing["filed"]) > (period.get("period_end", ""), period.get("filed", ""))


def _with_source(period: dict[str, Any] | None) -> dict[str, Any] | None:
    if period is None:
        return None
    return {**period, "data_source": period.get("data_source", API_SOURCE)}


def refresh_summary(summary: dict[str, Any], filings: list[dict[str, Any]], fetch: Callable[[dict[str, Any]], dict[str, Any] | None]) -> dict[str, Any]:
    """``summary`` with any period a filing reports more recently than the API replaced by the filing's own figures.

    ``filings`` come from :func:`xbrl_filings` (newest first); ``fetch`` reads one filing and may return None.
    The input is never mutated.
    """
    out = {**summary, "latest_annual": _with_source(summary.get("latest_annual")), "latest_interim": _with_source(summary.get("latest_interim"))}
    replaced = False
    for kind, key in (("annual", "latest_annual"), ("interim", "latest_interim")):
        newest = next((f for f in filings if f["kind"] == kind), None)
        if newest is None or not _newer(newest, summary.get(key)):
            continue
        period = fetch(newest)
        if not period:
            continue
        shares = period.get("shares_outstanding")
        out[key] = {k: v for k, v in period.items() if k != "shares_outstanding"}
        replaced = True
        current = out.get("shares_outstanding")
        if shares and (current is None or (shares["as_of"], shares["filed"]) >= (current.get("as_of", ""), current.get("filed", ""))):
            out["shares_outstanding"] = shares
    annual = out.get("latest_annual")
    if annual:
        out["fiscal_year_end"] = annual["period_end"][5:]
    out["currency"] = out.get("currency") or next((p["currency"] for p in (out["latest_annual"], out["latest_interim"]) if p and p.get("currency")), None)
    if replaced:
        out["note"] = f"{summary.get('note', '')} {INSTANCE_NOTE}".strip()
    return out


def refresh_from_edgar(summary: dict[str, Any], cik: str, submissions: dict[str, Any], cache: dict[str, dict[str, Any] | None]) -> dict[str, Any]:
    """Network-backed :func:`refresh_summary`; ``cache`` keeps each filing's figures by accession across refreshes."""
    filings = xbrl_filings(submissions)
    with httpx.Client(headers=_user_agent(), timeout=60, follow_redirects=True) as client:

        def fetch(filing: dict[str, Any]) -> dict[str, Any] | None:
            if filing["accession"] not in cache:
                cache[filing["accession"]] = fetch_filing_financials(client, cik, filing)
            return cache[filing["accession"]]

        return refresh_summary(summary, filings, fetch)


__all__ = [
    "API_SOURCE",
    "EDGAR_ARCHIVE",
    "INSTANCE_NOTE",
    "INSTANCE_SOURCE",
    "Fact",
    "canonical_prefix",
    "fetch_filing_financials",
    "find_instance_url",
    "fiscal_year_for",
    "parse_instance",
    "refresh_from_edgar",
    "refresh_summary",
    "shares_from_instance",
    "summarize_instance",
    "xbrl_filings",
]
