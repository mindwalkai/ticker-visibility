"""Reading financial facts straight from a filing's XBRL instance document, for the periods the
company facts API has not processed yet."""

from __future__ import annotations

from datetime import date

import httpx
import pytest
import respx

from ticker_visibility.server import fx, xbrl_instance
from ticker_visibility.server.xbrl_instance import (
    Fact,
    fetch_filing_financials,
    find_instance_url,
    parse_instance,
    refresh_summary,
    shares_from_instance,
    summarize_instance,
    xbrl_filings,
)

XBRLI = 'xmlns:xbrli="http://www.xbrl.org/2003/instance"'
NS = (
    'xmlns:ifrs-full="https://xbrl.ifrs.org/taxonomy/2025-03-27/ifrs-full" xmlns:dei="http://xbrl.sec.gov/dei/2025" '
    'xmlns:iso4217="http://www.xbrl.org/2003/iso4217" xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:hyft="http://mindwalkai.com/20260731"'
)


def _context(cid: str, start: str | None = None, end: str | None = None, instant: str | None = None, member: str | None = None) -> str:
    seg = f'<xbrli:segment><xbrldi:explicitMember dimension="ifrs-full:SegmentsAxis">{member}</xbrldi:explicitMember></xbrli:segment>' if member else ""
    period = f"<xbrli:instant>{instant}</xbrli:instant>" if instant else f"<xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate>"
    return (
        f'<xbrli:context id="{cid}"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0001715925</xbrli:identifier>{seg}</xbrli:entity>'
        f"<xbrli:period>{period}</xbrli:period></xbrli:context>"
    )


def _fact(concept: str, ctx: str, value: str, unit: str | None = "U_CAD", decimals: str | None = "-3") -> str:
    attrs = f' contextRef="{ctx}"' + (f' unitRef="{unit}"' if unit else "") + (f' decimals="{decimals}"' if decimals else "")
    return f"<{concept}{attrs}>{value}</{concept}>"


def interim_instance() -> bytes:
    """A Q1 interim filing: three-month figures, prior-year comparatives, one segment-level revenue that must be ignored."""
    body = "".join(
        [
            _context("D_cur", "2026-05-01", "2026-07-31"),
            _context("D_prior", "2025-05-01", "2025-07-31"),
            _context("I_cur", instant="2026-07-31"),
            _context("I_fye", instant="2026-04-30"),
            _context("I_prior", instant="2025-07-31"),
            _context("D_seg", "2026-05-01", "2026-07-31", member="hyft:ServicesMember"),
            '<xbrli:unit id="U_CAD"><xbrli:measure>iso4217:CAD</xbrli:measure></xbrli:unit>',
            _fact("dei:DocumentType", "D_cur", "6-K", None, None),
            _fact("dei:DocumentPeriodEndDate", "D_cur", "2026-07-31", None, None),
            _fact("dei:DocumentFiscalPeriodFocus", "D_cur", "Q1", None, None),
            _fact("dei:DocumentFiscalYearFocus", "D_cur", "2026", None, None),
            _fact("dei:CurrentFiscalYearEndDate", "D_cur", "--04-30", None, None),
            _fact("ifrs-full:Revenue", "D_cur", "3834000"),
            _fact("ifrs-full:Revenue", "D_prior", "3161000"),
            _fact("ifrs-full:Revenue", "D_seg", "2000000"),
            _fact("ifrs-full:ProfitLoss", "D_cur", "-6085000"),
            _fact("ifrs-full:ProfitLoss", "D_cur", "-6100000", decimals="-5"),  # rounded mention in the text, less precise
            _fact("ifrs-full:ProfitLoss", "D_prior", "-2959000"),
            _fact("ifrs-full:Assets", "I_cur", "17323000"),
            _fact("ifrs-full:Assets", "I_fye", "21376000"),
            _fact("ifrs-full:Equity", "I_cur", "6911000"),
            _fact("ifrs-full:Equity", "I_prior", "20743000"),
            _fact("ifrs-full:CashAndCashEquivalents", "I_cur", "7751000"),
            _fact("ifrs-full:CashAndCashEquivalents", "I_prior", "5024000"),
        ]
    )
    return f'<?xml version="1.0" encoding="utf-8"?><xbrli:xbrl {XBRLI} {NS}>{body}</xbrli:xbrl>'.encode()


