import csv
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from ticker_visibility import digest as d
from ticker_visibility.metrics import DAILY_COLUMNS

PROFILE = SimpleNamespace(ticker="HYFT", short_name="MindWalk", legal_name="MindWalk Holdings Corp.")
END = date(2026, 12, 12)


def _write(path: Path, columns: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=columns)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in columns})


def _two_weeks() -> list[dict]:
    rows = []
    # prior week Nov 29 .. Dec 5
    for dt in [date(2026, 11, 29), date(2026, 11, 30)] + [date(2026, 12, n) for n in range(1, 6)]:
        rows.append(
            {"date": dt.isoformat(), "mcp_requests_today": 100, "mcp_tool_calls_today": 10, "mcp_unique_user_agents": 5, "price": 1.0, "day_volume": 1000}
        )
    # this week Dec 6 .. Dec 12
    for n in range(6, 13):
        rows.append(
            {
                "date": date(2026, 12, n).isoformat(),
                "mcp_requests_today": 200,
                "mcp_tool_calls_today": 20,
                "mcp_unique_user_agents": 3 + n,
                "server_started_at": "S1",
                "mcp_top_user_agents": f"bot-a:{100 + n}; bot-b:50; bot-c:5; bot-d:4; bot-e:3; bot-f:2; bot-g:1",
                "mcp_top_tools": f"describe:{n}; financials:6",
                "probe_prompts": 6 if n == 11 else "",
                "probe_company_hits": 3 if n == 11 else "",
                "probe_ticker_hits": 1 if n == 11 else "",
                "probe_stale_hits": 2 if n == 11 else "",
                "price": 1.0 + (n - 6) * 0.1,
                "day_volume": 5000 if n == 9 else 2000,
                "dollar_volume": 2000,
                "events": "Dec 14 results call" if n == 8 else "",
                "notes": "server restarted" if n == 7 else "",
            }
        )
    return rows


def test_read_csv_rows_missing_file(tmp_path):
    assert d.read_csv_rows(tmp_path / "nope.csv") == []


def test_week_windows():
    assert d.week_window(END) == (date(2026, 12, 6), date(2026, 12, 12))
    assert d.prior_window(END) == (date(2026, 11, 29), date(2026, 12, 5))


def test_summarize_daily_this_week(tmp_path):
    p = tmp_path / "daily.csv"
    _write(p, DAILY_COLUMNS, _two_weeks())
    rows = d.read_csv_rows(p)
    s = d.summarize_daily(rows, *d.week_window(END))
    assert s["sessions"] == 7
    assert s["mcp_requests"] == 1400
    assert s["mcp_tool_calls"] == 140
    assert s["unique_user_agents"] == 15
    assert s["first_price"] == 1.0
    assert abs(s["last_price"] - 1.6) < 1e-9
    assert abs(s["price_change_pct"] - 60.0) < 1e-6
    assert s["max_volume_day"] == ("2026-12-09", 5000)
    assert s["avg_volume"] == (5000 + 6 * 2000) / 7
    assert s["probe_prompts"] == 6 and s["probe_company_hits"] == 3 and s["probe_stale_hits"] == 2
    # cumulative lists: last in-window row (Dec 12) minus last pre-window row (Dec 5, which has no lists)
    assert s["top_user_agents"][0] == ("bot-a", 112)
    assert len(s["top_user_agents"]) == 5
    assert s["top_tools"][0] == ("describe", 12)
    assert s["restarted"] is False


def test_summarize_daily_prior_week_and_empty(tmp_path):
    p = tmp_path / "daily.csv"
    _write(p, DAILY_COLUMNS, _two_weeks())
    rows = d.read_csv_rows(p)
    prior = d.summarize_daily(rows, *d.prior_window(END))
    assert prior["sessions"] == 7 and prior["mcp_requests"] == 700
    assert prior["probe_prompts"] is None
    empty = d.summarize_daily([], *d.week_window(END))
    assert empty["sessions"] == 0 and empty["mcp_requests"] == 0
    assert empty["avg_volume"] is None and empty["price_change_pct"] is None and empty["max_volume_day"] is None


def test_summarize_daily_ignores_bad_rows():
    rows = [{"date": "garbage", "mcp_requests_today": "5"}, {"date": "2026-12-10", "mcp_requests_today": "x", "price": "n/a"}]
    s = d.summarize_daily(rows, *d.week_window(END))
    assert s["sessions"] == 1 and s["mcp_requests"] == 0 and s["last_price"] is None


