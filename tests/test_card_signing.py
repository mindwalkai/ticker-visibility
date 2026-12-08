"""The served A2A agent card carries a JWS signature (A2A specification section 8.4) that verifies against the published JWKS.

Verification here is written from the RFCs, not from the signing module: RFC 8785 canonical JSON of the card without
``signatures``, RFC 7515 signing input ``protected.payload``, ES256 with the public key rebuilt from the JWK's x and y.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import stat

import pytest
import rfc8785
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from tests.conftest import PROFILE
from ticker_visibility.model import load_profile
from ticker_visibility.render import render_all
from ticker_visibility.server import build_server
from ticker_visibility.server.card_signing import JWKS_PATH, KEY_FILE, KEY_PATH_ENV, CardSigner

BASE = "https://agent.example.com"
CARD_PATH = "/.well-known/agent-card.json"


def _client():
    from starlette.testclient import TestClient

    server = build_server(PROFILE, BASE, ask_enabled=False, gated=False)
    return TestClient(server.streamable_http_app(host="0.0.0.0"))


def _b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _public_key(jwk: dict) -> ec.EllipticCurvePublicKey:
    x = int.from_bytes(_b64url_decode(jwk["x"]), "big")
    y = int.from_bytes(_b64url_decode(jwk["y"]), "big")
    return ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()


def _verify(card: dict, jwks: dict) -> dict:
    """Verifies the first signature per RFC 7515 and RFC 8785; returns the decoded protected header."""
    signature = card["signatures"][0]
    header = json.loads(_b64url_decode(signature["protected"]))
    key = next(k for k in jwks["keys"] if k["kid"] == header["kid"])
    payload = rfc8785.dumps({name: value for name, value in card.items() if name != "signatures"})
    signing_input = f"{signature['protected']}.{base64.urlsafe_b64encode(payload).rstrip(b'=').decode()}".encode("ascii")
    raw = _b64url_decode(signature["signature"])
    assert len(raw) == 64
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    _public_key(key).verify(der, signing_input, ec.ECDSA(hashes.SHA256()))
    return header


def test_served_card_verifies_against_the_published_jwks():
    with _client() as client:
        card_response = client.get(CARD_PATH)
        jwks_response = client.get(JWKS_PATH)
    assert card_response.status_code == 200 and jwks_response.status_code == 200
    assert jwks_response.headers["access-control-allow-origin"] == "*" and "max-age" in jwks_response.headers["cache-control"]
    card, jwks = card_response.json(), jwks_response.json()
    assert len(card["signatures"]) == 1 and set(card["signatures"][0]) == {"protected", "signature"}
    header = _verify(card, jwks)
    assert header["alg"] == "ES256" and header["typ"] == "JOSE" and header["jku"] == f"{BASE}{JWKS_PATH}"
    key = jwks["keys"][0]
    assert key["use"] == "sig" and key["alg"] == "ES256" and key["kty"] == "EC" and key["crv"] == "P-256"
    thumbprint = hashlib.sha256(rfc8785.dumps({"crv": key["crv"], "kty": key["kty"], "x": key["x"], "y": key["y"]})).hexdigest()
    assert header["kid"] == key["kid"] == thumbprint[:16]


def test_jwks_publishes_only_public_members():
    with _client() as client:
        jwks = client.get(JWKS_PATH).json()
    assert len(jwks["keys"]) == 1
    assert set(jwks["keys"][0]) == {"kty", "crv", "x", "y", "kid", "use", "alg"}


def test_signed_card_is_the_rendered_card_plus_signatures():
    profile = load_profile(PROFILE)
    with _client() as client:
        card = client.get(CARD_PATH).json()
        alias = client.get("/.well-known/agent.json").json()
    unsigned = {name: value for name, value in card.items() if name != "signatures"}
    assert unsigned == json.loads(render_all(profile, BASE)[CARD_PATH])
    assert alias == card
    assert "signatures" not in json.loads(render_all(profile, BASE)[CARD_PATH])


def test_tampered_card_fails_verification():
    with _client() as client:
        card = client.get(CARD_PATH).json()
        jwks = client.get(JWKS_PATH).json()
    tampered = {**card, "url": "https://evil.example.com/a2a"}
    with pytest.raises(InvalidSignature):
        _verify(tampered, jwks)


def test_key_persists_under_the_cache_dir_and_survives_a_restart(tmp_path):
    key_file = tmp_path / "cache" / KEY_FILE  # conftest points TV_CACHE_DIR at tmp_path / "cache"
    with _client() as client:
        first = client.get(JWKS_PATH).json()["keys"][0]["kid"]
    assert key_file.is_file()
    if os.name == "posix":
        assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
        assert stat.S_IMODE(key_file.parent.stat().st_mode) == 0o700
    with _client() as client:
        second = client.get(JWKS_PATH).json()["keys"][0]["kid"]
    assert first == second


def test_signing_key_path_env_overrides_the_cache_location(monkeypatch, tmp_path):
    target = tmp_path / "elsewhere" / "card.pem"
    monkeypatch.setenv(KEY_PATH_ENV, str(target))
    with _client() as client:
        assert client.get(CARD_PATH).json()["signatures"]
    assert target.is_file()


def test_unwritable_key_path_serves_the_card_unsigned_with_one_warning(monkeypatch, tmp_path, caplog):
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory")
    monkeypatch.setenv(KEY_PATH_ENV, str(blocker / "keys" / "card.pem"))
    with caplog.at_level(logging.WARNING, logger="ticker_visibility.server.card_signing"):
        with _client() as client:
            card = client.get(CARD_PATH)
            jwks = client.get(JWKS_PATH)
            alias = client.get("/.well-known/agent.json")
    assert card.status_code == 200 and "signatures" not in card.json()
    assert jwks.status_code == 200 and jwks.json() == {"keys": []}
    assert alias.status_code == 200 and alias.json() == card.json()
    warnings = [record for record in caplog.records if "served unsigned" in record.getMessage()]
    assert len(warnings) == 1


def test_signer_resigns_when_the_card_changes_and_reuses_the_signature_otherwise(tmp_path):
    signer = CardSigner(tmp_path / "k.pem", f"{BASE}{JWKS_PATH}")
    one = signer.sign(json.dumps({"name": "one", "skills": []}))
    again = signer.sign(json.dumps({"name": "one", "skills": []}))
    two = signer.sign(json.dumps({"name": "two", "skills": []}))
    assert one == again and one != two
    for text in (one, two):
        _verify(json.loads(text), signer.jwks())
    assert signer.sign('{"a": 1, "signatures": [{"protected": "x", "signature": "y"}]}').count('"signature"') == 1
