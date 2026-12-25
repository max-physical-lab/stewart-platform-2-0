"""The camera on the real machine's tick: a sensor's frames (plant/sensor.py Frame) read by the host's tick loop, and a
camera that fails or goes quiet turned into a fault the host can act on, never an exception in the tick.

The sensor is any of: vision/sensor.py VisionSensor (usb:, video:), host/emu/emucam.py EmuCam (emu), or whatever else has the
same surface (update, stop, and report() if it has one). The frame's times are the sensor's own: a VisionSensor's are on
the host's clock (`clock=` at its construction), an EmuCam's are the G474's, taken to the host's by its theta, so a
frame's t and ready are on the host's clock either way when the host takes them (host/session/host.py Host.frame clamps t to ready).

`state` is "live" (a frame in the last STALE_S link s), "stale" (none for longer: the camera has stopped), or "dead" (`fault` says why). A camd
camera is held only while a ball run needs it (`hold`, #550: its subscription keeps camd at the 120 fps ball profile): "idle" before that, "opening"
until its first frame. Its fault is its subscription's: dead for whoever holds it, and gone with the last hold, so the next look or run opens a new
one and none goes on with a view it did not start with (#1970). A camera that is always open (usb, video, the emulator's) keeps its first fault: nothing
opens it again. The mode that drives on the frames is stopped here (`poll_sensor`); the readiness refuses a Balance on a dead camera (host/session/modegate.py).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable
from host.rules.applied import Applied

if TYPE_CHECKING:
    from hw.camera import Camera
    from hw.camera import Frame

STALE_S = 0.25  # link s without a frame: the camera has stopped (readiness `camera`)
BALL_MM = 20.0  # the ball radius a sighting is judged to ride at (vision/still.py) when the session names none
# s: a held camera's first frame: camd answers the subscription within vision/remote.py SUBSCRIBE_S (5 s), then a frame within DEAD_AFTER_S
# (0.5 s) or the line is called dead; tests/test_remote_sensor.py pins this to those two
READY_S = 6.0
# wall s a reader's subscription outlives its last read: reopening camd's ball profile costs seconds, so reads closer than this take the
# stream that is there; while held it costs felix ~0.77 core (#550)
LINGER_S = 30.0
READ_OLD_S = 0.1  # s: a drive's read older than this says nothing about where the plate is now


def measured_plate(host: Any) -> tuple | None:
    """(R, origin mm) of the plate as the encoders last read it, or None (a drive not read, or not lately). Never what was commanded:
    with a drive off or stalled the command moves and the plate does not, and a ball resting there would be taken for the room's (#666)."""
    got = host.reads(host.t, (0.0,) * 6)
    if got is None or not got[1].max() <= READ_OLD_S:
        return None
    from kin.crank import pose_rotation  # lazy: defers numba

    return pose_rotation(*got[0][3:]), host.center + got[0][:3]


def poll_sensor(runner: Any, sensor: Any) -> None:
    """Poll `sensor` into `runner.host` (RtRunner's tick calls it). A camera that has stopped: the mode that drives on its frames is stopped, the log
    says why (for each such mode; with none, once until the next frame), and the readers let go of it: a look that is over keeps no broken subscription
    open."""
    frames = sensor.poll()
    for f in frames:
        runner.host.frame(f)
    if runner.host.setpoint is not None:
        sensor.look(frames, lambda: measured_plate(runner.host))
    if (why := sensor.fault) is None:
        if frames:
            sensor.told = None
        return
    if drives := runner.host.mode is not None and runner.host.mode.frame is not None:
        runner.orders.hold(None)
    if runner.log is not None and (drives or why != sensor.told):
        runner.log.add("camera_fault", why=why)
    sensor.told = why
    sensor.unlinger()


@runtime_checkable
class Spots(Protocol):
    """A sensor that searches the picture for the ball and can be told a spot of the room (VisionSensor, RemoteSensor; an emulated
    camera searches nothing)."""

    def spot(self, px, d_px: float) -> None: ...


@runtime_checkable
class Holdable(Protocol):
    """A sensor whose frames are held only while a run needs them (vision/remote.py RemoteSensor, lazy): `phase` is idle | opening | live. `error`:
    why the subscription it has broke, None once the last holder has let go of it; `update` raises for nothing else. `came`: set while `update` has a
    frame to give."""

    came: threading.Event
    open_error: str | None
    error: str | None

    @property
    def phase(self) -> str: ...

    def acquire(self) -> None: ...

    def release(self) -> None: ...


class Hold:
    """One holder of a sensor's frames (RealSensor.hold): `release` is idempotent, so a failed start and the hold that ends the run may both call it."""

    def __init__(self, sensor, ended: Callable[[], None] | None = None) -> None:
        self.sensor = sensor
        self.ended = ended
        self.lock = threading.Lock()
        self.done = False

    def release(self) -> None:
        with self.lock:
            if self.done or self.sensor is None:
                self.done = True
                return
            self.done = True
        if self.ended is not None:
            self.ended()
        self.sensor.release()


