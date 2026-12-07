"""Fetchers for the public surfaces bots and assistants read.

Every fetcher returns a SurfaceRecord and never raises: a failed fetch is itself a finding.
Parsing is split from fetching so the parsers can be tested on saved page text.
"""

from __future__ import annotations

import logging
import os
import re
from html import unescape
from typing import Any

import httpx

from .observations import SurfaceRecord

log = logging.getLogger(__name__)

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
SEC_HEADERS = {
    "User-Agent": os.environ.get("SEC_USER_AGENT", "ticker-visibility/0.1 (set SEC_USER_AGENT to your contact)"),
    "Accept": "application/json",
}
TIMEOUT = httpx.Timeout(20.0)

# Fallback only. EDGAR submissions carry ``country`` and ``foreignStateTerritory`` as text for
# foreign addresses; these codes are used when those fields are absent. Canadian provinces and the
# most common foreign domiciles. Verify any addition against SEC's published code list.
SEC_REGION_CODES = {
    "A0": ("Alberta", "Canada"),
    "A1": ("British Columbia", "Canada"),
    "A2": ("Manitoba", "Canada"),
    "A3": ("New Brunswick", "Canada"),
    "A4": ("Newfoundland and Labrador", "Canada"),
    "A5": ("Nova Scotia", "Canada"),
    "A6": ("Ontario", "Canada"),
    "A7": ("Prince Edward Island", "Canada"),
    "A8": ("Quebec", "Canada"),
    "A9": ("Saskatchewan", "Canada"),
    "B0": ("Yukon", "Canada"),
    "Z4": ("Canada (federal)", "Canada"),
    "X0": ("United Kingdom", "United Kingdom"),
    "D0": ("Bermuda", "Bermuda"),
    "E9": ("Cayman Islands", "Cayman Islands"),
    "F4": ("China", "China"),
    "K3": ("Hong Kong", "Hong Kong"),
    "L2": ("Ireland", "Ireland"),
    "L3": ("Israel", "Israel"),
    "N4": ("Luxembourg", "Luxembourg"),
    "P7": ("Netherlands", "Netherlands"),
    "V8": ("Switzerland", "Switzerland"),
}

VENDOR_FIELDS = ("name", "description", "sector", "industry", "headquarters", "country", "employees", "executives", "website")
NASDAQ_FIELDS = ("name", "description", "sector", "industry", "headquarters", "country", "website")

TICKER_RE = re.compile(r"^[A-Z][A-Z.\-]{0,9}$")
CIK_RE = re.compile(r"^\d{1,10}$")


def _num(text: str | None) -> float | None:
    """Parse '1.2M', '$0.72', '238,250', '53.24 million', '3.2T' into a float."""
    if text is None:
        return None
    s = str(text).strip().replace(",", "").replace("$", "")
    m = re.match(r"^(-?\d+(?:\.\d+)?)\s*([kKmMbBtT]|million|billion|trillion|thousand)?", s, re.I)
    if not m:
        return None
    value = float(m.group(1))
    unit = (m.group(2) or "").lower()
    mult = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "billion": 1e9, "t": 1e12, "trillion": 1e12}.get(unit, 1.0)
    return value * mult


def _check_ticker(ticker: str) -> str:
    if not TICKER_RE.match(ticker):
        raise ValueError(f"invalid ticker {ticker!r}")
    return ticker


def _check_cik(cik: str) -> str:
    if not CIK_RE.match(cik):
        raise ValueError(f"invalid CIK {cik!r}")
    return cik


def _fetch_failure(surface: str, url: str, exc: Exception) -> SurfaceRecord:
    log.warning("%s fetch failed: %s", surface, exc)
    return SurfaceRecord(surface, url, False, error=f"fetch failed: {exc}")


def _parse_failure(surface: str, url: str, exc: Exception) -> SurfaceRecord:
    log.error("%s parser error", surface, exc_info=exc)
    return SurfaceRecord(surface, url, False, error=f"parser error (tool bug, not an issuer gap): {exc}", skipped=True)


def page_text(html: str) -> str:
    """Visible text with whitespace collapsed. Scripts and styles removed first."""
    no_script = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", no_script))).strip()


def _title(html: str) -> str | None:
    m = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
    return unescape(m.group(1)).strip() if m else None


def _grab(pattern: str, text: str, group: int = 1) -> str | None:
    m = re.search(pattern, text)
    return m.group(group).strip() if m else None


# ---------------------------------------------------------------- EDGAR


def _region(code: str | None) -> tuple[str | None, str | None]:
    if not code:
        return None, None
    if code in SEC_REGION_CODES:
        return SEC_REGION_CODES[code]
    if re.fullmatch(r"[A-Z]{2}", code):
        return code, "United States"
    return code, None


