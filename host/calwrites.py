"""The calibration writes (docs/unify-plan/12 §3.5: `calrun.trim`, `calrun.current`, `calrun.zero.apply`, `calrun.restore`): every one goes
through host/calstore.py (CalStore.update: under its lock, guarded by the rev the page read), and the drives must be where the verb says.
Split from the former calverbs module (#7, 33c92382): the reads are host/calreads.py, the other calrun actions host/calhandlers.py, the dispatch the verb
registry (host/realcmd.py REAL_HANDLERS). The write functions take an Engine (host/rigengine.py) and act on it; `crank_write` is the
crank-level rig's door (its lock, its own checks; the skip source is host/skipapply.py's); on the platform rig zero.apply alone goes through,
to the same rezero (`platform_zero`: the exit from a continuity hold, host/lastpose.py).

A file that is not there is never created by a verb on an emulator (its default path is the real machine's file): `_no_file`.
The bounds of a verb's numbers (|deg| <= 2, the working current's range) are the verb table's (host/verbs.py `check`), not repeated here."""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from host import calhist, rezero, wire
from host import calib as _calib
from host.calreads import store
from host.calstore import CalStore, Conflict
from core.profile import min_jerk
from host.refused import Refused
from host.rigdata import TRIM_PEAK
from host.rigmap import to_crank
from host.rigengine import Engine

MINJERK_PEAK = min_jerk(0.5)[1]  # 1.875: the min-jerk profile's peak speed (du/dτ at τ = ½): a ramp of `dq` lasts `MINJERK_PEAK·|dq|/peak`
ZERO_SOURCES = ("manual", "skip", "landing")  # calrun.zero.apply's sources: manual (P1.7); skip (06 P3.7: host/skipapply.py); landing (the reads confirmed); board: P3.2 (12 §3.5)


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
    if not (0 <= leg < 6 and np.isfinite(deg) and deg != 0):
        raise Refused("trim: a leg (0-5) and a step in degrees (not 0)")
    dq = to_crank("crank", np.full(6, float(deg)))[leg] - to_crank("crank", np.zeros(6))[leg]  # the raw change of +deg in theta: even -deg, odd +deg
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
    eng.ramp = {"c0": eng.c.copy(), "dq": target - eng.c, "T": max(0.3, MINJERK_PEAK * float(np.abs(target - eng.c).max()) / TRIM_PEAK),
                "t0": eng.clock.now(), "legs": [j for j in range(6) if abs(target[j] - eng.c[j]) > 1e-9], "th": None, "trim": True}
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


def zero_apply(eng: Engine, legs: list[int], truth_deg: list[float] | None, expect_rev: int | None, keep_fraction: bool = False,
               source: str = "manual") -> str:
    """calrun.zero.apply{source:"manual"}: make `legs` read `truth_deg` (theta, deg; the page's operator measured them). Refused unless the
    machine is off or stopped and the file's rev is `expect_rev`. The only route to host/rezero.py's rezero.
    source "landing": the operator confirms the machine stands where it reads (no leg a whole turn off): the reads are the truth and stay
    as they read (nothing moves; the whole turns go into the G474's counter, as every rezero does), and the reference is seeded (the first
    one, or one lost; host/lastpose.py seed)."""
    out = _zero(eng.s, legs, None if truth_deg is None else to_crank("crank", truth_deg), expect_rev, keep_fraction, source, 0.05)
    eng.zero = np.degrees(eng.s.calib.zero_error)
    eng.log(f"zero.apply source={source}: legs {legs}")
    return f"zeroed {legs}: turns {out['turns']}"


def platform_zero(live, msg: dict) -> str:
    """calrun.zero.apply on the platform rig (the same checks and the same rezero as the crank-level rig's zero_apply): its truth is the
    model's crank angles (deg), which is what the platform's reads and Calibrate panel say. The only exit from a continuity hold there."""
    if msg.get("source") not in ("manual", "landing"):
        raise ValueError(f"zero.apply: source {msg.get('source')!r} on the platform rig: manual or landing")
    from host.rigverbs import legs_of  # (the legs' vocabulary: 'all', one, a list, a comma string)

    legs = legs_of(msg["legs"])
    rev = msg.get("expect_rev")
    out = _zero(live.session, legs, msg.get("truth_deg"), None if rev is None else int(rev), msg.get("keep_fraction") is True,
                msg["source"], 10.0)  # (the command thread: it may wait for the tick's lock)
    return f"zeroed {legs}: turns {out['turns']}, rev {out['rev']}"


