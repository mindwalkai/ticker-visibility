"""The quarter-end pre-flight: is the new 6-K on EDGAR, what does it say, and which profile fields still describe the old quarter."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from tests.conftest import requires_gated
from ticker_visibility import preflight
from ticker_visibility.model import load_profile, profile_text
from ticker_visibility.preflight import Finding, build_report, find_quarter_filing, quarter_label, stale_items, text_mentions

PROFILE = Path(__file__).resolve().parents[1] / "company" / "hyft.yaml"
Q1_END = date(2026, 7, 31)
Q2_END = date(2026, 10, 31)


def _rewound_to_q1(profile):
    """A copy of the live profile dated back to the first quarter, the way it stood before the Q2 edits."""
    cs = profile.capital_structure
    return profile.model_copy(
        update={
            "capital_structure": cs.model_copy(
                update={
                    "shares_outstanding": [s for s in cs.shares_outstanding if s.as_of < Q2_END],
                    "dilutive_instruments": [d.model_copy(update={"as_of": Q1_END}) for d in cs.dilutive_instruments],
                    "fully_diluted": cs.fully_diluted.model_copy(update={"as_of": Q1_END}),
                    "repurchase_program": "No shares were repurchased in fiscal 2026, and none are reported in the first quarter of fiscal 2027.",
                }
            ),
            "data_corrections": [c.model_copy(update={"as_of": Q1_END}) for c in profile.data_corrections],
        }
    )


FILINGS = [
    {"form": "6-K", "filed": "2026-09-14", "report_date": "2026-07-31", "accession": "0001193125-26-390714", "kind": "interim"},
    {"form": "20-F", "filed": "2026-07-23", "report_date": "2026-04-30", "accession": "0001193125-26-312694", "kind": "annual"},
]
Q2_FILING = {"form": "6-K", "filed": "2026-12-15", "report_date": "2026-10-31", "accession": "0001193125-26-500000", "kind": "interim"}
Q2_PERIOD = {
    "period_end": "2026-10-31",
    "period_start": "2026-08-01",
    "currency": "CAD",
    "revenue": 4000000,
    "profit_loss": -5000000,
    "cash_and_cash_equivalents": 6000000,
    "total_assets": 16000000,
    "equity": 5000000,
    "form": "6-K",
    "filed": "2026-12-15",
    "fiscal_period": "Q2",
    "fiscal_year": 2027,
    "url": "https://www.sec.gov/Archives/edgar/data/1715925/000119312526500000/",
    "instance_url": "https://www.sec.gov/Archives/edgar/data/1715925/000119312526500000/hyft-20261031_htm.xml",
    "data_source": "filing XBRL instance document",
    "shares_outstanding": None,
    "comparative": {"period_end": "2025-10-31", "period_start": "2025-08-01", "currency": "CAD", "revenue": 3000000, "profit_loss": -4000000},
}


@pytest.fixture(scope="module")
def profile():
    return load_profile(PROFILE)


@pytest.fixture(scope="module")
def yaml_text():
    return profile_text(PROFILE)


def test_quarter_label_names_the_quarter_and_the_one_before():
    assert quarter_label(Q2_END, "04-30") == ("Q2", 2027, "second quarter", "first quarter")
    assert quarter_label(date(2027, 1, 31), "04-30") == ("Q3", 2027, "third quarter", "second quarter")
    assert quarter_label(date(2026, 7, 31), "04-30") == ("Q1", 2027, "first quarter", "fourth quarter")
    assert quarter_label(date(2026, 4, 30), "04-30") == ("FY", 2026, "fiscal year", "third quarter")


def test_find_quarter_filing_matches_the_report_date_only():
    assert find_quarter_filing(FILINGS, Q2_END) is None
    assert find_quarter_filing([Q2_FILING, *FILINGS], Q2_END) == Q2_FILING
    assert find_quarter_filing([Q2_FILING, *FILINGS], date(2026, 7, 31))["accession"] == "0001193125-26-390714"


@requires_gated
def test_stale_items_flag_every_profile_field_still_dated_to_the_old_quarter(profile):
    items = stale_items(_rewound_to_q1(profile), Q2_END)
    by_item = {f.item: f for f in items}
    assert by_item["shares_outstanding"].level == "todo" and "2026-10-13" in by_item["shares_outstanding"].detail
    for kind in ("options", "rsus", "warrants"):
        assert by_item[f"dilutive_instruments.{kind}"].level == "todo"
    assert by_item["fully_diluted"].level == "todo"
    assert by_item["repurchase_program"].level == "todo"  # its text still says first quarter
    corrections = [f for f in items if f.item.startswith("data_corrections.")]
    assert {f.item for f in corrections} >= {"data_corrections.Share repurchases", "data_corrections.Shares outstanding"}
    assert all(isinstance(f, Finding) for f in items)


@requires_gated
def test_stale_items_are_quiet_once_the_profile_is_dated_to_the_new_quarter(profile):
    cs = profile.capital_structure
    fresh = profile.model_copy(
        update={
            "capital_structure": cs.model_copy(
                update={
                    "shares_outstanding": [s.model_copy(update={"as_of": Q2_END}) for s in cs.shares_outstanding],
                    "dilutive_instruments": [d.model_copy(update={"as_of": Q2_END}) for d in cs.dilutive_instruments],
                    "fully_diluted": cs.fully_diluted.model_copy(update={"as_of": Q2_END}),
                    "repurchase_program": "Expired October 15, 2026 with no shares repurchased.",
                }
            ),
            "data_corrections": [c.model_copy(update={"as_of": Q2_END, "correct": "updated"}) for c in profile.data_corrections],
        }
    )
    assert [f for f in stale_items(fresh, Q2_END) if f.level == "todo"] == []


@requires_gated
def test_text_mentions_finds_lines_naming_the_previous_quarter(yaml_text):
    hits = text_mentions(yaml_text, ("first quarter",))
    assert hits and all("first quarter" in line.lower() for _, line in hits)
    assert text_mentions("nothing here", ("first quarter",)) == []


@requires_gated
def test_report_before_the_filing_says_so_and_still_lists_the_work(profile, yaml_text):
    report = build_report(_rewound_to_q1(profile), yaml_text, Q2_END, filing=None, period=None, statements_url=None)
    assert "not on EDGAR yet" in report and "Q2 FY2027" in report
    assert "flyctl deploy --app mindwalk-agent --remote-only --ha=false" in report
    assert "shares_outstanding" in report and "first quarter" in report
    assert "—" not in report  # Communications Bible: no em dashes anywhere we write


def test_report_after_the_filing_shows_the_figures_and_the_statements_link(profile, yaml_text):
    report = build_report(profile, yaml_text, Q2_END, filing=Q2_FILING, period=Q2_PERIOD, statements_url="https://www.sec.gov/x/hyft-ex99_2.htm")
    assert "0001193125-26-500000" in report and "filed 2026-12-15" in report
    assert "4,000,000" in report and "3,000,000" in report  # current and comparative revenue
    assert "https://www.sec.gov/x/hyft-ex99_2.htm" in report
    assert "not on EDGAR yet" not in report


INDEX_HTML = """
<table class="tableFile"><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
<tr><td>1</td><td>6-K</td><td><a href="/ix?doc=/Archives/edgar/data/1715925/000119312526390714/hyft-20260731.htm">hyft-20260731.htm &nbsp;&nbsp;iXBRL</a></td><td>6-K</td><td>201462</td></tr>
<tr><td>2</td><td>EX-99.1</td><td><a href="/Archives/edgar/data/1715925/000119312526390714/hyft-ex99_1.htm">hyft-ex99_1.htm</a></td><td>EX-99.1</td><td>658156</td></tr>
<tr><td>3</td><td>EX-99.2</td><td><a href="/ix?doc=/Archives/edgar/data/1715925/000119312526390714/hyft-ex99_2.htm">hyft-ex99_2.htm &nbsp;&nbsp;iXBRL</a></td><td>EX-99.2</td><td>2093069</td></tr>
</table>
"""


def test_statements_exhibit_is_the_inline_xbrl_exhibit_not_the_cover():
    assert preflight.statements_url(INDEX_HTML) == "https://www.sec.gov/Archives/edgar/data/1715925/000119312526390714/hyft-ex99_2.htm"
    assert preflight.statements_url("<table></table>", fallback="https://x/") == "https://x/"


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (date(2026, 12, 6), date(2026, 10, 31)),
        (date(2026, 10, 31), date(2026, 10, 31)),
        (date(2026, 10, 30), date(2026, 7, 31)),
        (date(2027, 2, 1), date(2027, 1, 31)),
        (date(2026, 5, 2), date(2026, 4, 30)),
    ],
)
def test_latest_quarter_end_follows_the_april_fiscal_year(today, expected):
    assert preflight.latest_quarter_end(today, "04-30") == expected
