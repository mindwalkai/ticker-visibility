"""Quarter-end pre-flight: is the new interim 6-K on EDGAR, what does it report, and which profile
fields still describe the previous quarter. Run it on results day before touching the profile, and
again before the deploy; everything it prints is public information from EDGAR and the profile."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from ticker_visibility.model import CompanyProfile
from ticker_visibility.server import edgar_data, xbrl_instance
from ticker_visibility.server.filing_index import parse_index

ORDINALS = {1: "first quarter", 2: "second quarter", 3: "third quarter", 0: "fiscal year"}
PRIOR = {1: "fourth quarter", 2: "first quarter", 3: "second quarter", 0: "third quarter"}
DEPLOY_COMMAND = "flyctl deploy --app mindwalk-agent --remote-only --ha=false"
TEST_COMMAND = "uv run pytest -q"
RENDER_COMMAND = "uv run tv render --base-url https://www.mindwalkai.com --agent-base-url https://agent.mindwalkai.com --out out/publish"
FIGURE_FIELDS = (
    ("revenue", "Revenue"),
    ("profit_loss", "Profit (loss)"),
    ("cash_and_cash_equivalents", "Cash"),
    ("total_assets", "Total assets"),
    ("equity", "Equity"),
)
_INTERIM_WORDS = re.compile(r"interim|three months|six months|nine months", re.I)
_IXBRL_MARK = re.compile(r"\biXBRL\b")
# "first quarter of fiscal 2027" or "first quarter statements" describe the old period; "the first quarter ends July 31" does not.
_PRIOR_PERIOD_USES = r" (of fiscal|of the fiscal|statements|results|figures|of 20\d\d)"


@dataclass(frozen=True)
class Finding:
    level: str  # todo, info, ok
    item: str
    detail: str


def quarter_label(quarter_end: date, fiscal_year_end: str) -> tuple[str, int, str, str]:
    """('Q2', 2027, 'second quarter', 'first quarter') for a quarter end and an MM-DD fiscal year end."""
    fye_month = int(fiscal_year_end[:2])
    q = ((quarter_end.month - fye_month) % 12) // 3
    code = "FY" if q == 0 else f"Q{q}"
    return code, xbrl_instance.fiscal_year_for(quarter_end.isoformat(), fiscal_year_end), ORDINALS[q], PRIOR[q]


def latest_quarter_end(today: date, fiscal_year_end: str) -> date:
    """The most recent fiscal quarter end on or before ``today``."""
    fye_month = int(fiscal_year_end[:2])
    year, month = today.year, today.month
    for _ in range(12):
        if (month - fye_month) % 3 == 0 and _month_end(year, month) <= today:
            return _month_end(year, month)
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    raise ValueError("no quarter end found")  # unreachable: every 3-month window holds one


def _month_end(year: int, month: int) -> date:
    nxt = date(year + (month // 12), month % 12 + 1, 1)
    return date.fromordinal(nxt.toordinal() - 1)


def find_quarter_filing(filings: list[dict[str, Any]], quarter_end: date) -> dict[str, Any] | None:
    """The XBRL-tagged periodic filing whose period of report is ``quarter_end``, newest first."""
    end = quarter_end.isoformat()
    return next((f for f in filings if f["report_date"] == end), None)


def statements_url(index_html: str, fallback: str | None = None) -> str | None:
    """The inline-XBRL exhibit carrying the financial statements (EX-99.x marked iXBRL), else the primary document."""
    rows = parse_index(index_html)
    for row in rows:
        if row["type"].upper().startswith("EX-99") and _IXBRL_MARK.search(row["filename"]):
            return row["url"]
    for row in rows:
        if _IXBRL_MARK.search(row["filename"]):
            return row["url"]
    return fallback


def text_mentions(text: str, phrases: tuple[str, ...]) -> list[tuple[int, str]]:
    """Lines of ``text`` that name any of ``phrases``, case-insensitively, with 1-based line numbers."""
    wanted = tuple(p.lower() for p in phrases)
    return [(n, line.strip()) for n, line in enumerate(text.splitlines(), start=1) if any(p in line.lower() for p in wanted)]


def stale_items(profile: CompanyProfile, quarter_end: date) -> list[Finding]:
    """Profile fields that a new quarter's statements normally change and that are still dated before ``quarter_end``."""
    _, _, _, prior = quarter_label(quarter_end, profile.reporting.fiscal_year_end)
    describes_prior = re.compile(re.escape(prior) + _PRIOR_PERIOD_USES, re.I)
    out: list[Finding] = []
    cs = profile.capital_structure
    if cs is not None:
        latest = cs.latest_shares
        if latest is None or latest.as_of < quarter_end:
            have = f"{latest.shares:,} at {latest.as_of}" if latest else "none"
            out.append(
                Finding(
                    "todo",
                    "shares_outstanding",
                    f"latest filed count in the profile is {have}; add the {quarter_end} count from the share capital note and any later cover-page count",
                )
            )
        for d in cs.dilutive_instruments:
            if d.as_of < quarter_end:
                out.append(
                    Finding("todo", f"dilutive_instruments.{d.kind}", f"{d.count:,} as of {d.as_of}; refresh count and detail from the {quarter_end} notes")
                )
        if cs.fully_diluted is None or cs.fully_diluted.as_of < quarter_end:
            out.append(Finding("todo", "fully_diluted", "recompute from the refreshed share count, options, RSUs and warrants, and restate the note"))
        if cs.repurchase_program and describes_prior.search(cs.repurchase_program):
            out.append(Finding("todo", "repurchase_program", f"text still describes the {prior}"))
        if cs.debt and "undrawn" in cs.debt.lower():
            out.append(Finding("info", "debt", "says undrawn at closing; confirm against the new statements and the subsequent-events note"))
    for c in profile.data_corrections:
        interim_source = bool(_INTERIM_WORDS.search(c.source.document))
        names_prior = bool(describes_prior.search(c.correct) or describes_prior.search(c.often_shown))
        if (c.as_of and c.as_of < quarter_end and interim_source) or names_prior:
            out.append(Finding("todo", f"data_corrections.{c.field}", f"dated {c.as_of}; restate from the {quarter_end} statements"))
    if not any(e.kind == "earnings" and e.confirmed for e in profile.events):
        out.append(Finding("info", "events", "no confirmed results date in the profile; add it once the company announces the call, remove it after"))
    return out


