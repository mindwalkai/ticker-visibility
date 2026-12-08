"""Exchange-rate conversion and the plain-language filing index, with every network call mocked."""

import time
from datetime import date

import httpx
import pytest
import respx

from ticker_visibility.server import filing_index as fi
from ticker_visibility.server import fx

NAMES = ("MindWalk Holdings Corp.", "MindWalk")


def _valet(rows):
    return {"observations": [{"d": d, "FXUSDCAD": {"v": str(v)}} for d, v in rows]}


@respx.mock
def test_latest_rate_reads_most_recent_observation():
    respx.get(fx.VALET_URL).mock(return_value=httpx.Response(200, json=_valet([("2026-12-04", 1.4213)])))
    assert fx.latest_rate() == fx.Rate(1.4213, "2026-12-04", "daily")


@respx.mock
def test_rate_on_falls_back_to_last_business_day():
    respx.get(fx.VALET_URL).mock(return_value=httpx.Response(200, json=_valet([("2026-07-30", 1.40), ("2026-07-31", 1.4029)])))
    rate = fx.rate_on(date(2026, 8, 2))  # a Sunday
    assert (rate.as_of, rate.cad_per_usd) == ("2026-07-31", 1.4029)


@respx.mock
def test_average_rate_is_the_mean_of_daily_rates():
    respx.get(fx.VALET_URL).mock(return_value=httpx.Response(200, json=_valet([("2026-05-01", 1.40), ("2026-05-04", 1.42)])))
    rate = fx.average_rate(date(2026, 5, 1), date(2026, 5, 4))
    assert (rate.cad_per_usd, rate.kind, rate.period) == (1.41, "average", "2026-05-01..2026-05-04")


@respx.mock
def test_empty_observations_raise():
    respx.get(fx.VALET_URL).mock(return_value=httpx.Response(200, json={"observations": []}))
    with pytest.raises(ValueError):
        fx.latest_rate()


def test_cad_to_usd_rounds_to_whole_dollars():
    rate = fx.Rate(1.25, "2026-01-01", "daily")
    assert fx.cad_to_usd(1_000_000, rate) == 800_000
    assert fx.cad_to_usd(None, rate) is None


def test_rate_cache_calls_loader_once():
    calls = []

    def loader():
        calls.append(1)
        return fx.Rate(1.4, "2026-12-04", "daily")

    cache = fx.RateCache()
    assert cache.get("k", loader) is cache.get("k", loader)
    assert len(calls) == 1


class _FixedRates(fx.RateCache):
    def on(self, day):
        return fx.Rate(1.40, day.isoformat(), "daily")

    def average(self, start, end):
        return fx.Rate(1.35, end.isoformat(), "average", f"{start}..{end}")

    def latest(self):
        return fx.Rate(1.42, "2026-12-04", "daily")


SUMMARY = {
    "currency": "CAD",
    "latest_annual": {
        "period_end": "2026-04-30",
        "period_start": "2025-05-01",
        "form": "20-F",
        "filed": "2026-07-23",
        "fiscal_period": "FY",
        "fiscal_year": 2026,
        "revenue": 13_500_000,
        "profit_loss": -10_800_000,
        "cash_and_cash_equivalents": 7_000_000,
        "total_assets": 42_000_000,
        "equity": 28_000_000,
        "url": "https://www.sec.gov/",
    },
    "latest_interim": None,
    "shares_outstanding": {"value": 46_711_866},
}


def test_add_usd_converts_flows_at_average_and_balances_at_period_end():
    out = fx.add_usd(SUMMARY, _FixedRates())
    annual = out["usd"]["latest_annual"]
    assert annual["revenue"] == 10_000_000
    assert annual["profit_loss"] == -8_000_000
    assert annual["cash_and_cash_equivalents"] == 5_000_000
    assert annual["rates"]["period_end"]["as_of"] == "2026-04-30"
    assert annual["rates"]["period_average"]["kind"] == "average"
    assert out["usd"]["latest_interim"] is None
    assert out["usd"]["latest_rate"]["cad_per_usd"] == 1.42
    assert out["usd"]["source_url"] == fx.VALET_URL
    assert "CAD" in out["currency_note"] and "USD" in out["currency_note"]


def test_add_usd_keeps_as_reported_figures_and_input_untouched():
    out = fx.add_usd(SUMMARY, _FixedRates())
    assert out["latest_annual"]["revenue"] == 13_500_000
    assert out["currency"] == "CAD"
    assert "usd" not in SUMMARY


