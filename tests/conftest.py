"""Test-wide isolation."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _isolated_quickhr_lock_dir(monkeypatch, tmp_path):
    """Tests must never share (or wait on) the lock file of a real QuickHR run on this Mac."""
    from QuickHR.roster_importer import runner

    monkeypatch.setattr(runner, "LOCK_DIR", tmp_path / "quickhr_locks")


@pytest.fixture(autouse=True)
def _no_real_quickhr_secrets(monkeypatch):
    """Never read the operator's real .streamlit/secrets.toml or QUICKHR_* environment in tests."""
    from QuickHR.roster_importer import config

    monkeypatch.setattr(config, "_secrets_mapping", lambda: {})
    for name in config.KEYS:
        monkeypatch.delenv(name, raising=False)