def parse_edgar_submissions(data: dict[str, Any]) -> dict[str, Any]:
    recent = data.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    dates = recent.get("filingDate", [])
    accessions = recent.get("accessionNumber", [])
    docs = recent.get("primaryDocument", [])
    filings = [{"form": f, "date": d, "accession": a, "document": p} for f, d, a, p in zip(forms, dates, accessions, docs, strict=False)][:25]
    form_set = set(forms[:200])
    if form_set & {"20-F", "6-K", "40-F"}:
        filer_type = "foreign_private_issuer"
    elif form_set & {"10-K", "10-Q"}:
        filer_type = "domestic"
    else:
        filer_type = None
    biz = data.get("addresses", {}).get("business", {}) or {}
    region, country = _region(biz.get("stateOrCountry") or biz.get("countryCode"))
    if biz.get("foreignStateTerritory"):
        region = str(biz["foreignStateTerritory"]).title()
    if biz.get("country"):
        country = str(biz["country"]).split(",")[-1].strip()
    city = (biz.get("city") or "").title() or None
    hq = ", ".join(x for x in (city, region) if x) or None
    inc_region, inc_country = _region(data.get("stateOfIncorporation"))
    return {
        "name": data.get("name"),
        "former_names": [n.get("name") for n in data.get("formerNames", [])],
        "sic": data.get("sic"),
        "sic_description": data.get("sicDescription"),
        "state_of_incorporation": inc_region,
        "incorporation_country": inc_country,
        "fiscal_year_end": data.get("fiscalYearEnd"),
        "headquarters": hq,
        "country": country,
        "exchange": (data.get("exchanges") or [None])[0],
        "filer_type": filer_type,
        "filings": filings,
        "website": data.get("website") or None,
    }


def fetch_edgar(cik: str) -> SurfaceRecord:
    cik10 = _check_cik(cik).zfill(10)
    url = f"https://data.sec.gov/submissions/CIK{cik10}.json"
    try:
        r = httpx.get(url, headers=SEC_HEADERS, timeout=TIMEOUT, follow_redirects=True)
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        return _fetch_failure("edgar", url, exc)
    try:
        return SurfaceRecord("edgar", url, True, parse_edgar_submissions(data), expected_fields=("name", "headquarters", "country", "sic", "filer_type"))
    except Exception as exc:  # noqa: BLE001 - parser bugs are reported as tool errors, never as issuer gaps
        return _parse_failure("edgar", url, exc)


# ---------------------------------------------------------------- StockAnalysis


def parse_stockanalysis(overview_html: str, company_html: str, statistics_html: str = "") -> dict[str, Any]:
    text = page_text(overview_html)
    ctext = page_text(company_html)
    stext = page_text(statistics_html) if statistics_html else ""
    title = _title(company_html) or _title(overview_html) or ""
    name = _grab(r"^(.*?)\s*\([A-Z.]+\)", title)
    price_m = re.search(r"(?<![\d,.])(\d{1,3}(?:,\d{3})*\.\d{2,4}|\d+\.\d{2,4}) [-+]\d+\.\d+ \([-+]?\d+\.\d+%\)", text)
    earnings_m = re.search(r"(Est\. )?Earnings ([A-Z][a-z]{2} \d{1,2}, \d{4})", text)
    desc_m = re.search(r"Company Description\s+(?:[^\s>]*>\s*)?(.+?)(?: Country | Show more| Industry )", ctext)
    address = _grab(r"Address: (.+?) Phone ", ctext)
    hq_m = re.search(r"([A-Z][a-zA-Z.]+(?: [A-Z][a-zA-Z.]+)*), ([A-Z][A-Za-z ]+?) \d{5}(?:-\d{4})? ([A-Z][A-Za-z ]+)$", address or "")
    return {
        "name": name,
        "price": float(price_m.group(1).replace(",", "")) if price_m else None,
        "market_cap": _num(_grab(r"Market Cap ([\d.,]+[KMBTkmbt]?)", text)),
        "avg_volume": _num(_grab(r"Average Volume \(20 Days\) ([\d,]+)", stext)) or None,
        "day_volume": _num(_grab(r"Volume ([\d,]+) Open", text)),
        "shares_outstanding": _num(_grab(r"Shares Out ([\d.,]+[KMBkmb]?)", text)),
        "sector": _grab(r"Sector ([A-Z][A-Za-z &]+?) Employees ", ctext),
        "industry": _grab(r"Industry ([A-Z][A-Za-z &-]+?) Sector ", ctext),
        "employees": _num(_grab(r"Employees ([\d,]+) CEO ", ctext)),
        "executives": [e] if (e := _grab(r"CEO (.+?) Contact Details", ctext)) else [],
        "country": _grab(r"Country ([A-Z][A-Za-z ]+?) Founded \d{4}", ctext) or (hq_m.group(3) if hq_m else None),
        "founded": _num(_grab(r"Founded (\d{4})", ctext)),
        "headquarters": f"{hq_m.group(1)}, {hq_m.group(2)}" if hq_m else address,
        "website": _grab(r"Website (\S+?) Stock Details", ctext),
        "exchange": _grab(r"Stock Exchange (.+?) Fiscal Year", ctext),
        "fiscal_year": _grab(r"Fiscal Year (.+?) Reporting Currency", ctext),
        "reporting_currency": _grab(r"Reporting Currency ([A-Z]{3})", ctext),
        "description": desc_m.group(1).strip() if desc_m else None,
        "next_earnings_date": earnings_m.group(2) if earnings_m else None,
        "next_earnings_confirmed": (earnings_m.group(1) is None) if earnings_m else None,
    }


