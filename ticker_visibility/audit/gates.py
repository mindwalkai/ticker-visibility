"""The hard filters that drop a ticker before any model sees it, scored from an Observation.

Pure functions. Every evaluation emits the same gate names with the same weights; missing data
shows up as status "unknown" (worth zero), so an unmeasured ticker never scores higher than a
measured one. Thresholds are explicit so they can be tuned per audience.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from .observations import Observation

Status = Literal["pass", "fail", "warn", "unknown"]


@dataclass(frozen=True)
class Thresholds:
    bot_price_floor: float = 1.0
    strategy_price_floor: float = 5.0
    bot_dollar_volume_floor: float = 1_000_000.0
    russell_addtv_median: float = 165_000.0
    russell_total_cap_floor: float = 30_000_000.0
    kavout_cap_floor: float = 500_000_000.0
    screener_cap_floor: float = 50_000_000.0
    profile_completeness_floor: float = 0.7


@dataclass(frozen=True)
class GateResult:
    gate: str
    audience: str
    status: Status
    weight: int
    observed: str
    threshold: str
    action: str

    @property
    def points(self) -> float:
        return {"pass": 1.0, "warn": 0.5, "fail": 0.0, "unknown": 0.0}[self.status] * self.weight


US_STATES = {
    "al": "alabama",
    "ak": "alaska",
    "az": "arizona",
    "ar": "arkansas",
    "ca": "california",
    "co": "colorado",
    "ct": "connecticut",
    "de": "delaware",
    "fl": "florida",
    "ga": "georgia",
    "hi": "hawaii",
    "id": "idaho",
    "il": "illinois",
    "in": "indiana",
    "ia": "iowa",
    "ks": "kansas",
    "ky": "kentucky",
    "la": "louisiana",
    "me": "maine",
    "md": "maryland",
    "ma": "massachusetts",
    "mi": "michigan",
    "mn": "minnesota",
    "ms": "mississippi",
    "mo": "missouri",
    "mt": "montana",
    "ne": "nebraska",
    "nv": "nevada",
    "nh": "new hampshire",
    "nj": "new jersey",
    "nm": "new mexico",
    "ny": "new york",
    "nc": "north carolina",
    "nd": "north dakota",
    "oh": "ohio",
    "ok": "oklahoma",
    "or": "oregon",
    "pa": "pennsylvania",
    "ri": "rhode island",
    "sc": "south carolina",
    "sd": "south dakota",
    "tn": "tennessee",
    "tx": "texas",
    "ut": "utah",
    "vt": "vermont",
    "va": "virginia",
    "wa": "washington",
    "wv": "west virginia",
    "wi": "wisconsin",
    "wy": "wyoming",
    "dc": "district of columbia",
}
COUNTRY_ALIASES = {"usa": "united states", "us": "united states", "u.s.": "united states", "united states of america": "united states"}
VENDOR_DATE_FORMATS = ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d", "%m/%d/%Y")


def _normalize_place(value: str) -> str:
    """'Austin, TX.' and 'Austin, Texas' compare equal; 'USA' and 'United States' too."""
    parts = [p.strip().lower().rstrip(".") for p in value.split(",")]
    parts = [US_STATES.get(p, COUNTRY_ALIASES.get(p, p)) for p in parts if p]
    return ", ".join(parts)


def parse_vendor_date(text: str | None) -> date | None:
    if not text:
        return None
    for fmt in VENDOR_DATE_FORMATS:
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _fmt_money(value: float | None) -> str:
    if value is None:
        return "unknown"
    if value >= 1_000_000_000:
        return f"${value / 1_000_000_000:.2f}B"
    if value >= 1_000_000:
        return f"${value / 1_000_000:.1f}M"
    if value >= 1_000:
        return f"${value / 1_000:.0f}k"
    return f"${value:.2f}"


def _threshold_gate(
    gate: str,
    audience: str,
    weight: int,
    value: float | None,
    floor: float,
    fmt,
    *,
    below: Status,
    fail_action: str,
    pass_action: str,
    unknown_action: str,
) -> GateResult:
    """One numeric gate: pass at or above the floor, ``below`` status under it, unknown when unmeasured."""
    threshold = f">= {fmt(floor)}"
    if value is None:
        return GateResult(gate, audience, "unknown", weight, "unknown", threshold, unknown_action)
    status: Status = "pass" if value >= floor else below
    return GateResult(gate, audience, status, weight, fmt(value), threshold, pass_action if status == "pass" else fail_action)


def _price_gates(obs: Observation, t: Thresholds) -> list[GateResult]:
    money = lambda v: f"${v:.2f}"  # noqa: E731
    return [
        _threshold_gate(
            "price_above_1",
            "bots, brokers, Nasdaq",
            10,
            obs.price,
            t.bot_price_floor,
            money,
            below="fail",
            fail_action="Below $1 the ticker is excluded from most bot universes and starts the Nasdaq bid-price clock. This is a board-level item.",
            pass_action="Hold above $1; many universes also require $5.",
            unknown_action="Fetch a quote.",
        ),
        _threshold_gate(
            "price_above_5",
            "strategy authors, Holly",
            4,
            obs.price,
            t.strategy_price_floor,
            money,
            below="warn",
            fail_action="Many strategy templates and day-trading scanners start at $5 or $10.",
            pass_action="Clears common strategy floors.",
            unknown_action="Fetch a quote.",
        ),
    ]


def _liquidity_gates(obs: Observation, t: Thresholds) -> list[GateResult]:
    per_day = lambda v: f"{_fmt_money(v)}/day"  # noqa: E731
    return [
        _threshold_gate(
            "dollar_volume_bots",
            "bots, strategy authors",
            8,
            obs.dollar_volume,
            t.bot_dollar_volume_floor,
            per_day,
            below="fail",
            fail_action="Bot universes keep the most liquid few hundred names. Market-maker programs, broker listings and options activity move this.",
            pass_action="Liquid enough for most retail bot universes.",
            unknown_action="Fetch price and average volume.",
        ),
        _threshold_gate(
            "dollar_volume_russell",
            "index eligibility",
            4,
            obs.dollar_volume,
            t.russell_addtv_median,
            per_day,
            below="fail",
            fail_action="Below the FTSE Russell global ADDTV median the name is ineligible at the next rank day.",
            pass_action="Clears the Russell liquidity screen.",
            unknown_action="Fetch price and average volume.",
        ),
    ]


def _cap_gates(obs: Observation, t: Thresholds) -> list[GateResult]:
    cap = obs.market_cap
    russell_status: Status
    if cap is None:
        russell_status = "unknown"
    elif cap < t.russell_total_cap_floor:
        russell_status = "fail"
    elif cap < t.russell_total_cap_floor * 1.5:
        russell_status = "warn"
    else:
        russell_status = "pass"
    russell_action = {
        "unknown": "Fetch market cap.",
        "fail": "Below the Russell 3000E total-cap floor; ineligible at the next rank day.",
        "warn": "Within 50% of the Russell 3000E floor; track the June and December rank days.",
        "pass": "Clears the Russell total-cap floor.",
    }[russell_status]
    return [
        _threshold_gate(
            "market_cap_screeners",
            "screeners",
            4,
            cap,
            t.screener_cap_floor,
            _fmt_money,
            below="fail",
            fail_action="Most default screener presets exclude sub-$50M names.",
            pass_action="Clears default screener presets.",
            unknown_action="Fetch market cap.",
        ),
        GateResult(
            "market_cap_russell", "index eligibility", russell_status, 3, _fmt_money(cap), f">= {_fmt_money(t.russell_total_cap_floor)}", russell_action
        ),
        _threshold_gate(
            "market_cap_kavout",
            "AI stock pickers",
            2,
            cap,
            t.kavout_cap_floor,
            _fmt_money,
            below="warn",
            fail_action="Some scoring engines (Kavout's headline score) do not cover names this small; nothing to do but grow.",
            pass_action="Inside scoring-engine coverage.",
            unknown_action="Fetch market cap.",
        ),
    ]


def _profile_gates(obs: Observation, t: Thresholds) -> list[GateResult]:
    results: list[GateResult] = []
    for r in obs.records:
        if not r.is_vendor_profile or r.skipped:
            continue
        weight = 5 if r.surface == "yahoo" else 3
        audience = "LLM assistants, pickers"
        if not r.ok:
            results.append(GateResult(f"profile_{r.surface}", audience, "unknown", weight, f"fetch failed: {r.error}", "fetched", f"Re-check {r.surface}."))
            continue
        c = r.completeness()
        status: Status = "pass" if c >= t.profile_completeness_floor else ("warn" if c >= 0.4 else "fail")
        missing = ", ".join(r.missing()) or "none"
        results.append(
            GateResult(
                f"profile_{r.surface}",
                audience,
                status,
                weight,
                f"{c:.0%} complete; missing: {missing}",
                f">= {t.profile_completeness_floor:.0%}",
                f"Send the canonical profile to the provider behind {r.surface} and re-check in 14 days." if status != "pass" else f"{r.surface} is populated.",
            )
        )
    return results


def _identity_gate(obs: Observation) -> GateResult:
    hqs = {_normalize_place(v) for v in obs.headquarters_by_surface.values()}
    countries = {_normalize_place(v) for v in obs.country_by_surface.values()}
    threshold = "one HQ, one country everywhere"
    if not hqs and not countries:
        return GateResult(
            "identity_consistency", "LLM assistants", "unknown", 5, "no HQ or country data fetched", threshold, "Fetch at least one profile surface."
        )
    if len(hqs) > 1 or len(countries) > 1:
        detail = "; ".join([*(f"{k}: {v}" for k, v in obs.headquarters_by_surface.items()), *(f"{k} country: {v}" for k, v in obs.country_by_surface.items())])
        return GateResult(
            "identity_consistency",
            "LLM assistants",
            "fail",
            5,
            detail,
            threshold,
            "Align EDGAR business address, vendor HQ and country fields with the canonical profile.",
        )
    observed = next(iter(obs.headquarters_by_surface.values()), next(iter(obs.country_by_surface.values()), ""))
    return GateResult("identity_consistency", "LLM assistants", "pass", 5, observed, threshold, "Consistent.")


def _earnings_gate(obs: Observation, today: date) -> GateResult:
    threshold = "confirmed, future date on calendars"
    if obs.next_earnings_date is None:
        return GateResult(
            "earnings_date",
            "calendar bots, pickers",
            "fail",
            4,
            "none published",
            threshold,
            "Announce the date by wire and confirm it with Wall Street Horizon / TMX.",
        )
    parsed = parse_vendor_date(obs.next_earnings_date)
    if parsed is not None and parsed < today:
        return GateResult(
            "earnings_date",
            "calendar bots, pickers",
            "fail",
            4,
            f"{obs.next_earnings_date} (in the past)",
            threshold,
            "Vendors show a stale date. Announce the next one by wire and confirm it with Wall Street Horizon / TMX.",
        )
    confirmed = bool(obs.next_earnings_confirmed)
    label = "confirmed" if confirmed else "estimated"
    return GateResult(
        "earnings_date",
        "calendar bots, pickers",
        "pass" if confirmed else "warn",
        4,
        f"{obs.next_earnings_date} ({label})",
        threshold,
        "Confirmed." if confirmed else "Confirm the date with Wall Street Horizon / TMX and announce it.",
    )


def _reporting_gates(obs: Observation) -> list[GateResult]:
    cadence_threshold = "quarterly structured financials"
    if obs.filer_type == "foreign_private_issuer":
        cadence = GateResult(
            "reporting_cadence",
            "fundamental scorers",
            "warn",
            3,
            "foreign private issuer (20-F / 6-K)",
            cadence_threshold,
            "File quarterly financials on 6-K with USD convenience figures so fundamentals-driven scorers see every quarter.",
        )
    elif obs.filer_type:
        cadence = GateResult("reporting_cadence", "fundamental scorers", "pass", 3, obs.filer_type, cadence_threshold, "Quarterly cadence present.")
    else:
        cadence = GateResult("reporting_cadence", "fundamental scorers", "unknown", 3, "unknown", cadence_threshold, "Fetch EDGAR submissions.")
    ccy = obs.reporting_currency
    currency_threshold = "USD or USD convenience figures"
    if ccy is None:
        currency = GateResult("reporting_currency", "fundamental scorers", "unknown", 2, "unknown", currency_threshold, "Fetch reporting currency.")
    elif ccy.upper() == "USD":
        currency = GateResult("reporting_currency", "fundamental scorers", "pass", 2, ccy, currency_threshold, "Reports in USD.")
    else:
        currency = GateResult(
            "reporting_currency", "fundamental scorers", "warn", 2, ccy, currency_threshold, "Add USD convenience translations to filings and releases."
        )
    return [cadence, currency]


def _access_gates(obs: Observation) -> list[GateResult]:
    results: list[GateResult] = []
    if obs.options_listed is None:
        results.append(GateResult("options_listed", "screeners, bots", "unknown", 2, "unknown", "listed options", "Check OCC listing."))
    else:
        results.append(
            GateResult(
                "options_listed",
                "screeners, bots",
                "pass" if obs.options_listed else "warn",
                2,
                str(obs.options_listed),
                "listed options",
                "Options listed." if obs.options_listed else "Options availability is itself a screener input.",
            )
        )
    alpaca = next((r for r in obs.records if r.surface == "alpaca"), None)
    if alpaca is None or alpaca.skipped:
        return results
    if obs.broker_flags:
        for flag in ("tradable", "fractionable", "shortable", "easy_to_borrow", "marginable"):
            if flag in obs.broker_flags:
                ok = obs.broker_flags[flag]
                results.append(
                    GateResult(
                        f"alpaca_{flag}",
                        "LLM plus broker bots",
                        "pass" if ok else "warn",
                        1,
                        str(ok),
                        "true",
                        f"{flag} enabled." if ok else f"Ask the broker to enable {flag}.",
                    )
                )
    else:
        results.append(
            GateResult(
                "alpaca_flags", "LLM plus broker bots", "unknown", 2, "not fetched", "tradable, fractionable, shortable", "Alpaca lookup failed; re-run."
            )
        )
    return results


def evaluate_gates(obs: Observation, thresholds: Thresholds | None = None, today: date | None = None) -> list[GateResult]:
    t = thresholds or Thresholds()
    today = today or date.today()
    return [
        *_price_gates(obs, t),
        *_liquidity_gates(obs, t),
        *_cap_gates(obs, t),
        *_profile_gates(obs, t),
        _identity_gate(obs),
        _earnings_gate(obs, today),
        *_reporting_gates(obs),
        *_access_gates(obs),
    ]


def overall_score(results: list[GateResult]) -> int:
    """0 to 100. Unknown gates count as zero; fetch them to find out."""
    total = sum(r.weight for r in results)
    if total == 0:
        return 0
    return round(100 * sum(r.points for r in results) / total)


def prioritized_actions(results: list[GateResult]) -> list[GateResult]:
    """Failures first by weight, then warnings, then unknowns."""
    order = {"fail": 0, "warn": 1, "unknown": 2, "pass": 3}
    return sorted((r for r in results if r.status != "pass"), key=lambda r: (order[r.status], -r.weight))
