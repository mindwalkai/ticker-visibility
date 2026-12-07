"""Client tests against a mocked transport. No network."""

import json

import httpx
import pytest

from mindwalk_investor_facts import Document, InvestorFacts, InvestorFactsError, SearchHit
from mindwalk_investor_facts.client import parse_rpc_response

BASE = "https://agent.example.test"

FACTS = {"ticker": "HYFT", "legal_name": "MindWalk Holdings Corp.", "links": {"mcp_server": f"{BASE}/mcp"}}
FILINGS = [
    {
        "form": "6-K",
        "date": "2026-12-01",
        "accession": "0001193125-26-483128",
        "documents": [{"type": "EX-99.1", "kind": "press_release", "text_url": f"{BASE}/filings/0001193125-26-483128/hyft-ex99_1.md"}],
    }
]
SEARCH_RESULT = {
    "results": [
        {
            "id": "0001193125-26-483128/hyft-ex99_1",
            "title": "Example press release",
            "url": f"{BASE}/filings/0001193125-26-483128/hyft-ex99_1.md",
            "snippet": "...example...",
            "metadata": {"kind": "press_release", "form": "6-K"},
        }
    ]
}


def sse(message: dict) -> httpx.Response:
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=f"event: message\ndata: {json.dumps(message)}\n\n")


def tool_reply(request_id: int, payload) -> httpx.Response:
    return sse({"jsonrpc": "2.0", "id": request_id, "result": {"content": [{"type": "text", "text": json.dumps(payload)}], "isError": False}})


def handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/facts.json":
        return httpx.Response(200, json=FACTS)
    if path == "/filings.json":
        assert request.url.params.get("form") == "6-K"
        assert request.url.params.get("limit") == "5"
        return httpx.Response(200, json=FILINGS)
    if path == "/filings/0001193125-26-483128/hyft-ex99_1.md":
        return httpx.Response(200, headers={"content-type": "text/markdown"}, text="# Example\n\nBody as filed.")
    if path.startswith("/filings/"):
        return httpx.Response(404)
    if path == "/mcp":
        body = json.loads(request.content)
        assert request.headers["accept"] == "application/json, text/event-stream"
        assert request.headers["user-agent"].startswith("mindwalk-investor-facts/")
        if body["method"] == "tools/list":
            return sse(
                {"jsonrpc": "2.0", "id": body["id"], "result": {"tools": [{"name": "search", "title": "Search", "inputSchema": {"properties": {"query": {}}}}]}}
            )
        name = body["params"]["name"]
        args = body["params"]["arguments"]
        if name == "search":
            return tool_reply(body["id"], SEARCH_RESULT if args["query"] else {"error": "rate limited", "results": []})
        if name == "fetch":
            if args["id"] == "faq-1":
                return tool_reply(
                    body["id"],
                    {"id": "faq-1", "title": "Where is MindWalk listed?", "text": "Nasdaq, HYFT.", "url": f"{BASE}/facts.md", "metadata": {"kind": "faq"}},
                )
            return tool_reply(body["id"], {"error": "no such document"})
        if name == "describe":
            return tool_reply(body["id"], FACTS)
        if name == "filing_index":
            assert args == {"limit": 3, "form": None}
            return tool_reply(body["id"], FILINGS)
        if name == "broken":
            return sse({"jsonrpc": "2.0", "id": body["id"], "result": {"content": [{"type": "text", "text": "boom"}], "isError": True}})
        if name == "missing":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "error": {"code": -32602, "message": "Unknown tool: missing"}})
    return httpx.Response(500)


@pytest.fixture
def api():
    with InvestorFacts(base_url=BASE, transport=httpx.MockTransport(handler)) as client:
        yield client


def test_facts_reads_the_json_page(api):
    assert api.facts()["ticker"] == "HYFT"


def test_filings_passes_limit_and_form_as_query_parameters(api):
    filings = api.filings(limit=5, form="6-K")
    assert filings[0]["accession"] == "0001193125-26-483128"


def test_document_returns_markdown_and_accepts_md_suffix(api):
    assert api.document("0001193125-26-483128", "hyft-ex99_1.md").startswith("# Example")


def test_document_missing_raises_a_clear_error(api):
    with pytest.raises(InvestorFactsError, match="no such document"):
        api.document("0001193125-26-483128", "cover")


def test_tools_lists_advertised_tools(api):
    tools = api.tools()
    assert tools[0].name == "search" and "query" in tools[0].input_schema["properties"]


def test_search_returns_typed_hits(api):
    hits = api.search("example")
    assert hits == [
        SearchHit(
            "0001193125-26-483128/hyft-ex99_1",
            "Example press release",
            f"{BASE}/filings/0001193125-26-483128/hyft-ex99_1.md",
            "...example...",
            {"kind": "press_release", "form": "6-K"},
        )
    ]


def test_search_surfaces_the_server_error_field(api):
    with pytest.raises(InvestorFactsError, match="rate limited"):
        api.search("")


def test_fetch_returns_a_document(api):
    doc = api.fetch("faq-1")
    assert isinstance(doc, Document) and doc.text == "Nasdaq, HYFT." and doc.metadata["kind"] == "faq"


def test_fetch_unknown_id_raises(api):
    with pytest.raises(InvestorFactsError, match="no such document"):
        api.fetch("nope")


def test_describe_and_filing_index_go_over_mcp(api):
    assert api.describe()["legal_name"] == "MindWalk Holdings Corp."
    assert api.filing_index(limit=3)[0]["form"] == "6-K"


def test_tool_error_flag_raises(api):
    with pytest.raises(InvestorFactsError, match="boom"):
        api.call("broken")


def test_jsonrpc_error_raises_with_method_and_message(api):
    with pytest.raises(InvestorFactsError, match="tools/call: Unknown tool: missing"):
        api.call("missing")


def test_parse_rpc_response_handles_json_and_multi_event_streams():
    assert parse_rpc_response("application/json", '{"jsonrpc":"2.0","id":1,"result":{}}', 1) == {"jsonrpc": "2.0", "id": 1, "result": {}}
    stream = 'event: message\r\ndata: {"jsonrpc":"2.0","method":"notifications/progress"}\r\n\r\nevent: message\r\ndata: {"jsonrpc":"2.0","id":7,"result":{"ok":true}}\r\n\r\n'
    assert parse_rpc_response("text/event-stream; charset=utf-8", stream, 7)["result"] == {"ok": True}
    with pytest.raises(InvestorFactsError, match="empty event stream"):
        parse_rpc_response("text/event-stream", "", 1)


def test_base_url_trailing_slash_is_normalised():
    with InvestorFacts(base_url=BASE + "/", transport=httpx.MockTransport(handler)) as client:
        assert client.base_url == BASE
        assert client.facts()["ticker"] == "HYFT"
