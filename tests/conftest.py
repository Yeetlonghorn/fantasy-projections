"""For every test."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _price_copies_in_tmp(tmp_path, monkeypatch):
    """RotoWire pages, imported ones included, are kept under RAW: never the real data/raw in a test."""
    from fp.ingest import nba_rotowire, rotowire
    monkeypatch.setattr(nba_rotowire, "RAW", tmp_path / "raw" / "rotowire_nba")
    monkeypatch.setattr(rotowire, "RAW", tmp_path / "raw" / "rotowire")


@pytest.fixture(autouse=True)
def _no_scorecard_process(monkeypatch):
    """A full refresh starts the scorecard in its own process: never in a test."""
    from fp import scorecard_job
    monkeypatch.setattr(scorecard_job, "_run", lambda sport: None)