def test_add_usd_leaves_usd_reporters_alone():
    out = fx.add_usd({"currency": "USD", "latest_annual": None}, _FixedRates())
    assert "usd" not in out and "currency_note" not in out


INDEX_HTML = """
<table class="tableFile" summary="Document Format Files">
<tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
<tr><td scope="row">1</td><td scope="row">6-K</td><td scope="row"><a href="/ix?doc=/Archives/edgar/data/1715925/000119312526390719/d12345d6k.htm">d12345d6k.htm</a></td><td scope="row">6-K</td><td scope="row">21000</td></tr>
<tr><td scope="row">2</td><td scope="row">EX-99.1</td><td scope="row"><a href="/Archives/edgar/data/1715925/000119312526390719/hyft-ex99_1.htm">hyft-ex99_1.htm</a></td><td scope="row">EX-99.1</td><td scope="row">80000</td></tr>
<tr><td scope="row">3</td><td scope="row">GRAPHIC</td><td scope="row"><a href="/Archives/edgar/data/1715925/000119312526390719/g1.jpg">g1.jpg</a></td><td scope="row">GRAPHIC</td><td scope="row">5000</td></tr>
<tr><td scope="row">&nbsp;</td><td scope="row">Complete submission text file</td><td scope="row"><a href="/Archives/edgar/data/1715925/000119312526390719/0001193125-26-390719.txt">0001193125-26-390719.txt</a></td><td scope="row">&nbsp;</td><td scope="row">500000</td></tr>
</table>
"""
COVER = "UNITED STATES SECURITIES AND EXCHANGE COMMISSION Washington, D.C. 20549 FORM 6-K REPORT OF FOREIGN PRIVATE ISSUER Exhibit 99.1 Press release"
EARNINGS = (
    "EX-99.1 2 hyft-ex99_1.htm EX-99.1 99.1 MindWalk Reports 21% Revenue Growth in Fiscal First Quarter 2027 "
    "AUSTIN, Texas--(BUSINESS WIRE)--September 14, 2026--MindWalk Holdings Corp. (NASDAQ: HYFT) today announced "
    "financial results for the three months ended July 31, 2026."
)


def test_parse_index_reads_rows_and_strips_the_inline_xbrl_prefix():
    rows = fi.parse_index(INDEX_HTML)
    assert [r["type"] for r in rows] == ["6-K", "EX-99.1", "GRAPHIC", ""]
    assert rows[0]["url"] == "https://www.sec.gov/Archives/edgar/data/1715925/000119312526390719/d12345d6k.htm"
    assert rows[1]["filename"] == "hyft-ex99_1.htm"


def test_visible_text_drops_hidden_xbrl_header_scripts_and_entities():
    html = "<html><head><title>x</title></head><body><ix:header>hidden facts</ix:header><script>var a;</script><p>Hello&nbsp;world &amp; more</p></body></html>"
    assert fi.visible_text(html) == "Hello world & more"