def _zero(s, legs: list[int], truth_deg, expect_rev: int | None, keep_fraction: bool, source: str, lock_timeout: float) -> dict:
    """Both rigs' zero.apply on session `s`: refused unless off or stopped and at the rev the page saw; `truth_deg` crank deg (model)."""
    st = s.machine.status()
    if st.state not in ("off", "stopped"):
        raise Refused(f"the machine is {st.state}: zero it off or stopped")
    if s.calib.rev is None:
        raise _no_file()
    if expect_rev is None and source != "landing":
        raise Refused("zero.apply: expect_rev (the calibration rev the page saw) is needed")
    if expect_rev is not None and expect_rev != s.calib.rev:
        raise Refused(f"calibration rev {s.calib.rev}, the page has {expect_rev}: reload")
    if source == "landing":
        truth, keep_fraction = np.asarray(st.q, float) + s.calib.zero_error, True  # (rezero's own `have`: the reads, as calibrated)
    elif truth_deg is None or len(truth_deg) != 6:
        raise Refused("zero.apply: truth_deg (six crank values, deg) is needed for source manual")
    else:
        truth = np.radians(np.asarray(truth_deg, float))
    try:
        return rezero.rezero(s, truth, legs, keep_fraction=keep_fraction, lock_timeout=lock_timeout)
    except Conflict as e:
        raise _conflict(e) from e


def restore(live, msg: dict) -> dict:
    """calrun.restore: the file as it was at `rev`, as a new rev. Only while the machine is off, and at the rev the page saw."""
    if live.session.machine.status().state != "off":
        raise ValueError("restore: the machine is not off (the calibration is written only with the drives off)")
    s = store()
    if int(msg["expect_rev"]) != s.rev():
        raise ValueError(f"calibration rev {s.rev()}, the page has {msg['expect_rev']}: reload")
    try:
        doc = s.restore(int(msg["rev"]), "cal:restore", f"restore rev {msg['rev']}")
    except (Conflict, KeyError) as e:
        raise ValueError(str(e)) from e
    return {"rev": doc.get("rev")}


def crank_write(live, action: str, msg: dict) -> str:
    """calrun.trim / current / zero.apply on the crank-level rig: through the rig's lock, on its engine (the skip source is
    host/skipapply.py's, behind its own checks; `manual` is the page's measured truth, `landing` the reads the operator confirmed)."""
    from host.rigverbs import legs_of  # the rig's own vocabulary, loaded for the crank-level writes only

    if live.crank is None and action == "zero.apply":
        return platform_zero(live, msg)
    if live.crank is None and action == "trim":
        from host import caltrim  # the platform rig's trim: an increment taken in any state (user 11-30)

        return caltrim.trim(live, int(msg["leg"]), float(msg["deg"]))
    if live.crank is None:
        raise ValueError(f"calrun.{action}: this machine is not a crank-level rig")
    eng = live.crank
    with eng.lock:
        if action == "trim":
            return trim(eng, int(msg["leg"]), float(msg["deg"]))
        if action == "current":
            return current(eng, [float(x) for x in (msg["ma"] if isinstance(msg["ma"], list) else [msg["ma"]] * 6)])
        if msg.get("source") == "skip":
            from host import skipapply  # 06 P3.7: the skip's zero, from the monitor's pending decision

            return skipapply.apply(live, eng, msg)
        if msg.get("source") not in ("manual", "landing"):
            raise ValueError(f"zero.apply: source {msg.get('source')!r}: manual, landing or skip")
        rev = msg.get("expect_rev")
        return zero_apply(eng, legs_of(msg["legs"]), msg.get("truth_deg"), None if rev is None else int(rev),
                          msg.get("keep_fraction") is True, source=msg["source"])
