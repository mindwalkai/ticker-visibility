"""Thin client for the public investor-facts server of MindWalk Holdings Corp. (Nasdaq: HYFT).

Everything the server returns is already public: the company's own published facts, its SEC filings from
EDGAR with each document identified in plain language, and the text of filed documents word for word.
No price data, no estimates, no investment advice. No API key.

    from mindwalk_investor_facts import InvestorFacts

    with InvestorFacts() as api:
        facts = api.facts()                       # dict: identity, listing, reporting, products, FAQ, sources
        filings = api.filings(limit=20, form="6-K")  # list of filings with their documents explained
        hits = api.search("Ebola vaccine")        # keyword search over facts, FAQ, filings and document text
        doc = api.fetch(hits[0].id)               # the full text behind a search hit
        text = api.document("0001193125-26-483128", "hyft-ex99_1")  # one filed document as markdown
"""

from mindwalk_investor_facts.client import (
    DEFAULT_BASE_URL,
    Document,
    InvestorFacts,
    InvestorFactsError,
    SearchHit,
    Tool,
)

__all__ = ["DEFAULT_BASE_URL", "Document", "InvestorFacts", "InvestorFactsError", "SearchHit", "Tool"]
__version__ = "0.1.0"
