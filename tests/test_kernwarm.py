"""host/session/kernwarm.py ensure(), the test session's warm-up (tests/conftest.py pytest_configure): with stale or missing built
assets it warms nothing and raises nothing, so the session runs and each plant test refuses on its own with the command to run."""

import pytest

from host.session import kernwarm
from source import assetsfresh


@pytest.fixture
def cold(monkeypatch, tmp_path):
    """Nothing compiled yet; the stamp and the lock live in tmp_path. Returns the list warm() appends to when it runs."""
    monkeypatch.setattr(kernwarm, "_stamp", lambda: tmp_path / "plant.stamp")
    monkeypatch.setattr(kernwarm, "compiled", lambda: False)
    warmed: list[bool] = []
    monkeypatch.setattr(kernwarm, "warm", lambda: warmed.append(True))
    return warmed


def test_fresh_assets_are_warmed(cold, monkeypatch):
    monkeypatch.setattr(assetsfresh, "stale", lambda xml=None: None)
    kernwarm.ensure()
    assert cold == [True]


def test_stale_assets_are_not_warmed_and_nothing_is_raised(cold, monkeypatch):
    monkeypatch.setattr(assetsfresh, "stale", lambda xml=None: "stale assets (check: motion space): run `npm run space`")
    kernwarm.ensure()
    assert cold == []
