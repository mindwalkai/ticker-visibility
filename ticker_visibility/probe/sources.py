"""Scan the pages an assistant cited and classify how they name the company.

stale       : old name or old ticker present, current name and ticker absent
bridged     : both identities present (the page explains the rename, or lists both)
current     : current identity only
neither     : the page does not name the company at all (it was cited for something else)
unreachable : the scanner could not read it; the note says why (403, 404, timeout, ...)

The URL list is saved as JSON next to the report so later rescans need no API calls.
"""

from __future__ import annotations

import io
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import httpx
from pypdf import PdfReader

from ticker_visibility.audit.sources import BROWSER_HEADERS, SEC_HEADERS, TIMEOUT, page_text
from ticker_visibility.model import CompanyProfile

from .assistant import ProbeResult, Source

log = logging.getLogger(__name__)

Status = Literal["stale", "bridged", "current", "neither", "unreachable"]

RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 3
BACKOFF_SECONDS = 1.5
MAX_PDF_PAGES = 40
# Wikimedia asks for a descriptive user agent rather than a browser imitation.
WIKI_HEADERS = {"User-Agent": "ticker-visibility/0.1 (research tool; see repository README)", "Accept": "text/html"}


@dataclass(frozen=True)
class SourceStatus:
    url: str
    title: str
    domain: str
    status: Status
    old_hits: int
    new_hits: int
    cited_in: tuple[int, ...]
    cited: bool
    note: str = ""


@dataclass(frozen=True)
class ScanInput:
    """Everything a rescan needs, serializable."""

    ticker: str
    prompts: list[str]
    old_tickers: list[str]
    sources: list[dict]

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> ScanInput:
        data = json.loads(text)
        return cls(data["ticker"], list(data["prompts"]), list(data.get("old_tickers", [])), list(data["sources"]))

    @classmethod
    def from_results(cls, profile: CompanyProfile, results: list[ProbeResult], prompts: list[str], old_tickers: list[str]) -> ScanInput:
        sources = [
            {"url": url, "title": src.title, "cited": src.cited, "prompts": idxs} for url, (src, idxs) in collect_sources(results).items()
        ]
        return cls(profile.ticker, prompts, old_tickers, sources)


_LEGAL_SUFFIX = re.compile(r"[,\s]+(ltd\.?|limited|inc\.?|corp\.?|corporation|plc|holdings corp\.?)$", re.I)


def _name_variants(name: str) -> list[str]:
    """'ImmunoPrecise Antibodies Ltd.' also matches 'ImmunoPrecise Antibodies'."""
    variants = {name}
    stripped = _LEGAL_SUFFIX.sub("", name).strip()
    while stripped and stripped != name and stripped not in variants:
        variants.add(stripped)
        name = stripped
        stripped = _LEGAL_SUFFIX.sub("", name).strip()
    return sorted(variants, key=len, reverse=True)


def _patterns(profile: CompanyProfile, old_tickers: list[str]) -> tuple[re.Pattern, re.Pattern]:
    old_terms = [re.escape(v) for n in profile.former_names for v in _name_variants(n)] + [rf"\b{re.escape(t)}\b" for t in old_tickers]
    new_terms = [re.escape(v) for n in (profile.legal_name, profile.short_name) for v in _name_variants(n)] + [rf"\b{re.escape(profile.ticker)}\b"]
    return re.compile("|".join(old_terms), re.I), re.compile("|".join(new_terms), re.I)


def classify(text: str, old_re: re.Pattern, new_re: re.Pattern) -> tuple[Status, int, int]:
    old_hits = len(old_re.findall(text))
    new_hits = len(new_re.findall(text))
    if old_hits and not new_hits:
        return "stale", old_hits, new_hits
    if old_hits and new_hits:
        return "bridged", old_hits, new_hits
    if new_hits:
        return "current", old_hits, new_hits
    return "neither", old_hits, new_hits


def collect_sources(results: list[ProbeResult]) -> dict[str, tuple[Source, list[int]]]:
    """Unique URLs across all prompts, with the 1-based prompt numbers that surfaced each."""
    merged: dict[str, tuple[Source, list[int]]] = {}
    for i, r in enumerate(results, 1):
        for s in r.sources:
            if s.url in merged:
                existing, idxs = merged[s.url]
                merged[s.url] = (Source(s.url, existing.title or s.title, existing.cited or s.cited, existing.cited_text or s.cited_text), [*idxs, i])
            else:
                merged[s.url] = (s, [i])
    return merged


def headers_for(url: str) -> dict[str, str]:
    """EDGAR wants a declared client, Wikimedia wants a descriptive one, everyone else gets a browser."""
    host = urlparse(url).netloc.lower()
    if host.endswith("sec.gov"):
        return SEC_HEADERS
    if host.endswith(("wikipedia.org", "wikimedia.org", "wikidata.org")):
        return WIKI_HEADERS
    return BROWSER_HEADERS


def pdf_text(data: bytes, max_pages: int = MAX_PDF_PAGES) -> str:
    reader = PdfReader(io.BytesIO(data))
    parts = []
    for page in reader.pages[:max_pages]:
        try:
            parts.append(page.extract_text() or "")
        except Exception as exc:  # noqa: BLE001 - one bad page should not lose the document
            log.debug("pdf page extraction failed: %s", exc)
    return re.sub(r"\s+", " ", " ".join(parts))


