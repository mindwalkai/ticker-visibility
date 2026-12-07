"""Request counters and the log lines behind them: MCP calls, page reads and the crawler families reading them.

Counts only. Never the arguments, never the question text. With a store directory the counters persist across
restarts so a redeploy does not reset the visitor record.
"""

from __future__ import annotations

import atexit
import functools
import json
import logging
import threading
import time
import weakref
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path

from mcp.server.context import CallNext, ServerRequestContext
from starlette.requests import Request
from starlette.responses import Response

log = logging.getLogger(__name__)

MAX_COUNTER_KEYS = 200
SAVE_INTERVAL_SECONDS = 30
COUNTERS_FILE = "counters.json"
USER_AGENT_MAX_CHARS = 200
KEY_MAX_CHARS = 64
TABLES = ("by_method", "by_tool", "by_user_agent", "by_page", "by_page_user_agent", "by_crawler")
# User-agent tokens of the crawlers that feed AI assistants and search indexes, checked in this order.
CRAWLER_TOKENS: tuple[str, ...] = (
    "GPTBot",
    "OAI-SearchBot",
    "ChatGPT-User",
    "ClaudeBot",
    "Claude-SearchBot",
    "Claude-User",
    "anthropic-ai",
    "PerplexityBot",
    "Perplexity-User",
    "Google-Extended",
    "GoogleOther",
    "Googlebot",
    "bingbot",
    "Amazonbot",
    "Applebot",
    "CCBot",
    "Bytespider",
    "meta-externalagent",
    "DuckAssistBot",
    "YandexBot",
    "archive.org_bot",
    "ia_archiver",
    "cohere-ai",
    "Diffbot",
    "YouBot",
)

_CLIENTS: weakref.WeakKeyDictionary[object, str] = weakref.WeakKeyDictionary()


def crawler_family(user_agent: str) -> str | None:
    """The known crawler a user agent belongs to, or None for everything else."""
    low = user_agent.lower()
    return next((token for token in CRAWLER_TOKENS if token.lower() in low), None)


def _clean(value: object, limit: int) -> str:
    """A printable, bounded key for a counter table: one line, no control characters."""
    text = value if isinstance(value, str) else "-"
    return "".join(ch if ch.isprintable() else " " for ch in text)[:limit] or "-"


class RequestCounters:
    """Cumulative request counts: MCP calls by method, tool and user agent; page reads by path, user agent and crawler."""

    def __init__(self, store: Path | None = None) -> None:
        self._store = store
        self._lock = threading.Lock()
        self._saved_at = 0.0
        self.started_at = datetime.now(UTC)
        self.requests = 0
        self.by_method: dict[str, int] = {}
        self.by_tool: dict[str, int] = {}
        self.by_user_agent: dict[str, int] = {}
        self.page_requests = 0
        self.by_page: dict[str, int] = {}
        self.by_page_user_agent: dict[str, int] = {}
        self.by_crawler: dict[str, int] = {}
        self._load()
        if store is not None:
            atexit.register(self.flush)

    @staticmethod
    def _bump(table: dict[str, int], key: str) -> None:
        """Count one hit. A full table evicts a key seen only once so that one-off visitors cannot crowd out real clients forever."""
        if key in table or len(table) < MAX_COUNTER_KEYS:
            table[key] = table.get(key, 0) + 1
            return
        singles = [k for k, v in table.items() if v == 1 and k != "(other)"]
        if singles:
            del table[singles[0]]
            table[key] = 1
        else:
            table["(other)"] = table.get("(other)", 0) + 1

    def record(self, method: str, tool: str | None, user_agent: str) -> None:
        with self._lock:
            self.requests += 1
            self._bump(self.by_method, _clean(method, KEY_MAX_CHARS))
            if tool:
                self._bump(self.by_tool, _clean(tool, KEY_MAX_CHARS))
            self._bump(self.by_user_agent, _clean(user_agent, USER_AGENT_MAX_CHARS))
            self._maybe_save()

    def record_page(self, label: str, user_agent: str) -> None:
        with self._lock:
            self.page_requests += 1
            self._bump(self.by_page, _clean(label, KEY_MAX_CHARS))
            self._bump(self.by_page_user_agent, _clean(user_agent, USER_AGENT_MAX_CHARS))
            family = crawler_family(user_agent)
            if family:
                self._bump(self.by_crawler, family)
            self._maybe_save()

    def snapshot(self) -> dict:
        with self._lock:
            data = self._data()
            self._maybe_save()
        return data

    def _data(self) -> dict:
        return {
            "started_at": self.started_at.isoformat(),
            "requests": self.requests,
            "by_method": dict(self.by_method),
            "by_tool": dict(self.by_tool),
            "by_user_agent": dict(self.by_user_agent),
            "page_requests": self.page_requests,
            "by_page": dict(self.by_page),
            "by_page_user_agent": dict(self.by_page_user_agent),
            "by_crawler": dict(self.by_crawler),
        }

    def _maybe_save(self) -> None:
        if self._store is not None and time.monotonic() - self._saved_at > SAVE_INTERVAL_SECONDS:
            self._save()

    def flush(self) -> None:
        """Write the counters now, whatever the save interval says."""
        with self._lock:
            self._save()

    def _save(self) -> None:
        if self._store is None:
            return
        self._saved_at = time.monotonic()
        try:
            self._store.mkdir(parents=True, exist_ok=True)
            target = self._store / COUNTERS_FILE
            tmp = target.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data()), encoding="utf-8")
            tmp.replace(target)
        except OSError as exc:
            log.warning("could not store counters: %s", exc)

    def _load(self) -> None:
        if self._store is None:
            return
        path = self._store / COUNTERS_FILE
        if not path.is_file():
            return
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            started_at = datetime.fromisoformat(saved["started_at"])
            requests = int(saved.get("requests", 0))
            page_requests = int(saved.get("page_requests", 0))
            tables = {name: {str(k)[:USER_AGENT_MAX_CHARS]: int(v) for k, v in saved.get(name, {}).items()} for name in TABLES}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.warning("ignoring unreadable counters file %s: %s", path, exc)
            return
        self.started_at, self.requests, self.page_requests = started_at, requests, page_requests
        for name, table in tables.items():
            setattr(self, name, table)


