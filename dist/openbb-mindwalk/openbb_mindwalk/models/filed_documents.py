"""Filed documents: one row per document inside the filings, with the URL of its text where the host serves it."""

from __future__ import annotations

from datetime import date as dateType
from typing import Any

from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field

from openbb_mindwalk.utils import DEFAULT_BASE_URL, get_json

MAX_LIMIT = 400


class MindwalkFiledDocumentsQueryParams(QueryParams):
    """Document list query."""

    form_type: str | None = Field(default=None, description="SEC form type to filter by, such as 6-K or 20-F.")
    kind: str | None = Field(
        default=None, description="Document kind to keep, such as press_release, earnings_release, shareholder_letter, financial_statements, mdna."
    )
    served_only: bool = Field(default=True, description="Keep only documents whose text the host serves word for word.")
    limit: int = Field(default=100, description="How many filings to read, newest first.", ge=1, le=MAX_LIMIT)
    base_url: str = Field(default=DEFAULT_BASE_URL, description="The issuer agent host.")


class MindwalkFiledDocumentsData(Data):
    """One document inside a filing."""

    filing_date: dateType = Field(description="Date of the filing.")
    form: str | None = Field(default=None, description="Form type of the filing.")
    accession_number: str = Field(description="EDGAR accession number of the filing.")
    document: str | None = Field(default=None, description="Document name: the id to pass to the document fetcher is accession_number plus this name.")
    document_type: str | None = Field(default=None, description="EDGAR document type, such as EX-99.1.")
    kind: str | None = Field(default=None, description="What the document is, as a short code.")
    what: str | None = Field(default=None, description="What the document is, in plain language.")
    title: str | None = Field(default=None, description="Document title when it has one.")
    edgar_url: str | None = Field(default=None, description="The document on EDGAR.")
    text_url: str | None = Field(default=None, description="The document's text as served by the host, word for word as filed.")


def _slug(text_url: str) -> str:
    name = text_url.rsplit("/", 1)[-1]
    return name[: -len(".md")] if name.endswith(".md") else name


class MindwalkFiledDocumentsFetcher(Fetcher[MindwalkFiledDocumentsQueryParams, list[MindwalkFiledDocumentsData]]):
    """Reads ``/filings.json`` and flattens it to documents."""

    @staticmethod
    def transform_query(params: dict[str, Any]) -> MindwalkFiledDocumentsQueryParams:
        return MindwalkFiledDocumentsQueryParams(**params)

    @staticmethod
    def extract_data(query: MindwalkFiledDocumentsQueryParams, credentials: dict[str, str] | None, **kwargs: Any) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": query.limit}
        if query.form_type:
            params["form"] = query.form_type
        return get_json(query.base_url, "/filings.json", params)

    @staticmethod
    def transform_data(query: MindwalkFiledDocumentsQueryParams, data: list[dict[str, Any]], **kwargs: Any) -> list[MindwalkFiledDocumentsData]:
        rows = []
        for filing in data:
            if "error" in filing or not filing.get("accession"):
                continue
            for document in filing.get("documents", []):
                text_url = document.get("text_url")
                if query.served_only and not text_url:
                    continue
                if query.kind and document.get("kind") != query.kind:
                    continue
                rows.append(
                    MindwalkFiledDocumentsData(
                        filing_date=dateType.fromisoformat(filing["date"]),
                        form=filing.get("form"),
                        accession_number=filing["accession"],
                        document=_slug(text_url) if text_url else None,
                        document_type=document.get("type"),
                        kind=document.get("kind"),
                        what=document.get("what"),
                        title=document.get("title"),
                        edgar_url=document.get("url"),
                        text_url=text_url,
                    )
                )
        return rows
