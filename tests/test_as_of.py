"""Every tool returns structured content with a top-level as_of date, so clients can record when the facts were true."""

import json
import re
from datetime import date

import pytest

from ticker_visibility.model import load_profile
from ticker_visibility.server import edgar_data, mcp_server
from ticker_visibility.server import filing_text as ft
from ticker_visibility.server.filing_index import FilingIndexCache
from ticker_visibility.server.mcp_server import build_server, latest_date, stamped

from .test_citations_and_tools import COMPANYFACTS
from .test_filing_text import ACC, BASE, FILING, PROFILE, read

ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
LIST_TOOLS = ("recent_filings", "upcoming_events", "history", "press_releases", "filing_index", "registration_statements", "data_corrections", "faq")
DICT_TOOLS = ("describe", "financials", "filing_text", "capital_structure", "search", "fetch", "ask")
ARGS = {
    "filing_text": {"accession": ACC, "document": "hyft-ex99_1.md"},
    "search": {"query": "6-K"},
    "fetch": {"id": "facts"},
    "ask": {"question": "What is HYFT?"},
}


@pytest.fixture
def served(monkeypatch, tmp_path):
    monkeypatch.setenv("TV_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(edgar_data, "fetch_companyfacts", lambda cik: COMPANYFACTS)
    monkeypatch.setattr(edgar_data, "fetch_submissions", lambda cik: {"filings": {"recent": {}}})
    monkeypatch.setattr(
        edgar_data,
        "fetch_press_releases",
        lambda cik, limit, names=(): [{"date": "2026-12-01", "headline": "MindWalk Advances", "form": "6-K", "url": "https://www.sec.gov/x/"}][:limit],
    )
    monkeypatch.setattr(FilingIndexCache, "get", lambda self, limit=10, form=None: [FILING][:limit])
    monkeypatch.setattr(FilingIndexCache, "find", lambda self, accession: FILING if accession == ACC else None)
    monkeypatch.setattr(ft.ExhibitTextCache, "_fetch", lambda self, url: (read("press_release_2026-12-01.htm"), None))
    monkeypatch.setattr(mcp_server.fx, "add_usd", lambda summary, rates, currency: dict(summary))
    monkeypatch.setattr(mcp_server, "_grounded_answer", lambda question, facts, filings: "HYFT is the company's technology.")
    return build_server(PROFILE, BASE, ask_enabled=True, gated=False)


def test_latest_date_walks_nested_values_and_ignores_the_future():
    today = date(2026, 12, 29)
    value = {
        "a": {"as_of": "2026-09-21", "date": "2027-01-15"},
        "b": [{"filed": "2026-07-23", "period_end": "2026-04-30"}],
        "note": "2026-12-31",
        "expires": "2029-01-01",
    }
    assert latest_date(value, today) == "2026-09-21"
    assert latest_date({"text": "nothing dated"}, today) is None
    assert latest_date([], today) is None


def test_stamped_puts_as_of_first_and_wraps_lists():
    assert list(stamped({"x": 1}, "2026-12-01")) == ["as_of", "x"]
    assert stamped([1, 2], "2026-12-01") == {"as_of": "2026-12-01", "result": [1, 2]}
    assert stamped({"as_of": "2099-01-01", "x": 1}, "2026-12-01") == {"as_of": "2026-12-01", "x": 1}  # the stamp wins over the payload


def test_latest_date_rejects_impossible_dates():
    assert latest_date({"date": "2026-02-31", "filed": "2026-02-28"}, date(2026, 12, 29)) == "2026-02-28"


@pytest.mark.asyncio
async def test_gated_server_and_error_paths_still_carry_as_of(monkeypatch, tmp_path):
    monkeypatch.setenv("TV_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(edgar_data, "fetch_companyfacts", lambda cik: {"facts": {}})
    monkeypatch.setattr(edgar_data, "fetch_submissions", lambda cik: {"filings": {"recent": {}}})
    monkeypatch.setattr(FilingIndexCache, "get", lambda self, limit=10, form=None: [])
    today = date.today().isoformat()
    server = build_server(PROFILE, BASE, ask_enabled=True, gated=True)
    names = {t.name for t in await server.list_tools()}
    assert not names & {"capital_structure", "registration_statements", "data_corrections"}
    for name in names:
        if name in ARGS or name == "filing_text":
            continue
        structured = (await server.call_tool(name, {})).structured_content
        assert ISO.match(structured["as_of"]) and structured["as_of"] <= today, name
    assert (await server.call_tool("filing_index", {})).structured_content == {"as_of": today, "result": []}  # nothing dated falls back to today
    too_long = (await server.call_tool("ask", {"question": "x" * 2000})).structured_content
    assert too_long["as_of"] == today and too_long["answer"] is None and "too long" in too_long["error"]


@pytest.mark.asyncio
async def test_every_tool_declares_an_output_schema_with_as_of(served):
    tools = await served.list_tools()
    assert {t.name for t in tools} == set(LIST_TOOLS) | set(DICT_TOOLS)
    for tool in tools:
        schema = tool.output_schema
        assert schema and schema.get("type") == "object", tool.name
        assert "as_of" in schema.get("properties", {}) and "as_of" in schema.get("required", []), tool.name


@pytest.mark.asyncio
async def test_every_tool_returns_structured_content_with_a_dated_as_of(served):
    today = date.today().isoformat()
    for name in LIST_TOOLS + DICT_TOOLS:
        result = await served.call_tool(name, ARGS.get(name, {}))
        structured = result.structured_content
        assert isinstance(structured, dict) and ISO.match(structured["as_of"]) and structured["as_of"] <= today, name
        assert json.loads(result.content[0].text)["as_of"] == structured["as_of"], name  # the text block carries the same document
        if name in LIST_TOOLS:
            assert isinstance(structured["result"], list), name


@pytest.mark.asyncio
async def test_as_of_is_the_date_of_the_underlying_source(served):
    profile = load_profile(PROFILE)
    today = date.today().isoformat()

    async def as_of(name):
        return (await served.call_tool(name, ARGS.get(name, {}))).structured_content["as_of"]

    assert await as_of("filing_text") == FILING["date"]
    assert await as_of("filing_index") == FILING["date"]
    recent = (await served.call_tool("recent_filings", {})).structured_content
    assert recent["result"] and recent["as_of"] == max(r["date"] for r in recent["result"])
    assert await as_of("press_releases") == "2026-12-01"
    described = (await served.call_tool("describe", {})).structured_content
    assert described["as_of"] == latest_date(described["sources"], date.today()) >= max(c.date for c in profile.citations.values()).isoformat()
    assert await as_of("history") == max(h.date for h in profile.history).isoformat()
    summary = edgar_data.summarize_companyfacts(COMPANYFACTS, profile.listing.cik)
    assert await as_of("financials") == max(p["period_end"] for p in (summary["latest_annual"], summary["latest_interim"]) if p)
    assert await as_of("capital_structure") == latest_date(profile.capital_structure.model_dump(mode="json"), date.today())
    assert await as_of("data_corrections") == max(c.as_of for c in profile.data_corrections if c.as_of).isoformat()
    assert await as_of("search") == FILING["date"]  # the newest dated hit for a filing search
    assert await as_of("faq") == today
    assert await as_of("upcoming_events") == today
    assert await as_of("ask") == today
