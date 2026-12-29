import json
from datetime import date
from pathlib import Path

import pytest

from tests.conftest import requires_gated
from ticker_visibility.model import Event, load_profile
from ticker_visibility.render import render_all

PROFILE = Path(__file__).resolve().parents[1] / "company" / "hyft.yaml"
BASE = "https://ir.example.com"


@pytest.fixture(scope="module")
def profile():
    return load_profile(PROFILE)


@pytest.fixture(scope="module")
def surfaces(profile):
    return render_all(profile, BASE, today=date(2026, 12, 1))


def test_renders_every_expected_path(surfaces):
    assert set(surfaces) == {
        "/facts.json",
        "/facts.md",
        "/llms.txt",
        "/organization.jsonld",
        "/.well-known/agent-card.json",
        "/.well-known/ard.json",
        "/.well-known/ai-catalog.json",
        "/mcp/server-card",
        "/.well-known/security.txt",
        "/boilerplate.txt",
    }


def test_json_surfaces_are_valid_json(surfaces):
    for path, body in surfaces.items():
        if path.endswith((".json", ".jsonld")):
            json.loads(body)


def test_facts_json_carries_identity_and_listing(surfaces, profile):
    facts = json.loads(surfaces["/facts.json"])
    assert facts["ticker"] == "HYFT"
    assert facts["identifiers"]["cik"] == profile.listing.cik
    assert facts["reporting"]["filer_type"] == "foreign_private_issuer"
    assert facts["former_names"] == ["ImmunoPrecise Antibodies Ltd."]
    assert facts["links"]["mcp_server"] == f"{BASE}/mcp"


def test_upcoming_events_respect_today(profile):
    dated = profile.model_copy(update={"events": [Event(date=date(2026, 12, 14), title="Results", kind="earnings", confirmed=True)]})
    before = render_all(dated, BASE, today=date(2026, 12, 1))
    after = render_all(dated, BASE, today=date(2027, 1, 1))
    assert json.loads(before["/facts.json"])["upcoming_events"]
    assert json.loads(after["/facts.json"])["upcoming_events"] == []


def test_profile_publishes_no_unconfirmed_events_or_fields(profile):
    assert all(e.confirmed for e in profile.events)
    assert profile.needs_confirmation == []


@requires_gated
def test_agent_card_has_five_skills_and_provider(surfaces):
    card = json.loads(surfaces["/.well-known/agent-card.json"])
    assert card["protocolVersion"] == "1.0"
    assert {s["id"] for s in card["skills"]} == {"describe", "filings", "events", "capital_structure", "ask"}
    assert card["provider"]["organization"] == "MindWalk Holdings Corp."


def test_ard_lists_mcp_and_a2a_resources(surfaces):
    ard = json.loads(surfaces["/.well-known/ard.json"])
    kinds = {r["type"] for r in ard["resources"]}
    assert {"mcp_server", "a2a_agent", "document"} <= kinds
    assert ard["publisher"]["identifiers"]["ticker"] == "XNAS:HYFT"


def test_jsonld_is_schema_org_corporation_with_ticker(surfaces):
    ld = json.loads(surfaces["/organization.jsonld"])
    assert ld["@type"] == "Corporation"
    assert ld["tickerSymbol"] == "XNAS HYFT"
    assert any(i["propertyID"] == "CIK" for i in ld["identifier"])


def test_boilerplate_names_exchange_and_ticker(surfaces):
    assert "(Nasdaq: HYFT)" in surfaces["/boilerplate.txt"]


def test_pipeline_entries_are_filed_and_framed_as_preclinical(surfaces, profile):
    """Every program names the filing its stage comes from; the note above the list says no program is clinical."""
    assert profile.pipeline, "the profile lists the filed programs"
    for p in profile.pipeline:
        assert p.stage and p.as_of and p.source
        assert str(p.source_url).startswith("https://www.sec.gov/Archives/edgar/data/")
    facts = json.loads(surfaces["/facts.json"])
    assert facts["pipeline_note"].startswith("All programs are preclinical.")
    assert facts["pipeline"][0]["source_url"] == str(profile.pipeline[0].source_url)
    assert "null" not in json.dumps(facts["products"])
    md = surfaces["/facts.md"]
    assert "## Pipeline" in md and "All programs are preclinical." in md
    first = profile.pipeline[0]
    assert f"Source: {first.source} ({first.source_url}), as of {first.as_of.isoformat()}." in md


def test_no_internal_document_is_named_as_a_source(surfaces):
    """Sources are filings or the public site; the name of an internal governance document never reaches a served surface."""
    for path, body in surfaces.items():
        assert "Communications Bible" not in body, path


