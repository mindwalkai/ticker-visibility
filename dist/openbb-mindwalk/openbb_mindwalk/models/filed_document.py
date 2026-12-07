"""One filed document, word for word as filed, as markdown."""

from __future__ import annotations

from typing import Any

from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field

from openbb_mindwalk.utils import DEFAULT_BASE_URL, get_text


class MindwalkFiledDocumentQueryParams(QueryParams):
    """Which document: the accession number and the document name shown by the documents fetcher."""

    accession_number: str = Field(description="EDGAR accession number, such as 0001193125-26-483128.")
    document: str = Field(description="Document name as in the text_url, with or without .md, such as hyft-ex99_1.")
    base_url: str = Field(default=DEFAULT_BASE_URL, description="The issuer agent host.")


class MindwalkFiledDocumentData(Data):
    """The document text with its provenance."""

    accession_number: str = Field(description="EDGAR accession number.")
    document: str = Field(description="Document name.")
    url: str = Field(description="Where the text was read from.")
    characters: int = Field(description="Length of the text.")
    text: str = Field(description="The document, word for word as filed, converted to markdown. Layout differs from the filing; wording and figures do not.")


class MindwalkFiledDocumentFetcher(Fetcher[MindwalkFiledDocumentQueryParams, list[MindwalkFiledDocumentData]]):
    """Reads ``/filings/<accession>/<document>.md``."""

    @staticmethod
    def transform_query(params: dict[str, Any]) -> MindwalkFiledDocumentQueryParams:
        return MindwalkFiledDocumentQueryParams(**params)

    @staticmethod
    def extract_data(query: MindwalkFiledDocumentQueryParams, credentials: dict[str, str] | None, **kwargs: Any) -> dict[str, Any]:
        name = query.document.strip()
        name = name[: -len(".md")] if name.endswith(".md") else name
        path = f"/filings/{query.accession_number.strip()}/{name}.md"
        return {
            "accession_number": query.accession_number.strip(),
            "document": name,
            "url": f"{query.base_url.rstrip('/')}{path}",
            "text": get_text(query.base_url, path),
        }

    @staticmethod
    def transform_data(query: MindwalkFiledDocumentQueryParams, data: dict[str, Any], **kwargs: Any) -> list[MindwalkFiledDocumentData]:
        return [MindwalkFiledDocumentData(characters=len(data["text"]), **data)]
