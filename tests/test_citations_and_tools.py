"""Citations per fact, dated corporate history, and the three new server tools."""

import json
from datetime import date
from pathlib import Path

import pytest

from ticker_visibility.model import load_profile
from ticker_visibility.render import render_all
from ticker_visibility.server.edgar_data import extract_headline, summarize_companyfacts

PROFILE = Path(__file__).resolve().parents[1] / "company" / "hyft.yaml"


@pytest.fixture(scope="module")
def profile():
    return load_profile(PROFILE)


@pytest.fixture(scope="module")
def surfaces(profile):
    return render_all(profile, "https://agent.example.com", today=date(2026, 12, 3))


def test_profile_cites_the_core_facts_to_filings(profile):
    for key in ("legal_name", "former_names", "headquarters", "employees", "identifiers", "name_change", "ticker_change", "fiscal_year_end", "executives"):
        c = profile.citations[key]
        assert c.document and c.date and str(c.url).startswith("https://www.sec.gov/"), key


def test_profile_history_is_dated_sourced_and_ordered(profile):
    assert len(profile.history) >= 4
    dates = [e.date for e in profile.history]
    assert dates == sorted(dates)
    titles = " ".join(e.title for e in profile.history)
    assert "BioStrand" in titles and "HYFT" in titles and "MindWalk" in titles
    assert all(e.source is not None for e in profile.history)


def test_facts_json_carries_sources_and_history(surfaces):
    data = json.loads(surfaces["/facts.json"])
    assert data["sources"]["legal_name"]["url"].startswith("https://www.sec.gov/")
    assert data["sources"]["employees"]["date"] == "2026-07-23"
    assert data["history"][0]["date"] < data["history"][-1]["date"]
    assert all(h["source"]["url"] for h in data["history"])


def test_facts_markdown_has_history_and_sources_sections(surfaces):
    md = surfaces["/facts.md"]
    assert "## Corporate history" in md and "## Sources" in md
    assert "BioStrand" in md and "Form 20-F" in md


COMPANYFACTS = {
    "cik": 1715925,
    "entityName": "MindWalk Holdings Corp.",
    "facts": {
        "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            {"end": "2025-04-30", "val": 30000000, "accn": "0001-25", "fy": 2025, "fp": "FY", "form": "20-F", "filed": "2025-07-25"},
            {"end": "2026-04-30", "val": 46711866, "accn": "0001-26", "fy": 2026, "fp": "FY", "form": "20-F", "filed": "2026-07-23"},
        ]}}},
        "ifrs-full": {
            "Revenue": {"units": {"CAD": [
                {"start": "2024-05-01", "end": "2025-04-30", "val": 20000000, "accn": "0001-25", "fy": 2025, "fp": "FY", "form": "20-F", "filed": "2025-07-25"},
                {"start": "2025-05-01", "end": "2026-04-30", "val": 25000000, "accn": "0001-26", "fy": 2026, "fp": "FY", "form": "20-F", "filed": "2026-07-23"},
                {"start": "2026-05-01", "end": "2026-07-31", "val": 6000000, "accn": "0001-q1", "fy": 2027, "fp": "Q1", "form": "6-K", "filed": "2026-09-15"},
                {"start": "2026-08-01", "end": "2026-10-31", "val": 7000000, "accn": "0001-q2", "fy": 2027, "fp": "Q2", "form": "6-K", "filed": "2026-12-15"},
                {"start": "2026-05-01", "end": "2026-10-31", "val": 13000000, "accn": "0001-q2", "fy": 2027, "fp": "Q2", "form": "6-K", "filed": "2026-12-15"},
            ]}},
            "CashAndCashEquivalents": {"units": {"CAD": [
                {"end": "2026-04-30", "val": 9000000, "accn": "0001-26", "fy": 2026, "fp": "FY", "form": "20-F", "filed": "2026-07-23"},
                {"end": "2026-10-31", "val": 8000000, "accn": "0001-q2", "fy": 2027, "fp": "Q2", "form": "6-K", "filed": "2026-12-15"},
            ]}},
            "ProfitLoss": {"units": {"CAD": [
                {"start": "2025-05-01", "end": "2026-04-30", "val": -12000000, "accn": "0001-26", "fy": 2026, "fp": "FY", "form": "20-F", "filed": "2026-07-23"},
            ]}},
        },
    },
}


def test_summarize_companyfacts_picks_latest_annual_and_latest_quarter():
    s = summarize_companyfacts(COMPANYFACTS, cik="0001715925")
    assert s["currency"] == "CAD" and s["fiscal_year_end"] == "04-30"
    annual = s["latest_annual"]
    assert annual["period_end"] == "2026-04-30" and annual["form"] == "20-F" and annual["filed"] == "2026-07-23"
    assert annual["revenue"] == 25000000 and annual["profit_loss"] == -12000000 and annual["cash_and_cash_equivalents"] == 9000000
    assert annual["url"] == "https://www.sec.gov/Archives/edgar/data/1715925/000126/"
    quarter = s["latest_interim"]
    assert quarter["period_end"] == "2026-10-31" and quarter["revenue"] == 7000000  # three-month figure, not year to date
    assert quarter["cash_and_cash_equivalents"] == 8000000 and quarter["form"] == "6-K"
    assert s["shares_outstanding"] == {"value": 46711866, "as_of": "2026-04-30", "form": "20-F", "filed": "2026-07-23"}
    assert s["note"].startswith("Figures as reported to the SEC in XBRL")


def test_summarize_companyfacts_handles_missing_concepts():
    s = summarize_companyfacts({"facts": {}}, cik="0001715925")
    assert s["latest_annual"] is None and s["latest_interim"] is None and s["shares_outstanding"] is None


