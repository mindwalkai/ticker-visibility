"""A minimal A2A server: JSON-RPC message/send answered from the published facts, no model involved.

The agent card names this endpoint and four skills (describe, filings, events, ask). A message is routed to one of
them by an explicit skill in the metadata, or by its words. Streaming, tasks and push notifications are declared
unsupported in the card and answered with the matching A2A error codes.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ticker_visibility.server.search import tokens

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
TASK_NOT_FOUND = -32001
UNSUPPORTED_OPERATION = -32004
MAX_TEXT_CHARS = 2000
FAQ_MIN_OVERLAP = 0.5
_FILINGS = re.compile(
    r"\b(filing|filings|6-k|20-f|f-3|s-8|sec\b|edgar|exhibit|press release|annual report|quarterly|interim|financial statements|md&a|mdna|prospectus)", re.I
)
_EVENTS = re.compile(r"\b(when|next|date|earnings|report(?:s|ing)? next|conference|event|calendar|upcoming|schedule)\b", re.I)


@dataclass(frozen=True)
class Skills:
    """What the endpoint can answer with, supplied by the server."""

    describe: Callable[[], dict[str, Any]]
    describe_text: Callable[[], str]
    filings: Callable[[], list[dict[str, Any]]]
    events: Callable[[], list[dict[str, Any]]]
    faq: Callable[[], list[dict[str, Any]]]
    mcp_url: str
    facts_url: str


def pointer(card_url: str, mcp_url: str) -> dict[str, Any]:
    """What a GET on the endpoint returns: where the card is and how to call."""
    return {
        "protocol": "A2A",
        "agentCard": card_url,
        "methods": ["message/send"],
        "unsupported": ["message/stream", "tasks/get", "tasks/cancel", "tasks/pushNotificationConfig/set"],
        "mcp": mcp_url,
        "note": "POST a JSON-RPC 2.0 message/send request with a text part. Answers come from the company's published facts and filings only.",
    }


def handle(body: bytes, skills: Skills) -> tuple[int, dict[str, Any]]:
    """(HTTP status, JSON-RPC response) for one request body."""
    try:
        request = json.loads(body or b"")
    except ValueError, RecursionError:
        return 400, _error(None, PARSE_ERROR, "Parse error: the body is not JSON")
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
        return 400, _error(_id_of(request), INVALID_REQUEST, "Invalid request: expected a JSON-RPC 2.0 object with a method")
    rid = request.get("id")
    method = request["method"]
    params = request.get("params") if isinstance(request.get("params"), dict) else {}
    if method == "message/send":
        return _send(rid, params, skills)
    if method in ("message/stream", "tasks/resubscribe", "tasks/pushNotificationConfig/set", "tasks/pushNotificationConfig/get"):
        return 200, _error(rid, UNSUPPORTED_OPERATION, f"{method} is not supported: this agent does not stream or push; use message/send")
    if method in ("tasks/get", "tasks/cancel"):
        return 200, _error(rid, TASK_NOT_FOUND, "This agent answers every message immediately and keeps no tasks")
    return 200, _error(rid, METHOD_NOT_FOUND, f"Unknown method {method}; this agent implements message/send")


def _send(rid: Any, params: dict[str, Any], skills: Skills) -> tuple[int, dict[str, Any]]:
    message = params.get("message")
    if not isinstance(message, dict):
        return 200, _error(rid, INVALID_PARAMS, "params.message is required")
    text = _text_of(message)
    forced = _forced_skill(params, message)
    skill, answer, data = route(text, skills, forced)
    result = {
        "kind": "message",
        "role": "agent",
        "messageId": str(uuid.uuid4()),
        "parts": [{"kind": "text", "text": answer}, {"kind": "data", "data": data}],
        "metadata": {"skill": skill, "sources": [skills.facts_url], "note": "Published facts and filings only. No investment advice."},
    }
    if message.get("contextId"):
        result["contextId"] = message["contextId"]
    return 200, {"jsonrpc": "2.0", "id": rid, "result": result}


def route(text: str, skills: Skills, forced: str | None = None) -> tuple[str, str, Any]:
    """(skill, text answer, data part). FAQ wording wins when it matches; otherwise the words pick filings, events or describe."""
    skill = forced or _pick(text, skills)
    if skill == "ask":
        hit = _faq_match(text, skills.faq())
        if hit:
            return "ask", hit["answer"], hit
        return "ask", skills.describe_text() + f" For anything beyond the published facts see {skills.facts_url}.", skills.describe()
    if skill == "filings":
        rows = skills.filings()
        lines = [
            f"- {r['form']} filed {r['date']}: {r.get('summary') or r.get('form_explained', '')} ({r.get('index_url', '')})" for r in rows if "error" not in r
        ]
        return "filings", "Most recent SEC filings:\n" + ("\n".join(lines) if lines else "none available right now"), rows
    if skill == "events":
        rows = skills.events()
        if not rows:
            return "events", "No company-confirmed upcoming events are published at the moment. Dates appear here once the company announces them.", []
        lines = [f"- {e.get('date')}: {e.get('title') or e.get('name', '')} ({e.get('status', 'confirmed')})" for e in rows]
        return "events", "Upcoming events:\n" + "\n".join(lines), rows
    return "describe", skills.describe_text(), skills.describe()


def _pick(text: str, skills: Skills) -> str:
    if _faq_match(text, skills.faq()):
        return "ask"
    if _FILINGS.search(text):
        return "filings"
    if _EVENTS.search(text):
        return "events"
    return "describe"


def _faq_match(text: str, faq: list[dict[str, Any]]) -> dict[str, Any] | None:
    asked = set(tokens(text))
    if len(asked) < 2:
        return None
    best: tuple[float, dict[str, Any]] | None = None
    for item in faq:
        words = set(tokens(item.get("question", "")))
        if not words:
            continue
        overlap = len(asked & words) / len(words)
        if overlap >= FAQ_MIN_OVERLAP and (best is None or overlap > best[0]):
            best = (overlap, item)
    return best[1] if best else None


def _text_of(message: dict[str, Any]) -> str:
    parts = message.get("parts") if isinstance(message.get("parts"), list) else []
    pieces = [p.get("text", "") for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)]
    return " ".join(pieces).strip()[:MAX_TEXT_CHARS]


def _forced_skill(params: dict[str, Any], message: dict[str, Any]) -> str | None:
    for meta in (params.get("metadata"), message.get("metadata")):
        if isinstance(meta, dict) and isinstance(meta.get("skill"), str) and meta["skill"] in ("describe", "filings", "events", "ask"):
            return meta["skill"]
    return None


def _id_of(request: Any) -> Any:
    return request.get("id") if isinstance(request, dict) else None


def too_large(limit: int) -> dict[str, Any]:
    """The JSON-RPC error body for a request larger than the server accepts."""
    return _error(None, INVALID_REQUEST, f"Invalid request: the body is larger than {limit} bytes")


def _error(rid: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}
