"""Off-exchange tape log from FINRA's public datasets.

Two series, both authoritative and free, both readable without credentials:

- Daily: FINRA's Reg SHO daily files (``regShoDaily``) give the shares reported to the trade
  reporting facilities for the symbol, which is the off-exchange volume (wholesalers, ATSs and
  other OTC prints), split by facility and with the short-sale portion. Available the next day.
- Weekly: FINRA's OTC transparency data (``weeklySummary``) splits that off-exchange volume into
  ATS venues (dark pools, named) and non-ATS OTC (wholesalers, named or grouped as de minimis).
  Published with a lag of several weeks for Tier 2 names.

Consolidated volume for the share calculations comes from Yahoo's daily bars.
"""

from __future__ import annotations

import csv
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx

FINRA_API = "https://api.finra.org/data/group/otcMarket/name"
HEADERS = {"User-Agent": "ticker-visibility/0.1 (https://www.mindwalkai.com)", "Accept": "application/json", "Content-Type": "application/json"}
TIERS = ("T2", "T1")
TOP_N = 5
DEFAULT_LOOKBACK_DAYS = 10
WEEKLY_MAX_WEEKS_BACK = 12

DAILY_TAPE_COLUMNS: tuple[str, ...] = (
    "date",
    "close",
    "consolidated_volume",
    "offexchange_volume",
    "offexchange_share",
    "short_volume",
    "short_share_of_offexchange",
    "short_exempt_volume",
    "facilities",
    "notes",
)
WEEKLY_COLUMNS: tuple[str, ...] = (
    "week_start",
    "tier",
    "consolidated_volume",
    "ats_shares",
    "ats_trades",
    "otc_nonats_shares",
    "otc_nonats_trades",
    "offexchange_share",
    "ats_share_of_offexchange",
    "top_ats_venues",
    "top_otc_firms",
    "notes",
)


def _finra(dataset: str, filters: list[tuple[str, str]], limit: int = 500) -> list[dict[str, Any]]:
    body = {"compareFilters": [{"compareType": "EQUAL", "fieldName": k, "fieldValue": v} for k, v in filters], "limit": limit}
    r = httpx.post(f"{FINRA_API}/{dataset}", json=body, headers=HEADERS, timeout=30)
    if r.status_code == 204:
        return []
    r.raise_for_status()
    return r.json() or []


def fetch_regsho(ticker: str, day: date) -> list[dict[str, Any]]:
    """Reg SHO daily rows for one symbol and one trade date (one row per reporting facility)."""
    return _finra("regShoDaily", [("securitiesInformationProcessorSymbolIdentifier", ticker), ("tradeReportDate", day.isoformat())])


def fetch_weekly(ticker: str, week_start: date) -> list[dict[str, Any]]:
    """OTC transparency weekly rows for one symbol and week; tries Tier 2 then Tier 1."""
    for tier in TIERS:
        rows = _finra("weeklySummary", [("issueSymbolIdentifier", ticker), ("weekStartDate", week_start.isoformat()), ("tierIdentifier", tier)])
        if rows:
            return rows
    return []


def fetch_daily_bars(ticker: str, start: date, end: date) -> dict[date, dict[str, Any]]:
    """Daily close and consolidated volume from Yahoo's chart endpoint, keyed by trade date."""
    from datetime import UTC, datetime

    p1 = int(datetime(start.year, start.month, start.day, tzinfo=UTC).timestamp())
    p2 = int(datetime(end.year, end.month, end.day, tzinfo=UTC).timestamp()) + 86400
    try:
        r = httpx.get(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}",
            params={"period1": p1, "period2": p2, "interval": "1d"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=30,
        )
        r.raise_for_status()
        result = r.json()["chart"]["result"][0]
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
        return {}
    quote = result["indicators"]["quote"][0]
    bars: dict[date, dict[str, Any]] = {}
    for ts, close, volume in zip(result.get("timestamp", []), quote.get("close", []), quote.get("volume", [])):
        day = datetime.fromtimestamp(ts, tz=UTC).date()
        if volume is not None:
            bars[day] = {"close": close, "volume": int(volume)}
    return bars


