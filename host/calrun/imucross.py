"""The IMU cross-check at home (phase 2, #1030, #1191): before the camera trusts the zeros near home, the plate IMU at rest must agree with the
FK of the calibrated reads within the tilt watch's own threshold (host/rules/zeroswatch.py THRESHOLD_DEG, 1.5°).

The rule (`verdict`, pure): a residual at or over THRESHOLD_DEG, or a window whose reads close no pose, refuses. A stale IMU calibration is not
judged (#1559): the level is stored in the zeros' frame, and a zero write makes it stale by construction, so the stale level's residual says nothing
and the camera's own near-home verify (the same accuracy bound as host/calrun/zerocheck.py) decides alone. No IMU window at all (no ESP, a moving
plate, a stream changeover) likewise leaves the camera alone and says why. The IMU only detects (#958): it never writes a zero. `check` takes the
reads and the calibration store; `verdict` is what the tests pin."""

from __future__ import annotations

from dataclasses import dataclass

from host.calrun import restwindow, slipsolve
from host.calrun.calreads import store
from host.cal import imucal
from host.rules import zeroswatch

OK = "ok"
REFUSE = "refuse"  # the zeros stay doubted: the plate's gravity disagrees with the FK at home
UNAVAILABLE = "unavailable"  # no IMU window: the camera alone judges, the log says why


@dataclass(frozen=True)
class Verdict:
    state: str
    msg: str


def verdict(stale: str | None, got: float | str) -> Verdict:
    """The cross-check's verdict. `stale`: why the stored IMU calibration no longer stands (imucal.stale_why), or None: not judged, the camera alone.
    `got`: the window's tilt in deg (inf or nan when the reads close no pose), or the reason no window was had. Refuses when the tilt is not under
    THRESHOLD_DEG."""
    if stale is not None:  # (#1559) a stale level is not a refusal: the camera alone judges, and the log says why
        return Verdict(UNAVAILABLE, f"imu cross-check: not judged ({stale}); the camera alone judges")
    if isinstance(got, str):
        return Verdict(UNAVAILABLE, f"imu cross-check: unavailable ({got})")
    if not got < zeroswatch.THRESHOLD_DEG:  # (written so that inf and nan refuse too)
        return Verdict(
            REFUSE,
            f"imu cross-check: the plate reads {got:.2f}° off the FK at home (threshold {zeroswatch.THRESHOLD_DEG:g}°)",
        )
    return Verdict(OK, f"imu cross-check: {got:.2f}° at home")


def check(s) -> Verdict:
    """The cross-check on session `s`: one IMU window at rest (restwindow.gravity_window) judged against the FK of the calibrated reads."""
    stale = imucal.stale_why(store(s).history())
    if stale is not None:
        return verdict(stale, "")
    held = restwindow.gravity_window(s, s.machine.status())
    if isinstance(held, str):
        return verdict(None, held)
    cal, q1, f = held
    return verdict(None, slipsolve.tilt_rms(s.host.cad, cal, [slipsolve.Obs.of(cal, q1, f)]))
