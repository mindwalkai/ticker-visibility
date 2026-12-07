"""Verbatim text of the documents inside each filing, served from this host.

The filing index says what each exhibit is; this module serves what it says. Each press release,
shareholder letter, MD&A, set of financial statements or circular is converted from the EDGAR HTML
to plain markdown, word for word, with its tables kept, and published at a stable address under
/filings/<accession>/<document>.md so a crawler or an assistant reads the company's own filed
wording without touching EDGAR. Nothing is summarised, reordered or paraphrased; the only change
is the loss of layout. Every page names its EDGAR source.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import httpx

from ticker_visibility.server.edgar_data import _user_agent
from ticker_visibility.server.filing_index import MAX_LIMIT, PAUSE_SECONDS, TIMEOUT, FilingIndexCache, kind_label

log = logging.getLogger(__name__)

TEXT_PREFIX = "/filings/"
MAX_DOCUMENT_BYTES = 12_000_000
HEADING_MAX_CHARS = 160
PREFETCH_FILINGS = 10
MAX_MEMORY_TEXTS = 64  # converted documents kept in memory; the rest come back from the store on demand
ACCESSION_SHAPE = re.compile(r"\d{10}-\d{2}-\d{6}")
SLUG_SHAPE = re.compile(r"[A-Za-z0-9_-]{1,80}")
# Documents whose text is worth reading as prose. Cover pages, XBRL data, certifications, consents,
# opinions, proxy forms and contracts stay as EDGAR links: boilerplate or legal text with little to say.
MIRRORED_KINDS = frozenset(
    {
        "press_release",
        "earnings_release",
        "voting_results_release",
        "listing_notice_release",
        "corporate_identity_release",
        "appointment_release",
        "exhibit_99",
        "interim_financial_statements",
        "annual_financial_statements",
        "mdna",
        "circular",
        "notice_of_meeting",
        "notice_of_record_date",
        "voting_results_report",
        "material_change_report",
        "annual_report",
        "body",
        "shelf_registration",
        "prospectus_supplement",
    }
)
TRUNCATION_NOTE = "The document continues past this point; it was cut at {mb} MB. The complete text is at the EDGAR link above."

_BLOCK_TAGS = frozenset({"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "ul", "ol", "blockquote", "pre", "section", "article", "br", "hr"})
_SKIP_TAGS = frozenset({"script", "style", "head", "title", "noscript", "ix:header", "ix:hidden"})
_VOID_TAGS = frozenset({"br", "hr", "img", "meta", "link", "input", "col", "wbr", "area", "base", "source"})
_HEADING_TAGS = {"h1": 2, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_BOLD_STYLE = re.compile(r"font-weight\s*:\s*(?:bold|[6-9]00)", re.I)
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none", re.I)
_DOC_START = re.compile(r"<(?:!doctype|html|\?xml)", re.I)
_DOC_END = re.compile(r"</html>", re.I)
_IX_HEADER = re.compile(r"(?is)<ix:header>.*?</ix:header>")
_CURRENCY_CELL = re.compile(r"^(?:\$|US\$|C\$|CA\$|CAD|USD|EUR|€|£)$")
_SUFFIX_CELL = re.compile(r"^(?:\)|%|\)%)$")
_SPACES = re.compile(r"\s+")


def document_slug(url: str) -> str:
    """The document's file name without its extension: hyft-ex99_1 for .../hyft-ex99_1.htm."""
    name = url.rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[0] if "." in name else name


def is_mirrored(document: dict[str, Any]) -> bool:
    return document.get("kind") in MIRRORED_KINDS and str(document.get("url", "")).lower().endswith((".htm", ".html"))


def text_path(accession: str, url: str) -> str:
    return f"{TEXT_PREFIX}{accession}/{document_slug(url)}.md"


def with_text_urls(filings: list[dict[str, Any]], base_url: str) -> list[dict[str, Any]]:
    """The same filings with a text_url on every mirrored document. Returns new objects."""
    base = base_url.rstrip("/")
    out: list[dict[str, Any]] = []
    for f in filings:
        if "documents" not in f:
            out.append(f)
            continue
        docs = [{**d, "text_url": base + text_path(f["accession"], d["url"])} if is_mirrored(d) else d for d in f["documents"]]
        out.append({**f, "documents": docs})
    return out


