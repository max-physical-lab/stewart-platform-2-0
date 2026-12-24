"""host/session/modectx.py: Balance's context (Balance is the only control model left), read off the served session: the tilt cap has one
answer when the cone cannot be read, and the certified cap is scaled."""

from collections import deque
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from control.estimator import ball_accel
from host.safety.accel import A_PLAN
from host.session import modectx
from host.session.modes import LOST, Balance
from space.scene import home_pose
from tests.livestub import host_stub, live_stub, runner_stub, session_stub
from tests.manualclock import ManualClock


def _plant(**attrs: object) -> Any:  # a test double: duck-typed (the tilt cap's plant)
    return SimpleNamespace(**attrs)


def _fake_applied(monkeypatch, fn) -> None:
    """The measured calibration the real context reads (host/session/modectx.py applied_fit), set for one test."""
    monkeypatch.setattr(modectx, "applied_fit", fn)


def test_tilt_cap_is_the_certified_cone_alone_and_swallows_runtimeerror_with_reason():
    class NoCone:
        @property
        def tilt_cap(self):
            raise RuntimeError("no certified cone for this plant")

    assert modectx.tilt_cap(NoCone()) == (0.0, "no certified cone for this plant")
    assert modectx.tilt_cap(_plant(tilt_cap=None)) == (0.0, "no certified cone for this ball")
    assert modectx.tilt_cap(_plant(tilt_cap=0.15)) == (0.15, None)
    assert modectx.tilt_cap(_plant(tilt_cap=23.22)) == (
        23.22,
        None,
    )  # no cap of the law's own below the cone (12° was, until 12-14)


def test_from_real_reads_the_session_and_scales_the_certified_cap(monkeypatch):
    """The real half, pure: a fake session with a plant whose cap is known; the calibration is nominal (no file)."""
    from types import SimpleNamespace

    import numpy as np

    from hw import camera as camera_mod
    from plant import ballbody as ball_mod
    from host.rules import dynamics
    from host.machine import balllag
    from host.session import modectx
    from host.served import realrecord  # noqa: F401  (realrecord: the record names are its)

    plant = SimpleNamespace(home=np.zeros(6), rig={"id": "platform"}, tilt_cap=3.0)
    sess = session_stub(
        ready=lambda: (plant, None),
        ball="golf",
        host=SimpleNamespace(ik="ik"),
        runner=runner_stub(clock=ManualClock(7.5)),
    )
    live = live_stub(session=sess, spec=SimpleNamespace(kind="real"))
    monkeypatch.setattr(ball_mod, "pivot", lambda p: np.array([0.0, 0.0, 94.925]))
    monkeypatch.setattr(camera_mod, "Camera", lambda rig: "cam")
    monkeypatch.setattr(balllag, "ball_lag", lambda name: 0.05)
    monkeypatch.setattr(dynamics, "model_for", lambda rig: "planner")
    _fake_applied(monkeypatch, lambda: None)
    monkeypatch.setattr(modectx, "level_pose", lambda: np.zeros(6))
    ctx = modectx.from_real(live, 0.25)
    assert ctx.kind == "real"
    assert ctx.camera == "cam" and ctx.lag == 0.05 and ctx.planner == "planner"
    assert ctx.cone == pytest.approx(0.25 * 3.0)  # the rung's share of the certified cap
    assert (ctx.certified.cap_deg, list(ctx.certified.home)) == (3.0, [0.0] * 6)
    assert list(ctx.certified.pivot) == [0.0, 0.0, 94.925]
    assert ctx.next_tick() == 7.5 and ctx.ik == "ik"  # (the crank the law is held to)
    monkeypatch.setattr(modectx, "level_pose", lambda: np.array([0.0, 0, 0, 0.6, -0.8, 0]))
    levelled = modectx.from_real(live, 1.0)
    assert levelled.cone == pytest.approx(3.0 - 1.0)  # what the level leaves of the cap
    lean = levelled.certified.place([0.0, 0, 0, 0.6, -0.8, 0])
    assert np.abs(lean[:3]).max() > 1.0 and np.allclose(levelled.base, lean)  # home at that lean, on the cone
    assert modectx.from_real(live, 0.25).cone == pytest.approx(0.25 * 3.0)  # (the rung's share, where that is less)
    tuned = modectx.from_real(live, 0.25, {"e": 1.5, "plan_v": 400.0})  # (a trial's `ctl`, the tilt cap the rung's)
    assert (tuned.spec.e, tuned.spec.plan_v, tuned.cone) == (1.5, 400.0, pytest.approx(0.25 * 3.0))
    assert modectx.from_real(live, 0.25, {"uneven": 200.0}).kf == replace(modectx.KF, uneven=200.0)


