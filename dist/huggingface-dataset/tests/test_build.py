"""Pure-function tests for the dataset builder. No network."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from build_dataset import coverage, filing_rows, served_documents, write_jsonl  # noqa: E402

FILINGS = [
    {
        "form": "6-K",
        "date": "2026-12-01",
        "accession": "0001193125-26-483128",
        "index_url": "https://www.sec.gov/Archives/edgar/data/1715925/000119312526483128/0001193125-26-483128-index.htm",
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
                "text_url": "https://agent.mindwalkai.com/filings/0001193125-26-483128/hyft-ex99_1.md",
            },
        ],
    },
    {"error": "EDGAR unreachable"},
    {"form": "SC 13G", "date": "2021-12-07", "accession": "0001157523-21-001482", "index_url": "https://www.sec.gov/y/index.htm", "documents": []},
]


def test_served_documents_keeps_only_pages_with_text_and_builds_fetch_ids():
    rows = served_documents(FILINGS)
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == "0001193125-26-483128/hyft-ex99_1"
    assert row["kind"] == "press_release"
    assert row["edgar_url"].endswith("hyft-ex99_1.htm")
    assert row["filing_date"] == "2026-12-01"


def test_filing_rows_drop_error_entries_and_keep_documents():
    rows = filing_rows(FILINGS)
    assert [r["accession"] for r in rows] == ["0001193125-26-483128", "0001157523-21-001482"]
    assert "documents" in rows[0]


def test_coverage_is_oldest_to_newest():
    assert coverage(FILINGS) == ("2021-12-07", "2026-12-01")
    assert coverage([]) == (None, None)


def test_write_jsonl_round_trips_unicode(tmp_path):
    path = tmp_path / "rows.jsonl"
    write_jsonl(path, [{"text": "HYFT® Technology powers ReefIQ™"}])
    assert json.loads(path.read_text(encoding="utf-8")) == {"text": "HYFT® Technology powers ReefIQ™"}


def test_served_documents_can_exclude_kinds():
    assert served_documents(FILINGS, frozenset({"press_release"})) == []
    assert len(served_documents(FILINGS, frozenset({"mdna"}))) == 1
