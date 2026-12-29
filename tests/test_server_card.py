"""The MCP server card (SEP-2127), the AI Catalog that indexes it, and security.txt (RFC 9116)."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import jsonschema
import pytest
from mcp_types.version import LATEST_PROTOCOL_VERSION
from starlette.testclient import TestClient

from ticker_visibility.model import Contact, load_profile
from ticker_visibility.render import surfaces as sf
from ticker_visibility.render.surfaces import render_all, render_security_txt, render_server_card, security_contact, server_name
from ticker_visibility.server.mcp_server import build_server

PROFILE = Path(__file__).resolve().parents[1] / "company" / "hyft.yaml"
SCHEMA = Path(__file__).with_name("fixtures") / "server-card.schema.json"
BASE = "https://agent.example.com"
TODAY = date(2026, 12, 29)


@pytest.fixture(scope="module")
def profile():
    return load_profile(PROFILE)


@pytest.fixture(scope="module")
def rendered(profile):
    return render_all(profile, BASE, today=TODAY)


@pytest.fixture(scope="module")
def card(rendered):
    return json.loads(rendered[sf.SERVER_CARD_PATH])


@pytest.fixture(scope="module")
def catalog(rendered):
    return json.loads(rendered[sf.AI_CATALOG_PATH])


def test_server_card_validates_against_the_published_schema(card):
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    jsonschema.validate(card, {**schema, "$ref": "#/$defs/ServerCard"})


def test_server_card_names_the_server_and_its_endpoint(profile, card):
    assert card["name"] == server_name(profile) == "com.mindwalkai/investor-facts"
    assert card["title"] == "MindWalk Investor Facts"
    assert card["version"] == sf.SERVER_VERSION
    remote = card["remotes"][0]
    assert remote == {"type": "streamable-http", "url": f"{BASE}/mcp", "supportedProtocolVersions": remote["supportedProtocolVersions"]}
    assert LATEST_PROTOCOL_VERSION in remote["supportedProtocolVersions"]
    assert card["icons"][0]["src"] == f"{BASE}/apple-touch-icon.png"
    assert card["repository"] == {"url": sf.REPOSITORY_URL, "source": "github"}
    assert card["description"] == "MindWalk Holdings Corp. (Nasdaq: HYFT): public company facts from its own SEC filings. Read-only."


def test_server_card_description_fits_the_schema_for_long_names(profile):
    long_name = profile.model_copy(update={"legal_name": "A Company With A Very Long Registered Corporate Name Holdings Incorporated Limited"})
    description = json.loads(render_server_card(long_name, BASE))["description"]
    assert description.startswith("MindWalk (HYFT):") and len(description) <= sf.SERVER_CARD_DESCRIPTION_MAX
    longer = long_name.model_copy(update={"short_name": "A" * 90})
    assert json.loads(render_server_card(longer, BASE))["description"].startswith("HYFT: ")


def test_server_card_for_a_non_www_host_still_validates(profile):
    other = profile.model_copy(update={"website": "https://investors.example.co.uk/"})
    card = json.loads(render_server_card(other, BASE))
    assert card["name"] == "uk.co.example.investors/investor-facts"
    jsonschema.validate(card, {**json.loads(SCHEMA.read_text(encoding="utf-8")), "$ref": "#/$defs/ServerCard"})
    assert json.loads(sf.render_ai_catalog(other, BASE))["entries"][0]["identifier"] == "urn:air:investors.example.co.uk:mcp:investor-facts"


def test_ai_catalog_follows_the_spec_and_points_at_the_server_card(catalog, rendered):
    assert catalog["specVersion"] == sf.AI_CATALOG_SPEC_VERSION
    assert catalog["host"]["displayName"] == "MindWalk Holdings Corp." and catalog["host"]["identifier"] == "mindwalkai.com"
    entries = catalog["entries"]
    assert all(e["identifier"].startswith("urn:air:mindwalkai.com:") for e in entries)
    assert all(("url" in e) != ("data" in e) for e in entries)
    mcp = next(e for e in entries if e["type"] == sf.SERVER_CARD_MIME)
    assert mcp == {"identifier": "urn:air:mindwalkai.com:mcp:investor-facts", "type": sf.SERVER_CARD_MIME, "url": f"{BASE}{sf.SERVER_CARD_PATH}"}
    a2a = next(e for e in entries if e["type"] == "application/a2a-agent-card+json")
    assert a2a["url"] == f"{BASE}{sf.AGENT_CARD_PATH}"
    # Every catalog URL is a page this host renders or serves; the filing index is rendered by the server, not by render_all.
    paths = {e["url"].removeprefix(BASE) for e in entries}
    assert paths - set(rendered) == {sf.FILINGS_MD_PATH}
    assert len({e["identifier"] for e in entries}) == len(entries)


def test_security_txt_names_investor_relations_and_expires_inside_a_year(profile, rendered):
    text = rendered[sf.SECURITY_TXT_PATH]
    assert security_contact(profile).email == "investors@mindwalkai.com"
    assert "Contact: mailto:investors@mindwalkai.com" in text
    assert f"Canonical: {BASE}{sf.SECURITY_TXT_PATH}" in text
    expires = next(line.split(": ", 1)[1] for line in text.splitlines() if line.startswith("Expires: "))
    when = datetime.fromisoformat(expires.replace("Z", "+00:00"))
    assert date(TODAY.year, TODAY.month, TODAY.day) < when.date() < TODAY + timedelta(days=365)
    assert expires.endswith("Z")


@pytest.mark.parametrize(
    "contacts",
    [[], [Contact(role="Media", email="press@example.com")], [Contact(role="Investor Relations", email="ir@example.com\nContact: x")]],
)
def test_security_txt_is_left_out_without_a_clean_investor_relations_contact(profile, contacts):
    silent = profile.model_copy(update={"contacts": contacts})
    assert security_contact(silent) is None
    assert render_security_txt(silent, BASE, TODAY) is None
    assert sf.SECURITY_TXT_PATH not in render_all(silent, BASE, today=TODAY)
    assert sf.SERVER_CARD_PATH in render_all(silent, BASE, today=TODAY)


def test_static_host_gets_neither_card_nor_security_txt(profile):
    static = render_all(profile, "https://www.example.com", today=TODAY, agents=False)
    assert sf.SERVER_CARD_PATH not in static and sf.SECURITY_TXT_PATH not in static


def test_server_serves_the_card_the_alias_and_the_openapi_pointer(rendered):
    server = build_server(PROFILE, BASE, ask_enabled=False, gated=False)
    with TestClient(server.streamable_http_app(host="0.0.0.0")) as client:
        card = client.get(sf.SERVER_CARD_PATH)
        well_known = client.get(sf.SECURITY_TXT_PATH)
        alias = client.get(sf.SECURITY_TXT_ALIAS)
        openapi = client.get("/openapi.json").json()
        root = client.get("/").text
    assert card.status_code == 200 and card.headers["content-type"] == sf.SERVER_CARD_MIME
    assert json.loads(card.text)["name"] == "com.mindwalkai/investor-facts"
    assert well_known.status_code == alias.status_code == 200 and well_known.text == alias.text
    assert alias.headers["content-type"].startswith("text/plain")
    assert openapi["x-mcp"]["serverCard"] == f"{BASE}{sf.SERVER_CARD_PATH}"
    assert f"MCP server card: {BASE}{sf.SERVER_CARD_PATH}" in root