class _MarkdownBuilder(HTMLParser):
    """Turns filing HTML into markdown blocks: paragraphs, headings for short all-bold lines, lists and tables."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self._stack: list[tuple[str, bool, bool]] = []  # (tag, skipped, bold)
        self._skip = 0
        self._bold = 0
        self._runs: list[tuple[str, bool]] = []
        self._prefix: str | None = None
        self._heading: int | None = None
        self._tables: list[list[list[list[str]]]] = []  # tables -> rows -> cells; a cell is a one-item list so it can be appended to
        self._cell: list[str] | None = None

    # -- tags -------------------------------------------------------------------------------
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        style = next((v or "" for k, v in attrs if k == "style"), "")
        skipped = tag in _SKIP_TAGS or bool(_HIDDEN_STYLE.search(style))
        bold = tag in ("b", "strong") or bool(_BOLD_STYLE.search(style))
        if tag in _VOID_TAGS:
            if tag in ("br", "hr") and not self._skip:
                self._break()
            return
        self._stack.append((tag, skipped, bold))
        if skipped:
            self._skip += 1
            return
        if bold:
            self._bold += 1
        if self._skip:
            return
        if tag == "table":
            self._flush()
            self._tables.append([])
            self._cell = None
        elif tag == "tr" and self._tables:
            self._tables[-1].append([])
            self._cell = None
        elif tag in ("td", "th") and self._tables:
            if not self._tables[-1]:
                self._tables[-1].append([])
            span = next((v for k, v in attrs if k == "colspan"), None)
            if span and str(span).isdigit():  # a spanning header sits over its last column, where the figures are
                self._tables[-1][-1].extend([""] for _ in range(min(int(span), 20) - 1))
            cell = [""]
            self._tables[-1][-1].append(cell)
            self._cell = cell
        elif tag in _HEADING_TAGS:
            self._flush()
            self._heading = _HEADING_TAGS[tag]
        elif tag == "li":
            self._flush()
            self._prefix = "- "
        elif tag in _BLOCK_TAGS:
            self._break()

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in _VOID_TAGS:
            self.handle_starttag(tag, attrs)
        else:
            self.handle_starttag(tag, attrs)
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _VOID_TAGS:
            return
        if not any(t == tag for t, _, _ in self._stack):
            return
        while self._stack:
            open_tag, skipped, bold = self._stack.pop()
            if skipped:
                self._skip -= 1
            elif bold:
                self._bold -= 1
            if open_tag == tag:
                break
        if self._skip:
            return
        if tag == "table" and self._tables:
            rendered = _render_table(self._tables.pop())
            self._cell = None
            if rendered:
                self.blocks.append(rendered)
        elif tag in ("td", "th"):
            self._cell = None
        elif tag in _HEADING_TAGS or tag == "li" or tag in _BLOCK_TAGS:
            self._break()

    # -- text -------------------------------------------------------------------------------
    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        text = _SPACES.sub(" ", data.replace("\xa0", " "))
        if not text.strip():
            text = " "
        if self._tables:
            if self._cell is not None:
                self._cell[0] += text
            return
        self._runs.append((text, self._bold > 0))

    # -- blocks -----------------------------------------------------------------------------
    def _break(self) -> None:
        if self._tables:
            if self._cell is not None:
                self._cell[0] += " "
            return
        self._flush()

    def _flush(self) -> None:
        runs, self._runs = self._runs, []
        text = _SPACES.sub(" ", "".join(t for t, _ in runs)).strip()
        heading, prefix = self._heading, self._prefix
        self._heading = self._prefix = None
        if not text:
            return
        all_bold = all(b for t, b in runs if t.strip())
        if heading:
            self.blocks.append("#" * heading + " " + text)
        elif prefix:
            self.blocks.append(prefix + text)
        elif all_bold and len(text) <= HEADING_MAX_CHARS:
            self.blocks.append("## " + text)
        else:
            self.blocks.append(text)

    def finish(self) -> str:
        self._flush()
        while self._tables:
            rendered = _render_table(self._tables.pop())
            if rendered:
                self.blocks.append(rendered)
        return "\n\n".join(self.blocks).strip() + "\n"


def _merge_symbols(row: list[str]) -> list[str]:
    """Attach lone currency signs to the figure that follows and lone ) or % to the figure before."""
    cells = list(row)
    for i, c in enumerate(cells):
        if _CURRENCY_CELL.match(c):
            j = next((k for k in range(i + 1, len(cells)) if cells[k]), None)
            if j is not None:
                cells[j] = c + cells[j]
                cells[i] = ""
        elif _SUFFIX_CELL.match(c):
            j = next((k for k in range(i - 1, -1, -1) if cells[k]), None)
            if j is not None:
                cells[j] = cells[j] + c
                cells[i] = ""
    return cells


def _render_table(rows: list[list[list[str]]]) -> str | None:
    grid = [[_SPACES.sub(" ", c[0]).strip() for c in row] for row in rows]
    grid = [r for r in grid if any(r)]
    if not grid:
        return None
    width = max(len(r) for r in grid)
    grid = [_merge_symbols(r + [""] * (width - len(r))) for r in grid]
    keep = [i for i in range(width) if any(r[i] for r in grid)]
    grid = [[r[i] for i in keep] for r in grid]
    if len(keep) == 1:
        return "\n\n".join(r[0] for r in grid)
    esc = lambda s: s.replace("|", "\\|")
    lines = ["| " + " | ".join(esc(c) for c in grid[0]) + " |", "|" + "---|" * len(keep)]
    lines += ["| " + " | ".join(esc(c) for c in r) + " |" for r in grid[1:]]
    return "\n".join(lines)


def html_to_markdown(html: str) -> str:
    """Markdown of a filed HTML document: the words and tables as filed, the layout dropped."""
    start = _DOC_START.search(html)
    if start:
        html = html[start.start() :]
    end = _DOC_END.search(html)
    if end:
        html = html[: end.end()]
    html = _IX_HEADER.sub(" ", html)
    builder = _MarkdownBuilder()
    builder.feed(html)
    builder.close()
    return builder.finish()


def render_document_markdown(filing: dict[str, Any], document: dict[str, Any], body: str, profile: Any, base_url: str, truncated_at: int | None = None) -> str:
    """The published page: a header that says what the document is and where it came from, then the verbatim text."""
    base = base_url.rstrip("/")
    verb = "furnished" if str(filing["form"]).upper().startswith("6-K") else "filed"
    title = document.get("title") or document.get("what") or document.get("edgar_description") or document["type"]
    lines = [
        f"# {title}",
        "",
        f"{profile.legal_name} ({profile.listing.exchange_display}: {profile.ticker}), Form {filing['form']} {verb} {filing['date']}, "
        f"document {document['type']}: {kind_label(document['kind'])}.",
        "Verbatim text of the document as filed with the SEC, converted from the EDGAR HTML. Wording and figures are unchanged; layout is not. "
        "Public information only, no investment advice.",
    ]
    if filing.get("period"):
        lines.append(f"Period: {filing['period']}.")
    if truncated_at:
        lines.append(TRUNCATION_NOTE.format(mb=truncated_at // 1_000_000))
    lines += [
        "",
        f"Source document on EDGAR: {document['url']}",
        f"Filing index on EDGAR: {filing['index_url']}",
        f"All filings explained: {base}/filings.md",
        "",
        "---",
        "",
        body.rstrip(),
        "",
    ]
    return "\n".join(lines)


class ExhibitTextCache:
    """Converted documents, each fetched from EDGAR once and kept in memory and, when a store is given, on disk."""

    def __init__(self, index: FilingIndexCache, profile: Any, base_url: str, store: Path | None = None, pause: float = PAUSE_SECONDS) -> None:
        self._index = index
        self._profile = profile
        self._base_url = base_url
        self._store = store
        self._pause = pause
        self._lock = threading.Lock()
        self._edgar = threading.Lock()  # one EDGAR document fetch at a time, whatever the number of visitors
        self._texts: dict[tuple[str, str], str] = {}

    def locate(self, accession: str, slug: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """(filing, document) for a mirrored document, or None when the address names nothing we serve."""
        if not ACCESSION_SHAPE.fullmatch(accession) or not SLUG_SHAPE.fullmatch(slug):
            return None
        filing = self._index.find(accession)
        if not filing or filing.get("pending"):
            return None
        doc = next((d for d in filing.get("documents", []) if is_mirrored(d) and document_slug(d["url"]) == slug), None)
        return (filing, doc) if doc else None

    def get(self, accession: str, slug: str) -> str | None:
        """The markdown page, or None when there is no such mirrored document."""
        key = (accession, slug)
        hit = self._texts.get(key) or self._read_store(key)
        if hit:
            return hit
        located = self.locate(accession, slug)
        if located is None:
            return None
        filing, doc = located
        html, truncated = self._fetch(doc["url"])
        page = render_document_markdown(filing, doc, html_to_markdown(html), self._profile, self._base_url, truncated)
        self._remember(key, page)
        return page

    def peek(self, accession: str, slug: str) -> str | None:
        """The page when it was already converted (memory or store); never asks EDGAR."""
        key = (accession, slug)
        return self._texts.get(key) or self._read_store(key)

    def pages(self, limit: int = MAX_LIMIT) -> list[tuple[str, str]]:
        """(path, filing date) of every mirrored document in the filings read so far, newest first."""
        out: list[tuple[str, str]] = []
        for f in self._index.get(limit):
            for d in f.get("documents", []):
                if is_mirrored(d):
                    out.append((text_path(f["accession"], d["url"]), f["date"]))
        return out

    def prefetch(self, filings: int = PREFETCH_FILINGS) -> None:
        """Convert the documents of the newest filings so the first readers do not wait."""
        for path, _ in self.pages(filings):
            accession, slug = path[len(TEXT_PREFIX) :].rsplit("/", 1)
            try:
                self.get(accession, slug[: -len(".md")])
            except httpx.HTTPError as exc:
                log.warning("prefetch failed for %s: %s", path, exc)

    def _fetch(self, url: str) -> tuple[str, int | None]:
        with self._edgar:
            with httpx.Client(headers=_user_agent(), timeout=TIMEOUT, follow_redirects=True) as client, client.stream("GET", url) as r:
                r.raise_for_status()
                buf = bytearray()
                truncated: int | None = None
                for chunk in r.iter_bytes():
                    buf += chunk
                    if len(buf) >= MAX_DOCUMENT_BYTES:
                        truncated = MAX_DOCUMENT_BYTES
                        break
            time.sleep(self._pause)
        return buf.decode("utf-8", "replace"), truncated

    def _memoise(self, key: tuple[str, str], page: str) -> None:
        """Keep the page in memory, dropping the oldest entries once the bound is reached."""
        with self._lock:
            kept = {k: v for k, v in self._texts.items() if k != key}
            overflow = max(0, len(kept) + 1 - MAX_MEMORY_TEXTS)
            self._texts = {**dict(list(kept.items())[overflow:]), key: page}

    def _remember(self, key: tuple[str, str], page: str) -> None:
        self._memoise(key, page)
        if self._store is None:
            return
        try:
            target = self._store / key[0] / f"{key[1]}.md"
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            tmp.write_text(page, encoding="utf-8")
            tmp.replace(target)
        except OSError as exc:
            log.warning("could not store %s/%s: %s", key[0], key[1], exc)

    def _read_store(self, key: tuple[str, str]) -> str | None:
        if self._store is None:
            return None
        path = self._store / key[0] / f"{key[1]}.md"
        try:
            page = path.read_text(encoding="utf-8") if path.is_file() else None
        except OSError:
            return None
        if page:
            self._memoise(key, page)
        return page


def render_sitemap(base_url: str, static_paths: list[str], pages: list[tuple[str, str]]) -> str:
    """A sitemap of the static surfaces and every filing text page, so crawlers find the filed wording."""
    base = base_url.rstrip("/")
    items = [f"  <url><loc>{base}{p}</loc></url>" for p in static_paths]
    items += [f"  <url><loc>{base}{p}</loc><lastmod>{d}</lastmod></url>" for p, d in pages]
    return '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "\n".join(items) + "\n</urlset>\n"
