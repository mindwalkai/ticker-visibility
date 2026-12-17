"""Weekly digest: server traffic, assistants, distribution counters and the tape, this week against last."""

from __future__ import annotations

import csv
import math
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx

from ticker_visibility.ga4 import KEY_FILE_ENV, PROPERTY_ENV, GA4Error, fetch_site_traffic
from ticker_visibility.metrics import fetch_metrics

USER_AGENT = "ticker-visibility/0.1 (https://www.mindwalkai.com)"
HTTP_TIMEOUT = 20
TOP_N = 5
PACKAGES = ["mindwalk-investor-facts", "openbb-mindwalk"]
HF_DATASET = "mindwalkai/hyft-sec-filings"
GITHUB_REPO = "mindwalkai/ticker-visibility"
NO_DATA = "no data"
_LIST_SPLIT = re.compile(r";\s*(?![^()]*\))")  # a semicolon inside parentheses belongs to a user agent string


def read_csv_rows(path: Path) -> list[dict]:
    """Rows of a CSV as dicts, or [] when the file is missing."""
    path = Path(path)
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def week_window(week_ending: date) -> tuple[date, date]:
    """The seven days ending on week_ending, inclusive."""
    return week_ending - timedelta(days=6), week_ending


def prior_window(week_ending: date) -> tuple[date, date]:
    """The seven days before the week window."""
    return week_window(week_ending - timedelta(days=7))


def _num(value: Any) -> float | None:
    try:
        text = str(value).strip()
        if not text:
            return None
        number = float(text)
        return number if math.isfinite(number) else None
    except TypeError, ValueError:
        return None


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def _in_window(rows: list[dict], start: date, end: date) -> list[tuple[date, dict]]:
    found = []
    for row in rows:
        day = _day(row.get("date"))
        if day is not None and start <= day <= end:
            found.append((day, row))
    return sorted(found, key=lambda pair: pair[0])


