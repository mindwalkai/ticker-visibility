"""Build the Hugging Face dataset files from the live pages of the investor agent host.

Standard library only, so a scheduled job can run it with any Python 3.10 or newer:

    python build_dataset.py --out data                                      # from https://agent.mindwalkai.com
    python build_dataset.py --base-url http://127.0.0.1:8000 --out data     # against a local server

Reads /facts.json, /filings.json and /dataset.jsonld, then every document page the filing index links
to under /filings/<accession>/<document>.md. Writes:

    data/facts.json          the company facts as served
    data/dataset.jsonld      the schema.org Dataset description as served
    data/filings.jsonl       one row per filing: form, date, accession, summary, documents (no text)
    data/documents.jsonl     one row per served document with its full text, word for word as filed
    data/manifest.json       counts, coverage, build time and the source URLs

The texts are SEC filings redistributed as filed. The script changes nothing in them.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DEFAULT_BASE_URL = "https://agent.mindwalkai.com"
USER_AGENT = "mindwalk-investor-facts-dataset/0.1 (https://www.mindwalkai.com)"
WORKERS = 4
RETRIES = 3
TIMEOUT_SECONDS = 60
PAUSE_SECONDS = 0.1
INDEX_LIMIT = 400


def fetch(url: str, retries: int = RETRIES) -> bytes:
    """GET one URL with the dataset user agent, retrying on transient failures."""
    last: Exception | None = None
    for attempt in range(retries):
        try:
            with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=TIMEOUT_SECONDS) as response:
                return response.read()
        except HTTPError as error:
            if error.code < 500:
                raise
            last = error
        except URLError as error:
            last = error
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"could not fetch {url}: {last}")


def fetch_json(url: str) -> Any:
    return json.loads(fetch(url).decode("utf-8"))


def served_documents(filings: list[dict[str, Any]], exclude_kinds: frozenset[str] = frozenset()) -> list[dict[str, Any]]:
    """Flatten the filing index into one entry per document that has a text page, newest filing first.

    Pure: no network. Filings that carry an ``error`` key (EDGAR unreachable at render time) are skipped,
    and so is every document whose ``kind`` is in ``exclude_kinds``.
    """
    rows: list[dict[str, Any]] = []
    for filing in filings:
        if "error" in filing or not filing.get("accession"):
            continue
        for document in filing.get("documents", []):
            text_url = document.get("text_url")
            if not text_url or document.get("kind") in exclude_kinds:
                continue
            slug = text_url.rsplit("/", 1)[-1]
            slug = slug[: -len(".md")] if slug.endswith(".md") else slug
            rows.append(
                {
                    "id": f"{filing['accession']}/{slug}",
                    "accession": filing["accession"],
                    "form": filing.get("form"),
                    "filing_date": filing.get("date"),
                    "period": filing.get("period"),
                    "seq": document.get("seq"),
                    "type": document.get("type"),
                    "kind": document.get("kind"),
                    "what": document.get("what"),
                    "title": document.get("title"),
                    "edgar_url": document.get("url"),
                    "filing_index_url": filing.get("index_url"),
                    "text_url": text_url,
                }
            )
    return rows


def filing_rows(filings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The filing index as flat rows: every field the host serves, documents kept as a list without text."""
    return [dict(filing) for filing in filings if "error" not in filing and filing.get("accession")]


def coverage(filings: list[dict[str, Any]]) -> tuple[str | None, str | None]:
    dates = sorted(f["date"] for f in filings if f.get("date"))
    return (dates[0], dates[-1]) if dates else (None, None)


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def build(base_url: str, out: Path, limit: int | None = None, exclude_kinds: frozenset[str] = frozenset()) -> dict[str, Any]:
    root = base_url.rstrip("/")
    out.mkdir(parents=True, exist_ok=True)
    started = datetime.now(UTC)

    facts = fetch_json(f"{root}/facts.json")
    filings = fetch_json(f"{root}/filings.json?limit={INDEX_LIMIT}")
    graph = fetch_json(f"{root}/dataset.jsonld")

    rows = served_documents(filings, exclude_kinds)
    if limit is not None:
        rows = rows[:limit]
    print(f"{len(filings)} filings, {len(rows)} served documents to fetch from {root}", file=sys.stderr)

    def read(row: dict[str, Any]) -> dict[str, Any]:
        time.sleep(PAUSE_SECONDS)
        text = fetch(row["text_url"]).decode("utf-8")
        return {**row, "text": text, "characters": len(text)}

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        documents = list(pool.map(read, rows))

    (out / "facts.json").write_text(json.dumps(facts, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "dataset.jsonld").write_text(json.dumps(graph, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    write_jsonl(out / "filings.jsonl", filing_rows(filings))
    write_jsonl(out / "documents.jsonl", documents)

    first, last = coverage(filings)
    manifest = {
        "built_at": started.isoformat(timespec="seconds"),
        "base_url": root,
        "filings": len(filing_rows(filings)),
        "documents": len(documents),
        "characters": sum(d["characters"] for d in documents),
        "temporal_coverage": f"{first}/{last}" if first else None,
        "forms": sorted({f["form"] for f in filings if f.get("form")}),
        "kinds": sorted({d["kind"] for d in documents if d.get("kind")}),
        "excluded_kinds": sorted(exclude_kinds),
        "sources": {
            "facts": f"{root}/facts.json",
            "filings": f"{root}/filings.json",
            "dataset": f"{root}/dataset.jsonld",
            "sitemap": f"{root}/sitemap.xml",
            "edgar": next((f["index_url"].rsplit("/", 2)[0] for f in filings if f.get("index_url")), None),
        },
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2), file=sys.stderr)
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--out", default="data", type=Path)
    parser.add_argument("--limit", type=int, default=None, help="fetch only the first N documents (smoke test)")
    parser.add_argument("--exclude-kinds", default="", help="comma-separated document kinds to leave out, such as prospectus_supplement,shelf_registration")
    args = parser.parse_args(argv)
    excluded = frozenset(k.strip() for k in args.exclude_kinds.split(",") if k.strip())
    build(args.base_url, args.out, args.limit, excluded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
