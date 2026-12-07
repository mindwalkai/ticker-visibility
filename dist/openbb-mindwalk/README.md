# openbb-mindwalk

An [OpenBB Platform](https://github.com/OpenBB-finance/OpenBB) provider extension for the public investor-facts server of MindWalk Holdings Corp. (Nasdaq: HYFT) at https://agent.mindwalkai.com. No API key. Read-only.

Everything it returns is already public: the company's own published facts with the filing behind each one, its SEC filings from EDGAR with every document inside identified in plain language, and the text of filed documents word for word as filed. No price data, no estimates, no investment advice.

## Install

```
pip install openbb-mindwalk
```

Then rebuild the OpenBB static assets once so the new commands appear:

```python
import openbb
openbb.build()
```

## Use

```python
from openbb import obb

obb.mindwalk.facts()                                   # one row: identity, listing, reporting, products, FAQ, sources
obb.mindwalk.filings(form_type="6-K", limit=20)        # one row per filing, documents explained
obb.mindwalk.documents(kind="press_release")           # one row per filed document with its text_url
obb.mindwalk.document(accession_number="0001193125-26-483128", document="hyft-ex99_1")   # the text, as filed
obb.mindwalk.search(query="Ebola vaccine")             # keyword search over facts, FAQ, filings and document text

obb.equity.fundamental.filings(provider="mindwalk")    # the standard CompanyFilings model, when openbb-equity is installed
```

Every command takes `base_url` as well. The layout is issuer-neutral, so `base_url="https://agent.example.com"` reads another issuer's agent host if it serves the same pages.

## Models

| Model | Source on the host | One row per |
|---|---|---|
| `CompanyFilings` (standard) | `GET /filings.json` | filing |
| `MindwalkFiledDocuments` | `GET /filings.json` | document inside a filing |
| `MindwalkFiledDocument` | `GET /filings/<accession>/<document>.md` | the requested document |
| `MindwalkCompanyFacts` | `GET /facts.json` | the company |
| `MindwalkSearch` | `POST /mcp`, tool `search` | search hit |

The OpenAPI description of the pages is at https://agent.mindwalkai.com/openapi.json. The same data is an MCP server for assistants (listed in the official MCP Registry as `com.mindwalkai/investor-facts`) and a pip client, `mindwalk-investor-facts`, for plain Python.

## Tests

```
uv run --with . --with pytest pytest -q
```

Tests run against a mocked transport and make no network calls.

## About MindWalk

MindWalk Holdings Corp. (NASDAQ: HYFT) is a Bio-Native AI company building the BioIntelligence infrastructure that life sciences AI and agentic AI require. Its HYFT® Technology powers ReefIQ™, the biological data substrate that provides context for life sciences, and LensAI™, the reasoning and application layer for drug discovery. Value compounds in the HYFT representation layer, not in any individual AI model.

SEC filings: https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0001715925

## Licence

Apache License 2.0 for this extension. The filed documents it returns are public records filed with the U.S. Securities and Exchange Commission, redistributed as filed.