def annual_instance() -> bytes:
    """A 20-F: the current year, a restated prior-year comparative and the cover-page share count."""
    body = "".join(
        [
            _context("D_cur", "2025-05-01", "2026-04-30"),
            _context("D_prior", "2024-05-01", "2025-04-30"),
            _context("I_cur", instant="2026-04-30"),
            _context("I_prior", instant="2025-04-30"),
            '<xbrli:unit id="U_CAD"><xbrli:measure>iso4217:CAD</xbrli:measure></xbrli:unit>',
            '<xbrli:unit id="U_shares"><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unit>',
            _fact("dei:DocumentType", "D_cur", "20-F", None, None),
            _fact("dei:DocumentPeriodEndDate", "D_cur", "2026-04-30", None, None),
            _fact("dei:DocumentFiscalPeriodFocus", "D_cur", "FY", None, None),
            _fact("dei:CurrentFiscalYearEndDate", "D_cur", "--04-30", None, None),
            _fact("dei:EntityCommonStockSharesOutstanding", "I_cur", "46711866", "U_shares", "0"),
            _fact("ifrs-full:RevenueFromContractsWithCustomers", "D_cur", "15558000"),
            _fact("ifrs-full:RevenueFromContractsWithCustomers", "D_prior", "10626000"),
            _fact("ifrs-full:ProfitLoss", "D_cur", "-13949000"),
            _fact("ifrs-full:ProfitLoss", "D_prior", "-30234000"),
            _fact("ifrs-full:Assets", "I_cur", "21376000"),
            _fact("ifrs-full:Assets", "I_prior", "44441000"),
            _fact("ifrs-full:Equity", "I_cur", "11749000"),
            _fact("ifrs-full:Equity", "I_prior", "23626000"),
            _fact("ifrs-full:CashAndCashEquivalents", "I_cur", "11474000"),
            _fact("ifrs-full:CashAndCashEquivalents", "I_prior", "10791000"),
        ]
    )
    return f'<?xml version="1.0" encoding="utf-8"?><xbrli:xbrl {XBRLI} {NS}>{body}</xbrli:xbrl>'.encode()


def test_parse_instance_canonicalises_namespaces_units_and_dimensions():
    facts = parse_instance(interim_instance())
    revenue = [f for f in facts if f.concept == "ifrs-full:Revenue"]
    assert len(revenue) == 3 and sum(f.dimensional for f in revenue) == 1
    plain = next(f for f in revenue if f.start == "2026-05-01" and not f.dimensional)
    assert plain == Fact("ifrs-full:Revenue", "3834000", "CAD", "2026-05-01", "2026-07-31", False, False, "-3")
    assets = next(f for f in facts if f.concept == "ifrs-full:Assets" and f.end == "2026-07-31")
    assert assets.instant and assets.start is None
    assert next(f for f in facts if f.concept == "dei:DocumentType").value == "6-K"


def test_summarize_interim_picks_three_month_consolidated_figures_and_comparatives():
    facts = parse_instance(interim_instance())
    s = summarize_instance(
        facts, form="6-K", filed="2026-09-14", url="https://www.sec.gov/Archives/edgar/data/1715925/000119312526390714/", instance_url="https://x/i.xml"
    )
    assert s["period_end"] == "2026-07-31" and s["period_start"] == "2026-05-01"
    assert s["fiscal_period"] == "Q1" and s["fiscal_year"] == 2027  # year the fiscal year ends in, not the dei focus value
    assert s["revenue"] == 3834000 and s["profit_loss"] == -6085000  # most precise fact wins, segment fact ignored
    assert s["cash_and_cash_equivalents"] == 7751000 and s["total_assets"] == 17323000 and s["equity"] == 6911000
    assert s["currency"] == "CAD" and s["form"] == "6-K" and s["filed"] == "2026-09-14"
    assert s["data_source"] == xbrl_instance.INSTANCE_SOURCE and s["instance_url"] == "https://x/i.xml"
    comp = s["comparative"]
    assert comp["period_end"] == "2025-07-31" and comp["period_start"] == "2025-05-01"
    assert comp["revenue"] == 3161000 and comp["profit_loss"] == -2959000 and comp["equity"] == 20743000
    assert "total_assets" not in comp  # not presented at that date in this filing
    assert s["shares_outstanding"] is None


