"""host/session/kernwarm.py ensure(), the test session's warm-up (tests/conftest.py pytest_configure): with stale or missing built
assets it warms nothing and raises nothing, so the session runs and each plant test refuses on its own with the command to run."""

import pytest

from core import paths
from host.session import kernwarm
from plant import fresh


@pytest.fixture
def cold(monkeypatch, tmp_path):
    """Nothing compiled yet; the stamp, the lock and a built stewart.xml live in tmp_path. Returns the list warm() appends to when it runs."""
    monkeypatch.setattr(kernwarm, "_stamp", lambda: tmp_path / "plant.stamp")
    monkeypatch.setattr(kernwarm, "compiled", lambda: False)
    monkeypatch.setattr(paths, "ASSETS", tmp_path)
    (tmp_path / "stewart.xml").write_text("<mujoco/>")
    warmed: list[bool] = []
    monkeypatch.setattr(kernwarm, "warm", lambda: warmed.append(True))
    return warmed


def test_fresh_assets_are_warmed(cold, monkeypatch):
    monkeypatch.setattr(fresh, "admit", lambda xml: ("sig", None, None))
    kernwarm.ensure()
    assert cold == [True]


def test_stale_assets_are_not_warmed_and_nothing_is_raised(cold, monkeypatch):
    def refuse(xml):
        raise RuntimeError("stewart.xml is not constrained by motion_space.json: run `npm run space`")
    monkeypatch.setattr(fresh, "admit", refuse)
    kernwarm.ensure()
    assert cold == []


def test_missing_assets_are_not_warmed_and_nothing_is_raised(cold, monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "ASSETS", tmp_path / "absent")
    kernwarm.ensure()
    assert cold == []
