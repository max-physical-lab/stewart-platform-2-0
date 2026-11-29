"""What a ball mode is built from (host/automodes.py build): one context, read off the sim session (`from_live`) or, later,
the real one (`from_real`, P5.1's real half: host/realsession.py's Balance moves here), so both build the same objects.

The fields are exactly what automodes, returner.of and rallylive.of read off the live session before (the same objects,
not copies: tests/test_modectx.py), plus the two that differ between sim and real: `offtick` (the plans off the tick:
"model" in the sim, the wall clock's "wall" on the real machine, catching/offtick.py) and `set_wall` (the plant's wall,
the sim's world only; None on the real machine). `glide` is the one way home a Return or Rally plans when the sheets
start off the centre line (it was written twice).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np

from balance.estimator import KFSpec

KF = KFSpec()  # the Balance filter's, the one definition (host/live.py Live.kf)


@dataclass(frozen=True)
class ModeContext:
    kind: str  # "sim" | "real"
    home: np.ndarray  # the plant's home pose (mm, rad)
    rig: dict
    ball_name: str
    ball: Any  # balance.ball.Ball: its k, radius
    pivot: np.ndarray  # balance.control.pivot(plant): the point a tilt turns about
    camera: Any  # balance.camera.Camera
    kf: KFSpec
    lag: float  # s, the drives' lag Balance leads by
    spec: Any  # balance.control.ControlSpec (tilt_max under the certified cap)
    planner: Any  # Motion(rig, RATE).planner: plan_path's
    next_tick: Callable[[], float]  # the host's next tick time (an approach's t0)
    return_aim: Mapping[str, float]  # Return's target (host/returner.py AIM)
    rally_aim: Mapping[str, float]  # Rally's wall setup (host/rallylive.py AIM)
    rally_cam: dict  # the camera's learners kept across Rally's entries (host/rallylive.py carry)
    set_wall: Callable | None  # the plant's wall (the sim's world); None: no world to put one in
    offtick: str  # catching/offtick.py mode of the plans off the tick
    warm: Callable[[], None] | None  # what to compile before the mode runs (the sightline model), or None

    def glide(self) -> Callable[[Any], Any]:
        """setpoint -> a plan home from it (host/plan.py plan_path, half a second's blend): Return's and Rally's way back."""
        from .plan import plan_path
        from .rate import RATE

        home = np.asarray(self.home, float)
        return lambda sp: plan_path(self.planner, RATE, [np.asarray(sp, float), home], 0.5)


def from_live(live) -> ModeContext:
    """The sim session's context: the fields automodes, returner and rallylive read off `live` (host/live.py)."""
    from balance.control import pivot

    from . import automodes  # (its PLANNER: the sim's offtick mode, which tests set)

    p = live.plant
    visual = p.visual
    return ModeContext(
        kind="sim", home=p.home, rig=p.rig, ball_name=live.ball, ball=p.ball, pivot=pivot(p), camera=live.sensor.cam,
        kf=live.kf, lag=live.lag, spec=live.spec, planner=live.motion.planner, next_tick=lambda: live.runner.next,
        return_aim=live.return_aim, rally_aim=live.rally_aim, rally_cam=live.__dict__.setdefault("rally_cam", {}),
        set_wall=p.set_wall, offtick=automodes.PLANNER, warm=None if visual is None else (lambda: visual.at(p.d)))


def from_real(live, scale: float) -> ModeContext:
    """The real machine's context (a served session or the emulator's; `live.session` is its Session): the ball, camera and lag are the
    calibration's where it has fitted them (host/applied.py), the nominal model where not; the tilt cap is scale × the certified one
    (`tilt_cap`, the readiness gate's own reading). ValueError when the cap cannot be read: nothing is built. Starting the mode is
    host/realmodes.py's; the pieces are the sim's (automodes.build, returner.of, rallylive.of) read off this context."""
    from dataclasses import replace  # noqa: PLC0415

    from balance.ball import BALLS  # noqa: PLC0415
    from balance.camera import Camera  # noqa: PLC0415
    from balance.control import ControlSpec, pivot  # noqa: PLC0415
    from balance.scenarios import lag  # noqa: PLC0415

    from .aims import RALLY_AIM, RETURN_AIM  # noqa: PLC0415
    from .motion import Motion  # noqa: PLC0415
    from .rate import RATE  # noqa: PLC0415

    s = live.session
    plant, _ = s.ready()
    spec = ControlSpec()
    cap, why = tilt_cap(plant, spec)
    if why is not None:
        raise ValueError(f"tilt_cap: {why}")
    spec = replace(spec, tilt_max=scale * cap)
    rig, ball_name = plant.rig, s.ball
    applied = _applied()
    cam = Camera(rig) if applied is None else applied.camera(Camera(rig))
    ball = BALLS[ball_name] if applied is None else applied.ball(BALLS[ball_name])
    tau = lag(ball_name) if applied is None else applied.lag(lag(ball_name))
    return ModeContext(
        kind="real", home=plant.home, rig=rig, ball_name=ball_name, ball=ball, pivot=pivot(plant), camera=cam, kf=KF, lag=tau,
        spec=spec, planner=Motion(rig, RATE).planner, next_tick=lambda: s.runner.next, return_aim=getattr(live, "return_aim", RETURN_AIM),
        rally_aim=getattr(live, "rally_aim", RALLY_AIM), rally_cam=live.__dict__.setdefault("rally_cam", {}), set_wall=None,
        offtick="wall", warm=None)


def _applied():
    """The calibration's fitted parameters (host/applied.py), or None when there is no calibration file to apply."""
    from host import paths  # noqa: PLC0415
    from .applied import Applied  # noqa: PLC0415

    path = paths.calibration_path()
    return Applied.load(path) if path.exists() else None



def tilt_cap(plant, spec) -> tuple[float, str | None]:
    """The balancer's tilt limit: min(spec.tilt_max, the plant's certified cap) and None, or (0.0, why) when the cap cannot be
    read (a RuntimeError: no certified cone for this plant). host/realframe.py swallowed it (0.0) and host/realsession.py
    raised it; one answer now: 0.0 with the reason, which readiness reports and a mode start refuses on."""
    try:
        cap = spec.tilt_max if plant.tilt_cap is None else plant.tilt_cap
    except RuntimeError as e:
        return 0.0, str(e)
    return min(spec.tilt_max, cap), None