def test_from_real_takes_the_measured_camera_noise_into_the_balance_filter(monkeypatch):
    """The camera step's measured noise reaches the real Balance filter (applied.kf_noise); with no measurement the nominal KF stands."""
    from types import SimpleNamespace

    import numpy as np

    from control.estimator import KFSpec
    from hw import camera as camera_mod
    from plant import ballbody as ball_mod
    from host.rules import dynamics
    from host.machine import balllag
    from host.session import modectx

    plant = SimpleNamespace(home=np.zeros(6), rig={"id": "platform"}, tilt_cap=3.0)
    live = live_stub(session=session_stub(ready=lambda: (plant, None), ball="golf", host=SimpleNamespace(ik="ik")))

    class Cal:  # a calibration with the camera step's noise measured
        def camera(self, cam):
            return cam

        def lag(self, default):
            return default

        def kf_noise(self, cam):
            return KFSpec(meas_mm=0.7)

    monkeypatch.setattr(ball_mod, "pivot", lambda p: np.zeros(3))
    monkeypatch.setattr(camera_mod, "Camera", lambda rig: "cam")
    monkeypatch.setattr(balllag, "ball_lag", lambda name: 0.05)
    monkeypatch.setattr(dynamics, "model_for", lambda rig: "planner")
    _fake_applied(monkeypatch, lambda: Cal())
    measured = modectx.from_real(live, 1.0).kf
    assert measured.meas_mm == 0.7 and measured == KFSpec(
        meas_mm=0.7
    )  # the measured noise, the filter's other terms as they are
    _fake_applied(monkeypatch, lambda: SimpleNamespace(camera=lambda c: c, lag=lambda d: d, kf_noise=lambda c: None))
    assert modectx.from_real(live, 1.0).kf == modectx.KF  # not measured: the nominal filter


def test_a_balance_keeps_its_filters_settings_and_the_level_after_the_ball_was_lost():
    """The ball is forgotten, not the trial's settings nor what it had shown of the plate."""
    kf = replace(modectx.KF, uneven=200.0)
    mode = Balance(lambda t, est: np.zeros(6), 0.55, 33.5, camera=None, kf=kf, log=False)  # pyright: ignore[reportArgumentType] — no frame here
    host = host_stub()
    mode.pose(0.0, host)
    for i in range(1, 101):  # (it rolls away faster and faster on a plate that is told to be level)
        mode.est.correct(i * 0.01 - 0.01, np.array([200.0 * (i * 0.01) ** 2, 0.0]))
        mode.pose(i * 0.01, host)
    level = mode.lean.copy()
    assert level[0] > 50.0
    mode.pose(1.0 + LOST + 0.1, host)
    assert mode.est.x is None and mode.est.spec == kf
    assert np.array_equal(mode.est.state()["level"], level) and np.array_equal(mode.lean, level)


@pytest.mark.parametrize("on_its_way", [True, False], ids=["on its way to base", "plate with no lag"])
def test_the_filters_input_is_the_newest_tick_not_the_telemetrys_setpoint(on_its_way):
    old, new = np.array([0.0, 0, 30, 0, 0, 0]), np.array([0.0, 0, 30, 2, -1, 0])

    class Way:
        T = 1.0

        def __call__(self, t: float) -> np.ndarray:
            return old

    way = (Way(), 0.0) if on_its_way else None
    mode = Balance(lambda t, est: np.zeros(6), 0.55, 33.5, camera=None, approach=way, log=False)  # pyright: ignore[reportArgumentType] — no frame here
    mode.pose(0.01, SimpleNamespace(setpoint=old, ticks=deque([(0.0, old), (0.01, new)]), asked=deque(), rate=100.0))
    assert np.array_equal(mode.expected, new)


def test_a_frame_ahead_of_the_filter_takes_it_on_by_the_setpoint_of_the_frames_time():
    """The loop was held up: a frame is newer than the filter's last step, and the ticks after the frame are known already."""
    then, since = np.array([0.0, 0, 30, 0, 0, 0]), np.array([0.0, 0, 30, 2, -1, 0])
    mode = Balance(lambda t, est: np.zeros(6), 0.55, 33.5, camera=None, log=False)  # pyright: ignore[reportArgumentType] — no frame here
    seen: list = []
    mode.est.predict = lambda t, u: seen.append((t, np.asarray(u, float)))  # pyright: ignore[reportAttributeAccessIssue] — a spy on predict
    host = host_stub(setpoint=since, ticks=deque([(0.995, then), (1.005, since)]), rate=100.0)
    mode.frame(SimpleNamespace(t=1.0, px=None), host)
    ((t, accel),) = seen
    assert t == 1.0 and np.array_equal(accel, ball_accel(then, 0.55))


