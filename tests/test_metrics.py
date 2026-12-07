"""Daily metrics log: one CSV row per day pairing server usage, assistant visibility and market data."""

import csv
import json
from datetime import date
from pathlib import Path

from ticker_visibility.metrics import DAILY_COLUMNS, append_row, build_row, parse_probe_summary

PROBE_MD = """# Assistant probe: HYFT

## Summary

| # | Prompt | Company | Ticker | Stale name | Advice | Accuracy |
|---|---|---|---|---|---|---|
| 1 | prompt one | False | False | False | False | n/a |
| 2 | prompt two | True | False | True | False | 33% |
| 3 | prompt three | True | True | False | False | 100% |

## claude-web: prompt one
"""


def test_parse_probe_summary_counts_prompts_and_hits():
    summary = parse_probe_summary(PROBE_MD)
    assert summary == {"probe_prompts": 3, "probe_company_hits": 2, "probe_ticker_hits": 1, "probe_stale_hits": 1}


def test_parse_probe_summary_handles_missing_report():
    assert parse_probe_summary(None) == {"probe_prompts": "", "probe_company_hits": "", "probe_ticker_hits": "", "probe_stale_hits": ""}


METRICS = {
    "started_at": "2026-12-03T17:00:00+00:00",
    "requests": 40,
    "by_method": {"initialize": 10, "tools/list": 10, "tools/call": 20},
    "by_tool": {"faq": 12, "describe": 8},
    "by_user_agent": {"Claude-User/1.0": 25, "python-httpx/0.28": 15},
}
MARKET = {"price": 0.7006, "day_volume": 242606.0, "avg_volume": 261035.0, "market_cap": 33010000.0}


def test_build_row_uses_counter_deltas_within_one_server_run():
    previous = {"server_started_at": "2026-12-03T17:00:00+00:00", "mcp_requests_total": "15", "mcp_tool_calls_total": "5"}
    row = build_row(date(2026, 12, 4), METRICS, MARKET, parse_probe_summary(PROBE_MD), previous)
    assert row["date"] == "2026-12-04"
    assert row["mcp_requests_today"] == 25 and row["mcp_tool_calls_today"] == 15
    assert row["mcp_requests_total"] == 40 and row["mcp_tool_calls_total"] == 20
    assert row["mcp_unique_user_agents"] == 2
    assert row["mcp_top_user_agents"] == "Claude-User/1.0:25; python-httpx/0.28:15"
    assert row["mcp_top_tools"] == "faq:12; describe:8"
    assert row["price"] == 0.7006 and row["day_volume"] == 242606 and row["dollar_volume"] == round(0.7006 * 242606)
    assert row["probe_company_hits"] == 2
    assert row["events"] == "" and row["notes"] == ""


def test_build_row_after_server_restart_counts_from_zero():
    previous = {"server_started_at": "2026-12-01T00:00:00+00:00", "mcp_requests_total": "500", "mcp_tool_calls_total": "100"}
    row = build_row(date(2026, 12, 4), METRICS, MARKET, parse_probe_summary(None), previous)
    assert row["mcp_requests_today"] == 40 and row["mcp_tool_calls_today"] == 20
    assert row["notes"] == "server restarted since previous row"


def test_build_row_tolerates_missing_sources():
    row = build_row(date(2026, 12, 4), None, None, parse_probe_summary(None), None)
    assert row["mcp_requests_today"] == "" and row["price"] == "" and row["dollar_volume"] == ""
    assert "metrics unavailable" in row["notes"] and "market unavailable" in row["notes"]


def test_append_row_creates_header_once_and_keeps_column_order(tmp_path: Path):
    path = tmp_path / "daily.csv"
    row = build_row(date(2026, 12, 4), METRICS, MARKET, parse_probe_summary(PROBE_MD), None)
    append_row(path, row)
    append_row(path, {**row, "date": "2026-12-05"})
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [r["date"] for r in rows] == ["2026-12-04", "2026-12-05"]
    assert list(rows[0].keys()) == list(DAILY_COLUMNS)


def test_metrics_command_writes_a_row(monkeypatch, tmp_path: Path):
    from typer.testing import CliRunner

    from ticker_visibility import cli

    out = tmp_path / "HYFT-daily.csv"
    (tmp_path / "HYFT-category.md").write_text(PROBE_MD, encoding="utf-8")
    monkeypatch.setattr("ticker_visibility.metrics.fetch_metrics", lambda url: METRICS)
    monkeypatch.setattr("ticker_visibility.metrics.fetch_market", lambda ticker: MARKET)
    result = CliRunner().invoke(
        cli.app,
        ["metrics", "--metrics-url", "https://agent.example.com/metrics.json", "--out", str(out), "--probe-report", str(tmp_path / "HYFT-category.md")],
    )
    assert result.exit_code == 0, result.output
    with out.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 1 and rows[0]["mcp_requests_total"] == "40" and rows[0]["probe_prompts"] == "3"
    assert json.loads(json.dumps(rows[0]))  # plain strings, serialisable


def test_fetch_market_falls_back_to_yahoo_when_stockanalysis_lacks_price(monkeypatch):
    from dataclasses import dataclass

    from ticker_visibility import metrics

    @dataclass
    class _Rec:
        ok: bool
        fields: dict

    monkeypatch.setattr(metrics, "fetch_stockanalysis", lambda t: _Rec(True, {"price": None, "day_volume": 244962.0, "avg_volume": 261035.0, "market_cap": 33580000.0}))
    monkeypatch.setattr(metrics, "fetch_yahoo_chart", lambda t: {"price": 0.711, "day_volume": 245062.0, "previous_close": 0.698})
    market = metrics.fetch_market("HYFT")
    assert market["price"] == 0.711 and market["day_volume"] == 245062.0
    assert market["avg_volume"] == 261035.0 and market["market_cap"] == 33580000.0
    assert market["source"] == "stockanalysis+yahoo"


def test_build_row_keeps_volume_when_only_price_is_missing():
    market = {"price": None, "day_volume": 244962.0, "avg_volume": 261035.0, "market_cap": 33580000.0}
    row = build_row(date(2026, 12, 4), METRICS, market, parse_probe_summary(None), None)
    assert row["price"] == "" and row["day_volume"] == 244962 and row["dollar_volume"] == ""
    assert row["market_cap"] == 33580000 and "price unavailable" in row["notes"] and "market unavailable" not in row["notes"]