def _figure_rows(period: dict[str, Any]) -> list[str]:
    comp = period.get("comparative") or {}
    rows = [f"| | {period['period_end']} | {comp.get('period_end', 'n/a')} |", "|---|---|---|"]
    for key, label in FIGURE_FIELDS:
        if key in period:
            rows.append(f"| {label} | {period[key]:,} | {comp[key]:,} |" if key in comp else f"| {label} | {period[key]:,} | n/a |")
    return rows


def build_report(
    profile: CompanyProfile,
    yaml_text: str,
    quarter_end: date,
    *,
    filing: dict[str, Any] | None,
    period: dict[str, Any] | None,
    statements_url: str | None,
    today: date | None = None,
) -> str:
    """The pre-flight as markdown: filing status, filed figures, profile work, ship commands."""
    code, fy, name, prior = quarter_label(quarter_end, profile.reporting.fiscal_year_end)
    label = f"{code} FY{fy}"
    lines = [
        f"# {label} pre-flight for {profile.ticker}, run {today or date.today()}",
        "",
        f"Quarter ended {quarter_end} ({name} of fiscal {fy}).",
        "",
        "## 1. Filing status",
        "",
    ]
    if filing is None:
        lines += [
            f"The {label} interim statements are not on EDGAR yet (no XBRL-tagged 6-K with period of report {quarter_end}). "
            "Nothing to ship. Re-run after the 6-K is furnished."
        ]
    else:
        lines += [f"Form {filing['form']} accession {filing['accession']}, filed {filing['filed']}, period of report {filing['report_date']}."]
        if statements_url:
            lines += [f"Financial statements exhibit: {statements_url}"]
        if period:
            lines += [
                "",
                f"## 2. Figures as filed ({period.get('currency', 'CAD')}, read from the filing's XBRL instance)",
                "",
                *_figure_rows(period),
                "",
                f"Instance document: {period.get('instance_url', '')}",
                "",
                "The financials tool serves these automatically once the server's hourly cache refreshes; the USD block converts them at Bank of Canada rates.",
            ]
        else:
            lines += ["", "The filing is on EDGAR but its XBRL instance could not be read; check the index page by hand."]
    lines += ["", "## 3. Profile fields to update in company/hyft.yaml", ""]
    findings = stale_items(profile, quarter_end)
    todos = [f for f in findings if f.level == "todo"]
    infos = [f for f in findings if f.level != "todo"]
    lines += [f"- [ ] {f.item}: {f.detail}" for f in todos] or ["- Nothing dated before the quarter end."]
    if infos:
        lines += ["", "Check also:", *[f"- {f.item}: {f.detail}" for f in infos]]
    mentions = text_mentions(yaml_text, (prior,))
    if mentions:
        lines += ["", f"Lines still naming the {prior}:", *[f"- line {n}: {line}" for n, line in mentions]]
    lines += [
        "",
        "## 4. Ship",
        "",
        f"1. `{TEST_COMMAND}` (all green, including the capital structure arithmetic tests).",
        "2. Ask the release owner once, set PRE_Q2_GATE = \"0\" under [env] in fly.toml, then deploy:",
        f"   `{DEPLOY_COMMAND}`",
        "3. Smoke the live host: /healthz, /facts.json carries capital_structure, the financials tool shows the new period_end.",
        f"4. `{RENDER_COMMAND}`, build the ASCII llms.txt, Replace llms, facts.json and facts.md in HubSpot Files (see PUBLISH-HUBSPOT-2026-12-02.md).",
        "5. Verify www.mindwalkai.com serves byte-identical files; record the release in AGENT-ENDPOINT.md.",
        "",
        "Rules: no stock price, no analyst targets, no financing threads, Communications Bible wording, no em dashes.",
    ]
    return "\n".join(lines) + "\n"


def run(profile: CompanyProfile, profile_path: Path, quarter_end: date) -> str:
    """Network-backed pre-flight against EDGAR."""
    filings = xbrl_instance.xbrl_filings(edgar_data.fetch_submissions(profile.listing.cik))
    filing = find_quarter_filing(filings, quarter_end)
    period = None
    exhibit = None
    if filing:
        with httpx.Client(headers=edgar_data._user_agent(), timeout=60, follow_redirects=True) as client:
            period = xbrl_instance.fetch_filing_financials(client, profile.listing.cik, filing)
            index = client.get(f"{edgar_data.filing_url(profile.listing.cik, filing['accession'])}{filing['accession']}-index.htm")
            exhibit = statements_url(index.text) if index.is_success else None
    return build_report(profile, profile_path.read_text(encoding="utf-8"), quarter_end, filing=filing, period=period, statements_url=exhibit)
