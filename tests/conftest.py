"""Shared test setup: every test gets its own cache directory, so nothing persists into the developer's home cache."""

from pathlib import Path

import pytest

from ticker_visibility.model import gated_companion

PROFILE = Path(__file__).resolve().parents[1] / "company" / "hyft.yaml"
GATED = gated_companion(PROFILE)
requires_gated = pytest.mark.skipif(not GATED.exists(), reason="company/hyft.gated.yaml is not in this checkout; the gated sections are off")


@pytest.fixture(autouse=True)
def _isolated_cache_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("TV_CACHE_DIR", str(tmp_path / "cache"))