def test_balance_takes_the_level_off_the_filters_input():
    """A plate at the level home pushes the ball nowhere (#784): the base's lean is in `base` and off the input model."""
    level = np.array([0.0, 0.0, 0.0, 0.4, -1.6, 0.0])
    base = (
        home_pose() + level
    )  # the built home (the one pose SOT owner, space/scene.py); a literal copy of its z drifts
    mode = Balance(lambda t, est: np.zeros(6), 0.55, 33.5, camera=None, base=base, level=level, log=False)  # pyright: ignore[reportArgumentType] — no frame here
    seen: list = []
    mode.est.predict = lambda t, u: seen.append(np.asarray(u, float))  # pyright: ignore[reportAttributeAccessIssue] — a spy on predict
    host = SimpleNamespace(setpoint=base.copy(), ticks=deque())
    for t in (0.0, 0.005):
        assert np.allclose(mode.pose(t, host), base)
    assert np.allclose(seen, 0.0)


def test_a_frame_ahead_of_the_filter_takes_the_level_off_its_input_too():
    """`frame` predicts up to a frame's stamp with the host's setpoint (modes.py): at a level home that is no ball acceleration, as in `pose` (#784)."""
    level = np.array([0.0, 0.0, 0.0, 0.4, -1.6, 0.0])
    base = home_pose() + level
    mode = Balance(lambda t, est: np.zeros(6), 0.55, 33.5, camera=None, base=base, level=level, log=False)  # pyright: ignore[reportArgumentType] — no frame here
    seen: list = []
    mode.est.predict = lambda t, u: seen.append(np.asarray(u, float))  # pyright: ignore[reportAttributeAccessIssue] — a spy on predict
    mode.frame(SimpleNamespace(t=mode.est.t + 0.01, px=None), SimpleNamespace(setpoint=base.copy(), ticks=deque()))
    assert len(seen) == 1 and np.allclose(seen, 0.0)


def test_level_pose_is_the_stored_base_level_while_fresh_and_base_adds_it(monkeypatch, tmp_path):
    """#784: the calibration's measured base level (`imu.level_rad`, rad) is the context's `level` (mm, deg: roll, pitch at 3:5), and `base` is
    home made level; a stale section or no file gives none (the one owner the mode and the planned way home read, host/served/realmodes.py)."""
    from pathlib import Path

    from host.cal import calhist

    def entry(rev: int, actor: str, keys: tuple[str, ...], source: str = "") -> Any:
        return calhist.Entry(rev, "", actor, "", keys, "", Path("."), None, source)

    path = tmp_path / "calibration.json"
    path.write_text("{}")
    doc: dict = {"imu": {"level_rad": [0.0208, -0.0187]}}
    history = [entry(1, "ident:imu", ("imu",), "imu")]

    class Store:  # a calibration file stand-in: the section and its history
        def __init__(self, p):
            assert p == path

        def read(self):
            return doc

        def history(self):
            return history

    monkeypatch.setattr(modectx, "CalStore", Store)
    monkeypatch.setattr(modectx.paths, "calibration_path", lambda: path)
    want = np.array([0, 0, 0, np.degrees(0.0208), np.degrees(-0.0187), 0])
    assert modectx.level_pose() == pytest.approx(want)
    assert modectx.level_why() is None
    history.append(entry(2, "vision:zero", ("zero",), "vision"))  # a zero changed after it was measured through them
    assert modectx.level_pose() == pytest.approx(np.zeros(6))
    assert modectx.level_why()
    path.unlink()
    assert modectx.level_pose() == pytest.approx(np.zeros(6))


def test_hello_s_level_is_read_again_only_when_the_calibration_file_changes_and_never_fails_the_hello(
    monkeypatch, tmp_path
):
    path, reads = tmp_path / "calibration.json", []
    path.write_text("{}")

    def pose() -> np.ndarray:
        reads.append(path.read_text())
        return np.array([0.0, 0.0, 0.0, float(len(reads)), -1.0, 0.0])

    monkeypatch.setattr(modectx, "level_pose", pose)
    monkeypatch.setattr(modectx, "level_why", lambda: None)
    monkeypatch.setattr(modectx.paths, "calibration_path", lambda: path)
    assert modectx.level_said() == {"rp": [1.0, -1.0], "why": None}
    assert modectx.level_said() == {"rp": [1.0, -1.0], "why": None} and len(reads) == 1
    path.write_text('{"rev": 2}')
    assert modectx.level_said()["rp"] == [2.0, -1.0]

    def broken() -> np.ndarray:
        raise ValueError("not JSON")

    monkeypatch.setattr(modectx, "level_pose", broken)
    path.write_text("broken")
    assert modectx.level_said() == {"rp": [None, None], "why": "ValueError: not JSON"}