def fetch_stockanalysis(ticker: str) -> SurfaceRecord:
    t = _check_ticker(ticker).lower()
    overview = f"https://stockanalysis.com/stocks/{t}/"
    company = f"https://stockanalysis.com/stocks/{t}/company/"
    statistics = f"https://stockanalysis.com/stocks/{t}/statistics/"
    try:
        with httpx.Client(headers=BROWSER_HEADERS, timeout=TIMEOUT, follow_redirects=True) as client:
            o = client.get(overview)
            o.raise_for_status()
            c = client.get(company)
            c.raise_for_status()
            try:
                s = client.get(statistics)
                s.raise_for_status()
                stats_html = s.text
            except httpx.HTTPError as exc:
                log.info("stockanalysis statistics page unavailable, continuing without it: %s", exc)
                stats_html = ""
    except httpx.HTTPError as exc:
        return _fetch_failure("stockanalysis", overview, exc)
    try:
        return SurfaceRecord(
            "stockanalysis", overview, True, parse_stockanalysis(o.text, c.text, stats_html), expected_fields=VENDOR_FIELDS + ("next_earnings_date",)
        )
    except Exception as exc:  # noqa: BLE001
        return _parse_failure("stockanalysis", overview, exc)


# ---------------------------------------------------------------- Yahoo


def parse_yahoo_profile(html: str) -> dict[str, Any]:
    text = page_text(html)
    title = _title(html) or ""
    unavailable = "information not available" in text.lower()
    desc = _grab(r"Description (.+?) (?:Corporate Governance|Key Executives|Upcoming Events|Recent News)", text)
    addr_m = re.search(r"([A-Z][A-Za-z .]+?), ([A-Z]{2}) \d{5}(?:-\d{4})? (United States|Canada)", text)
    exec_m = re.findall(r"((?:Dr\.|Mr\.|Ms\.|Mrs\.)? ?[A-Z][a-z]+(?: [A-Z]\.)? [A-Z][A-Za-z'-]+) (?:President|CEO|Chief|Founder|Co-Founder)", text)
    return {
        "name": _grab(r"^(.*?)\s*\([A-Z.]+\)", title),
        "description": None if (desc and "not available" in desc.lower()) else desc,
        "sector": _grab(r"Sector: (.+?) Industry: ", text),
        "industry": _grab(r"Industry: (.+?) Full Time Employees", text),
        "employees": _num(_grab(r"Full Time Employees: ([\d,]+)", text)),
        "headquarters": f"{addr_m.group(1)}, {addr_m.group(2)}" if addr_m else None,
        "country": addr_m.group(3) if addr_m else None,
        "executives": sorted(set(e.strip() for e in exec_m))[:8],
        "website": _grab(r"(https?://(?:www\.)?[a-z0-9.-]+\.[a-z]{2,})", text),
        "profile_unavailable": unavailable,
    }


def fetch_yahoo(ticker: str) -> SurfaceRecord:
    url = f"https://finance.yahoo.com/quote/{_check_ticker(ticker)}/profile/"
    try:
        r = httpx.get(url, headers=BROWSER_HEADERS, timeout=TIMEOUT, follow_redirects=True)
        r.raise_for_status()
    except httpx.HTTPError as exc:
        return _fetch_failure("yahoo", url, exc)
    try:
        return SurfaceRecord("yahoo", url, True, parse_yahoo_profile(r.text), expected_fields=VENDOR_FIELDS)
    except Exception as exc:  # noqa: BLE001
        return _parse_failure("yahoo", url, exc)


# ---------------------------------------------------------------- Nasdaq (often blocks non-browser clients)