def test_summarize_tape():
    rows = [
        {"date": "2026-12-08", "consolidated_volume": "1000", "offexchange_volume": "400", "short_volume": "100", "short_share_of_offexchange": "0.25"},
        {"date": "2026-12-09", "consolidated_volume": "3000", "offexchange_volume": "1000", "short_volume": "500", "short_share_of_offexchange": "0.5"},
        {"date": "2026-11-01", "consolidated_volume": "9", "offexchange_volume": "9", "short_volume": "9", "short_share_of_offexchange": "0.9"},
    ]
    t = d.summarize_tape(rows, *d.week_window(END))
    assert abs(t["avg_offexchange_share"] - 1400 / 4000) < 1e-9
    assert abs(t["avg_short_share"] - 600 / 1400) < 1e-9
    assert t["max_short_share_day"] == ("2026-12-09", 0.5)
    assert t["total_consolidated_volume"] == 4000
    empty = d.summarize_tape([], *d.week_window(END))
    assert empty["total_consolidated_volume"] == 0 and empty["avg_offexchange_share"] is None and empty["avg_short_share"] is None


def test_summarize_weekly_offexchange():
    assert d.summarize_weekly_offexchange([]) is None
    rows = [
        {"week_start": "2026-09-07", "ats_share_of_offexchange": "0.1", "otc_nonats_shares": "100", "otc_nonats_trades": "10"},
        {"week_start": "2026-09-14", "ats_share_of_offexchange": "0.076", "otc_nonats_shares": "1103259", "otc_nonats_trades": "1809"},
    ]
    w = d.summarize_weekly_offexchange(rows)
    assert w["week_start"] == "2026-09-14"
    assert w["ats_share_of_offexchange"] == 0.076
    assert abs(w["avg_otc_trade_size"] - 1103259 / 1809) < 1e-9
    rows[1]["otc_nonats_trades"] = "0"
    assert d.summarize_weekly_offexchange(rows)["avg_otc_trade_size"] is None


def _probe_rows() -> list[dict]:
    def r(day, assistant, company, ticker, stale, host):
        return {"date": day, "assistant": assistant, "mentions_company": company, "mentions_ticker": ticker, "stale_name_used": stale, "cites_host": host}

    return [
        r("2026-12-10", "chatgpt", "True", "False", "True", "False"),
        r("2026-12-10", "chatgpt", "True", "True", "False", "True"),
        r("2026-12-11", "perplexity", "False", "False", "False", "False"),
        r("2026-11-01", "gemini", "True", "True", "True", "True"),
    ]


def test_summarize_probe():
    s = d.summarize_probe(_probe_rows(), *d.week_window(END))
    assert set(s["assistants"]) == {"chatgpt", "perplexity"}
    assert s["assistants"]["chatgpt"] == {"prompts": 2, "company_hits": 2, "ticker_hits": 1, "stale_hits": 1, "host_citations": 1}
    assert s["totals"] == {"prompts": 3, "company_hits": 2, "ticker_hits": 1, "stale_hits": 1, "host_citations": 1}
    assert d.summarize_probe(_probe_rows(), date(2026, 1, 1), date(2026, 1, 7)) == {}
    assert d.summarize_probe([], *d.week_window(END)) == {}


def _mock_client_handler(request: httpx.Request) -> httpx.Response:
    assert request.headers["user-agent"] == "ticker-visibility/0.1 (https://www.mindwalkai.com)"
    url = str(request.url)
    if url == "https://pypistats.org/api/packages/pkg-a/recent":
        return httpx.Response(200, json={"data": {"last_week": 42}})
    if url == "https://pypistats.org/api/packages/pkg-b/recent":
        return httpx.Response(500)
    if url == "https://huggingface.co/api/datasets/org/ds":
        return httpx.Response(200, json={"downloads": 7})
    if url == "https://api.github.com/repos/org/repo":
        return httpx.Response(200, json={"stargazers_count": 3, "forks_count": 1})
    raise httpx.ConnectError("boom")


def test_fetch_distribution_success_and_failures(monkeypatch):
    transport = httpx.MockTransport(_mock_client_handler)
    out = d.fetch_distribution(["pkg-a", "pkg-b", "pkg-c"], "org/ds", "org/repo", transport=transport)
    assert out["pypi"] == {"pkg-a": 42, "pkg-b": None, "pkg-c": None}
    assert out["huggingface_downloads"] == 7
    assert out["github"] == {"stars": 3, "forks": 1}


