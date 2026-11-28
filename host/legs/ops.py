"""The operator's verbs on an Engine (host/legs/engine.py), run on the control thread between ticks.

    api(eng, verb, args)     the page's POST /api/<verb>: start | pause | resume | stop | enable | release | trim | current -> {"ok", "msg"}
    command(eng, line)       a ctl-file line `<id> <verb> <args>`: enable | release | stop | recover | move <legs..|all> <theta> [peak=N]
                             | zero <legs..|all> <theta> [turn] | quit; its outcome is `eng.done`/`eng.result` for the shell client (`lg`)
    fold_zero(eng, legs)     a zero beyond half a turn becomes a whole turn plus a fraction (called by the engine's tick)"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import numpy as np

from host import calhist, rezero, wire
from host import calib as _calib
from host.calstore import CalStore, Conflict

from . import recover
from ..crankrig.crankmap import MOVE_PEAK_MAX, TH_MAX, TH_MIN, TRIM_PEAK, th_q

if TYPE_CHECKING:
    from .engine import Engine

PEAK = 7.0  # deg/s: the default speed of a `move`


class Quit(Exception):
    """The ctl command `quit`: the daemon ends its loop."""


def fmt(th) -> str:
    return " ".join("%.1f" % x for x in th)


def _legs(words: list[str]) -> list[int]:
    return list(range(6)) if words == ["all"] else [int(x) for x in words]


def api(eng: Engine, verb: str, args: dict) -> dict:
    st = eng.m.status()
    if verb == "start":
        return eng.start_run(args)
    if verb in ("pause", "resume"):
        if not eng.run or eng.run.phase not in ("running", "pausing", "paused"):
            return {"ok": False, "msg": "no run under way"}
        eng.run.want = verb == "resume"
        return {"ok": True, "msg": verb}
    if verb == "release":
        if st.state not in ("on", "stopped", "fault"):
            return {"ok": False, "msg": f"the machine is {st.state}"}
        eng.do_release()
        return {"ok": True, "msg": "releasing: the legs go limp"}
    if verb == "current":
        try:
            return apply_current(eng, float(args["ma"]), list(range(6)) if str(args.get("legs", "all")) == "all" else [int(args["legs"])])
        except (KeyError, ValueError) as e:
            return {"ok": False, "msg": f"current: {e}"}
    if verb == "enable":
        if st.state not in ("off", "stopped"):
            return {"ok": False, "msg": f"the machine is {st.state}"}
        try:
            eng.begin_enable(None)
        except ValueError as e:  # (hold_enable: refused in words the page can show)
            return {"ok": False, "msg": str(e)}
        return {"ok": True, "msg": "enabling: holding where it stands"}
    if verb == "trim":
        try:
            return apply_trim(eng, int(args["leg"]), float(args["delta"]))
        except (KeyError, ValueError) as e:
            return {"ok": False, "msg": f"trim: {e}"}
    if verb == "recover":
        recover.begin(eng, None)
        return {"ok": True, "msg": eng.result if eng.recovering is None else "recovering: reboot the legs without an angle, then release"}
    if verb == "stop":
        eng.do_stop("operator (page)")
        return {"ok": True, "msg": "stopped: braked and holding"}
    return {"ok": False, "msg": f"unknown {verb}"}


def _write(base: _calib.Calib, actor: str, reason: str, put, guard: tuple[str, ...], geom: dict | None = None) -> dict:
    """`put(doc)` changes the keys `actor` owns, through the store under its lock (0.05 s: the tick must not wait). `base.rev` guards `guard`
    against a writer that came since (Conflict). A file that is not there yet is created whole from `base`. `geom`: the session's rig
    geometry, stamped on a host-key write. -> the file as written."""
    path = _calib.default_path()

    def fn(doc: dict) -> None:
        if not doc:
            doc.update(base.to_json())
        put(doc)

    return CalStore(path, geom, lock_timeout=0.05).update(actor, reason, fn, expect_rev=base.rev, guard=guard, create=not path.exists())


def _adopt(base: _calib.Calib, doc: dict, zero: tuple) -> _calib.Calib:
    """Memory after a write: the file's host keys and rev (a writer the guard did not name may have moved turns, and the next CONFIG must
    carry the file's). `zero` is given, not read: a trim beyond MAX_ZERO runs the trimmed zero while the file keeps its last one in range."""
    return replace(base, legmap=tuple(doc["legmap"]), sign=tuple(doc["sign"]), turns=tuple(doc["turns"]), zero=zero,
                   current_ma=tuple(doc.get("current_ma", base.current_ma)), rev=doc["rev"])


