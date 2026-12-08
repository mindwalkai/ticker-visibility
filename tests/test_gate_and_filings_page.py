"""The pre-Q2 gate (share structure, registrations, corrections and the USD view stay off until released)
and the human-readable filings page that explains every exhibit."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from tests.conftest import requires_gated
from ticker_visibility.model import load_profile
from ticker_visibility.render import render_all
from ticker_visibility.render.surfaces import FILINGS_JSON_PATH, FILINGS_MD_PATH
from ticker_visibility.server import edgar_data, mcp_server
from ticker_visibility.server.filing_index import FilingIndexCache, render_filings_markdown
from ticker_visibility.server.mcp_server import GATED_TOOLS, build_server, gated_profile, is_gated

PROFILE = Path(__file__).resolve().parents[1] / "company" / "hyft.yaml"

FILINGS = [
    {
        "form": "6-K",
        "date": "2026-11-17",
        "accession": "0001193125-26-464843",
        "index_url": "https://www.sec.gov/Archives/edgar/data/1715925/000119312526464843/0001193125-26-464843-index.htm",
        "form_explained": "Report of a foreign private issuer: press releases, interim statements and other material furnished to the SEC between annual reports",
        "period": None,
        "summary": "Form 6-K of 2026-11-17: a press release and a material contract",
        "documents": [
            {
                "seq": "1",
                "type": "6-K",
                "edgar_description": "6-K",
                "kind": "cover_page",
                "what": "Cover page naming the exhibits",
                "title": None,
                "url": "https://www.sec.gov/x/cover.htm",
            },
            {
                "seq": "2",
                "type": "EX-99.1",
                "edgar_description": "EX-99.1",
                "kind": "press_release",
                "what": "Press release",
                "title": "MindWalk Closes US$30 Million Senior Unsecured Revolving Credit Facility",
                "url": "https://www.sec.gov/x/ex99_1.htm",
            },
            {
                "seq": "3",
                "type": "EX-10.1",
                "edgar_description": "EX-10.1",
                "kind": "material_contract",
                "what": "Material contract",
                "title": "Credit Agreement",
                "url": "https://www.sec.gov/x/ex10_1.htm",
            },
        ],
    },
    {
        "form": "6-K",
        "date": "2026-09-14",
        "accession": "0001193125-26-390714",
        "index_url": "https://www.sec.gov/Archives/edgar/data/1715925/000119312526390714/0001193125-26-390714-index.htm",
        "form_explained": "Report of a foreign private issuer",
        "period": "three months ended July 31, 2026",
        "summary": "Form 6-K of 2026-09-14: interim financial statements, MD&A and certifications",
        "documents": [
            {
                "seq": "3",
                "type": "EX-99.2",
                "edgar_description": "EX-99.2",
                "kind": "interim_financial_statements",
                "what": "Condensed interim consolidated financial statements",
                "title": None,
                "url": "https://www.sec.gov/x/ex99_2.htm",
            },
        ],
    },
]


@pytest.fixture(scope="module")
def profile():
    return load_profile(PROFILE)


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(edgar_data, "fetch_companyfacts", lambda cik: {"facts": {}})
    monkeypatch.setattr(edgar_data, "fetch_submissions", lambda cik: {"filings": {"recent": {}}})
    monkeypatch.setattr(FilingIndexCache, "get", lambda self, limit=10, form=None: [f for f in FILINGS if form is None or f["form"] == form][:limit])


def test_gate_defaults_on_and_releases_with_the_environment_variable(monkeypatch):
    monkeypatch.delenv("PRE_Q2_GATE", raising=False)
    assert is_gated() is True
    monkeypatch.setenv("PRE_Q2_GATE", "0")
    assert is_gated() is False
    monkeypatch.setenv("PRE_Q2_GATE", "1")
    assert is_gated() is True


@requires_gated
def test_gated_profile_drops_only_the_gated_sections(profile):
    g = gated_profile(profile)
    assert g.capital_structure is None and g.registrations == [] and g.data_corrections == []
    assert g.legal_name == profile.legal_name and g.history == profile.history and g.listing.trading_currency == "USD"
    assert profile.capital_structure is not None  # input untouched


async def test_gated_server_hides_the_gated_tools_and_the_usd_block():
    server = build_server(PROFILE, "https://agent.example.com", ask_enabled=False, gated=True)
    tools = {t.name for t in await server.list_tools()}
    assert "filing_index" in tools and "financials" in tools
    assert not tools & set(GATED_TOOLS)
    fin = await server.call_tool("financials", {})
    body = json.loads(fin.content[0].text)
    assert "usd" not in body and "currency_note" not in body
    instructions = server.instructions or ""
    assert "capital_structure" not in instructions and "filing_index" in instructions


@requires_gated
async def test_released_server_exposes_everything():
    server = build_server(PROFILE, "https://agent.example.com", ask_enabled=False, gated=False)
    tools = {t.name for t in await server.list_tools()}
    assert set(GATED_TOOLS) <= tools


def test_gated_surfaces_carry_no_share_structure_but_do_link_the_filings_page(profile):
    out = render_all(gated_profile(profile), "https://agent.example.com")
    facts = json.loads(out["/facts.json"])
    assert "capital_structure" not in facts and "data_corrections" not in facts and "registrations" not in facts
    assert facts["links"]["filings_explained"] == "https://agent.example.com/filings.md"
    assert "## Share structure" not in out["/facts.md"] and "Corrections to third-party data" not in out["/facts.md"]
    assert "share structure" not in out["/llms.txt"] and "/filings.md" in out["/llms.txt"]
    card = json.loads(out["/.well-known/agent-card.json"])
    assert "capital_structure" not in {s["id"] for s in card["skills"]}
    ard = json.loads(out["/.well-known/ard.json"])
    mcp = next(r for r in ard["resources"] if r["type"] == "mcp_server")
    assert "capital_structure" not in mcp["description"] and "filing_index" in mcp["description"]
    assert any(r["url"].endswith("/filings.md") for r in ard["resources"])


@requires_gated
def test_released_surfaces_still_carry_everything(profile):
    out = render_all(profile, "https://agent.example.com")
    assert "## Share structure" in out["/facts.md"]
    ard = json.loads(out["/.well-known/ard.json"])
    mcp = next(r for r in ard["resources"] if r["type"] == "mcp_server")
    assert "capital_structure" in mcp["description"]


def test_filings_markdown_names_every_exhibit(profile):
    md = render_filings_markdown(FILINGS, profile, "https://agent.example.com")
    assert md.startswith("# MindWalk Holdings Corp. (Nasdaq: HYFT): SEC filings explained")
    assert "## 2026-11-17 Form 6-K" in md and "a press release and a material contract" in md
    assert "Press release: MindWalk Closes US$30 Million Senior Unsecured Revolving Credit Facility" in md
    assert "(EX-10.1)" in md and "Credit Agreement" in md
    assert "three months ended July 31, 2026" in md
    assert "https://www.sec.gov/x/ex99_2.htm" in md and "0001193125-26-390714-index.htm" in md
    assert "EDGAR" in md and "—" not in md


def test_filings_markdown_handles_an_error_entry(profile):
    md = render_filings_markdown([{"error": "EDGAR temporarily unavailable", "source": "https://www.sec.gov"}], profile, "https://x")
    assert "EDGAR temporarily unavailable" in md


def test_filings_pages_are_served_over_http(profile):
    server = build_server(PROFILE, "https://agent.example.com", ask_enabled=False, gated=True)
    with TestClient(server.streamable_http_app(host="0.0.0.0")) as client:
        md = client.get(FILINGS_MD_PATH)
        js = client.get(FILINGS_JSON_PATH)
        js6 = client.get(FILINGS_JSON_PATH + "?form=6-K&limit=1")
        root = client.get("/")
    assert md.status_code == 200 and md.headers["content-type"] == "text/markdown; charset=utf-8"
    assert "Credit Agreement" in md.text and md.headers["access-control-allow-origin"] == "*"
    assert js.status_code == 200 and len(js.json()) == 2
    assert len(js6.json()) == 1
    assert "/filings.md" in root.text


def test_filings_json_rejects_bad_query(profile):
    server = build_server(PROFILE, "https://agent.example.com", ask_enabled=False, gated=True)
    with TestClient(server.streamable_http_app(host="0.0.0.0")) as client:
        assert client.get(FILINGS_JSON_PATH + "?limit=abc").status_code == 400
        assert client.get(FILINGS_JSON_PATH + "?form=" + "x" * 30).status_code == 400


def test_serve_warm_up_is_off_in_tests_and_on_for_the_cli(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(mcp_server, "_warm_up", lambda *parts: calls.append("warm"))
    build_server(PROFILE, "https://agent.example.com", ask_enabled=False, gated=True)
    assert calls == []
    build_server(PROFILE, "https://agent.example.com", ask_enabled=False, gated=True, warm=True)
    assert calls == ["warm"]


@requires_gated
def test_render_command_follows_the_gate(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from ticker_visibility import cli

    monkeypatch.delenv("PRE_Q2_GATE", raising=False)
    out = tmp_path / "gated"
    result = CliRunner().invoke(cli.app, ["render", "--profile", str(PROFILE), "--base-url", "https://www.example.com", "--agent-base-url", "https://agent.example.com", "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert "capital_structure" not in json.loads((out / "facts.json").read_text(encoding="utf-8"))
    assert "## Share structure" not in (out / "facts.md").read_text(encoding="utf-8")
    released = tmp_path / "released"
    result = CliRunner().invoke(cli.app, ["render", "--profile", str(PROFILE), "--base-url", "https://www.example.com", "--out", str(released), "--released"])
    assert result.exit_code == 0, result.output
    assert "capital_structure" in json.loads((released / "facts.json").read_text(encoding="utf-8"))
