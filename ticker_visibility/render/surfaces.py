"""Render every machine-facing surface from the canonical CompanyProfile.

Each function is pure: profile plus base URL in, text out. ``render_all`` returns a mapping of
site-relative paths to file contents, ready to be written to a static host next to the IR site.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from urllib.parse import urlparse

from mcp_types.version import SUPPORTED_PROTOCOL_VERSIONS

from ticker_visibility.model import CapitalStructure, CompanyProfile, Contact, DataCorrection, Product, RegistrationStatement

ARD_VERSION = "0.9"
A2A_PROTOCOL_VERSION = "1.0"
MCP_PATH = "/mcp"
AGENT_CARD_PATH = "/.well-known/agent-card.json"
FILINGS_MD_PATH = "/filings.md"
FILINGS_JSON_PATH = "/filings.json"
FILINGS_HISTORY_YEARS = 5  # how far back the filing index and the filed texts go
ARD_PATH = "/.well-known/ard.json"
AI_CATALOG_PATH = "/.well-known/ai-catalog.json"
AI_CATALOG_SPEC_VERSION = "0.9"
SERVER_CARD_PATH = "/mcp/server-card"  # SEP-2127 recommends the card next to the streamable HTTP endpoint it describes
SERVER_CARD_MIME = "application/mcp-server-card+json"
SERVER_CARD_SCHEMA = "https://static.modelcontextprotocol.io/schemas/v1/server-card.schema.json"
SERVER_VERSION = "0.1.0"  # the server's own version, shared by the agent card and the server card
REPOSITORY_URL = "https://github.com/mindwalkai/ticker-visibility"
ICON_PATH = "/apple-touch-icon.png"  # shipped by the server package; 180 by 180 PNG
SECURITY_TXT_PATH = "/.well-known/security.txt"
SECURITY_TXT_ALIAS = "/security.txt"
SECURITY_TXT_DAYS = 180  # RFC 9116 wants Expires less than a year ahead; the server re-renders the file on every read
LLMS_TXT_PATH = "/llms.txt"
FACTS_JSON_PATH = "/facts.json"
FACTS_MD_PATH = "/facts.md"
JSONLD_PATH = "/organization.jsonld"
BOILERPLATE_PATH = "/boilerplate.txt"


def _url(base_url: str, path: str) -> str:
    return base_url.rstrip("/") + path


def publisher_host(profile: CompanyProfile) -> str:
    """The company's web host without ``www.``; the publisher segment of every ``urn:air`` identifier."""
    return (urlparse(str(profile.website)).hostname or "").removeprefix("www.")


def server_name(profile: CompanyProfile) -> str:
    """Reverse-DNS server name for the server card: ``com.example/investor-facts``."""
    return ".".join(reversed(publisher_host(profile).split("."))) + "/investor-facts"


def security_contact(profile: CompanyProfile) -> Contact | None:
    """Who security.txt names: the investor relations contact, or nothing (press and sales mailboxes are not security contacts)."""
    for contact in profile.contacts:
        if "investor" in contact.role.lower() and contact.email.strip() == contact.email and not any(c.isspace() for c in contact.email):
            return contact
    return None


def _agent_links(profile: CompanyProfile, agent_base: str) -> dict[str, str]:
    links = {"mcp_server": _url(agent_base, MCP_PATH), "agent_card": _url(agent_base, AGENT_CARD_PATH), "filings_explained": _url(agent_base, FILINGS_MD_PATH)}
    if profile.connect_url:
        links["connect_assistant"] = str(profile.connect_url)
    return links


def _profile_extras(profile: CompanyProfile) -> dict:
    """Share structure, registrations and corrections, present only when the profile carries them."""
    out: dict = {}
    if profile.capital_structure:
        out["capital_structure"] = profile.capital_structure.model_dump(mode="json")
    if profile.registrations:
        out["registrations"] = [r.model_dump(mode="json") for r in profile.registrations]
    if profile.data_corrections:
        out["data_corrections"] = [c.model_dump(mode="json") for c in profile.data_corrections]
    return out


