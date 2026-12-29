# ticker-visibility: the investor-facts server of MindWalk Holdings Corp. (Nasdaq: HYFT)

[![MindWalk Investor Facts MCP server](https://glama.ai/mcp/servers/mindwalkai/ticker-visibility/badges/score.svg)](https://glama.ai/mcp/servers/mindwalkai/ticker-visibility)

A listed company's facts, served by the company itself, in the formats that assistants, trading bots and quant pipelines read. This repository is the server behind **https://agent.mindwalkai.com** and the tooling around it. Everything it serves is already public: the company's own published facts with the SEC filing behind each one, five years of filings from EDGAR with every document inside identified in plain language, and the text of filed documents word for word as filed. No price data, no estimates, no investment advice, no sign-in.

## What is at agent.mindwalkai.com

| Path | What it is | Who reads it |
|---|---|---|
| `/mcp` | MCP server (streamable HTTP, stateless, no authentication), 12 read-only tools | Claude, ChatGPT, Copilot, Cursor and any other MCP client; bots built on MCP |
| `/facts.json`, `/facts.md` | The published facts: identity, listing, reporting, products, FAQ, corporate history, sources | Programs and people |
| `/filings.json`, `/filings.md` | Five years of SEC filings, newest first, each document inside explained | Programs and people |
| `/filings/<accession>/<document>.md` | One filed document, word for word, converted to markdown with its EDGAR link | Anything that follows the index |
| `/openapi.json` | OpenAPI 3.1 description of the JSON pages | Custom GPT Actions, Copilot plugins, Gemini function declarations |
| `/.well-known/agent-card.json`, `/a2a` | A2A agent card and JSON-RPC endpoint | A2A agents and registries |
| `/mcp/server-card`, `/.well-known/ai-catalog.json` | MCP server card (SEP-2127) and the AI Catalog that indexes it with the agent card and the documents | Server-card clients, PulseMCP and other directories |
| `/.well-known/security.txt` | RFC 9116 security contact | Security researchers |
| `/llms.txt`, `/llms-full.txt` | The facts, the filing index and the newest documents in one file | LLM crawlers |
| `/dataset.jsonld`, `/dataset` | schema.org Dataset and WebAPI markup for the corpus | Dataset search engines |
| `/sitemap.xml`, `/robots.txt` | Every page, with AI crawlers named and allowed | Search engines |

### Tools over MCP

`describe`, `recent_filings`, `filing_index` (optional form filter), `filing_text`, `financials` (as reported, from each filing's XBRL), `press_releases`, `history`, `upcoming_events`, `faq`, `search`, `fetch`, and, only when the host sets a model key, `ask` (answers only from the published facts; without a key the tool is not registered at all). Every tool is annotated read-only and idempotent. `search` and `fetch` are named for retrieval clients such as ChatGPT deep research.

### Keeps itself current

The server follows the issuer's EDGAR feed on its own. Every ten minutes it checks for a new accession; when one appears it clears the filings, press, financials, filing index and events caches, reads them again, and pings IndexNow. Results-call dates come from the filed 6-K announcements themselves (a reschedule wins over the original), so `upcoming_events` and the facts pages carry the date the company filed, with the EDGAR link as the source. All EDGAR reads go through one process-wide pacer so the host stays under the SEC rate limit. `/healthz` reports the newest filing seen, the last check and the last new filing.

### Try it

```bash
curl https://agent.mindwalkai.com/facts.json
curl "https://agent.mindwalkai.com/filings.json?limit=5&form=6-K"
curl https://agent.mindwalkai.com/filings/0001193125-26-483128/hyft-ex99_1.md

# one MCP tool call, no handshake needed
curl -X POST https://agent.mindwalkai.com/mcp \
  -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search","arguments":{"query":"Ebola vaccine"}}}'
```

```python
pip install mindwalk-investor-facts

from mindwalk_investor_facts import InvestorFacts
with InvestorFacts() as api:
    facts = api.facts()
    filings = api.filings(limit=5, form="6-K")
    hits = api.search("Ebola vaccine")
    text = api.fetch(hits[0].id).text
```

To add the server to an assistant without writing code: https://www.mindwalkai.com/connect-your-assistant. The server is listed in the official MCP Registry as `com.mindwalkai/investor-facts`.

One click in an editor:

[![Install in Cursor](https://cursor.com/deeplink/mcp-install-dark.svg)](https://cursor.com/en/install-mcp?name=mindwalk-investor-facts&config=eyJ1cmwiOiJodHRwczovL2FnZW50Lm1pbmR3YWxrYWkuY29tL21jcCJ9) [![Install in VS Code](https://img.shields.io/badge/VS_Code-Install_Server-0098FF?style=flat-square&logo=visualstudiocode&logoColor=white)](https://insiders.vscode.dev/redirect/mcp/install?name=mindwalk-investor-facts&config=%7B%22type%22%3A%22http%22%2C%22url%22%3A%22https%3A%2F%2Fagent.mindwalkai.com%2Fmcp%22%7D) [![Install in VS Code Insiders](https://img.shields.io/badge/VS_Code_Insiders-Install_Server-24bfa5?style=flat-square&logo=visualstudiocode&logoColor=white)](https://insiders.vscode.dev/redirect/mcp/install?name=mindwalk-investor-facts&config=%7B%22type%22%3A%22http%22%2C%22url%22%3A%22https%3A%2F%2Fagent.mindwalkai.com%2Fmcp%22%7D&quality=insiders)

Or by hand, in Cursor's `mcp.json` or VS Code's `mcp.json` (`type: http`):

```json
{ "mcpServers": { "mindwalk-investor-facts": { "url": "https://agent.mindwalkai.com/mcp" } } }
```

## The same data in other channels

| Channel | Where | Source in this repository |
|---|---|---|
| Python client | PyPI `mindwalk-investor-facts` | `dist/pypi-mindwalk-investor-facts/` |
| OpenBB Platform provider | PyPI `openbb-mindwalk` | `dist/openbb-mindwalk/` |
| Dataset of the filed documents | Hugging Face `mindwalkai/hyft-sec-filings` | `dist/huggingface-dataset/` (builder and card; data rebuilt from the host) |
| Claude Desktop extension | `mindwalk-investor-facts.mcpb` | `dist/mcpb/` |
| Awesome lists | awesome-mcp-servers, awesome-remote-mcp-servers | `dist/awesome-mcp-servers/PR.md` |
| Agent skill (Agent Skills standard, drop into `~/.agents/skills/`) | this repository | `skills/hyft-investor-facts/SKILL.md` |
| Skill proposed to anthropics/financial-services | pull request, pending | `dist/financial-services/` |

## How it works

One canonical profile, `company/hyft.yaml`, holds the facts. Each fact cites the filing it comes from. Everything else renders from that file, or is read live from EDGAR. The sections the company releases only with its quarterly results (share structure, registration statements, corrections to third-party data) live in a sibling file, `company/hyft.gated.yaml`, which this repository does not track. The loader merges it when it sits next to the profile; without it those sections are simply absent and the three tools that serve them are not offered. The server carries no company-specific logic: a second issuer is a second profile YAML, its own container and hostname.

```powershell
uv sync
uv run tv serve  --profile company/hyft.yaml --port 8000                 # the server, at http://127.0.0.1:8000/mcp and the pages above
uv run tv render --profile company/hyft.yaml --base-url https://www.example.com --agent-base-url https://agent.example.com --out out/publish
                                                                          # static set for a CMS host, linking to the MCP server on a separate agent host
uv run tv audit  --profile company/hyft.yaml                              # fetch public surfaces, score the hard gates, write out/HYFT-scorecard.md
uv run tv probe  --profile company/hyft.yaml                              # ask an assistant what a trader would ask, grade the answers against the profile
uv run tv preflight                                                       # before a quarterly release: is the 6-K on EDGAR, what does its XBRL report
uv run tv metrics                                                         # append today's row of server calls and volume to out/metrics/
uv run tv tape                                                            # append FINRA off-exchange rows
uv run tv digest                                                          # weekly markdown from the metrics, tape and probe logs (Monday task)
uv run tv probe-log chatgpt 3 answer.txt --source https://...                # grade and log one hand-run assistant answer
```

| Piece | Path | Purpose |
|---|---|---|
| Canonical profile | `company/<ticker>.yaml` | The one place facts live. `citations` ties each fact to the filing it comes from; `history` lists dated corporate events with sources; `needs_confirmation` lists fields still sourced from third parties. |
| Server | `ticker_visibility/server/` | The MCP server and HTTP pages: EDGAR reads with caching, the five-year filing index with each exhibit classified, HTML-to-markdown conversion of filed documents, XBRL instance reading, search and fetch, A2A, discovery files, request counters, IndexNow submission. |
| Render | `ticker_visibility/render/` | Pure functions from profile to `facts.json`, `facts.md`, `llms.txt`, `organization.jsonld`, agent card, server card, ARD, AI Catalog, security.txt, boilerplate. |
| Audit | `ticker_visibility/audit/` | Fetches public data pages and scores identity consistency, profile completeness, reporting cadence and broker flags. |
| Probe | `ticker_visibility/probe/` | Runs retail-style prompts through an assistant with web search and grades each answer against the profile. |
| Metrics and tape | `ticker_visibility/metrics.py`, `tape.py` | Daily CSV rows: server request counters, probe visibility, consolidated and off-exchange volume from FINRA public files. |
| Digest and probe log | `ticker_visibility/digest.py`, `probe/log.py` | `tv digest` renders the week (requests, tool calls, top agents since the last restart, volume, off-exchange share, probe results, distribution counts from PyPI, Hugging Face and GitHub, and the investor site from the GA4 Data API when `TV_GA4_KEY_FILE` and `TV_GA4_PROPERTY` are set: sessions, users, page views, sessions referred by AI assistants by source, Google's own AI Assistant channel, each against the week before) to `out/metrics/<TICKER>-weekly-<date>.md`; `tv probe-log` grades an answer pasted from a consumer assistant (company named, ticker given, stale name, our host cited) into `out/metrics/<TICKER>-probe-log.csv`. |
| Pre-flight | `ticker_visibility/preflight.py` | Quarterly release checklist against EDGAR. |

Deploy configs: `Dockerfile`, `fly.toml` (Fly.io, with a small volume for the crawl cache and counters), `render.yaml`. The container runs `tv serve` with no arguments and reads its settings from the environment.

## Configuration

Nothing is required to run `serve`, `audit` or `render`. Names only; values live in the host's secret store.

| Variable | Used by | Notes |
|---|---|---|
| `SEC_USER_AGENT` | `serve`, `audit` | EDGAR asks automated clients to identify themselves: company name and a contact address |
| `TV_HOST`, `PORT`, `TV_BASE_URL`, `TV_PROFILE` | `serve` | Bind address, port, public URL, profile path |
| `TV_CACHE_DIR` | `serve` | Where the filing crawl, converted texts and counters persist; unset falls back to the user cache directory |
| `INDEXNOW_KEY` | `serve` | When set, new pages are submitted to IndexNow; the key is public by design (served at `/<key>.txt`) |
| `PRE_Q2_GATE` | `serve` | Default on; set to 0 to release the fields gated until the next quarterly release |
| `ANTHROPIC_API_KEY` | `probe`, `serve` (`ask`) | Optional. Without it `serve` does not register the `ask` tool |
| `ALPACA_API_KEY`, `ALPACA_SECRET_KEY` | `audit` | Optional broker asset flags |

## Tests

```powershell
uv run pytest -q
uvx ruff check
```

Parsers are tested on captured filing text, gates on synthetic observations, renderers on the HYFT profile, the server on an in-process client. No test touches the network. Tests that need the gated companion file skip themselves in a checkout that does not have it.

## Adding a company

Copy `company/hyft.yaml`, fill it from filings and the company's own materials, list anything taken from vendors under `needs_confirmation`, then run `audit`, `render` and `serve`. Anything you want to keep out of your own public tree can go in `<profile>.gated.yaml` next to it, with top-level keys the profile itself does not use. The layout the server exposes (facts page, filing index, verbatim documents, MCP tools, agent card, OpenAPI file) is the same for every issuer, so clients written against one host work against the next.

## About MindWalk

MindWalk Holdings Corp. (NASDAQ: HYFT) is a Bio-Native AI company building the BioIntelligence infrastructure that life sciences AI and agentic AI require. Its HYFT® Technology powers ReefIQ™, the biological data substrate that provides context for life sciences, and LensAI™, the reasoning and application layer for drug discovery. Value compounds in the HYFT representation layer, not in any individual AI model.

Investor relations: https://ir.mindwalkai.com/. SEC filings: https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0001715925.

## Licence

Apache License 2.0 for the code (see `LICENSE`). The filed documents the server serves are public records filed with the U.S. Securities and Exchange Commission, redistributed as filed. HYFT® is a registered trademark of MindWalk Holdings Corp.; LensAI™ and ReefIQ™ are trademarks of MindWalk Holdings Corp. or its subsidiaries.
