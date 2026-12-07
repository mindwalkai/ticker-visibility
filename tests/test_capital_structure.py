"""Capital structure, registration statements and data corrections: profile content and how the surfaces render it."""

import json
from datetime import date
from pathlib import Path

import pytest

from tests.conftest import requires_gated
from ticker_visibility.model import load_profile
from ticker_visibility.render import render_all

pytestmark = requires_gated

PROFILE = Path(__file__).resolve().parents[1] / "company" / "hyft.yaml"
BASE = "https://agent.example.com"


@pytest.fixture(scope="module")
def profile():
    return load_profile(PROFILE)


@pytest.fixture(scope="module")
def surfaces(profile):
    return render_all(profile, BASE, today=date(2026, 12, 6))


def test_share_counts_are_dated_sourced_and_monotonic(profile):
    cs = profile.capital_structure
    counts = sorted(cs.shares_outstanding, key=lambda s: s.as_of)
    assert [s.shares for s in counts] == sorted(s.shares for s in counts)
    assert all(s.source is not None for s in counts)
    assert cs.latest_shares == counts[-1]
    assert cs.latest_shares.as_of <= date.today()


def test_fully_diluted_equals_shares_plus_instruments(profile):
    cs = profile.capital_structure
    at_quarter_end = next(s for s in cs.shares_outstanding if s.as_of == cs.fully_diluted.as_of)
    assert at_quarter_end.shares + sum(d.count for d in cs.dilutive_instruments) == cs.fully_diluted.shares
    assert {d.kind for d in cs.dilutive_instruments} == {"options", "rsus", "warrants"}


def test_holders_above_5_percent_are_above_5_percent(profile):
    assert all(h.percent > 5 for h in profile.capital_structure.holders_above_5_percent)


def test_current_shelf_is_effective_and_prior_one_superseded(profile):
    shelves = [r for r in profile.registrations if r.form == "F-3"]
    current = [r for r in shelves if r.status == "effective"]
    prior = [r for r in shelves if r.status == "superseded"]
    assert len(current) == 1 and len(prior) == 1
    assert current[0].effective is not None and current[0].effective > prior[0].filed
    assert {s.kind for s in current[0].supplements} <= {"at_the_market", "offering", "other"}
    assert all(s.date and s.amount for r in shelves for s in r.supplements)


def test_every_correction_cites_a_document(profile):
    for c in profile.data_corrections:
        assert c.source.url and c.correct and c.often_shown
    fields = {c.field for c in profile.data_corrections}
    assert {"Shares outstanding", "Currency of the financial statements", "Shelf registration", "CUSIP and ISIN"} <= fields


def test_facts_json_carries_the_new_blocks(profile, surfaces):
    facts = json.loads(surfaces["/facts.json"])
    assert facts["trading_currency"] == "USD"
    assert facts["capital_structure"]["fully_diluted"]["shares"] == profile.capital_structure.fully_diluted.shares
    assert facts["registrations"][0]["file_number"] == profile.registrations[0].file_number
    assert any(c["field"] == "Shelf registration" for c in facts["data_corrections"])


def test_facts_markdown_has_the_new_sections_and_no_em_dashes(profile, surfaces):
    md = surfaces["/facts.md"]
    for heading in ("## Share structure", "## Registration statements", "## Corrections to third-party data"):
        assert heading in md
    latest = profile.capital_structure.latest_shares
    assert f"| {latest.shares:,} | {latest.as_of.isoformat()} |" in md
    assert "Trading currency | USD (filings are in CAD)" in md
    assert f"declared effective {profile.registrations[0].effective.isoformat()}" in md
    assert "—" not in md
    assert profile.capital_structure.transfer_agent.split(",")[0] in md


def test_llms_txt_points_at_share_structure(surfaces):
    assert "share structure, registration statements, corrections to third-party data" in surfaces["/llms.txt"]


def test_no_price_targets_or_price_commentary_on_any_surface(surfaces):
    for body in surfaces.values():
        low = body.lower()
        assert "price target" not in low and "analyst" not in low