def tool_names(profile: CompanyProfile, ask: bool = False) -> list[str]:
    """The MCP tools the server exposes for this profile, in the order the server registers them; ``ask`` only when the host has a model credential."""
    gated = (
        ["capital_structure", "registration_statements", "data_corrections"]
        if (profile.capital_structure or profile.registrations or profile.data_corrections)
        else []
    )
    return [
        "describe",
        "recent_filings",
        "upcoming_events",
        "history",
        "press_releases",
        "financials",
        "filing_index",
        "filing_text",
        *gated,
        "faq",
        *(["ask"] if ask else []),
        "search",
        "fetch",
    ]


def _capital_skill(profile: CompanyProfile) -> list[dict]:
    if not (profile.capital_structure or profile.registrations or profile.data_corrections):
        return []
    return [
        {
            "id": "capital_structure",
            "name": "Capital structure and registration statements",
            "description": "Filed share counts, options, RSUs, warrants, fully diluted count, holders above 5%, shelf registration status, and corrections to figures third-party data pages often get wrong.",
            "tags": ["shares", "shelf", "data-quality", profile.ticker],
            "examples": [f"How many {profile.ticker} shares are outstanding?", f"Does {profile.short_name} have an effective shelf registration?"],
        }
    ]


def _identifier_block(profile: CompanyProfile) -> dict:
    """FIGI, file number, LEI and the dated change history, each only when the profile carries it."""
    lst = profile.listing
    out: dict = {}
    if lst.figi:
        out["figi"] = lst.figi
    if lst.share_class_figi:
        out["share_class_figi"] = lst.share_class_figi
    if lst.sec_file_number:
        out["sec_file_number"] = lst.sec_file_number
    if lst.lei:
        out["lei"] = {"lei": lst.lei.lei, "registered_name": lst.lei.registered_name, "status": lst.lei.status}
    if profile.identifier_history:
        out["history"] = [
            {"kind": c.kind, "old": c.old, "new": c.new, "effective": c.effective.isoformat(), "source": str(c.source.url) if c.source else None}
            for c in profile.identifier_history
        ]
    return out


def _identifier_sources(profile: CompanyProfile) -> list[dict]:
    """The citations behind the identifier history, the FIGI lookup and the LEI record."""
    rows = [(c.kind, c.source) for c in profile.identifier_history]
    rows += [("figi", profile.listing.figi_source)]
    rows += [("lei", profile.listing.lei.source if profile.listing.lei else None)]
    return [{"kind": kind, **src.model_dump(mode="json")} for kind, src in rows if src]


def render_identifiers_markdown(profile: CompanyProfile) -> str:
    """The section "Identifiers and their history": one line per change, the FIGI and the LEI with its status. Empty when there is nothing to say."""
    lst = profile.listing
    if not (profile.identifier_history or lst.figi or lst.lei):
        return ""
    lines = ["## Identifiers and their history", ""]
    for c in profile.identifier_history:
        src = f" ([{c.source.document}]({c.source.url}))" if c.source else ""
        lines.append(f"- {c.effective.isoformat()}: {c.kind} {c.old} to {c.new}{src}")
    if lst.figi:
        fig = f"- FIGI: composite {lst.figi}" + (f", share class {lst.share_class_figi}" if lst.share_class_figi else "")
        if lst.figi_source:
            fig += f" ([{lst.figi_source.document}]({lst.figi_source.url}), looked up {lst.figi_source.date.isoformat()})"
        lines.append(fig)
    if lst.sec_file_number:
        lines.append(f"- SEC file number: {lst.sec_file_number}")
    if lst.lei:
        lei = lst.lei
        line = f"- LEI: {lei.lei}, registered under the name {lei.registered_name}, registration status {lei.status.upper()}"
        if lei.source:
            line += f" ([{lei.source.document}]({lei.source.url}), looked up {lei.source.date.isoformat()})"
        lines.append(line)
    return "\n".join(lines) + "\n"


