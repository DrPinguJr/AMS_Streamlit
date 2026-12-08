"""Test-wide isolation."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _isolated_quickhr_lock_dir(monkeypatch, tmp_path):
    """Tests must never share (or wait on) the lock file of a real QuickHR run on this Mac."""
    from QuickHR.roster_importer import runner

    monkeypatch.setattr(runner, "LOCK_DIR", tmp_path / "quickhr_locks")
