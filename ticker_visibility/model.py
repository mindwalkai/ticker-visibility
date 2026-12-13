"""Canonical company profile: the single source every published surface renders from."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, HttpUrl, field_validator


class Executive(BaseModel):
    name: str
    title: str


class Product(BaseModel):
    """A platform, product or pipeline program. Pipeline entries carry the filing each statement comes from."""

    name: str
    summary: str
    stage: str | None = Field(default=None, description="Publicly filed stage, in the company's own words")
    as_of: date | None = Field(default=None, description="Date of the filing the stage comes from")
    source: str | None = Field(default=None, description="The filing, named as the citations are")
    source_url: HttpUrl | None = None


class Event(BaseModel):
    date: date
    title: str
    kind: str = Field(description="earnings, conference, milestone, filing")
    confirmed: bool = False
    url: HttpUrl | None = None


class FaqItem(BaseModel):
    question: str
    answer: str


class Contact(BaseModel):
    role: str
    email: str


class Citation(BaseModel):
    """Where a fact comes from: a filing or other primary document, dated, with a link."""

    document: str = Field(description="e.g. Form 20-F for the fiscal year ended April 30, 2026")
    date: date  # filing or publication date (no Field() here: a default would shadow the date type in this class body)
    url: HttpUrl
    note: str | None = Field(default=None, description="Item or section inside the document")


class HistoryEvent(BaseModel):
    date: date
    title: str
    detail: str | None = None
    source: Citation | None = None


class IdentifierChange(BaseModel):
    """One change of a public identifier (name, ticker, CUSIP or ISIN), with the document that records it."""

    kind: Literal["name", "ticker", "cusip", "isin"]
    old: str
    new: str
    effective: date
    source: Citation | None = None


class Lei(BaseModel):
    """A Legal Entity Identifier as the GLEIF register shows it, including a lapsed registration."""

    lei: str
    registered_name: str = Field(description="The name on the GLEIF record, which may be a former name")
    status: str = Field(description="Registration status as GLEIF shows it, e.g. issued, lapsed")
    source: Citation | None = None


class Listing(BaseModel):
    ticker: str
    exchange: str = Field(description="Exchange MIC or common name, e.g. XNAS")
    exchange_display: str = Field(description="Display form, e.g. Nasdaq")
    cik: str
    cusip: str | None = None
    isin: str | None = None
    figi: str | None = Field(default=None, description="Composite FIGI from the OpenFIGI API")
    share_class_figi: str | None = None
    figi_source: Citation | None = Field(default=None, description="The OpenFIGI lookup the FIGI and share-class FIGI come from")
    sec_file_number: str | None = None
    lei: Lei | None = None
    sic: str | None = None
    sic_description: str | None = None
    sector: str | None = None
    industry: str | None = None
    options_listed: bool | None = None
    trading_currency: str | None = Field(default=None, description="Currency the shares trade in, e.g. USD; may differ from the reporting currency")

    @field_validator("ticker")
    @classmethod
    def _ticker_shape(cls, v: str) -> str:
        if not re.fullmatch(r"[A-Z][A-Z.\-]{0,9}", v):
            raise ValueError("ticker must be 1 to 10 upper-case letters, dots or hyphens")
        return v

    @field_validator("cik")
    @classmethod
    def _cik_shape(cls, v: str) -> str:
        if not re.fullmatch(r"\d{1,10}", v):
            raise ValueError("cik must be 1 to 10 digits")
        return v


class Reporting(BaseModel):
    filer_type: str = Field(description="domestic, foreign_private_issuer")
    fiscal_year_end: str = Field(description="MM-DD")
    reporting_currency: str
    periodic_forms: list[str] = Field(default_factory=list)


class ShareCount(BaseModel):
    """Shares outstanding on a given date, as a filing states it."""

    as_of: date
    shares: int
    source: Citation | None = None
    note: str | None = None


class DilutiveInstrument(BaseModel):
    kind: str = Field(description="options, rsus, warrants, convertible")
    count: int
    as_of: date
    detail: str | None = Field(default=None, description="exercise price, expiry, vesting, as the filing states them")
    source: Citation | None = None


class Holder(BaseModel):
    """A holder the annual report names as owning more than 5%."""

    name: str
    percent: float
    as_of: date
    source: Citation | None = None


class CapitalStructure(BaseModel):
    share_class: str
    authorized: str
    shares_outstanding: list[ShareCount] = Field(default_factory=list, description="Dated counts from filings; the latest date is the current filed count")
    dilutive_instruments: list[DilutiveInstrument] = Field(default_factory=list)
    fully_diluted: ShareCount | None = None
    equity_plan_reserve: str | None = None
    holders_above_5_percent: list[Holder] = Field(default_factory=list)
    insiders_as_group: str | None = None
    repurchase_program: str | None = None
    dividends: str | None = None
    debt: str | None = None
    transfer_agent: str | None = None

    @property
    def latest_shares(self) -> ShareCount | None:
        return max(self.shares_outstanding, key=lambda s: s.as_of) if self.shares_outstanding else None


class ProspectusSupplement(BaseModel):
    date: date
    kind: str = Field(description="at_the_market, offering, other")
    amount: str
    agent: str | None = None
    status: str
    url: HttpUrl
    note: str | None = None


class RegistrationStatement(BaseModel):
    """A shelf or plan registration statement and whether the SEC has declared it effective."""

    form: str
    file_number: str
    filed: date
    effective: date | None = None
    status: str = Field(description="effective, expired, superseded, pending")
    purpose: str
    capacity: str | None = None
    supplements: list[ProspectusSupplement] = Field(default_factory=list)
    url: HttpUrl
    note: str | None = None


class DataCorrection(BaseModel):
    """A fact that third-party data pages often show wrongly, with the value the filings give."""

    field: str
    often_shown: str
    correct: str
    as_of: date | None = None
    source: Citation


class CompanyProfile(BaseModel):
    legal_name: str
    short_name: str
    former_names: list[str] = Field(default_factory=list)
    one_liner: str
    description: str
    founded: int | None = None
    headquarters_city: str
    headquarters_region: str
    headquarters_country: str
    incorporation_jurisdiction: str
    employees: int | None = None
    website: HttpUrl
    ir_url: HttpUrl
    connect_url: HttpUrl | None = None  # human page explaining how to add the agent endpoint to an assistant
    listing: Listing
    reporting: Reporting
    executives: list[Executive] = Field(default_factory=list)
    products: list[Product] = Field(default_factory=list)
    pipeline: list[Product] = Field(default_factory=list)
    pipeline_note: str | None = Field(default=None, description="One sentence that frames every pipeline entry, printed above the list")
    events: list[Event] = Field(default_factory=list)
    faq: list[FaqItem] = Field(default_factory=list)
    contacts: list[Contact] = Field(default_factory=list)
    social: dict[str, HttpUrl] = Field(default_factory=dict)
    keywords: list[str] = Field(default_factory=list)
    citations: dict[str, Citation] = Field(
        default_factory=dict,
        description="Fact name to the filing it comes from: legal_name, former_names, headquarters, employees, identifiers, name_change, ticker_change, fiscal_year_end, executives, founded",
    )
    history: list[HistoryEvent] = Field(default_factory=list, description="Dated corporate events, each with its source")
    identifier_history: list[IdentifierChange] = Field(default_factory=list, description="Name, ticker, CUSIP and ISIN changes, oldest first")
    capital_structure: CapitalStructure | None = None
    registrations: list[RegistrationStatement] = Field(default_factory=list, description="Shelf and plan registration statements with their effectiveness")
    data_corrections: list[DataCorrection] = Field(
        default_factory=list, description="Facts third-party data pages often show wrongly, each with the filed value"
    )
    needs_confirmation: list[str] = Field(
        default_factory=list,
        description="Fields whose values were taken from third parties and still need issuer confirmation",
    )

    @property
    def ticker(self) -> str:
        return self.listing.ticker

    @property
    def headquarters(self) -> str:
        return f"{self.headquarters_city}, {self.headquarters_region}, {self.headquarters_country}"

    def upcoming_events(self, today: date | None = None) -> list[Event]:
        today = today or date.today()
        return sorted((e for e in self.events if e.date >= today), key=lambda e: e.date)

    def boilerplate(self) -> str:
        """The paragraph that belongs at the bottom of every press release."""
        return (
            f"About {self.short_name}\n"
            f"{self.legal_name} ({self.listing.exchange_display}: {self.ticker}) {self.one_liner} "
            f"{self.description} The company is headquartered in {self.headquarters_city}, "
            f"{self.headquarters_region}. More information is available at {self.website} "
            f"and on the investor relations site at {self.ir_url}."
        )


GATED_SUFFIX = ".gated.yaml"


def gated_companion(path: str | Path) -> Path:
    """The sibling file holding the sections kept out of the tracked tree, such as company/hyft.gated.yaml next to company/hyft.yaml."""
    path = Path(path)
    return path.with_name(path.stem + GATED_SUFFIX)


def _read_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must hold a YAML mapping at the top level")
    return data


def profile_text(path: str | Path) -> str:
    """The raw YAML text of the profile followed by its gated companion when present, for text scans such as the pre-flight."""
    path = Path(path)
    parts = [path.read_text(encoding="utf-8")]
    companion = gated_companion(path)
    if companion.exists():
        parts.append(companion.read_text(encoding="utf-8"))
    return "\n".join(parts)


def load_profile(path: str | Path) -> CompanyProfile:
    """Load the profile, merging the top-level keys of its gated companion file when that file exists.

    Without the companion the gated sections (share structure, registrations, corrections) are empty and the gated
    features are simply off. A key present in both files is an error, so the public file can never be overridden silently."""
    path = Path(path)
    data = _read_yaml(path)
    companion = gated_companion(path)
    if companion.exists():
        extra = _read_yaml(companion)
        overlap = sorted(set(data) & set(extra))
        if overlap:
            raise ValueError(f"{companion.name} repeats keys of {path.name}: {', '.join(overlap)}")
        data = {**data, **extra}
    return CompanyProfile.model_validate(data)
