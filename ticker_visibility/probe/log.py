"""Log of manual probe runs: grade one pasted assistant answer against the company profile and keep it as a CSV row."""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from ticker_visibility.model import CompanyProfile

PROBE_LOG_COLUMNS = (
    "date",
    "assistant",
    "prompt_id",
    "prompt",
    "mentions_company",
    "mentions_ticker",
    "stale_name_used",
    "cites_host",
    "sources",
    "excerpt",
    "notes",
)
ASSISTANTS = ("chatgpt", "perplexity", "gemini", "grok", "claude", "copilot")

EXCERPT_LIMIT = 300
OWN_DOMAIN = "mindwalkai.com"
OWN_HOSTS = frozenset({"agent.mindwalkai.com", "www.mindwalkai.com", "ir.mindwalkai.com", "mindwalkai.com"})
OLD_TICKER = "IPA"
QUALIFIER_WINDOW = 60
QUALIFIERS = re.compile(r"\b(?:former|formerly|renamed|previously|rebranded)\b", re.IGNORECASE)
OLD_TICKER_CONTEXT = re.compile(r"(?:\b(?:NASDAQ|NYSE|NYSE American|TSX|TSXV|TSX-V)\s*:\s*|\bticker\s+|\bsymbol\s+)IPA\b", re.IGNORECASE)
OLD_TICKER_WORD = re.compile(r"(?<![A-Za-z0-9])IPA(?![A-Za-z0-9])")
BOOLEAN_COLUMNS = ("mentions_company", "mentions_ticker", "stale_name_used", "cites_host")
COUNT_KEYS = {"company": "mentions_company", "ticker": "mentions_ticker", "stale": "stale_name_used", "cites_host": "cites_host"}


def load_prompts(path: str | Path) -> list[str]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [s for s in (ln.strip() for ln in lines) if s and not s.startswith("#")]


def _word(term: str, flags: int = re.IGNORECASE) -> re.Pattern[str]:
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", flags)


def _mentions_company(profile: CompanyProfile, text: str) -> bool:
    return bool(_word(profile.short_name).search(text)) or profile.legal_name.lower() in text.lower()


def _mentions_ticker(profile: CompanyProfile, text: str) -> bool:
    if _word(profile.ticker, 0).search(text):
        return True
    # lower or mixed case only counts with an exchange or bracket context
    ctx = rf"(?:\b(?:NASDAQ|NYSE|TSX|TSXV)\s*:\s*|\()\s*{re.escape(profile.ticker)}(?![A-Za-z0-9])"
    return bool(re.search(ctx, text, re.IGNORECASE))


def _former_name_patterns(profile: CompanyProfile) -> list[re.Pattern[str]]:
    terms: list[str] = []
    for name in profile.former_names:
        terms.append(name)
        first = name.split()[0].strip(".,") if name.split() else ""
        if first:
            terms.append(first)
    return [_word(t) for t in dict.fromkeys(terms)]


def _is_stale_mention(profile: CompanyProfile, text: str, start: int, end: int) -> bool:
    # a renaming word close to the old name ("formerly ImmunoPrecise", "ImmunoPrecise, renamed ...") clears it,
    # as does "now <new name>" right after it; the new name on its own does not, since
    # "ImmunoPrecise Antibodies Ltd. HYFT" is still a stale answer
    window = text[max(0, start - QUALIFIER_WINDOW) : end + QUALIFIER_WINDOW]
    now_new_name = rf"\bnow\s+(?:\w+\s+){{0,2}}{re.escape(profile.short_name)}"
    return not (QUALIFIERS.search(window) or re.search(now_new_name, window, re.IGNORECASE))


def _stale_name_used(profile: CompanyProfile, text: str) -> bool:
    spans = [m.span() for pat in _former_name_patterns(profile) for m in pat.finditer(text)]
    if spans or OLD_TICKER_CONTEXT.search(text):
        # the old ticker counts only alongside a former name or in ticker context
        spans += [m.span() for m in OLD_TICKER_WORD.finditer(text)]
    return any(_is_stale_mention(profile, text, s, e) for s, e in spans)


def grade_text(profile: CompanyProfile, text: str) -> dict:
    return {
        "mentions_company": _mentions_company(profile, text),
        "mentions_ticker": _mentions_ticker(profile, text),
        "stale_name_used": _stale_name_used(profile, text),
    }


def cites_host(sources: list[str]) -> bool:
    for src in sources:
        try:
            host = (urlparse(src.strip()).hostname or "").lower()
        except ValueError:
            continue
        if host in OWN_HOSTS or host.endswith("." + OWN_DOMAIN):
            return True
    return False


def excerpt(text: str, limit: int = EXCERPT_LIMIT) -> str:
    return re.sub(r"\s+", " ", text.replace("|", " ")).strip()[:limit].strip()


def build_entry(
    profile: CompanyProfile, when: date, assistant: str, prompt_id: int, prompts: list[str], answer_text: str, sources: list[str], notes: str
) -> dict:
    name = assistant.strip().lower()
    if name not in ASSISTANTS:
        raise ValueError(f"unknown assistant {assistant!r}; expected one of {', '.join(ASSISTANTS)}")
    if not 1 <= prompt_id <= len(prompts):
        raise ValueError(f"prompt_id {prompt_id} is outside 1..{len(prompts)}")
    if not answer_text.strip():
        raise ValueError("the answer is empty")
    graded = grade_text(profile, answer_text)
    return {
        "date": when.isoformat(),
        "assistant": name,
        "prompt_id": prompt_id,
        "prompt": prompts[prompt_id - 1],
        **graded,
        "cites_host": cites_host(sources),
        "sources": "; ".join(sources),
        "excerpt": excerpt(answer_text),
        "notes": notes,
    }


def append_entry(path: Path, entry: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not path.exists() or path.stat().st_size == 0
    if not is_new:
        with path.open(encoding="utf-8-sig", newline="") as fh:
            header = next(csv.reader(fh), [])
        if tuple(header) != PROBE_LOG_COLUMNS:
            raise ValueError(f"{path} has header {header}, expected {list(PROBE_LOG_COLUMNS)}")
    with path.open("a", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=PROBE_LOG_COLUMNS)
        if is_new:
            writer.writeheader()
        writer.writerow({c: entry.get(c, "") for c in PROBE_LOG_COLUMNS})


def read_log(path: Path) -> list[dict]:
    path = Path(path)
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    return [{**r, **{c: r.get(c, "") == "True" for c in BOOLEAN_COLUMNS}} for r in rows]


def _row_day(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value or "").strip()[:10])
    except ValueError:
        return None


def summarize(rows: list[dict], start: date, end: date) -> dict[str, dict]:
    def blank() -> dict:
        return {"prompts": 0, "company": 0, "ticker": 0, "stale": 0, "cites_host": 0}

    out: dict[str, dict] = defaultdict(blank)
    out["all"] = blank()
    for r in rows:
        day = _row_day(r.get("date"))
        if day is None or not start <= day <= end:
            continue
        for key in (str(r.get("assistant") or "unknown"), "all"):
            out[key]["prompts"] += 1
            for k, col in COUNT_KEYS.items():
                out[key][k] += 1 if r.get(col) else 0
    return dict(out)
