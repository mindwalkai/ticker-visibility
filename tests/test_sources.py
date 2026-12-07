from ticker_visibility.audit.sources import (
    _num,
    parse_alpaca_asset,
    parse_edgar_submissions,
    parse_stockanalysis,
    parse_yahoo_profile,
)

# Excerpts of real page text captured 2026-12-01, wrapped in minimal HTML.

SA_OVERVIEW = """<html><head><title>MindWalk Holdings (HYFT) Stock Price &amp; Overview</title></head><body>
<nav>Stock Exchanges By Country Comparison Tool Earnings Calendar Earnings Calls New By Industry Stock Lists</nav>
<div>0.7500 +0.0100 (1.35%)</div>
<table><tr><td>Market Cap</td><td>35.33M</td><td>-62.8%</td></tr><tr><td>Revenue (ttm)</td><td>11.57M</td></tr>
<tr><td>Shares Out</td><td>47.11M</td></tr><tr><td>PE Ratio</td><td>n/a</td></tr>
<tr><td>Volume</td><td>302,336</td></tr><tr><td>Open</td><td>0.7500</td></tr><tr><td>Previous Close</td><td>0.74</td></tr>
<tr><td>Est. Earnings</td><td>Dec 14, 2026</td></tr></table>
<p>About HYFT MindWalk Holdings Corp. operates as a bio-native AI company.</p></body></html>"""

SA_COMPANY = """<html><head><title>MindWalk Holdings Corp. (HYFT) Company Profile &amp; Overview</title></head><body>
<nav>Stock Exchanges By Country Comparison Tool Earnings Calendar Earnings Calls New By Industry Stock Lists</nav>
<h2>Company Description</h2><p class="[&amp;>p]:mb-5">MindWalk Holdings Corp. operates as a bio-native AI company. The company discovers and develops biologics through HYFT Technology and LensAI platform.</p>
<table><tr><td>Country</td><td>United States</td></tr><tr><td>Founded</td><td>1983</td></tr><tr><td>IPO Date</td><td>Jan 3, 2017</td></tr>
<tr><td>Industry</td><td>Biotechnology</td></tr><tr><td>Sector</td><td>Healthcare</td></tr><tr><td>Employees</td><td>77</td></tr><tr><td>CEO</td><td>Jennifer Bath</td></tr></table>
<h3>Contact Details</h3><p>Address: Industrious 823 Congress Ave, Suite 300 Austin, Texas 78701 United States</p><p>Phone 800 620 4187</p><p>Website mindwalkai.com</p>
<h3>Stock Details</h3><table><tr><td>Ticker Symbol</td><td>HYFT</td></tr><tr><td>Stock Exchange</td><td>NASDAQ</td></tr><tr><td>Fiscal Year</td><td>May - April</td></tr>
<tr><td>Reporting Currency</td><td>CAD</td></tr><tr><td>CIK Code</td><td>1715925</td></tr></table></body></html>"""

SA_STATS = "<html><body><table><tr><td>Average Volume (20 Days)</td><td>238,250</td></tr></table></body></html>"

YAHOO = """<html><head><title>MindWalk Holdings Corp. (HYFT) Company Profile &amp; Facts - Yahoo Finance</title></head><body>
<script>{"SectorCountsCaching":true}</script>
<div>MindWalk Holdings Corp. Industrious 823 Congress Ave Suite 300 Austin, TX 78701 United States 800 620 4187 https://www.mindwalkai.com</div>
<div>Sector: Healthcare Industry: Biotechnology Full Time Employees: 74</div>
<section>Key Executives Amounts are as of December 31, 2026. Currency in USD. Dr. Jennifer Bath President &amp; CEO 1.2M</section>
<section>Description MindWalk Holdings Corp. operates as a bio-native AI company. The company discovers and develops biologics.</section>
<section>Corporate Governance ...</section></body></html>"""

YAHOO_EMPTY = """<html><head><title>MindWalk Holdings Corp. (HYFT) Company Profile &amp; Facts - Yahoo Finance</title></head><body>
<section>Profile Information Not Available</section><section>Description Information Not Available Corporate Governance</section></body></html>"""


def test_num_parses_common_vendor_formats():
    assert _num("$0.72") == 0.72
    assert _num("238,250") == 238250
    assert _num("53.24M") == 53_240_000
    assert _num("1.2B") == 1_200_000_000
    assert _num("37.46 million") == 37_460_000
    assert _num("N/A") is None
    assert _num(None) is None


