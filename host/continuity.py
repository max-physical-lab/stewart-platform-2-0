"""Whole-turn continuity: is each leg's q within the same 22.5 deg turn it had when the machine last stood still?

The G474 labels a crank q = (encoder residue in [0, turn)) + (a whole number of turns). The residue is physical; the whole number is not
measured: a boot takes it from CONFIG's per-leg window, right only near the pose the calibration was made at (a G474 reset at leg 3 q = +1.4 deg
reads 22.5 deg low), and the firmware's own continuity (fw_q_forget, a silent drive) does not survive a reset. So the host keeps the last angles it
saw (`last_pose.json`, owner-written) and compares: a change of a whole number of turns, with no motion that small, is a relabelling.

Pure: no I/O but `read_last_pose` / `write_last_pose`; stdlib only; `turn` is a parameter (the single TURN lives in host/calib.py, P0.6).
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass

AMBIGUOUS = 0.25  # of a turn: beyond it the two nearest whole turns are almost equally far and a wrong pick is a whole-turn error
MAX_AGE_S, MIN_PERIOD_S, MIN_STEP = 0.25, 2.0, math.radians(0.05)  # a write needs a read this fresh, <= 0.5 Hz, and a q that moved this much
QOK_ALL = 0x3F  # == host.wiremsg.QOK_ALL (this module imports nothing of host)


@dataclass(frozen=True)
class Verdict:
    kind: str  # ok | flipped | ambiguous | no_data
    k: int = 0  # whole turns q is away from last_q (flipped only)
    delta: float = math.nan  # q - last_q, rad
    truth: float | None = None  # flipped only: q - k turns, the pose continuity says this leg is at (an offer, never applied here)

    @property
    def holds(self) -> bool:
        return self.kind != "ok"


def classify(last_q: Sequence[float], q: Sequence[float], turn: float) -> list[Verdict]:
    """Per leg: ok (same turn), flipped(k) (a whole number of turns away), ambiguous (between), no_data (a NaN/inf, or no last q)."""
    out = []
    for a, b in zip(last_q, q, strict=True):
        if not (math.isfinite(a) and math.isfinite(b)):
            out.append(Verdict("no_data"))
            continue
        d = b - a
        k = round(d / turn)
        if abs(d - k * turn) > AMBIGUOUS * turn:
            out.append(Verdict("ambiguous", delta=d))
        elif k:
            out.append(Verdict("flipped", k, d, b - k * turn))
        else:
            out.append(Verdict("ok", 0, d))
    return out


@dataclass(frozen=True)
class LastPose:
    q: tuple[float, ...]  # the G474's q (whole turns included), rad: not theta, not crank labels
    frame: dict  # {"sign": [...], "turns": [...], "cal_rev": int | None}: what the whole turns of q were counted in
    seq: int
    t: float  # utc


N_LEGS = 6  # the length a file read without a frame must have (with one: len(sign) == len(turns) == len(q))


def read_last_pose(path: str, frame: dict | None = None) -> LastPose | None:
    """None (= unknown: fail closed) for a missing, unparseable or malformed file, and, given `frame`, for another sign/turns than it was written under."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        q, fr = tuple(float(x) for x in d["q_rad"]), dict(d["frame"])
        if d["v"] != 1 or not q or not all(map(math.isfinite, q)) or not {"sign", "turns"} <= fr.keys():
            return None
        if not len(q) == len(fr["sign"]) == len(fr["turns"]) or (frame is None and len(q) != N_LEGS):
            return None
        if frame is not None and (fr["sign"], fr["turns"]) != (list(frame["sign"]), list(frame["turns"])):
            return None
        return LastPose(q, fr, int(d["seq"]), float(d["t"]))
    except (OSError, ValueError, KeyError, TypeError, OverflowError):  # (OverflowError: int(inf), a "seq" of 1e400)
        return None


def write_last_pose(path: str, q: Sequence[float], frame: dict, seq: int, t: float) -> None:
    """tmp -> fsync -> os.replace: a crash leaves the old file whole. Owner process only; the caller checks `may_write` and the pacer.
    A non-finite q (or t) raises ValueError before any file is made: the file never holds a NaN."""
    body = json.dumps({"v": 1, "t": t, "seq": seq, "frame": frame, "q_rad": [float(x) for x in q]}, separators=(",", ":"), allow_nan=False)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=".last_pose.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def reference_ok(last: LastPose | None, q: Sequence[float], turn: float, *, hold_pending: bool) -> bool:
    """The periodic write may replace the reference only when it is good: the file was read (`last`, by `read_last_pose` with the live frame,
    so the frame matches), every leg of q is in the same whole turn as it (classify ok), and no continuity hold is pending. A missing or
    unreadable file is never seeded from here (that is `seed_last_pose`, at a rezero commit); a flipped q while held is never written."""
    return last is not None and not hold_pending and all(v.kind == "ok" for v in classify(last.q, q, turn))


def may_write(*, linked: bool, state: str, qok: int, q: Sequence[float], age_s: float, reference_ok: bool) -> bool:
    """Every condition at once; never from a fault or a silence (q may be false then and would overwrite the one good reference), and never
    over a reference that is missing or that q disagrees with (`reference_ok`)."""
    return reference_ok and linked and state != "fault" and qok == QOK_ALL and age_s <= MAX_AGE_S and all(math.isfinite(x) for x in q)


def seed_last_pose(path: str, q: Sequence[float], frame: dict, seq: int, t: float, *, qok: int) -> None:
    """The only way a reference starts (or is replaced against a disagreeing one): at a rezero commit (`calrun.zero.apply`, an ORIGIN the
    operator confirmed), with every leg's angle known. Not from the periodic path (`may_write` needs `reference_ok`)."""
    if qok != QOK_ALL or not all(math.isfinite(x) for x in q):
        raise ValueError(f"seed_last_pose: every leg's angle must be known and finite (qok {qok:#x}, q {list(q)})")
    write_last_pose(path, q, frame, seq, t)


class Pacer:
    """When to write: >= MIN_PERIOD_S since the last attempt (written or failed: a full disk is not retried faster) and some leg moved
    >= MIN_STEP since the last written (the clock is injected); `force` (stop/off, a rezero commit) skips both."""

    def __init__(self) -> None:
        self.t, self.q, self.failures = -math.inf, None, 0

    def due(self, now: float, q: Sequence[float], force: bool = False) -> bool:
        if force:
            return True
        if now - self.t < MIN_PERIOD_S:
            return False
        return self.q is None or max(abs(a - b) for a, b in zip(q, self.q, strict=True)) >= MIN_STEP

    def wrote(self, now: float, q: Sequence[float]) -> None:
        self.t, self.q = now, tuple(q)

    def failed(self, now: float) -> None:
        """A write attempt that raised (disk full, read-only): it counts for the period, so retries stay <= 1 / MIN_PERIOD_S."""
        self.t, self.failures = now, self.failures + 1