def summarize_regsho(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = round(sum(float(r.get("totalParQuantity") or 0) for r in rows))
    short = round(sum(float(r.get("shortParQuantity") or 0) for r in rows))
    exempt = round(sum(float(r.get("shortExemptParQuantity") or 0) for r in rows))
    facilities = "; ".join(f"{r.get('reportingFacilityCode')}:{round(float(r.get('totalParQuantity') or 0))}" for r in rows)
    return {"offexchange_volume": total, "short_volume": short, "short_exempt_volume": exempt, "facilities": facilities}


def _ranked(rows: list[dict[str, Any]], code: str) -> str:
    firms = [r for r in rows if r.get("summaryTypeCode") == code]
    firms.sort(key=lambda r: -float(r.get("totalWeeklyShareQuantity") or 0))
    labels = []
    for r in firms[:TOP_N]:
        name = r.get("MPID") or r.get("marketParticipantName") or "?"
        labels.append(f"{name}:{round(float(r.get('totalWeeklyShareQuantity') or 0))}")
    return "; ".join(labels)


def summarize_weekly(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def total(code: str, field: str) -> int:
        return round(sum(float(r.get(field) or 0) for r in rows if r.get("summaryTypeCode") == code))

    return {
        "ats_shares": total("ATS_W_SMBL", "totalWeeklyShareQuantity"),
        "ats_trades": total("ATS_W_SMBL", "totalWeeklyTradeCount"),
        "otc_nonats_shares": total("OTC_W_SMBL", "totalWeeklyShareQuantity"),
        "otc_nonats_trades": total("OTC_W_SMBL", "totalWeeklyTradeCount"),
        "top_ats_venues": _ranked(rows, "ATS_W_SMBL_FIRM"),
        "top_otc_firms": _ranked(rows, "OTC_W_SMBL_FIRM"),
        "tier": next((r.get("tierIdentifier") for r in rows if r.get("tierIdentifier")), ""),
    }


def _share(part: float, whole: float | None) -> float | str:
    return round(part / whole, 3) if whole else ""


def build_daily_row(day: date, regsho: dict[str, Any], bar: dict[str, Any] | None) -> dict[str, Any]:
    notes: list[str] = []
    volume = bar.get("volume") if bar else None
    if volume is None:
        notes.append("consolidated volume unavailable")
    off = regsho["offexchange_volume"]
    return {
        "date": day.isoformat(),
        "close": round(float(bar["close"]), 4) if bar and bar.get("close") is not None else "",
        "consolidated_volume": int(volume) if volume is not None else "",
        "offexchange_volume": off,
        "offexchange_share": _share(off, volume),
        "short_volume": regsho["short_volume"],
        "short_share_of_offexchange": _share(regsho["short_volume"], off),
        "short_exempt_volume": regsho["short_exempt_volume"],
        "facilities": regsho["facilities"],
        "notes": "; ".join(notes),
    }


def build_weekly_row(week_start: date, weekly: dict[str, Any], consolidated_volume: int | None) -> dict[str, Any]:
    off = weekly["ats_shares"] + weekly["otc_nonats_shares"]
    notes: list[str] = []
    if consolidated_volume is None:
        notes.append("consolidated volume unavailable")
    return {
        "week_start": week_start.isoformat(),
        "tier": weekly.get("tier", ""),
        "consolidated_volume": int(consolidated_volume) if consolidated_volume is not None else "",
        "ats_shares": weekly["ats_shares"],
        "ats_trades": weekly["ats_trades"],
        "otc_nonats_shares": weekly["otc_nonats_shares"],
        "otc_nonats_trades": weekly["otc_nonats_trades"],
        "offexchange_share": _share(off, consolidated_volume),
        "ats_share_of_offexchange": _share(weekly["ats_shares"], off),
        "top_ats_venues": weekly["top_ats_venues"],
        "top_otc_firms": weekly["top_otc_firms"],
        "notes": "; ".join(notes),
    }


def missing_trading_days(last_logged: date | None, through: date, lookback_days: int = DEFAULT_LOOKBACK_DAYS) -> list[date]:
    """Weekdays after the last logged day (or within the lookback) up to and including ``through``."""
    start = (last_logged + timedelta(days=1)) if last_logged else (through - timedelta(days=lookback_days - 1))
    days = []
    d = start
    while d <= through:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


def missing_weeks(last_logged: date | None, today: date, max_weeks_back: int = WEEKLY_MAX_WEEKS_BACK) -> list[date]:
    """Mondays after the last logged week, up to the most recent completed week."""
    this_monday = today - timedelta(days=today.weekday())
    last_complete = this_monday - timedelta(days=7)
    start = (last_logged + timedelta(days=7)) if last_logged else (last_complete - timedelta(days=7 * (max_weeks_back - 1)))
    weeks = []
    w = start
    while w <= last_complete:
        weeks.append(w)
        w += timedelta(days=7)
    return weeks


def _read_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _append(path: Path, columns: tuple[str, ...], rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(columns), extrasaction="ignore")
        if new_file:
            writer.writeheader()
        writer.writerows(rows)


def update_daily(ticker: str, path: Path, today: date, lookback_days: int = DEFAULT_LOOKBACK_DAYS) -> list[dict[str, Any]]:
    """Append the daily off-exchange rows for trading days not yet logged (through yesterday)."""
    existing = _read_rows(path)
    last = date.fromisoformat(existing[-1]["date"]) if existing else None
    days = missing_trading_days(last, today - timedelta(days=1), lookback_days)
    if not days:
        return []
    bars = fetch_daily_bars(ticker, days[0], days[-1])
    rows = []
    for day in days:
        regsho = fetch_regsho(ticker, day)
        if not regsho:
            continue  # not published yet, or a holiday; picked up on a later run
        rows.append(build_daily_row(day, summarize_regsho(regsho), bars.get(day)))
    _append(path, DAILY_TAPE_COLUMNS, rows)
    return rows


def update_weekly(ticker: str, path: Path, today: date) -> list[dict[str, Any]]:
    """Append the weekly ATS / non-ATS rows for weeks FINRA has published since the last logged one."""
    existing = _read_rows(path)
    last = date.fromisoformat(existing[-1]["week_start"]) if existing else None
    weeks = missing_weeks(last, today)
    rows = []
    for week in weeks:
        weekly_rows = fetch_weekly(ticker, week)
        if not weekly_rows:
            continue  # FINRA publishes Tier 2 weeks with a lag; later runs fill the gap
        bars = fetch_daily_bars(ticker, week, week + timedelta(days=6))
        consolidated = sum(b["volume"] for b in bars.values()) if bars else None
        rows.append(build_weekly_row(week, summarize_weekly(weekly_rows), consolidated))
    _append(path, WEEKLY_COLUMNS, rows)
    return rows
