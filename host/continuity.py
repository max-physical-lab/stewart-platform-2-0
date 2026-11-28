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


def read_last_pose(path: str, frame: dict | None = None) -> LastPose | None:
    """None (= unknown: fail closed) for a missing, unparseable or malformed file, and, given `frame`, for another sign/turns than it was written under."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        q, fr = tuple(float(x) for x in d["q_rad"]), dict(d["frame"])
        if d["v"] != 1 or not q or not all(map(math.isfinite, q)) or not {"sign", "turns"} <= fr.keys():
            return None
        if frame is not None and (fr["sign"], fr["turns"]) != (list(frame["sign"]), list(frame["turns"])):
            return None
        return LastPose(q, fr, int(d["seq"]), float(d["t"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def write_last_pose(path: str, q: Sequence[float], frame: dict, seq: int, t: float) -> None:
    """tmp -> fsync -> os.replace: a crash leaves the old file whole. Owner process only; the caller checks `may_write` and the pacer."""
    body = json.dumps({"v": 1, "t": t, "seq": seq, "frame": frame, "q_rad": [float(x) for x in q]}, separators=(",", ":"))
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


def may_write(*, linked: bool, state: str, qok: int, q: Sequence[float], age_s: float) -> bool:
    """Every condition at once; never from a fault or a silence (q may be false then and would overwrite the one good reference)."""
    return linked and state != "fault" and qok == QOK_ALL and age_s <= MAX_AGE_S and all(math.isfinite(x) for x in q)


class Pacer:
    """When to write: >= MIN_PERIOD_S since the last and some leg moved >= MIN_STEP (the clock is injected); `force` (stop/off, a rezero commit) skips both."""

    def __init__(self) -> None:
        self.t, self.q = -math.inf, None

    def due(self, now: float, q: Sequence[float], force: bool = False) -> bool:
        if force or self.q is None:
            return True
        return now - self.t >= MIN_PERIOD_S and max(abs(a - b) for a, b in zip(q, self.q, strict=True)) >= MIN_STEP

    def wrote(self, now: float, q: Sequence[float]) -> None:
        self.t, self.q = now, tuple(q)
