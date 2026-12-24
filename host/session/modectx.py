"""What a control-model mode is built from (host/session/automodes.py build): one context, read off the served session (`from_real`)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from control.estimator import KFSpec
from core import fileid, paths
from host.cal import imucal
from host.cal.calstore import CalStore
from kin.tilt import TiltCone

KF = KFSpec()  # the Balance filter's, the one definition


@dataclass(frozen=True)
class ModeContext:
    kind: str  # "emu" | "real"
    home: np.ndarray  # the plant's home pose (mm, deg)
    level: np.ndarray  # the pose offset (mm, deg) that makes the plate level to gravity (level_pose)
    rig: dict
    ball_name: str
    ball: Any  # hw.ball.Ball: its k, radius
    pivot: np.ndarray  # plant.ballbody.pivot(plant): the point a tilt turns about
    camera: Any  # hw.camera.Camera
    kf: KFSpec
    lag: float  # s, the drives' lag Balance leads by
    spec: Any  # control.balancer.ControlSpec
    certified: (
        TiltCone  # the cone the plant certifies about home for this ball (tilt_cap), where every pose of Balance lies
    )
    cone: float  # deg: the tilt the law may use about `base`: the rung's share of the certified cap, and no more than the level leaves of it
    ik: Any  # the host's IK (host/session/host.py Host.ik: the identified legs where applied): the crank the law is held to (control/feasible.py)
    planner: Any  # host/rules/dynamics.py Dynamics: plan_path's (the mode's own MjData: it plans on the tick)
    next_tick: Callable[[], float]  # the host's next tick time (an approach's t0)

    @property
    def base(self) -> np.ndarray:
        """Home made level to gravity, on the certified cone: where Balance works."""
        return self.certified.place(self.home + self.level)


def from_real(live, scale: float, ctl: dict | None = None) -> ModeContext:
    """The real machine's context (a served session or the emulator's; `live.session` is its Session): the ball, camera, lag and the
    filter's measurement noise are the calibration's where it has fitted them (host/rules/applied.py), the nominal model where not; the tilt cap is scale × the certified one
    (`tilt_cap`, the readiness gate's own reading). ValueError when the cap cannot be read: nothing is built. Starting the mode is
    host/served/realmodes.py's; the pieces are automodes.build's, read off this context."""
    from dataclasses import replace

    from hw.ball import BALLS
    from hw.camera import Camera
    from control.balancer import KF_TUNABLE, ControlSpec
    from plant.ballbody import pivot
    from host.machine.balllag import ball_lag

    from host.rules.dynamics import model_for

    s = live.session
    plant, _ = s.ready()
    mine = dict(ctl or {})  # (a trial's own settings: control/balancer.py trial_overrides)
    filt = {k: mine.pop(k) for k in KF_TUNABLE if k in mine}
    spec = replace(ControlSpec(), **mine)
    cap, why = tilt_cap(plant)
    if why is not None:
        raise ValueError(f"tilt_cap: {why}")
    rig, ball_name = plant.rig, s.ball
    applied = applied_fit()
    cam = Camera(rig) if applied is None else applied.camera(Camera(rig))
    ball = BALLS[ball_name]
    try:
        lag = ball_lag(
            ball_name
        )  # the drives' (the build product's; the camera's latency is already in the frames' stamps)
    except RuntimeError as e:
        raise ValueError(f"ball lag: {e}") from e  # Balance is refused with the reason (nothing started)
    noise = (
        None if applied is None else applied.kf_noise(cam)
    )  # the camera step's measured noise, or None: the nominal filter
    kf = replace(KF if noise is None else replace(KF, meas_mm=noise.meas_mm), **filt)
    level, certified = level_pose(), TiltCone(plant.home, pivot(plant), cap)
    return ModeContext(
        kind="real",
        home=plant.home,
        level=level,
        rig=rig,
        ball_name=ball_name,
        ball=ball,
        pivot=pivot(plant),
        camera=cam,
        kf=kf,
        lag=lag,
        spec=spec,
        certified=certified,
        cone=min(scale * cap, certified.room(level)),
        ik=s.host.ik,
        planner=model_for(rig),
        next_tick=lambda: s.runner.next,
    )


def applied_fit():
    """The calibration's fitted parameters (host/rules/applied.py), or None when there is no calibration file to apply."""
    from host.rules.applied import Applied

    path = paths.calibration_path()
    return Applied.load(path) if path.exists() else None


def level_pose() -> np.ndarray:
    """The pose offset (mm, deg) that makes the plate level to gravity: the calibration's measured base level (host/cal/imucal.py trim_deg);
    zeros where there is none."""
    out, path = np.zeros(6), paths.calibration_path()
    if path.exists():
        st = CalStore(path)
        out[3:5] = imucal.trim_deg(st.read(), st.history())
    return out


def level_why() -> str | None:
    """Why `level_pose` is zero while a base level is stored (None: it is applied, or none is stored): the same calibration file, `imucal.trim_why`."""
    path = paths.calibration_path()
    if not path.exists():
        return None
    st = CalStore(path)
    return imucal.trim_why(st.read(), st.history())


@lru_cache(maxsize=1)
def _level_of(ident: tuple[int, int, int] | None, path: Path) -> tuple[float, float, str | None]:
    roll, pitch = level_pose()[3:5].tolist()
    return roll, pitch, level_why()


def level_said() -> dict:
    """hello.level (`status` shows it): {"rp": [roll, pitch] deg of `level_pose`, "why": `level_why`, or why the file cannot be read}. Read again
    only when the calibration file changed: a read parses its whole history (~60 ms at 2000 revs) and hello is built on the hub's event loop.
    An unreadable file says `rp` [None, None] (unknown, never a guessed 0.0) with the reason as `why`."""
    path = paths.calibration_path()
    try:
        roll, pitch, why = _level_of(fileid.identity(path), path)
    except Exception as e:  # noqa: BLE001 a hello that fails locks every client out; the Balance that needs the level still refuses on it
        return {"rp": [None, None], "why": f"{type(e).__name__}: {e}"}
    return {"rp": [roll, pitch], "why": why}


class TiltPlant(Protocol):
    """A plant the Balance tilt cap is read from: its certified cone (None: none for its ball)."""

    @property
    def tilt_cap(self) -> float | None: ...


def tilt_cap(plant: TiltPlant) -> tuple[float, str | None]:
    """The balancer's tilt limit, the cone the plant certifies reachable for its ball (no other cap: the crank's speed and acceleration
    are the law's other limits, control/feasible.py), and None; or (0.0, why) when there is none (a RuntimeError, or no cone for a ball
    of the caller's own). host/served/realframe.py swallowed it (0.0) and host/served/realsession.py raised it; one answer now: 0.0 with
    the reason, which readiness reports and a mode start refuses on."""
    try:
        cap = plant.tilt_cap
    except RuntimeError as e:
        return 0.0, str(e)
    if cap is None:
        return 0.0, "no certified cone for this ball"
    return cap, None
