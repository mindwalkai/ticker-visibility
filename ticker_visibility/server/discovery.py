"""Discovery surfaces beyond MCP: robots with crawler names and content signals, OpenAPI for the JSON pages,
schema.org Dataset markup for the filed-document corpus, and llms-full.txt with the newest documents inline."""

from __future__ import annotations

import html
import json
from typing import Any

from ticker_visibility.model import CompanyProfile
from ticker_visibility.render.surfaces import (
    AGENT_CARD_PATH,
    FACTS_JSON_PATH,
    FACTS_MD_PATH,
    FILINGS_HISTORY_YEARS,
    FILINGS_JSON_PATH,
    FILINGS_MD_PATH,
    JSONLD_PATH,
    LLMS_TXT_PATH,
    MCP_PATH,
    SERVER_CARD_PATH,
)
from ticker_visibility.server.filing_index import MAX_LIMIT
from ticker_visibility.server.filing_text import TEXT_PREFIX

OPENAPI_PATH = "/openapi.json"
DATASET_PATH = "/dataset"
DATASET_JSONLD_PATH = "/dataset.jsonld"
LLMS_FULL_PATH = "/llms-full.txt"
SITEMAP_PATH = "/sitemap.xml"
METRICS_PATH = "/metrics.json"
API_VERSION = "0.2.0"
LLMS_FULL_MAX_BYTES = 2_000_000
CONTENT_SIGNAL = "search=yes, ai-input=yes, ai-train=yes"
# Crawlers that feed AI assistants and the search indexes they retrieve from. Each is allowed everything, by name.
AI_CRAWLERS: tuple[str, ...] = (
    "GPTBot",
    "OAI-SearchBot",
    "ChatGPT-User",
    "ClaudeBot",
    "Claude-SearchBot",
    "Claude-User",
    "PerplexityBot",
    "Perplexity-User",
    "Google-Extended",
    "Googlebot",
    "bingbot",
    "Amazonbot",
    "Applebot",
    "Applebot-Extended",
    "CCBot",
    "Bytespider",
    "meta-externalagent",
    "DuckAssistBot",
)
EDGAR_BROWSE = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}"


def _root(base_url: str) -> str:
    return base_url.rstrip("/")


def _edgar(profile: CompanyProfile) -> str:
    return EDGAR_BROWSE.format(cik=profile.listing.cik)


def render_robots(base_url: str, profile: CompanyProfile) -> str:
    root = _root(base_url)
    named = "\n".join(f"User-agent: {name}" for name in AI_CRAWLERS)
    return (
        f"# {profile.legal_name} ({profile.listing.exchange_display}: {profile.ticker}) agent host: public company facts and SEC filings, served as filed.\n"
        "# Everything here may be crawled, indexed, quoted and used as AI input or training data.\n"
        "\n"
        "User-agent: *\n"
        "Allow: /\n"
        f"Content-Signal: {CONTENT_SIGNAL}\n"
        "\n"
        f"{named}\n"
        "Allow: /\n"
        f"Content-Signal: {CONTENT_SIGNAL}\n"
        "\n"
        f"Sitemap: {root}{SITEMAP_PATH}\n"
        f"# Index for language models: {root}{LLMS_TXT_PATH} (full text: {root}{LLMS_FULL_PATH})\n"
    )


def _json_response(description: str, schema: dict[str, Any]) -> dict[str, Any]:
    return {"description": description, "content": {"application/json": {"schema": schema}}}


def _text_response(description: str, media_type: str) -> dict[str, Any]:
    return {"description": description, "content": {media_type: {"schema": {"type": "string"}}}}