def render_facts_json(profile: CompanyProfile, base_url: str, today: date | None = None, agents: bool = True, agent_base_url: str | None = None) -> str:
    """Flat, stable JSON of public facts. The thing a bot should fetch first."""
    agent_base = agent_base_url or base_url
    agent_links = _agent_links(profile, agent_base) if agents else {}
    data = {
        "ticker": profile.ticker,
        "exchange": profile.listing.exchange_display,
        "exchange_mic": profile.listing.exchange,
        "legal_name": profile.legal_name,
        "short_name": profile.short_name,
        "former_names": profile.former_names,
        "one_liner": f"{profile.legal_name} {profile.one_liner}",
        "description": profile.description,
        "identifiers": {
            "cik": profile.listing.cik,
            "cusip": profile.listing.cusip,
            "isin": profile.listing.isin,
            "sic": profile.listing.sic,
            "sic_description": profile.listing.sic_description,
            **_identifier_block(profile),
        },
        "classification": {
            "sector": profile.listing.sector,
            "industry": profile.listing.industry,
            "keywords": profile.keywords,
        },
        "headquarters": {
            "city": profile.headquarters_city,
            "region": profile.headquarters_region,
            "country": profile.headquarters_country,
        },
        "incorporation_jurisdiction": profile.incorporation_jurisdiction,
        "founded": profile.founded,
        "employees": profile.employees,
        "reporting": profile.reporting.model_dump(),
        "trading_currency": profile.listing.trading_currency,
        "options_listed": profile.listing.options_listed,
        **_profile_extras(profile),
        "executives": [e.model_dump() for e in profile.executives],
        "products": [p.model_dump(mode="json", exclude_none=True) for p in profile.products],
        "pipeline_note": profile.pipeline_note,
        "pipeline": [p.model_dump(mode="json", exclude_none=True) for p in profile.pipeline],
        "upcoming_events": [{**e.model_dump(mode="json")} for e in profile.upcoming_events(today)],
        "faq": [f.model_dump() for f in profile.faq],
        "history": [h.model_dump(mode="json") for h in profile.history],
        "sources": {
            **{k: c.model_dump(mode="json") for k, c in profile.citations.items()},
            **({"identifier_history": _identifier_sources(profile)} if _identifier_sources(profile) else {}),
        },
        "links": {
            "website": str(profile.website),
            "investor_relations": str(profile.ir_url),
            "sec_filings": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={profile.listing.cik}",
            **agent_links,
            **{k: str(v) for k, v in profile.social.items()},
        },
    }
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def _pipeline_line(p: Product) -> str:
    """One pipeline bullet: summary, filed stage, and the filing it comes from with its date."""
    line = f"- **{p.name}**: {p.summary}"
    if p.stage:
        line += f" Stage: {p.stage}."
    if p.source:
        where = f" ({p.source_url})" if p.source_url else ""
        when = f", as of {p.as_of.isoformat()}" if p.as_of else ""
        line += f" Source: {p.source}{where}{when}."
    return line


