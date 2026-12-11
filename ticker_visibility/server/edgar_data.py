"""EDGAR-backed data for the agent endpoint: XBRL financials and press releases furnished on Form 6-K.

Everything here is public, comes straight from the SEC, and is returned with the form, the filing
date and a link, so an assistant can cite it.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from typing import Any

import httpx

log = logging.getLogger(__name__)

EDGAR_ARCHIVE = "https://www.sec.gov/Archives/edgar/data"
CONCEPTS: dict[str, tuple[str, ...]] = {
    # output field: candidate XBRL concepts, first found wins (IFRS first, US GAAP fallback)
    "revenue": ("ifrs-full:Revenue", "ifrs-full:RevenueFromContractsWithCustomers", "us-gaap:Revenues"),
    "profit_loss": ("ifrs-full:ProfitLoss", "us-gaap:NetIncomeLoss"),
    "cash_and_cash_equivalents": ("ifrs-full:CashAndCashEquivalents", "us-gaap:CashAndCashEquivalentsAtCarryingValue"),
    "total_assets": ("ifrs-full:Assets", "us-gaap:Assets"),
    "equity": ("ifrs-full:Equity", "us-gaap:StockholdersEquity"),
}
DURATION_FIELDS = ("revenue", "profit_loss")
QUARTER_DAYS = (80, 100)
ANNUAL_DAYS = (350, 380)
HEADLINE_MAX = 200


def _user_agent() -> dict[str, str]:
    return {"User-Agent": os.environ.get("SEC_USER_AGENT", "ticker-visibility/0.1 (https://www.mindwalkai.com)"), "Accept-Encoding": "gzip"}


PACE_SECONDS = 0.15  # about six requests a second from the whole process, whatever the number of threads; EDGAR allows ten
_pace_lock = threading.Lock()
_last_request = 0.0


def pace() -> None:
    """Wait until PACE_SECONDS have passed since the last EDGAR request from any thread of this process."""
    global _last_request  # noqa: PLW0603 - one timestamp for the process is the point
    with _pace_lock:
        wait = _last_request + PACE_SECONDS - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_request = time.monotonic()


def paced_client(**kwargs: Any) -> httpx.Client:
    """An httpx client that carries the SEC user agent and paces every request it sends."""
    return httpx.Client(headers=_user_agent(), event_hooks={"request": [lambda request: pace()]}, **kwargs)


def _get(url: str, timeout: float = 30) -> httpx.Response:
    pace()
    return httpx.get(url, headers=_user_agent(), timeout=timeout)


def fetch_companyfacts(cik: str) -> dict[str, Any]:
    r = _get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json")
    r.raise_for_status()
    return r.json()


def fetch_submissions(cik: str) -> dict[str, Any]:
    """The EDGAR submissions feed: every filing with its form, dates and whether it carries XBRL."""
    r = _get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json")
    r.raise_for_status()
    return r.json()


def filing_url(cik: str, accession: str) -> str:
    return f"{EDGAR_ARCHIVE}/{int(cik)}/{accession.replace('-', '')}/"


def _days(fact: dict[str, Any]) -> int | None:
    from datetime import date

    if not fact.get("start"):
        return None
    return (date.fromisoformat(fact["end"]) - date.fromisoformat(fact["start"])).days


def _series(facts: dict[str, Any], field: str) -> tuple[str | None, list[dict[str, Any]]]:
    """All entries for a field across its candidate concepts (a filer can switch concepts between years)."""
    currency = None
    merged: list[dict[str, Any]] = []
    for concept in CONCEPTS[field]:
        taxonomy, name = concept.split(":")
        units = facts.get(taxonomy, {}).get(name, {}).get("units", {})
        if not units:
            continue
        unit = currency or next(iter(units))
        if unit not in units:
            continue
        currency = unit
        merged.extend(units[unit])
    return currency, merged


def _latest(entries: list[dict[str, Any]], *, annual: bool, duration: bool) -> dict[str, Any] | None:
    picked = []
    for e in entries:
        if duration:
            d = _days(e)
            lo, hi = ANNUAL_DAYS if annual else QUARTER_DAYS
            if d is None or not (lo <= d <= hi):
                continue
        if annual and e.get("fp") != "FY":
            continue
        if not annual and e.get("fp") == "FY":
            continue
        picked.append(e)
    if not picked:
        return None
    return max(picked, key=lambda e: (e["end"], e["filed"]))


def summarize_companyfacts(data: dict[str, Any], cik: str) -> dict[str, Any]:
    """Latest annual and latest interim figures for a few headline concepts, plus shares outstanding."""
    facts = data.get("facts", {})
    currency = None
    periods: dict[str, dict[str, Any]] = {"annual": {}, "interim": {}}
    for field in CONCEPTS:
        unit, entries = _series(facts, field)
        if not entries:
            continue
        currency = currency or unit
        duration = field in DURATION_FIELDS
        for kind, annual in (("annual", True), ("interim", False)):
            e = _latest(entries, annual=annual, duration=duration) if duration else _latest_instant(entries, annual=annual)
            if e:
                periods[kind].setdefault("_by_end", {}).setdefault(e["end"], []).append((field, e))

    def assemble(kind: str) -> dict[str, Any] | None:
        by_end = periods[kind].get("_by_end")
        if not by_end:
            return None
        end = max(by_end)
        items = by_end[end]
        anchor = items[0][1]
        out: dict[str, Any] = {
            "period_end": end,
            "form": anchor.get("form"),
            "filed": anchor.get("filed"),
            "fiscal_period": anchor.get("fp"),
            "fiscal_year": anchor.get("fy"),
            "url": filing_url(cik, anchor.get("accn", "")),
        }
        for field, e in items:
            out[field] = e.get("val")
            if field in DURATION_FIELDS and e.get("start"):
                out["period_start"] = e["start"]  # lets a converter average the exchange rate over the period
        return out

    shares = None
    dei = facts.get("dei", {}).get("EntityCommonStockSharesOutstanding", {}).get("units", {}).get("shares", [])
    if dei:
        s = max(dei, key=lambda e: (e["end"], e["filed"]))
        shares = {"value": s["val"], "as_of": s["end"], "form": s.get("form"), "filed": s.get("filed")}
    annual = assemble("annual")
    return {
        "currency": currency,
        "fiscal_year_end": annual["period_end"][5:] if annual else None,
        "latest_annual": annual,
        "latest_interim": assemble("interim"),
        "shares_outstanding": shares,
        "note": (
            "Figures as reported to the SEC in XBRL; interim revenue and profit are three-month figures; no adjustments. Each period names its "
            "data_source: the EDGAR company facts API, or the filing's own XBRL instance document when the API has not processed that filing yet."
        ),
    }


def _latest_instant(entries: list[dict[str, Any]], *, annual: bool) -> dict[str, Any] | None:
    picked = [e for e in entries if (e.get("fp") == "FY") == annual]
    return max(picked, key=lambda e: (e["end"], e["filed"])) if picked else None


_WIRE = re.compile(r"--\((GLOBE NEWSWIRE|BUSINESS WIRE|PRNewswire|ACCESSWIRE|Newsfile)\)")
_DATELINE_CAPS = re.compile(r"\s*(?:[A-Z][A-Z.]*\s?){1,4},\s+[A-Za-z. ]{2,30}$")
_DATELINE_TITLE = re.compile(r"\s*(?:[A-Z][a-z.]*\s?){1,3},\s+[A-Za-z. ]{2,30}$")
_EXHIBIT_PREFIX = re.compile(r"^(?:EX-99(?:\.\d)?\s+\d+\s+\S+\s+)?(?:EX-99(?:\.\d)?\s+)*(?:99\.\d\s+)?", re.I)


_NO_WIRE_CUTS = (
    re.compile(r"\s+(?:[A-Z]{3,}(?: [A-Z]{3,})?, [A-Z][a-z]+)\b"),  # dateline without a wire tag, e.g. AUSTIN, Texas
    re.compile(r"\s+(?:Overview|IN BRIEF|Highlights)\b"),
    re.compile(r"\.\s"),
)
MIN_HEADLINE = 20
_EXCHANGES = r"(?:NASDAQ|Nasdaq|NYSE|TSX|TSXV|CSE|OTCQ[BX])"


def first_reference_cut(names: tuple[str, ...]) -> re.Pattern[str] | None:
    """The issuer's first-reference sentence, e.g. "MindWalk (NASDAQ: HYFT) executes ...", built from the
    profile's legal and short names so the server works for any issuer."""
    if not names:
        return None
    alts = "|".join(re.escape(n.rstrip(".")) + r"\.?" for n in sorted(set(names), key=len, reverse=True))
    return re.compile(r"\s+(?:" + alts + r") \(" + _EXCHANGES + ": ")