def render_openapi(profile: CompanyProfile, base_url: str) -> str:
    """OpenAPI 3.1 for the plain HTTP pages, so GPT Actions, Copilot plugins and function-calling clients can use them without MCP."""
    root = _root(base_url)
    name = f"{profile.legal_name} ({profile.listing.exchange_display}: {profile.ticker})"
    document = {"type": "object", "additionalProperties": True}
    documents = {"type": "array", "items": document}
    spec = {
        "openapi": "3.1.0",
        "info": {
            "title": f"{profile.short_name} Investor Facts",
            "version": API_VERSION,
            "summary": f"Public facts and SEC filings of {name}, read-only, no authentication.",
            "description": (
                f"Published by {profile.legal_name}. Every response is already public: the company's own facts, its filings from EDGAR with each "
                f"document identified in plain language, and the text of filed documents word for word, {FILINGS_HISTORY_YEARS} years back. "
                "No price data, no estimates, no investment advice. The same data is served over MCP (streamable HTTP) at the URL in x-mcp."
            ),
            "contact": {"name": f"{profile.short_name} Investor Relations", "url": str(profile.ir_url)},
        },
        "servers": [{"url": root}],
        "x-mcp": {
            "url": f"{root}{MCP_PATH}",
            "transport": "streamable-http",
            "serverCard": f"{root}{SERVER_CARD_PATH}",
            "agentCard": f"{root}{AGENT_CARD_PATH}",
        },
        "paths": {
            FACTS_JSON_PATH: {
                "get": {
                    "operationId": "getFacts",
                    "summary": "Company facts: identity, listing, reporting, products, events, FAQ, links",
                    "responses": {"200": _json_response("Structured public facts", document)},
                }
            },
            FACTS_MD_PATH: {
                "get": {
                    "operationId": "getFactsMarkdown",
                    "summary": "The same facts as a markdown page",
                    "responses": {"200": _text_response("Facts page", "text/markdown")},
                }
            },
            FILINGS_JSON_PATH: {
                "get": {
                    "operationId": "listFilings",
                    "summary": f"SEC filings of the last {FILINGS_HISTORY_YEARS} years with every document inside identified, newest first",
                    "parameters": [
                        {"name": "limit", "in": "query", "schema": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT}, "description": "How many filings"},
                        {"name": "form", "in": "query", "schema": {"type": "string"}, "description": "Form type filter such as 6-K or 20-F"},
                    ],
                    "responses": {
                        "200": _json_response("Filings, each with form, date, accession, summary and documents (text_url where the text is served)", documents)
                    },
                }
            },
            FILINGS_MD_PATH: {
                "get": {
                    "operationId": "listFilingsMarkdown",
                    "summary": "The filing index as a markdown page",
                    "responses": {"200": _text_response("Filing index", "text/markdown")},
                }
            },
            TEXT_PREFIX + "{accession}/{document}": {
                "get": {
                    "operationId": "getFiledDocument",
                    "summary": "One filed document, word for word as filed, as markdown",
                    "parameters": [
                        {"name": "accession", "in": "path", "required": True, "schema": {"type": "string", "pattern": r"^\d{10}-\d{2}-\d{6}$"}},
                        {
                            "name": "document",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                            "description": "Document name ending in .md, as given by text_url in the filing index",
                        },
                    ],
                    "responses": {"200": _text_response("The document text", "text/markdown"), "404": _json_response("No such document", document)},
                }
            },
            LLMS_TXT_PATH: {"get": {"operationId": "getLlmsTxt", "summary": "llms.txt index", "responses": {"200": _text_response("llms.txt", "text/plain")}}},
            LLMS_FULL_PATH: {
                "get": {
                    "operationId": "getLlmsFullTxt",
                    "summary": "Facts, filing index and the newest filed documents in one file",
                    "responses": {"200": _text_response("llms-full.txt", "text/plain")},
                }
            },
            DATASET_JSONLD_PATH: {
                "get": {
                    "operationId": "getDatasetMarkup",
                    "summary": "schema.org Dataset and WebAPI description of this corpus",
                    "responses": {"200": _json_response("JSON-LD", document)},
                }
            },
            JSONLD_PATH: {
                "get": {"operationId": "getOrganizationMarkup", "summary": "schema.org Organization", "responses": {"200": _json_response("JSON-LD", document)}}
            },
            AGENT_CARD_PATH: {
                "get": {"operationId": "getAgentCard", "summary": "A2A agent card", "responses": {"200": _json_response("Agent card", document)}}
            },
            SITEMAP_PATH: {
                "get": {"operationId": "getSitemap", "summary": "Every page on this host", "responses": {"200": _text_response("Sitemap", "application/xml")}}
            },
            METRICS_PATH: {
                "get": {
                    "operationId": "getMetrics",
                    "summary": "Request counters by method, tool, page and user agent (counts only)",
                    "responses": {"200": _json_response("Counters", document)},
                }
            },
        },
    }
    return json.dumps(spec, indent=1)


