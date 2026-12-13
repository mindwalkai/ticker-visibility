"""Identifier history: old and new ticker, CUSIP, ISIN, FIGI and the lapsed LEI, on the model, the surfaces and the retrieval tools."""

import json
from datetime import date
from pathlib import Path

import pytest

from ticker_visibility.model import CompanyProfile, load_profile
from ticker_visibility.render import render_all
from ticker_visibility.server.search import Corpus

PROFILE = Path(__file__).resolve().parents[1] / "company" / "hyft.yaml"
BASE = "https://agent.example.com"


@pytest.fixture(scope="module")
def profile():
    return load_profile(PROFILE)


@pytest.fixture(scope="module")
def surfaces(profile):
    return render_all(profile, BASE, today=date(2026, 12, 13))


@pytest.fixture(scope="module")
def corpus(profile, surfaces):
    return Corpus(
        profile,
        BASE,
        facts_md=lambda: surfaces["/facts.md"],
        filings=lambda: [],
        peek=lambda a, s: None,
        read=lambda a, s: None,
        financials=lambda: {},
        events=lambda: [],
    )


def test_model_loads_four_changes_in_date_order(profile):
    changes = profile.identifier_history
    assert [c.kind for c in changes] == ["name", "ticker", "cusip", "isin"]
    assert [c.effective for c in changes] == sorted(c.effective for c in changes)
    assert (changes[1].old, changes[1].new, changes[1].effective) == ("IPA", "HYFT", date(2025, 9, 4))
    assert (changes[2].old, changes[2].new) == ("45257F200", "602687105")
    assert (changes[3].old, changes[3].new) == ("CA45257F2008", "CA6026871054")
    assert all(c.source is not None for c in changes)
    assert changes[1].source == profile.citations["ticker_change"]
    assert changes[2].source == profile.citations["identifiers"]


def test_model_listing_carries_figi_lei_and_file_number(profile):
    lst = profile.listing
    assert (lst.figi, lst.share_class_figi, lst.sec_file_number) == ("BBG000CR68W7", "BBG001S60P25", "001-39530")
    assert lst.lei is not None and lst.lei.lei == "549300VULMFHRONS7K42" and lst.lei.status == "lapsed"
    assert lst.lei.registered_name == "IMMUNOPRECISE ANTIBODIES LTD."
    assert lst.figi_source is not None and lst.figi_source.date == date(2026, 12, 13)


def test_other_profiles_still_load_without_the_new_fields(profile):
    data = profile.model_dump(mode="json", exclude={"identifier_history"})
    for key in ("figi", "share_class_figi", "sec_file_number", "lei", "figi_source"):
        data["listing"].pop(key)
    bare = CompanyProfile.model_validate(data)
    assert bare.identifier_history == [] and bare.listing.lei is None


def test_facts_json_identifiers_block(surfaces):
    ids = json.loads(surfaces["/facts.json"])["identifiers"]
    assert ids["figi"] == "BBG000CR68W7" and ids["share_class_figi"] == "BBG001S60P25" and ids["sec_file_number"] == "001-39530"
    assert ids["lei"] == {"lei": "549300VULMFHRONS7K42", "registered_name": "IMMUNOPRECISE ANTIBODIES LTD.", "status": "lapsed"}
    assert [h["kind"] for h in ids["history"]] == ["name", "ticker", "cusip", "isin"]
    assert ids["history"][1] == {
        "kind": "ticker",
        "old": "IPA",
        "new": "HYFT",
        "effective": "2025-09-04",
        "source": "https://www.sec.gov/Archives/edgar/data/1715925/000119312526312694/hyft-20260430.htm",
    }


def test_facts_json_sources_list_the_identifier_citations(surfaces):
    sources = json.loads(surfaces["/facts.json"])["sources"]["identifier_history"]
    assert [s["kind"] for s in sources] == ["name", "ticker", "cusip", "isin", "figi", "lei"]
    assert sources[4]["url"] == "https://www.openfigi.com/search?q=CA6026871054"
    assert sources[5]["note"] == "Registered under the former name; status LAPSED"


def test_facts_markdown_section(surfaces):
    md = surfaces["/facts.md"]
    assert "## Identifiers and their history" in md
    assert "2025-09-04: ticker IPA to HYFT" in md
    assert "2026-09-21: cusip 45257F200 to 602687105" in md and "2026-09-21: isin CA45257F2008 to CA6026871054" in md
    assert "FIGI: composite BBG000CR68W7, share class BBG001S60P25" in md
    assert "registration status LAPSED" in md and "549300VULMFHRONS7K42" in md
    assert md.index("## Identifiers and their history") < md.index("## Platforms and products")


def test_llms_txt_and_jsonld(surfaces):
    assert "former ticker, CUSIP and ISIN" in surfaces["/llms.txt"]
    ids = {i["propertyID"]: i for i in json.loads(surfaces["/organization.jsonld"])["identifier"]}
    assert ids["FIGI"]["value"] == "BBG000CR68W7" and ids["LEI"]["value"] == "549300VULMFHRONS7K42"


def test_no_em_dash_or_double_hyphen_in_served_identifier_text(surfaces):
    md = surfaces["/facts.md"]
    section = md[md.index("## Identifiers and their history") : md.index("## Platforms and products")]
    assert "\u2014" not in section and "--" not in section


def test_fetch_identifiers_returns_the_section(corpus):
    doc = corpus.fetch("identifiers")
    assert doc["id"] == "identifiers" and doc["text"].startswith("## Identifiers and their history")
    assert "ticker IPA to HYFT" in doc["text"]


def test_search_finds_the_identifiers_document(corpus):
    hits = corpus.search("former ticker IPA CUSIP 45257F200")
    assert hits and hits[0]["id"] == "identifiers"
    assert "identifiers" in [h["id"] for h in corpus.search("BBG000CR68W7")]


async def test_server_describe_and_fetch(profile):
    from ticker_visibility.server.mcp_server import build_server

    server = build_server(PROFILE, BASE, ask_enabled=False)
    tools = {t.name: t for t in await server.list_tools()}
    assert "identifier changes are listed" in tools["describe"].description
    described = json.loads((await server.call_tool("describe", {})).content[0].text)
    assert described["identifiers"]["lei"]["status"] == "lapsed" and len(described["identifiers"]["history"]) == 4
    fetched = json.loads((await server.call_tool("fetch", {"id": "identifiers"})).content[0].text)
    assert "## Identifiers and their history" in fetched["text"]
    found = json.loads((await server.call_tool("search", {"query": "former CUSIP ISIN"})).content[0].text)
    assert "identifiers" in [r["id"] for r in found["results"]]