def _save_zero(base: _calib.Calib, zero: tuple, reason: str, geom: dict | None = None) -> _calib.Calib:
    """The trimmed zero (crank rad, all six legs). Within MAX_ZERO it is the file's zero. Beyond it the file keeps its last zero in range and
    `trim_pending` holds all six: a restart only reports it (DV6: applying it would enable the machine), and the next re-zero clears it."""
    out = [j for j, z in enumerate(zero) if abs(z) > _calib.MAX_ZERO]
    at = calhist.now()

    def put(doc: dict) -> None:
        if out:
            doc["trim_pending"] = {"zero": list(zero), "legs": out, "at": at, "base_rev": base.rev}
        else:
            doc["zero"] = list(zero)
            doc.pop("trim_pending", None)

    return _adopt(base, _write(base, "host:trim", reason, put, ("zero",), geom), zero)


def _refused(e: Conflict) -> dict:
    """The page's answer to a write the store refused: nothing in memory has moved."""
    if e.kind == "locked":
        return {"ok": False, "msg": "calibration busy: retry"}
    return {"ok": False, "msg": f"calibration changed on disk by {e.by or 'another writer'}: restart the daemon (Release first)"}


def _no_file() -> dict:
    """A session without a loaded file (the emulator's IDENTITY, rev None) must never write: its default path is the real machine's file."""
    return {"ok": False, "msg": "no calibration file behind this session (the emulator): trim and current need the real machine"}


def apply_trim(eng: Engine, i: int, d: float) -> dict:
    """Leg i's '90' moves by d deg of theta, now: its raw command shifts by dq and its zero by -dq, so the theta it is called stays
    and the leg really moves (a min-jerk ramp). The zero is saved at once, whatever its size (host-only: the G474 never sees it);
    memory moves only once the store has taken it."""
    st, s = eng.m.status(), eng.s
    if st.state != "on" or eng.c is None:
        return {"ok": False, "msg": f"the machine is {st.state}: Enable first (the leg moves when you press)"}
    if s.calib.rev is None:
        return _no_file()
    if eng.run_live():
        return {"ok": False, "msg": "a run is under way"}
    if eng.ramp and not eng.ramp.get("trim"):
        return {"ok": False, "msg": "a move is under way"}
    if not (0 <= i < 6 and np.isfinite(d) and d != 0):
        return {"ok": False, "msg": "a leg (0-5) and a step in degrees (not 0)"}
    dq = th_q(i, d) - th_q(i, 0)  # the raw change of +d in theta: even -d, odd +d
    z = eng.zero.copy()
    z[i] -= dq
    try:
        new = _save_zero(s.calib, tuple(float(x) for x in np.radians(z)), f"trim id{i + 1} {d:+g}", getattr(s, "geom", None))
    except Conflict as e:
        return _refused(e)
    s.calib = eng.m.calib = new
    with s.runner.lock:
        s.host.cal = new.zero_error if np.abs(new.zero_error).max() > 0 else None
    eng.zero = z
    target = (eng.ramp["c0"] + eng.ramp["dq"]) if eng.ramp else eng.c.copy()
    target[i] += dq
    eng.ramp = {"c0": eng.c.copy(), "dq": target - eng.c, "T": max(0.3, 1.875 * float(np.abs(target - eng.c).max()) / TRIM_PEAK), "t0": eng.clock.now(),
                "legs": [j for j in range(6) if abs(target[j] - eng.c[j]) > 1e-9], "cid": None, "th": None, "trim": True}
    eng.task = f"trim id{i + 1} {d:+g}"
    eng.log("trim leg", i, d, "raw", round(dq, 3), "zero now", round(float(z[i]), 3))
    return {"ok": True, "msg": f"id{i + 1} {d:+g}°"}


def apply_current(eng: Engine, ma: float, legs: list[int]) -> dict:
    """The drives' working current (calibration `current_ma`, mA). The G474 takes it in a CONFIG, and a CONFIG only while it is off (firmware rule:
    the wiring is never re-mapped under power), so only then; the host resends CONFIG by itself when the G474 holds another. The next Enable
    boots the drives with it (0x83, RAM only). Refused anywhere else: a file that says another current than the G474 holds is a machine the host will not drive."""
    st, s, m = eng.m.status(), eng.s, eng.m
    if st.state != "off":
        return {"ok": False, "msg": f"the machine is {st.state}: the G474 takes a current only while off (Release: the legs go limp), then Enable boots the drives with it"}
    if s.calib.rev is None:
        return _no_file()
    if not (np.isfinite(ma) and wire.CURRENT_MIN <= ma <= wire.CURRENT_MAX and legs and all(0 <= i < 6 for i in legs)):
        return {"ok": False, "msg": f"current {wire.CURRENT_MIN}-{wire.CURRENT_MAX} mA, legs 0-5"}
    cur = list(s.calib.current_ma)
    for i in legs:
        cur[i] = int(round(ma))
    try:
        doc = _write(s.calib, "host:current", f"current {cur}", lambda d: d.update(current_ma=list(cur)), ("current_ma",))
    except Conflict as e:
        return _refused(e)
    new = _adopt(s.calib, doc, s.calib.zero)
    s.calib = m.calib = new
    m.expect, m.cfg_sent = new.config().crc, -1e9  # (the host's supervision sends the CONFIG to the off G474)
    eng.task = f"current {cur}"
    eng.log("current", cur)
    return {"ok": True, "msg": f"current {cur} mA: sent to the off G474; Enable boots the drives with it"}


