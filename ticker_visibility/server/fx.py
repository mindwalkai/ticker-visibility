"""Exchange rates for presenting Canadian-dollar filings in US dollars.

The issuer reports in CAD and its shares trade in USD. Data vendors that mix the two produce wrong
ratios, so every converted figure here carries the rate, the rate date and the central bank it came
from. Rates are the Bank of Canada's daily average (Valet API, series FXUSDCAD, Canadian dollars
per US dollar), published once per business day with no key required.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import httpx

log = logging.getLogger(__name__)

VALET_URL = "https://www.bankofcanada.ca/valet/observations/FXUSDCAD/json"
VALET_TERMS = "https://www.bankofcanada.ca/terms/"
SOURCE_NAME = "Bank of Canada daily average exchange rate (Valet API, series FXUSDCAD)"
LOOKBACK_DAYS = 10
FX_TTL_SECONDS = 6 * 3600
TIMEOUT = 20


@dataclass(frozen=True)
class Rate:
    """Canadian dollars per one US dollar, with the day it was published for."""

    cad_per_usd: float
    as_of: str  # ISO date of the observation (or the last day of an averaged range)
    kind: str  # "daily" or "average"
    period: str | None = None  # "start..end" for averages

    def to_dict(self) -> dict[str, Any]:
        return {"cad_per_usd": self.cad_per_usd, "as_of": self.as_of, "kind": self.kind, "period": self.period, "source": SOURCE_NAME, "source_url": VALET_URL}


def _observations(params: dict[str, str]) -> list[tuple[str, float]]:
    r = httpx.get(VALET_URL, params=params, timeout=TIMEOUT)
    r.raise_for_status()
    rows = []
    for obs in r.json().get("observations", []):
        value = obs.get("FXUSDCAD", {}).get("v")
        if value not in (None, ""):
            rows.append((obs["d"], float(value)))
    return sorted(rows)


def latest_rate() -> Rate:
    """The most recent published daily rate."""
    rows = _observations({"recent": "1"})
    if not rows:
        raise ValueError("Bank of Canada returned no FXUSDCAD observation")
    day, value = rows[-1]
    return Rate(value, day, "daily")


def rate_on(day: date) -> Rate:
    """The daily rate for ``day``, or the last business day before it (weekends, holidays)."""
    start = day - timedelta(days=LOOKBACK_DAYS)
    rows = _observations({"start_date": start.isoformat(), "end_date": day.isoformat()})
    if not rows:
        raise ValueError(f"no FXUSDCAD observation in the {LOOKBACK_DAYS} days up to {day}")
    obs_day, value = rows[-1]
    return Rate(value, obs_day, "daily")


def average_rate(start: date, end: date) -> Rate:
    """The simple mean of the daily rates from ``start`` to ``end`` inclusive, for period totals such as revenue."""
    rows = _observations({"start_date": start.isoformat(), "end_date": end.isoformat()})
    if not rows:
        raise ValueError(f"no FXUSDCAD observations between {start} and {end}")
    mean = round(sum(v for _, v in rows) / len(rows), 4)
    return Rate(mean, rows[-1][0], "average", f"{start.isoformat()}..{end.isoformat()}")


def cad_to_usd(amount_cad: float | int | None, rate: Rate) -> float | None:
    """Convert a CAD amount at ``rate``; rounded to whole dollars, which is all a converted filing figure deserves."""
    if amount_cad is None:
        return None
    return round(amount_cad / rate.cad_per_usd)


BALANCE_FIELDS = ("cash_and_cash_equivalents", "total_assets", "equity")
DURATION_FIELDS = ("revenue", "profit_loss")
CONVERSION_NOTE = (
    "Converted by this server for convenience, not restated by the company. Balance sheet items use the Bank of Canada "
    "daily average rate on the period end date; revenue and profit or loss use the simple average of the daily rates over "
    "the period. Rounded to whole US dollars."
)


def convert_period(period: dict[str, Any], rates: RateCache) -> dict[str, Any]:
    """One reported period (annual or interim) restated in USD, with the rates used."""
    end = date.fromisoformat(period["period_end"])
    end_rate = rates.on(end)
    start = period.get("period_start")
    avg_rate = rates.average(date.fromisoformat(start), end) if start else end_rate
    carried = ("period_end", "period_start", "form", "filed", "fiscal_period", "fiscal_year", "data_source", "instance_url", "note")
    out: dict[str, Any] = {k: period[k] for k in carried if k in period}
    out.update({f: cad_to_usd(period[f], avg_rate) for f in DURATION_FIELDS if f in period})
    out.update({f: cad_to_usd(period[f], end_rate) for f in BALANCE_FIELDS if f in period})
    out["rates"] = {"period_end": end_rate.to_dict(), "period_average": avg_rate.to_dict()}
    if period.get("comparative"):
        out["comparative"] = convert_period(period["comparative"], rates)
    return out


def add_usd(summary: dict[str, Any], rates: RateCache, trading_currency: str = "USD") -> dict[str, Any]:
    """Return ``summary`` plus a ``usd`` block when the filings are in CAD. Never mutates the input."""
    if summary.get("currency") != "CAD":
        return dict(summary)
    usd: dict[str, Any] = {"currency": trading_currency, "note": CONVERSION_NOTE, "source": SOURCE_NAME, "source_url": VALET_URL, "terms": VALET_TERMS}
    for key in ("latest_annual", "latest_interim"):
        usd[key] = convert_period(summary[key], rates) if summary.get(key) else None
    usd["latest_rate"] = rates.latest().to_dict()
    note = (
        f"The company reports in CAD and its shares trade in {trading_currency}. Ratios that divide a {trading_currency} market value by a CAD "
        f"revenue or book figure are wrong by the exchange rate; use the usd block for {trading_currency} comparisons."
    )
    return {**summary, "usd": usd, "currency_note": note}


class RateCache:
    """Rates change once a day; keep each lookup for FX_TTL_SECONDS so EDGAR-driven tool calls do not hammer the bank."""

    def __init__(self, ttl: float = FX_TTL_SECONDS) -> None:
        self._ttl = ttl
        self._lock = threading.Lock()
        self._items: dict[str, tuple[float, Rate]] = {}

    def get(self, key: str, loader) -> Rate:
        with self._lock:
            hit = self._items.get(key)
            if hit and time.monotonic() - hit[0] < self._ttl:
                return hit[1]
        rate = loader()
        with self._lock:
            self._items[key] = (time.monotonic(), rate)
        return rate

    def latest(self) -> Rate:
        return self.get("latest", latest_rate)

    def on(self, day: date) -> Rate:
        return self.get(f"on:{day.isoformat()}", lambda: rate_on(day))

    def average(self, start: date, end: date) -> Rate:
        return self.get(f"avg:{start.isoformat()}:{end.isoformat()}", lambda: average_rate(start, end))