def test_stockanalysis_parses_identity_market_and_calendar_fields():
    p = parse_stockanalysis(SA_OVERVIEW, SA_COMPANY, SA_STATS)
    assert p["name"] == "MindWalk Holdings Corp."
    assert p["price"] == 0.75
    assert p["market_cap"] == 35_330_000
    assert p["shares_outstanding"] == 47_110_000
    assert p["avg_volume"] == 238_250
    assert p["day_volume"] == 302_336
    assert p["sector"] == "Healthcare"
    assert p["industry"] == "Biotechnology"
    assert p["employees"] == 77
    assert p["executives"] == ["Jennifer Bath"]
    assert p["country"] == "United States"
    assert p["headquarters"] == "Austin, Texas"
    assert p["website"] == "mindwalkai.com"
    assert p["reporting_currency"] == "CAD"
    assert p["next_earnings_date"] == "Dec 14, 2026"
    assert p["next_earnings_confirmed"] is False
    assert p["description"].startswith("MindWalk Holdings Corp. operates")


def test_stockanalysis_without_statistics_page_falls_back_gracefully():
    p = parse_stockanalysis(SA_OVERVIEW, SA_COMPANY)
    assert p["avg_volume"] is None
    assert p["day_volume"] == 302_336


def test_yahoo_populated_profile():
    p = parse_yahoo_profile(YAHOO)
    assert p["name"] == "MindWalk Holdings Corp."
    assert p["sector"] == "Healthcare"
    assert p["industry"] == "Biotechnology"
    assert p["employees"] == 74
    assert p["headquarters"] == "Austin, TX"
    assert p["country"] == "United States"
    assert "Jennifer Bath" in " ".join(p["executives"])
    assert p["description"].startswith("MindWalk Holdings Corp. operates")
    assert p["profile_unavailable"] is False


def test_yahoo_empty_profile_is_detected():
    p = parse_yahoo_profile(YAHOO_EMPTY)
    assert p["profile_unavailable"] is True
    assert p["description"] is None
    assert p["sector"] is None


def test_edgar_submissions_detects_foreign_private_issuer_and_maps_region_codes():
    data = {
        "name": "MindWalk Holdings Corp.",
        "sic": "2834",
        "sicDescription": "Pharmaceutical Preparations",
        "fiscalYearEnd": "0430",
        "stateOfIncorporation": "A1",
        "formerNames": [{"name": "ImmunoPrecise Antibodies Ltd."}],
        "addresses": {
            "business": {
                "city": "VICTORIA",
                "stateOrCountry": None,
                "isForeignLocation": 1,
                "foreignStateTerritory": "BRITISH COLUMBIA",
                "country": "British Columbia, Canada",
                "countryCode": "A1",
            }
        },
        "exchanges": ["Nasdaq"],
        "filings": {
            "recent": {
                "form": ["6-K", "6-K", "20-F", "F-3"],
                "filingDate": ["2026-11-24", "2026-11-18", "2026-07-23", "2026-07-10"],
                "accessionNumber": ["a", "b", "c", "d"],
                "primaryDocument": ["a.htm", "b.htm", "c.htm", "d.htm"],
            }
        },
    }
    parsed = parse_edgar_submissions(data)
    assert parsed["filer_type"] == "foreign_private_issuer"
    assert parsed["former_names"] == ["ImmunoPrecise Antibodies Ltd."]
    assert parsed["filings"][0]["form"] == "6-K"
    assert parsed["headquarters"] == "Victoria, British Columbia"
    assert parsed["country"] == "Canada"
    assert parsed["state_of_incorporation"] == "British Columbia"


def test_edgar_domestic_filer_with_us_state():
    data = {
        "addresses": {"business": {"city": "AUSTIN", "stateOrCountry": "TX"}},
        "filings": {
            "recent": {"form": ["10-Q", "8-K"], "filingDate": ["2026-11-01", "2026-10-01"], "accessionNumber": ["a", "b"], "primaryDocument": ["a", "b"]}
        },
    }
    parsed = parse_edgar_submissions(data)
    assert parsed["filer_type"] == "domestic"
    assert parsed["headquarters"] == "Austin, TX"
    assert parsed["country"] == "United States"


def test_alpaca_flags():
    parsed = parse_alpaca_asset(
        {
            "name": "X",
            "exchange": "NASDAQ",
            "tradable": True,
            "fractionable": False,
            "shortable": True,
            "easy_to_borrow": False,
            "marginable": True,
            "status": "active",
        }
    )
    assert parsed["broker_flags"] == {"tradable": True, "fractionable": False, "shortable": True, "easy_to_borrow": False, "marginable": True}
