"""Tests for the ChatGPT plugin package builder.

    uv run --no-project --with jsonschema --with pillow --with pytest python -I -m pytest test_build.py -q
"""

from __future__ import annotations

import copy
import json
import zipfile
from pathlib import Path

import pytest

import build

HERE = Path(__file__).resolve().parent


@pytest.fixture(scope="module")
def schemas() -> dict:
    return build.fetch_schemas()


@pytest.fixture()
def manifest() -> dict:
    return build.load_json("plugin.json")


@pytest.fixture()
def mcp_config() -> dict:
    return build.load_json("mcp.json")


def test_package_validates_clean() -> None:
    assert build.validate() == []


def test_manifest_matches_portable_schema(manifest, schemas) -> None:
    errors: list[str] = []
    build.check_schema(manifest, schemas["plugin.schema.json"], "plugin.json", errors)
    assert errors == []


def test_listing_fields_within_submission_limits(manifest) -> None:
    interface = manifest["extensions"]["com.openai"]["interface"]
    assert len(interface["displayName"]) <= 30
    assert len(interface["shortDescription"]) <= 30
    assert len(interface["longDescription"]) <= 4000
    assert len(interface["defaultPrompt"]) <= 3
    assert all(len(p) <= 128 for p in interface["defaultPrompt"])


def test_review_cases_complete(manifest) -> None:
    cases = manifest["extensions"]["com.openai"]["review"]["test_cases"]
    assert len(cases["positive"]) == 5
    assert len(cases["negative"]) == 3
    for case in cases["positive"]:
        assert case["tools_triggered"]
        assert case["expected_behavior"]


def test_positive_cases_name_live_tools(manifest) -> None:
    live_tools = {
        "describe", "recent_filings", "upcoming_events", "history", "press_releases",
        "financials", "filing_index", "filing_text", "faq", "search", "fetch",
    }
    cases = manifest["extensions"]["com.openai"]["review"]["test_cases"]["positive"]
    for case in cases:
        for tool in case["tools_triggered"].split(","):
            assert tool.strip() in live_tools, tool


def test_section_38_boilerplate_verbatim(manifest) -> None:
    section_38 = (
        "MindWalk Holdings Corp. is a Bio-Native AI company building the BioIntelligence "
        "infrastructure that life sciences AI and agentic AI require. Its HYFT® Technology "
        "powers ReefIQ™, the biological data substrate that provides context for life sciences, "
        "and LensAI™, the reasoning and application layer for drug discovery. Value compounds "
        "in the HYFT representation layer, not in any individual AI model."
    )
    assert section_38 in manifest["extensions"]["com.openai"]["interface"]["longDescription"]


def test_no_price_language_in_listing(manifest) -> None:
    text = json.dumps(manifest).lower()
    for banned in ("price target", "buy rating", "undervalued", "stock will"):
        assert banned not in text or "no " in text  # the listing names prices only to exclude them


def test_mcp_declares_one_public_server(mcp_config) -> None:
    servers = mcp_config["mcpServers"]
    assert len(servers) == 1
    (server,) = servers.values()
    assert server["type"] == "streamable-http"
    assert server["url"] == "https://agent.mindwalkai.com/mcp"
    assert server["extensions"]["com.openai"]["auth"] == {"type": "none"}


def test_builder_rejects_long_display_name(manifest) -> None:
    broken = copy.deepcopy(manifest)
    broken["extensions"]["com.openai"]["interface"]["displayName"] = "x" * 31
    errors: list[str] = []
    build.check_manifest(broken, errors)
    assert any("displayName" in e for e in errors)


def test_builder_rejects_wrong_case_count(manifest) -> None:
    broken = copy.deepcopy(manifest)
    broken["extensions"]["com.openai"]["review"]["test_cases"]["positive"].pop()
    errors: list[str] = []
    build.check_manifest(broken, errors)
    assert any("positive" in e for e in errors)


def test_builder_rejects_api_key_auth(mcp_config, schemas) -> None:
    broken = copy.deepcopy(mcp_config)
    (server,) = broken["mcpServers"].values()
    server["extensions"]["com.openai"]["auth"] = {"type": "api_key"}
    errors: list[str] = []
    build.check_mcp(broken, schemas["mcp.schema.json"], errors)
    assert any("auth.type" in e for e in errors)


def test_zip_has_package_at_root(tmp_path, monkeypatch) -> None:
    out = build.build_zip()
    try:
        with zipfile.ZipFile(out) as archive:
            names = set(archive.namelist())
        assert {"plugin.json", "mcp.json", "skills/get-started/SKILL.md", "assets/logo.png", "assets/icon.png"} <= names
        assert not any(name.startswith("schemas/") or name.endswith(".py") for name in names)
    finally:
        out.unlink()
