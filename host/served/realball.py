"""Where the ball is, on demand (`sense`): a frame of the session's own camera sensor, the one balance reads (camd's detector, prior and spot
filter), projected as balance projects it. The subscription lingers after a read (realsensor.LINGER_S). The tick takes the frames in; this only
looks at the newest. The radius is measured from the apparent size, so any ball answers; it takes the ball to rest on the plate."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import numpy as np

from core.rig import rig_of
from host.camera import camproxy

from .realsensor import Holdable, measured_plate

if TYPE_CHECKING:
    from hw.camera import Frame

SEEN_S = 0.5  # s waited for a frame exposed after the ask
LOOK_S = 0.1  # s of exposures after the ask looked through for one with the ball (12 at 120 fps): none shows it, there is none in view
SWITCH_S = 5.0  # s waited for camd to be back on its board profile and grabbing, once the readers let go (it reopens the camera)


def free_camera(session) -> None:
    """Control is about to use the camera (a record, a filmed run): the readers' subscription is dropped now, and camd is waited for on its
    board profile, grabbing again. Without one there is nothing to wait for: a read never holds control up."""
    sensor = session.runner.sensor
    if sensor is None or not sensor.unlinger():
        return
    end, seen = time.monotonic() + SWITCH_S, None
    while time.monotonic() < end:
        got = camproxy.health()
        if got.get("profile") == "board":
            if seen is not None and got["frames"] > seen:
                return
            seen = got["frames"]
        elif got.get("camera") != "ok":
            return  # (no camera to wait for: the control's own check says so)
        time.sleep(0.05)


def _in_use() -> str | None:
    """Why readers may not open the camera now: camd is recording for someone (a calibration's record, a run's video)."""
    got = camproxy.health()
    if rec := got.get("recording") or got.get("video"):
        return f"camera in use by the recording {rec['name']!r}: read again when it ends"
    return None


def _frame(session, sensor) -> Frame | None:
    """The first frame exposed after now that shows a ball, else the newest of LOOK_S of them; None: none within SEEN_S."""
    asked, end, got = session.clock.now(), time.monotonic() + SEEN_S, None
    while time.monotonic() < end:
        if (f := sensor.newest) is not None and f.t >= asked:
            got = f
            if f.px is not None or f.t >= asked + LOOK_S:
                break
        time.sleep(0.005)
    return got


def _plate(session, t: float) -> tuple[np.ndarray, np.ndarray] | None:
    """(R, origin mm) of the plate for a frame exposed at `t`: with the drives on, the pose balance reads it on (Host.belief); else as the
    encoders last read it, None when they give none."""
    with session.runner.lock:  # (the tick appends to the history belief reads)
        return session.host.belief(t) if session.host.power == "on" else measured_plate(session.host)


def ball(session) -> dict:
    """{t (host clock, s: the exposure), age_ms, seen, px, d_px, conf, xy_mm, radius_mm, on_plate} of the ball now, or {why}."""
    sensor = session.runner.sensor
    if sensor is None:
        return {"why": "this session has no camera"}
    if (
        isinstance(sensor.sensor, Holdable) and not sensor.runs and (why := _in_use()) is not None
    ):  # (a run's own stream is read as it is)
        return {"why": why}
    hold = sensor.hold(run=False)
    if (why := sensor.wait_ready()) is not None:
        hold.release()
        return {"why": why}
    sensor.linger(hold)
    f = _frame(session, sensor)
    if f is None:
        return {"why": f"no frame exposed within {SEEN_S:g} s of the ask"}
    reply: dict = {
        "t": round(float(f.t), 4),
        "age_ms": round((session.clock.now() - f.t) * 1e3),
        "seen": f.px is not None,
    }
    if f.px is None:
        return reply
    reply["px"] = [round(float(v), 1) for v in f.px]
    reply["d_px"] = None if f.d_px is None else round(float(f.d_px), 1)
    reply["conf"] = None if f.conf is None else round(float(f.conf), 2)
    if (at := _plate(session, f.t)) is None:
        return reply | {"why": "the plate's pose is not known (a drive not read): no position"}
    return reply | _placed(sensor.cam, f, *at)


def _placed(cam, f: Frame, R: np.ndarray, x: np.ndarray) -> dict:
    radius = cam.resting_radius(f.px, f.d_px, R, x)
    if radius is None or not radius > 0:
        return {}
    xy = cam.backproject(f.px, R, x, radius)[:2]
    return {
        "xy_mm": [round(float(v), 1) for v in xy],
        "radius_mm": round(float(radius), 1),
        "on_plate": bool(np.hypot(*xy) <= rig_of()["platform"]["radius"]),
    }
