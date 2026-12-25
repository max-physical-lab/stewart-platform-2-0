"""Whole-turn continuity: is each leg's q within the same 22.5 deg turn it had when the machine last stood still?

The G474 labels a crank q = (encoder residue in [0, turn)) + (a whole number of turns). The residue is physical; the whole number is not
measured: a boot takes it from CONFIG's per-leg window, right only near the pose the calibration was made at (a G474 reset at leg 3 q = +1.4 deg
reads 22.5 deg low), and the firmware's own continuity (fw_q_forget, a silent drive) does not survive a reset. So the host keeps the last angles it
saw (`last_pose JSON`, owner-written) and compares: a change of a whole number of turns, with no motion that small, is a relabelling.

Pure: no I/O but `read_last_pose` / `write_last_pose`; stdlib only; `turn` is a parameter (the single TURN lives in host/link/calmodel.py).
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeIs, TypedDict

from core import durable
from host.base.fwcfg import QOK_ALL  # the firmware's qok mask (fwcfg is stdlib only, as this module is)

# Of a turn: the refusal limit for a leg's residue from its reference. The firmware owns it (fw_turn_pick); tests/test_fw_pins.py pins this copy
# to the firmware's #define, so the two move together.
# Bound (#938, one release): a fold is wrong only when the true move d has |d| >= 22.5 deg - T, so T < 22.5 deg - max(sag + lash) keeps it safe.
# Planned resets land before the reset (the flash verb), so only unplanned ones (crash, IWDG) count: they start from the on-pose reference,
# where max(sag + lash) = 11.97 deg (leg 1: 10.33 + 1.64), so T < 10.53 deg. Settled-reference sag (planned stop) is at most 4.36 deg: no gain.
# The one-sample band (5.625, 10.53) is not honest to use: leg 0 crept 3.56 deg over ~135 s with no read, and that creep is unbounded here.
# Decision: keep 0.25 (T = 5.625 deg). A refusal sends the user to the board. The gravity-rest pick is a tie-breaker only (#907).
AMBIGUOUS = 0.25  # of a turn: beyond it the two nearest whole turns are almost equally far and a wrong pick is a whole-turn error
MAX_AGE_S, MIN_PERIOD_S, MIN_STEP = (
    0.25,
    2.0,
    math.radians(0.05),
)  # a write needs a read this fresh, <= 0.5 Hz, and a q that moved this much


class Frame(TypedDict):
    """What the whole turns of q were counted in: the calibration's sign and turns, and its rev (None: built in code)."""

    sign: list[int]
    turns: list[int]
    cal_rev: int | None


@dataclass(frozen=True)
class Verdict:
    kind: str  # ok | flipped | ambiguous | no_data
    k: int = 0  # whole turns q is away from last_q (flipped only)
    delta: float = math.nan  # q - last_q, rad
    truth: float | None = (
        None  # flipped only: q - k turns, the pose continuity says this leg is at (an offer, never applied here)
    )

    @property
    def holds(self) -> bool:
        return self.kind != "ok"


def whole_turn(ref: float, angle: float, turn: float) -> tuple[int, float]:
    """THE rule for which whole turn an angle is on, given a reference angle: (k, offset), k the whole number of turns nearest (angle - ref),
    offset = (angle - ref) - k·turn, |offset| <= turn/2. Every whole-turn choice on the host goes through here: this check (classify), the
    recovery's pick (host/safety/turnres.py) and the operator's re-zero (host/calrun/rezero.py plan)."""
    d = angle - ref
    k = round(d / turn)
    return k, d - k * turn


def classify(last_q: Sequence[float], q: Sequence[float], turn: float) -> list[Verdict]:
    """Per leg: ok (same turn), flipped(k) (a whole number of turns away), ambiguous (between), no_data (a NaN/inf, or no last q)."""
    out: list[Verdict] = []
    for a, b in zip(last_q, q, strict=True):
        if not (math.isfinite(a) and math.isfinite(b)):
            out.append(Verdict("no_data"))
            continue
        d = b - a
        k, off = whole_turn(a, b, turn)
        if abs(off) > AMBIGUOUS * turn:
            out.append(Verdict("ambiguous", delta=d))
        elif k:
            out.append(Verdict("flipped", k, d, b - k * turn))
        else:
            out.append(Verdict("ok", 0, d))
    return out


@dataclass(frozen=True)
class LastPose:
    q: tuple[float, ...]  # the G474's q (whole turns included), rad: not theta, not crank labels
    frame: Frame  # what the whole turns of q were counted in
    seq: int
    t: float  # utc
    rest: bool = False  # written from a settled rest (the drives not on, the reads still for SETTLE_S): the plate stands where this says, not where it was before a sag; absent in an older file = False
    doubt: tuple[
        int, ...
    ] = ()  # legs whose turn is unknown (a jump under drive, #929; a doubted leg a commit did not re-zero, #935): held whatever the reads say; absent = none
    doubt_why: str | None = None  # doubted: the hold's words when the doubt was marked (absent in an older file)
    doubt_t: float | None = None  # doubted: when it was marked (utc s; absent in an older file)


N_LEGS = 6  # the length a file read without a frame must have (with one: len(sign) == len(turns) == len(q))


