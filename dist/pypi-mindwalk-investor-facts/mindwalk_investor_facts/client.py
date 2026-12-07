"""HTTP client over the JSON pages and the MCP endpoint of an investor-facts host.

The server is stateless over MCP streamable HTTP, so a tool call is one POST to ``/mcp`` with no handshake.
The JSON pages (``/facts.json``, ``/filings.json``, ``/filings/<accession>/<document>.md``) are plain GETs.
Both paths are read-only and unauthenticated. The same client works against any host that follows the
same layout; pass ``base_url`` for another issuer's agent.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

DEFAULT_BASE_URL = "https://agent.mindwalkai.com"
DEFAULT_TIMEOUT_SECONDS = 30.0
USER_AGENT = "mindwalk-investor-facts/0.1 (https://www.mindwalkai.com)"
MCP_PATH = "/mcp"
FACTS_PATH = "/facts.json"
FILINGS_PATH = "/filings.json"
DOCUMENT_PREFIX = "/filings/"
PROTOCOL_VERSION = "2025-06-18"
MAX_FILINGS = 400


class InvestorFactsError(RuntimeError):
    """The server answered, but not with the data asked for."""


@dataclass(frozen=True)
class Tool:
    """One tool the MCP server advertises."""

    name: str
    title: str | None
    description: str | None
    input_schema: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SearchHit:
    """One result of the ``search`` tool. ``id`` is what ``fetch`` takes."""

    id: str
    title: str
    url: str
    snippet: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Document:
    """One document returned by ``fetch``: facts, financials, events, an FAQ entry, a filing or a filed text."""

    id: str
    title: str
    text: str
    url: str
    metadata: dict[str, Any] = field(default_factory=dict)


class InvestorFacts:
    """Read-only client. Use as a context manager or call ``close()`` when done."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        user_agent: str = USER_AGENT,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            headers={"User-Agent": user_agent, "Accept": "application/json, text/event-stream"},
            transport=transport,
            follow_redirects=True,
        )
        self._next_id = 0

    def __enter__(self) -> InvestorFacts:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    # --- JSON pages ----------------------------------------------------------------------

    def facts(self) -> dict[str, Any]:
        """The company facts page as structured data (identity, listing, reporting, products, FAQ, sources, links)."""
        return self._get_json(FACTS_PATH)

    def filings(self, limit: int | None = None, form: str | None = None) -> list[dict[str, Any]]:
        """SEC filings of the last five years, newest first, each with its documents identified in plain language.

        ``form`` filters by form type (``6-K``, ``20-F``, ``F-3``). Documents whose text the host serves carry a
        ``text_url``; pass its accession and document name to :meth:`document`.
        """
        params: dict[str, str] = {}
        if limit is not None:
            params["limit"] = str(max(1, min(int(limit), MAX_FILINGS)))
        if form:
            params["form"] = form
        return self._get_json(FILINGS_PATH, params=params)

    def document(self, accession: str, document: str) -> str:
        """One filed document, word for word as filed, as markdown. ``document`` is the name before ``.md``."""
        slug = document[: -len(".md")] if document.endswith(".md") else document
        response = self._client.get(f"{DOCUMENT_PREFIX}{accession.strip()}/{slug.strip()}.md", headers={"Accept": "text/markdown, text/plain"})
        if response.status_code == 404:
            raise InvestorFactsError(f"no such document is served: {accession}/{slug}; check filings() for the text_url")
        response.raise_for_status()
        return response.text

    # --- MCP tools ---------------------------------------------------------------------

    def tools(self) -> list[Tool]:
        """The tools the server advertises over MCP."""
        result = self._rpc("tools/list", {})
        return [Tool(t["name"], t.get("title"), t.get("description"), t.get("inputSchema", {})) for t in result.get("tools", [])]

    def call(self, name: str, **arguments: Any) -> Any:
        """Call any tool by name and return its structured result (the JSON the tool produced)."""
        result = self._rpc("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            raise InvestorFactsError(_text_of(result) or f"tool {name} returned an error")
        structured = result.get("structuredContent")
        if structured is not None:
            return structured.get("result", structured) if isinstance(structured, dict) and set(structured) == {"result"} else structured
        text = _text_of(result)
        try:
            return json.loads(text)
        except (TypeError, ValueError):
            return text

    def describe(self) -> dict[str, Any]:
        """The ``describe`` tool: description, identifiers, listing, classification, reporting, with sources."""
        return self.call("describe")

    def search(self, query: str) -> list[SearchHit]:
        """Keyword search over facts, FAQ, reported financials, filings and the text of filed documents."""
        payload = self.call("search", query=query)
        if isinstance(payload, dict) and payload.get("error"):
            raise InvestorFactsError(str(payload["error"]))
        results = payload.get("results", []) if isinstance(payload, dict) else payload
        return [SearchHit(r["id"], r.get("title", ""), r.get("url", ""), r.get("snippet", ""), r.get("metadata", {})) for r in results]

    def fetch(self, doc_id: str) -> Document:
        """The full text behind a search hit id, or ``facts``, ``financials``, ``events``, ``faq-<n>``, ``filing-<accession>``."""
        payload = self.call("fetch", id=doc_id)
        if not isinstance(payload, dict) or payload.get("error"):
            raise InvestorFactsError(str(payload.get("error") if isinstance(payload, dict) else payload))
        return Document(payload["id"], payload.get("title", ""), payload.get("text", ""), payload.get("url", ""), payload.get("metadata", {}))

    def filing_index(self, limit: int = 10, form: str | None = None) -> list[dict[str, Any]]:
        """The ``filing_index`` tool: the same explained filings as :meth:`filings`, over MCP."""
        return self.call("filing_index", limit=limit, form=form)

    def financials(self) -> dict[str, Any]:
        """The ``financials`` tool: figures as reported in the filings' XBRL, in the reporting currency."""
        return self.call("financials")

    def upcoming_events(self) -> list[dict[str, Any]]:
        return self.call("upcoming_events")

    def faq(self) -> list[dict[str, Any]]:
        return self.call("faq")

    def history(self) -> list[dict[str, Any]]:
        """Dated corporate events, each with the filing that states it."""
        return self.call("history")

    # --- plumbing ------------------------------------------------------------------------

    def _get_json(self, path: str, params: dict[str, str] | None = None) -> Any:
        response = self._client.get(path, params=params or None, headers={"Accept": "application/json"})
        response.raise_for_status()
        return response.json()

    def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._next_id += 1
        body = {"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": params}
        response = self._client.post(MCP_PATH, json=body, headers={"Content-Type": "application/json", "MCP-Protocol-Version": PROTOCOL_VERSION})
        response.raise_for_status()
        message = parse_rpc_response(response.headers.get("content-type", ""), response.text, self._next_id)
        if "error" in message:
            error = message["error"]
            raise InvestorFactsError(f"{method}: {error.get('message', error)}")
        return message.get("result", {})


def parse_rpc_response(content_type: str, body: str, request_id: int | None = None) -> dict[str, Any]:
    """The JSON-RPC message in a streamable HTTP reply, whether it came as JSON or as a server-sent event stream."""
    if "text/event-stream" not in content_type:
        return json.loads(body)
    messages = []
    for event in body.replace("\r\n", "\n").split("\n\n"):
        data_lines = [line[5:].lstrip() for line in event.split("\n") if line.startswith("data:")]
        if data_lines:
            messages.append(json.loads("\n".join(data_lines)))
    for message in messages:
        if request_id is None or message.get("id") == request_id:
            return message
    if messages:
        return messages[-1]
    raise InvestorFactsError("empty event stream from the server")


def _text_of(result: dict[str, Any]) -> str | None:
    parts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
    return "\n".join(parts) if parts else None