@pytest.mark.parametrize(
    "row, opening, total, form, kind",
    [
        ({"type": "6-K", "description": "6-K", "filename": "d6k.htm"}, COVER, 1800, "6-K", "cover_page"),
        (
            {"type": "6-K", "description": "6-K", "filename": "hyft-20260731.htm"},
            "MINDWALK HOLDINGS CORP. CONDENSED INTERIM CONSOLIDATED FINANCIAL STATEMENTS For the three months ended July 31, 2026",
            90_000,
            "6-K",
            "interim_financial_statements",
        ),
        ({"type": "EX-99.1", "description": "EX-99.1", "filename": "hyft-ex99_1.htm"}, EARNINGS, 9000, "6-K", "earnings_release"),
        (
            {"type": "EX-99.2", "description": "EX-99.2", "filename": "hyft-ex99_2.htm"},
            "MANAGEMENT'S DISCUSSION AND ANALYSIS For the three months ended July 31, 2026",
            50_000,
            "6-K",
            "mdna",
        ),
        (
            {"type": "EX-99.3", "description": "EX-99.3", "filename": "hyft-ex99_3.htm"},
            "FORM 52-109F2 CERTIFICATION OF INTERIM FILINGS FULL CERTIFICATE",
            3000,
            "6-K",
            "certifications",
        ),
        (
            {"type": "EX-99.2", "description": "EX-99.2", "filename": "hyft-ex99_2.htm"},
            "MindWalk Holdings Corp. MANAGEMENT INFORMATION CIRCULAR October 16, 2026",
            90_000,
            "6-K",
            "circular",
        ),
        (
            {"type": "EX-99.1", "description": "EX-99.1", "filename": "x.htm"},
            "MindWalk Announces Voting Results from 2026 Annual General Meeting AUSTIN, Texas--(BUSINESS WIRE)--shareholders elected",
            4000,
            "6-K",
            "voting_results_release",
        ),
        (
            {"type": "EX-99.1", "description": "EX-99.1", "filename": "x.htm"},
            "MindWalk Announces Voting Results AUSTIN, Texas--(BUSINESS WIRE)--today announced the voting results; the report of voting results under National Instrument 51-102 is filed",
            4000,
            "6-K",
            "voting_results_release",
        ),
        (
            {"type": "EX-99.2", "description": "EX-99.2", "filename": "y.htm"},
            "MINDWALK HOLDINGS CORP. REPORT OF VOTING RESULTS National Instrument 51-102 section 11.3",
            2000,
            "6-K",
            "voting_results_report",
        ),
        (
            {"type": "EX-99.1", "description": "EX-99.1", "filename": "x.htm"},
            "ImmunoPrecise Regains Compliance with Nasdaq Minimum Bid Price Requirement AUSTIN, Texas - today announced",
            4000,
            "6-K",
            "listing_notice_release",
        ),
        (
            {"type": "EX-99.1", "description": "EX-99.1", "filename": "x.htm"},
            "MindWalk Appoints R. Scott Areglado as Chief Financial Officer AUSTIN, Texas - MindWalk Holdings Corp. today announced",
            4000,
            "6-K",
            "appointment_release",
        ),
        (
            {"type": "EX-10.1", "description": "Credit Agreement", "filename": "hyft-ex10_1.htm"},
            "SENIOR UNSECURED REVOLVING CREDIT AGREEMENT dated as of November 16, 2026",
            200_000,
            "6-K",
            "material_contract",
        ),
        ({"type": "20-F", "description": "20-F", "filename": "hyft-20260430.htm"}, "ANNUAL REPORT PURSUANT TO SECTION 13", 900_000, "20-F", "annual_report"),
        ({"type": "F-3/A", "description": "F-3/A", "filename": "d57244df3a.htm"}, "AMENDMENT NO. 1 TO FORM F-3", 300_000, "F-3/A", "shelf_registration"),
        ({"type": "EX-101.SCH", "description": "XBRL SCHEMA", "filename": "hyft.xsd"}, "", 0, "6-K", "xbrl"),
    ],
)
def test_classify_document(row, opening, total, form, kind):
    assert fi.classify_document(row, opening, total, form, NAMES)[0] == kind


def test_contract_title_skips_the_redaction_legend():
    """A redacted agreement is titled by its own heading, with the redaction noted, not by the Item 601 legend printed above it."""
    legend = (
        "EX-10.1 2 hyft-ex10_1.htm EX-10.1 Exhibit 10.1 CERTAIN IDENTIFIED INFORMATION HAS BEEN EXCLUDED FROM THIS EXHIBIT BECAUSE IT IS BOTH "
        "(I) NOT MATERIAL AND (II) THE TYPE OF INFORMATION THAT THE REGISTRANT TREATS AS PRIVATE OR CONFIDENTIAL. SUCH OMITTED INFORMATION IS "
        "INDICATED BY BRACKETS AND ASTERISKS ([***]). CERTAIN PERSONAL INFORMATION HAS ALSO BEEN REDACTED PURSUANT TO ITEM 601(a)(6) OF "
        "REGULATION S-K. SENIOR UNSECURED REVOLVING CREDIT AGREEMENT dated as of 16 November 2026 between MINDWALK HOLDINGS CORP. as Borrower "
        "and SANABIL CAYMAN LIMITED as Lender USD 30,000,000 Senior Unsecured Revolving Credit Facility TABLE OF CONTENTS"
    )
    kind, _, title = fi.classify_document({"type": "EX-10.1", "description": "EX-10.1", "filename": ""}, legend, 200000, "6-K", NAMES)
    assert kind == "material_contract"
    assert title.startswith("SENIOR UNSECURED REVOLVING CREDIT AGREEMENT dated as of 16 November 2026")
    assert title.endswith("... (portions redacted under Regulation S-K Item 601)")
    assert "EXCLUDED" not in title


