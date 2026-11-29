"""The calibration verbs that act on a running machine (docs/unify-plan/12 §3, type `calrun`), for either rig: `calrun.trim` (crank-level),
`calrun.current` (both), `calrun.zero.apply` (both: the only caller of host/rezero.py's rezero, 06 G4). Run on the rig's lock (host/rigengine.py (LegsLoop: gone; the runner ticks it)).

Every write goes through host/calstore.py (CalStore.update: under its lock, guarded by the rev the page read). A file that is not there is
never created by a verb on an emulator (its default path is the real machine's file): `_no_file`."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np

from host import calhist, calsign, rezero, wire
from host import calib as _calib
from host.calib import CalibrationError
from host.calstore import CalStore, Conflict
from host.refused import Refused
from host.rigdata import TRIM_PEAK
from host.rigmap import to_crank
from host.rigengine import Engine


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


def zero_apply(eng: Engine, legs: list[int], truth_deg: list[float] | None, expect_rev: int | None, keep_fraction: bool = False,
               source: str = "manual") -> str:
    """calrun.zero.apply{source:"manual"}: make `legs` read `truth_deg` (theta, deg; the page's operator measured them). Refused unless the
    machine is off or stopped and the file's rev is `expect_rev`. The only route to host/rezero.py's rezero.
    source "landing": the operator confirms the machine stands where it reads (no leg a whole turn off): the reads are the truth and stay
    as they read (nothing moves; the whole turns go into the G474's counter, as every rezero does), and the reference is seeded (the first
    one, or one lost; host/lastpose.py seed)."""
    s = eng.s
    st = eng.m.status()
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
        raise Refused("zero.apply: truth_deg (six theta values, deg) is needed for source manual")
    else:
        truth = np.radians(to_crank("crank", truth_deg))
    try:
        out = rezero.rezero(s, truth, legs, keep_fraction=keep_fraction, lock_timeout=0.05)
    except Conflict as e:
        raise _conflict(e) from e
    eng.zero = np.degrees(s.calib.zero_error)
    eng.log(f"zero.apply source={source}: legs {legs}")
    return f"zeroed {legs}: turns {out['turns']}"


ZERO_SOURCES = ("manual", "skip", "landing")  # calrun.zero.apply's sources: manual (P1.7); skip (06 P3.7: host/skipapply.py); landing (the reads confirmed); board: P3.2 (12 §3.5)


# ---- P3.5a: the calibration verbs (12 §3.5): reads free, writes lease + drives. Dispatch from realcmd.run (kind "cal" or "calrun") ----
SIGN_STATEMENT = "wiring checked"  # the statement a sign-off is made with (the GUI's line; 06 P3.5)


def _store() -> CalStore:
    return CalStore(_calib.default_path())


def _json(x: object) -> object:
    """A value the page can read: tuples and paths as lists and strings; numbers as they are."""
    if isinstance(x, dict):
        return {str(k): _json(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_json(v) for v in x]
    if isinstance(x, Path):
        return str(x)
    return x


def status() -> dict:
    """cal.status: the file's rev, its sign-off verdict (calsign.verdict: the code and its words), the host keys a trim or re-zero moves, and
    what is pending. A read of the last whole write."""
    store = _store()
    doc = store.read()
    v = calsign.verdict(doc)
    return {"path": str(_calib.default_path()), "rev": doc.get("rev"), "sign": {"ok": v.ok, "code": v.code, "msg": v.msg, "warnings": list(v.warnings)},
            "legmap": doc.get("legmap"), "sign_keys": doc.get("sign"), "zero": doc.get("zero"), "turns": doc.get("turns"),
            "current_ma": doc.get("current_ma"), "trim_pending": doc.get("trim_pending"), "pending": doc.get("pending"),
            "history": len(store.history())}


def history(limit: int = 50) -> list[dict]:
    """cal.history: the newest `limit` revs (at most 200), oldest first: rev, time, actor, reason, the keys it changed."""
    if not 1 <= limit <= 200:
        raise ValueError("cal history: limit 1..200")
    return [{"rev": e.rev, "at": e.at, "actor": e.actor, "reason": e.reason, "keys": list(e.keys)} for e in _store().history()[-limit:]]


def diff(a: int, b: int) -> dict:
    """cal.diff: each key that differs between revs a and b, as [a's value, b's value]."""
    return {k: list(v) for k, v in _store().diff(a, b).items()}


def signoff(page, msg: dict) -> object:
    """calrun.signoff (the playground only: gui_only): calsign.signoff with the statement "wiring checked", by the page. Refused unless the
    rev is the one the operator was shown (expect_rev) and the basis is one calsign knows."""
    if msg.get("statement") != SIGN_STATEMENT:
        raise ValueError(f"signoff: statement must be {SIGN_STATEMENT!r}")
    try:
        rec = calsign.signoff(_store(), f"page#{page}", str(msg.get("basis", "")), SIGN_STATEMENT, expect_rev=int(msg["expect_rev"]))
    except (CalibrationError, Conflict) as e:
        raise ValueError(str(e)) from e
    return _json(rec)


def restore(live, msg: dict) -> dict:
    """calrun.restore: the file as it was at `rev`, as a new rev. Only while the machine is off, and at the rev the page saw."""
    if live.session.machine.status().state != "off":
        raise ValueError("restore: the machine is not off (the calibration is written only with the drives off)")
    store = _store()
    if int(msg["expect_rev"]) != store.rev():
        raise ValueError(f"calibration rev {store.rev()}, the page has {msg['expect_rev']}: reload")
    try:
        doc = store.restore(int(msg["rev"]), "cal:restore", f"restore rev {msg['rev']}")
    except (Conflict, KeyError) as e:
        raise ValueError(str(e)) from e
    return {"rev": doc.get("rev")}


def next_step(whole: bool = False) -> object:
    """cal.next (06 P3.5a): the bring-up's next step (ident/steps.next_info), or with `whole` the whole list (steps.step_list: the page's
    runbook reads it). Over the file the host reads, as the bring-up reads it (its own view; the kind is the file's). A file that is not a
    bring-up calibration is a refusal."""
    from ident.calfile import CalFile  # noqa: PLC0415 (the bring-up's view of the file: loaded when a page asks for it)
    from ident.steps import next_info, step_list  # noqa: PLC0415
    doc = _store().read() or {}
    f = CalFile(_calib.default_path(), kind=doc.get("kind", "real"))
    return step_list(f) if whole else next_info(f)


def read(msg: dict) -> object:
    """The cal.* reads (free, any page, the real machine, the emulator and the simulation: the same file). A refusal is raised."""
    action = msg.get("action")
    if action == "status":
        return status()
    if action == "next":
        return next_step(whole=msg.get("all") is True)
    if action == "history":
        return history(int(msg.get("limit", 50)))
    if action == "diff":
        return diff(int(msg["a"]), int(msg["b"]))
    if action == "job":
        from host import caljobs  # noqa: PLC0415 (the calibration jobs: their own module)
        return caljobs.job_view()
    raise ValueError(f"cal: no action {action!r}")


def run(live, page, msg: dict) -> None:
    """realcmd's `cal` and `calrun` branch: one verb, its answer to the page (`type` as the verb's, `ok`, `data`); a refusal is raised."""
    kind, action, data = msg["type"], msg.get("action"), None
    if kind == "cal":
        data = read(msg)
    elif action == "lens.record":
        from host import caljobs  # noqa: PLC0415 (camd's calibration requests: the lens record)
        data = caljobs.lens_record(msg)
    elif action == "fit":
        from host import caljobs  # noqa: PLC0415
        data = caljobs.fit(str(msg["step"]), str(msg["recs"]))
    elif action == "step.run":
        from host import caljobs  # noqa: PLC0415 (a bring-up step's analysis, as a job: caljobs.step_run)
        data = caljobs.step_run(str(msg["step"]), str(msg["name"]))
    elif action == "signoff":
        data = signoff(page, msg)
    elif action == "restore":
        data = restore(live, msg)
    elif action in ("zero.apply", "trim", "current"):
        from host import calcrank  # noqa: PLC0415 (the crank-level writes: their own module, 06 P3.7)
        data = calcrank.write(live, action, msg)
    elif action == "board.record":
        from host import boardrec  # noqa: PLC0415 (the board record: its own module, loaded when one is asked for)
        data = boardrec.start(live, msg)
    elif action == "record":
        from host import calrecord  # noqa: PLC0415 (the bring-up's recordings, 13 §A10: loaded when one is asked for)
        data = calrecord.start(live, page, msg)
    elif action == "skip.watch":
        from host import skipmonitor  # noqa: PLC0415 (06 P3.7: the skip monitor's arming; the monitor is the rig's companion)
        data = skipmonitor.verb(live, msg)
    else:
        raise ValueError(f"calrun: no action {action!r}")
    live._out({"type": kind, "action": action, "to": page, "id": msg.get("id"), "ok": True, "data": _json(data)})