def fold_zero(eng: Engine, legs: list[int]) -> None:
    """A zero beyond half a turn is a whole turn plus a fraction (the file keeps `turns` and a fraction): Stop (braked, holding), relabel the
    whole turn (ORIGIN: nothing moves, host/rezero.py), save, Enable again in place. The leg is what it was: its theta is the same."""
    s = eng.s
    truth = np.radians([th_q(i, th) for i, th in enumerate(eng.th_now())])
    eng.log("fold zero of legs", legs, "zero", eng.zero[legs].round(2).tolist())
    eng.do_stop("whole turn of the zero")
    try:
        out = rezero.rezero(s, truth, legs, lock_timeout=0.05)
    except Exception as e:
        eng.log("fold failed:", e)
        eng.task = f"fold failed (stopped): {e}"
        return
    eng.zero = np.degrees(s.calib.zero_error)
    eng.log("folded: turns", out["turns"], "zero", eng.zero.round(2).tolist())
    eng.begin_enable(None)


def command(eng: Engine, line: str) -> None:
    cid, verb, *args = line.split()
    st = eng.m.status()
    try:
        if verb == "enable":
            if st.state not in ("off", "stopped"):
                return eng.finish(cid, f"refused: state {st.state}")
            eng.begin_enable(cid)
        elif verb == "release":
            eng.run_end("aborted", "release")  # (the prototype left the run live: it never ended)
            eng.ramp = eng.c = None
            eng.releasing, eng.last_rel, eng.task = (cid, eng.clock.now()), 0.0, "releasing"
        elif verb == "stop":
            eng.do_stop("operator")
            eng.finish(cid, "stopped")
        elif verb == "recover":
            recover.begin(eng, cid)
        elif verb == "move":
            _move(eng, cid, st, args)
        elif verb == "zero":
            _zero(eng, cid, st, args)
        elif verb == "quit":
            raise Quit
        else:
            eng.finish(cid, f"unknown: {verb}")
    except Quit:
        raise
    except Exception as e:
        eng.finish(cid, f"error: {e!r}")


def _move(eng: Engine, cid: str, st, args: list[str]) -> None:
    if st.state != "on" or eng.c is None:
        return eng.finish(cid, f"refused: state {st.state}")
    peak, rest = PEAK, []
    for a in args:
        if a.startswith("peak="):
            peak = float(a[5:])
        else:
            rest.append(a)
    th = float(rest[-1])
    legs = _legs(rest[:-1])
    if not (TH_MIN <= th <= TH_MAX) or not legs or any(not 0 <= i < 6 for i in legs) or not 0 < peak <= MOVE_PEAK_MAX:
        return eng.finish(cid, f"refused: theta {th} legs {legs} peak {peak}")
    dq = np.zeros(6)
    for i in legs:
        dq[i] = th_q(i, th) - eng.zero[i] - eng.c[i]
    T = max(0.5, 1.875 * float(np.abs(dq).max()) / peak)
    eng.ramp = {"c0": eng.c.copy(), "dq": dq, "T": T, "t0": eng.clock.now(), "legs": legs, "cid": cid, "th": th}
    eng.task = f"move {legs} -> {th:g}"
    eng.log("move", legs, "->", th, "raw delta", dq.round(1).tolist(), "T", round(T, 1))


def _zero(eng: Engine, cid: str, st, args: list[str]) -> None:
    keep = args[-1] == "turn"  # `turn`: only the whole turn is set; each leg keeps its calibrated fraction of a turn
    if keep:
        args = args[:-1]
    th = float(args[-1])
    legs = _legs(args[:-1])
    if not (TH_MIN <= th <= TH_MAX) or not legs or any(not 0 <= i < 6 for i in legs):
        return eng.finish(cid, f"refused: theta {th} legs {legs}")
    if st.state == "on":
        eng.do_stop("zero")
    truth = np.radians([th_q(i, th) for i in range(6)])  # (only the named legs are used)
    out = rezero.rezero(eng.s, truth, legs, keep_fraction=keep, lock_timeout=0.05)
    eng.zero = np.degrees(eng.s.calib.zero_error)
    eng.finish(cid, f"zeroed {legs} at {th:g}: turns {out['turns']} zero_deg {({i: round(float(np.degrees(z)), 2) for i, z in out['zero'].items()})}")
