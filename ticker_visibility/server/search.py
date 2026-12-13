"""The search and fetch pair that retrieval-only clients (ChatGPT deep research, company knowledge) expect from an MCP server.

Plain term matching over the published facts, the FAQ, the filing index and every filed document whose text is already
converted. No model. Search never fetches a document from EDGAR to scan it; fetch reads one document on demand, and the
filing list behind both refreshes from EDGAR on its own schedule.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ticker_visibility.model import CompanyProfile
from ticker_visibility.render.surfaces import FACTS_MD_PATH, render_identifiers_markdown
from ticker_visibility.server.filing_index import kind_label
from ticker_visibility.server.filing_text import ACCESSION_SHAPE, SLUG_SHAPE, document_slug, is_mirrored, text_path

MAX_RESULTS = 10
MAX_QUERY_CHARS = 500
MAX_TERMS = 8
MAX_ID_CHARS = 120
SNIPPET_CHARS = 240
TITLE_WEIGHT = 3.0
PHRASE_BONUS = 2.0
_TOKEN = re.compile(r"[a-z0-9][a-z0-9.\-]+")
_STOP = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "what", "does", "did",
        "has", "have", "are", "was", "its", "about", "how", "when", "who",
    }
)  # fmt: skip
_DOC_ID = re.compile(r"(\d{10}-\d{2}-\d{6})/([A-Za-z0-9_\-]{1,80})")
_SIMPLE_ID = re.compile(r"facts|identifiers|financials|events|faq-\d{1,3}|filing-\d{10}-\d{2}-\d{6}")


def tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]


def query_terms(query: str) -> list[str]:
    """Distinct search terms, capped, so a long or repetitive query costs the same as a short one."""
    return list(dict.fromkeys(tokens(query)))[:MAX_TERMS]


@dataclass(frozen=True)
class Doc:
    id: str
    title: str
    url: str
    date: str
    text: Callable[[], str | None]
    metadata: dict[str, Any]


class Corpus:
    """Everything the server publishes, addressable by id for fetch and scorable for search."""

    def __init__(
        self,
        profile: CompanyProfile,
        base_url: str,
        facts_md: Callable[[], str],
        filings: Callable[[], list[dict[str, Any]]],
        peek: Callable[[str, str], str | None],
        read: Callable[[str, str], str | None],
        financials: Callable[[], dict[str, Any]],
        events: Callable[[], list[dict[str, Any]]],
    ) -> None:
        self._profile = profile
        self._root = base_url.rstrip("/")
        self._facts_md = facts_md
        self._filings = filings
        self._peek = peek
        self._read = read
        self._financials = financials
        self._events = events

    # --- the documents -----------------------------------------------------------------------

    def documents(self, read_texts: bool = False) -> list[Doc]:
        """Facts, FAQ, financials, events, each filing and each mirrored document. Texts come from the cache unless read_texts asks EDGAR."""
        p = self._profile
        name = f"{p.legal_name} ({p.listing.exchange_display}: {p.ticker})"
        facts_url = f"{self._root}{FACTS_MD_PATH}"
        docs = [
            Doc("facts", f"{name}: company facts", facts_url, "", self._facts_md, {"kind": "facts"}),
            *(
                [
                    Doc(
                        "identifiers",
                        f"{name}: identifiers and their history (ticker, CUSIP, ISIN, FIGI, LEI)",
                        facts_url,
                        "",
                        lambda: render_identifiers_markdown(p),
                        {"kind": "identifiers"},
                    )
                ]
                if render_identifiers_markdown(p)
                else []
            ),
            Doc("financials", f"{name}: reported financials (XBRL)", facts_url, "", lambda: json.dumps(self._financials(), indent=1), {"kind": "financials"}),
            Doc("events", f"{name}: upcoming events", facts_url, "", lambda: json.dumps(self._events(), indent=1), {"kind": "events"}),
        ]
        for i, item in enumerate(p.faq):
            docs.append(Doc(f"faq-{i}", item.question, f"{facts_url}#frequently-asked-questions", "", (lambda a=item.answer: a), {"kind": "faq"}))
        for filing in self._filings():
            if "error" in filing:
                continue
            acc = filing["accession"]
            docs.append(
                Doc(
                    f"filing-{acc}",
                    f"Form {filing['form']} filed {filing['date']}: {filing.get('summary') or filing.get('form_explained') or ''}",
                    filing["index_url"],
                    filing["date"],
                    (lambda f=filing: json.dumps(f, indent=1)),
                    {"kind": "filing", "form": filing["form"], "accession": acc},
                )
            )
            for d in filing.get("documents", []):
                if not is_mirrored(d):
                    continue
                slug = document_slug(d["url"])
                title = d.get("title") or f"{kind_label(d['kind'])} ({filing['form']}, {filing['date']})"
                getter = self._read if read_texts else self._peek
                docs.append(
                    Doc(
                        f"{acc}/{slug}",
                        title,
                        f"{self._root}{text_path(acc, d['url'])}",
                        filing["date"],
                        (lambda a=acc, s=slug, g=getter: g(a, s)),
                        {"kind": d["kind"], "form": filing["form"], "accession": acc, "edgar_url": d["url"], "date": filing["date"]},
                    )
                )
        return docs

    # --- search ------------------------------------------------------------------------------

    def search(self, query: str, limit: int = MAX_RESULTS) -> list[dict[str, Any]]:
        query = query.strip()[:MAX_QUERY_CHARS]
        terms = query_terms(query)
        if not terms:
            return []
        phrase = query.lower()
        scored: list[tuple[float, str, Doc, str, str | None]] = []
        for doc in self.documents():
            text = doc.text() or ""
            score, first_hit = _score(terms, phrase, doc.title, text)
            if score > 0:
                scored.append((score, doc.date, doc, text, first_hit))
        scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
        top = scored[: max(1, min(limit, MAX_RESULTS))]
        return [{"id": d.id, "title": d.title, "url": d.url, "snippet": _snippet(text, hit), "metadata": d.metadata} for _, _, d, text, hit in top]

    # --- fetch -------------------------------------------------------------------------------

    def fetch(self, doc_id: str) -> dict[str, Any]:
        doc_id = doc_id.strip()[:MAX_ID_CHARS]
        match = _DOC_ID.fullmatch(doc_id)
        well_formed = bool(_SIMPLE_ID.fullmatch(doc_id)) or bool(match and ACCESSION_SHAPE.fullmatch(match.group(1)) and SLUG_SHAPE.fullmatch(match.group(2)))
        if well_formed:
            for doc in self.documents(read_texts=True):
                if doc.id == doc_id:
                    text = doc.text()
                    if text is None:
                        break
                    return {"id": doc.id, "title": doc.title, "text": text, "url": doc.url, "metadata": doc.metadata}
        return {
            "error": "no such document; use search to find ids, or facts, identifiers, financials, events, faq-<n>, filing-<accession>, <accession>/<document>"
        }


def _score(terms: list[str], phrase: str, title: str, text: str) -> tuple[float, str | None]:
    """(score, first matching term) for one document. Lowercases each text once."""
    title_low = title.lower()
    text_low = text.lower()
    title_hits = sum(1 for t in terms if t in title_low)
    text_hits = [t for t in terms if t in text_low]
    score = TITLE_WEIGHT * title_hits + len(text_hits) + sum(min(text_low.count(t), 5) * 0.1 for t in text_hits)
    if len(terms) > 1 and phrase in text_low:
        score += PHRASE_BONUS
    if len(terms) > 1 and phrase in title_low:
        score += PHRASE_BONUS
    return score, (text_hits[0] if text_hits else None)


def _snippet(text: str, term: str | None) -> str:
    if not text:
        return ""
    at = text.lower().find(term) if term else -1
    start = max(0, at - SNIPPET_CHARS // 3) if at >= 0 else 0
    piece = " ".join(text[start : start + SNIPPET_CHARS].split())
    return ("..." if start else "") + piece + ("..." if start + SNIPPET_CHARS < len(text) else "")
