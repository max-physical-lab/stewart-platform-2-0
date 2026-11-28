"""The calibration verbs that act on a running machine (docs/unify-plan/12 §3, type `calrun`), for either rig: `calrun.trim` (crank-level),
`calrun.current` (both), `calrun.zero.apply` (both: the only caller of host/rezero.py's rezero, 06 G4). Run on the rig's lock (host/crankrig/loop.py).

Every write goes through host/calstore.py (CalStore.update: under its lock, guarded by the rev the page read). A file that is not there is
never created by a verb on an emulator (its default path is the real machine's file): `_no_file`."""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from host import calhist, rezero, wire
from host import calib as _calib
from host.calstore import CalStore, Conflict
from host.crankrig.crankmap import TRIM_PEAK, Refused, th_q
from host.crankrig.engine import Engine


def _write(base: _calib.Calib, actor: str, reason: str, put, guard: tuple[str, ...], geom: dict | None = None) -> dict:
    """`put(doc)` changes the keys `actor` owns, under the store's lock (0.05 s: the tick must not wait). `base.rev` guards `guard` against
    a writer that came since (Conflict). A file that is not there yet is created whole from `base`. -> the file as written."""
    path = _calib.default_path()

    def fn(doc: dict) -> None:
        if not doc:
            doc.update(base.to_json())
        put(doc)

    return CalStore(path, geom, lock_timeout=0.05).update(actor, reason, fn, expect_rev=base.rev, guard=guard, create=not path.exists())


def _adopt(base: _calib.Calib, doc: dict, zero: tuple) -> _calib.Calib:
    """Memory after a write: the file's host keys and rev (a writer the guard did not name may have moved turns). `zero` is given, not read:
    a trim beyond MAX_ZERO runs the trimmed zero while the file keeps its last one in range."""
    return replace(base, legmap=tuple(doc["legmap"]), sign=tuple(doc["sign"]), turns=tuple(doc["turns"]), zero=zero,
                   current_ma=tuple(doc.get("current_ma", base.current_ma)), rev=doc["rev"])


def _save_zero(base: _calib.Calib, zero: tuple, reason: str, geom: dict | None = None) -> _calib.Calib:
    """The trimmed zero (crank rad, all six legs). Within MAX_ZERO it is the file's zero. Beyond it the file keeps its last zero in range and
    `trim_pending` holds all six: a restart only reports it (applying it would enable the machine), and the next re-zero clears it."""
    out = [j for j, z in enumerate(zero) if abs(z) > _calib.MAX_ZERO]
    at = calhist.now()

    def put(doc: dict) -> None:
        if out:
            doc["trim_pending"] = {"zero": list(zero), "legs": out, "at": at, "base_rev": base.rev}
        else:
            doc["zero"] = list(zero)
            doc.pop("trim_pending", None)

    return _adopt(base, _write(base, "host:trim", reason, put, ("zero",), geom), zero)


def _conflict(e: Conflict) -> Refused:
    if e.kind == "locked":
        return Refused("calibration busy: retry")
    return Refused(f"calibration changed on disk by {e.by or 'another writer'}: reload the page")


def _no_file() -> Refused:
    return Refused("no calibration file behind this session (the emulator): trim and current need the real machine")


