"""Fetcher tests against a mocked transport. No network."""

import asyncio
import json

import httpx
import pytest

from openbb_mindwalk import mindwalk_provider, utils
from openbb_mindwalk.models.company_facts import MindwalkCompanyFactsFetcher
from openbb_mindwalk.models.company_filings import MindwalkCompanyFilingsFetcher
from openbb_mindwalk.models.filed_document import MindwalkFiledDocumentFetcher
from openbb_mindwalk.models.filed_documents import MindwalkFiledDocumentsFetcher
from openbb_mindwalk.models.search import MindwalkSearchFetcher

BASE = "https://agent.example.test"

FACTS = {
    "ticker": "HYFT",
    "exchange": "Nasdaq",
    "legal_name": "MindWalk Holdings Corp.",
    "short_name": "MindWalk",
    "former_names": ["ImmunoPrecise Antibodies Ltd."],
    "one_liner": "is a Bio-Native AI company.",
    "description": "Its HYFT Technology powers ReefIQ and LensAI.",
    "identifiers": {"cik": "0001715925", "cusip": "602687105", "isin": "CA6026871054", "sic": "2834"},
    "classification": {"sector": "Healthcare", "industry": "Biotechnology"},
    "headquarters": {"city": "Austin", "region": "Texas", "country": "United States"},
    "incorporation_jurisdiction": "British Columbia, Canada",
    "founded": 1983,
    "employees": 77,
    "reporting": {"filer_type": "foreign_private_issuer", "fiscal_year_end": "04-30", "reporting_currency": "CAD", "periodic_forms": ["20-F", "6-K"]},
    "trading_currency": "USD",
    "products": [{"name": "HYFT Technology", "summary": "x"}],
    "executives": [{"name": "Jennifer Bath", "title": "President and Chief Executive Officer"}],
    "faq": [{"question": "Q", "answer": "A"}],
    "sources": {"legal_name": {"document": "Form 20-F", "url": "https://www.sec.gov/x"}},
    "links": {
        "website": "https://www.mindwalkai.com/",
        "investor_relations": "https://ir.mindwalkai.com/",
        "sec_filings": "https://www.sec.gov/y",
        "mcp_server": f"{BASE}/mcp",
    },
}

FILINGS = [
    {
        "form": "6-K",
        "date": "2026-12-01",
        "accession": "0001193125-26-483128",
        "index_url": "https://www.sec.gov/Archives/edgar/data/1715925/000119312526483128/0001193125-26-483128-index.htm",
        "form_explained": "Report of a foreign private issuer.",
        "period": None,
        "summary": "Form 6-K furnished 2026-12-01 containing: Press release (Example).",
        "documents": [
            {"seq": "1", "type": "6-K", "kind": "cover_page", "what": "Cover page", "title": None, "url": "https://www.sec.gov/x/cover.htm"},
            {
                "seq": "2",
                "type": "EX-99.1",
                "kind": "press_release",
                "what": "Press release",
                "title": "Example",
                "url": "https://www.sec.gov/x/hyft-ex99_1.htm",
                "text_url": f"{BASE}/filings/0001193125-26-483128/hyft-ex99_1.md",
            },
        ],
    },
    {"error": "EDGAR unreachable"},
]

SEARCH = {
    "results": [
        {
            "id": "0001193125-26-483128/hyft-ex99_1",
            "title": "Example",
            "url": f"{BASE}/filings/0001193125-26-483128/hyft-ex99_1.md",
            "snippet": "...x...",
            "metadata": {
                "kind": "press_release",
                "form": "6-K",
                "accession": "0001193125-26-483128",
                "date": "2026-12-01",
                "edgar_url": "https://www.sec.gov/x/hyft-ex99_1.htm",
            },
        }
    ]
}


def sse(payload) -> httpx.Response:
    message = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(payload)}], "isError": False}}
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=f"event: message\ndata: {json.dumps(message)}\n\n")


def handler(request: httpx.Request) -> httpx.Response:
    assert request.headers["user-agent"].startswith("openbb-mindwalk/")
    path = request.url.path
    if path == "/facts.json":
        return httpx.Response(200, json=FACTS)
    if path == "/filings.json":
        return httpx.Response(200, json=FILINGS)
    if path == "/filings/0001193125-26-483128/hyft-ex99_1.md":
        return httpx.Response(200, headers={"content-type": "text/markdown"}, text="# Example\n\nBody as filed.")
    if path == "/mcp":
        body = json.loads(request.content)
        assert body["params"]["name"] == "search"
        return sse(SEARCH if body["params"]["arguments"]["query"] else {"error": "rate limited", "results": []})
    return httpx.Response(404)