def test_fetch_distribution_everything_fails():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="not json"))
    out = d.fetch_distribution(["pkg-a"], "org/ds", "org/repo", transport=transport)
    assert out["pypi"] == {"pkg-a": None}
    assert out["huggingface_downloads"] is None
    assert out["github"] == {"stars": None, "forks": None}


def test_fetch_live_metrics(monkeypatch):
    monkeypatch.setattr(d, "fetch_metrics", lambda url: {"url": url})
    assert d.fetch_live_metrics("http://x") == {"url": "http://x"}
    monkeypatch.setattr(d, "fetch_metrics", lambda url: None)
    assert d.fetch_live_metrics("http://x") is None


def _fixture_dir(tmp_path: Path, with_probe: bool = True) -> Path:
    m = tmp_path / "metrics"
    _write(m / "HYFT-daily.csv", DAILY_COLUMNS, _two_weeks())
    _write(
        m / "HYFT-tape-daily.csv",
        [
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
        ],
        [{"date": "2026-12-09", "consolidated_volume": "3000", "offexchange_share": "0.6", "short_share_of_offexchange": "0.5"}],
    )
    _write(
        m / "HYFT-offexchange-weekly.csv",
        ["week_start", "tier", "ats_share_of_offexchange", "otc_nonats_shares", "otc_nonats_trades"],
        [{"week_start": "2026-09-14", "tier": "T2", "ats_share_of_offexchange": "0.076", "otc_nonats_shares": "1000", "otc_nonats_trades": "10"}],
    )
    if with_probe:
        cols = [
            "date",
            "assistant",
            "prompt_id",
            "prompt",
            "mentions_company",
            "mentions_ticker",
            "stale_name_used",
            "cites_host",
            "sources",
            "excerpt",
            "notes",
        ]
        _write(m / "HYFT-probe-log.csv", cols, [dict(r, prompt_id=1) for r in _probe_rows()])
    return m


def test_render_digest_sections_and_week_over_week(tmp_path):
    m = _fixture_dir(tmp_path)
    daily = d.read_csv_rows(m / "HYFT-daily.csv")
    this_week = d.summarize_daily(daily, *d.week_window(END))
    last_week = d.summarize_daily(daily, *d.prior_window(END))
    probe = d.summarize_probe(d.read_csv_rows(m / "HYFT-probe-log.csv"), *d.week_window(END))
    text = d.render_digest(
        PROFILE, END, this_week, last_week, d.summarize_tape(d.read_csv_rows(m / "HYFT-tape-daily.csv"), *d.week_window(END)), None, probe, None, None
    )
    assert text.startswith("# HYFT weekly digest, week ending 2026-12-12")
    for heading in ("## Server traffic", "## Assistants", "## Distribution", "## Market and tape", "## Notes"):
        assert heading in text
    assert "1,400" in text and "+100%" in text
    assert "bot-a" in text and "describe" in text
    assert "| chatgpt |" in text
    assert "not fetched" in text
    assert "server restarted" in text and "Dec 14 results call" in text
    assert "--" not in text and "\u2014" not in text


def test_render_digest_empty_everything():
    empty = d.summarize_daily([], *d.week_window(END))
    text = d.render_digest(PROFILE, END, empty, empty, d.summarize_tape([], *d.week_window(END)), None, {}, None, None)
    assert "No probe run this week" in text
    assert "no data" in text
    assert "--" not in text and "\u2014" not in text


def test_render_digest_with_distribution_and_live():
    empty = d.summarize_daily([], *d.week_window(END))
    dist = {"pypi": {"pkg-a": 1234, "pkg-b": None}, "huggingface_downloads": 7, "github": {"stars": 3, "forks": None}}
    text = d.render_digest(PROFILE, END, empty, empty, d.summarize_tape([], *d.week_window(END)), None, {}, dist, {"x": 1})
    assert "pkg-a: 1,234" in text and "pkg-b: unavailable" in text
    assert "Hugging Face" in text and "stars 3" in text