def test_summarize_annual_reads_restated_comparative_and_shares():
    facts = parse_instance(annual_instance())
    s = summarize_instance(facts, form="20-F", filed="2026-07-23", url="https://x/", instance_url="https://x/i.xml")
    assert s["fiscal_period"] == "FY" and s["fiscal_year"] == 2026 and s["period_start"] == "2025-05-01"
    assert s["revenue"] == 15558000 and s["profit_loss"] == -13949000 and s["total_assets"] == 21376000
    assert s["comparative"]["revenue"] == 10626000 and s["comparative"]["total_assets"] == 44441000
    assert s["comparative"]["note"].startswith("Prior-period comparative as presented in this filing")
    assert s["shares_outstanding"] == {"value": 46711866, "as_of": "2026-04-30", "form": "20-F", "filed": "2026-07-23"}
    assert shares_from_instance(facts, form="20-F", filed="2026-07-23")["value"] == 46711866


def test_summarize_returns_none_without_financial_facts():
    facts = parse_instance(
        f'<?xml version="1.0"?><xbrli:xbrl {XBRLI} {NS}>{_context("D", "2026-05-01", "2026-07-31")}{_fact("dei:DocumentType", "D", "6-K", None, None)}</xbrli:xbrl>'.encode()
    )
    assert summarize_instance(facts, form="6-K", filed="2026-09-14", url="https://x/", instance_url="https://x/i.xml") is None


INDEX_HTML = """
<table class="tableFile"><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
<tr><td>1</td><td>6-K</td><td><a href="/ix?doc=/Archives/edgar/data/1715925/000119312526390714/hyft-20260731.htm">hyft-20260731.htm</a></td><td>6-K</td><td>201462</td></tr>
<tr><td>3</td><td>EX-99.2</td><td><a href="/ix?doc=/Archives/edgar/data/1715925/000119312526390714/hyft-ex99_2.htm">hyft-ex99_2.htm</a></td><td>EX-99.2</td><td>2093069</td></tr>
<tr><td>8</td><td>XBRL TAXONOMY EXTENSION SCHEMA WITH EMBEDDED LINKBASES DOCUMENT</td><td><a href="/Archives/edgar/data/1715925/000119312526390714/hyft-20260731.xsd">hyft-20260731.xsd</a></td><td>EX-101.SCH</td><td>1399517</td></tr>
<tr><td>74</td><td>EXTRACTED XBRL INSTANCE DOCUMENT</td><td><a href="/Archives/edgar/data/1715925/000119312526390714/hyft-20260731_htm.xml">hyft-20260731_htm.xml</a></td><td>XML</td><td>3154097</td></tr>
</table>
"""


def test_find_instance_url_picks_the_extracted_instance_document():
    assert find_instance_url(INDEX_HTML) == "https://www.sec.gov/Archives/edgar/data/1715925/000119312526390714/hyft-20260731_htm.xml"
    assert find_instance_url("<table></table>") is None


SUBMISSIONS = {
    "filings": {
        "recent": {
            "form": ["6-K", "6-K", "20-F", "6-K", "S-8", "6-K"],
            "filingDate": ["2026-12-01", "2026-09-14", "2026-07-23", "2026-07-22", "2025-10-20", "2026-03-12"],
            "reportDate": ["2026-12-01", "2026-07-31", "2026-04-30", "2026-07-22", "", "2026-01-31"],
            "accessionNumber": [
                "0001193125-26-483128",
                "0001193125-26-390714",
                "0001193125-26-312694",
                "0001193125-26-312521",
                "0001062993-25-016198",
                "0001193125-26-103148",
            ],
            "isXBRL": [0, 1, 1, 0, 0, 1],
            "primaryDocument": ["pr.htm", "hyft-20260731.htm", "hyft-20260430.htm", "er.htm", "forms8.htm", "hyft-20260131.htm"],
        }
    }
}


