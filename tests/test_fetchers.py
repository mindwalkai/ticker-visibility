"""Fetchers against mocked HTTP: failure modes become findings, parser bugs become tool errors."""

from __future__ import annotations

import httpx
import pytest
import respx

from tests.test_sources import SA_COMPANY, SA_OVERVIEW
from ticker_visibility.audit import sources
from ticker_visibility.audit.sources import _region, fetch_edgar, fetch_nasdaq, fetch_stockanalysis, parse_nasdaq


@respx.mock
def test_stockanalysis_survives_missing_statistics_page():
    respx.get("https://stockanalysis.com/stocks/hyft/").mock(return_value=httpx.Response(200, text=SA_OVERVIEW))
    respx.get("https://stockanalysis.com/stocks/hyft/company/").mock(return_value=httpx.Response(200, text=SA_COMPANY))
    respx.get("https://stockanalysis.com/stocks/hyft/statistics/").mock(return_value=httpx.Response(404))
    rec = fetch_stockanalysis("HYFT")
    assert rec.ok
    assert rec.fields["price"] == 0.75
    assert rec.fields["avg_volume"] is None
    assert rec.fields["day_volume"] == 302_336


@respx.mock
def test_stockanalysis_http_failure_is_a_fetch_finding():
    respx.get("https://stockanalysis.com/stocks/hyft/").mock(return_value=httpx.Response(503))
    rec = fetch_stockanalysis("HYFT")
    assert not rec.ok
    assert not rec.skipped
    assert rec.error.startswith("fetch failed")


@respx.mock
def test_parser_bug_is_reported_as_tool_error_not_issuer_gap(monkeypatch):
    respx.get("https://stockanalysis.com/stocks/hyft/").mock(return_value=httpx.Response(200, text=SA_OVERVIEW))
    respx.get("https://stockanalysis.com/stocks/hyft/company/").mock(return_value=httpx.Response(200, text=SA_COMPANY))
    respx.get("https://stockanalysis.com/stocks/hyft/statistics/").mock(return_value=httpx.Response(200, text=""))

    def broken(*args, **kwargs):
        raise KeyError("regex drift")

    monkeypatch.setattr(sources, "parse_stockanalysis", broken)
    rec = fetch_stockanalysis("HYFT")
    assert not rec.ok
    assert rec.skipped
    assert "parser error" in rec.error


@respx.mock
def test_nasdaq_403_is_skipped_not_failed():
    respx.get(url__startswith="https://api.nasdaq.com/").mock(return_value=httpx.Response(403))
    rec = fetch_nasdaq("HYFT")
    assert rec.skipped
    assert "blocked" in rec.error


@respx.mock
def test_edgar_bad_json_is_fetch_failure():
    respx.get("https://data.sec.gov/submissions/CIK0001715925.json").mock(return_value=httpx.Response(200, text="not json"))
    rec = fetch_edgar("0001715925")
    assert not rec.ok
    assert rec.error.startswith("fetch failed")


def test_ticker_and_cik_are_validated_before_building_urls():
    with pytest.raises(ValueError):
        fetch_stockanalysis("../etc")
    with pytest.raises(ValueError):
        fetch_edgar("abc")


def test_parse_nasdaq_extracts_city_state_and_country_from_address():
    profile = {"data": {"Address": {"value": "823 CONGRESS AVE SUITE 300, AUSTIN, Texas, 78701, United States"}, "CompanyDescription": {"value": "desc"}}}
    info = {"data": {"companyName": "MindWalk Holdings Corp.", "primaryData": {"lastSalePrice": "$0.75"}}}
    summary = {"data": {"summaryData": {"MarketCap": {"value": "35,330,000"}, "AverageVolume": {"value": "238,250"}, "Sector": {"value": "Health Care"}}}}
    parsed = parse_nasdaq(info, summary, profile)
    assert parsed["headquarters"] == "Austin, Texas"
    assert parsed["country"] == "United States"
    assert parsed["price"] == 0.75
    assert parsed["market_cap"] == 35_330_000


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("A1", ("British Columbia", "Canada")),
        ("K3", ("Hong Kong", "Hong Kong")),
        ("L2", ("Ireland", "Ireland")),
        ("L3", ("Israel", "Israel")),
        ("N4", ("Luxembourg", "Luxembourg")),
        ("TX", ("TX", "United States")),
        (None, (None, None)),
    ],
)
def test_region_codes(code, expected):
    assert _region(code) == expected