def render_facts_markdown(profile: CompanyProfile, base_url: str, today: date | None = None, agents: bool = True, agent_base_url: str | None = None) -> str:
    """Human and LLM readable facts page. Same content as facts.json, in prose and tables."""
    agent_base = agent_base_url or base_url
    lines = [
        f"# {profile.legal_name} ({profile.listing.exchange_display}: {profile.ticker})",
        "",
        f"{profile.legal_name} {profile.one_liner}",
        "",
        profile.description,
        "",
        "## Key facts",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Ticker | {profile.ticker} ({profile.listing.exchange_display}) |",
        f"| Legal name | {profile.legal_name} |",
    ]
    if profile.former_names:
        lines.append(f"| Former names | {', '.join(profile.former_names)} |")
    lines += [
        f"| Headquarters | {profile.headquarters} |",
        f"| Incorporated in | {profile.incorporation_jurisdiction} |",
        f"| SEC filer type | {profile.reporting.filer_type.replace('_', ' ')} ({', '.join(profile.reporting.periodic_forms)}) |",
        f"| Fiscal year end | {profile.reporting.fiscal_year_end} |",
        f"| Reporting currency | {profile.reporting.reporting_currency} |",
    ]
    if profile.listing.trading_currency:
        lines.append(f"| Trading currency | {profile.listing.trading_currency} (filings are in {profile.reporting.reporting_currency}) |")
    lines += [
        f"| Sector / industry | {profile.listing.sector} / {profile.listing.industry} |",
        f"| SIC | {profile.listing.sic} {profile.listing.sic_description or ''} |".replace("  ", " "),
        f"| CIK | {profile.listing.cik} |",
    ]
    if profile.listing.isin:
        lines.append(f"| ISIN | {profile.listing.isin} |")
    if profile.employees is not None:
        lines.append(f"| Employees | {profile.employees} |")
    if profile.founded:
        lines.append(f"| Founded | {profile.founded} |")
    identifiers_md = render_identifiers_markdown(profile)
    if identifiers_md:
        lines += ["", *identifiers_md.rstrip("\n").split("\n")]
    lines += ["", "## Platforms and products", ""]
    lines += [f"- **{p.name}**: {p.summary}" for p in profile.products]
    if profile.pipeline:
        lines += ["", "## Pipeline", ""]
        if profile.pipeline_note:
            lines += [profile.pipeline_note, ""]
        lines += [_pipeline_line(p) for p in profile.pipeline]
    events = profile.upcoming_events(today)
    if events:
        lines += ["", "## Upcoming events", ""]
        for e in events:
            status = "confirmed" if e.confirmed else "not yet confirmed"
            lines.append(f"- {e.date.isoformat()}: {e.title} ({e.kind}, {status})")
    if profile.executives:
        lines += ["", "## Leadership", ""]
        lines += [f"- {x.name}, {x.title}" for x in profile.executives]
    if profile.faq:
        lines += ["", "## Frequently asked questions", ""]
        for item in profile.faq:
            lines += [f"**{item.question}**", "", item.answer, ""]
    if profile.capital_structure:
        lines += _capital_lines(profile.capital_structure)
    if profile.registrations:
        lines += _registration_lines(profile.registrations)
    if profile.data_corrections:
        lines += _correction_lines(profile.data_corrections)
    if profile.history:
        lines += ["## Corporate history", ""]
        for h in profile.history:
            src = f" ([{h.source.document}]({h.source.url}))" if h.source else ""
            detail = f" {h.detail}" if h.detail else ""
            lines.append(f"- {h.date.isoformat()}: {h.title}.{detail}{src}")
        lines.append("")
    if profile.citations:
        lines += ["## Sources", "", "| Fact | Document | Date | Where |", "|---|---|---|---|"]
        for key, c in profile.citations.items():
            lines.append(f"| {key.replace('_', ' ')} | [{c.document}]({c.url}) | {c.date.isoformat()} | {c.note or ''} |")
        lines.append("")
    lines += ["## Machine-readable sources", "", f"- Facts JSON: {_url(base_url, FACTS_JSON_PATH)}"]
    if agents:
        lines += [
            f"- MCP server: {_url(agent_base, MCP_PATH)}",
            f"- MCP server card: {_url(agent_base, SERVER_CARD_PATH)}",
            f"- A2A agent card: {_url(agent_base, AGENT_CARD_PATH)}",
            f"- Filings explained: {_url(agent_base, FILINGS_MD_PATH)}",
        ]
        if profile.connect_url:
            lines.append(f"- Connect your assistant: {profile.connect_url}")
    lines += [
        f"- SEC filings: https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={profile.listing.cik}",
        f"- Investor relations: {profile.ir_url}",
        "",
    ]
    return "\n".join(lines)


_INSTRUMENT_LABELS = {"options": "Options", "rsus": "Restricted share units", "warrants": "Warrants", "convertible": "Convertible securities"}


def _capital_lines(cs: CapitalStructure) -> list[str]:
    lines = [
        "## Share structure",
        "",
        f"- Share class: {cs.share_class}. Authorized: {cs.authorized}.",
        "",
        "| Shares outstanding | As of | Source |",
        "|---|---|---|",
    ]
    for s in sorted(cs.shares_outstanding, key=lambda s: s.as_of):
        src = f"[{s.source.document}]({s.source.url})" if s.source else ""
        lines.append(f"| {s.shares:,} | {s.as_of.isoformat()} | {src}{'. ' + s.note if s.note else ''} |")
    lines.append("")
    for d in cs.dilutive_instruments:
        lines.append(f"- {_INSTRUMENT_LABELS.get(d.kind, d.kind)}: {d.count:,} at {d.as_of.isoformat()}. {d.detail or ''}".rstrip())
    if cs.fully_diluted:
        lines.append(f"- Fully diluted: {cs.fully_diluted.shares:,} at {cs.fully_diluted.as_of.isoformat()}. {cs.fully_diluted.note or ''}".rstrip())
    if cs.equity_plan_reserve:
        lines.append(f"- Equity plan reserve: {cs.equity_plan_reserve}")
    for h in cs.holders_above_5_percent:
        lines.append(f"- Holder above 5%: {h.name}, {h.percent}% at {h.as_of.isoformat()}")
    for label, value in (
        ("Insiders as a group", cs.insiders_as_group),
        ("Repurchase program", cs.repurchase_program),
        ("Dividends", cs.dividends),
        ("Debt", cs.debt),
        ("Transfer agent", cs.transfer_agent),
    ):
        if value:
            lines.append(f"- {label}: {value}")
    lines.append("")
    return lines


