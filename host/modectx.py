"""What a control-model mode is built from (host/automodes.py build): one context, read off the sim session (`from_live`) or the
real one (`from_real`), so both build the same objects (the same objects as the session's, not copies: tests/test_modectx.py)."""

from __future__ import annotations

from collections.abc import Callable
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
    warm: Callable[[], None] | None  # what to compile before the mode runs (the sightline model), or None



def from_live(live) -> ModeContext:
    """The sim session's context: the fields automodes reads off `live` (host/live.py)."""
    from balance.control import pivot

    p = live.plant
    visual = p.visual
    return ModeContext(
        kind="sim", home=p.home, rig=p.rig, ball_name=live.ball, ball=p.ball, pivot=pivot(p), camera=live.sensor.cam,
        kf=live.kf, lag=live.lag, spec=live.spec, planner=live.motion.planner, next_tick=lambda: live.runner.next,
        warm=None if visual is None else (lambda: visual.at(p.d)))


def from_real(live, scale: float) -> ModeContext:
    """The real machine's context (a served session or the emulator's; `live.session` is its Session): the ball, camera and lag are the
    calibration's where it has fitted them (host/applied.py), the nominal model where not; the tilt cap is scale × the certified one
    (`tilt_cap`, the readiness gate's own reading). ValueError when the cap cannot be read: nothing is built. Starting the mode is
    host/realmodes.py's; the pieces are the sim's (automodes.build) read off this context."""
    from dataclasses import replace  # noqa: PLC0415

    from balance.ball import BALLS  # noqa: PLC0415
    from balance.camera import Camera  # noqa: PLC0415
    from balance.control import ControlSpec, pivot  # noqa: PLC0415
    from balance.scenarios import lag  # noqa: PLC0415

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
    ball = BALLS[ball_name]
    tau = lag(ball_name) if applied is None else applied.lag(lag(ball_name))
    return ModeContext(
        kind="real", home=plant.home, rig=rig, ball_name=ball_name, ball=ball, pivot=pivot(plant), camera=cam, kf=KF, lag=tau,
        spec=spec, planner=Motion(rig, RATE).planner, next_tick=lambda: s.runner.next, warm=None)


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
