from datetime import date, timedelta

from ticker_visibility.audit import SurfaceRecord, consolidate, evaluate_gates, overall_score
from ticker_visibility.audit.gates import prioritized_actions

# A date that stays in the future: the earnings-date gate fails on any past date, confirmed or not.
FUTURE_EARNINGS_DATE = (date.today() + timedelta(days=120)).strftime("%b %d, %Y")


def _rec(surface, **fields):
    return SurfaceRecord(surface, f"https://{surface}.test/", True, fields)


def _full_profile_fields(**overrides):
    base = {
        "name": "Example Corp",
        "description": "Example does things.",
        "sector": "Healthcare",
        "industry": "Biotechnology",
        "headquarters": "Austin, Texas",
        "country": "United States",
        "employees": 77,
        "executives": ["A. Person"],
        "next_earnings_date": FUTURE_EARNINGS_DATE,
        "website": "https://example.test",
    }
    return {**base, **overrides}


def test_sub_dollar_illiquid_small_cap_fails_the_big_three():
    records = [
        _rec("nasdaq", price=0.72, avg_volume=200_000, market_cap=34_000_000, **_full_profile_fields()),
        _rec("edgar", filer_type="foreign_private_issuer", **_full_profile_fields()),
    ]
    results = evaluate_gates(consolidate("TEST", records))
    by_name = {r.gate: r for r in results}
    assert by_name["price_above_1"].status == "fail"
    assert by_name["dollar_volume_bots"].status == "fail"
    assert by_name["market_cap_screeners"].status == "fail"
    assert by_name["reporting_cadence"].status == "warn"


def test_healthy_large_cap_passes_price_liquidity_cap():
    records = [_rec("nasdaq", price=42.0, avg_volume=3_000_000, market_cap=5_000_000_000, **_full_profile_fields())]
    by_name = {r.gate: r for r in evaluate_gates(consolidate("BIG", records))}
    assert by_name["price_above_1"].status == "pass"
    assert by_name["price_above_5"].status == "pass"
    assert by_name["dollar_volume_bots"].status == "pass"
    assert by_name["market_cap_kavout"].status == "pass"


def test_empty_yahoo_profile_fails_completeness_with_heavier_weight():
    records = [_rec("yahoo", name="Example Corp", description="Information Not Available", sector=None)]
    by_name = {r.gate: r for r in evaluate_gates(consolidate("TEST", records))}
    yahoo = by_name["profile_yahoo"]
    assert yahoo.status == "fail"
    assert yahoo.weight == 5
    assert "description" in yahoo.observed


def test_identity_conflict_across_surfaces_is_flagged():
    records = [
        _rec(
            "edgar", headquarters="Victoria, BC", country="Canada", **{k: v for k, v in _full_profile_fields().items() if k not in ("headquarters", "country")}
        ),
        _rec("stockanalysis", **_full_profile_fields(headquarters="Austin, Texas", country="United States")),
    ]
    by_name = {r.gate: r for r in evaluate_gates(consolidate("TEST", records))}
    assert by_name["identity_consistency"].status == "fail"
    assert "edgar" in by_name["identity_consistency"].observed


def test_estimated_earnings_date_is_a_warning_not_a_pass():
    records = [
        _rec(
            "stockanalysis",
            next_earnings_date=FUTURE_EARNINGS_DATE,
            next_earnings_confirmed=False,
            **{k: v for k, v in _full_profile_fields().items() if k != "next_earnings_date"},
        )
    ]
    by_name = {r.gate: r for r in evaluate_gates(consolidate("TEST", records))}
    assert by_name["earnings_date"].status == "warn"


def test_failed_surface_becomes_unknown_gate_and_lowers_score():
    good = [_rec("nasdaq", price=10.0, avg_volume=2_000_000, market_cap=900_000_000, **_full_profile_fields())]
    bad = good + [SurfaceRecord("yahoo", "https://yahoo.test/", False, error="403")]
    assert overall_score(evaluate_gates(consolidate("T", bad))) < overall_score(evaluate_gates(consolidate("T", good)))


def test_prioritized_actions_put_heavy_failures_first():
    records = [_rec("nasdaq", price=0.5, avg_volume=50_000, market_cap=10_000_000, **_full_profile_fields())]
    actions = prioritized_actions(evaluate_gates(consolidate("T", records)))
    assert actions[0].gate == "price_above_1"
    assert all(a.status != "pass" for a in actions)


def test_consolidate_prefers_exchange_for_market_data_and_edgar_for_identity():
    records = [
        _rec("stockanalysis", price=0.70, filer_type="domestic"),
        _rec("nasdaq", price=0.72),
        _rec("edgar", filer_type="foreign_private_issuer"),
    ]
    obs = consolidate("T", records)
    assert obs.price == 0.72
    assert obs.filer_type == "foreign_private_issuer"


def test_unknown_data_never_scores_higher_than_measured_failure():
    unknown = evaluate_gates(consolidate("T", [_rec("stockanalysis", **_full_profile_fields())]))
    failed = evaluate_gates(consolidate("T", [_rec("stockanalysis", price=0.5, avg_volume=10_000, market_cap=5_000_000, **_full_profile_fields())]))
    assert overall_score(unknown) <= overall_score(failed)
    assert {r.gate for r in unknown} == {r.gate for r in failed}


def test_past_earnings_date_fails():
    from datetime import date

    records = [
        _rec(
            "stockanalysis",
            next_earnings_date="Jan 05, 2026",
            next_earnings_confirmed=True,
            **{k: v for k, v in _full_profile_fields().items() if k != "next_earnings_date"},
        )
    ]
    by_name = {r.gate: r for r in evaluate_gates(consolidate("T", records), today=date(2026, 12, 1))}
    assert by_name["earnings_date"].status == "fail"
    assert "past" in by_name["earnings_date"].observed


def test_usd_reporter_passes_currency_gate_and_russell_near_floor_warns():
    records = [
        _rec("edgar", filer_type="domestic", reporting_currency="USD"),
        _rec("nasdaq", price=10.0, avg_volume=500_000, market_cap=40_000_000, **_full_profile_fields()),
    ]
    by_name = {r.gate: r for r in evaluate_gates(consolidate("T", records))}
    assert by_name["reporting_currency"].status == "pass"
    assert by_name["market_cap_russell"].status == "warn"


def test_state_abbreviation_and_full_name_are_consistent():
    records = [
        _rec("stockanalysis", **_full_profile_fields(headquarters="Austin, Texas")),
        _rec("yahoo", **_full_profile_fields(headquarters="Austin, TX")),
    ]
    by_name = {r.gate: r for r in evaluate_gates(consolidate("T", records))}
    assert by_name["identity_consistency"].status == "pass"