def _registration_lines(regs: list[RegistrationStatement]) -> list[str]:
    lines = ["## Registration statements", ""]
    for r in regs:
        effective = f"declared effective {r.effective.isoformat()}" if r.effective else "not declared effective"
        line = f"- [Form {r.form}, File No. {r.file_number}]({r.url}): filed {r.filed.isoformat()}, {effective}; status: {r.status}. {r.purpose}"
        if r.capacity:
            line += f" Capacity: {r.capacity}."
        if r.note:
            line += f" {r.note}"
        lines.append(line)
        for s in r.supplements:
            sup = f"  - Prospectus supplement of {s.date.isoformat()}: {s.amount}" + (f" with {s.agent}" if s.agent else "") + f"; {s.status}."
            lines.append(sup + (f" {s.note}" if s.note else "") + f" ([document]({s.url}))")
    lines.append("")
    return lines


def _correction_lines(corrections: list[DataCorrection]) -> list[str]:
    lines = [
        "## Corrections to third-party data",
        "",
        "Values that data vendors and aggregators often show for this company, next to what the filings say.",
        "",
        "| Field | Often shown | Correct | As of | Source |",
        "|---|---|---|---|---|",
    ]
    for c in corrections:
        as_of = c.as_of.isoformat() if c.as_of else ""
        lines.append(f"| {c.field} | {c.often_shown} | {c.correct} | {as_of} | [{c.source.document}]({c.source.url}) |")
    lines.append("")
    return lines


def render_llms_txt(profile: CompanyProfile, base_url: str, agents: bool = True, agent_base_url: str | None = None) -> str:
    agent_base = agent_base_url or base_url
    agent_lines = (
        [
            "## Agents",
            "",
            f"- [MCP server]({_url(agent_base, MCP_PATH)}): tools for facts, filings, events and questions",
            f"- [Filings explained]({_url(agent_base, FILINGS_MD_PATH)}): {FILINGS_HISTORY_YEARS} years of SEC filings, each exhibit identified in "
            "plain language, with press releases, letters, financial statements and MD&A served in full as filed",
            f"- [MCP server card]({_url(agent_base, SERVER_CARD_PATH)})",
            f"- [A2A agent card]({_url(agent_base, AGENT_CARD_PATH)})",
        ]
        + (
            [f"- [Connect your assistant]({profile.connect_url}): how to add the MCP server to Claude, ChatGPT and other clients"]
            if profile.connect_url
            else []
        )
        + [""]
        if agents
        else []
    )
    return "\n".join(
        [
            f"# {profile.legal_name} ({profile.listing.exchange_display}: {profile.ticker})",
            "",
            f"> {profile.legal_name} {profile.one_liner}",
            "",
            profile.description,
            "",
            "## Facts",
            "",
            f"- [Company facts (markdown)]({_url(base_url, FACTS_MD_PATH)}): identity, listing, reporting, products, events, FAQ"
            + (
                ", share structure, registration statements, corrections to third-party data" if (profile.capital_structure or profile.data_corrections) else ""
            ),
            f"- [Company facts (JSON)]({_url(base_url, FACTS_JSON_PATH)}): the same facts as structured data",
            *(
                [f"- The former ticker, CUSIP and ISIN and the dates they changed are listed on the facts pages ({FACTS_MD_PATH}, {FACTS_JSON_PATH})."]
                if profile.identifier_history
                else []
            ),
            f"- [Investor relations]({profile.ir_url}): releases, filings, presentations",
            f"- [SEC filings](https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={profile.listing.cik}): "
            + (", ".join("Form " + f for f in profile.reporting.periodic_forms) or "periodic reports"),
            "",
        ]
        + agent_lines
    )


