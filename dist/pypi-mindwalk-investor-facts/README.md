# mindwalk-investor-facts

A thin Python client for the public investor-facts server of MindWalk Holdings Corp. (Nasdaq: HYFT) at https://agent.mindwalkai.com. One dependency (httpx), no API key, read-only.

Everything the server returns is already public: the company's own published facts, its SEC filings from EDGAR with each document inside identified in plain language, and the text of filed documents word for word as filed. No price data, no estimates, no investment advice.

## Install

```
pip install mindwalk-investor-facts
```

## Use

```python
from mindwalk_investor_facts import InvestorFacts

with InvestorFacts() as api:
    facts = api.facts()  # identity, listing, reporting, products, FAQ, sources, links
    print(facts["legal_name"], facts["ticker"], facts["reporting"]["fiscal_year_end"])

    for filing in api.filings(limit=5, form="6-K"):  # newest first, every document explained
        print(filing["date"], filing["form"], filing["summary"])
        for doc in filing["documents"]:
            print("   ", doc["type"], doc["kind"], doc.get("title"), doc.get("text_url"))

    text = api.document("0001193125-26-483128", "hyft-ex99_1")  # one filed document, as markdown

    for hit in api.search("Ebola vaccine"):  # keyword search over facts, FAQ, filings and document text
        print(hit.id, hit.title, hit.url)
    doc = api.fetch("0001193125-26-473581/hyft-ex99_1")  # the full text behind a search hit
```

Other calls: `describe()`, `filing_index(limit, form)`, `financials()` (as reported, from the filings' XBRL), `upcoming_events()`, `faq()`, `history()`, `tools()`, and `call(name, **arguments)` for any tool the server advertises.

## What it talks to

| Call | Endpoint |
|---|---|
| `facts()` | `GET /facts.json` |
| `filings(limit, form)` | `GET /filings.json` |
| `document(accession, name)` | `GET /filings/<accession>/<name>.md` |
| everything else | `POST /mcp` (Model Context Protocol, streamable HTTP, stateless) |

The OpenAPI description of the JSON pages is at https://agent.mindwalkai.com/openapi.json. The MCP server is listed in the official MCP Registry as `com.mindwalkai/investor-facts`. To connect an assistant instead of writing code, see https://www.mindwalkai.com/connect-your-assistant.

The client is issuer-neutral: `InvestorFacts(base_url="https://agent.example.com")` works against any host that serves the same layout.

## Tests

```
uv run --group dev pytest -q
```

Tests run against a mocked transport and make no network calls.

## About MindWalk

MindWalk Holdings Corp. (NASDAQ: HYFT) is a Bio-Native AI company building the BioIntelligence infrastructure that life sciences AI and agentic AI require. Its HYFT® Technology powers ReefIQ™, the biological data substrate that provides context for life sciences, and LensAI™, the reasoning and application layer for drug discovery. Value compounds in the HYFT representation layer, not in any individual AI model.

SEC filings: https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0001715925

## Licence

Apache License 2.0 for the client code. The filed documents the server returns are public records filed with the U.S. Securities and Exchange Commission, redistributed as filed.
