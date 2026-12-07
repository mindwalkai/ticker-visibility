# MindWalk Investor Facts, Claude Desktop extension

A one-click install of the public investor-facts MCP server of MindWalk Holdings Corp. (Nasdaq: HYFT) for Claude Desktop. The bundle contains no server of its own: it ships `mcp-remote`, which bridges Claude Desktop's local stdio transport to the hosted streamable HTTP endpoint at https://agent.mindwalkai.com/mcp.

Everything the server returns is already public: the company's own published facts with sources, its SEC filings from EDGAR with every document explained, filed documents word for word, and a keyword search. No price data, no estimates, no investment advice. No sign-in.

## Install

Download `mindwalk-investor-facts.mcpb` and open it with Claude Desktop (Settings, Extensions, Install Extension). Node.js 18 or newer is used by Claude Desktop to run the bridge; Claude Desktop ships its own.

Claude Desktop can also add the hosted server without this bundle: Settings, Connectors, Add custom connector, URL `https://agent.mindwalkai.com/mcp`. The bundle exists for users who prefer a file they can install from a page.

## Build

```
npm install --omit=dev
npx @anthropic-ai/mcpb validate manifest.json
npx @anthropic-ai/mcpb pack . mindwalk-investor-facts.mcpb
```

`manifest.json` follows the MCPB manifest specification version 0.3. `mcp-remote` is pinned in `package.json`.

## About MindWalk

MindWalk Holdings Corp. (NASDAQ: HYFT) is a Bio-Native AI company building the BioIntelligence infrastructure that life sciences AI and agentic AI require. Its HYFT® Technology powers ReefIQ™, the biological data substrate that provides context for life sciences, and LensAI™, the reasoning and application layer for drug discovery. Value compounds in the HYFT representation layer, not in any individual AI model.
