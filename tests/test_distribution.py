"""Release v10 surfaces: robots with crawler names, OpenAPI, Dataset markup, llms-full.txt, page counters, A2A,
the search and fetch pair, and IndexNow. No network: EDGAR and the index are faked."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from starlette.testclient import TestClient

from ticker_visibility.model import load_profile
from ticker_visibility.server import a2a, discovery, edgar_data, indexnow, mcp_server
from ticker_visibility.server import filing_text as ft
from ticker_visibility.server.filing_index import FilingIndexCache
from ticker_visibility.server.mcp_server import A2A_PATH, METRICS_PATH, ROBOTS_PATH, SITEMAP_PATH, build_server
from ticker_visibility.server.search import Corpus, tokens
from ticker_visibility.server.telemetry import RequestCounters, crawler_family

PROFILE = Path(__file__).resolve().parents[1] / "company" / "hyft.yaml"
BASE = "https://agent.example.com"
ACC = "0001193125-26-500001"
PR_URL = "https://www.sec.gov/Archives/edgar/data/1715925/000119312526500001/hyft-ex99_1.htm"
PRESS_HTML = (
    "<html><body><p><b>MindWalk Reports Progress on MIND-1416-197 Autoimmune Candidate</b></p>"
    "<p>AUSTIN, Texas, December 1, 2026 -- MindWalk Holdings Corp. (Nasdaq: HYFT) today announced that it has manufactured and tested "
    "its first batch of MIND-1416-197, a potential first-in-class autoimmune candidate.</p></body></html>"
)
FILING = {
    "form": "6-K",
    "date": "2026-12-01",
    "accession": ACC,
    "index_url": f"https://www.sec.gov/Archives/edgar/data/1715925/000119312526500001/{ACC}-index.htm",
    "form_explained": "Report of a foreign private issuer",
    "period": None,
    "summary": "Form 6-K of 2026-12-01: a press release",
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
            "title": "MindWalk Reports Progress on MIND-1416-197 Autoimmune Candidate",
            "url": PR_URL,
        },
    ],
}
UA = "Mozilla/5.0 (compatible; GPTBot/1.2; +https://openai.com/gptbot)"


@pytest.fixture(scope="module")
def profile():
    return load_profile(PROFILE)


@pytest.fixture
def served(monkeypatch, tmp_path):
    monkeypatch.setenv("TV_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv(indexnow.KEY_ENV, raising=False)
    monkeypatch.setattr(edgar_data, "fetch_companyfacts", lambda cik: {"facts": {}})
    monkeypatch.setattr(edgar_data, "fetch_submissions", lambda cik: {"filings": {"recent": {}}})
    monkeypatch.setattr(FilingIndexCache, "get", lambda self, limit=10, form=None: [FILING][:limit])
    monkeypatch.setattr(FilingIndexCache, "find", lambda self, accession: FILING if accession == ACC else None)
    monkeypatch.setattr(ft.ExhibitTextCache, "_fetch", lambda self, url: (PRESS_HTML, None))
    monkeypatch.setattr(mcp_server, "LLMS_FULL_CACHE_SECONDS", -1)  # rebuild on every read here; the ten-minute cache has its own test
    server = build_server(PROFILE, BASE, ask_enabled=False, gated=True)
    with TestClient(server.streamable_http_app(host="0.0.0.0"), headers={"User-Agent": UA}) as client:
        yield server, client


# --- robots, openapi, dataset, llms-full -----------------------------------------------------


def test_robots_names_the_ai_crawlers_and_signals_consent(served):
    _, client = served
    robots = client.get(ROBOTS_PATH)
    assert robots.status_code == 200
    for name in ("GPTBot", "ClaudeBot", "PerplexityBot", "Google-Extended", "bingbot", "Amazonbot", "CCBot"):
        assert f"User-agent: {name}" in robots.text
    assert robots.text.count("Allow: /") == 2 and "Disallow" not in robots.text
    assert f"Content-Signal: {discovery.CONTENT_SIGNAL}" in robots.text
    assert f"Sitemap: {BASE}/sitemap.xml" in robots.text and f"{BASE}/llms-full.txt" in robots.text


def test_openapi_describes_the_json_pages(served):
    _, client = served
    spec = client.get(discovery.OPENAPI_PATH)
    assert spec.status_code == 200 and spec.headers["content-type"].startswith("application/json")
    doc = spec.json()
    assert doc["openapi"] == "3.1.0" and doc["servers"] == [{"url": BASE}]
    assert doc["x-mcp"]["url"] == f"{BASE}/mcp"
    assert "/filings.json" in doc["paths"] and "/filings/{accession}/{document}" in doc["paths"] and "/facts.json" in doc["paths"]
    names = {p["name"] for p in doc["paths"]["/filings.json"]["get"]["parameters"]}
    assert names == {"limit", "form"}
    assert "price" not in json.dumps(doc).lower() or "No price data" in doc["info"]["description"]


def test_dataset_markup_as_page_and_as_jsonld(served, profile):
    _, client = served
    page = client.get(discovery.DATASET_PATH)
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert '<script type="application/ld+json">' in page.text and "<h1>" in page.text
    raw = client.get(discovery.DATASET_JSONLD_PATH)
    assert raw.headers["content-type"].startswith("application/ld+json")
    graph = raw.json()["@graph"]
    dataset, api = graph[0], graph[1]
    assert dataset["@type"] == "Dataset" and dataset["name"].startswith(profile.legal_name) and dataset["description"]
    assert dataset["temporalCoverage"].endswith("/2026-12-01") and dataset["dateModified"] == "2026-12-01" and dataset["size"] == "1 documents"
    assert {d["contentUrl"] for d in dataset["distribution"]} == {f"{BASE}/filings.json", f"{BASE}/sitemap.xml", f"{BASE}/llms-full.txt"}
    assert dataset["creator"]["tickerSymbol"] == profile.ticker and dataset["isAccessibleForFree"] is True
    assert api["@type"] == "WebAPI" and api["url"] == f"{BASE}/mcp" and api["documentation"] == f"{BASE}/openapi.json"


def test_llms_full_carries_facts_index_and_cached_documents(served, profile):
    _, client = served
    first = client.get(discovery.LLMS_FULL_PATH)
    assert first.status_code == 200 and first.headers["content-type"].startswith("text/plain")
    assert profile.legal_name in first.text and "## Key facts" in first.text and "Form 6-K" in first.text
    assert f"{BASE}/filings/{ACC}/hyft-ex99_1.md" in first.text  # not yet converted, listed as a further document
    assert "first batch of MIND-1416-197" not in first.text
    client.get(f"/filings/{ACC}/hyft-ex99_1.md")  # converts and caches it
    second = client.get(discovery.LLMS_FULL_PATH)
    assert "first batch of MIND-1416-197" in second.text and "# Further documents" not in second.text


def test_llms_full_respects_the_size_cap(profile, monkeypatch):
    monkeypatch.setattr(discovery, "LLMS_FULL_MAX_BYTES", 4000)
    big = "x" * 4000
    out = discovery.render_llms_full(
        profile, BASE, "facts", "index", [("/filings/a/one.md", big), ("/filings/a/two.md", "small page")], ["/filings/a/three.md"]
    )
    assert "small page" in out and big not in out
    assert f"- {BASE}/filings/a/one.md" in out and f"- {BASE}/filings/a/three.md" in out


def test_sitemap_lists_the_new_pages_and_root_points_at_them(served):
    _, client = served
    xml = client.get(SITEMAP_PATH).text
    for path in (discovery.LLMS_FULL_PATH, discovery.DATASET_PATH, "/filings.md", f"/filings/{ACC}/hyft-ex99_1.md"):
        assert f"<loc>{BASE}{path}</loc>" in xml
    root = client.get("/").text
    assert discovery.OPENAPI_PATH in root and discovery.DATASET_PATH in root and discovery.LLMS_FULL_PATH in root and A2A_PATH in root
    assert client.get("/.well-known/agent.json").json() == client.get("/.well-known/agent-card.json").json()


# --- counters ---------------------------------------------------------------------------------


def test_page_reads_are_counted_by_path_user_agent_and_crawler(served):
    _, client = served
    client.get(ROBOTS_PATH)
    client.get(f"/filings/{ACC}/hyft-ex99_1.md")
    client.get("/facts.md", headers={"User-Agent": "curl/8.0"})
    client.get("/healthz")
    snap = client.get(METRICS_PATH).json()
    assert snap["page_requests"] == 3
    assert snap["by_page"] == {ROBOTS_PATH: 1, "/filings/*": 1, "/facts.md": 1}
    assert snap["by_page_user_agent"][UA] == 2 and snap["by_page_user_agent"]["curl/8.0"] == 1
    assert snap["by_crawler"] == {"GPTBot": 2}
    assert "requests" in snap and "by_method" in snap  # the MCP counters are still there


def test_counters_persist_and_restore(tmp_path):
    first = RequestCounters(tmp_path)
    first.record("tools/list", None, "x/1")
    first.record_page("/facts.md", "ClaudeBot/1.0")
    first.snapshot()  # a metrics read does not write the file by itself
    assert RequestCounters(tmp_path).page_requests == 0
    first.flush()
    second = RequestCounters(tmp_path)
    assert second.started_at == first.started_at
    assert second.requests == 1 and second.page_requests == 1 and second.by_crawler == {"ClaudeBot": 1}
    assert second.by_page_user_agent == {"ClaudeBot/1.0": 1}
    (tmp_path / "counters.json").write_text("not json", encoding="utf-8")
    assert RequestCounters(tmp_path).requests == 0  # unreadable file is ignored, not fatal


def test_crawler_family_matches_known_tokens_only():
    assert crawler_family("Mozilla/5.0 AppleWebKit/537.36 (compatible; ClaudeBot/1.0; +claudebot@anthropic.com)") == "ClaudeBot"
    assert crawler_family("PerplexityBot/1.0") == "PerplexityBot"
    assert crawler_family("python-httpx/0.28") is None


# --- A2A ---------------------------------------------------------------------------------------


def _rpc(client: TestClient, text: str, rid: int = 1, **extra):
    message = {"role": "user", "parts": [{"kind": "text", "text": text}], "messageId": f"m{rid}", **extra}
    return client.post(A2A_PATH, json={"jsonrpc": "2.0", "id": rid, "method": "message/send", "params": {"message": message}})


def test_a2a_get_points_at_the_card_and_mcp(served):
    _, client = served
    got = client.get(A2A_PATH)
    assert got.status_code == 200 and got.json()["agentCard"] == f"{BASE}/.well-known/agent-card.json" and got.json()["mcp"] == f"{BASE}/mcp"


def test_a2a_message_send_routes_by_words(served, profile):
    _, client = served
    described = _rpc(client, "Tell me about this company").json()
    result = described["result"]
    assert described["id"] == 1 and result["kind"] == "message" and result["role"] == "agent" and result["messageId"]
    assert result["metadata"]["skill"] == "describe" and profile.legal_name in result["parts"][0]["text"]
    assert result["parts"][1]["kind"] == "data" and result["parts"][1]["data"]["ticker"] == profile.ticker

    filings = _rpc(client, "What are the latest SEC filings?", rid=2).json()["result"]
    assert (
        filings["metadata"]["skill"] == "filings" and ACC in json.dumps(filings["parts"][1]["data"]) and "6-K filed 2026-12-01" in filings["parts"][0]["text"]
    )

    events = _rpc(client, "When does the company report next?", rid=3, contextId="ctx-9").json()["result"]
    assert events["metadata"]["skill"] == "events" and events["contextId"] == "ctx-9" and isinstance(events["parts"][1]["data"], list)

    faq = profile.faq[0]
    asked = _rpc(client, faq.question, rid=4).json()["result"]
    assert asked["metadata"]["skill"] == "ask" and asked["parts"][0]["text"] == faq.answer

    forced = client.post(
        A2A_PATH,
        json={
            "jsonrpc": "2.0",
            "id": 5,
            "method": "message/send",
            "params": {"metadata": {"skill": "filings"}, "message": {"role": "user", "parts": [{"kind": "text", "text": "hello"}]}},
        },
    ).json()["result"]
    assert forced["metadata"]["skill"] == "filings"


def test_a2a_errors_follow_the_spec(served):
    _, client = served
    bad = client.post(A2A_PATH, content=b"{not json")
    assert bad.status_code == 400 and bad.json()["error"]["code"] == a2a.PARSE_ERROR
    invalid = client.post(A2A_PATH, json={"method": "message/send"})
    assert invalid.status_code == 400 and invalid.json()["error"]["code"] == a2a.INVALID_REQUEST
    unknown = client.post(A2A_PATH, json={"jsonrpc": "2.0", "id": 7, "method": "agent/doSomething"}).json()
    assert unknown["id"] == 7 and unknown["error"]["code"] == a2a.METHOD_NOT_FOUND
    stream = client.post(A2A_PATH, json={"jsonrpc": "2.0", "id": 8, "method": "message/stream", "params": {}}).json()
    assert stream["error"]["code"] == a2a.UNSUPPORTED_OPERATION
    task = client.post(A2A_PATH, json={"jsonrpc": "2.0", "id": 9, "method": "tasks/get", "params": {"id": "t1"}}).json()
    assert task["error"]["code"] == a2a.TASK_NOT_FOUND
    no_message = client.post(A2A_PATH, json={"jsonrpc": "2.0", "id": 10, "method": "message/send", "params": {}}).json()
    assert no_message["error"]["code"] == a2a.INVALID_PARAMS


# --- search and fetch ----------------------------------------------------------------------------


def test_tokens_drop_stop_words():
    assert tokens("What does the company do about MD&A?") == ["company", "do", "md"]


async def test_search_and_fetch_tools(served, profile):
    server, client = served
    tools = {t.name: t for t in await server.list_tools()}
    assert {"search", "fetch"} <= set(tools) and tools["search"].annotations.read_only_hint is True
    hits = json.loads((await server.call_tool("search", {"query": "MIND-1416-197 autoimmune"})).content[0].text)["results"]
    assert hits and hits[0]["id"] == f"{ACC}/hyft-ex99_1" and hits[0]["url"] == f"{BASE}/filings/{ACC}/hyft-ex99_1.md"
    assert hits[0]["metadata"]["kind"] == "press_release" and "title" in hits[0]
    faq_hits = json.loads((await server.call_tool("search", {"query": profile.faq[0].question})).content[0].text)["results"]
    assert faq_hits[0]["id"].startswith("faq-") and faq_hits[0]["title"] == profile.faq[0].question
    got = json.loads((await server.call_tool("fetch", {"id": f"{ACC}/hyft-ex99_1"})).content[0].text)
    assert got["id"] == f"{ACC}/hyft-ex99_1" and "first batch of MIND-1416-197" in got["text"] and got["metadata"]["edgar_url"] == PR_URL
    facts = json.loads((await server.call_tool("fetch", {"id": "facts"})).content[0].text)
    assert "## Key facts" in facts["text"] and facts["url"] == f"{BASE}/facts.md"
    for missing in ("nope", "../../etc/passwd"):
        with pytest.raises(ToolError, match="no such document"):
            await server.call_tool("fetch", {"id": missing})
    assert json.loads((await server.call_tool("search", {"query": "   "})).content[0].text)["results"] == []
    assert "search and fetch" in (server.instructions or "")


def test_corpus_searches_cached_text_only_but_fetch_reads(profile):
    reads: list[str] = []

    def read(acc: str, slug: str) -> str:
        reads.append(slug)
        return "full text with revolving credit facility"

    corpus = Corpus(
        profile, BASE, facts_md=lambda: "# facts", filings=lambda: [FILING], peek=lambda a, s: None, read=read, financials=lambda: {}, events=lambda: []
    )
    assert corpus.search("revolving credit facility") == [] and reads == []  # unread documents are not fetched to search them
    by_title = corpus.search("autoimmune candidate")
    assert by_title[0]["id"] == f"{ACC}/hyft-ex99_1" and reads == []
    assert corpus.fetch(f"{ACC}/hyft-ex99_1")["text"].startswith("full text") and reads == ["hyft-ex99_1"]
    assert corpus.search("6-K")[0]["id"] == f"filing-{ACC}"


# --- IndexNow ------------------------------------------------------------------------------------


def test_indexnow_key_from_env_validates_shape(monkeypatch):
    assert indexnow.key_from_env({}) is None
    assert indexnow.key_from_env({indexnow.KEY_ENV: "short"}) is None
    assert indexnow.key_from_env({indexnow.KEY_ENV: " a1b2c3d4e5f6 "}) == "a1b2c3d4e5f6"
    assert indexnow.key_path("a1b2c3d4e5f6") == "/a1b2c3d4e5f6.txt"


def test_indexnow_submits_each_url_once_and_persists(tmp_path):
    posts: list[dict] = []

    def post(**kwargs):
        posts.append(kwargs["json"])
        return httpx.Response(202, request=httpx.Request("POST", indexnow.ENDPOINT))

    first = indexnow.Submitter(BASE, "a1b2c3d4e5f6", tmp_path, post=post)
    sent = first.sync([f"{BASE}/facts.md", f"{BASE}/filings.md", f"{BASE}/facts.md", "https://elsewhere.example/x"])
    assert sent == [f"{BASE}/facts.md", f"{BASE}/filings.md"]
    assert posts[0]["host"] == "agent.example.com" and posts[0]["key"] == "a1b2c3d4e5f6" and posts[0]["keyLocation"] == f"{BASE}/a1b2c3d4e5f6.txt"
    assert first.sync([f"{BASE}/facts.md"]) == [] and len(posts) == 1
    second = indexnow.Submitter(BASE, "a1b2c3d4e5f6", tmp_path, post=post)
    assert second.sync([f"{BASE}/facts.md", f"{BASE}/new.md"]) == [f"{BASE}/new.md"]


def test_indexnow_failure_leaves_the_record_unchanged(tmp_path):
    def failing(**kwargs):
        return httpx.Response(403, text="key not found", request=httpx.Request("POST", indexnow.ENDPOINT))

    sub = indexnow.Submitter(BASE, "a1b2c3d4e5f6", tmp_path, post=failing)
    assert sub.sync([f"{BASE}/facts.md"]) == [] and sub.submitted == frozenset()

    def raising(**kwargs):
        raise httpx.ConnectError("down")

    assert indexnow.Submitter(BASE, "a1b2c3d4e5f6", None, post=raising).sync([f"{BASE}/facts.md"]) == []


def test_key_file_is_served_only_when_configured(monkeypatch, tmp_path):
    monkeypatch.setenv("TV_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(edgar_data, "fetch_companyfacts", lambda cik: {"facts": {}})
    monkeypatch.setattr(edgar_data, "fetch_submissions", lambda cik: {"filings": {"recent": {}}})
    monkeypatch.setattr(FilingIndexCache, "get", lambda self, limit=10, form=None: [])
    monkeypatch.setenv(indexnow.KEY_ENV, "a1b2c3d4e5f6")
    server = build_server(PROFILE, BASE, ask_enabled=False, gated=True)
    with TestClient(server.streamable_http_app(host="0.0.0.0")) as client:
        assert client.get("/a1b2c3d4e5f6.txt").text == "a1b2c3d4e5f6"
    monkeypatch.delenv(indexnow.KEY_ENV)
    server = build_server(PROFILE, BASE, ask_enabled=False, gated=True)
    with TestClient(server.streamable_http_app(host="0.0.0.0")) as client:
        assert client.get("/a1b2c3d4e5f6.txt").status_code == 404
