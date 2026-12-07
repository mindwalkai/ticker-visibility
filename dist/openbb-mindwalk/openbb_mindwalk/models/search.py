"""Keyword search over the facts, FAQ, filings and the text of filed documents, through the MCP ``search`` tool."""

from __future__ import annotations

from typing import Any

from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field

from openbb_mindwalk.utils import DEFAULT_BASE_URL, call_tool


class MindwalkSearchQueryParams(QueryParams):
    """Search query."""

    query: str = Field(description="Keywords. The server matches at most eight distinct terms.")
    base_url: str = Field(default=DEFAULT_BASE_URL, description="The issuer agent host.")


class MindwalkSearchData(Data):
    """One search hit."""

    id: str = Field(description="Id for the fetch tool: facts, financials, events, faq-<n>, filing-<accession> or <accession>/<document>.")
    title: str = Field(description="Title of the hit.")
    url: str = Field(description="Where the hit lives.")
    snippet: str | None = Field(default=None, description="Text around the first match.")
    kind: str | None = Field(default=None, description="What the hit is: facts, faq, filing, press_release and so on.")
    form: str | None = Field(default=None, description="Form type when the hit is a filing or a filed document.")
    accession_number: str | None = Field(default=None, description="Accession number when the hit is a filing or a filed document.")
    date: str | None = Field(default=None, description="Filing date when known.")
    edgar_url: str | None = Field(default=None, description="The source document on EDGAR when the hit is a filed document.")


class MindwalkSearchFetcher(Fetcher[MindwalkSearchQueryParams, list[MindwalkSearchData]]):
    """Calls the ``search`` tool over MCP (stateless streamable HTTP)."""

    @staticmethod
    def transform_query(params: dict[str, Any]) -> MindwalkSearchQueryParams:
        return MindwalkSearchQueryParams(**params)

    @staticmethod
    def extract_data(query: MindwalkSearchQueryParams, credentials: dict[str, str] | None, **kwargs: Any) -> list[dict[str, Any]]:
        payload = call_tool(query.base_url, "search", {"query": query.query})
        if isinstance(payload, dict) and payload.get("error"):
            raise RuntimeError(str(payload["error"]))
        return payload.get("results", []) if isinstance(payload, dict) else payload

    @staticmethod
    def transform_data(query: MindwalkSearchQueryParams, data: list[dict[str, Any]], **kwargs: Any) -> list[MindwalkSearchData]:
        rows = []
        for hit in data:
            meta = hit.get("metadata", {})
            rows.append(
                MindwalkSearchData(
                    id=hit["id"],
                    title=hit.get("title", ""),
                    url=hit.get("url", ""),
                    snippet=hit.get("snippet"),
                    kind=meta.get("kind"),
                    form=meta.get("form"),
                    accession_number=meta.get("accession"),
                    date=meta.get("date"),
                    edgar_url=meta.get("edgar_url"),
                )
            )
        return rows