def test_release_title_is_the_headline_and_contract_title_is_the_description():
    _, _, title = fi.classify_document({"type": "EX-99.1", "description": "", "filename": ""}, EARNINGS, 9000, "6-K", NAMES)
    assert title.startswith("MindWalk Reports 21% Revenue Growth")
    _, _, contract = fi.classify_document({"type": "EX-10.1", "description": "Credit Agreement", "filename": ""}, "x", 10, "6-K", NAMES)
    assert contract == "Credit Agreement"
    opening = "EX-10.1 2 hyft-ex10_1.htm EX-10.1 Exhibit 10.1 SENIOR UNSECURED REVOLVING CREDIT AGREEMENT dated as of November 16, 2026 among " + "x " * 80
    _, _, from_text = fi.classify_document({"type": "EX-10.1", "description": "EX-10.1", "filename": ""}, opening, 9000, "6-K", NAMES)
    assert from_text.startswith("SENIOR UNSECURED REVOLVING CREDIT AGREEMENT dated as of November 16, 2026") and from_text.endswith("...")


def test_summarize_filing_names_the_substance_not_the_cover():
    docs = [
        {"kind": "cover_page", "what": "cover", "title": None},
        {"kind": "earnings_release", "what": "Press release: quarterly or annual financial results", "title": "MindWalk Reports"},
        {"kind": "mdna", "what": "Management's discussion and analysis (MD&A)", "title": None},
    ]
    assert (
        fi.summarize_filing("6-K", "2026-09-14", docs)
        == "Form 6-K furnished 2026-09-14 containing: Press release (MindWalk Reports); Management's discussion and analysis (MD&A)."
    )
    assert fi.summarize_filing("EFFECT", "2026-07-30", []) == fi.FORM_PLAIN["EFFECT"]


@respx.mock
def test_fetch_filing_index_explains_a_6k_end_to_end():
    sub = {
        "filings": {
            "recent": {
                "form": ["SC 13G/A", "6-K"],
                "filingDate": ["2026-10-01", "2026-09-14"],
                "accessionNumber": ["0001193125-26-000001", "0001193125-26-390719"],
            }
        }
    }
    respx.get("https://data.sec.gov/submissions/CIK0001715925.json").mock(return_value=httpx.Response(200, json=sub))
    base = "https://www.sec.gov/Archives/edgar/data/1715925/000119312526390719/"
    respx.get(base + "0001193125-26-390719-index.htm").mock(return_value=httpx.Response(200, text=INDEX_HTML))
    respx.get(base + "d12345d6k.htm").mock(return_value=httpx.Response(200, text=f"<html><body>{COVER}</body></html>"))
    respx.get(base + "hyft-ex99_1.htm").mock(return_value=httpx.Response(200, text=f"<html><body>{EARNINGS}</body></html>"))

    rows = fi.fetch_filing_index("0001715925", limit=1, form="6-K", names=NAMES, pause=0)

    assert len(rows) == 1
    filing = rows[0]
    assert filing["period"] == "three months ended July 31, 2026"
    assert [d["kind"] for d in filing["documents"]] == ["cover_page", "earnings_release"]
    assert filing["documents"][1]["url"] == base + "hyft-ex99_1.htm"
    assert filing["summary"].startswith("Form 6-K furnished 2026-09-14 containing: Press release (MindWalk Reports 21%")
    assert filing["form_explained"] == fi.FORM_PLAIN["6-K"]


@respx.mock
def test_fetch_filing_index_reuses_known_filings_without_touching_edgar():
    sub = {"filings": {"recent": {"form": ["6-K"], "filingDate": ["2026-09-14"], "accessionNumber": ["0001193125-26-390719"]}}}
    respx.get("https://data.sec.gov/submissions/CIK0001715925.json").mock(return_value=httpx.Response(200, json=sub))
    known = {"0001193125-26-390719": {"accession": "0001193125-26-390719", "form": "6-K", "documents": []}}
    rows = fi.fetch_filing_index("0001715925", limit=5, known=known, pause=0)
    assert rows == [known["0001193125-26-390719"]]


def _feed(n: int, form: str = "6-K") -> list[dict[str, str]]:
    return [{"form": form, "date": f"2026-{12 - i // 28:02d}-{28 - i % 28:02d}", "accession": f"acc-{i:03d}"} for i in range(n)]


