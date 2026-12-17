import base64
import json
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from ticker_visibility import ga4

NOW = datetime(2026, 12, 17, 12, 0, 0)
END = date(2026, 12, 16)


@pytest.fixture(scope="module")
def rsa_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def key_file(tmp_path: Path, rsa_key) -> Path:
    pem = rsa_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    path = tmp_path / "key.json"
    path.write_text(
        json.dumps({"client_email": "svc@example.iam.gserviceaccount.com", "private_key": pem, "token_uri": "https://oauth2.example/token"}),
        encoding="utf-8",
    )
    return path


def _b64json(segment: str) -> dict:
    return json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))


def test_load_key_reads_the_three_fields(key_file):
    key = ga4.load_key(key_file)
    assert key["client_email"] == "svc@example.iam.gserviceaccount.com"
    assert key["token_uri"] == "https://oauth2.example/token"
    assert key["private_key"].startswith("-----BEGIN PRIVATE KEY-----")


def test_load_key_missing_file_and_bad_contents(tmp_path):
    with pytest.raises(ga4.GA4Error, match="not found"):
        ga4.load_key(tmp_path / "nope.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ga4.GA4Error, match="not valid JSON"):
        ga4.load_key(bad)
    partial = tmp_path / "partial.json"
    partial.write_text(json.dumps({"client_email": "x", "private_key": "secret-material"}), encoding="utf-8")
    with pytest.raises(ga4.GA4Error) as info:
        ga4.load_key(partial)
    assert "token_uri" in str(info.value) and "secret-material" not in str(info.value)


def test_assertion_is_a_signed_jwt_with_the_right_claims(key_file, rsa_key):
    key = ga4.load_key(key_file)
    token = ga4.assertion(key, NOW)
    header, claims, signature = token.split(".")
    assert _b64json(header) == {"alg": "RS256", "typ": "JWT"}
    body = _b64json(claims)
    assert body["iss"] == "svc@example.iam.gserviceaccount.com"
    assert body["scope"] == ga4.SCOPE
    assert body["aud"] == "https://oauth2.example/token"
    assert body["exp"] - body["iat"] == 3600
    sig = base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4))
    rsa_key.public_key().verify(sig, f"{header}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())


def _totals_report() -> dict:
    return {
        "metricHeaders": [{"name": "sessions"}, {"name": "totalUsers"}, {"name": "screenPageViews"}],
        "rows": [
            {"dimensionValues": [{"value": "this"}], "metricValues": [{"value": "700"}, {"value": "500"}, {"value": "2100"}]},
            {"dimensionValues": [{"value": "last"}], "metricValues": [{"value": "350"}, {"value": "300"}, {"value": "1000"}]},
        ],
    }


def _sources_report() -> dict:
    return {
        "rows": [
            {"dimensionValues": [{"value": "chatgpt.com"}, {"value": "this"}], "metricValues": [{"value": "12"}]},
            {"dimensionValues": [{"value": "perplexity.ai"}, {"value": "this"}], "metricValues": [{"value": "3"}]},
            {"dimensionValues": [{"value": "chatgpt.com"}, {"value": "last"}], "metricValues": [{"value": "4"}]},
        ]
    }


def _channels_report() -> dict:
    return {
        "rows": [
            {"dimensionValues": [{"value": "Organic Search"}, {"value": "this"}], "metricValues": [{"value": "400"}]},
            {"dimensionValues": [{"value": "AI Assistant"}, {"value": "this"}], "metricValues": [{"value": "14"}]},
            {"dimensionValues": [{"value": "AI Assistant"}, {"value": "last"}], "metricValues": [{"value": "5"}]},
        ]
    }


class _Server:
    def __init__(self, reports=None, token_status=200, report_status=200):
        self.reports = reports if reports is not None else [_totals_report(), _sources_report(), _channels_report()]
        self.token_status, self.report_status = token_status, report_status
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url == "https://oauth2.example/token":
            return httpx.Response(self.token_status, json={"access_token": "tok-123", "expires_in": 3599})
        if request.url.path.endswith(":batchRunReports"):
            return httpx.Response(self.report_status, json={"reports": self.reports})
        return httpx.Response(404)


def test_fetch_site_traffic_reads_both_weeks(key_file):
    server = _Server()
    out = ga4.fetch_site_traffic(key_file, "569640758", END, transport=httpx.MockTransport(server), now=NOW)
    assert out["this_week"] == {
        "sessions": 700,
        "users": 500,
        "views": 2100,
        "ai_sessions": 15,
        "ai_sources": [("chatgpt.com", 12), ("perplexity.ai", 3)],
        "ai_channel_sessions": 14,
    }
    assert out["last_week"] == {"sessions": 350, "users": 300, "views": 1000, "ai_sessions": 4, "ai_sources": [("chatgpt.com", 4)], "ai_channel_sessions": 5}
    token_req, report_req = server.requests
    assert b"grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer" in token_req.content
    assert report_req.headers["Authorization"] == "Bearer tok-123"
    assert report_req.url == "https://analyticsdata.googleapis.com/v1beta/properties/569640758:batchRunReports"
    body = json.loads(report_req.content)
    assert len(body["requests"]) == 3
    ranges = body["requests"][0]["dateRanges"]
    assert ranges == [
        {"startDate": "2026-12-10", "endDate": "2026-12-16", "name": "this"},
        {"startDate": "2026-12-03", "endDate": "2026-12-09", "name": "last"},
    ]
    assert body["requests"][1]["dimensionFilter"]["filter"]["stringFilter"]["value"] == ga4.AI_SOURCE_REGEX


def test_fetch_site_traffic_with_no_rows(key_file):
    server = _Server(reports=[{}, {}, {}])
    out = ga4.fetch_site_traffic(key_file, "1", END, transport=httpx.MockTransport(server), now=NOW)
    assert out["this_week"] == {"sessions": 0, "users": 0, "views": 0, "ai_sessions": 0, "ai_sources": [], "ai_channel_sessions": 0}


def test_fetch_site_traffic_errors_never_carry_the_key(key_file):
    with pytest.raises(ga4.GA4Error, match="token request failed with HTTP 401"):
        ga4.fetch_site_traffic(key_file, "1", END, transport=httpx.MockTransport(_Server(token_status=401)), now=NOW)
    with pytest.raises(ga4.GA4Error, match="report request failed with HTTP 403"):
        ga4.fetch_site_traffic(key_file, "1", END, transport=httpx.MockTransport(_Server(report_status=403)), now=NOW)
    with pytest.raises(ga4.GA4Error, match="unreachable"):
        ga4.fetch_site_traffic(key_file, "1", END, transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("down"))), now=NOW)
    with pytest.raises(ga4.GA4Error, match="not JSON"):
        ga4.fetch_site_traffic(key_file, "1", END, transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>")), now=NOW)


def test_fetch_site_traffic_rejects_a_bad_property_id(key_file):
    with pytest.raises(ga4.GA4Error, match="property id"):
        ga4.fetch_site_traffic(key_file, "properties/../x", END, transport=httpx.MockTransport(_Server()), now=NOW)


def test_load_key_rejects_a_non_https_token_uri(tmp_path):
    bad = tmp_path / "k.json"
    bad.write_text(json.dumps({"client_email": "x", "private_key": "secret-material", "token_uri": "http://oauth2.example/token"}), encoding="utf-8")
    with pytest.raises(ga4.GA4Error) as info:
        ga4.load_key(bad)
    assert "not https" in str(info.value) and "secret-material" not in str(info.value)


def test_assertion_rejects_unparseable_and_non_rsa_keys():
    from cryptography.hazmat.primitives.asymmetric import ed25519

    base = {"client_email": "x", "token_uri": "https://oauth2.example/token"}
    with pytest.raises(ga4.GA4Error, match="could not be parsed"):
        ga4.assertion({**base, "private_key": "-----BEGIN PRIVATE KEY-----\nnope\n-----END PRIVATE KEY-----\n"}, NOW)
    pem = ed25519.Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    with pytest.raises(ga4.GA4Error, match="not an RSA key"):
        ga4.assertion({**base, "private_key": pem.decode()}, NOW)


def test_fetch_site_traffic_rejects_unicode_digits_in_the_property_id(key_file):
    with pytest.raises(ga4.GA4Error, match="property id"):
        ga4.fetch_site_traffic(key_file, "\u0661\u0662\u0663", END, transport=httpx.MockTransport(_Server()), now=NOW)


def test_bad_token_uri_becomes_a_ga4_error(tmp_path, rsa_key):
    pem = rsa_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    path = tmp_path / "k.json"
    path.write_text(json.dumps({"client_email": "x", "private_key": pem, "token_uri": "https://[bad]/token"}), encoding="utf-8")
    with pytest.raises(ga4.GA4Error, match="token unreachable"):
        ga4.fetch_site_traffic(path, "1", END, transport=httpx.MockTransport(_Server()), now=NOW)
