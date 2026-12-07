"""Daily metrics log: one CSV row per day pairing server usage, assistant visibility and market data.

The point is to be able to look, weeks later, at whether anyone calls the server, whether
assistants name the company correctly, and what the tape did, side by side. Nothing here
claims causation; it only keeps the series aligned by date.
"""

from __future__ import annotations

import csv
import re
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from ticker_visibility.audit.sources import fetch_stockanalysis

DAILY_COLUMNS: tuple[str, ...] = (
    "date",
    "server_started_at",
    "mcp_requests_total",
    "mcp_tool_calls_total",
    "mcp_requests_today",
    "mcp_tool_calls_today",
    "mcp_unique_user_agents",
    "mcp_top_user_agents",
    "mcp_top_tools",
    "probe_prompts",
    "probe_company_hits",
    "probe_ticker_hits",
    "probe_stale_hits",
    "price",
    "day_volume",
    "avg_volume",
    "dollar_volume",
    "market_cap",
    "events",
    "notes",
)
TOP_N = 5
_SUMMARY_ROW = re.compile(
    r"^\|\s*\d+\s*\|.*\|\s*(True|False)\s*\|\s*(True|False)\s*\|\s*(True|False)\s*\|\s*(True|False)\s*\|[^|]*\|\s*$"
)
_EMPTY_PROBE = {"probe_prompts": "", "probe_company_hits": "", "probe_ticker_hits": "", "probe_stale_hits": ""}


def fetch_metrics(url: str) -> dict[str, Any] | None:
    """The server's /metrics.json, or None when it cannot be read."""
    try:
        r = httpx.get(url, timeout=30, headers={"Accept": "application/json"})
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError):
        return None


def fetch_yahoo_chart(ticker: str) -> dict[str, Any] | None:
    """Last price and day volume from Yahoo's chart endpoint, or None. Used when the primary source has no price."""
    try:
        r = httpx.get(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}",
            params={"range": "5d", "interval": "1d"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=30,
        )
        r.raise_for_status()
        meta = r.json()["chart"]["result"][0]["meta"]
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
        return None
    return {"price": meta.get("regularMarketPrice"), "day_volume": meta.get("regularMarketVolume"), "previous_close": meta.get("chartPreviousClose")}


def fetch_market(ticker: str) -> dict[str, Any] | None:
    """Price, day and average volume and market cap. StockAnalysis first; Yahoo fills a missing price
    and volume (StockAnalysis renders no price text at some hours). None only when both fail."""
    keys = ("price", "day_volume", "avg_volume", "market_cap")
    record = fetch_stockanalysis(ticker)
    market: dict[str, Any] = {k: record.fields.get(k) for k in keys} if record.ok else {k: None for k in keys}
    source = "stockanalysis" if record.ok else ""
    if market.get("price") is None:
        yahoo = fetch_yahoo_chart(ticker)
        if yahoo and yahoo.get("price") is not None:
            market["price"] = yahoo["price"]
            if yahoo.get("day_volume") is not None:
                market["day_volume"] = yahoo["day_volume"]
            source = (source + "+yahoo") if source else "yahoo"
    if all(market.get(k) is None for k in keys):
        return None
    return {**market, "source": source}


def parse_probe_summary(markdown: str | None) -> dict[str, Any]:
    """Counts from the probe report's Summary table: prompts run, and how many named the company,
    gave the ticker, or used the stale name. Blank fields when there is no report."""
    if not markdown:
        return dict(_EMPTY_PROBE)
    rows = [m for m in (_SUMMARY_ROW.match(line) for line in markdown.splitlines()) if m]
    return {
        "probe_prompts": len(rows),
        "probe_company_hits": sum(m.group(1) == "True" for m in rows),
        "probe_ticker_hits": sum(m.group(2) == "True" for m in rows),
        "probe_stale_hits": sum(m.group(3) == "True" for m in rows),
    }


def _top(table: dict[str, int] | None) -> str:
    items = sorted((table or {}).items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_N]
    return "; ".join(f"{k}:{v}" for k, v in items)


def _delta(current: int, previous: dict[str, str] | None, key: str, same_run: bool) -> int:
    if previous and same_run and str(previous.get(key, "")).strip():
        return max(0, current - int(float(previous[key])))
    return current


def build_row(
    today: date,
    metrics: dict[str, Any] | None,
    market: dict[str, Any] | None,
    probe: dict[str, Any],
    previous: dict[str, str] | None,
) -> dict[str, Any]:
    """One CSV row. Today's call counts are deltas against the previous row when the server has not
    restarted in between; after a restart the cumulative counters start from zero again."""
    notes: list[str] = []
    row: dict[str, Any] = {c: "" for c in DAILY_COLUMNS}
    row["date"] = today.isoformat()
    if metrics:
        started = metrics.get("started_at", "")
        same_run = bool(previous) and previous.get("server_started_at") == started
        if previous and not same_run:
            notes.append("server restarted since previous row")
        requests = int(metrics.get("requests", 0))
        tool_calls = int(metrics.get("by_method", {}).get("tools/call", 0))
        row.update(
            server_started_at=started,
            mcp_requests_total=requests,
            mcp_tool_calls_total=tool_calls,
            mcp_requests_today=_delta(requests, previous, "mcp_requests_total", same_run),
            mcp_tool_calls_today=_delta(tool_calls, previous, "mcp_tool_calls_total", same_run),
            mcp_unique_user_agents=len(metrics.get("by_user_agent", {})),
            mcp_top_user_agents=_top(metrics.get("by_user_agent")),
            mcp_top_tools=_top(metrics.get("by_tool")),
        )
    else:
        notes.append("metrics unavailable")
    if market and any(market.get(k) is not None for k in ("price", "day_volume", "avg_volume", "market_cap")):
        price = market.get("price")
        volume = market.get("day_volume")
        row.update(
            price=float(price) if price is not None else "",
            day_volume=int(volume) if volume is not None else "",
            avg_volume=int(market["avg_volume"]) if market.get("avg_volume") is not None else "",
            dollar_volume=round(float(price) * float(volume)) if price is not None and volume is not None else "",
            market_cap=int(market["market_cap"]) if market.get("market_cap") is not None else "",
        )
        if price is None:
            notes.append("price unavailable")
    else:
        notes.append("market unavailable")
    row.update(probe)
    row["notes"] = "; ".join(notes)
    return row


def read_last_row(path: Path) -> dict[str, str] | None:
    if not path.exists():
        return None
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return rows[-1] if rows else None


def append_row(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(DAILY_COLUMNS), extrasaction="ignore")
        if new_file:
            writer.writeheader()
        writer.writerow(row)