def test_xbrl_filings_keeps_only_tagged_periodic_filings():
    rows = xbrl_filings(SUBMISSIONS)
    assert [r["accession"] for r in rows] == ["0001193125-26-390714", "0001193125-26-312694", "0001193125-26-103148"]
    assert rows[0] == {"form": "6-K", "filed": "2026-09-14", "report_date": "2026-07-31", "accession": "0001193125-26-390714", "kind": "interim"}
    assert rows[1]["kind"] == "annual"


COMPANYFACTS_SUMMARY = {
    "currency": "CAD",
    "fiscal_year_end": "04-30",
    "latest_annual": {
        "period_end": "2025-04-30",
        "form": "20-F",
        "filed": "2025-07-29",
        "fiscal_period": "FY",
        "fiscal_year": 2025,
        "url": "https://x/a25/",
        "revenue": 24520000,
        "period_start": "2024-05-01",
    },
    "latest_interim": {
        "period_end": "2026-01-31",
        "form": "6-K",
        "filed": "2026-03-12",
        "fiscal_period": "Q3",
        "fiscal_year": 2026,
        "url": "https://x/q3/",
        "revenue": 4158000,
        "period_start": "2025-11-01",
    },
    "shares_outstanding": {"value": 46711866, "as_of": "2026-04-30", "form": "20-F", "filed": "2026-07-23"},
    "note": "Figures as reported to the SEC in XBRL (company facts API).",
}


def _fake_fetch(calls: list[str]):
    def fetch(filing: dict) -> dict | None:
        calls.append(filing["accession"])
        if filing["kind"] == "annual":
            return summarize_instance(
                parse_instance(annual_instance()), form=filing["form"], filed=filing["filed"], url="https://x/a26/", instance_url="https://x/a26/i.xml"
            )
        return summarize_instance(
            parse_instance(interim_instance()), form=filing["form"], filed=filing["filed"], url="https://x/q1/", instance_url="https://x/q1/i.xml"
        )

    return fetch


def test_refresh_summary_replaces_only_periods_newer_than_the_api_has():
    calls: list[str] = []
    out = refresh_summary(COMPANYFACTS_SUMMARY, xbrl_filings(SUBMISSIONS), _fake_fetch(calls))
    assert sorted(calls) == ["0001193125-26-312694", "0001193125-26-390714"]  # the Q3 FY2026 6-K is already in the API, never fetched
    assert out["latest_annual"]["period_end"] == "2026-04-30" and out["latest_annual"]["revenue"] == 15558000
    assert out["latest_annual"]["data_source"] == xbrl_instance.INSTANCE_SOURCE
    assert out["latest_interim"]["period_end"] == "2026-07-31" and out["latest_interim"]["fiscal_year"] == 2027
    assert out["latest_annual"]["comparative"]["revenue"] == 10626000
    assert out["shares_outstanding"]["value"] == 46711866
    assert "shares_outstanding" not in out["latest_annual"]  # lifted to the top level
    assert xbrl_instance.INSTANCE_NOTE in out["note"]
    assert COMPANYFACTS_SUMMARY["latest_annual"]["period_end"] == "2025-04-30"  # input untouched


def test_refresh_summary_leaves_api_periods_alone_when_nothing_is_newer():
    calls: list[str] = []
    current = {
        **COMPANYFACTS_SUMMARY,
        "latest_annual": {**COMPANYFACTS_SUMMARY["latest_annual"], "period_end": "2026-04-30", "filed": "2026-07-23"},
        "latest_interim": {**COMPANYFACTS_SUMMARY["latest_interim"], "period_end": "2026-07-31", "filed": "2026-09-14"},
    }
    out = refresh_summary(current, xbrl_filings(SUBMISSIONS), _fake_fetch(calls))
    assert calls == []
    assert out["latest_annual"]["data_source"] == xbrl_instance.API_SOURCE and out["latest_interim"]["data_source"] == xbrl_instance.API_SOURCE
    assert xbrl_instance.INSTANCE_NOTE not in out["note"]


def test_refresh_summary_builds_from_nothing_when_the_api_has_no_facts():
    calls: list[str] = []
    out = refresh_summary(
        {"currency": None, "fiscal_year_end": None, "latest_annual": None, "latest_interim": None, "shares_outstanding": None, "note": "n"},
        xbrl_filings(SUBMISSIONS),
        _fake_fetch(calls),
    )
    assert out["currency"] == "CAD" and out["fiscal_year_end"] == "04-30"
    assert out["latest_annual"]["revenue"] == 15558000 and out["latest_interim"]["revenue"] == 3834000
    assert out["shares_outstanding"]["value"] == 46711866


