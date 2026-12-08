"""OpenBB Platform provider for an issuer agent host: MindWalk Holdings Corp. (Nasdaq: HYFT) by default.

Every model reads public, read-only pages: the company's own published facts, its SEC filings from EDGAR with
each document identified in plain language, and the text of filed documents word for word as filed.
No price data, no estimates, no investment advice, no credentials.
"""

from openbb_core.provider.abstract.provider import Provider

from openbb_mindwalk.models.company_facts import MindwalkCompanyFactsFetcher
from openbb_mindwalk.models.company_filings import MindwalkCompanyFilingsFetcher
from openbb_mindwalk.models.filed_document import MindwalkFiledDocumentFetcher
from openbb_mindwalk.models.filed_documents import MindwalkFiledDocumentsFetcher
from openbb_mindwalk.models.search import MindwalkSearchFetcher

__version__ = "0.1.1"

mindwalk_provider = Provider(
    name="mindwalk",
    website="https://agent.mindwalkai.com/",
    description=(
        "Public investor facts and SEC filings of MindWalk Holdings Corp. (Nasdaq: HYFT), served by the company's own "
        "read-only agent host. Facts with their sources, five years of filings with every document explained, filed "
        "documents word for word, keyword search. Works against any issuer agent with the same layout via base_url."
    ),
    credentials=None,
    fetcher_dict={
        "CompanyFilings": MindwalkCompanyFilingsFetcher,
        "MindwalkCompanyFacts": MindwalkCompanyFactsFetcher,
        "MindwalkFiledDocuments": MindwalkFiledDocumentsFetcher,
        "MindwalkFiledDocument": MindwalkFiledDocumentFetcher,
        "MindwalkSearch": MindwalkSearchFetcher,
    },
    repr_name="MindWalk Investor Facts",
)

__all__ = ["__version__", "mindwalk_provider"]