def track_page(counters: RequestCounters, label: str) -> Callable[[Callable[[Request], Awaitable[Response]]], Callable[[Request], Awaitable[Response]]]:
    """Count and log one page read per request on a Starlette route handler."""

    def wrap(handler: Callable[[Request], Awaitable[Response]]) -> Callable[[Request], Awaitable[Response]]:
        @functools.wraps(handler)
        async def inner(request: Request) -> Response:
            user_agent = request.headers.get("user-agent", "-")
            response = await handler(request)
            counters.record_page(label, user_agent)
            log.info("page path=%s status=%d ua=%s", label, response.status_code, _clean(user_agent, USER_AGENT_MAX_CHARS))
            return response

        return inner

    return wrap


def client_label(ctx: ServerRequestContext) -> str:
    """Client name and version from the initialize params, remembered per session afterwards."""
    if ctx.method == "initialize" and ctx.params:
        info = ctx.params.get("clientInfo") or {}
        info = info if isinstance(info, dict) else {}
        label = f"{_clean(info.get('name'), KEY_MAX_CHARS)}/{_clean(info.get('version'), KEY_MAX_CHARS)}"
        try:
            _CLIENTS[ctx.session] = label
        except TypeError:
            pass
        return label
    params = getattr(ctx.session, "client_params", None)
    info = (getattr(params, "client_info", None) or getattr(params, "clientInfo", None)) if params else None
    if info is not None:
        return f"{getattr(info, 'name', None) or '-'}/{getattr(info, 'version', None) or '-'}"
    return _CLIENTS.get(ctx.session) or "-/-"


def make_request_logger(counters: RequestCounters):
    async def log_requests(ctx: ServerRequestContext, call_next: CallNext):
        """One line per MCP request: method, tool, client, user agent, duration. Never the arguments.

        In stateless mode the client name is only known on initialize; the user agent is then
        the identifying field on tools/list and tools/call lines.
        """
        name = (ctx.params or {}).get("name") if ctx.method == "tools/call" else None
        tool = _clean(name, KEY_MAX_CHARS) if isinstance(name, str) else None
        headers = getattr(ctx.request, "headers", None)
        user_agent = _clean(headers.get("user-agent", "-") if headers is not None else "-", USER_AGENT_MAX_CHARS)
        started = time.monotonic()
        try:
            return await call_next(ctx)
        finally:
            counters.record(ctx.method, tool, user_agent)
            log.info(
                "mcp method=%s%s client=%s ua=%s ms=%d",
                _clean(ctx.method, KEY_MAX_CHARS),
                f" tool={tool}" if tool else "",
                client_label(ctx),
                user_agent,
                int((time.monotonic() - started) * 1000),
            )

    return log_requests