def render_jsonld(profile: CompanyProfile, base_url: str) -> str:
    data = {
        "@context": "https://schema.org",
        "@type": "Corporation",
        "@id": _url(base_url, "/#organization"),
        "name": profile.short_name,
        "legalName": profile.legal_name,
        "alternateName": profile.former_names,
        "tickerSymbol": f"{profile.listing.exchange} {profile.ticker}",  # schema.org: MIC, space, symbol
        "description": f"{profile.legal_name} {profile.one_liner} {profile.description}",
        "url": str(profile.website),
        "foundingDate": str(profile.founded) if profile.founded else None,
        "numberOfEmployees": {"@type": "QuantitativeValue", "value": profile.employees} if profile.employees is not None else None,
        "address": {
            "@type": "PostalAddress",
            "addressLocality": profile.headquarters_city,
            "addressRegion": profile.headquarters_region,
            "addressCountry": profile.headquarters_country,
        },
        "identifier": [
            {"@type": "PropertyValue", "propertyID": "CIK", "value": profile.listing.cik},
            *([{"@type": "PropertyValue", "propertyID": "ISIN", "value": profile.listing.isin}] if profile.listing.isin else []),
            *([{"@type": "PropertyValue", "propertyID": "CUSIP", "value": profile.listing.cusip}] if profile.listing.cusip else []),
            *([{"@type": "PropertyValue", "propertyID": "FIGI", "value": profile.listing.figi}] if profile.listing.figi else []),
            *(
                [
                    {
                        "@type": "PropertyValue",
                        "propertyID": "LEI",
                        "value": profile.listing.lei.lei,
                        "description": f"Registration status {profile.listing.lei.status}",
                    }
                ]
                if profile.listing.lei
                else []
            ),
        ],
        "knowsAbout": profile.keywords,
        "sameAs": [str(v) for v in profile.social.values()] + [f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={profile.listing.cik}"],
        "founder": None,
        "employee": [{"@type": "Person", "name": e.name, "jobTitle": e.title} for e in profile.executives],
    }
    cleaned = {k: v for k, v in data.items() if v not in (None, [], {})}
    return json.dumps(cleaned, indent=2, ensure_ascii=False) + "\n"


def render_agent_card(profile: CompanyProfile, base_url: str) -> str:
    """A2A v1.0 agent card describing the investor-facts agent."""
    card = {
        "protocolVersion": A2A_PROTOCOL_VERSION,
        "name": f"{profile.short_name} Investor Facts",
        "description": (
            f"Public, factual information about {profile.legal_name} "
            f"({profile.listing.exchange_display}: {profile.ticker}): what the company does, listing and "
            "reporting details, filings, upcoming events and answers to common questions. "
            "All content is already public. No investment advice."
        ),
        "url": _url(base_url, "/a2a"),
        "preferredTransport": "JSONRPC",
        "version": SERVER_VERSION,
        "provider": {"organization": profile.legal_name, "url": str(profile.website)},
        "documentationUrl": _url(base_url, FACTS_MD_PATH),
        "capabilities": {"streaming": False, "pushNotifications": False},
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain", "application/json"],
        "skills": [
            {
                "id": "describe",
                "name": "Describe the company",
                "description": "One-paragraph description, identifiers, listing, reporting and classification.",
                "tags": ["investor-relations", "facts", profile.ticker],
                "examples": [f"What does {profile.short_name} do?", f"Describe {profile.ticker}"],
            },
            {
                "id": "filings",
                "name": "Recent SEC filings",
                "description": "Filings from EDGAR with form type, date and link, each exhibit inside a filing identified in plain language, "
                f"and the full text of press releases, letters, financial statements and MD&A as filed, {FILINGS_HISTORY_YEARS} years back.",
                "tags": ["sec", "filings", profile.ticker],
                "examples": [f"Latest filings for {profile.ticker}", f"Which exhibit of the latest 6-K is the {profile.short_name} press release?"],
            },
            *_capital_skill(profile),
            {
                "id": "events",
                "name": "Upcoming events",
                "description": "Earnings dates, conferences and milestones with confirmation status.",
                "tags": ["calendar", "earnings", profile.ticker],
                "examples": [f"When does {profile.short_name} report next?"],
            },
            {
                "id": "ask",
                "name": "Ask a question",
                "description": "Answers grounded only in the published facts and filings. Says so when it does not know.",
                "tags": ["faq", profile.ticker],
                "examples": [f"Is {profile.short_name} a foreign private issuer?"],
            },
        ],
    }
    return json.dumps(card, indent=2, ensure_ascii=False) + "\n"


def _resources(profile: CompanyProfile, base_url: str, ask: bool = False) -> list[dict]:
    return [
        {
            "id": f"{profile.ticker.lower()}-facts-json",
            "type": "document",
            "name": f"{profile.short_name} company facts (JSON)",
            "description": "Structured public facts: identity, listing, reporting, products, events, FAQ.",
            "url": _url(base_url, FACTS_JSON_PATH),
            "mediaType": "application/json",
        },
        {
            "id": f"{profile.ticker.lower()}-facts-md",
            "type": "document",
            "name": f"{profile.short_name} company facts (Markdown)",
            "description": "Readable version of the same facts.",
            "url": _url(base_url, FACTS_MD_PATH),
            "mediaType": "text/markdown",
        },
        {
            "id": f"{profile.ticker.lower()}-filings-md",
            "type": "document",
            "name": f"{profile.short_name} SEC filings explained",
            "description": f"{FILINGS_HISTORY_YEARS} years of SEC filings with each document inside identified in plain language and linked to its "
            "full text as filed; refreshed from EDGAR.",
            "url": _url(base_url, FILINGS_MD_PATH),
            "mediaType": "text/markdown",
        },
        {
            "id": f"{profile.ticker.lower()}-mcp",
            "type": "mcp_server",
            "name": f"{profile.short_name} Investor Facts MCP",
            "description": "Tools: " + ", ".join(tool_names(profile, ask)) + ".",
            "url": _url(base_url, MCP_PATH),
            "transport": "streamable-http",
            "authentication": {"type": "none"},
        },
        {
            "id": f"{profile.ticker.lower()}-a2a",
            "type": "a2a_agent",
            "name": f"{profile.short_name} Investor Facts agent",
            "description": "A2A agent exposing the same skills.",
            "url": _url(base_url, AGENT_CARD_PATH),
        },
    ]


def render_ard(profile: CompanyProfile, base_url: str, ask: bool = False) -> str:
    """Agentic Resource Discovery manifest at /.well-known/ard.json."""
    data = {
        "ard": ARD_VERSION,
        "publisher": {
            "name": profile.legal_name,
            "url": str(profile.website),
            "identifiers": {"ticker": f"{profile.listing.exchange}:{profile.ticker}", "cik": profile.listing.cik},
        },
        "resources": _resources(profile, base_url, ask),
        "keywords": profile.keywords + [profile.ticker, profile.legal_name],
    }
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


SERVER_CARD_DESCRIPTION_MAX = 100  # the schema's limit; the card is a pointer, the ARD and llms.txt carry the detail


def _card_description(profile: CompanyProfile) -> str:
    tail = "public company facts from its own SEC filings. Read-only."
    candidates = (
        f"{profile.legal_name} ({profile.listing.exchange_display}: {profile.ticker}): {tail}",
        f"{profile.short_name} ({profile.ticker}): {tail}",
        f"{profile.ticker}: {tail}",
    )
    return next(c for c in candidates if len(c) <= SERVER_CARD_DESCRIPTION_MAX)


def render_server_card(profile: CompanyProfile, base_url: str) -> str:
    """MCP server card (SEP-2127) at /mcp/server-card: what the server is and how to connect. Cards do not list tools."""
    data = {
        "$schema": SERVER_CARD_SCHEMA,
        "name": server_name(profile),
        "title": f"{profile.short_name} Investor Facts",
        "version": SERVER_VERSION,
        "description": _card_description(profile),
        "websiteUrl": str(profile.connect_url or profile.ir_url),
        "icons": [{"src": _url(base_url, ICON_PATH), "mimeType": "image/png", "sizes": ["180x180"]}],
        "repository": {"url": REPOSITORY_URL, "source": "github"},
        "remotes": [{"type": "streamable-http", "url": _url(base_url, MCP_PATH), "supportedProtocolVersions": list(SUPPORTED_PROTOCOL_VERSIONS)}],
    }
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def render_ai_catalog(profile: CompanyProfile, base_url: str) -> str:
    """AI Catalog (specVersion 0.9) at /.well-known/ai-catalog.json: the domain's index of cards and documents.

    Each entry names the card or document by its ``urn:air`` identifier and media type; readers fetch the artifact itself
    from ``url``. Server-card clients and the PulseMCP indexer read this file.
    """
    host = publisher_host(profile)
    documents = [r for r in _resources(profile, base_url) if r["type"] == "document"]
    data = {
        "specVersion": AI_CATALOG_SPEC_VERSION,
        "host": {
            "displayName": profile.legal_name,
            "identifier": host,
            "documentationUrl": _url(base_url, FACTS_MD_PATH),
            "logoUrl": _url(base_url, ICON_PATH),
        },
        "entries": [
            {"identifier": f"urn:air:{host}:mcp:investor-facts", "type": SERVER_CARD_MIME, "url": _url(base_url, SERVER_CARD_PATH)},
            {"identifier": f"urn:air:{host}:a2a:investor-facts", "type": "application/a2a-agent-card+json", "url": _url(base_url, AGENT_CARD_PATH)},
            *(
                {
                    "identifier": f"urn:air:{host}:document:{r['id']}",
                    "displayName": r["name"],
                    "description": r["description"],
                    "type": r["mediaType"],
                    "url": r["url"],
                }
                for r in documents
            ),
        ],
    }
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def render_security_txt(profile: CompanyProfile, base_url: str, today: date | None = None) -> str | None:
    """RFC 9116 security.txt: where to report a problem with this host, expiring well inside a year. None without a contact."""
    contact = security_contact(profile)
    if contact is None:
        return None
    # Rendered on every read, so Expires rolls forward with the host; it marks a copy stale once the host stops serving it.
    expires = datetime.combine((today or date.today()) + timedelta(days=SECURITY_TXT_DAYS), time.min, tzinfo=UTC)
    lines = [
        f"# {profile.legal_name}: security contact for this host and for the facts it publishes.",
        f"Contact: mailto:{contact.email}",
        f"Expires: {expires.isoformat().replace('+00:00', 'Z')}",
        f"Canonical: {_url(base_url, SECURITY_TXT_PATH)}",
    ]
    return "\n".join(lines) + "\n"


def render_all(
    profile: CompanyProfile, base_url: str, today: date | None = None, agents: bool = True, agent_base_url: str | None = None, ask: bool = False
) -> dict[str, str]:
    """Every surface, keyed by site-relative path.

    ``agents=False`` leaves out the MCP and A2A discovery files and every link to them, for a host
    that serves static files only. Advertising endpoints that do not answer is worse than silence.

    ``agent_base_url`` is where the MCP server and the discovery files live when that is a different
    host from the static set (a corporate CMS cannot serve ``/.well-known/`` or run a server). The
    static files then link across to it, and the discovery files are rendered entirely against it,
    since the agent host serves its own copy of every surface.

    ``ask=True`` lists the ask tool in the ARD resources; the server passes it only when it registered the tool.
    """
    agent_base = agent_base_url or base_url
    surfaces = {
        FACTS_JSON_PATH: render_facts_json(profile, base_url, today, agents, agent_base_url),
        FACTS_MD_PATH: render_facts_markdown(profile, base_url, today, agents, agent_base_url),
        LLMS_TXT_PATH: render_llms_txt(profile, base_url, agents, agent_base_url),
        JSONLD_PATH: render_jsonld(profile, base_url),
        BOILERPLATE_PATH: profile.boilerplate() + "\n",
    }
    if agents:
        surfaces |= {
            AGENT_CARD_PATH: render_agent_card(profile, agent_base),
            ARD_PATH: render_ard(profile, agent_base, ask),
            AI_CATALOG_PATH: render_ai_catalog(profile, agent_base),
            SERVER_CARD_PATH: render_server_card(profile, agent_base),
        }
        security = render_security_txt(profile, agent_base, today)
        if security is not None:
            surfaces[SECURITY_TXT_PATH] = security
    return surfaces
