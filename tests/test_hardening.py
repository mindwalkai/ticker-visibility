"""The limits added after the v10 code review: body caps, term caps, bounded caches, id validation, rate limits."""

from __future__ import annotations

import json

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from starlette.testclient import TestClient

from tests.test_distribution import ACC, BASE, FILING, PRESS_HTML, PROFILE, UA
from ticker_visibility.model import load_profile
from ticker_visibility.server import a2a, discovery, edgar_data, indexnow, mcp_server
from ticker_visibility.server import filing_text as ft
from ticker_visibility.server.filing_index import FilingIndexCache
from ticker_visibility.server.mcp_server import A2A_MAX_BODY_BYTES, A2A_PATH, _Memo, build_server
from ticker_visibility.server.search import MAX_TERMS, Corpus, query_terms
from ticker_visibility.server.telemetry import MAX_COUNTER_KEYS, RequestCounters

# --- a2a -----------------------------------------------------------------------------------------


def test_a2a_handle_survives_deeply_nested_json():
    body = ("[" * 100_000 + "]" * 100_000).encode()
    status, payload = a2a.handle(body, None)
    assert status == 400 and payload["error"]["code"] == a2a.PARSE_ERROR


def test_a2a_rejects_oversized_bodies(monkeypatch, tmp_path):
    monkeypatch.setenv("TV_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv(indexnow.KEY_ENV, raising=False)
    monkeypatch.setattr(edgar_data, "fetch_companyfacts", lambda cik: {"facts": {}})
    monkeypatch.setattr(edgar_data, "fetch_submissions", lambda cik: {"filings": {"recent": {}}})
    monkeypatch.setattr(FilingIndexCache, "get", lambda self, limit=10, form=None: [FILING][:limit])
    monkeypatch.setattr(ft.ExhibitTextCache, "_fetch", lambda self, url: (PRESS_HTML, None))
    server = build_server(PROFILE, BASE, ask_enabled=False, gated=True)
    with TestClient(server.streamable_http_app(host="0.0.0.0"), headers={"User-Agent": UA}) as client:
        big = b'{"jsonrpc": "2.0", "id": 1, "method": "message/send", "params": {"pad": "' + b"x" * A2A_MAX_BODY_BYTES + b'"}}'
        declared = client.post(A2A_PATH, content=big)
        assert declared.status_code == 413 and declared.json()["error"]["code"] == a2a.INVALID_REQUEST
        undeclared = client.post(A2A_PATH, content=iter([big[:40_000], big[40_000:]]))
        assert undeclared.status_code == 413
        small = client.post(A2A_PATH, json={"jsonrpc": "2.0", "id": 2, "method": "message/send", "params": {}})
        assert small.status_code == 200 and small.json()["error"]["code"] == a2a.INVALID_PARAMS


# --- search and fetch ----------------------------------------------------------------------------


def test_query_terms_are_distinct_and_capped():
    terms = query_terms(" ".join(f"word{i}" for i in range(50)) + " word0 word0")
    assert len(terms) == MAX_TERMS and terms[0] == "word0" and len(set(terms)) == MAX_TERMS


def test_fetch_validates_the_id_before_building_the_corpus(monkeypatch):
    profile = load_profile(PROFILE)
    calls: list[str] = []

    def filings():
        calls.append("filings")
        return [FILING]

    corpus = Corpus(profile, BASE, facts_md=lambda: "# facts", filings=filings, peek=lambda a, s: None, read=lambda a, s: "text", financials=dict, events=list)
    for bad in ("../../etc/passwd", "0001234567-26-000001/..", "x" * 500, "", "faq-99999", f"{ACC}/" + "a" * 81):
        assert "error" in corpus.fetch(bad)
    assert calls == []
    assert corpus.fetch(f"{ACC}/hyft-ex99_1")["text"] == "text" and calls == ["filings"]


def test_search_snippets_only_for_the_returned_results(monkeypatch):
    profile = load_profile(PROFILE)
    corpus = Corpus(
        profile,
        BASE,
        facts_md=lambda: "cash " * 10,
        filings=lambda: [FILING],
        peek=lambda a, s: "cash on hand",
        read=lambda a, s: None,
        financials=dict,
        events=list,
    )
    hits = corpus.search("cash", limit=1)
    assert len(hits) == 1 and hits[0]["snippet"]


async def test_search_and_fetch_share_a_rate_limit(monkeypatch, tmp_path):
    monkeypatch.setenv("TV_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv(indexnow.KEY_ENV, raising=False)
    monkeypatch.setattr(edgar_data, "fetch_companyfacts", lambda cik: {"facts": {}})
    monkeypatch.setattr(edgar_data, "fetch_submissions", lambda cik: {"filings": {"recent": {}}})
    monkeypatch.setattr(FilingIndexCache, "get", lambda self, limit=10, form=None: [FILING][:limit])
    monkeypatch.setattr(mcp_server, "RETRIEVAL_RATE_LIMIT_PER_MINUTE", 2)
    server = build_server(PROFILE, BASE, ask_enabled=False, gated=True)
    first = json.loads((await server.call_tool("search", {"query": "6-K"})).content[0].text)
    second = json.loads((await server.call_tool("fetch", {"id": "facts"})).content[0].text)
    assert "error" not in first and "error" not in second
    with pytest.raises(ToolError, match="rate limit"):
        await server.call_tool("search", {"query": "6-K"})


# --- telemetry -----------------------------------------------------------------------------------


def test_counter_tables_evict_one_off_keys_when_full():
    counters = RequestCounters(None)
    counters.record_page("/x", "regular-client")
    counters.record_page("/x", "regular-client")
    for i in range(MAX_COUNTER_KEYS + 20):
        counters.record_page("/x", f"prober-{i}")
    table = counters.snapshot()["by_page_user_agent"]
    assert len(table) <= MAX_COUNTER_KEYS and table["regular-client"] == 2 and "(other)" not in table


def test_counter_keys_are_cleaned():
    counters = RequestCounters(None)
    counters.record("tools/call", "x\n\x00" + "y" * 100, "ua\r\ninjected: yes")
    snap = counters.snapshot()
    assert all("\n" not in k for k in snap["by_tool"]) and all("\n" not in k for k in snap["by_user_agent"])
    assert all(len(k) <= 64 for k in snap["by_tool"])


# --- caches ---------------------------------------------------------------------------------------


def test_memory_text_cache_is_bounded(monkeypatch):
    monkeypatch.setattr(ft, "MAX_MEMORY_TEXTS", 3)
    cache = ft.ExhibitTextCache.__new__(ft.ExhibitTextCache)
    import threading

    cache._lock = threading.Lock()
    cache._store = None
    cache._texts = {}
    for i in range(5):
        cache._memoise((f"acc{i}", "doc"), f"page {i}")
    assert list(cache._texts) == [("acc2", "doc"), ("acc3", "doc"), ("acc4", "doc")]
    cache._memoise(("acc2", "doc"), "page 2 again")
    assert len(cache._texts) == 3 and cache._texts[("acc2", "doc")] == "page 2 again"


def test_memo_rebuilds_only_after_the_ttl(monkeypatch):
    builds: list[int] = []
    clock = [1000.0]
    monkeypatch.setattr(mcp_server.time, "monotonic", lambda: clock[0])
    memo = _Memo(lambda: builds.append(1) or len(builds), ttl=60)
    assert memo.get() == 1 and memo.get() == 1
    clock[0] += 61
    assert memo.get() == 2


def test_llms_full_cap_counts_bytes_not_characters(monkeypatch):
    profile = load_profile(PROFILE)
    monkeypatch.setattr(discovery, "LLMS_FULL_MAX_BYTES", 3000)
    page = "é" * 2000  # 2,000 characters, 4,000 bytes
    out = discovery.render_llms_full(profile, BASE, "# facts", "# filings", [("/filings/a/b.md", page)], [])
    assert page not in out and "/filings/a/b.md" in out


def test_dataset_page_cannot_close_its_own_script_tag():
    profile = load_profile(PROFILE)
    graph = discovery.render_dataset_jsonld(profile, BASE, "2021-01-01", "2026-01-01", 1)
    graph["@graph"][0]["description"] = "x </script><script>alert(1)</script>"
    html = discovery.render_dataset_html(profile, BASE, graph)
    head = html.split("</head>")[0]
    assert head.count("</script>") == 1 and r"<\/script>" in head


def test_dataset_page_names_the_favicon():
    profile = load_profile(PROFILE)
    graph = discovery.render_dataset_jsonld(profile, BASE, "2021-01-01", "2026-01-01", 1)
    head = discovery.render_dataset_html(profile, BASE, graph).split("</head>")[0]
    assert f'<link rel="icon" href="{BASE}/favicon.ico">' in head
    assert f'<link rel="apple-touch-icon" href="{BASE}/apple-touch-icon.png">' in head


# --- ownership files -----------------------------------------------------------------------------


def test_search_engine_verification_files_follow_the_env(monkeypatch, tmp_path):
    monkeypatch.setenv("TV_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv(indexnow.KEY_ENV, raising=False)
    monkeypatch.setattr(edgar_data, "fetch_companyfacts", lambda cik: {"facts": {}})
    monkeypatch.setattr(edgar_data, "fetch_submissions", lambda cik: {"filings": {"recent": {}}})
    monkeypatch.setattr(FilingIndexCache, "get", lambda self, limit=10, form=None: [])
    monkeypatch.setenv(mcp_server.GOOGLE_VERIFICATION_ENV, "google0123456789abcdef")
    monkeypatch.setenv(mcp_server.BING_VERIFICATION_ENV, "ABCDEF0123456789")
    monkeypatch.setenv(mcp_server.GLAMA_CLAIM_ENV, "glama_claim_abcdef123456")
    server = build_server(PROFILE, BASE, ask_enabled=False, gated=True)
    with TestClient(server.streamable_http_app(host="0.0.0.0")) as client:
        page = client.get("/google0123456789abcdef.html")
        assert page.status_code == 200 and page.text == "google-site-verification: google0123456789abcdef.html"
        xml = client.get("/BingSiteAuth.xml")
        assert xml.status_code == 200 and "<user>ABCDEF0123456789</user>" in xml.text and xml.headers["content-type"].startswith("application/xml")
        claim = client.get(mcp_server.GLAMA_CLAIM_PATH)
        assert claim.status_code == 200 and claim.json()["claim"] == "glama_claim_abcdef123456"  # served ahead of the MCP handler
    monkeypatch.setenv(mcp_server.GOOGLE_VERIFICATION_ENV, "../evil")
    monkeypatch.delenv(mcp_server.BING_VERIFICATION_ENV)
    server = build_server(PROFILE, BASE, ask_enabled=False, gated=True)
    with TestClient(server.streamable_http_app(host="0.0.0.0")) as client:
        assert client.get("/BingSiteAuth.xml").status_code == 404
        assert client.get("/../evil.html").status_code == 404