class RealSensor:
    def __init__(self, sensor, cam: Camera, clock: Callable[[], float], radius_mm: float = BALL_MM):
        """sensor: the source (update() -> list[Frame], stop()); cam: the host's model of the camera; clock: the host's (link s)."""
        self.sensor, self.cam, self.clock = sensor, cam, clock
        self.held: Holdable | None = (
            sensor if isinstance(sensor, Holdable) else None
        )  # (None: a camera that is always open)
        self.still = None  # vision/still.py, made at the first look (a sensor that leaves spots out: the real camera's)
        self.spots: tuple[
            tuple[float, float, float], ...
        ] = ()  # the room's spots told to the sensor (look): a hub-side re-read leaves them out too (#1170)
        self.radius = radius_mm
        self.broke: str | None = None  # the first error of a camera that is always open
        self.told: str | None = None  # why the camera stopped, as the tick last found it, until its next frame
        self.frames = 0
        self.lock, self.runs = (
            threading.Lock(),
            0,
        )  # the holds of runs: with none, only readers look and nobody drives on this view
        self.lingering: tuple[threading.Timer, Hold] | None = (
            None  # the newest reader's hold, until its timer lets it go
        )
        self.newest: Frame | None = (
            None  # the newest frame the tick took in, for a reader (`poll` itself is the tick's alone)
        )
        self.last: float = clock()  # host time of the last frame (or of the open, before the first)

    @property
    def fault(self) -> str | None:
        """Why the camera stopped, None while it has not: the one place that says so. A held camera's lasts as long as its subscription."""
        return self.broke if self.held is None else self.held.error

    @property
    def state(self) -> str:
        if self.fault is not None:
            return "dead"
        if self.held is not None and (phase := self.held.phase) != "live":
            return phase  # idle | opening: a camera nobody holds, or holds and has no frame from yet
        return "stale" if self.age(self.clock()) > STALE_S else "live"

    def hold(self, run: bool = True) -> Hold:
        """One run's (or, `run` False, one reader's) hold on the camera's frames: the subscription opens (on its own thread: the tick never waits for it), and closes when the
        last hold is released. A sensor that is always open (usb, video, the emulator's) has nothing to open: the hold is a no-op."""
        sensor = self.held
        if sensor is None:
            return Hold(None)
        if sensor.phase == "idle":
            self.still = None  # a new subscription is camd's new detector: it knows no spot yet
            self.last = self.clock()
        sensor.acquire()
        if not run:
            return Hold(sensor)
        self._count(1)
        return Hold(sensor, lambda: self._count(-1))

    def _count(self, n: int) -> None:
        with self.lock:
            self.runs += n

    def linger(self, hold: Hold) -> None:
        """A reader is done with `hold`: let go LINGER_S from now, not at once. Only the newest reader's is kept."""
        timer = threading.Timer(LINGER_S, hold.release)
        timer.daemon = True
        with self.lock:
            old, self.lingering = self.lingering, (timer, hold)
        timer.start()
        self._end(old)

    def unlinger(self) -> bool:
        """The readers' hold let go now: whether there was one and no run holds the camera beside it (camd goes back to its board profile)."""
        with self.lock:
            old, self.lingering = self.lingering, None
        self._end(old)
        return old is not None and not self.runs

    @staticmethod
    def _end(kept: tuple[threading.Timer, Hold] | None) -> None:
        if kept is not None:
            kept[0].cancel()
            kept[1].release()

    def wait_ready(self, timeout: float = READY_S) -> str | None:
        """Until the held camera has sent a frame the tick took in (state live): None; else why not (its open failed, it died, `timeout` link s)."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.state == "live":
                return None
            if self.fault is not None:
                return self.fault
            if self.held is not None and self.held.open_error is not None:
                return self.held.open_error
            time.sleep(0.005)
        return f"no frame within {timeout:g} s (state {self.state})"

    def wait_frame(self, timeout: float) -> bool:
        """Until the camera's next frame can be taken, `timeout` s at most. False, at once: this camera does not say when one comes, or sends none now."""
        if self.held is None or self.state != "live":
            return False
        self.held.came.wait(timeout)
        return True

    def age(self, now: float) -> float:
        """Link s since the last frame (since the open, before the first)."""
        return now - self.last

    def poll(self) -> list[Frame]:
        """The frames in since the last poll (the tick's). A read that raises is the camera's fault: [] for as long as it stands."""
        if self.fault is not None:
            return []
        try:
            frames = self.sensor.update()
        except Exception as e:  # noqa: BLE001 the camera's fault, not the host's: surfaced as `fault`, the tick goes on
            if self.held is None:  # (a held camera says it itself: `error`)
                self.broke = f"{type(e).__name__}: {e}"
            return []
        if frames:
            self.last = self.clock()
            self.frames += len(frames)
            self.newest = frames[-1]
        return frames

    def look(self, frames: list[Frame], plate: Callable[[], tuple | None]) -> None:
        """What stood still while the plate moved under it (vision/still.py; `plate()`: measured_plate) is the room's: the sensor that
        searches leaves its spot out. With the plate not known nothing is looked at (a long such stretch starts the wait over: Still's GAP_S)."""
        if not frames or not isinstance(self.sensor, Spots):
            return
        at = plate()
        if at is None:
            return
        if self.still is None:
            from vision.still import Still  # lazy: defers cv2 (a camera-less session loads none)

            self.still = Still(self.cam, self.radius)
        for f in frames:
            if (px := self.still.look(f.t, f.px, *at)) is not None and f.d_px is not None:
                self.sensor.spot(px, f.d_px)
                from vision.sensor import SPOTS  # lazy: the sensor's own cap on the spots it keeps

                self.spots = (*self.spots, (float(px[0]), float(px[1]), float(f.d_px)))[-SPOTS:]

    def report(self) -> dict:
        inner = self.sensor.report() if hasattr(self.sensor, "report") else {}
        return {
            **inner,
            "state": self.state,
            "fault": self.fault,
            "frames": self.frames,
            "age_s": round(self.age(self.clock()), 3),
        }

    def close(self) -> None:
        self.unlinger()
        self.sensor.stop()


