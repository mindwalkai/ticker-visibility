"""The gated companion file: company/hyft.gated.yaml is merged into the profile when it sits next to company/hyft.yaml,
and the gated sections are simply empty when it does not (the public tree never carries it)."""

import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from tests.conftest import GATED, PROFILE, requires_gated
from ticker_visibility import preflight
from ticker_visibility.model import gated_companion, load_profile, profile_text
from ticker_visibility.render import render_all
from ticker_visibility.server.mcp_server import GATED_TOOLS, build_server, gated_profile

GATED_KEYS = ("capital_structure", "registrations", "data_corrections")


def _copy_profile(tmp_path: Path, with_companion: bool) -> Path:
    target = tmp_path / "hyft.yaml"
    shutil.copy(PROFILE, target)
    if with_companion:
        shutil.copy(GATED, gated_companion(target))
    return target


def test_companion_path_sits_next_to_the_profile():
    assert gated_companion("company/hyft.yaml") == Path("company/hyft.gated.yaml")
    assert gated_companion(Path("x") / "other.yaml") == Path("x") / "other.gated.yaml"


def test_public_profile_file_holds_none_of_the_gated_keys():
    text = PROFILE.read_text(encoding="utf-8")
    assert not any(line.startswith(f"{key}:") for key in GATED_KEYS for line in text.splitlines())


def test_gitignore_excludes_the_companion():
    assert "company/*.gated.yaml" in (PROFILE.parents[1] / ".gitignore").read_text(encoding="utf-8")


def test_profile_without_companion_loads_with_the_gated_sections_empty(tmp_path):
    profile = load_profile(_copy_profile(tmp_path, with_companion=False))
    assert profile.capital_structure is None and profile.registrations == [] and profile.data_corrections == []
    assert profile.legal_name == "MindWalk Holdings Corp."
    assert gated_profile(profile) == profile  # gating an already bare profile changes nothing
    assert profile_text(tmp_path / "hyft.yaml") == (tmp_path / "hyft.yaml").read_text(encoding="utf-8")


@pytest.mark.anyio
async def test_released_server_without_companion_offers_no_gated_tools(tmp_path):
    path = _copy_profile(tmp_path, with_companion=False)
    server = build_server(path, "https://agent.example.com", ask_enabled=False, gated=False)
    tools = {t.name for t in await server.list_tools()}
    assert not (set(GATED_TOOLS) & tools) and {"describe", "filing_index", "search", "fetch"} <= tools
    assert "capital_structure" not in server.instructions
    facts = json.loads(render_all(load_profile(path), "https://agent.example.com")["/facts.json"])
    assert not any(key in facts for key in GATED_KEYS)


def test_render_released_without_companion_says_so(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from ticker_visibility import cli

    monkeypatch.delenv("PRE_Q2_GATE", raising=False)
    path = _copy_profile(tmp_path, with_companion=False)
    out = tmp_path / "out"
    result = CliRunner().invoke(cli.app, ["render", "--profile", str(path), "--base-url", "https://www.example.com", "--out", str(out), "--released"])
    assert result.exit_code == 0, result.output
    assert "hyft.gated.yaml" in result.output
    assert "capital_structure" not in json.loads((out / "facts.json").read_text(encoding="utf-8"))


def test_preflight_without_companion_still_runs(tmp_path, monkeypatch):
    path = _copy_profile(tmp_path, with_companion=False)
    profile = load_profile(path)
    quarter_end = preflight.latest_quarter_end(date(2026, 12, 8), "04-30")
    assert [f for f in preflight.stale_items(profile, quarter_end) if f.item.startswith(("shares", "dilutive", "fully", "data_corrections"))] == []
    report = preflight.build_report(profile, profile_text(path), quarter_end, filing=None, period=None, statements_url=None)
    assert "Profile fields to update" in report


def test_a_key_in_both_files_is_rejected(tmp_path):
    path = _copy_profile(tmp_path, with_companion=False)
    gated_companion(path).write_text("legal_name: Someone Else\n", encoding="utf-8")
    with pytest.raises(ValueError, match="repeats keys"):
        load_profile(path)


def test_an_empty_companion_is_the_same_as_none(tmp_path):
    path = _copy_profile(tmp_path, with_companion=False)
    gated_companion(path).write_text("# nothing yet\n", encoding="utf-8")
    assert load_profile(path).capital_structure is None


@requires_gated
def test_profile_with_companion_carries_the_gated_sections(tmp_path):
    profile = load_profile(_copy_profile(tmp_path, with_companion=True))
    assert profile.capital_structure is not None and profile.registrations and profile.data_corrections
    assert profile == load_profile(PROFILE)
    assert "capital_structure:" in profile_text(PROFILE) and "legal_name:" in profile_text(PROFILE)


@requires_gated
@pytest.mark.anyio
async def test_released_server_with_companion_offers_the_gated_tools(tmp_path):
    server = build_server(_copy_profile(tmp_path, with_companion=True), "https://agent.example.com", ask_enabled=False, gated=False)
    tools = {t.name for t in await server.list_tools()}
    assert set(GATED_TOOLS) <= tools
