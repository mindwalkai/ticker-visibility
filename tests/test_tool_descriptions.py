"""Tool definitions as connector directories score them: every tool says what it returns and when to use it, every parameter is described."""

import pytest

from tests.test_identifiers import BASE, PROFILE
from ticker_visibility.server.mcp_server import build_server

MIN_DESCRIPTION_CHARS = 200
OVERLAPPING_PAIRS = (("recent_filings", "filing_index"), ("fetch", "filing_text"), ("filing_text", "fetch"), ("filing_index", "filing_text"))


@pytest.fixture(scope="module")
async def tools():
    server = build_server(PROFILE, BASE, ask_enabled=False)
    return {t.name: t for t in await server.list_tools()}


async def test_every_tool_description_says_what_comes_back(tools):
    for name, tool in tools.items():
        assert len(tool.description) >= MIN_DESCRIPTION_CHARS, name
        assert "\u2014" not in tool.description and "--" not in tool.description, name


async def test_every_parameter_is_described(tools):
    for name, tool in tools.items():
        for param, schema in (tool.input_schema or {}).get("properties", {}).items():
            assert schema.get("description"), f"{name}.{param}"


async def test_overlapping_tools_point_at_each_other(tools):
    for tool, other in OVERLAPPING_PAIRS:
        assert other in tools[tool].description, (tool, other)


async def test_parameterless_tools_say_so(tools):
    for name, tool in tools.items():
        if not (tool.input_schema or {}).get("properties"):
            assert "no parameters" in tool.description.lower(), name