def test_refresh_summary_survives_a_failed_fetch():
    out = refresh_summary(COMPANYFACTS_SUMMARY, xbrl_filings(SUBMISSIONS), lambda filing: None)
    assert out["latest_annual"]["period_end"] == "2025-04-30" and out["latest_interim"]["period_end"] == "2026-01-31"


@respx.mock
def test_fetch_filing_financials_reads_index_then_instance():
    base = "https://www.sec.gov/Archives/edgar/data/1715925/000119312526390714/"
    respx.get(base + "0001193125-26-390714-index.htm").mock(return_value=httpx.Response(200, text=INDEX_HTML))
    respx.get(base + "hyft-20260731_htm.xml").mock(return_value=httpx.Response(200, content=interim_instance()))
    with httpx.Client() as client:
        s = fetch_filing_financials(
            client, "1715925", {"form": "6-K", "filed": "2026-09-14", "report_date": "2026-07-31", "accession": "0001193125-26-390714", "kind": "interim"}
        )
    assert s["revenue"] == 3834000 and s["url"] == base and s["instance_url"] == base + "hyft-20260731_htm.xml"


@respx.mock
def test_fetch_filing_financials_returns_none_when_the_filing_has_no_instance():
    base = "https://www.sec.gov/Archives/edgar/data/1715925/000119312526483128/"
    respx.get(base + "0001193125-26-483128-index.htm").mock(return_value=httpx.Response(200, text="<table></table>"))
    with httpx.Client() as client:
        assert (
            fetch_filing_financials(
                client, "1715925", {"form": "6-K", "filed": "2026-12-01", "report_date": "2026-12-01", "accession": "0001193125-26-483128", "kind": "interim"}
            )
            is None
        )


@respx.mock
def test_fetch_filing_financials_refuses_oversized_instances(monkeypatch):
    monkeypatch.setattr(xbrl_instance, "MAX_INSTANCE_BYTES", 100)
    base = "https://www.sec.gov/Archives/edgar/data/1715925/000119312526390714/"
    respx.get(base + "0001193125-26-390714-index.htm").mock(return_value=httpx.Response(200, text=INDEX_HTML))
    respx.get(base + "hyft-20260731_htm.xml").mock(return_value=httpx.Response(200, content=interim_instance()))
    with httpx.Client() as client:
        assert (
            fetch_filing_financials(
                client, "1715925", {"form": "6-K", "filed": "2026-09-14", "report_date": "2026-07-31", "accession": "0001193125-26-390714", "kind": "interim"}
            )
            is None
        )


class _FlatRates(fx.RateCache):
    def on(self, day: date) -> fx.Rate:
        return fx.Rate(1.25, day, "daily", None)

    def average(self, start: date, end: date) -> fx.Rate:
        return fx.Rate(1.25, end, "average", f"{start}..{end}")

    def latest(self) -> fx.Rate:
        return fx.Rate(1.25, date(2026, 12, 4), "daily", None)


def test_usd_conversion_carries_the_comparative_and_source_fields():
    s = summarize_instance(parse_instance(annual_instance()), form="20-F", filed="2026-07-23", url="https://x/", instance_url="https://x/i.xml")
    usd = fx.convert_period(s, _FlatRates())
    assert usd["revenue"] == 12446400 and usd["comparative"]["revenue"] == 8500800
    assert usd["data_source"] == xbrl_instance.INSTANCE_SOURCE
    assert "rates" in usd["comparative"]


@pytest.mark.parametrize(
    ("period_end", "fye", "expected"),
    [("2026-07-31", "04-30", 2027), ("2026-04-30", "04-30", 2026), ("2026-01-31", "04-30", 2026), ("2026-12-31", "12-31", 2026), ("2026-03-31", "12-31", 2026)],
)
def test_fiscal_year_is_the_year_the_fiscal_year_ends_in(period_end, fye, expected):
    assert xbrl_instance.fiscal_year_for(period_end, fye) == expected
