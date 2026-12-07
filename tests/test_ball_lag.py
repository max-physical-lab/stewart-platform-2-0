"""The ball lag is a build product the real path reads: twin_of and from_real fit nothing and step no simulated machine (the fit's own
entry points raise here), a missing product refuses Balance with its reason only, and the judge (assetsfresh.lag_check) calls the
product stale when its input files or its terms change."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from host.machine import balllag
from source import provenance
from tests.livestub import session_stub


def _no_fit(*_a, **_k):
    raise AssertionError("the real path fitted a lag or assembled a simulated machine")


def _product(tmp_path, monkeypatch, tau=0.05):
    """A ball lag product with its provenance, in tmp_path, made from two input files; balllag.OUT points at it."""
    stewart = tmp_path / "stewart.xml"
    stewart.write_text("<mujoco/>")
    out = tmp_path / "ball_lag.json"
    out.write_text('{"golf": %r}\n' % tau)
    prov = tmp_path / "provenance.json"
    provenance.record("ball_lag.json", "host.session.balllag", "npm run lag", ["host/session/balllag.py"], [stewart], balllag.lag_terms(), path=prov)
    monkeypatch.setattr(balllag, "OUT", out)
    return out, stewart, prov


def _served_stubs(monkeypatch):
    """A plant and a safety that stand in for the MuJoCo ones (twin_of's lazy imports), and the real-session context's stubs (test_modectx)."""
    import plant.plant as plant_mod
    from host.served import realtwin
    from host.safety import guard
    from plant import ballbody
    from hw import camera as camera_mod
    from host.rules import dynamics
    from host.session import modectx, simtrial, siminproc

    monkeypatch.setattr(plant_mod, "Plant", lambda ball: SimpleNamespace(signature="sig", home=np.zeros(6), rig={"id": "platform"}, tilt_cap=3.0))
    monkeypatch.setattr(guard, "Safety", lambda sig, background=False: "safety")
    monkeypatch.setattr(ballbody, "pivot", lambda p: np.zeros(3))
    monkeypatch.setattr(camera_mod, "Camera", lambda rig: "cam")
    monkeypatch.setattr(dynamics, "model_for", lambda rig: "planner")
    monkeypatch.setattr(modectx, "applied_fit", lambda: None)
    monkeypatch.setattr(simtrial, "fit_lag", _no_fit)
    monkeypatch.setattr(siminproc, "assemble", _no_fit)
    return realtwin, modectx


def test_the_real_path_reads_the_lag_and_fits_nothing(tmp_path, monkeypatch):
    _product(tmp_path, monkeypatch, tau=0.07)
    realtwin, modectx = _served_stubs(monkeypatch)
    plant, safety = realtwin.twin_of("golf")
    assert (plant.tilt_cap, safety) == (3.0, "safety")
    live = SimpleNamespace(
        session=session_stub(ready=lambda: (plant, None), ball="golf", runner=SimpleNamespace(next=1.0), host=SimpleNamespace(ik=None)),
        spec=SimpleNamespace(kind="real"),
    )
    assert modectx.from_real(live, 0.5).lag == pytest.approx(0.07)


def test_a_missing_product_refuses_balance_and_moves_still_run(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(balllag, "OUT", tmp_path / "ball_lag.json")  # no product
    realtwin, modectx = _served_stubs(monkeypatch)
    plant, _ = realtwin.twin_of("golf")  # moves: no refusal, the reason is logged
    assert plant is not None and "ball lag not fitted" in caplog.text
    live = SimpleNamespace(
        session=session_stub(ready=lambda: (plant, None), ball="golf", runner=SimpleNamespace(next=1.0), host=SimpleNamespace(ik=None)),
        spec=SimpleNamespace(kind="real"),
    )
    with pytest.raises(ValueError, match="npm run lag"):
        modectx.from_real(live, 0.5)


def test_the_judge_calls_the_product_stale_when_an_input_or_a_term_changes(tmp_path, monkeypatch):
    from source import assetsfresh

    out, stewart, prov = _product(tmp_path, monkeypatch)
    assert assetsfresh.lag_check(out) == {"golf": 0.05}
    stewart.write_text("<mujoco model='rebuilt'/>")  # npm run build: another stewart XML
    with pytest.raises(RuntimeError, match="ball_lag.json is stale"):
        assetsfresh.lag_check(out)
    stewart.write_text("<mujoco/>")
    assert assetsfresh.lag_check(out) == {"golf": 0.05}
    monkeypatch.setitem(balllag.PROTOCOL, "seed", 1)  # another fit protocol: the terms differ
    with pytest.raises(RuntimeError, match="ball_lag.json is stale"):
        assetsfresh.lag_check(out)


def test_the_judge_refuses_a_product_without_a_record(tmp_path, monkeypatch):
    from source import assetsfresh

    out, _, prov = _product(tmp_path, monkeypatch)
    prov.write_text("{}")
    with pytest.raises(RuntimeError, match="no provenance record"):
        assetsfresh.lag_check(out)


def test_the_product_is_the_fitted_lag_of_each_ball():
    from host.session.simtrial import fit_lag
    from tests.built import ball_lag_path

    ball_lag_path()  # a missing product fails, never skips (tests/built.py)
    golf = fit_lag("golf", **balllag.PROTOCOL)["tau"]
    assert balllag.ball_lag("golf") == pytest.approx(golf, abs=1e-9)