def parse_nasdaq(info: dict[str, Any], summary: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    idata = info.get("data") or {}
    primary = idata.get("primaryData") or {}
    sdata = (summary.get("data") or {}).get("summaryData") or {}
    pdata = profile.get("data") or {}

    def val(d: dict[str, Any], key: str) -> str | None:
        v = d.get(key)
        return v.get("value") if isinstance(v, dict) else v

    address = val(pdata, "Address") or ""
    # Nasdaq addresses look like "823 CONGRESS AVE SUITE 300, AUSTIN, Texas, 78701, United States".
    parts = [p.strip() for p in address.split(",") if p.strip()]
    city_state = ", ".join(x.title() if x.isupper() else x for x in parts[1:3]) if len(parts) >= 3 else None
    country = parts[-1] if len(parts) >= 4 and not parts[-1].replace("-", "").isdigit() else None
    return {
        "name": idata.get("companyName"),
        "price": _num(primary.get("lastSalePrice")),
        "avg_volume": _num(val(sdata, "AverageVolume")),
        "market_cap": _num(val(sdata, "MarketCap")),
        "sector": val(sdata, "Sector"),
        "industry": val(sdata, "Industry"),
        "description": val(pdata, "CompanyDescription"),
        "headquarters": city_state,
        "country": country,
        "website": val(pdata, "CompanyUrl"),
        "exchange": idata.get("exchange"),
    }


def fetch_nasdaq(ticker: str) -> SurfaceRecord:
    ticker = _check_ticker(ticker)
    base = "https://api.nasdaq.com/api"
    urls = {
        "info": f"{base}/quote/{ticker}/info?assetclass=stocks",
        "summary": f"{base}/quote/{ticker}/summary?assetclass=stocks",
        "profile": f"{base}/company/{ticker}/company-profile",
    }
    headers = {**BROWSER_HEADERS, "Accept": "application/json", "Origin": "https://www.nasdaq.com", "Referer": "https://www.nasdaq.com/"}
    out: dict[str, dict[str, Any]] = {}
    try:
        with httpx.Client(headers=headers, timeout=TIMEOUT, follow_redirects=True) as client:
            for key, url in urls.items():
                resp = client.get(url)
                resp.raise_for_status()
                out[key] = resp.json()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (401, 403, 429):
            return SurfaceRecord("nasdaq", urls["info"], False, error=f"blocked ({exc.response.status_code}); run from a browser session or skip", skipped=True)
        return _fetch_failure("nasdaq", urls["info"], exc)
    except (httpx.HTTPError, ValueError) as exc:
        return _fetch_failure("nasdaq", urls["info"], exc)
    try:
        return SurfaceRecord("nasdaq", urls["info"], True, parse_nasdaq(out["info"], out["summary"], out["profile"]), expected_fields=NASDAQ_FIELDS)
    except Exception as exc:  # noqa: BLE001
        return _parse_failure("nasdaq", urls["info"], exc)


# ---------------------------------------------------------------- Alpaca (optional, needs keys)


def parse_alpaca_asset(asset: dict[str, Any]) -> dict[str, Any]:
    flags = {k: bool(asset.get(k)) for k in ("tradable", "fractionable", "shortable", "easy_to_borrow", "marginable")}
    return {"name": asset.get("name"), "exchange": asset.get("exchange"), "broker_flags": flags, "status": asset.get("status")}


def fetch_alpaca(ticker: str) -> SurfaceRecord:
    key, secret = os.environ.get("ALPACA_API_KEY"), os.environ.get("ALPACA_SECRET_KEY")
    url = f"https://paper-api.alpaca.markets/v2/assets/{_check_ticker(ticker)}"
    if not key or not secret:
        return SurfaceRecord("alpaca", url, False, error="ALPACA_API_KEY / ALPACA_SECRET_KEY not set", skipped=True)
    try:
        r = httpx.get(url, headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}, timeout=TIMEOUT)
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        return _fetch_failure("alpaca", url, exc)
    try:
        return SurfaceRecord("alpaca", url, True, parse_alpaca_asset(data), expected_fields=("broker_flags",))
    except Exception as exc:  # noqa: BLE001
        return _parse_failure("alpaca", url, exc)


def fetch_all(ticker: str, cik: str) -> list[SurfaceRecord]:
    if "SEC_USER_AGENT" not in os.environ:
        log.warning("SEC_USER_AGENT is not set; EDGAR asks automated clients to identify themselves and may throttle anonymous ones")
    return [fetch_edgar(cik), fetch_nasdaq(ticker), fetch_stockanalysis(ticker), fetch_yahoo(ticker), fetch_alpaca(ticker)]