def _certified_ball():
    """The tennis ball's certified cone as control/envelope.py records it (home.balance: pivot above the pose's origin, cap)."""
    from kin.tilt import TiltCone

    return TiltCone(home_pose(), np.array([0.0, 0.0, 94.925]), 21.2)


def _off_cone(cone, pose) -> float:
    """The ball metric's distance (mm, space/error.py ERR) from `pose` to the certified cone's poses, by a search over their tilts."""
    from kin.tilt import about, lean, toward

    best = np.inf
    for theta in np.linspace(max(0.0, lean(pose) - 3), min(cone.cap_deg, lean(pose) + 3), 61):
        push = np.degrees(
            np.arctan2(-np.sin(np.radians(pose[3])) * np.cos(np.radians(pose[4])), np.sin(np.radians(pose[4])))
        )
        for d in np.linspace(-6, 6, 25) if theta > 1 else (0.0,):
            p = cone.home + about(cone.pivot, *toward(theta, push + d))
            angle = np.radians(np.hypot(*(p - pose)[3:5]))
            best = min(best, float(np.linalg.norm((p - pose)[:3])) + 150.0 * angle)
    return best


def _balance_poses(cone, level, base, law_cap: float) -> list[np.ndarray]:
    """Balance's poses with the law at its cap all round and at level."""
    from kin.tilt import about, toward

    ask = [about([0.0, 0.0, 94.925], *toward(law_cap, push)) for push in range(0, 360, 15)] + [np.zeros(6)]
    asked = iter(ask)
    mode = Balance(lambda t, est: next(asked), 0.55, 33.5, camera=None, base=base, level=level, cone=cone, log=False)  # pyright: ignore[reportArgumentType] — no frame here
    host = host_stub(setpoint=np.asarray(base, float), ticks=deque())
    return [mode.pose(0.005 * i, host) for i in range(len(ask))]


def test_a_levelled_balance_stays_in_the_certified_cone():
    """#1889: with the plate levelled against a base that leans 1.7 deg, every pose of a Balance is one of the certified cone. The offset added to
    home as it was, the same balance stood up to 2.8 mm outside it, past the certificate's 1.5 mm error ball."""
    cone, level = _certified_ball(), np.array([0.0, 0.0, 0.0, 0.757, -1.510, 0.0])
    before = _balance_poses(None, level, home_pose() + level, cone.cap_deg)
    assert max(_off_cone(cone, p) for p in before) > 2.5
    after = _balance_poses(cone, level, cone.place(home_pose() + level), cone.room(level))
    from kin.tilt import about, lean

    for pose in after:
        assert np.abs(pose - (home_pose() + about(cone.pivot, pose[3], pose[4]))).max() < 1e-9
        assert lean(pose) <= cone.cap_deg + 1e-9
    assert max(lean(p) for p in after) > cone.cap_deg - 0.05  # (no more than the level is taken off the law's cap)


def test_a_level_balance_is_posed_as_before():
    cone, zero = _certified_ball(), np.zeros(6)
    before = _balance_poses(None, zero, home_pose(), cone.cap_deg)
    after = _balance_poses(cone, zero, cone.place(home_pose()), cone.room(zero))
    assert np.allclose(before, after, rtol=0, atol=1e-12)


def test_a_cone_is_about_a_level_home():
    from kin.tilt import TiltCone

    with pytest.raises(ValueError, match="not level"):
        TiltCone(np.array([0.0, 0, 30, 1, 0, 0]), np.zeros(3), 10.0)


def test_the_balance_is_built_on_the_certified_cone(monkeypatch):
    """automodes.build: the mode carries the cone its poses are placed in and the daemon is told, and works about the levelled pose on it."""
    from host.session import automodes

    bound: list = []
    law = SimpleNamespace(bound=lambda ik, *a: bound.extend(a), warm=lambda: None)
    monkeypatch.setattr(automodes, "Balancer", lambda *a, **k: law)
    cone, level = _certified_ball(), np.array([0.0, 0.0, 0.0, 0.757, -1.510, 0.0])
    base = cone.place(home_pose() + level)
    ctx: Any = SimpleNamespace(
        ball=SimpleNamespace(k=0.55, radius_mm=33.5),
        pivot=cone.pivot,
        cone=cone.room(level),
        certified=cone,
        home=home_pose(),
        level=level,
        base=base,
        spec=None,
        lag=0.05,
        kf=modectx.KF,
        ik=None,
        camera=None,
        planner=SimpleNamespace(crank_speed_max=937.5, balance_speed_max=74.0),
        next_tick=lambda: 0.0,
    )
    mode = automodes.build(ctx, "balance", plan=None)
    assert mode.cone is cone and np.array_equal(mode.base, base) and np.array_equal(bound[0], base)
    assert bound[1:] == [A_PLAN, 74.0], "the crank's acceleration, and the speed the daemon lets a balance turn it at"
