"""Hardened scanner: per-domain headers, retries, PDF text, saved inputs, markdown recovery."""

from __future__ import annotations

import io
import json

import httpx
import respx
from pypdf import PdfWriter

from ticker_visibility.probe import sources as mod
from ticker_visibility.probe.sources import (
    ScanInput,
    fetch_text,
    headers_for,
    load_inputs,
    parse_markdown_report,
    render_sources_report,
)


def _client():
    return httpx.Client(timeout=5.0, follow_redirects=True)


def test_headers_depend_on_domain():
    assert headers_for("https://www.sec.gov/Archives/x.htm") is mod.SEC_HEADERS
    assert headers_for("https://en.wikipedia.org/wiki/X") is mod.WIKI_HEADERS
    assert "Mozilla" in headers_for("https://example.com/")["User-Agent"]


@respx.mock
def test_retries_on_503_then_succeeds():
    route = respx.get("https://flaky.test/page").mock(side_effect=[httpx.Response(503), httpx.Response(200, text="<p>MindWalk HYFT</p>")])
    with _client() as c:
        text, note = fetch_text(c, "https://flaky.test/page", sleep=lambda s: None)
    assert text == "MindWalk HYFT"
    assert note == "html"
    assert route.call_count == 2


@respx.mock
def test_gives_up_after_max_attempts_with_reason():
    respx.get("https://down.test/").mock(return_value=httpx.Response(503))
    with _client() as c:
        text, note = fetch_text(c, "https://down.test/", sleep=lambda s: None)
    assert text is None
    assert note == f"HTTP 503 after {mod.MAX_ATTEMPTS} attempts"


@respx.mock
def test_404_is_not_retried():
    route = respx.get("https://gone.test/").mock(return_value=httpx.Response(404))
    with _client() as c:
        text, note = fetch_text(c, "https://gone.test/", sleep=lambda s: None)
    assert text is None and note == "HTTP 404"
    assert route.call_count == 1


@respx.mock
def test_timeout_is_retried_and_reported():
    respx.get("https://slow.test/").mock(side_effect=httpx.ReadTimeout("slow"))
    with _client() as c:
        text, note = fetch_text(c, "https://slow.test/", sleep=lambda s: None)
    assert text is None
    assert note.startswith("timeout after")


@respx.mock
def test_pdf_content_is_parsed():
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    respx.get("https://deck.test/x.pdf").mock(return_value=httpx.Response(200, content=buf.getvalue(), headers={"content-type": "application/pdf"}))
    with _client() as c:
        text, note = fetch_text(c, "https://deck.test/x.pdf", sleep=lambda s: None)
    assert note == "pdf"
    assert text == ""


def test_scan_input_roundtrip(tmp_path):
    inputs = ScanInput("HYFT", ["p1", "p2"], ["IPA"], [{"url": "https://a.test", "title": "A", "cited": True, "prompts": [1, 2]}])
    path = tmp_path / "x-sources.json"
    path.write_text(inputs.to_json(), encoding="utf-8")
    loaded = load_inputs(path)
    assert loaded == inputs
    assert json.loads(path.read_text())["old_tickers"] == ["IPA"]


def test_markdown_report_recovers_urls_and_prompts():
    md = "\n".join(
        [
            "# Source scan: HYFT",
            "",
            "| Status | Domain | Title | Old-name hits | Current-name hits | Listed as source | Surfaced by prompts |",
            "|---|---|---|---|---|---|---|",
            "| stale | s.test | [Stale \\| deck](https://s.test/deck.pdf) | 1 | 0 |  | 2 |",
            "| current | c.test | [Current](https://c.test/a) | 0 | 44 | yes | 1, 3 |",
            "",
            "## Prompts",
            "",
            "1. first prompt",
            "2. second prompt",
            "",
        ]
    )
    inputs = parse_markdown_report(md)
    assert inputs.ticker == "HYFT"
    assert inputs.prompts == ["first prompt", "second prompt"]
    assert inputs.sources == [
        {"url": "https://s.test/deck.pdf", "title": "Stale | deck", "cited": False, "prompts": [2]},
        {"url": "https://c.test/a", "title": "Current", "cited": True, "prompts": [1, 3]},
    ]


def test_report_includes_note_column_and_named_count(tmp_path):
    from pathlib import Path

    from ticker_visibility.model import load_profile
    from ticker_visibility.probe.sources import SourceStatus

    profile = load_profile(Path(__file__).resolve().parents[1] / "company" / "hyft.yaml")
    statuses = [
        SourceStatus("https://u.test", "U", "u.test", "unreachable", 0, 0, (1,), False, "HTTP 403"),
        SourceStatus("https://b.test", "B", "b.test", "bridged", 2, 2, (1,), True, "html"),
    ]
    report = render_sources_report(profile, statuses, ["p1"])
    assert "| pages naming the company | 1 |" in report
    assert "HTTP 403" in report
