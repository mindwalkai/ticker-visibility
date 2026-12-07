# Pull requests to the awesome lists

Two lists, two PRs, both maintained by punkpeye on GitHub. Each is one added line in `README.md`, alphabetical within its section. Open the fork and the PR from the company's GitHub account after the public repository exists (the first list links to a repository; its contributing rules require a Glama badge or backlink in that repository's README, which the README already carries).

The repository path is mindwalkai/ticker-visibility.

## 1. awesome-mcp-servers (https://github.com/punkpeye/awesome-mcp-servers)

Section: `### 💰 Finance & Fintech`. Legend: 🐍 Python, ☁️ cloud service, 🏠 local service, 🍎 🪟 🐧 platforms.

Line to add (alphabetical by repository owner):

```markdown
- [mindwalkai/ticker-visibility](https://github.com/mindwalkai/ticker-visibility) [![mindwalkai/ticker-visibility MCP server](https://glama.ai/mcp/servers/mindwalkai/ticker-visibility/badges/score.svg)](https://glama.ai/mcp/servers/mindwalkai/ticker-visibility) 🐍 ☁️ 🏠 🍎 🪟 🐧 - Read-only investor facts of MindWalk Holdings Corp. (Nasdaq: HYFT) from the company itself: published facts with their SEC sources, five years of EDGAR filings with every document explained, filed documents word for word, keyword search and fetch. No API key, no price data. Hosted at agent.mindwalkai.com/mcp; one profile YAML per issuer to self-host.
```

PR title: `Add MindWalk Investor Facts (issuer-published SEC filings, HYFT)`

PR description:

```
Adds the investor-facts MCP server of MindWalk Holdings Corp. (Nasdaq: HYFT) under Finance & Fintech.

- Published by the issuer; serves only public information: the company's own facts with the filing behind each one, five years of SEC filings from EDGAR with each document identified in plain language, the text of filed documents word for word, and search/fetch.
- Read-only, no authentication, no price data, no investment advice.
- Hosted endpoint: https://agent.mindwalkai.com/mcp (streamable HTTP); self-hostable from the repository with one profile YAML per issuer.
- Listed in the official MCP Registry as com.mindwalkai/investor-facts.
- Glama backlink: the repository README carries the Glama listing badge.
```

## 2. awesome-remote-mcp-servers (https://github.com/punkpeye/awesome-remote-mcp-servers)

Section: `### 💰 Finance`. Legend: 🔓 no authentication. Entries are three lines: name with a documentation link and the endpoint in backticks, the Glama connector badge, then the auth icon and one short description.

Lines to add (alphabetical by name, so between entries starting with "Mi" and "Mo"):

```markdown
- [MindWalk Investor Facts](https://www.mindwalkai.com/connect-your-assistant) `https://agent.mindwalkai.com/mcp`
  [![MindWalk Investor Facts MCP connector](https://glama.ai/mcp/connectors/com.mindwalkai/investor-facts/badges/score.svg)](https://glama.ai/mcp/connectors/com.mindwalkai/investor-facts)
  🔓 - Issuer-published facts and SEC filings of MindWalk Holdings Corp. (Nasdaq: HYFT): sources, five years of EDGAR filings explained, filed documents verbatim, search. No price data.
```

If the Glama connector page under that name does not exist yet, drop the badge line; the list accepts entries without one.

PR title: `Add MindWalk Investor Facts (HYFT) to Finance`

PR description: the same text as above, with "remote" in place of "self-hostable" in the third bullet.

## Checks before opening

- Both descriptions are factual, carry no price or valuation language and no analyst mention, and use no em dashes.
- The link targets answer 200: https://agent.mindwalkai.com/mcp (POST), https://www.mindwalkai.com/connect-your-assistant, the repository.
- Alphabetical placement verified against the live README at the time of the PR (both lists change daily).