def test_write_digest_offline(tmp_path, monkeypatch):
    monkeypatch.setattr(d, "fetch_distribution", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    monkeypatch.setattr(d, "fetch_live_metrics", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    m = _fixture_dir(tmp_path)
    out = tmp_path / "deep" / "nested" / "digest.md"
    path, summary = d.write_digest(PROFILE, m, out, END, metrics_url="http://x", offline=True)
    assert path == out and out.exists()
    text = out.read_text(encoding="utf-8")
    assert "# HYFT weekly digest, week ending 2026-12-12" in text
    assert "--" not in text and "\u2014" not in text
    assert "requests 1,400 (+100%)" in summary
    assert "tool calls 140" in summary and "probe 2 assistants" in summary and "avg volume 2,429" in summary


def test_write_digest_missing_logs(tmp_path):
    path, summary = d.write_digest(PROFILE, tmp_path / "none", tmp_path / "o.md", END, metrics_url="http://x", offline=True)
    assert path.exists()
    assert "requests 0" in summary
    assert "--" not in path.read_text(encoding="utf-8")


def test_top_list_keeps_semicolons_inside_parentheses():
    ua = "Bot/0.1 (+https://x.example/opt-out; liveness-only, never invokes tools):240; node:78"
    s = d.summarize_daily([{"date": "2026-12-11", "mcp_top_user_agents": ua}], *d.week_window(END))
    assert s["top_user_agents"] == [("Bot/0.1 (+https://x.example/opt-out; liveness-only, never invokes tools)", 240), ("node", 78)]


def _cum(day: str, started: str, uas: str) -> dict:
    return {"date": day, "server_started_at": started, "mcp_top_user_agents": uas, "mcp_top_tools": uas}


def test_cumulative_lists_subtract_the_pre_window_row_with_floor_and_new_names():
    rows = [
        _cum("2026-12-05", "S1", "a:100; b:50; gone:9"),
        _cum("2026-12-08", "S1", "a:130; b:50; c:7"),
        _cum("2026-12-12", "S1", "a:150; b:48; c:20"),
    ]
    s = d.summarize_daily(rows, *d.week_window(END))
    assert s["top_user_agents"] == [("a", 50), ("c", 20)]  # b floors at zero and is dropped
    assert s["restarted"] is False


def test_cumulative_lists_use_last_row_as_is_after_restart_or_without_baseline():
    restarted = [_cum("2026-12-05", "S1", "a:900"), _cum("2026-12-08", "S2", "a:30"), _cum("2026-12-12", "S2", "a:40; b:2")]
    s = d.summarize_daily(restarted, *d.week_window(END))
    assert s["top_user_agents"] == [("a", 40), ("b", 2)]
    assert s["restarted"] is True
    no_baseline = d.summarize_daily([_cum("2026-12-12", "S1", "a:40")], *d.week_window(END))
    assert no_baseline["top_user_agents"] == [("a", 40)] and no_baseline["restarted"] is False


def test_restart_inside_window_without_pre_window_row():
    rows = [_cum("2026-12-07", "S1", "a:5"), _cum("2026-12-12", "S2", "a:2")]
    s = d.summarize_daily(rows, *d.week_window(END))
    assert s["restarted"] is True and s["top_user_agents"] == [("a", 2)]


def test_notes_dedupe_in_date_order_with_dates():
    rows = [
        {"date": "2026-12-09", "notes": "server restarted", "events": ""},
        {"date": "2026-12-07", "notes": "server restarted", "events": "call on Dec 14"},
        {"date": "2026-12-10", "notes": "server restarted", "events": "call on Dec 14"},
    ]
    s = d.summarize_daily(rows, *d.week_window(END))
    assert s["notes"] == ["2026-12-07: call on Dec 14", "2026-12-07: server restarted"]


def test_render_states_wording_for_cumulative_lists_and_weighting():
    base = [_cum("2026-12-08", "S1", "a:5"), _cum("2026-12-12", "S2", "a:2")]
    this = d.summarize_daily(base, *d.week_window(END))
    tape = d.summarize_tape([{"date": "2026-12-09", "consolidated_volume": "10", "offexchange_volume": "5", "short_volume": "1"}], *d.week_window(END))
    text = d.render_digest(PROFILE, END, this, this, tape, None, {}, None, None)
    assert "the top names over the week" in text
    assert "(server restarted during the week; counts since the restart)" in text
    assert "distinct agents seen since the current server start" in text.lower()
    assert "volume-weighted" in text
    calm = d.summarize_daily([_cum("2026-12-12", "S1", "a:2")], *d.week_window(END))
    assert "server restarted during the week" not in d.render_digest(PROFILE, END, calm, calm, tape, None, {}, None, None)


def test_read_csv_rows_tolerates_a_bom(tmp_path):
    path = tmp_path / "x.csv"
    path.write_bytes(b"\xef\xbb\xbfdate,n\n2026-12-01,1\n")
    assert d.read_csv_rows(path) == [{"date": "2026-12-01", "n": "1"}]


@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "", None, "x"])
def test_num_rejects_non_finite_and_junk(value):
    assert d._num(value) is None