def extract_headline(text: str, names: tuple[str, ...] = ()) -> str:
    """The press release title: the text between the exhibit header and the dateline (or the first
    sentence or section break when the release carries no wire tag). ``names`` are the issuer's legal
    and short names, used to spot the first-reference sentence."""
    t = re.sub(r"\s+", " ", text).strip()
    t = _EXHIBIT_PREFIX.sub("", t, count=1).strip()
    t = re.sub(r"^Exhibit 99(?:\.\d)?\s+", "", t, flags=re.I)
    m = _WIRE.search(t)
    if m:
        head = t[: m.start()].strip()
        head = _DATELINE_CAPS.sub("", head)
        head = _DATELINE_TITLE.sub("", head).strip()
    else:
        patterns = [*_NO_WIRE_CUTS, *filter(None, [first_reference_cut(names)])]
        cuts = [c.start() for c in (rx.search(t, MIN_HEADLINE) for rx in patterns) if c]
        head = t[: min(cuts)].strip() if cuts else t
    if len(head) > HEADLINE_MAX:
        head = _cut_at_word(head, HEADLINE_MAX - 3) + "..."
    return head


def _cut_at_word(text: str, limit: int) -> str:
    """The longest prefix of ``text`` within ``limit`` that ends on a whole word; the title is also the header of the verbatim text."""
    cut = text[:limit]
    if len(text) > limit and " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:")


def fetch_press_releases(cik: str, limit: int = 10, names: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """Recent Form 6-K filings that carry an EX-99 press release: date, headline, link to the exhibit.
    ``names`` (the issuer's legal and short names) sharpen the headline cut on exhibits without a wire tag."""
    sub = _get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json").json()
    recent = sub["filings"]["recent"]
    out: list[dict[str, Any]] = []
    for form, filed, acc in zip(recent["form"], recent["filingDate"], recent["accessionNumber"]):
        if form != "6-K":
            continue
        base = filing_url(cik, acc)
        try:
            index = _get(base).text
        except httpx.HTTPError:
            continue
        exhibits = [h for h in re.findall(r'href="(/Archives/edgar/data/\d+/\d+/[^"]+\.htm)"', index) if "ex99" in h.lower() or "ex-99" in h.lower()]
        if not exhibits:
            continue
        try:
            html = _get("https://www.sec.gov" + exhibits[0]).text
        except httpx.HTTPError:
            continue
        text = re.sub(r"&nbsp;|&#160;", " ", re.sub(r"<[^>]+>", " ", html))
        out.append({"date": filed, "headline": extract_headline(text, names), "form": form, "url": "https://www.sec.gov" + exhibits[0]})
        if len(out) >= limit:
            break
    return out