def _values(pairs: list[tuple[date, dict]], column: str) -> list[float]:
    return [v for _, row in pairs if (v := _num(row.get(column))) is not None]


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _parse_counts(text: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in _LIST_SPLIT.split(str(text or "")):
        name, sep, count = item.strip().rpartition(":")
        n = _num(count)
        if sep and name.strip() and n is not None:
            counts[name.strip()] = counts.get(name.strip(), 0) + int(n)
    return counts


def _weekly_counts(rows: list[dict], pairs: list[tuple[date, dict]], start: date, column: str) -> list[tuple[str, int]]:
    """The per-row lists are cumulative since server_started_at, so take the last row in the window and subtract the last row before it."""
    if not pairs:
        return []
    last = pairs[-1][1]
    before = [(day, row) for day, row in ((_day(r.get("date")), r) for r in rows) if day is not None and day < start]
    counts = _parse_counts(last.get(column))
    baseline = max(before, key=lambda pair: pair[0])[1] if before else None
    started = str(last.get("server_started_at") or "").strip()
    if baseline is not None and started and started == str(baseline.get("server_started_at") or "").strip():
        earlier = _parse_counts(baseline.get(column))
        counts = {name: max(n - earlier.get(name, 0), 0) for name, n in counts.items()}
    ranked = sorted(((name, n) for name, n in counts.items() if n > 0), key=lambda kv: (-kv[1], kv[0]))
    return ranked[:TOP_N]


def _restarted(rows: list[dict], pairs: list[tuple[date, dict]], start: date) -> bool:
    starts = {str(row.get("server_started_at") or "").strip() for _, row in pairs} - {""}
    before = [(day, r) for day, r in ((_day(r.get("date")), r) for r in rows) if day is not None and day < start]
    if before:
        starts |= {str(max(before, key=lambda pair: pair[0])[1].get("server_started_at") or "").strip()} - {""}
    return len(starts) > 1


def _dated_notes(pairs: list[tuple[date, dict]]) -> list[str]:
    seen: set[str] = set()
    notes = []
    for day, row in pairs:
        for key in ("events", "notes"):
            text = str(row.get(key) or "").strip()
            if text and text not in seen:
                seen.add(text)
                notes.append(f"{day.isoformat()}: {text}")
    return notes


def summarize_daily(rows: list[dict], start: date, end: date) -> dict:
    pairs = _in_window(rows, start, end)
    volumes = [(row["date"][:10], v) for _, row in pairs if (v := _num(row.get("day_volume"))) is not None]
    prices = _values(pairs, "price")
    probe_rows = [row for _, row in pairs if _num(row.get("probe_prompts")) is not None]
    latest = probe_rows[-1] if probe_rows else None
    first_price, last_price = (prices[0], prices[-1]) if prices else (None, None)
    change = (last_price - first_price) / first_price * 100 if first_price else None
    uas = _values(pairs, "mcp_unique_user_agents")
    return {
        "sessions": len(pairs),
        "mcp_requests": int(sum(_values(pairs, "mcp_requests_today"))),
        "mcp_tool_calls": int(sum(_values(pairs, "mcp_tool_calls_today"))),
        "unique_user_agents": int(max(uas)) if uas else 0,
        "top_user_agents": _weekly_counts(rows, pairs, start, "mcp_top_user_agents"),
        "top_tools": _weekly_counts(rows, pairs, start, "mcp_top_tools"),
        "avg_volume": _mean([v for _, v in volumes]),
        "avg_dollar_volume": _mean(_values(pairs, "dollar_volume")),
        "first_price": first_price,
        "last_price": last_price,
        "price_change_pct": change,
        "max_volume_day": max(volumes, key=lambda dv: dv[1]) if volumes else None,
        "probe_prompts": _int_or_none(latest, "probe_prompts"),
        "probe_company_hits": _int_or_none(latest, "probe_company_hits"),
        "probe_ticker_hits": _int_or_none(latest, "probe_ticker_hits"),
        "probe_stale_hits": _int_or_none(latest, "probe_stale_hits"),
        "notes": _dated_notes(pairs),
        "restarted": _restarted(rows, pairs, start),
    }


def _int_or_none(row: dict | None, column: str) -> int | None:
    value = _num(row.get(column)) if row else None
    return None if value is None else int(value)


def _weighted(pairs: list[tuple[date, dict]], numerator: str, denominator: str) -> float | None:
    """Sum of numerator over sum of denominator, using only days that have both."""
    both = [(n, d) for _, row in pairs if (n := _num(row.get(numerator))) is not None and (d := _num(row.get(denominator))) is not None]
    total = sum(d for _, d in both)
    return sum(n for n, _ in both) / total if total else None


def summarize_tape(rows: list[dict], start: date, end: date) -> dict:
    pairs = _in_window(rows, start, end)
    shorts = [(row["date"][:10], v) for _, row in pairs if (v := _num(row.get("short_share_of_offexchange"))) is not None]
    return {
        "days": len(pairs),
        "avg_offexchange_share": _weighted(pairs, "offexchange_volume", "consolidated_volume"),
        "avg_short_share": _weighted(pairs, "short_volume", "offexchange_volume"),
        "max_short_share_day": max(shorts, key=lambda dv: dv[1]) if shorts else None,
        "total_consolidated_volume": int(sum(_values(pairs, "consolidated_volume"))),
    }


def summarize_weekly_offexchange(rows: list[dict]) -> dict | None:
    dated = [row for row in rows if _day(row.get("week_start")) is not None]
    if not dated:
        return None
    latest = max(dated, key=lambda row: _day(row["week_start"]))
    shares, trades = _num(latest.get("otc_nonats_shares")), _num(latest.get("otc_nonats_trades"))
    return {
        "week_start": latest["week_start"],
        "ats_share_of_offexchange": _num(latest.get("ats_share_of_offexchange")),
        "avg_otc_trade_size": shares / trades if shares is not None and trades else None,
    }


def _is_true(value: Any) -> bool:
    return str(value).strip().lower() == "true"


def summarize_probe(rows: list[dict], start: date, end: date) -> dict:
    pairs = _in_window(rows, start, end)
    if not pairs:
        return {}
    keys = ("prompts", "company_hits", "ticker_hits", "stale_hits", "host_citations")
    per: dict[str, dict[str, int]] = {}
    for _, row in pairs:
        entry = per.setdefault(str(row.get("assistant") or "unknown").strip() or "unknown", dict.fromkeys(keys, 0))
        entry["prompts"] += 1
        entry["company_hits"] += _is_true(row.get("mentions_company"))
        entry["ticker_hits"] += _is_true(row.get("mentions_ticker"))
        entry["stale_hits"] += _is_true(row.get("stale_name_used"))
        entry["host_citations"] += _is_true(row.get("cites_host"))
    totals = {k: sum(e[k] for e in per.values()) for k in keys}
    return {"assistants": dict(sorted(per.items())), "totals": totals}


def _get_json(client: httpx.Client, url: str) -> Any:
    try:
        r = client.get(url)
        r.raise_for_status()
        return r.json()
    except httpx.HTTPError, ValueError:
        return None


def _dig(data: Any, *path: str) -> Any:
    for key in path:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def fetch_distribution(packages: list[str], hf_dataset: str, github_repo: str, transport: httpx.BaseTransport | None = None) -> dict:
    """Download and star counters; every failure becomes None for that item."""
    with httpx.Client(timeout=HTTP_TIMEOUT, headers={"User-Agent": USER_AGENT}, transport=transport) as client:
        pypi = {p: _dig(_get_json(client, f"https://pypistats.org/api/packages/{p}/recent"), "data", "last_week") for p in packages}
        hf = _dig(_get_json(client, f"https://huggingface.co/api/datasets/{hf_dataset}"), "downloads")
        gh = _get_json(client, f"https://api.github.com/repos/{github_repo}")
    return {
        "pypi": pypi,
        "huggingface_downloads": hf,
        "github": {"stars": _dig(gh, "stargazers_count"), "forks": _dig(gh, "forks_count")},
    }


def fetch_live_metrics(url: str) -> dict | None:
    return fetch_metrics(url)


def _n(value: Any) -> str:
    return NO_DATA if value is None else f"{round(value):,}"


def _money(value: float | None) -> str:
    return NO_DATA if value is None else f"${value:,.0f}"


def _pct(value: float | None, digits: int = 0, signed: bool = False) -> str:
    if value is None:
        return NO_DATA
    return f"{value:+,.{digits}f}%" if signed else f"{value:,.{digits}f}%"


def _change(this: float | int | None, last: float | int | None) -> float | None:
    return (this - last) / last * 100 if this is not None and last else None


def _compare(this: int | float | None, last: int | float | None) -> str:
    change = _change(this, last)
    return f"{_n(this)} (last week {_n(last)}, {_pct(change, signed=True)})" if change is not None else f"{_n(this)} (last week {_n(last)})"


def _ranked(items: list[tuple[str, int]]) -> list[str]:
    return [f"- {name}: {count:,}" for name, count in items] or [f"- {NO_DATA}"]


def _traffic_section(this: dict, last: dict) -> list[str]:
    restart_note = " (server restarted during the week; counts since the restart)" if this["restarted"] else ""
    lines = ["## Server traffic", ""]
    if not this["sessions"]:
        return [*lines, NO_DATA, ""]
    lines += [
        f"- Requests: {_compare(this['mcp_requests'], last['mcp_requests'])}",
        f"- Tool calls: {_compare(this['mcp_tool_calls'], last['mcp_tool_calls'])}",
        f"- Distinct agents seen since the current server start (peak day of the week): {_compare(this['unique_user_agents'], last['unique_user_agents'])}",
        "",
        f"Top user agents, the top names over the week{restart_note}:",
        "",
        *_ranked(this["top_user_agents"]),
        "",
        f"Top tools, the top names over the week{restart_note}:",
        "",
        *_ranked(this["top_tools"]),
        "",
    ]
    return lines


def _assistants_section(probe: dict) -> list[str]:
    lines = ["## Assistants", ""]
    if not probe:
        return [*lines, "No probe run this week", ""]
    lines += ["| Assistant | Prompts | Company named | Ticker given | Stale name | Host cited |", "| - | - | - | - | - | - |"]
    rows = [(name, e) for name, e in probe["assistants"].items()] + [("all assistants", probe["totals"])]
    for name, e in rows:
        lines.append(f"| {name} | {e['prompts']:,} | {e['company_hits']:,} | {e['ticker_hits']:,} | {e['stale_hits']:,} | {e['host_citations']:,} |")
    return [*lines, ""]


def _distribution_section(distribution: dict | None) -> list[str]:
    lines = ["## Distribution", ""]
    if distribution is None:
        return [*lines, "not fetched", ""]
    pypi = ", ".join(f"{name}: {'unavailable' if v is None else f'{v:,}'}" for name, v in distribution["pypi"].items())
    hf = distribution["huggingface_downloads"]
    gh = distribution["github"]
    stars = "unavailable" if gh["stars"] is None else f"{gh['stars']:,}"
    forks = "unavailable" if gh["forks"] is None else f"{gh['forks']:,}"
    return [
        *lines,
        f"- PyPI downloads, last 7 days: {pypi or NO_DATA}",
        f"- Hugging Face dataset downloads: {'unavailable' if hf is None else f'{hf:,}'}",
        f"- GitHub: stars {stars}, forks {forks}",
        "",
    ]


def _site_section(site: dict | None, offline: bool) -> list[str]:
    """ir.mindwalkai.com from GA4: None means not configured, an "error" key means the read failed."""
    lines = ["## Investor site", ""]
    if offline:
        return [*lines, "not fetched", ""]
    if site is None:
        return [*lines, f"not configured (set {KEY_FILE_ENV} and {PROPERTY_ENV})", ""]
    if "error" in site:
        return [*lines, f"unavailable: {site['error']}", ""]
    this, last = site["this_week"], site["last_week"]
    return [
        *lines,
        f"- Sessions: {_compare(this['sessions'], last['sessions'])}",
        f"- Users: {_compare(this['users'], last['users'])}",
        f"- Page views: {_compare(this['views'], last['views'])}",
        f"- Sessions referred by AI assistants: {_compare(this['ai_sessions'], last['ai_sessions'])}",
        *[f"  - {name}: {count:,}" for name, count in this["ai_sources"]],
        f"- Sessions in Google's own AI Assistant channel: {_compare(this['ai_channel_sessions'], last['ai_channel_sessions'])}",
        "",
    ]


def _market_section(this: dict, tape: dict, offexchange: dict | None) -> list[str]:
    lines = ["## Market and tape", ""]
    heavy = this["max_volume_day"]
    short_day = tape["max_short_share_day"]
    lines += [
        f"- Average daily volume: {_n(this['avg_volume'])}",
        f"- Average dollar volume: {_money(this['avg_dollar_volume'])}",
        f"- Price change: {_pct(this['price_change_pct'], 1, signed=True)}"
        + (f" (from {this['first_price']:.4f} to {this['last_price']:.4f})" if this["first_price"] is not None else ""),
        f"- Off-exchange share, volume-weighted: {_pct(None if tape['avg_offexchange_share'] is None else tape['avg_offexchange_share'] * 100, 1)}",
        f"- Short share of off-exchange, volume-weighted: {_pct(None if tape['avg_short_share'] is None else tape['avg_short_share'] * 100, 1)}",
        f"- Heaviest day: {f'{heavy[0]}, {heavy[1]:,.0f} shares' if heavy else NO_DATA}",
        f"- Highest short share day: {f'{short_day[0]}, {short_day[1] * 100:.1f}%' if short_day else NO_DATA}",
    ]
    if offexchange:
        ats = offexchange["ats_share_of_offexchange"]
        size = offexchange["avg_otc_trade_size"]
        ats_pct = _pct(None if ats is None else ats * 100, 1)
        lines.append(f"- Latest ATS week ({offexchange['week_start']}): ATS share of off-exchange {ats_pct}, average OTC trade size {_n(size)} shares")
    else:
        lines.append(f"- Latest ATS week: {NO_DATA}")
    return [*lines, ""]


def _clean(text: str) -> str:
    """No em dashes and no double hyphens anywhere in the output, whatever the logs hold."""
    text = text.replace("\u2014", ",").replace("\u2013", "-")
    while "--" in text:
        text = text.replace("--", "-")
    return text


def render_digest(
    profile,
    week_ending: date,
    this_week: dict,
    last_week: dict,
    tape: dict,
    offexchange: dict | None,
    probe: dict,
    distribution: dict | None,
    live: dict | None,
    site: dict | None = None,
    offline: bool = False,
) -> str:
    start, _ = week_window(week_ending)
    lines = [
        f"# {profile.ticker} weekly digest, week ending {week_ending.isoformat()}",
        "",
        f"{profile.short_name} ({profile.legal_name}), {start.isoformat()} to {week_ending.isoformat()}.",
        "",
    ]
    lines += _traffic_section(this_week, last_week)
    if live is not None:
        lines += [f"Live counters were reachable when this digest was written ({len(live)} fields).", ""]
    lines += _assistants_section(probe)
    lines += _distribution_section(distribution)
    lines += _site_section(site, offline)
    lines += _market_section(this_week, tape, offexchange)
    lines += ["## Notes", "", *([f"- {note}" for note in this_week["notes"]] or [f"- {NO_DATA}"]), ""]
    return _clean("\n".join(lines))


def read_site_traffic(key_file: Path | None, property_id: str | None, week_ending: date) -> dict | None:
    """The GA4 read for the digest: None when not configured, {"error": ...} when it failed."""
    if not key_file or not property_id:
        return None
    try:
        return fetch_site_traffic(Path(key_file), property_id, week_ending)
    except GA4Error as exc:
        return {"error": str(exc)}
    except KeyError, TypeError, AttributeError, ValueError:
        return {"error": "unexpected GA4 response"}


def write_digest(
    profile,
    metrics_dir: Path,
    out: Path,
    week_ending: date,
    metrics_url: str,
    offline: bool,
    ga4_key_file: Path | None = None,
    ga4_property: str | None = None,
) -> tuple[Path, str]:
    metrics_dir = Path(metrics_dir)
    t = profile.ticker
    daily = read_csv_rows(metrics_dir / f"{t}-daily.csv")
    tape_rows = read_csv_rows(metrics_dir / f"{t}-tape-daily.csv")
    weekly = read_csv_rows(metrics_dir / f"{t}-offexchange-weekly.csv")
    probe_rows = read_csv_rows(metrics_dir / f"{t}-probe-log.csv")
    window, prior = week_window(week_ending), prior_window(week_ending)
    this_week = summarize_daily(daily, *window)
    last_week = summarize_daily(daily, *prior)
    probe = summarize_probe(probe_rows, *window)
    distribution = None if offline else fetch_distribution(PACKAGES, HF_DATASET, GITHUB_REPO)
    live = None if offline else fetch_live_metrics(metrics_url)
    site = None if offline else read_site_traffic(ga4_key_file, ga4_property, week_ending)
    tape = summarize_tape(tape_rows, *window)
    text = render_digest(profile, week_ending, this_week, last_week, tape, summarize_weekly_offexchange(weekly), probe, distribution, live, site, offline)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return out, _summary_line(this_week, last_week, probe, site)


def _summary_line(this: dict, last: dict, probe: dict, site: dict | None = None) -> str:
    change = _change(this["mcp_requests"], last["mcp_requests"])
    requests = f"requests {this['mcp_requests']:,}" + (f" ({change:+.0f}%)" if change is not None else "")
    assistants = f"probe {len(probe['assistants'])} assistants" if probe else "no probe run"
    line = f"{requests}, tool calls {this['mcp_tool_calls']:,}, {assistants}, avg volume {_n(this['avg_volume'])}"
    if site and "this_week" in site:
        line += f", site sessions {site['this_week']['sessions']:,}"
    return line