def test_no_em_dashes_anywhere(surfaces):
    for path, body in surfaces.items():
        assert "—" not in body, path


def test_without_agents_omits_agent_surfaces_and_links(profile):
    surfaces = render_all(profile, BASE, today=date(2026, 12, 1), agents=False)
    assert set(surfaces) == {"/facts.json", "/facts.md", "/llms.txt", "/organization.jsonld", "/boilerplate.txt"}
    joined = "\n".join(surfaces.values())
    assert "/mcp" not in joined
    assert "agent-card.json" not in joined
    assert "## Agents" not in surfaces["/llms.txt"]
    links = json.loads(surfaces["/facts.json"])["links"]
    assert "mcp_server" not in links and "agent_card" not in links
    assert links["investor_relations"].startswith("https://")


def test_with_agents_is_the_default(profile):
    assert "/.well-known/agent-card.json" in render_all(profile, BASE, today=date(2026, 12, 1))


AGENT = "https://agent.example.com"


def test_agent_base_url_moves_agent_links_but_not_static_ones(profile):
    """The static set lives on the corporate site; the MCP server and discovery files live on the agent host."""
    split = render_all(profile, BASE, today=date(2026, 12, 1), agent_base_url=AGENT)
    facts = json.loads(split["/facts.json"])
    assert facts["links"]["mcp_server"] == f"{AGENT}/mcp"
    assert facts["links"]["agent_card"] == f"{AGENT}/.well-known/agent-card.json"
    assert facts["links"]["website"].startswith("https://www.mindwalkai.com")
    assert f"{AGENT}/mcp" in split["/llms.txt"]
    assert f"{BASE}/facts.md" in split["/llms.txt"]
    assert f"{AGENT}/mcp" in split["/facts.md"]
    assert f"{BASE}/facts.json" in split["/facts.md"]


def test_discovery_files_are_self_contained_on_the_agent_host(profile):
    """agent-card, ARD and AI catalog are served by the agent host, so every URL in them points there."""
    split = render_all(profile, BASE, today=date(2026, 12, 1), agent_base_url=AGENT)
    card = json.loads(split["/.well-known/agent-card.json"])
    ard = json.loads(split["/.well-known/ard.json"])
    catalog = json.loads(split["/.well-known/ai-catalog.json"])
    assert card["url"] == f"{AGENT}/a2a"
    assert card["documentationUrl"] == f"{AGENT}/facts.md"
    assert {r["url"] for r in ard["resources"]} == {
        f"{AGENT}/facts.json",
        f"{AGENT}/facts.md",
        f"{AGENT}/mcp",
        f"{AGENT}/.well-known/agent-card.json",
        f"{AGENT}/filings.md",
    }
    assert {e["url"] for e in catalog["entries"]} == {
        f"{AGENT}/mcp/server-card",
        f"{AGENT}/.well-known/agent-card.json",
        f"{AGENT}/facts.json",
        f"{AGENT}/facts.md",
        f"{AGENT}/filings.md",
    }
    assert json.loads(split["/mcp/server-card"])["remotes"][0]["url"] == f"{AGENT}/mcp"
    assert f"Canonical: {AGENT}/.well-known/security.txt" in split["/.well-known/security.txt"]


def test_agent_base_url_defaults_to_base_url(profile):
    same = render_all(profile, BASE, today=date(2026, 12, 1))
    explicit = render_all(profile, BASE, today=date(2026, 12, 1), agent_base_url=BASE)
    assert same == explicit


CONNECT = "https://www.mindwalkai.com/connect-your-assistant"


def test_connect_url_is_linked_from_every_static_surface(profile):
    """The human page that explains how to add the server is linked wherever the agent links are."""
    split = render_all(profile, BASE, today=date(2026, 12, 1), agent_base_url=AGENT)
    assert json.loads(split["/facts.json"])["links"]["connect_assistant"] == CONNECT
    assert f"- Connect your assistant: {CONNECT}" in split["/facts.md"]
    assert f"[Connect your assistant]({CONNECT})" in split["/llms.txt"]


def test_connect_url_is_omitted_without_agents_or_when_unset(profile):
    quiet = render_all(profile, BASE, today=date(2026, 12, 1), agents=False)
    assert "connect-your-assistant" not in "".join(quiet.values())
    bare = profile.model_copy(update={"connect_url": None})
    loud = render_all(bare, BASE, today=date(2026, 12, 1))
    assert "connect-your-assistant" not in "".join(loud.values())
    assert "connect_assistant" not in json.loads(loud["/facts.json"])["links"]
