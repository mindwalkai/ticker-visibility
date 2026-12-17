"""Investor site traffic from the GA4 Data API, read with a service account key.

The key file is read here to sign the token request and nowhere else; no error message carries its contents.
"""

from __future__ import annotations

import base64
import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
DATA_API = "https://analyticsdata.googleapis.com/v1beta"
KEY_FILE_ENV = "TV_GA4_KEY_FILE"
PROPERTY_ENV = "TV_GA4_PROPERTY"
AI_SOURCES = ("chatgpt.com", "openai.com", "perplexity.ai", "gemini.google.com", "copilot.microsoft.com", "claude.ai")
AI_SOURCE_REGEX = ".*(" + "|".join(s.replace(".", r"\.") for s in AI_SOURCES) + ").*"  # same expression as the GA4 channel group
AI_CHANNEL_PREFIX = "ai "  # Google's own default channel is named "AI Assistant"
TOKEN_LIFETIME = 3600
HTTP_TIMEOUT = 30
KEY_FIELDS = ("client_email", "private_key", "token_uri")
THIS, LAST = "this", "last"
_PROPERTY_ID = re.compile(r"^[0-9]{1,20}$")


class GA4Error(Exception):
    """A GA4 read that did not happen; the message is safe to print."""


def load_key(path: Path) -> dict[str, str]:
    """The three fields of a service account JSON key; the file is never echoed."""
    path = Path(path)
    if not path.is_file():
        raise GA4Error(f"key file not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GA4Error(f"key file {path} is not valid JSON") from exc
    if not isinstance(data, dict) or any(not isinstance(data.get(f), str) or not data[f] for f in KEY_FIELDS):
        missing = [f for f in KEY_FIELDS if not isinstance(data, dict) or not data.get(f)]
        raise GA4Error(f"key file {path} lacks {', '.join(missing)}")
    if not data["token_uri"].startswith("https://"):
        raise GA4Error(f"key file {path} has a token_uri that is not https")
    return {f: data[f] for f in KEY_FIELDS}


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def assertion(key: dict[str, str], now: datetime) -> str:
    """An RS256 JWT the token endpoint exchanges for an access token."""
    issued = int(now.timestamp())
    header = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    claims = {"iss": key["client_email"], "scope": SCOPE, "aud": key["token_uri"], "iat": issued, "exp": issued + TOKEN_LIFETIME}
    signing_input = f"{header}.{_b64(json.dumps(claims, separators=(',', ':')).encode())}"
    try:
        private = serialization.load_pem_private_key(key["private_key"].encode(), password=None)
    except (ValueError, TypeError, UnsupportedAlgorithm) as exc:
        raise GA4Error("the key file's private_key could not be parsed") from exc
    if not isinstance(private, rsa.RSAPrivateKey):
        raise GA4Error("the key file's private_key is not an RSA key")
    signature = private.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{signing_input}.{_b64(signature)}"


def _post(client: httpx.Client, what: str, url: str, **kwargs: Any) -> Any:
    try:
        r = client.post(url, **kwargs)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise GA4Error(f"{what} unreachable: {type(exc).__name__}") from exc
    if r.status_code != 200:
        raise GA4Error(f"{what} request failed with HTTP {r.status_code}")
    try:
        return r.json()
    except ValueError as exc:
        raise GA4Error(f"{what} response is not JSON") from exc


def fetch_token(client: httpx.Client, key: dict[str, str], now: datetime) -> str:
    data = {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion(key, now)}
    body = _post(client, "token", key["token_uri"], data=data)
    token = body.get("access_token") if isinstance(body, dict) else None
    if not isinstance(token, str) or not token:
        raise GA4Error("token response has no access_token")
    return token


def _date_ranges(week_ending: date) -> list[dict[str, str]]:
    this_start = week_ending - timedelta(days=6)
    last_end = this_start - timedelta(days=1)
    return [
        {"startDate": this_start.isoformat(), "endDate": week_ending.isoformat(), "name": THIS},
        {"startDate": (last_end - timedelta(days=6)).isoformat(), "endDate": last_end.isoformat(), "name": LAST},
    ]


def _report_requests(week_ending: date) -> list[dict[str, Any]]:
    ranges = _date_ranges(week_ending)
    sessions = [{"name": "sessions"}]
    return [
        {"dateRanges": ranges, "metrics": [{"name": "sessions"}, {"name": "totalUsers"}, {"name": "screenPageViews"}]},
        {
            "dateRanges": ranges,
            "dimensions": [{"name": "sessionSource"}],
            "metrics": sessions,
            "dimensionFilter": {"filter": {"fieldName": "sessionSource", "stringFilter": {"matchType": "FULL_REGEXP", "value": AI_SOURCE_REGEX}}},
            "limit": "50",
        },
        {"dateRanges": ranges, "dimensions": [{"name": "sessionDefaultChannelGroup"}], "metrics": sessions, "limit": "50"},
    ]


def _rows(report: Any) -> list[tuple[list[str], list[float]]]:
    """(dimension values, metric values) per row; the date range name is the last dimension."""
    out = []
    for row in (report.get("rows") or []) if isinstance(report, dict) else []:
        dims = [str(d.get("value", "")) for d in row.get("dimensionValues") or []]
        metrics = []
        for m in row.get("metricValues") or []:
            try:
                metrics.append(float(m.get("value", 0)))
            except TypeError, ValueError:
                metrics.append(0.0)
        out.append((dims, metrics))
    return out


def _metric(values: list[float], index: int) -> int:
    return int(values[index]) if len(values) > index else 0


def summarize_reports(reports: list[Any]) -> dict[str, dict[str, Any]]:
    """One dict per week: sessions, users, views, AI referrals by source and Google's AI channel."""
    totals, sources, channels = (reports + [{}, {}, {}])[:3]
    weeks: dict[str, dict[str, Any]] = {
        name: {"sessions": 0, "users": 0, "views": 0, "ai_sessions": 0, "ai_sources": [], "ai_channel_sessions": 0} for name in (THIS, LAST)
    }
    for dims, values in _rows(totals):
        if dims and dims[-1] in weeks:
            weeks[dims[-1]].update(sessions=_metric(values, 0), users=_metric(values, 1), views=_metric(values, 2))
    per_source: dict[str, dict[str, int]] = {THIS: {}, LAST: {}}
    for dims, values in _rows(sources):
        if len(dims) == 2 and dims[1] in weeks:
            per_source[dims[1]][dims[0]] = per_source[dims[1]].get(dims[0], 0) + _metric(values, 0)
    for name, counts in per_source.items():
        ranked = sorted(((s, n) for s, n in counts.items() if n > 0), key=lambda kv: (-kv[1], kv[0]))
        weeks[name]["ai_sources"] = ranked
        weeks[name]["ai_sessions"] = sum(n for _, n in ranked)
    for dims, values in _rows(channels):
        if len(dims) == 2 and dims[1] in weeks and dims[0].lower().startswith(AI_CHANNEL_PREFIX):
            weeks[dims[1]]["ai_channel_sessions"] += _metric(values, 0)
    return {"this_week": weeks[THIS], "last_week": weeks[LAST]}


def fetch_site_traffic(
    key_file: Path, property_id: str, week_ending: date, transport: httpx.BaseTransport | None = None, now: datetime | None = None
) -> dict[str, dict[str, Any]]:
    """This week and last week of the property, or GA4Error with a message safe to print."""
    property_id = str(property_id).strip().removeprefix("properties/")
    if not _PROPERTY_ID.match(property_id):
        raise GA4Error("property id must be the numeric GA4 property id")
    key = load_key(key_file)
    now = now or datetime.now(UTC)
    with httpx.Client(timeout=HTTP_TIMEOUT, transport=transport) as client:
        token = fetch_token(client, key, now)
        body = _post(
            client,
            "report",
            f"{DATA_API}/properties/{property_id}:batchRunReports",
            json={"requests": _report_requests(week_ending)},
            headers={"Authorization": f"Bearer {token}"},
        )
    reports = body.get("reports") if isinstance(body, dict) else None
    if not isinstance(reports, list):
        raise GA4Error("report response has no reports")
    return summarize_reports(reports)