def test_num_accepts_numbers():
    assert d._num(" 12.5 ") == 12.5


def _site() -> dict:
    return {
        "this_week": {
            "sessions": 700,
            "users": 500,
            "views": 2100,
            "ai_sessions": 15,
            "ai_sources": [("chatgpt.com", 12), ("perplexity.ai", 3)],
            "ai_channel_sessions": 14,
        },
        "last_week": {"sessions": 350, "users": 300, "views": 1000, "ai_sessions": 4, "ai_sources": [("chatgpt.com", 4)], "ai_channel_sessions": 5},
    }


def test_render_digest_site_section():
    empty = d.summarize_daily([], *d.week_window(END))
    tape = d.summarize_tape([], *d.week_window(END))
    text = d.render_digest(PROFILE, END, empty, empty, tape, None, {}, None, None, site=_site())
    assert "## Investor site" in text
    assert "- Sessions: 700 (last week 350, +100%)" in text
    assert "- Users: 500 (last week 300, +67%)" in text
    assert "- Page views: 2,100 (last week 1,000, +110%)" in text
    assert "- Sessions referred by AI assistants: 15 (last week 4, +275%)" in text
    assert "  - chatgpt.com: 12" in text and "  - perplexity.ai: 3" in text
    assert "- Sessions in Google's own AI Assistant channel: 14 (last week 5, +180%)" in text
    unset = d.render_digest(PROFILE, END, empty, empty, tape, None, {}, None, None)
    assert "not configured" in unset
    failed = d.render_digest(PROFILE, END, empty, empty, tape, None, {}, None, None, site={"error": "token request failed with HTTP 401"})
    assert "unavailable: token request failed with HTTP 401" in failed


def test_write_digest_reads_the_site_when_configured(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(d, "fetch_site_traffic", lambda key_file, prop, end: calls.append((key_file, prop, end)) or _site())
    monkeypatch.setattr(d, "fetch_distribution", lambda *a, **k: None)
    monkeypatch.setattr(d, "fetch_live_metrics", lambda *a, **k: None)
    m = _fixture_dir(tmp_path)
    path, summary = d.write_digest(
        PROFILE, m, tmp_path / "o.md", END, metrics_url="http://x", offline=False, ga4_key_file=tmp_path / "k.json", ga4_property="42"
    )
    assert calls == [(tmp_path / "k.json", "42", END)]
    assert "- Sessions: 700 (last week 350, +100%)" in path.read_text(encoding="utf-8")
    assert "site sessions 700" in summary


def test_write_digest_site_errors_and_offline(tmp_path, monkeypatch):
    from ticker_visibility.ga4 import GA4Error

    monkeypatch.setattr(d, "fetch_site_traffic", lambda *a: (_ for _ in ()).throw(GA4Error("key file not found: k.json")))
    monkeypatch.setattr(d, "fetch_distribution", lambda *a, **k: None)
    monkeypatch.setattr(d, "fetch_live_metrics", lambda *a, **k: None)
    m = _fixture_dir(tmp_path)
    path, _ = d.write_digest(PROFILE, m, tmp_path / "o.md", END, metrics_url="http://x", offline=False, ga4_key_file=tmp_path / "k.json", ga4_property="42")
    assert "unavailable: key file not found: k.json" in path.read_text(encoding="utf-8")
    monkeypatch.setattr(d, "fetch_site_traffic", lambda *a: (_ for _ in ()).throw(AssertionError("network")))
    path, _ = d.write_digest(PROFILE, m, tmp_path / "o2.md", END, metrics_url="http://x", offline=True, ga4_key_file=tmp_path / "k.json", ga4_property="42")
    assert "not fetched" in path.read_text(encoding="utf-8").split("## Investor site")[1].split("##")[0]


def test_read_site_traffic_turns_unexpected_shapes_into_a_line(monkeypatch):
    monkeypatch.setattr(d, "fetch_site_traffic", lambda *a: (_ for _ in ()).throw(AttributeError("'str' object has no attribute 'get'")))
    assert d.read_site_traffic(Path("k.json"), "1", END) == {"error": "unexpected GA4 response"}
    assert d.read_site_traffic(None, "1", END) is None