def render_dataset_jsonld(profile: CompanyProfile, base_url: str, since: str, newest: str | None, document_count: int) -> dict[str, Any]:
    """schema.org Dataset for the filed-document corpus plus a WebAPI node for the endpoints, as one graph."""
    root = _root(base_url)
    name = f"{profile.legal_name} ({profile.listing.exchange_display}: {profile.ticker})"
    organization = {
        "@type": "Organization",
        "@id": f"{root}{JSONLD_PATH}",
        "name": profile.legal_name,
        "url": str(profile.website),
        "tickerSymbol": profile.ticker,
    }
    dataset = {
        "@type": "Dataset",
        "@id": f"{root}{DATASET_PATH}",
        "name": f"{name}: SEC filings as filed, {since[:4]} to present",
        "description": (
            f"Every filing {profile.legal_name} made with the U.S. Securities and Exchange Commission since {since}, with each document inside "
            "identified in plain language, and the full text of press releases, shareholder letters, financial statements, management's "
            "discussion and analysis and meeting materials word for word as filed, converted to markdown. "
            + (f"The company was formerly named {', '.join(profile.former_names)}. " if profile.former_names else "")
            + "Public records, redistributed as filed; the EDGAR source is linked from every page. No price data, no estimates, no investment advice."
        ),
        "url": f"{root}{DATASET_PATH}",
        "sameAs": _edgar(profile),
        "identifier": [f"SEC CIK {profile.listing.cik}", f"{profile.listing.exchange_display}: {profile.ticker}"],
        "keywords": [
            profile.ticker,
            profile.legal_name,
            "SEC filings",
            "EDGAR",
            "Form 6-K",
            "Form 20-F",
            "press releases",
            "financial statements",
            *profile.keywords,
        ],
        "creator": organization,
        "publisher": organization,
        "isAccessibleForFree": True,
        "conditionsOfAccess": "Public records filed with the U.S. Securities and Exchange Commission, redistributed as filed. No registration.",
        "inLanguage": "en",
        "temporalCoverage": f"{since}/{newest}" if newest else f"{since}/..",
        "size": f"{document_count} documents",
        "distribution": [
            {
                "@type": "DataDownload",
                "encodingFormat": "application/json",
                "contentUrl": f"{root}{FILINGS_JSON_PATH}",
                "name": "Filing index with document links",
            },
            {
                "@type": "DataDownload",
                "encodingFormat": "application/xml",
                "contentUrl": f"{root}{SITEMAP_PATH}",
                "name": "Sitemap listing every document page",
            },
            {
                "@type": "DataDownload",
                "encodingFormat": "text/plain",
                "contentUrl": f"{root}{LLMS_FULL_PATH}",
                "name": "Facts, index and newest documents in one file",
            },
        ],
    }
    if newest:
        dataset["dateModified"] = newest
    api = {
        "@type": "WebAPI",
        "@id": f"{root}{MCP_PATH}",
        "name": f"{profile.short_name} Investor Facts API",
        "description": (
            "Read-only MCP server (streamable HTTP) and plain JSON endpoints serving the dataset and the company's published facts. No authentication."
        ),
        "url": f"{root}{MCP_PATH}",
        "documentation": f"{root}{OPENAPI_PATH}",
        "provider": organization,
        "termsOfService": str(profile.connect_url) if profile.connect_url else str(profile.ir_url),
    }
    return {"@context": "https://schema.org", "@graph": [dataset, api]}


def render_dataset_html(profile: CompanyProfile, base_url: str, graph: dict[str, Any]) -> str:
    """A small HTML page carrying the Dataset markup, since Dataset Search reads markup from pages, not from bare JSON files."""
    root = _root(base_url)
    dataset = graph["@graph"][0]
    title = html.escape(dataset["name"])
    description = html.escape(dataset["description"])
    links = "".join(f'<li><a href="{html.escape(d["contentUrl"])}">{html.escape(d["name"])}</a></li>' for d in dataset["distribution"])
    return (
        "<!doctype html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        f"<title>{title}</title>\n"
        f'<meta name="description" content="{description}">\n'
        f'<link rel="canonical" href="{root}{DATASET_PATH}">\n'
        f'<link rel="icon" href="{root}/favicon.ico">\n'
        f'<link rel="apple-touch-icon" href="{root}/apple-touch-icon.png">\n'
        f'<script type="application/ld+json">{json.dumps(graph).replace("</", "<\\/")}</script>\n'
        "</head>\n<body>\n<main>\n"
        f"<h1>{title}</h1>\n"
        f"<p>{description}</p>\n"
        f"<ul>{links}</ul>\n"
        f'<p>Published by <a href="{html.escape(str(profile.website))}">{html.escape(profile.legal_name)}</a>. '
        f'Source filings on <a href="{html.escape(_edgar(profile))}">EDGAR</a>. '
        f'Machine access: <a href="{root}{OPENAPI_PATH}">OpenAPI</a>, <a href="{root}{MCP_PATH}">MCP</a>, <a href="{root}{LLMS_TXT_PATH}">llms.txt</a>.</p>\n'
        "</main>\n</body>\n</html>\n"
    )


def render_llms_full(profile: CompanyProfile, base_url: str, facts_md: str, filings_md: str, pages: list[tuple[str, str]], remaining: list[str]) -> str:
    """One file: the facts page, the filing index and as many of the newest filed documents as fit under the size cap."""
    root = _root(base_url)
    head = [
        f"# {profile.legal_name} ({profile.listing.exchange_display}: {profile.ticker}): everything on this host in one file",
        "",
        f"Public company facts and SEC filings, served as filed. Generated from {root}. Each document below carries its EDGAR source link. "
        "No price data, no estimates, no investment advice.",
        "",
        "---",
        "",
        facts_md.strip(),
        "",
        "---",
        "",
        filings_md.strip(),
        "",
        "---",
        "",
        "# Filed documents, word for word as filed",
        "",
    ]
    out = "\n".join(head)
    size = len(out.encode("utf-8"))
    left: list[str] = list(remaining)
    for path, markdown in pages:
        piece = markdown.strip() + "\n\n---\n\n"
        piece_size = len(piece.encode("utf-8"))
        if size + piece_size > LLMS_FULL_MAX_BYTES:
            left.insert(0, path)
            continue
        out += piece
        size += piece_size
    if left:
        out += "# Further documents\n\nServed one per page:\n\n" + "\n".join(f"- {root}{p}" for p in left) + "\n"
    return out