def fetch_text(client: httpx.Client, url: str, sleep=time.sleep) -> tuple[str | None, str]:
    """Return (text, note). text is None when unreachable; note explains the outcome."""
    last_note = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            r = client.get(url, headers=headers_for(url))
        except httpx.TimeoutException:
            last_note = "timeout"
        except httpx.HTTPError as exc:
            last_note = f"{type(exc).__name__}"
        else:
            if r.status_code in RETRY_STATUSES:
                last_note = f"HTTP {r.status_code}"
            elif r.status_code >= 400:
                return None, f"HTTP {r.status_code}"
            else:
                ctype = r.headers.get("content-type", "").lower()
                if "pdf" in ctype or url.lower().split("?")[0].endswith(".pdf"):
                    try:
                        return pdf_text(r.content), "pdf"
                    except Exception as exc:  # noqa: BLE001
                        return None, f"pdf parse failed: {type(exc).__name__}"
                return page_text(r.text), "html"
        if attempt < MAX_ATTEMPTS:
            sleep(BACKOFF_SECONDS * attempt)
    return None, f"{last_note} after {MAX_ATTEMPTS} attempts"


def _scan_one(client: httpx.Client, entry: dict, old_re: re.Pattern, new_re: re.Pattern) -> SourceStatus:
    url = entry["url"]
    domain = urlparse(url).netloc.removeprefix("www.")
    idxs = tuple(entry.get("prompts", []))
    text, note = fetch_text(client, url)
    if text is None:
        return SourceStatus(url, entry.get("title", ""), domain, "unreachable", 0, 0, idxs, bool(entry.get("cited")), note)
    status, old_hits, new_hits = classify(text, old_re, new_re)
    return SourceStatus(url, entry.get("title", ""), domain, status, old_hits, new_hits, idxs, bool(entry.get("cited")), note)


def scan_inputs(profile: CompanyProfile, inputs: ScanInput, cited_only: bool = False, workers: int = 8) -> list[SourceStatus]:
    """Fetch each unique page and classify how it names the company."""
    old_re, new_re = _patterns(profile, inputs.old_tickers)
    targets = [e for e in inputs.sources if e.get("cited") or not cited_only]
    with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as client, ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_scan_one, client, e, old_re, new_re) for e in targets]
        return [f.result() for f in futures]


def scan_sources(
    profile: CompanyProfile,
    results: list[ProbeResult],
    old_tickers: list[str],
    prompts: list[str] | None = None,
    cited_only: bool = False,
    workers: int = 8,
) -> tuple[list[SourceStatus], ScanInput]:
    """Scan straight from probe results. Returns the statuses and the inputs to save for rescans."""
    inputs = ScanInput.from_results(profile, results, prompts or [r.prompt for r in results], old_tickers)
    return scan_inputs(profile, inputs, cited_only=cited_only, workers=workers), inputs


def parse_markdown_report(text: str) -> ScanInput:
    """Rebuild scan inputs from an older markdown report that has no JSON sidecar."""
    ticker = (re.search(r"^# Source scan: (\S+)", text, re.M) or [None, "UNKNOWN"])[1]
    sources = []
    for line in text.splitlines():
        m = re.match(r"\| (\w+) \| [^|]* \| \[(.*?)\]\((https?://[^)]+)\) \| \d+ \| \d+ \| (yes)? ?\| ([\d, ]*) \|", line)
        if m:
            idxs = [int(x) for x in m.group(5).replace(" ", "").split(",") if x]
            sources.append({"url": m.group(3), "title": m.group(2).replace("\\|", "|"), "cited": m.group(4) == "yes", "prompts": idxs})
    prompts = re.findall(r"^\d+\. (.+)$", text.split("## Prompts")[-1], re.M) if "## Prompts" in text else []
    return ScanInput(ticker, prompts, [], sources)


def save_inputs(inputs: ScanInput, path: Path) -> None:
    path.write_text(inputs.to_json(), encoding="utf-8")


def load_inputs(path: Path) -> ScanInput:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        return ScanInput.from_json(text)
    return parse_markdown_report(text)


def render_sources_report(profile: CompanyProfile, statuses: list[SourceStatus], prompts: list[str]) -> str:
    order = {"stale": 0, "bridged": 1, "neither": 2, "current": 3, "unreachable": 4}
    ranked = sorted(statuses, key=lambda s: (order[s.status], -len(s.cited_in), -s.old_hits))
    counts = {k: sum(1 for s in statuses if s.status == k) for k in order}
    named = [s for s in statuses if s.status in ("stale", "bridged", "current")]
    lines = [
        f"# Source scan: {profile.ticker}",
        "",
        "How the pages the assistant read name the company. Stale pages are the ones to fix first.",
        "",
        "| Status | Pages |",
        "|---|---|",
        *(f"| {k} | {v} |" for k, v in counts.items()),
        f"| pages naming the company | {len(named)} |",
        "",
        "## Pages, stale first",
        "",
        "| Status | Domain | Title | Old-name hits | Current-name hits | Listed as source | Surfaced by prompts | Note |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for s in ranked:
        title = (s.title or s.url).replace("|", "\\|")[:90]
        lines.append(
            f"| {s.status} | {s.domain} | [{title}]({s.url}) | {s.old_hits} | {s.new_hits} | {'yes' if s.cited else ''} | "
            f"{', '.join(map(str, s.cited_in))} | {s.note.replace('|', '/')} |"
        )
    lines += ["", "## Prompts", ""]
    lines += [f"{i}. {p}" for i, p in enumerate(prompts, 1)]
    lines.append("")
    return "\n".join(lines)
