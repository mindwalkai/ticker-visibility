from pathlib import Path
from types import SimpleNamespace

import pytest

from ticker_visibility.model import load_profile
from ticker_visibility.probe.assistant import ProbeResult, Source, extract_sources
from ticker_visibility.probe.sources import _patterns, classify, collect_sources, render_sources_report

PROFILE = Path(__file__).resolve().parents[1] / "company" / "hyft.yaml"


@pytest.fixture(scope="module")
def profile():
    return load_profile(PROFILE)


def test_extract_sources_separates_cited_from_seen():
    content = [
        SimpleNamespace(type="web_search_tool_result", content=[
            SimpleNamespace(url="https://a.test/1", title="A1"),
            SimpleNamespace(url="https://a.test/2", title="A2"),
        ]),
        SimpleNamespace(type="text", text="x", citations=[SimpleNamespace(url="https://a.test/2", title="A2", cited_text="quote")]),
    ]
    sources = extract_sources(content)
    assert [(s.url, s.cited) for s in sources] == [("https://a.test/2", True), ("https://a.test/1", False)]
    assert sources[0].cited_text == "quote"


def test_extract_sources_ignores_search_error_objects():
    content = [SimpleNamespace(type="web_search_tool_result", content=SimpleNamespace(error_code="max_uses_exceeded"))]
    assert extract_sources(content) == ()


def test_classify_identity_states(profile):
    old_re, new_re = _patterns(profile, ["IPA"])
    assert classify("ImmunoPrecise Antibodies (NASDAQ: IPA) sells services", old_re, new_re)[0] == "stale"
    assert classify("MindWalk Holdings Corp., formerly ImmunoPrecise Antibodies, trades as HYFT", old_re, new_re)[0] == "bridged"
    assert classify("MindWalk (HYFT) is a bio-native AI company", old_re, new_re)[0] == "current"
    assert classify("Recursion and AbCellera lead the field", old_re, new_re)[0] == "neither"


def test_old_ticker_matches_whole_word_only(profile):
    old_re, _ = _patterns(profile, ["IPA"])
    assert not old_re.search("anticipate participation")
    assert old_re.search("ticker IPA on Nasdaq")


def test_collect_sources_merges_across_prompts_and_keeps_cited_flag():
    results = [
        ProbeResult("a", "p1", "", None, sources=(Source("https://x.test", "X", False),)),
        ProbeResult("a", "p2", "", None, sources=(Source("https://x.test", "X", True, "q"), Source("https://y.test", "Y", True))),
    ]
    merged = collect_sources(results)
    assert merged["https://x.test"][1] == [1, 2]
    assert merged["https://x.test"][0].cited is True
    assert merged["https://y.test"][1] == [2]


def test_sources_report_ranks_stale_first(profile):
    from ticker_visibility.probe.sources import SourceStatus

    statuses = [
        SourceStatus("https://c.test", "Current", "c.test", "current", 0, 3, (1,), True),
        SourceStatus("https://s.test", "Stale|pipe", "s.test", "stale", 4, 0, (1, 2), True),
    ]
    report = render_sources_report(profile, statuses, ["p1", "p2"])
    assert report.index("s.test") < report.index("c.test")
    assert "Stale\\|pipe" in report


def test_extract_sources_treats_urls_in_answer_text_as_cited():
    content = [
        SimpleNamespace(type="web_search_tool_result", content=[SimpleNamespace(url="https://a.test/page", title="A page")]),
        SimpleNamespace(type="text", text="Sources:\n- https://a.test/page.\n- https://b.test/x)", citations=None),
    ]
    sources = extract_sources(content)
    by_url = {s.url: s for s in sources}
    assert by_url["https://a.test/page"].cited is True
    assert by_url["https://a.test/page"].title == "A page"
    assert by_url["https://b.test/x"].cited is True
