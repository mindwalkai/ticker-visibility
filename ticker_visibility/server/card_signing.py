"""JWS signing of the A2A agent card (A2A specification section 8.4) and the JWKS that publishes the key.

The key is an ES256 (P-256) pair generated on the host at first start and kept in one PEM file under the cache
volume. Nobody reads it: rotation is deleting the file and restarting. When the file cannot be created or read,
the card is served unsigned, the JWKS is empty and one warning is logged.

Signing follows RFC 7515: the payload is the card canonicalized per RFC 8785 (JSON Canonicalization Scheme)
with the ``signatures`` member left out, the protected header names the algorithm, the key id and the JWKS URL,
and the signature is appended as one ``AgentCardSignature`` object. A client verifies by fetching the JWKS at
``jku``, picking the key with the same ``kid`` and checking ES256 over ``protected.base64url(canonical card)``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import threading
from pathlib import Path

import rfc8785
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

log = logging.getLogger(__name__)

KEY_PATH_ENV = "TV_SIGNING_KEY_PATH"
KEY_FILE = Path("keys") / "agent-card-es256.pem"
JWKS_PATH = "/.well-known/jwks.json"
ALG = "ES256"
CURVE = "P-256"
KID_HEX_CHARS = 16  # of the SHA-256 JWK thumbprint (RFC 7638)
COORD_BYTES = 32  # one P-256 field element
DIR_MODE = 0o700
FILE_MODE = 0o600


def key_path(environ, cache: Path | None) -> Path | None:
    """Where the private key lives: TV_SIGNING_KEY_PATH, else keys/agent-card-es256.pem under the cache directory."""
    raw = environ.get(KEY_PATH_ENV, "").strip()
    if raw:
        return Path(raw)
    return cache / KEY_FILE if cache else None


def load_or_create_key(path: Path | None) -> ec.EllipticCurvePrivateKey | None:
    """The P-256 key at ``path``, generated there on first use; None, with one warning, when the path is unusable."""
    if path is None:
        log.warning("agent card signing is off: no cache directory and %s is not set; the card is served unsigned", KEY_PATH_ENV)
        return None
    try:
        if path.exists():
            return _load(path)
        return _create(path)
    except (OSError, ValueError, TypeError) as exc:
        log.warning("agent card signing is off: cannot use the key at %s (%s); the card is served unsigned", path, exc)
        return None


def _load(path: Path) -> ec.EllipticCurvePrivateKey:
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("not a P-256 private key")
    return key


def _create(path: Path) -> ec.EllipticCurvePrivateKey:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(DIR_MODE)
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, FILE_MODE)
    except FileExistsError:
        return _load(path)  # another start of the same host won the race
    with os.fdopen(fd, "wb") as handle:
        handle.write(pem)
    log.info("generated the agent card signing key at %s", path)
    return key


def public_jwk(key: ec.EllipticCurvePrivateKey) -> dict[str, str]:
    """The public half as a JWK: only kty, crv, x and y, so the thumbprint input is exactly these members."""
    numbers = key.public_key().public_numbers()
    return {
        "kty": "EC",
        "crv": CURVE,
        "x": _b64url(numbers.x.to_bytes(COORD_BYTES, "big")),
        "y": _b64url(numbers.y.to_bytes(COORD_BYTES, "big")),
    }


def thumbprint_kid(jwk: dict[str, str]) -> str:
    """First 16 hex characters of the RFC 7638 SHA-256 thumbprint (required members only, canonical JSON)."""
    required = {name: jwk[name] for name in ("crv", "kty", "x", "y")}
    return hashlib.sha256(rfc8785.dumps(required)).hexdigest()[:KID_HEX_CHARS]


class CardSigner:
    """Signs the rendered agent card and publishes the matching JWKS; a no-op when no key is available."""

    def __init__(self, path: Path | None, jwks_url: str) -> None:
        self.jwks_url = jwks_url
        self._key = load_or_create_key(path)
        self._jwk = public_jwk(self._key) if self._key else None
        self.kid = thumbprint_kid(self._jwk) if self._jwk else None
        self._lock = threading.Lock()
        self._signed: tuple[str, str] | None = None  # (card as rendered, card as signed)

    @property
    def enabled(self) -> bool:
        return self._key is not None

    def jwks(self) -> dict:
        if self._jwk is None:
            return {"keys": []}
        return {"keys": [{**self._jwk, "kid": self.kid, "use": "sig", "alg": ALG}]}

    def sign(self, card_json: str) -> str:
        """The card with one ES256 signature appended; re-signed whenever the rendered card changes."""
        if self._key is None:
            return card_json
        with self._lock:
            if self._signed and self._signed[0] == card_json:
                return self._signed[1]
            card = json.loads(card_json)
            card.pop("signatures", None)
            protected = _b64url(json.dumps({"alg": ALG, "kid": self.kid, "typ": "JOSE", "jku": self.jwks_url}, separators=(",", ":")).encode("utf-8"))
            signing_input = f"{protected}.{_b64url(rfc8785.dumps(card))}".encode("ascii")
            r, s = decode_dss_signature(self._key.sign(signing_input, ec.ECDSA(hashes.SHA256())))
            signature = _b64url(r.to_bytes(COORD_BYTES, "big") + s.to_bytes(COORD_BYTES, "big"))
            signed = {**card, "signatures": [{"protected": protected, "signature": signature}]}
            text = json.dumps(signed, indent=2, ensure_ascii=False) + "\n"
            self._signed = (card_json, text)
            return text


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
