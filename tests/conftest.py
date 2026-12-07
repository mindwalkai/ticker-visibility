"""Shared test setup: every test gets its own cache directory, so nothing persists into the developer's home cache."""

import pytest


@pytest.fixture(autouse=True)
def _isolated_cache_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("TV_CACHE_DIR", str(tmp_path / "cache"))
