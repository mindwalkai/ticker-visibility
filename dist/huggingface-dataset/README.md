---
pretty_name: "MindWalk Holdings Corp. (Nasdaq: HYFT): SEC filings as filed, 2021 to present"
language:
- en
license: other
license_name: sec-public-filings
license_link: LICENSE.md
tags:
- finance
- sec-filings
- edgar
- investor-relations
- press-releases
- financial-statements
- biotech
- HYFT
- MindWalk
annotations_creators:
- no-annotation
language_creators:
- found
multilinguality:
- monolingual
size_categories:
- n<1K
source_datasets:
- original
task_categories:
- text-retrieval
- question-answering
- summarization
configs:
- config_name: documents
  default: true
  data_files:
  - split: train
    path: data/documents.jsonl
- config_name: filings
  data_files:
  - split: train
    path: data/filings.jsonl
---

# MindWalk Holdings Corp. (Nasdaq: HYFT): SEC filings as filed, 2021 to present

Every filing MindWalk Holdings Corp. made with the U.S. Securities and Exchange Commission since 2021-12-07, with each document inside identified in plain language, and the full text of press releases, shareholder letters, financial statements, management's discussion and analysis and meeting materials word for word as filed, converted to markdown. The company was formerly named ImmunoPrecise Antibodies Ltd. Public records, redistributed as filed; the EDGAR source is linked from every row. No price data, no estimates, no investment advice.

This is the same corpus the company's investor agent serves at https://agent.mindwalkai.com (`/filings.json`, `/filings/<accession>/<document>.md`, `/llms-full.txt`, `/dataset.jsonld`), packaged for `datasets`, pandas and anything else that reads JSON Lines. The host is the source of truth; this repository is rebuilt from it.

## Contents

| File | Rows | What |
|---|---|---|
| `data/documents.jsonl` | 280 | One row per filed document whose text the host serves, with the full text |
| `data/filings.jsonl` | 231 | One row per filing: form, date, accession, summary, every document inside (no text) |
| `data/facts.json` | 1 | The company facts page, each fact with the filing that states it |
| `data/dataset.jsonld` | 1 | The schema.org Dataset and WebAPI description of the corpus, as served |
| `data/manifest.json` | 1 | Build time, counts, coverage, forms, kinds, source URLs |

Coverage at the last build: filings from 2021-12-07 to 2026-12-01; 280 documents, about 8.1 million characters. Forms covered: 6-K, 6-K/A, 20-F, 20-F/A, 40-F, F-3, F-3/A, 424B5, S-8 (the filings index also lists CORRESP, UPLOAD, EFFECT, D, SC 13D and SC 13G filings, whose documents are not served as text). Figures update with each rebuild; `data/manifest.json` is authoritative.

### `documents` fields

| Field | Type | Meaning |
|---|---|---|
| `id` | string | `<accession>/<document>`, the id the host's `fetch` tool accepts |
| `accession` | string | EDGAR accession number of the filing |
| `form` | string | Form type of the filing (6-K, 20-F, 40-F, F-3, 424B5, S-8) |
| `filing_date` | string | Filing date, ISO 8601 |
| `period` | string or null | Period of report when the filing states one |
| `seq` | string | Sequence of the document inside the filing |
| `type` | string | EDGAR document type, such as EX-99.1 |
| `kind` | string | What the document is: press_release, earnings_release, shareholder_letter, exhibit_99, interim_financial_statements, annual_financial_statements, mdna, annual_report, circular, voting_results_report, material_change_report, appointment_release, corporate_identity_release, listing_notice_release, prospectus_supplement, shelf_registration |
| `what` | string | The same, in plain language |
| `title` | string or null | Document title when it has one |
| `edgar_url` | string | The document on EDGAR |
| `filing_index_url` | string | The filing index on EDGAR |
| `text_url` | string | The document's text page on the host |
| `text` | string | The document, word for word as filed, as markdown. The first lines are a provenance header added by the host; the filed text follows the horizontal rule |
| `characters` | integer | Length of `text` |

### `filings` fields

`form`, `date`, `accession`, `index_url`, `form_explained`, `period`, `summary`, and `documents`, a list of every document in the filing (`seq`, `type`, `edgar_description`, `kind`, `what`, `title`, `url`, and `text_url` where the text is served).

## Load

```python
from datasets import load_dataset

docs = load_dataset("mindwalkai/hyft-sec-filings", "documents", split="train")
releases = docs.filter(lambda row: row["kind"] in ("press_release", "earnings_release"))
print(releases[0]["title"], releases[0]["edgar_url"])

filings = load_dataset("mindwalkai/hyft-sec-filings", "filings", split="train")
```

```python
import pandas as pd
docs = pd.read_json("hf://datasets/mindwalkai/hyft-sec-filings/data/documents.jsonl", lines=True)
```

## Provenance and rebuild

Source: EDGAR, https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0001715925, read through the company's own agent host, which converts each filed HTML document to markdown without changing wording or figures. `build_dataset.py` in this repository regenerates every file from the live host with the standard library only:

```
python build_dataset.py --out data
```

The host adds new filings within hours of their appearance on EDGAR; this repository is rebuilt on a schedule after that.

## Not in this dataset

No share prices, trading volumes, estimates, ratings or commentary. Cover pages, officer certifications and contracts are indexed in `filings.jsonl` with their EDGAR links but their text is not served. Documents filed by third parties about the company (Schedule 13D and 13G) are indexed, not served.

## About MindWalk

MindWalk Holdings Corp. (NASDAQ: HYFT) is a Bio-Native AI company building the BioIntelligence infrastructure that life sciences AI and agentic AI require. Its HYFT® Technology powers ReefIQ™, the biological data substrate that provides context for life sciences, and LensAI™, the reasoning and application layer for drug discovery. Value compounds in the HYFT representation layer, not in any individual AI model.

The same data for assistants: MCP server at https://agent.mindwalkai.com/mcp (official MCP Registry name `com.mindwalkai/investor-facts`), how to connect at https://www.mindwalkai.com/connect-your-assistant. For Python: `pip install mindwalk-investor-facts`. For OpenBB: `pip install openbb-mindwalk`.

## Licence

The texts are public records filed with the U.S. Securities and Exchange Commission, redistributed as filed; see `LICENSE.md`. The build script is Apache License 2.0; this card is CC0 1.0.
