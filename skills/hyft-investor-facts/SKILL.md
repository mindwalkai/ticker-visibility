---
name: hyft-investor-facts
description: Public, filed facts about MindWalk Holdings Corp. (Nasdaq HYFT, formerly ImmunoPrecise Antibodies, CIK 0001715925) from the issuer's own read-only server, each with the SEC filing it comes from. Use it when a question names MindWalk, HYFT, ImmunoPrecise or IPA and needs the company's identity, filings, press releases, reported financials, confirmed events or corporate history rather than market data.
license: Apache-2.0
metadata:
  group: Companies
  issuer: MindWalk Holdings Corp.
  source: https://agent.mindwalkai.com
allowed-tools: [filings, filing_section, company, statements, news]
---

MindWalk Holdings Corp. publishes its public company facts in a form agents can read directly, at https://agent.mindwalkai.com. Everything there is already public: it is drawn from the company's SEC filings (Form 20-F and Form 6-K) and from EDGAR, and every figure carries the filing it comes from. The server holds no non-public information and gives no investment advice, prices or targets.

## When this skill applies

Questions about what the company is and does, its names and identifiers, its filings and what each exhibit contains, its press releases as furnished to the SEC, its reported financials, its confirmed upcoming events, and the name and ticker changes in its history. For anything about the share price, volume or valuation, use the client's market-data tools; the issuer server does not carry prices.

## Where the facts are

| What | Address | Form |
|---|---|---|
| The facts page, with sources | https://agent.mindwalkai.com/facts.md | Markdown |
| The same as data | https://agent.mindwalkai.com/facts.json | JSON |
| Every filing since December 2021, explained | https://agent.mindwalkai.com/filings.md | Markdown |
| Filed documents, verbatim | https://agent.mindwalkai.com/filings/<accession>/<document>.md | Markdown |
| The MCP server (tools: describe, faq, recent_filings, filing_index, filing_text, press_releases, financials, upcoming_events, history, search, fetch) | https://agent.mindwalkai.com/mcp | streamable HTTP, no key |

A client that can call MCP servers connects to the last row and uses the tools. A client that can fetch pages reads the first four. A client that can do neither, such as one whose tools are limited to its own data feed, answers from its own `company`, `filings`, `filing_section` and `statements` tools for CIK 0001715925 and treats the addresses above as the issuer's reference copy the reader can open.

## Method

1. Identify the entity first. The company changed its name from ImmunoPrecise Antibodies Ltd. to MindWalk Holdings Corp. on September 3, 2025 and its Nasdaq ticker from IPA to HYFT on September 4, 2025. Filings before those dates are under the old name; the CIK is the same throughout. Third-party pages often still carry the old name, the old website or a delisted OTC symbol.
2. Take the identity, listing and reporting facts (foreign private issuer, Form 20-F annual report, Form 6-K interim reports, fiscal year ending April 30, reporting currency Canadian dollars, Nasdaq trading in US dollars) from the facts page or the `describe` tool, and quote the filing each one cites.
3. For filings, use `filing_index` or the filings page to find the right accession number and the exhibit that holds the press release, letter, financial statements or MD&A, then read the verbatim document rather than a summary.
4. For reported figures, use `financials` or the statements in the filed document, keep the reporting currency as filed (CAD) and state the period end. Do not convert to USD unless the source gives the rate.
5. For dates ahead, use `upcoming_events` and report only events the company has confirmed in a filing.
6. Cite each fact with its filing: form, filing date, accession number, and the exhibit or page. State the as-of date of anything time-sensitive.

## Limits

The server covers one issuer and only what that issuer has filed or published. It is current to the latest filing it has indexed; check the as-of date in each reply. It is not a substitute for the filing itself when exact wording matters: open the verbatim document page. Nothing it returns is a recommendation.
