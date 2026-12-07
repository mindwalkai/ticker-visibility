"""Company facts: the published profile as one row, from ``/facts.json``."""

from __future__ import annotations

from typing import Any

from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field

from openbb_mindwalk.utils import DEFAULT_BASE_URL, get_json


class MindwalkCompanyFactsQueryParams(QueryParams):
    """Facts query. No parameters beyond the host."""

    base_url: str = Field(default=DEFAULT_BASE_URL, description="The issuer agent host.")


class MindwalkCompanyFactsData(Data):
    """The facts the issuer publishes. Every field is sourced; see ``sources`` for the filing behind each one."""

    ticker: str = Field(description="Ticker symbol.")
    exchange: str | None = Field(default=None, description="Listing exchange.")
    legal_name: str = Field(description="Legal name.")
    short_name: str | None = Field(default=None, description="Short name.")
    former_names: list[str] = Field(default_factory=list, description="Previous names.")
    description: str | None = Field(default=None, description="One-paragraph description: the one-liner and the description joined.")
    cik: str | None = Field(default=None, description="SEC Central Index Key.")
    cusip: str | None = Field(default=None, description="CUSIP.")
    isin: str | None = Field(default=None, description="ISIN.")
    sic: str | None = Field(default=None, description="SIC code.")
    sector: str | None = Field(default=None, description="Sector.")
    industry: str | None = Field(default=None, description="Industry.")
    headquarters: str | None = Field(default=None, description="City, region, country.")
    incorporation_jurisdiction: str | None = Field(default=None, description="Where the company is incorporated.")
    founded: int | None = Field(default=None, description="Year founded.")
    employees: int | None = Field(default=None, description="Employees as last reported.")
    filer_type: str | None = Field(default=None, description="SEC filer type, such as foreign_private_issuer.")
    fiscal_year_end: str | None = Field(default=None, description="Fiscal year end, MM-DD.")
    reporting_currency: str | None = Field(default=None, description="Currency of the financial statements.")
    trading_currency: str | None = Field(default=None, description="Currency the shares trade in.")
    periodic_forms: list[str] = Field(default_factory=list, description="Periodic SEC forms the company files.")
    website: str | None = Field(default=None, description="Company website.")
    investor_relations: str | None = Field(default=None, description="Investor relations site.")
    sec_filings: str | None = Field(default=None, description="EDGAR company page.")
    mcp_server: str | None = Field(default=None, description="The issuer's MCP endpoint.")
    products: list[dict[str, Any]] = Field(default_factory=list, description="Products, each with name and summary.")
    executives: list[dict[str, Any]] = Field(default_factory=list, description="Named officers with titles.")
    faq: list[dict[str, Any]] = Field(default_factory=list, description="Questions with the company's own answers.")
    sources: dict[str, Any] = Field(default_factory=dict, description="Fact name to the filing that states it.")


class MindwalkCompanyFactsFetcher(Fetcher[MindwalkCompanyFactsQueryParams, list[MindwalkCompanyFactsData]]):
    """Reads ``/facts.json``."""

    @staticmethod
    def transform_query(params: dict[str, Any]) -> MindwalkCompanyFactsQueryParams:
        return MindwalkCompanyFactsQueryParams(**params)

    @staticmethod
    def extract_data(query: MindwalkCompanyFactsQueryParams, credentials: dict[str, str] | None, **kwargs: Any) -> dict[str, Any]:
        return get_json(query.base_url, "/facts.json")

    @staticmethod
    def transform_data(query: MindwalkCompanyFactsQueryParams, data: dict[str, Any], **kwargs: Any) -> list[MindwalkCompanyFactsData]:
        ids = data.get("identifiers", {})
        cls = data.get("classification", {})
        hq = data.get("headquarters", {})
        rep = data.get("reporting", {})
        links = data.get("links", {})
        description = " ".join(
            part for part in (f"{data['legal_name']} {data['one_liner']}" if data.get("one_liner") else None, data.get("description")) if part
        )
        return [
            MindwalkCompanyFactsData(
                ticker=data["ticker"],
                exchange=data.get("exchange"),
                legal_name=data["legal_name"],
                short_name=data.get("short_name"),
                former_names=data.get("former_names", []),
                description=description or None,
                cik=ids.get("cik"),
                cusip=ids.get("cusip"),
                isin=ids.get("isin"),
                sic=ids.get("sic"),
                sector=cls.get("sector"),
                industry=cls.get("industry"),
                headquarters=", ".join(v for v in (hq.get("city"), hq.get("region"), hq.get("country")) if v) or None,
                incorporation_jurisdiction=data.get("incorporation_jurisdiction"),
                founded=data.get("founded"),
                employees=data.get("employees"),
                filer_type=rep.get("filer_type"),
                fiscal_year_end=rep.get("fiscal_year_end"),
                reporting_currency=rep.get("reporting_currency"),
                trading_currency=data.get("trading_currency"),
                periodic_forms=rep.get("periodic_forms", []),
                website=links.get("website"),
                investor_relations=links.get("investor_relations"),
                sec_filings=links.get("sec_filings"),
                mcp_server=links.get("mcp_server"),
                products=data.get("products", []),
                executives=data.get("executives", []),
                faq=data.get("faq", []),
                sources=data.get("sources", {}),
            )
        ]
