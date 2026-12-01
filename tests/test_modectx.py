"""host/session/modectx.py: Balance's context (Balance is the only control model left), read off the served session: the tilt cap has one
answer when the cone cannot be read, and the certified cap is scaled."""

from types import SimpleNamespace
from typing import Any

import pytest

from host.session import modectx


def _plant(**attrs: object) -> Any:  # a test double: duck-typed (the tilt cap's plant)
    return SimpleNamespace(**attrs)


def test_tilt_cap_swallows_runtimeerror_with_reason():
    spec: Any = SimpleNamespace(tilt_max=0.2)

    class NoCone:
        @property
        def tilt_cap(self):
            raise RuntimeError("no certified cone for this plant")

    assert modectx.tilt_cap(NoCone(), spec) == (0.0, "no certified cone for this plant")
    assert modectx.tilt_cap(_plant(tilt_cap=None), spec) == (0.2, None)
    assert modectx.tilt_cap(_plant(tilt_cap=0.15), spec) == (0.15, None)
    assert modectx.tilt_cap(_plant(tilt_cap=0.3), spec) == (0.2, None)


def test_from_real_reads_the_session_and_scales_the_certified_cap(monkeypatch):
    """The real half, pure: a fake session with a plant whose cap is known; the calibration is nominal (no file)."""
    from types import SimpleNamespace

    import numpy as np

    from hw import camera as camera_mod
    from plant import ballbody as ball_mod
    from host.rules import dynamics
    from host.session import modectx, simtrial
    from host.served import realrecord  # noqa: F401  (realrecord: the record names are its)

    plant = SimpleNamespace(home=np.zeros(6), rig={"id": "platform"}, tilt_cap=3.0)
    sess = SimpleNamespace(ready=lambda: (plant, None), ball="golf", runner=SimpleNamespace(next=7.5))
    live = SimpleNamespace(session=sess, spec=SimpleNamespace(kind="real"))
    monkeypatch.setattr(ball_mod, "pivot", lambda p: np.zeros(3))
    monkeypatch.setattr(camera_mod, "Camera", lambda rig: "cam")
    monkeypatch.setattr(simtrial, "lag", lambda name: 0.05)
    monkeypatch.setattr(dynamics, "model_for", lambda rig: "planner")
    monkeypatch.setattr(modectx, "_applied", lambda: None)
    ctx = modectx.from_real(live, 0.25)
    assert ctx.kind == "real" and ctx.warm is None
    assert ctx.camera == "cam" and ctx.lag == 0.05 and ctx.planner == "planner"
    assert ctx.spec.tilt_max == pytest.approx(0.25 * 3.0)  # the rung's share of the certified cap
    assert ctx.next_tick() == 7.5


