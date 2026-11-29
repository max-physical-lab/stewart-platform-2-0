"""host/modectx.py: the ball modes' context. Read off the sim session it holds the session's own objects (the modes it builds
are the ones built before: vision.simhash --mode digests unchanged), its glide is the one way home, the tilt cap has one
answer when the cone cannot be read, and a built mode's way home can start at another tick (the real machine's lock)."""

from types import SimpleNamespace

import numpy as np
import pytest

from host import automodes, modectx
from host.live import Live
from host.plan import plan_path
from host.rate import RATE


@pytest.fixture(scope="module")
def live(rig_json):
    s = Live(rig_json, [].append, powered=True, seed=0)
    yield s
    s.stop()


def test_from_live_fields_are_the_same_objects(live):
    ctx = modectx.from_live(live)
    assert ctx.kind == "sim" and ctx.camera is live.sensor.cam and ctx.spec is live.spec and ctx.kf is live.kf is modectx.KF
    assert ctx.lag == live.lag and ctx.home is live.plant.home and ctx.ball is live.plant.ball and ctx.ball_name == live.ball
    assert ctx.planner is live.motion.planner and ctx.return_aim is live.return_aim and ctx.rally_aim is live.rally_aim
    assert ctx.rally_cam is live.rally_cam and ctx.offtick == automodes.PLANNER and ctx.next_tick() == live.runner.next


def test_glide_equals_plan_path(live):
    ctx, home = modectx.from_live(live), np.asarray(live.plant.home, float)
    glide = ctx.glide()
    rng = np.random.default_rng(5)
    for _ in range(100):
        sp = home + rng.uniform(-1, 1, 6) * np.array([20, 20, 15, 0.1, 0.1, 0.1])
        a, b = glide(sp), plan_path(live.motion.planner, RATE, [sp, home], 0.5)
        assert a.T == b.T
        for t in np.linspace(0.0, b.T, 7):
            np.testing.assert_array_equal(a(t), b(t))
        np.testing.assert_array_equal(a.end, b.end)


def test_tilt_cap_swallows_runtimeerror_with_reason():
    spec = SimpleNamespace(tilt_max=0.2)

    class NoCone:
        @property
        def tilt_cap(self):
            raise RuntimeError("no certified cone for this plant")

    assert modectx.tilt_cap(NoCone(), spec) == (0.0, "no certified cone for this plant")
    assert modectx.tilt_cap(SimpleNamespace(tilt_cap=None), spec) == (0.2, None)
    assert modectx.tilt_cap(SimpleNamespace(tilt_cap=0.15), spec) == (0.15, None)
    assert modectx.tilt_cap(SimpleNamespace(tilt_cap=0.3), spec) == (0.2, None)


@pytest.mark.parametrize("mode", ["balance", "catch", "return"])
def test_rebase_sets_t0_on_balance_catch_return(live, mode):
    ctx, home = modectx.from_live(live), [live.host.setpoint, live.plant.home]
    plan = plan_path(live.motion.planner, RATE, home, 0.5)
    built = automodes.build(ctx, mode, plan)
    assert built.approach == (plan, live.runner.next)
    automodes.rebase(built, 12.5)
    assert built.approach is not None and built.approach[0] is plan and built.approach[1] == 12.5
    automodes.rebase(SimpleNamespace(approach=None), 1.0)  # no way home: nothing to move


def test_from_real_reads_the_session_and_scales_the_certified_cap(monkeypatch):
    """The real half, pure: a fake session with a plant whose cap is known; the calibration is nominal (no file)."""
    from types import SimpleNamespace

    import numpy as np

    from balance import camera as camera_mod
    from balance import control, scenarios
    from host import modectx, motion, realrecord  # noqa: F401  (realrecord: the record names are its)

    plant = SimpleNamespace(home=np.zeros(6), rig={"id": "platform"}, tilt_cap=3.0)
    sess = SimpleNamespace(ready=lambda: (plant, None), ball="golf", runner=SimpleNamespace(next=7.5))
    live = SimpleNamespace(session=sess, spec=SimpleNamespace(kind="real"))
    monkeypatch.setattr(control, "pivot", lambda p: np.zeros(3))
    monkeypatch.setattr(camera_mod, "Camera", lambda rig: "cam")
    monkeypatch.setattr(scenarios, "lag", lambda name: 0.05)
    monkeypatch.setattr(motion, "Motion", lambda rig, rate: SimpleNamespace(planner="planner"))
    monkeypatch.setattr(modectx, "_applied", lambda: None)
    ctx = modectx.from_real(live, 0.25)
    assert ctx.kind == "real" and ctx.offtick == "wall" and ctx.set_wall is None and ctx.warm is None
    assert ctx.camera == "cam" and ctx.lag == 0.05 and ctx.planner == "planner"
    assert ctx.spec.tilt_max == pytest.approx(0.25 * 3.0)  # the rung's share of the certified cap
    assert ctx.next_tick() == 7.5 and live.__dict__["rally_cam"] == {}  # (the rally's learners kept on the live session)