def _is_mapping(x: object) -> TypeIs[dict[str, Any]]:
    """A JSON object (a file's frame): fail closed on anything else, a null, a number, a string or a list of pairs."""
    return isinstance(x, dict)


def _doubt_fields(d: dict[str, Any]) -> tuple[str | None, float | None] | None:
    """The doubt's reason and time from a file document: (None, None) when neither is kept (an older file), None: either is malformed."""
    why, at = d.get("doubt_why"), d.get("doubt_t")
    if why is not None and not isinstance(why, str):
        return None
    if at is not None and (not isinstance(at, (int, float)) or isinstance(at, bool) or not math.isfinite(at)):
        return None
    return why, None if at is None else float(at)


def read_last_pose(path: str, frame: Frame | None = None) -> LastPose | None:
    """None (= unknown: fail closed) for a missing, unparseable or malformed file, and, given `frame`, for another sign/turns than it was written under."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        q, fr = tuple(float(x) for x in d["q_rad"]), d["frame"]
        if (
            d["v"] != 1
            or not q
            or not all(map(math.isfinite, q))
            or not _is_mapping(fr)
            or not {"sign", "turns"} <= fr.keys()
        ):
            return None
        # sign/turns are not type-checked: they enter only through len() and == against the caller's frame (a non-int entry
        # fails it; 1.0 and True equal 1, the same value), and the one unframed reader has no caller in the host
        if not len(q) == len(fr["sign"]) == len(fr["turns"]) or (frame is None and len(q) != N_LEGS):
            return None
        if frame is not None and (fr["sign"], fr["turns"]) != (list(frame["sign"]), list(frame["turns"])):
            return None
        doubt = tuple(int(i) for i in d.get("doubt", ()))
        if (got := _doubt_fields(d)) is None:
            return None  # (a malformed reason: the file is unknown, fail closed as any other bad field)
        why, at = got
        return LastPose(
            q,
            Frame(sign=fr["sign"], turns=fr["turns"], cal_rev=fr.get("cal_rev")),
            int(d["seq"]),
            float(d["t"]),
            d.get("rest") is True,
            doubt,
            why,
            at,
        )
    except (OSError, ValueError, KeyError, TypeError, OverflowError):  # (OverflowError: int(inf), a "seq" of 1e400)
        return None


def write_last_pose(
    path: str,
    q: Sequence[float],
    frame: Frame,
    seq: int,
    t: float,
    rest: bool = False,
    doubt: Sequence[int] = (),
    doubt_why: str | None = None,
    doubt_t: float | None = None,
) -> None:
    """Durable through core/durable.py: a crash leaves the old file whole. Owner process only; the caller checks `may_write` and the pacer.
    A non-finite q (or t) raises ValueError before any file is made: the file never holds a NaN. A doubt's reason and time ride beside
    `doubt` when given, so the next open says them again instead of a generic turn unknown."""
    rec: dict[str, Any] = {"v": 1, "t": t, "seq": seq, "frame": frame, "q_rad": [float(x) for x in q], "rest": rest} | (
        {"doubt": list(doubt)} if doubt else {}
    )
    if doubt and doubt_why is not None:
        pass  # mutant: the reason is not kept
    if doubt and doubt_t is not None:
        rec["doubt_t"] = float(doubt_t)
    body = json.dumps(rec, separators=(",", ":"), allow_nan=False)
    durable.replace_file(Path(path), body.encode("utf-8"))


def reference_ok(last: LastPose | None, q: Sequence[float], turn: float, *, hold_pending: bool) -> bool:
    """The periodic write may replace the reference only when it is good: the file was read (`last`, by `read_last_pose` with the live frame,
    so the frame matches), every leg of q is in the same whole turn as it (classify ok), and no continuity hold is pending. A missing or
    unreadable file is never seeded from here (that is `seed_last_pose`, at a rezero commit); a flipped q while held is never written."""
    return (
        last is not None
        and not last.doubt
        and not hold_pending
        and all(v.kind == "ok" for v in classify(last.q, q, turn))
    )


def may_write(*, linked: bool, state: str, qok: int, q: Sequence[float], age_s: float, reference_ok: bool) -> bool:
    """Every condition at once; never from a fault or a silence (q may be false then and would overwrite the one good reference), and never
    over a reference that is missing or that q disagrees with (`reference_ok`)."""
    return (
        reference_ok
        and linked
        and state != "fault"
        and qok == QOK_ALL
        and age_s <= MAX_AGE_S
        and all(math.isfinite(x) for x in q)
    )


def seed_last_pose(
    path: str,
    q: Sequence[float],
    frame: Frame,
    seq: int,
    t: float,
    *,
    qok: int,
    doubt: Sequence[int] = (),
    doubt_why: str | None = None,
    doubt_t: float | None = None,
) -> None:
    """The only way a reference starts (or is replaced against a disagreeing one): at a rezero commit (`calrun.zero.apply`, an ORIGIN the
    operator confirmed), with every leg's angle known. Not from the periodic path (`may_write` needs `reference_ok`)."""
    if qok != QOK_ALL or not all(math.isfinite(x) for x in q):
        raise ValueError(f"seed_last_pose: every leg's angle must be known and finite (qok {qok:#x}, q {list(q)})")
    write_last_pose(path, q, frame, seq, t, doubt=doubt, doubt_why=doubt_why, doubt_t=doubt_t)
