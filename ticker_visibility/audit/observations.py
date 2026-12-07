"""What each public surface says about the ticker, and the merged view the gates score."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

PROFILE_FIELDS = (
    "name",
    "description",
    "sector",
    "industry",
    "headquarters",
    "country",
    "employees",
    "executives",
    "next_earnings_date",
    "website",
)

VENDOR_SURFACES = ("nasdaq", "stockanalysis", "yahoo")


@dataclass(frozen=True)
class SurfaceRecord:
    """One surface's view of the company. ``fields`` holds whatever the surface exposed.

    ``skipped`` marks a surface we could not read for reasons that are ours (blocked client,
    missing credentials), as opposed to a gap in the issuer's presence.
    """

    surface: str
    url: str
    ok: bool
    fields: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    skipped: bool = False
    expected_fields: tuple[str, ...] = PROFILE_FIELDS
    fetched_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def present(self, name: str) -> bool:
        value = self.fields.get(name)
        if value is None:
            return False
        if isinstance(value, str):
            return value.strip() != "" and "not available" not in value.lower()
        if isinstance(value, (list, dict)):
            return len(value) > 0
        return True

    def completeness(self) -> float:
        """Share of the fields this surface is expected to carry that it actually populates."""
        if not self.expected_fields:
            return 1.0
        return sum(self.present(f) for f in self.expected_fields) / len(self.expected_fields)

    def missing(self) -> tuple[str, ...]:
        return tuple(f for f in self.expected_fields if not self.present(f))

    @property
    def is_vendor_profile(self) -> bool:
        return self.surface in VENDOR_SURFACES


@dataclass(frozen=True)
class Observation:
    """Merged, best-available view across surfaces, plus the per-surface records."""

    ticker: str
    price: float | None
    avg_volume_shares: float | None
    market_cap: float | None
    shares_outstanding: float | None
    filer_type: str | None
    reporting_currency: str | None
    next_earnings_date: str | None
    next_earnings_confirmed: bool | None
    options_listed: bool | None
    broker_flags: dict[str, bool] = field(default_factory=dict)
    headquarters_by_surface: dict[str, str] = field(default_factory=dict)
    country_by_surface: dict[str, str] = field(default_factory=dict)
    name_by_surface: dict[str, str] = field(default_factory=dict)
    records: tuple[SurfaceRecord, ...] = ()

    @property
    def dollar_volume(self) -> float | None:
        if self.price is None or self.avg_volume_shares is None:
            return None
        return self.price * self.avg_volume_shares


def _first(records: list[SurfaceRecord], name: str, prefer: tuple[str, ...] = ()) -> Any:
    ordered = sorted(records, key=lambda r: prefer.index(r.surface) if r.surface in prefer else len(prefer))
    for r in ordered:
        if r.ok and r.present(name):
            return r.fields[name]
    return None


def consolidate(ticker: str, records: list[SurfaceRecord], options_listed: bool | None = None) -> Observation:
    """Merge per-surface records. Market data prefers the exchange, identity prefers EDGAR.

    ``options_listed`` comes from the canonical profile when no surface reports it.
    """
    market_pref = ("nasdaq", "stockanalysis", "yahoo", "alpaca")
    identity_pref = ("edgar", "nasdaq", "stockanalysis", "yahoo")
    ok = [r for r in records if r.ok]
    avg_volume = _first(ok, "avg_volume", market_pref)
    if avg_volume is None:
        avg_volume = _first(ok, "day_volume", market_pref)
    surface_options = _first(ok, "options_listed", market_pref)
    return Observation(
        ticker=ticker,
        price=_first(ok, "price", market_pref),
        avg_volume_shares=avg_volume,
        market_cap=_first(ok, "market_cap", market_pref),
        shares_outstanding=_first(ok, "shares_outstanding", market_pref),
        filer_type=_first(ok, "filer_type", identity_pref),
        reporting_currency=_first(ok, "reporting_currency", identity_pref),
        next_earnings_date=_first(ok, "next_earnings_date", market_pref),
        next_earnings_confirmed=_first(ok, "next_earnings_confirmed", market_pref),
        options_listed=surface_options if surface_options is not None else options_listed,
        broker_flags=_first(ok, "broker_flags", ("alpaca",)) or {},
        headquarters_by_surface={r.surface: r.fields["headquarters"] for r in ok if r.present("headquarters")},
        country_by_surface={r.surface: r.fields["country"] for r in ok if r.present("country")},
        name_by_surface={r.surface: r.fields["name"] for r in ok if r.present("name")},
        records=tuple(records),
    )
