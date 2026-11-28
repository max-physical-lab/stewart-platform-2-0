"""The real machine's calibration file: what the host must know before it drives hardware.

One JSON file, written by the bring-up flow (docs/bringup.md §1-2; the orchestrator, ident/), read here.
The host refuses to start the real machine without it (host/machsel.py): a wrong leg map or sign drives
the wrong leg or the right one the wrong way, and a wrong turn count swings a crank 22.5° (§1.1).

    {"version": 1,
     "legmap": [1, 2, 3, 4, 5, 6],        # legmap[i]: the CAN address (1-6) of leg i      (§1: ident/legmap.py)
     "sign":   [1, -1, 1, -1, 1, -1],     # sign[i]: +1 if +q (crank rad, web/kin) turns leg i's motor forward, else -1
     "turns":  [0, 0, 0, 0, 0, 0],        # turns[i]: the whole crank turns (2π/N each) leg i's boot residue is off (§1.1: ident/turns.py)
     "zero":   [0.0, 0.0, 0.0, 0.0, 0.0, 0.0],   # zero[i]: leg i's encoder zero error, crank rad (§2: ident/homing.py -> Host.cal)
     "current_ma": [3000, 3000, 3000, 3000, 3000, 3000],  # optional, default 3000: leg i's drive working current, mA (100-3000)
     "meta":   {...}}                     # optional: who/when/how it was measured. Read: `placeholder`, `fw` (the firmware hash
                                          # the G474 must report: an int or "0x…"; another is refused). `signed_off` is read only
                                          # in a flat file (no store sections): the sign-off of a store file is host/calsign.py

`legmap`, `sign`, `turns` and `current_ma` go to the G474 in a CONFIG frame at every connect (host/wire.py: the firmware
applies them; it reports the CRC it holds, and the host refuses to drive a G474 that holds another); `zero`
is the host's own (Host.cal). A leg that reads wrong by whole turns (moved while the G474 was off, or calibrated by eye) is re-zeroed live,
in any state, by host/rezero.py (ORIGIN: nothing moves; it saves `turns` and `zero`). To change the working current: edit `current_ma`, Release the machine (off), reconnect:
the host sends the new CONFIG to the off G474, whose boot provisions every drive again (0x83, RAM only: each drive's
flash is never written, so a drive power-cycled on its own comes back at the flash value until the G474 boots it). Where it lives: SP2_CALIBRATION, else design/out/calibration.json.
`real:` refuses a file without a sign-off that holds for its wiring (host/calsign.py `verdict`: a store file needs `signoff`, bound to the
legmap and signs it was made for; a flat file needs `meta.signed_off`, the placeholder and identity included): `require_signed`.
`save`/`write_host` write through host/calstore.py (one writer: read, change their keys, write back under a lock, as a new rev with a snapshot).
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np

from . import paths
from .wire import CURRENT_DEFAULT, CURRENT_MAX, CURRENT_MIN, ConfigCmd
from .wiremsg import N
VERSION = 1
RATIO = 16  # the gearbox (rig.json gearbox.ratio; tests/test_calib.py checks it)
TURN = 2 * math.pi / RATIO  # one motor turn, in crank rad: the unit of `turns`
PATH = Path(__file__).resolve().parent.parent / "design" / "out" / "calibration.json"
MAX_TURNS = 40  # |turns| beyond this is not a crank (the full space spans -6.2..+3.8 turns of 22.5°)
MAX_ZERO = 0.2  # rad: a zero error beyond 11° of crank is a wrong turn, not a zero (§1.1: half a turn is 11.25°)
FIELDS = {  # field -> (the bring-up step that makes it)
    "legmap": "docs/bringup.md §1 (CAN address <-> leg: ident/legmap.py, signed off by the user against the wiring)",
    "sign": "docs/bringup.md §1 (which way +q turns each leg: ident/legmap.py)",
    "turns": "docs/bringup.md §1.1 (which motor turn each crank is on: ident/turns.py)",
    "zero": "docs/bringup.md §2 (the encoders' zero error: ident/homing.py, ident/calibrate.py)",
}


class CalibrationError(ValueError):
    """A calibration that is missing or does not validate; the message names the bring-up step to run."""


@dataclass(frozen=True)
class Calib:
    legmap: tuple
    sign: tuple
    turns: tuple
    zero: tuple
    meta: dict = field(default_factory=dict)
    current_ma: tuple = (CURRENT_DEFAULT,) * N
    rev: int | None = field(default=None, compare=False)  # the file's rev this was read at (None: built in code, never loaded; host/calstore.py)
    gate: dict = field(default_factory=dict, compare=False)  # the sign-off verdict (host/calsign.py, P0.4); empty until then

    def config(self, seq: int = 0) -> ConfigCmd:
        return ConfigCmd(seq, self.legmap, self.sign, self.turns, self.current_ma)

    @property
    def zero_error(self) -> np.ndarray:
        return np.array(self.zero, float)

    @property
    def expected_fw(self) -> int | None:
        """The firmware hash the G474 must report (meta.fw), or None: then the host only logs it."""
        fw = self.meta.get("fw")
        return None if fw is None else int(fw, 16) if isinstance(fw, str) else fw

    @property
    def is_identity(self) -> bool:
        return (self.legmap, self.sign, self.turns) == (IDENTITY_MAP, (1,) * N, (0,) * N) and not any(self.zero)

    def to_json(self) -> dict:
        return {"version": VERSION, "legmap": list(self.legmap), "sign": list(self.sign), "turns": list(self.turns),
                "zero": list(self.zero), "current_ma": list(self.current_ma), "meta": self.meta}


IDENTITY_MAP = tuple(range(1, N + 1))
IDENTITY = Calib(tuple(range(1, N + 1)), (1,) * N, (0,) * N, (0.0,) * N, {"note": "the emulator's wiring (identity)"})


def validate(raw) -> Calib:
    """The calibration in `raw` (a parsed JSON value), or CalibrationError naming what is wrong and the step that fixes it."""
    if not isinstance(raw, dict):
        raise CalibrationError(f"a calibration is a JSON object, not {type(raw).__name__}")
    if raw.get("version") != VERSION:
        raise CalibrationError(f"version {raw.get('version')!r}: this host reads version {VERSION}")
    for name, step in FIELDS.items():
        v = raw.get(name)
        if not isinstance(v, list) or len(v) != N:
            raise CalibrationError(f"{name}: want a list of {N} (one per leg), got {v!r}. Made by {step}")
    legmap, sign, turns, zero = (raw[k] for k in ("legmap", "sign", "turns", "zero"))
    if any(type(a) is not int for a in legmap) or sorted(legmap) != list(range(1, N + 1)):
        raise CalibrationError(f"legmap {legmap!r}: want each CAN address 1-{N} once (a permutation). Made by {FIELDS['legmap']}")
    if any(s not in (1, -1) or type(s) is not int for s in sign):
        raise CalibrationError(f"sign {sign!r}: want +1 or -1 per leg. Made by {FIELDS['sign']}")
    if any(type(k) is not int or abs(k) > MAX_TURNS for k in turns):
        raise CalibrationError(f"turns {turns!r}: want whole numbers within ±{MAX_TURNS}. Made by {FIELDS['turns']}")
    if any(isinstance(z, bool) or not isinstance(z, (int, float)) or not math.isfinite(z) or abs(z) > MAX_ZERO for z in zero):
        raise CalibrationError(f"zero {zero!r}: want finite crank rad within ±{MAX_ZERO} (a larger one is a wrong turn count). "
                               f"Made by {FIELDS['zero']}")
    current = raw.get("current_ma", [CURRENT_DEFAULT] * N)
    if (not isinstance(current, list) or len(current) != N
            or any(type(c) is not int or not CURRENT_MIN <= c <= CURRENT_MAX for c in current)):
        raise CalibrationError(f"current_ma {current!r}: want {N} whole mA (one per leg) within {CURRENT_MIN}-{CURRENT_MAX}, or leave it out "
                               f"for {CURRENT_DEFAULT}")
    meta = raw.get("meta", {})
    if not isinstance(meta, dict):
        raise CalibrationError("meta: want an object (or leave it out)")
    fw = meta.get("fw")
    if fw is not None:
        try:
            ok = isinstance(fw, str) or (isinstance(fw, int) and not isinstance(fw, bool))
            ok = ok and 0 <= (int(fw, 16) if isinstance(fw, str) else fw) <= 0xFFFFFFFF
        except ValueError:
            ok = False
        if not ok:
            raise CalibrationError(f"meta.fw {fw!r}: want the firmware hash as an int below 2**32 or a hex string")
    from . import calsign  # noqa: PLC0415 (calsign reads the store; this module is read by it)
    gate = asdict(calsign.verdict(raw))
    return Calib(tuple(legmap), tuple(sign), tuple(turns), tuple(float(z) for z in zero), meta, tuple(current), raw.get("rev"), gate)


def require_signed(calib: Calib) -> Calib:
    """`calib` for the real machine. A loaded calibration carries its sign-off verdict (`gate`, host/calsign.py): refused unless it is ok.
    A calibration built in code has none: then a placeholder or the identity (nothing measured) needs `meta.signed_off` true."""
    if calib.gate:
        if not calib.gate["ok"]:
            raise CalibrationError(calib.gate["msg"])
        return calib
    if (calib.meta.get("placeholder") or calib.is_identity) and calib.meta.get("signed_off") is not True:
        what = "a placeholder" if calib.meta.get("placeholder") else "the identity wiring (legmap 1-6, sign +1, no turns, no zero error)"
        raise CalibrationError(f"this calibration is {what}: nothing was measured. A wrong map drives the wrong leg or the right one "
                               f"the wrong way. Run the bring-up flow ({FIELDS['legmap']}), or, if you have checked it against the wiring "
                               '(or nothing is attached), set "signed_off": true in its meta')
    return calib


def default_path() -> Path:
    return paths.calibration_path()


def load(path: str | Path | None = None, *, data: bytes | None = None) -> Calib:
    """The calibration at `path` (default: default_path()); CalibrationError if there is none or it does not validate. `data`: the file's
    bytes when the caller has read them already (the gate checks the geometry stamp on the same read, not a second one)."""
    path = Path(path) if path else default_path()
    if not path.is_file():
        steps = "\n".join(f"  - {k}: {v}" for k, v in FIELDS.items())
        raise CalibrationError(f"no calibration at {path}. The real machine is not driven without one: run the bring-up flow "
                               f"that writes it (its steps, in order):\n{steps}")
    try:
        blob = path.read_bytes() if data is None else data
        raw = json.loads(blob.decode("utf-8"))
    except (OSError, ValueError) as e:
        raise CalibrationError(f"{path}: cannot be read ({e})") from e
    try:
        c = validate(raw)
    except CalibrationError as e:
        raise CalibrationError(f"{path}: {e}") from e
    from . import calsign  # noqa: PLC0415 (calsign reads the store; this module is read by it)
    c = replace(c, gate=asdict(calsign.file_verdict(path, blob, raw)))  # (the file's own history decides, not only its content)
    return c if c.rev is not None else replace(c, rev=0)  # (a file no store has written: rev 0)


def write_host(calib: Calib, keys: tuple[str, ...], actor: str, reason: str, path: str | Path | None = None, *, lock_timeout: float = 10.0,
               geom: dict | None = None) -> Calib:
    """Write `keys` of `calib` (validated first) through the store: every other section of the file stays as it is. Conflict if another writer
    changed one of the host keys since `calib` was loaded (calib.rev); a file that is not there yet is created whole. `geom`: the rig's
    geometry (host/calsign.py geom_of) the numbers are made for; the store stamps it on a host write. -> calib at its new rev."""
    from .calstore import HOST_KEYS, CalStore  # noqa: PLC0415 (calstore imports this module lazily too)
    validate(calib.to_json())
    path = Path(path) if path else default_path()
    mine = calib.to_json()

    def fn(doc: dict) -> None:
        doc.update({k: mine[k] for k in (mine if not doc else keys)})  # (no file yet: all of it, N2)

    doc = CalStore(path, geom, lock_timeout=lock_timeout).update(actor, reason, fn, expect_rev=calib.rev, create=not path.exists(),
                                                          guard=tuple(k for k in keys if k in HOST_KEYS))
    return replace(calib, rev=doc["rev"])


def save(calib: Calib, path: str | Path | None = None) -> Path:
    """Write the host's keys of `calib` (for tests and tools; the host's own writers name their keys: write_host)."""
    from .calstore import HOST_KEYS  # noqa: PLC0415
    write_host(calib, (*HOST_KEYS, "meta"), "host:save", "save", path)
    return Path(path) if path else default_path()
