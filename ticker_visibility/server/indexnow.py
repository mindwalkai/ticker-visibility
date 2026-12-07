"""IndexNow: tell Bing, Yandex, Naver, Seznam, the Internet Archive and Amazonbot about new pages in one POST.

The key is public by design (it is served at /<key>.txt so the engines can verify the host), so it lives in the
environment, not in the secrets. Only URLs never submitted before are sent; the submitted set persists in the store.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import httpx

log = logging.getLogger(__name__)

ENDPOINT = "https://api.indexnow.org/indexnow"
KEY_ENV = "INDEXNOW_KEY"
KEY_SHAPE = re.compile(r"[A-Za-z0-9-]{8,128}")
BATCH = 10_000
TIMEOUT = 30
SUBMITTED_FILE = "indexnow.json"
RESYNC_SECONDS = 6 * 3600


def key_from_env(environ: dict[str, str]) -> str | None:
    raw = environ.get(KEY_ENV, "").strip()
    if not raw:
        return None
    if not KEY_SHAPE.fullmatch(raw):
        log.warning("%s must be 8 to 128 letters, digits or dashes; IndexNow is off", KEY_ENV)
        return None
    return raw


def key_path(key: str) -> str:
    return f"/{key}.txt"


class Submitter:
    """Submits URLs once each and remembers what it sent."""

    def __init__(self, base_url: str, key: str, store: Path | None = None, post: Callable[..., httpx.Response] | None = None) -> None:
        self._base = base_url.rstrip("/")
        self._host = urlsplit(self._base).hostname or ""
        self._key = key
        self._store = store
        self._post = post or (lambda **kw: httpx.post(ENDPOINT, timeout=TIMEOUT, **kw))
        self._lock = threading.Lock()
        self._submitted: set[str] = self._load()

    @property
    def submitted(self) -> frozenset[str]:
        return frozenset(self._submitted)

    def sync(self, urls: list[str]) -> list[str]:
        """Submit every URL not yet submitted. Returns what was sent this time; failures leave the set unchanged."""
        with self._lock:
            fresh = [u for u in dict.fromkeys(urls) if u not in self._submitted and u.startswith(self._base)]
            sent: list[str] = []
            for start in range(0, len(fresh), BATCH):
                chunk = fresh[start : start + BATCH]
                if self._submit(chunk):
                    sent.extend(chunk)
            if sent:
                self._submitted = self._submitted | set(sent)
                self._save()
            return sent

    def _submit(self, urls: list[str]) -> bool:
        payload = {"host": self._host, "key": self._key, "keyLocation": f"{self._base}{key_path(self._key)}", "urlList": urls}
        try:
            response = self._post(json=payload, headers={"Content-Type": "application/json; charset=utf-8"})
        except httpx.HTTPError as exc:
            log.warning("IndexNow submission failed: %s", exc)
            return False
        if response.status_code in (200, 202):
            log.info("IndexNow accepted %d urls (HTTP %d)", len(urls), response.status_code)
            return True
        log.warning("IndexNow rejected %d urls: HTTP %d %s", len(urls), response.status_code, response.text[:200])
        return False

    def _load(self) -> set[str]:
        if self._store is None:
            return set()
        path = self._store / SUBMITTED_FILE
        try:
            return set(json.loads(path.read_text(encoding="utf-8")).get("submitted", [])) if path.is_file() else set()
        except (OSError, ValueError, AttributeError) as exc:
            log.warning("ignoring unreadable %s: %s", path, exc)
            return set()

    def _save(self) -> None:
        if self._store is None:
            return
        try:
            self._store.mkdir(parents=True, exist_ok=True)
            target = self._store / SUBMITTED_FILE
            tmp = target.with_suffix(".tmp")
            tmp.write_text(json.dumps({"submitted": sorted(self._submitted)}), encoding="utf-8")
            tmp.replace(target)
        except OSError as exc:
            log.warning("could not store the IndexNow record: %s", exc)