@pytest.fixture(autouse=True)
def mock_transport(monkeypatch):
    monkeypatch.setattr(utils, "_transport", httpx.MockTransport(handler))


def run(fetcher, **params):
    return asyncio.run(fetcher.fetch_data(params, {}))


def test_provider_registers_the_fetchers_without_credentials():
    assert mindwalk_provider.name == "mindwalk"
    assert mindwalk_provider.credentials == []
    assert set(mindwalk_provider.fetcher_dict) == {
        "CompanyFilings",
        "MindwalkCompanyFacts",
        "MindwalkFiledDocuments",
        "MindwalkFiledDocument",
        "MindwalkSearch",
    }


def test_company_facts_flattens_the_profile():
    (row,) = run(MindwalkCompanyFactsFetcher, base_url=BASE)
    assert row.ticker == "HYFT" and row.cik == "0001715925" and row.headquarters == "Austin, Texas, United States"
    assert row.description == "MindWalk Holdings Corp. is a Bio-Native AI company. Its HYFT Technology powers ReefIQ and LensAI."
    assert row.fiscal_year_end == "04-30" and row.periodic_forms == ["20-F", "6-K"]
    assert row.sources["legal_name"]["document"] == "Form 20-F"


def test_company_filings_one_row_per_filing_and_skips_errors():
    rows = run(MindwalkCompanyFilingsFetcher, base_url=BASE, form_type="6-K", limit=5)
    assert len(rows) == 1
    row = rows[0]
    assert row.filing_date.isoformat() == "2026-12-01" and row.report_type == "6-K"
    assert row.accession_number == "0001193125-26-483128" and row.document_count == 2 and row.text_document_count == 1
    assert row.report_url.endswith("-index.htm")


def test_company_filings_query_defaults_and_bounds():
    query = MindwalkCompanyFilingsFetcher.transform_query({})
    assert query.limit == 100 and query.base_url == utils.DEFAULT_BASE_URL
    with pytest.raises(ValueError):
        MindwalkCompanyFilingsFetcher.transform_query({"limit": 0})


def test_filed_documents_served_only_by_default_and_kind_filter():
    rows = run(MindwalkFiledDocumentsFetcher, base_url=BASE)
    assert [r.document for r in rows] == ["hyft-ex99_1"]
    assert rows[0].kind == "press_release" and rows[0].text_url.endswith(".md")
    everything = run(MindwalkFiledDocumentsFetcher, base_url=BASE, served_only=False)
    assert len(everything) == 2 and everything[0].document is None
    assert run(MindwalkFiledDocumentsFetcher, base_url=BASE, kind="mdna") == []


def test_filed_document_returns_the_text_with_provenance():
    (row,) = run(MindwalkFiledDocumentFetcher, base_url=BASE, accession_number="0001193125-26-483128", document="hyft-ex99_1.md")
    assert row.text.startswith("# Example") and row.characters == len(row.text)
    assert row.url == f"{BASE}/filings/0001193125-26-483128/hyft-ex99_1.md"


def test_filed_document_missing_raises_http_error():
    with pytest.raises(httpx.HTTPStatusError):
        run(MindwalkFiledDocumentFetcher, base_url=BASE, accession_number="0001193125-26-483128", document="cover")


def test_search_goes_over_mcp_and_flattens_metadata():
    (row,) = run(MindwalkSearchFetcher, base_url=BASE, query="example")
    assert row.id == "0001193125-26-483128/hyft-ex99_1" and row.kind == "press_release" and row.form == "6-K"
    assert row.edgar_url.endswith("hyft-ex99_1.htm") and row.date == "2026-12-01"


def test_search_surfaces_the_server_error():
    with pytest.raises(RuntimeError, match="rate limited"):
        run(MindwalkSearchFetcher, base_url=BASE, query="")


def test_parse_rpc_response_prefers_the_reply_with_an_id():
    stream = 'event: message\r\ndata: {"jsonrpc":"2.0","method":"notifications/progress"}\r\n\r\nevent: message\r\ndata: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}\r\n\r\n'
    assert utils.parse_rpc_response("text/event-stream", stream)["result"] == {"ok": True}
    assert utils.parse_rpc_response("application/json", '{"jsonrpc":"2.0","id":1,"result":{}}')["id"] == 1


def test_router_imports_and_names_five_commands():
    from openbb_mindwalk.mindwalk_router import router

    names = {route.path for route in router.api_router.routes}
    assert names == {"/facts", "/filings", "/documents", "/document", "/search"}
