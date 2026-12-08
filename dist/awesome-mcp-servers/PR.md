# Pull requests to the awesome lists

Two lists, two PRs, both maintained by punkpeye on GitHub. Each is one added line in `README.md`, alphabetical within its section. Open the fork and the PR from the company's GitHub account after the public repository exists (the first list links to a repository; its contributing rules require a Glama badge or backlink in that repository's README, which the README already carries).

The repository path is mindwalkai/ticker-visibility.

State 2026-12-08: both upstream repositories are forked under the company's GitHub organisation (`mindwalkai/awesome-mcp-servers`, `mindwalkai/awesome-remote-mcp-servers`) and each fork carries the branch `add-mindwalk-investor-facts` with the one-line change below, committed as MindWalk Holdings Corp. The first pull request was opened on 2026-12-08: https://github.com/punkpeye/awesome-mcp-servers/pull/22240 (one line, placement verified against the upstream README of that day). The second: on 2026-12-08 the website backlink went live (https://www.mindwalkai.com/connect-your-assistant, section "Where it is listed", linking https://glama.ai/mcp/connectors/com.mindwalkai/investor-facts), the opening account starred the upstream repository, the fork branch was confirmed mergeable against upstream main with the entry between "Midpoint Card Prices" and "MiningBridge Intelligence", and the pull request form was filled from the compare page (title below; body follows the upstream template: Server, Endpoint, Backlink, four checked boxes). Opened by the user on 2026-12-08 as https://github.com/punkpeye/awesome-remote-mcp-servers/pull/7613 (one entry under Finance, awaiting the maintainer). Opening them is done from the compare pages, signed in as the company account:

- https://github.com/punkpeye/awesome-mcp-servers/compare/main...mindwalkai:awesome-mcp-servers:add-mindwalk-investor-facts
- https://github.com/punkpeye/awesome-remote-mcp-servers/compare/main...mindwalkai:awesome-remote-mcp-servers:add-mindwalk-investor-facts

Upstream rules read on 2026-12-08 that still need the user before the PRs can merge:

1. awesome-mcp-servers requires a backlink to the server's own Glama listing at glama.ai/mcp/servers/mindwalkai/ticker-visibility. The README badge points there, but the listing does not exist yet (the badge renders "not listed"); the repository has to be added on glama.ai first ("Add Server" on https://glama.ai/mcp/servers, a signed-in action).
2. awesome-remote-mcp-servers only merges when a page on the company's own website links to the Glama connector page https://glama.ai/mcp/connectors/com.mindwalkai/investor-facts (a GitHub README does not count); the connect page is the natural place, and the PR description must name that page. The account opening the PR must also have starred the upstream repository. The description is limited to 120 characters and must end with a period; the line below is 117.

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
  🔓 - MindWalk Holdings Corp. (Nasdaq: HYFT) facts and SEC filings from the issuer: sources, filings explained, verbatim text.
```

If the Glama connector page under that name does not exist yet, drop the badge line; the list accepts entries without one.

PR title: `Add MindWalk Investor Facts (HYFT) to Finance`

PR description: the same text as above, with "remote" in place of "self-hostable" in the third bullet.

## Checks before opening

- Both descriptions are factual, carry no price or valuation language and no analyst mention, and use no em dashes.
- The link targets answer 200: https://agent.mindwalkai.com/mcp (POST), https://www.mindwalkai.com/connect-your-assistant, the repository.
- Alphabetical placement verified against the live README at the time of the PR (both lists change daily).