def check_spec(spec: str, machine_kind: str) -> None:
    """The camera spec a session is opened with, judged before any link opens (Session.open and host/tools/preflight.py both call it): `none`;
    `emu` and `emu-marks` are the emulator's pipe, which only --machine emu has; usb:<i> | video:<f> | camd[:<socket>] are vision/cli.parse's.
    ValueError names what is wrong."""
    if spec == "none":
        return
    if spec in ("emu", "emu-marks"):
        if machine_kind != "emu":
            raise ValueError(f"camera {spec} is the emulator's: --machine emu")
        return
    from vision import cli  # a video or UVC source loads OpenCV; a camera-less check does not  # lazy: defers cv2/numba

    cli.parse(spec)


def _emu_sensor(spec: str, rig: dict, fd: int, theta: Callable[[], float], clock: Callable[[], float]) -> RealSensor:
    """The emulator's camera on its pipe `fd` (`emu-marks`: the marker rows). Only the emulator's machine loads these modules."""
    from hw.camera import (
        Camera,
    )  # the simulator's camera model (hw/camera.py), on the camera's own path only  # lazy: defers numba

    cam = Camera(rig)
    if spec == "emu-marks":
        from host.emu.emumarkcam import (
            EmuMarkCam,
        )  # the emulator's marker rows; a real machine never loads it  # lazy: defers cv2/numba

        return RealSensor(EmuMarkCam(fd, cam, theta, clock), cam, clock)
    from host.emu.emucam import (
        EmuCam,
    )  # the simulator's camera pipe reader; a real machine never loads it  # lazy: defers numba

    return RealSensor(EmuCam(fd, cam, theta, clock), cam, clock)


def open_sensor(
    spec: str,
    rig: dict,
    clock: Callable[[], float],
    *,
    fd: int | None = None,
    theta: Callable[[], float] | None = None,
    options: dict | None = None,
    applied: Applied | None = None,
    ball_radius_mm: float | None = None,
) -> RealSensor | None:
    """`none` → None; `emu` → EmuCam on the pipe `fd` (theta: the host's G474 ClockModel theta); `usb:<i>` | `video:<file>` → the
    VisionSensor (vision/cli.py, `options` its keys) on the host's clock. `rig`: the rig's dict (the camera's model). Else refused there.
    A real camera: `applied` (the calibration's camera and lens) is the model its pixels are read with, `ball_radius_mm` gates the
    detector to that ball's size (vision/cli.py ball_gate)."""
    if spec == "none":
        return None
    if spec in ("emu", "emu-marks"):
        if fd is None or theta is None:
            raise ValueError(f"camera {spec}: needs the emulator's pipe (fd) and the host's clock theta")
        return _emu_sensor(spec, rig, fd, theta, clock)
    from hw.camera import (
        Camera,
    )  # the simulator's camera model (hw/camera.py), on the camera's own path only  # lazy: defers numba

    from vision import (
        cli,
    )  # a video or UVC source loads OpenCV; a camera-less session does not  # lazy: defers cv2/numba

    cam, px_map = Camera(rig), None
    if applied is not None:
        cam = applied.camera(cam)
        if cli.parse(spec)[0] == "camd":
            to_model = applied.pixel_map(cam)
            px_map = lambda px: to_model(px).reshape(-1)  # (one pixel in, one out)
    gate = {} if ball_radius_mm is None else cli.ball_gate(cam, ball_radius_mm)
    lag = (
        Applied() if applied is None else applied
    ).ball_latency  # exposure -> the frame at the host, at the ball profile (#783, #1056)
    lazy = (
        cli.parse(spec)[0] == "camd"
    )  # (camd keeps its camera at 120 fps for as long as the host is subscribed: only a ball run subscribes, #550)
    sensor = cli.sensor(
        spec, cam, clock=clock, px_map=px_map, lazy=lazy, **{**gate, "stamp_lag": lag, **(options or {})}
    )
    return RealSensor(sensor, cam, clock, ball_radius_mm or BALL_MM)
