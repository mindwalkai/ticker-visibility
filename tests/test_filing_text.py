"""Verbatim filed documents: HTML to markdown conversion on real exhibits, the text cache, the pages and the sitemap."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx
from mcp.server.mcpserver.exceptions import ToolError
from starlette.testclient import TestClient

from ticker_visibility.model import load_profile
from ticker_visibility.server import edgar_data
from ticker_visibility.server import filing_text as ft
from ticker_visibility.server.filing_index import FilingIndexCache
from ticker_visibility.server.mcp_server import ROBOTS_PATH, SITEMAP_PATH, build_server

HERE = Path(__file__).resolve().parent
PROFILE = HERE.parent / "company" / "hyft.yaml"
FIXTURES = HERE / "fixtures" / "exhibits"
BASE = "https://agent.example.com"
ACC = "0001193125-26-483128"
PR_URL = f"https://www.sec.gov/Archives/edgar/data/1715925/{ACC.replace('-', '')}/hyft-ex99_1.htm"
FILING = {
    "form": "6-K",
    "date": "2026-12-01",
    "accession": ACC,
    "index_url": f"https://www.sec.gov/Archives/edgar/data/1715925/{ACC.replace('-', '')}/{ACC}-index.htm",
    "form_explained": "Report of a foreign private issuer.",
    "period": None,
    "summary": "Form 6-K furnished 2026-12-01 containing: Press release (MindWalk Advances ...).",
    "documents": [
        {
            "seq": "1",
            "type": "6-K",
            "edgar_description": "6-K",
            "kind": "cover_page",
            "what": "Cover page",
            "title": None,
            "url": "https://www.sec.gov/x/cover.htm",
        },
        {
            "seq": "2",
            "type": "EX-99.1",
            "edgar_description": "EX-99.1",
            "kind": "press_release",
            "what": "Press release",
            "title": "MindWalk Advances Potential First-in-Class Autoimmune Candidate MIND-1416-197 Toward Efficacy Studies in Animal Models",
            "url": PR_URL,
        },
        {
            "seq": "3",
            "type": "EX-10.1",
            "edgar_description": "EX-10.1",
            "kind": "material_contract",
            "what": "Material contract",
            "title": "Deed",
            "url": "https://www.sec.gov/x/ex10.htm",
        },
    ],
}


@pytest.fixture(scope="module")
def profile():
    return load_profile(PROFILE)


def read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8", errors="replace")


# --- conversion ------------------------------------------------------------------------------


def test_press_release_converts_verbatim_without_markup():
    md = ft.html_to_markdown(read("press_release_2026-12-01.htm"))
    assert md.startswith("99.1\n\n## MindWalk Advances Potential First-in-Class Autoimmune Candidate MIND-1416-197")
    assert "AUSTIN, Texas, December 1, 2026" in md
    assert "today announced that it has manufactured and tested its first batch of MIND-1416-197" in md
    assert "“We now have a characterized molecule" in md  # entities decoded, quotes kept as filed
    assert "<" not in md and "&#" not in md and "&nbsp;" not in md
    assert "<DOCUMENT>" not in md and "<TYPE>" not in md and "hyft-ex99_1.htm" not in md  # SGML wrapper stripped
    assert "font-family" not in md and "Times New Roman" not in md


def test_shareholder_letter_keeps_its_table():
    md = ft.html_to_markdown(read("letter_2026-11-24.htm"))
    assert "## The Asset, the Problem It Solves, and the Next Twelve Months" in md
    assert "| MEASURE | SCALE | WHY IT IS HARD TO COPY |" in md
    assert "| Biological patterns | 660 million |" in md
    assert "Teva Pharmaceuticals Australia" in md


def test_certification_converts_with_numbered_clauses():
    md = ft.html_to_markdown(read("certifications_q1_fy2027.htm"))
    assert "## Certification of Interim Filings" in md
    assert "I, Jennifer Bath, Chief Executive Officer, MindWalk Holdings Corp., certify the following:" in md
    assert "National Instrument 52-109" in md


def test_financial_table_merges_currency_cells_drops_empty_columns_and_aligns_colspans():
    html = """<html><body><ix:header>hidden xbrl header</ix:header>
    <table>
      <tr style="visibility:collapse;"><td></td><td></td><td></td><td></td><td></td></tr>
      <tr><td>(in thousands)</td><td>Note</td><td colspan="2">July 31, 2026</td><td colspan="2">April 30, 2026</td></tr>
      <tr><td>Cash</td><td></td><td>$</td><td><ix:nonFraction name="ifrs-full:Cash">7,623</ix:nonFraction></td><td>$</td><td>11,348</td></tr>
      <tr><td>Accumulated deficit</td><td>8</td><td></td><td>(148,828</td><td>)</td><td>(142,743)</td></tr>
    </table>
    <p style="display:none">secret layout text</p>
    <script>alert(1)</script>
    </body></html>"""
    md = ft.html_to_markdown(html)
    assert "hidden xbrl header" not in md and "secret layout text" not in md and "alert" not in md
    assert "| (in thousands) | Note | July 31, 2026 | April 30, 2026 |" in md
    assert "| Cash |  | $7,623 | $11,348 |" in md
    assert "| Accumulated deficit | 8 | (148,828) | (142,743) |" in md


def test_headings_lists_and_breaks():
    html = "<html><body><h1>Title</h1><p><b>Short bold line</b></p><p><b>Bold</b> and plain</p><ul><li>one</li><li>two</li></ul><p>a<br/>b</p></body></html>"
    md = ft.html_to_markdown(html)
    assert md.rstrip("\n").split("\n\n") == ["## Title", "## Short bold line", "Bold and plain", "- one", "- two", "a", "b"]


def test_html_without_wrapper_and_empty_document():
    assert ft.html_to_markdown("<p>Just text</p>") == "Just text\n"
    assert ft.html_to_markdown("") == "\n"


# --- addresses and page rendering ----------------------------------------------------------


def test_text_paths_and_mirrored_kinds():
    assert ft.document_slug(PR_URL) == "hyft-ex99_1"
    assert ft.text_path(ACC, PR_URL) == f"/filings/{ACC}/hyft-ex99_1.md"
    assert ft.is_mirrored(FILING["documents"][1])
    assert not ft.is_mirrored(FILING["documents"][0]) and not ft.is_mirrored(FILING["documents"][2])
    assert not ft.is_mirrored({"kind": "press_release", "url": "https://www.sec.gov/x/file.pdf"})
    rows = ft.with_text_urls([FILING, {"error": "down"}], BASE)
    assert rows[0]["documents"][1]["text_url"] == f"{BASE}/filings/{ACC}/hyft-ex99_1.md"
    assert "text_url" not in rows[0]["documents"][0] and rows[1] == {"error": "down"}
    assert "text_url" not in FILING["documents"][1]  # input untouched


def test_document_page_names_its_source(profile):
    page = ft.render_document_markdown(FILING, FILING["documents"][1], "Body text.\n", profile, BASE)
    assert page.startswith("# MindWalk Advances Potential First-in-Class Autoimmune Candidate")
    assert "MindWalk Holdings Corp. (Nasdaq: HYFT), Form 6-K furnished 2026-12-01, document EX-99.1: Press release." in page
    assert f"Source document on EDGAR: {PR_URL}" in page and f"All filings explained: {BASE}/filings.md" in page
    assert page.rstrip().endswith("---\n\nBody text.")
    assert "—" not in page.split("---")[0]  # our own wording carries no em dash
    cut = ft.render_document_markdown(FILING, FILING["documents"][1], "x", profile, BASE, truncated_at=12_000_000)
    assert "cut at 12 MB" in cut


# --- the cache -----------------------------------------------------------------------------


class _Index:
    """Stands in for FilingIndexCache: one known filing."""

    since = "2021-12-06"

    def __init__(self, filing=FILING):
        self._filing = filing

    def find(self, accession):
        return self._filing if accession == self._filing["accession"] else None

    def get(self, limit=400, form=None):
        return [self._filing]


@respx.mock
def test_cache_fetches_once_and_persists_to_disk(tmp_path, profile):
    route = respx.get(PR_URL).mock(return_value=httpx.Response(200, text=read("press_release_2026-12-01.htm")))
    cache = ft.ExhibitTextCache(_Index(), profile, BASE, store=tmp_path, pause=0)
    page = cache.get(ACC, "hyft-ex99_1")
    assert page and "today announced that it has manufactured" in page
    assert cache.get(ACC, "hyft-ex99_1") == page and route.call_count == 1
    assert (tmp_path / ACC / "hyft-ex99_1.md").read_text(encoding="utf-8") == page
    fresh = ft.ExhibitTextCache(_Index(), profile, BASE, store=tmp_path, pause=0)
    assert fresh.get(ACC, "hyft-ex99_1") == page and route.call_count == 1  # served from the store


def test_cache_refuses_what_it_does_not_serve(profile):
    cache = ft.ExhibitTextCache(_Index(), profile, BASE, pause=0)
    assert cache.get(ACC, "cover") is None  # cover page is not mirrored
    assert cache.get(ACC, "ex10") is None  # contracts are linked, not mirrored
    assert cache.get("0000000000-00-000000", "hyft-ex99_1") is None  # unknown filing
    assert cache.get("../etc", "passwd") is None and cache.get(ACC, "a/b") is None  # malformed addresses
    assert cache.locate(ACC, "hyft-ex99_1")[1]["type"] == "EX-99.1"
    pending = _Index({**FILING, "pending": True, "documents": []})
    assert ft.ExhibitTextCache(pending, profile, BASE, pause=0).get(ACC, "hyft-ex99_1") is None


def test_cache_pages_and_sitemap(profile):
    cache = ft.ExhibitTextCache(_Index(), profile, BASE, pause=0)
    assert cache.pages() == [(f"/filings/{ACC}/hyft-ex99_1.md", "2026-12-01")]
    xml = ft.render_sitemap(BASE, ["/facts.md"], cache.pages())
    assert xml.startswith('<?xml version="1.0" encoding="UTF-8"?>')
    assert f"<loc>{BASE}/facts.md</loc>" in xml and f"<loc>{BASE}/filings/{ACC}/hyft-ex99_1.md</loc><lastmod>2026-12-01</lastmod>" in xml
    assert ft.ExhibitTextCache(_Index(), profile, BASE, pause=0).peek(ACC, "hyft-ex99_1") is None  # nothing converted yet, no fetch


# --- the server -----------------------------------------------------------------------------


@pytest.fixture
def served(monkeypatch, tmp_path):
    monkeypatch.setenv("TV_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(edgar_data, "fetch_companyfacts", lambda cik: {"facts": {}})
    monkeypatch.setattr(edgar_data, "fetch_submissions", lambda cik: {"filings": {"recent": {}}})
    monkeypatch.setattr(FilingIndexCache, "get", lambda self, limit=10, form=None: [FILING][:limit])
    monkeypatch.setattr(FilingIndexCache, "find", lambda self, accession: FILING if accession == ACC else None)
    monkeypatch.setattr(ft.ExhibitTextCache, "_fetch", lambda self, url: (read("press_release_2026-12-01.htm"), None))
    server = build_server(PROFILE, BASE, ask_enabled=False, gated=True)
    with TestClient(server.streamable_http_app(host="0.0.0.0")) as client:
        yield server, client


def test_text_page_index_links_sitemap_and_robots(served):
    _, client = served
    page = client.get(f"/filings/{ACC}/hyft-ex99_1.md")
    assert page.status_code == 200 and page.headers["content-type"] == "text/markdown; charset=utf-8"
    assert "today announced that it has manufactured" in page.text and page.headers["access-control-allow-origin"] == "*"
    assert client.get(f"/filings/{ACC}/cover.md").status_code == 404
    assert client.get(f"/filings/{ACC}/hyft-ex99_1.txt").status_code == 404
    assert client.get("/filings/not-an-accession/hyft-ex99_1.md").status_code == 404
    md = client.get("/filings.md").text
    assert f"| text {BASE}/filings/{ACC}/hyft-ex99_1.md | EDGAR {PR_URL}" in md
    assert "Every filing on EDGAR since 20" in md and "filing_text" in md
    js = client.get("/filings.json").json()
    assert js[0]["documents"][1]["text_url"] == f"{BASE}/filings/{ACC}/hyft-ex99_1.md" and "text_url" not in js[0]["documents"][0]
    sitemap = client.get(SITEMAP_PATH)
    assert sitemap.status_code == 200 and sitemap.headers["content-type"].startswith("application/xml")
    assert f"{BASE}/filings/{ACC}/hyft-ex99_1.md" in sitemap.text and f"{BASE}/filings.md" in sitemap.text
    robots = client.get(ROBOTS_PATH)
    assert robots.status_code == 200 and f"Sitemap: {BASE}/sitemap.xml" in robots.text
    assert "/filings/" in client.get("/").text and "sitemap.xml" in client.get("/").text


async def test_filing_text_tool_and_index_tool_carry_text(served):
    server, _ = served
    tools = {t.name for t in await server.list_tools()}
    assert {"filing_index", "filing_text"} <= tools
    idx = (await server.call_tool("filing_index", {"limit": 5})).structured_content["result"]
    assert idx[0]["documents"][1]["text_url"].endswith("/hyft-ex99_1.md")
    got = json.loads((await server.call_tool("filing_text", {"accession": ACC, "document": "hyft-ex99_1.md"})).content[0].text)
    assert got["type"] == "EX-99.1" and got["source_url"] == PR_URL and "MIND-1416-197" in got["markdown"]
    with pytest.raises(ToolError, match="no such document is served"):
        await server.call_tool("filing_text", {"accession": ACC, "document": "cover"})
    assert "filing_text" in (server.instructions or "")
