"""tests/kernwarm.py ensure(), the test session's warm-up (tests/conftest.py pytest_configure): with stale or missing built
assets it warms nothing and raises nothing, so the session runs and each plant test refuses on its own with the command to run.
ensure_hub(): the kernels of a hub's start, by one hub started once for them on this computer."""

import subprocess

import pytest

from core import paths
from tests import kernwarm
from plant import fresh


@pytest.fixture
def cold(monkeypatch, tmp_path):
    """Nothing compiled yet; the stamp, the lock and a built stewart XML live in tmp_path. Returns the list warm() appends to when it runs."""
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


@pytest.mark.parametrize("rc", [0, 1])
def test_one_hub_is_started_for_the_kernels_of_these_sources(cold, monkeypatch, tmp_path, rc):
    """Also where a hub cannot start: a start that fails is not tried again by every test file."""
    monkeypatch.setattr(fresh, "admit", lambda xml: ("sig", None, None))
    monkeypatch.setattr(kernwarm, "hub_stamp", lambda: tmp_path / "hub.stamp")
    starts = []
    monkeypatch.setattr(
        kernwarm.subprocess,
        "run",
        lambda argv, **k: starts.append(argv) or subprocess.CompletedProcess(argv, rc, "", "why"),
    )
    kernwarm.ensure_hub()
    kernwarm.ensure_hub()
    assert len(starts) == 1


def test_the_hubs_kernels_are_those_its_start_compiles_and_no_other_file_of_it():
    """The modules whose kernels a hub compiled on a computer that had none (12-24); the hub's own code compiles nothing, so an edit to it
    starts no hub here."""
    compiled = {
        "control/ctlkernel.py",
        "control/kfkernel.py",
        "host/rules/setpoint_kernel.py",
        "hw/camkernel.py",
        "kin/crankkernel.py",
        "space/ik.py",
        "space/ikwalk.py",
        "space/nbbroad.py",
        "space/nbfall.py",
        "space/nbgeom.py",
        "space/nbmesh.py",
        "space/nbtree.py",
        "space/reach.py",
    }
    kernels = set(kernwarm.hub_kernels())
    assert compiled <= kernels
    assert not {kernwarm.HUB, "host/server.py", "host/served/reallive.py"} & kernels
