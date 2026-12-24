"""Where the ball is, on demand (`sense`): a frame of the session's own camera sensor, the one balance reads (camd's detector, prior and spot
filter), projected as balance projects it. The subscription lingers after a read (realsensor.LINGER_S). The tick takes the frames in; this only
looks at the newest. The radius is measured from the apparent size, so any ball answers; it takes the ball to rest on the plate."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import numpy as np

from core.rig import rig_of
from host.camera import camproxy
from hw.camera import Frame
from vision import platemask
from vision.detect import Detection, Detector, DetectorSpec
from vision.remote import RemoteSensor
from vision.sensor import VisionSensor

from .realsensor import Holdable, RealSensor, measured_plate

if TYPE_CHECKING:
    from collections.abc import Callable

SEEN_S = 0.5  # s waited for a frame exposed after the ask
LOOK_S = 0.1  # s of exposures after the ask looked through for one with the ball (12 at 120 fps): none shows it, there is none in view
LOOK_COLD_S = 0.5  # s looked through on the first read after the camera (re)opened (#1059): the ball profile takes time to grab, the board-profile frames in between show no ball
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


def _frame(session, sensor, look_s: float = LOOK_S) -> Frame | None:
    """The first frame exposed after now that shows a ball, else the newest of look_s of them; None: none within SEEN_S."""
    asked, end, got = session.clock.now(), time.monotonic() + SEEN_S, None
    while time.monotonic() < end:
        if (f := sensor.newest) is not None and f.t >= asked:
            got = f
            if f.px is not None or f.t >= asked + look_s:
                break
        time.sleep(0.005)
    return got


def _opened_cold(sensor) -> bool:
    """True when this read is the one that (re)opens the camera: a Holdable sensor, still idle."""
    return isinstance(sensor.sensor, Holdable) and sensor.sensor.phase == "idle"


def _frame_after_open(session, sensor, cold: bool) -> Frame | None:
    f = _frame(session, sensor)
    if cold and f is not None and f.px is None:  # (#1059: the board-profile frames of the switch)
        f = _frame(session, sensor, LOOK_COLD_S) or f
    return f


def _plate(session, t: float) -> tuple[np.ndarray, np.ndarray, float] | None:
    """(R, origin mm, s to the nearest command known, 0: that pose's own) of the plate for a frame exposed at `t`: with the drives on, the pose balance
    reads it on (Host.belief); else as the encoders last read it. None when it is not known."""
    with session.runner.lock:  # (the tick appends to the history belief reads)
        if session.host.power == "on":
            return session.host.belief(t)
        at = measured_plate(session.host)
    return None if at is None else (*at, 0.0)


def ball(session) -> dict:
    """{t (host clock, s: the exposure), age_ms, seen, px, d_px, conf, xy_mm, radius_mm, on_plate} of the ball now, or {why}. `pose_age_ms` too where the
    daemon has not told the plate's pose of that time: how far the nearest of its ticks is that `xy_mm` is worked out from."""
    sensor = session.runner.sensor
    if sensor is None:
        return {"why": "this session has no camera"}
    if (
        isinstance(sensor.sensor, Holdable) and not sensor.runs and (why := _in_use()) is not None
    ):  # (a run's own stream is read as it is)
        return {"why": why}
    cold = _opened_cold(sensor)
    hold = sensor.hold(run=False)
    if (why := sensor.wait_ready()) is not None:
        hold.release()
        return {"why": why}
    sensor.linger(hold)
    f = _frame_after_open(session, sensor, cold)
    if f is None:
        return {"why": sensor.told or f"no frame exposed within {SEEN_S:g} s of the ask"}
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
    if (known := _plate(session, f.t)) is None:
        return reply | {
            "why": "the plate's pose is not known (a drive not read, or no word of its commands): no position"
        }
    *at, to = known
    aged = {"pose_age_ms": round(abs(to) * 1e3, 1)} if to else {}
    placed = _placed(sensor.cam, f, *at)
    if placed.get("on_plate") is False:
        return _off_plate(session, sensor, reply, at) | aged
    return reply | placed | aged


def _off_plate(session, sensor, reply: dict, at) -> dict:
    """The stream's candidate is off the plate (#1170): one plate-restricted re-read of a fresh
    snap answers the ball on the plate; only an off-plate candidate (or a re-read that cannot run)
    is said as seen: False here, rather than a ball in two places."""
    try:
        got = _plate_reread(session, sensor, at)
    except OSError as e:
        return {
            "t": reply["t"],
            "age_ms": reply["age_ms"],
            "seen": False,
            "why": f"the plate re-read cannot fetch camd's /snap ({e}): the only candidate is off the plate",
        }
    if got is None:
        return {"t": reply["t"], "age_ms": reply["age_ms"], "seen": False, "why": "the only candidate is off the plate"}
    t, px, d_px, conf = got
    reread = Frame(t=t, ready=t, px=px, truth=np.full(2, np.nan), d_px=d_px)
    return {
        "t": round(float(t), 4),
        "age_ms": round((session.clock.now() - t) * 1e3),
        "seen": True,
        "px": [round(float(v), 1) for v in px],
        "d_px": None if d_px is None else round(float(d_px), 1),
        "conf": round(float(conf), 2),
    } | _placed(sensor.cam, reread, *at)


def _local_detector(sensor) -> tuple[Detector, Callable[[np.ndarray], np.ndarray] | None] | None:
    """(Detector, px_map) reading a snap the way the session's sensor reads its frames: its own
    detector when it has one (a local VisionSensor), else a Detector built from the RemoteSensor's
    subscribe spec (camd's detector, mirrored: raw pixels in, px_map to the model's). None: a
    sensor that searches nothing (the emulated camera: its frames are the truth already)."""
    inner = sensor.sensor
    if isinstance(inner, VisionSensor):
        return inner.detector, None
    if isinstance(inner, RemoteSensor):
        return (
            Detector(
                DetectorSpec(**inner.hello["spec"]),
                inner.hello["f"],
                (inner.hello["center"][0], inner.hello["center"][1]),
            ),
            inner.px_map,
        )
    return None


def _model_px(det, px_map) -> tuple[np.ndarray, float]:
    """A raw candidate's (px, d_px) in the camera model's pixels, through the sensor's px_map."""
    if px_map is None:
        return np.asarray(det.px, float), float(det.d_px)
    cx, cy, r = float(det.px[0]), float(det.px[1]), float(det.d_px) / 2
    left, right = (np.asarray(px_map(np.array([cx - r, cy])), float), np.asarray(px_map(np.array([cx + r, cy])), float))
    return np.asarray(px_map(np.asarray(det.px, float)), float), abs(right[0] - left[0])


def _plate_reread(session, sensor, at) -> tuple[float, np.ndarray, float, float] | None:
    """One snap, searched with only on-plate candidates kept (platemask, the ball's own radius of
    margin): (t, model px, d_px, conf), or None when there is none. Raises OSError when camd's /snap cannot be fetched."""
    if (pair := _local_detector(sensor)) is None:
        return None
    det, px_map = pair
    import cv2

    _, body, _ = camproxy.fetch("/snap", timeout=2.0)
    gray = cv2.imdecode(np.frombuffer(body, np.uint8), cv2.IMREAD_GRAYSCALE)
    if gray is None:
        return None
    cam, (R, x) = sensor.cam, at

    def inside(candidate: Detection) -> bool:
        px, d_px = _model_px(candidate, px_map)
        radius = cam.resting_radius(px, d_px, R, x)
        if radius is None or not radius > 0:
            return False
        xy = cam.backproject(px, R, x, radius)[:2]
        return bool(platemask.inside(xy[None, :], keep=-(radius + 5.0))[0])

    if (found := det.detect(gray, spots=sensor.spots if isinstance(sensor, RealSensor) else (), inside=inside)) is None:
        return None
    px, d_px = _model_px(found, px_map)
    return session.clock.now(), px, d_px, found.conf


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
