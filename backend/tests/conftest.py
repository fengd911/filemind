"""Shared test fixtures — strictly isolated in tmp_path via FILEMIND_HOME."""

from __future__ import annotations

import pytest


@pytest.fixture()
def isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "filemind_home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("FILEMIND_HOME", str(home))
    return home