def test_filing_index_cache_reads_small_gaps_itself_and_survives_errors(monkeypatch):
    described: list[str] = []
    feeds = [_feed(1), _feed(1), None, _feed(2)]

    def fake_feed(client, cik):
        f = feeds.pop(0)
        if f is None:
            raise httpx.ConnectError("edgar down")
        return f

    def fake_describe(client, cik, form, filed, acc, names, pause):
        described.append(acc)
        return {"accession": acc, "form": form, "date": filed, "documents": []}

    monkeypatch.setattr(fi, "fetch_feed", fake_feed)
    monkeypatch.setattr(fi, "describe_filing", fake_describe)
    cache = fi.FilingIndexCache("1", ("X",), ttl=0, since="2021-01-01", pause=0)
    assert [r["accession"] for r in cache.get(5)] == ["acc-000"]
    assert [r["accession"] for r in cache.get(5)] == ["acc-000"]  # known filing reused, not described again
    assert [r["accession"] for r in cache.get(5)] == ["acc-000"]  # feed refresh failed: previous feed served
    assert [r["accession"] for r in cache.get(5)] == ["acc-000", "acc-001"]  # one new filing read on the spot
    assert described == ["acc-000", "acc-001"]


def test_filing_index_cache_reports_when_nothing_is_known(monkeypatch):
    def fake(*args):
        raise httpx.ConnectError("edgar down")

    monkeypatch.setattr(fi, "fetch_feed", fake)
    assert "error" in fi.FilingIndexCache("1", ("X",), since="2021-01-01").get(1)[0]


def test_filing_index_cache_crawls_a_backlog_in_the_background_and_answers_with_placeholders(monkeypatch):
    import threading

    started = threading.Event()
    release = threading.Event()

    def fake_describe(client, cik, form, filed, acc, names, pause):
        started.set()
        release.wait(5)
        return {"accession": acc, "form": form, "date": filed, "documents": []}

    monkeypatch.setattr(fi, "fetch_feed", lambda client, cik: _feed(6))
    monkeypatch.setattr(fi, "describe_filing", fake_describe)
    cache = fi.FilingIndexCache("1", ("X",), since="2021-01-01", pause=0)
    rows = cache.get(6)
    assert started.wait(5) and cache.crawling
    assert all(r["pending"] for r in rows) and rows[0]["summary"] == fi.PENDING_SUMMARY and rows[0]["index_url"].endswith("acc-000-index.htm")
    release.set()
    for _ in range(200):
        if not cache.crawling:
            break
        time.sleep(0.02)
    assert not cache.crawling
    assert all("pending" not in r for r in cache.get(6))


def test_filing_index_cache_window_and_disk_store(tmp_path, monkeypatch):
    feed = [
        {"form": "6-K", "date": "2026-11-17", "accession": "new"},
        {"form": "6-K", "date": "2020-01-15", "accession": "old"},
    ]
    monkeypatch.setattr(fi, "fetch_feed", lambda client, cik: feed)
    monkeypatch.setattr(
        fi, "describe_filing", lambda client, cik, form, filed, acc, names, pause: {"accession": acc, "form": form, "date": filed, "documents": []}
    )
    store = tmp_path / "filings"
    cache = fi.FilingIndexCache("1", ("X",), since="2021-12-06", store=store, pause=0)
    assert [r["accession"] for r in cache.get(10)] == ["new"]  # 2020 is outside the window
    assert cache.find("old") is None and cache.find("new")["accession"] == "new"
    assert (store / "new.json").is_file()
    again = fi.FilingIndexCache("1", ("X",), since="2021-12-06", store=store, pause=0)
    monkeypatch.setattr(fi, "describe_filing", lambda *a: (_ for _ in ()).throw(AssertionError("must come from the store")))
    assert again.get(10)[0]["accession"] == "new"


def test_history_start_and_select_feed():
    assert fi.history_start(date(2026, 12, 6)) == "2021-12-06"
    assert fi.history_start(date(2028, 2, 29)) == "2023-02-28"
    feed = _feed(3) + [{"form": "20-F", "date": "2026-07-23", "accession": "annual"}]
    assert [r["accession"] for r in fi.select_feed(feed, 2)] == ["acc-000", "acc-001"]
    assert [r["accession"] for r in fi.select_feed(feed, 10, form="20-f")] == ["annual"]
    assert fi.select_feed(feed, 10, since="2027-01-01") == []
