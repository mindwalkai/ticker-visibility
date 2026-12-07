"""Company filings: the five-year filing index with every document identified in plain language."""

from __future__ import annotations

from datetime import date as dateType
from typing import Any

from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.company_filings import CompanyFilingsData, CompanyFilingsQueryParams
from pydantic import Field

from openbb_mindwalk.utils import DEFAULT_BASE_URL, get_json

MAX_LIMIT = 400


class MindwalkCompanyFilingsQueryParams(CompanyFilingsQueryParams):
    """Filing index query. Source: the issuer agent at ``base_url`` (default https://agent.mindwalkai.com), itself fed by EDGAR."""

    form_type: str | None = Field(default=None, description="SEC form type to filter by, such as 6-K, 20-F or F-3.")
    limit: int = Field(default=100, description="How many filings, newest first.", ge=1, le=MAX_LIMIT)
    base_url: str = Field(default=DEFAULT_BASE_URL, description="The issuer agent host. Any host with the same layout works.")


class MindwalkCompanyFilingsData(CompanyFilingsData):
    """One filing. ``report_url`` is the EDGAR filing index; the documents inside are in ``documents``."""

    accession_number: str = Field(description="EDGAR accession number.")
    summary: str | None = Field(default=None, description="What the filing contains, in plain language.")
    form_explained: str | None = Field(default=None, description="What this form type is for.")
    period: str | None = Field(default=None, description="Period of report when the filing states one.")
    document_count: int = Field(description="Documents inside the filing.")
    text_document_count: int = Field(description="Documents whose text the host serves word for word.")
    documents: list[dict[str, Any]] = Field(default_factory=list, description="Each document: seq, type, kind, what, title, url, text_url where served.")


class MindwalkCompanyFilingsFetcher(Fetcher[MindwalkCompanyFilingsQueryParams, list[MindwalkCompanyFilingsData]]):
    """Reads ``/filings.json`` on the issuer agent host."""

    @staticmethod
    def transform_query(params: dict[str, Any]) -> MindwalkCompanyFilingsQueryParams:
        return MindwalkCompanyFilingsQueryParams(**params)

    @staticmethod
    def extract_data(query: MindwalkCompanyFilingsQueryParams, credentials: dict[str, str] | None, **kwargs: Any) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": query.limit}
        if query.form_type:
            params["form"] = query.form_type
        return get_json(query.base_url, "/filings.json", params)

    @staticmethod
    def transform_data(query: MindwalkCompanyFilingsQueryParams, data: list[dict[str, Any]], **kwargs: Any) -> list[MindwalkCompanyFilingsData]:
        rows = []
        for filing in data:
            if "error" in filing or not filing.get("accession"):
                continue
            documents = filing.get("documents", [])
            rows.append(
                MindwalkCompanyFilingsData(
                    filing_date=dateType.fromisoformat(filing["date"]),
                    report_type=filing.get("form"),
                    report_url=filing["index_url"],
                    accession_number=filing["accession"],
                    summary=filing.get("summary"),
                    form_explained=filing.get("form_explained"),
                    period=filing.get("period"),
                    document_count=len(documents),
                    text_document_count=sum(1 for d in documents if d.get("text_url")),
                    documents=documents,
                )
            )
        return rows