def trim(eng: Engine, leg: int, deg: float) -> str:
    """Leg `leg`'s theta moves by deg now: its raw command shifts by dq and its zero by -dq, so the theta it is called stays and the leg
    really moves (a min-jerk ramp). The zero is saved at once, whatever its size; memory moves only once the store has taken it."""
    s = eng.s
    if eng.m.status().state != "on" or eng.c is None:
        raise Refused(f"the machine is {eng.m.status().state}: Enable first (the leg moves when you press)")
    if s.calib.rev is None:
        raise _no_file()
    if eng.run_live():
        raise Refused("a run is under way")
    if eng.ramp and not eng.ramp.get("trim"):
        raise Refused("a move is under way")
    if not (0 <= leg < 6 and np.isfinite(deg) and deg != 0 and abs(deg) <= 2):
        raise Refused("trim: a leg (0-5) and a step in degrees (not 0, |deg| <= 2)")
    dq = th_q(leg, deg) - th_q(leg, 0)  # the raw change of +deg in theta: even -deg, odd +deg
    z = eng.zero.copy()
    z[leg] -= dq
    try:
        new = _save_zero(s.calib, tuple(float(x) for x in np.radians(z)), f"trim id{leg + 1} {deg:+g}", getattr(s, "geom", None))
    except Conflict as e:
        raise _conflict(e) from e
    s.calib = eng.m.calib = new
    with s.runner.lock:
        s.host.cal = new.zero_error if np.abs(new.zero_error).max() > 0 else None
    eng.zero = z
    target = (eng.ramp["c0"] + eng.ramp["dq"]) if eng.ramp else eng.c.copy()
    target[leg] += dq
    eng.ramp = {"c0": eng.c.copy(), "dq": target - eng.c, "T": max(0.3, 1.875 * float(np.abs(target - eng.c).max()) / TRIM_PEAK), "t0": eng.clock.now(),
                "legs": [j for j in range(6) if abs(target[j] - eng.c[j]) > 1e-9], "th": None, "trim": True}
    eng.task = f"trim id{leg + 1} {deg:+g}"
    eng.log("trim leg", leg, deg, "raw", round(dq, 3), "zero now", round(float(z[leg]), 3))
    return f"id{leg + 1} {deg:+g}°"


def current(eng: Engine, ma: list[float]) -> str:
    """The drives' working current (calibration `current_ma`, mA, six legs). The G474 takes it in a CONFIG, and a CONFIG only while it is off
    (firmware rule: the wiring is never re-mapped under power), so only then; the Enable after boots the drives with it (RAM only)."""
    s, m = eng.s, eng.m
    st = m.status()
    if st.state != "off":
        raise Refused(f"the machine is {st.state}: the G474 takes a current only while off (release first)")
    if s.calib.rev is None:
        raise _no_file()
    vals = [int(round(x)) for x in ma]
    if len(vals) != 6 or not all(wire.CURRENT_MIN <= x <= wire.CURRENT_MAX for x in vals):
        raise Refused(f"current: six values {wire.CURRENT_MIN}-{wire.CURRENT_MAX} mA")
    try:
        doc = _write(s.calib, "host:current", f"current {vals}", lambda d: d.update(current_ma=list(vals)), ("current_ma",))
    except Conflict as e:
        raise _conflict(e) from e
    new = _adopt(s.calib, doc, s.calib.zero)
    s.calib = m.calib = new
    m.set_calib(new)  # (the supervision sends the CONFIG to the off G474 at once: RealMachine.set_calib)
    eng.task = f"current {vals}"
    eng.log("current", vals)
    return f"current {vals} mA: sent to the off G474; Enable boots the drives with it"


def zero_apply(eng: Engine, legs: list[int], truth_deg: list[float] | None, expect_rev: int, keep_fraction: bool = False) -> str:
    """calrun.zero.apply{source:"manual"}: make `legs` read `truth_deg` (theta, deg; the page's operator measured them). Refused unless the
    machine is off or stopped and the file's rev is `expect_rev`. The only route to host/rezero.py's rezero."""
    s = eng.s
    st = eng.m.status()
    if st.state not in ("off", "stopped"):
        raise Refused(f"the machine is {st.state}: zero it off or stopped")
    if s.calib.rev is None:
        raise _no_file()
    if expect_rev != s.calib.rev:
        raise Refused(f"calibration rev {s.calib.rev}, the page has {expect_rev}: reload")
    if truth_deg is None or len(truth_deg) != 6:
        raise Refused("zero.apply: truth_deg (six theta values, deg) is needed for source manual")
    truth = np.radians([th_q(i, t) for i, t in enumerate(truth_deg)])
    try:
        out = rezero.rezero(s, truth, legs, keep_fraction=keep_fraction, lock_timeout=0.05)
    except Conflict as e:
        raise _conflict(e) from e
    eng.zero = np.degrees(s.calib.zero_error)
    return f"zeroed {legs}: turns {out['turns']}"


ZERO_SOURCES = ("manual",)  # calrun.zero.apply's sources: manual (P1.7); board and skip come with P3.5 (12 §3.5, 10-C5)
