"""The calibration's structure: the fields, their bounds, the Calib both ends read and the validation that makes one from a parsed
file. Plain data: no file I/O (host/cal/calib.py reads and writes the file; the link's CONFIG frame is built from a Calib)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from host.base.fwcfg import const
from host.base.refused import is_int
from host.base.currents import CURRENT_DEFAULT, CURRENT_MAX, CURRENT_MIN
from host.base.linkvocab import ConfigCmd
from host.base.linkvocab import MAX_TURNS, N, RATIO

CALIB_VERSION = 1
TURN = 2 * math.pi / RATIO  # one motor turn, in crank rad: the unit of `turns`
TURN_DEG = 360.0 / RATIO  # the same turn in degrees (22.5): wiring's modulo, zerocheck's safety bounds
COUNT = TURN / const("ABS_AXIS")  # one count of a drive's encoder, in crank rad (0.0014 deg): no crank is known finer
MAX_ZERO = 0.2  # rad: a zero error beyond 11° of crank is a wrong turn, not a zero (§1.1: half a turn is 11.25°)
FIELDS = {  # field -> (the bring-up step that makes it)
    "legmap": "docs/bringup.md §1 (CAN address <-> leg: ident/legmap.py, signed off by the user against the wiring)",
    "sign": "docs/bringup.md §1 (which way +q turns each leg: ident/legmap.py)",
    "turns": "docs/bringup.md §1.1 (which motor turn each crank is on: ident/turns.py)",
    "zero": "docs/bringup.md §2 (the encoders' zero error: host/cal/homing.py, host/cal/calibrate.py)",
}


def same_zeros(a: tuple[float, ...] | None, b: tuple[float, ...] | None) -> bool:
    """Whether crank zeros `a` and `b` (rad, one a leg; None: none are set) are the same to the drives: each within half a count of the other."""
    return a == b or (a is not None and b is not None and bool(np.all(np.abs(np.subtract(a, b)) <= COUNT / 2)))


class CalibrationError(ValueError):
    """A calibration that is missing or does not validate; the message names the bring-up step to run."""


@dataclass(frozen=True)
class Calib:
    legmap: tuple
    sign: tuple[int, ...]
    turns: tuple[int, ...]
    zero: tuple
    meta: dict = field(default_factory=dict)
    current_ma: tuple = (CURRENT_DEFAULT,) * N
    rev: int | None = field(
        default=None, compare=False
    )  # the file's rev this was read at (None: built in code, never loaded; host/cal/calstore.py)
    warnings: tuple = field(
        default=(), compare=False
    )  # what the load noticed and let pass (host/session/machsel.py gate: no geometry stamp)

    def config(self, seq: int = 0, q_ref: tuple | None = None) -> ConfigCmd:
        """The CONFIG frame. `q_ref` (wire rev 2): per leg a crank angle (G474 frame, rad) or None, the reference the G474's next origin of that
        leg picks its whole turn from (host/safety/turnres.py). Not in the CRC: the wiring is the same frame with or without it."""
        return ConfigCmd(seq, self.legmap, self.sign, self.turns, self.current_ma, q_ref)

    def home_crank(self) -> tuple[float, ...]:
        """Each leg's crank angle at this calibration's home, in the G474's frame: -zero (rezero.plan writes zero = truth - frame, with the truth
        0 at home). The CONFIG's reference when the host knows nothing better (#517)."""
        return tuple(-z for z in self.zero)

    @property
    def zero_error(self) -> np.ndarray:
        return np.array(self.zero, float)

    @property
    def expected_fw(self) -> int | None:
        """The firmware hash the G474 must report (meta.fw), or None: then the host only logs it."""
        fw = self.meta.get("fw")
        return None if fw is None else int(fw, 16) if isinstance(fw, str) else fw

    def to_json(self) -> dict:
        return {
            "version": CALIB_VERSION,
            "legmap": list(self.legmap),
            "sign": list(self.sign),
            "turns": list(self.turns),
            "zero": list(self.zero),
            "current_ma": list(self.current_ma),
            "meta": self.meta,
        }


IDENTITY = Calib(tuple(range(1, N + 1)), (1,) * N, (0,) * N, (0.0,) * N, {"note": "the emulator's wiring (identity)"})


def validate(raw) -> Calib:
    """The calibration in `raw` (a parsed JSON value), or CalibrationError naming what is wrong and the step that fixes it."""
    if not isinstance(raw, dict):
        raise CalibrationError(f"a calibration is a JSON object, not {type(raw).__name__}")
    if raw.get("version") != CALIB_VERSION:
        raise CalibrationError(f"version {raw.get('version')!r}: this host reads version {CALIB_VERSION}")
    for name, step in FIELDS.items():
        v = raw.get(name)
        if not isinstance(v, list) or len(v) != N:
            raise CalibrationError(f"{name}: want a list of {N} (one per leg), got {v!r}. Made by {step}")
    legmap, sign, turns, zero = (raw[k] for k in ("legmap", "sign", "turns", "zero"))
    _check_wiring(legmap, sign, turns)
    _check_zero(zero)
    current = raw.get("current_ma", [CURRENT_DEFAULT] * N)
    _check_current(current)
    meta = raw.get("meta", {})
    _check_meta(meta)
    return Calib(
        tuple(legmap), tuple(sign), tuple(turns), tuple(float(z) for z in zero), meta, tuple(current), raw.get("rev")
    )


def _check_wiring(legmap, sign, turns) -> None:
    """The CAN address permutation, each leg's sign and its whole-turn count."""
    if any(type(a) is not int for a in legmap) or sorted(legmap) != list(range(1, N + 1)):
        raise CalibrationError(
            f"legmap {legmap!r}: want each CAN address 1-{N} once (a permutation). Made by {FIELDS['legmap']}"
        )
    if any(s not in (1, -1) or type(s) is not int for s in sign):
        raise CalibrationError(f"sign {sign!r}: want +1 or -1 per leg. Made by {FIELDS['sign']}")
    if any(type(k) is not int or abs(k) > MAX_TURNS for k in turns):
        raise CalibrationError(f"turns {turns!r}: want whole numbers within ±{MAX_TURNS}. Made by {FIELDS['turns']}")


def _check_zero(zero) -> None:
    if any(
        isinstance(z, bool) or not isinstance(z, (int, float)) or not math.isfinite(z) or abs(z) > MAX_ZERO
        for z in zero
    ):
        raise CalibrationError(
            f"zero {zero!r}: want finite crank rad within ±{MAX_ZERO} (a larger one is a wrong turn count). Made by {FIELDS['zero']}"
        )


def _check_current(current) -> None:
    if (
        not isinstance(current, list)
        or len(current) != N
        or any(type(c) is not int or not CURRENT_MIN <= c <= CURRENT_MAX for c in current)
    ):
        raise CalibrationError(
            f"current_ma {current!r}: want {N} whole mA (one per leg) within {CURRENT_MIN}-{CURRENT_MAX}, or leave it out for {CURRENT_DEFAULT}"
        )


def _check_meta(meta) -> None:
    if not isinstance(meta, dict):
        raise CalibrationError("meta: want an object (or leave it out)")
    fw = meta.get("fw")
    if fw is not None:
        try:
            ok = isinstance(fw, str) or is_int(fw)
            ok = ok and 0 <= (int(fw, 16) if isinstance(fw, str) else fw) <= 0xFFFFFFFF
        except ValueError:
            ok = False
        if not ok:
            raise CalibrationError(f"meta.fw {fw!r}: want the firmware hash as an int below 2**32 or a hex string")
