"""HTTP helpers shared by the fetchers. One place to swap the transport in tests."""

from __future__ import annotations

import json
from typing import Any

import httpx

DEFAULT_BASE_URL = "https://agent.mindwalkai.com"
USER_AGENT = "openbb-mindwalk/0.1 (https://www.mindwalkai.com)"
TIMEOUT_SECONDS = 30.0
MCP_PATH = "/mcp"
PROTOCOL_VERSION = "2025-06-18"

_transport: httpx.BaseTransport | None = None


def make_client(base_url: str) -> httpx.Client:
    """A client for one issuer agent host. Tests set ``openbb_mindwalk.utils._transport`` to a mock."""
    return httpx.Client(
        base_url=base_url.rstrip("/"),
        timeout=TIMEOUT_SECONDS,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json, text/event-stream"},
        transport=_transport,
        follow_redirects=True,
    )


def get_json(base_url: str, path: str, params: dict[str, Any] | None = None) -> Any:
    with make_client(base_url) as client:
        response = client.get(path, params=params or None, headers={"Accept": "application/json"})
        response.raise_for_status()
        return response.json()


def get_text(base_url: str, path: str) -> str:
    with make_client(base_url) as client:
        response = client.get(path, headers={"Accept": "text/markdown, text/plain"})
        response.raise_for_status()
        return response.text


def call_tool(base_url: str, name: str, arguments: dict[str, Any]) -> Any:
    """One stateless MCP ``tools/call`` and the JSON the tool produced."""
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    with make_client(base_url) as client:
        response = client.post(MCP_PATH, json=body, headers={"Content-Type": "application/json", "MCP-Protocol-Version": PROTOCOL_VERSION})
        response.raise_for_status()
        message = parse_rpc_response(response.headers.get("content-type", ""), response.text)
    if "error" in message:
        raise RuntimeError(f"{name}: {message['error'].get('message', message['error'])}")
    result = message.get("result", {})
    text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
    if result.get("isError"):
        raise RuntimeError(text or f"tool {name} returned an error")
    structured = result.get("structuredContent")
    if structured is not None:
        return structured.get("result", structured) if isinstance(structured, dict) and set(structured) == {"result"} else structured
    return json.loads(text)


def parse_rpc_response(content_type: str, body: str) -> dict[str, Any]:
    """The JSON-RPC message in a streamable HTTP reply, whether plain JSON or a server-sent event stream."""
    if "text/event-stream" not in content_type:
        return json.loads(body)
    messages = []
    for event in body.replace("\r\n", "\n").split("\n\n"):
        data_lines = [line[5:].lstrip() for line in event.split("\n") if line.startswith("data:")]
        if data_lines:
            messages.append(json.loads("\n".join(data_lines)))
    for message in messages:
        if "id" in message:
            return message
    if messages:
        return messages[-1]
    raise RuntimeError("empty event stream from the server")