def test_long_headline_is_cut_at_a_word_boundary():
    """A title over the cap ends on a whole word; it is also the header above the verbatim text, where a half word looked like a defect."""
    words = " ".join(f"word{i}" for i in range(60))
    text = f"EX-99.1 2 x.htm EX-99.1 {words} AUSTIN, Texas--(BUSINESS WIRE)--MindWalk Holdings Corp. today announced."
    head = extract_headline(text)
    assert head.endswith("...") and len(head) <= 200
    body = head[:-3]
    assert words.startswith(body) and words[len(body)] == " "


def test_extract_headline_from_exhibit_text():
    text = "EX-99.1 2 hyft-ex99_1.htm EX-99.1 EX-99.1 99.1 MindWalk Advances AI-Designed Ebola Vaccine Candidate Targeting Every Ebolavirus Species Known to Cause Human Disease AUSTIN, Texas--(BUSINESS WIRE)--MindWalk Holdings Corp. (\"MindWalk\") (NASDAQ: HYFT), a Bio-Native AI company, today announced"
    assert extract_headline(text) == "MindWalk Advances AI-Designed Ebola Vaccine Candidate Targeting Every Ebolavirus Species Known to Cause Human Disease"
    assert extract_headline("EX-99.1 99.1 Short title Some City, State--(GLOBE NEWSWIRE)--body") == "Short title"
    assert extract_headline("no markers at all " * 30).endswith("...")
    assert extract_headline("Exhibit 99.1 MindWalk Announces Results of 2026 Annual General Meeting of Shareholders Dr. Jennifer Bath was elected.").startswith("MindWalk Announces Results of 2026 Annual General Meeting of Shareholders")
    assert extract_headline("MindWalk Closes US$30 Million Senior Unsecured Revolving Credit Facility MindWalk (NASDAQ: HYFT) executes definitive agreement", ("MindWalk Holdings Corp.", "MindWalk")) == "MindWalk Closes US$30 Million Senior Unsecured Revolving Credit Facility"
    assert extract_headline("The Asset, the Problem It Solves, and the Next Twelve Months Overview IN BRIEF Drug companies generate") == "The Asset, the Problem It Solves, and the Next Twelve Months"
    assert extract_headline("MindWalk Announces Agreement with Teva Australia to Support Defined Antibody-Discovery Workflows Multi-year agreement AUSTIN, Texas - MindWalk said") == "MindWalk Announces Agreement with Teva Australia to Support Defined Antibody-Discovery Workflows Multi-year agreement"


def test_summarize_companyfacts_merges_concepts_across_years():
    data = {"facts": {"ifrs-full": {
        "Revenue": {"units": {"CAD": [{"start": "2024-05-01", "end": "2025-04-30", "val": 20, "accn": "a25", "fy": 2025, "fp": "FY", "form": "20-F", "filed": "2025-07-25"}]}},
        "RevenueFromContractsWithCustomers": {"units": {"CAD": [{"start": "2025-05-01", "end": "2026-04-30", "val": 25, "accn": "a26", "fy": 2026, "fp": "FY", "form": "20-F", "filed": "2026-07-23"}]}},
    }}}
    s = summarize_companyfacts(data, cik="0001715925")
    assert s["latest_annual"]["period_end"] == "2026-04-30" and s["latest_annual"]["revenue"] == 25


async def test_server_exposes_history_press_releases_and_financials(profile, monkeypatch):
    from ticker_visibility.server import edgar_data
    from ticker_visibility.server.mcp_server import build_server

    monkeypatch.setattr(edgar_data, "fetch_companyfacts", lambda cik: COMPANYFACTS)
    monkeypatch.setattr(
        edgar_data,
        "fetch_press_releases",
        lambda cik, limit, names=(): [{"date": "2026-12-01", "headline": "MindWalk Advances Candidate", "form": "6-K", "url": "https://www.sec.gov/Archives/edgar/data/1715925/x/"}][:limit],
    )
    server = build_server(PROFILE, "https://agent.example.com", ask_enabled=False)
    tools = {t.name: t for t in await server.list_tools()}
    for name in ("history", "press_releases", "financials"):
        assert name in tools and tools[name].title and tools[name].annotations.read_only_hint is True, name
    def payload(result):
        structured = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
        if isinstance(structured, dict) and "result" in structured:
            return structured["result"]
        if structured is not None:
            return structured
        items = [json.loads(c.text) for c in result.content]
        return items[0] if len(items) == 1 else items

    history = payload(await server.call_tool("history", {}))
    assert history[0]["date"] <= history[-1]["date"] and any("BioStrand" in h["title"] for h in history)
    releases = payload(await server.call_tool("press_releases", {"limit": 5}))
    assert releases[0]["headline"] == "MindWalk Advances Candidate"
    fin = payload(await server.call_tool("financials", {}))
    assert fin["latest_annual"]["revenue"] == 25000000 and fin["currency"] == "CAD"


def test_first_reference_cut_is_built_from_profile_names():
    from ticker_visibility.server.edgar_data import first_reference_cut

    text = "Acme Closes Credit Facility Acme Widgets Inc. (NYSE: ACME) executes definitive agreement"
    assert extract_headline(text) != "Acme Closes Credit Facility"
    assert extract_headline(text, ("Acme Widgets Inc.", "Acme")) == "Acme Closes Credit Facility"
    assert first_reference_cut(()) is None
    assert extract_headline("MindWalk Closes US$30 Million Senior Unsecured Revolving Credit Facility MindWalk (NASDAQ: HYFT) executes", ("MindWalk Holdings Corp.", "MindWalk")) == "MindWalk Closes US$30 Million Senior Unsecured Revolving Credit Facility"
