"""`calrun.recalibrate`: the whole recovery of the zeros as one job, from wherever the machine stands to holding at home on camera-verified zeros.

    look      drives stopped where they are (off stays off), the camera's zeros taken there (host/camera/visionzero.py)
    home      away from home: Enable and the move home, at the recovery's speed while only the whole turns are proven
    settle    at home on trusted zeros: Enable, and the rest of the way to the exact home pose
    level     at home: the prepare motion (host/cal/prepfit.py) measures the base's level and checks the six legs; stored through
              `calrun.adopt` when it passes. No stored IMU section, or a silent IMU: not measured, the job still ends done,
              unless the stored level is stale, when it ends `level` saying why (doing it again would change nothing)

`look` and `home` repeat until a look near home trusts the zeros (ROUNDS). It uses the same steps the single verbs do, all of them the one piece of
work its command was admitted as (host/safety/certify.py Work), so any Stop, and the end of the bench hold it was asked for under, ends it where the
machine stands. While it runs, `refusal` keeps every other driving verb out; Release and Motor off end it and go through. Every end is a `result` {ok, code, at, why, slid}: `code` is one of CODES (what a page words), `why` the detail, `slid` the legs whose
zeros it had to turn back by themselves (host/calrun/slipguard.py slid; empty unless done)."""

from __future__ import annotations

from hwc.serve.control.work import Work
from hwc.serve.control import lease as leases
from hwc.serve.control import bench as benchctl
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import numpy as np

from hwc.ops import jsonlog
from host.base import tracking
from host.base.fwcfg import QOK_ALL
from host.base.linkvocab import Unanswered
from host.base.refused import CAL_LATE, PASSING as PASSING_CODES
from hwc.serve.refused import Refused
from host.cal import zerogate
from host.calrun import consistency, slipguard
from host.contract.verbtable import VERBS as verbs
from host.link import stopnote
from host.rules import zeros

from host.served import realmove, realturn
from host.session import powerverb
from host.session.basicmodes import cut
from host.session.ready import NotReady

ROUNDS = 4  # looks: the park pose, home on turns alone, home on a coarse fraction, one lost to a dropped move
TRIES = 3  # calibrations at one pose before the camera is said not to see the plate
LOOK_S = 90.0  # s: one calibration on the vision thread (two stills, each at most trusted.TRIES tries, and the check's)
POWER_S = 15.0  # s: a stop or an enable to show in the board's state
BOOT_S = 15.0  # s for the drives that were booted again to give their angles (a boot takes about 3)
MOVE_S = 180.0  # s past which a move home has not ended (the recovery speed from the park pose takes about 60)
LEVEL_S = 90.0  # s for the level step: its certification walk, the 16 s motion and the recording's hand-over
PASSING_S = max(
    consistency.FRESH_S, zerogate.STALL_HOLD_S
)  # s: a move refused for a passing reason is asked again this long at most (the longest such refusal's own bound: a host stall's hold)
POLL_S = 0.05

CODES = {  # code -> what ended the job, in the fewest words (the CLI's; the page has its own)
    "done": "calibrated, holding at home",
    "stopped": "stopped",
    "no_camera": "camera offline",
    "no_view": "the camera cannot see the plate",
    "no_power": "the motors did not turn on",
    "no_leg": "a leg does not answer",
    "taken": "someone else took control",
    "disconnected": "the machine disconnected",
    "not_settled": "home could not be confirmed",
    "slipped": "a leg slipped",
    "level": "the level could not be measured",
    "failed": "calibration failed",
}
PASSING = ("enabling", "clearing")  # the board's states on the way out of a fault
SELF_BY = {
    "page": None,
    "role": "host",
    "who": "recalibrate",
}  # the job's own power rows in the journal (host/served/jobs.py)
FAULT_OUT = {"tripped": "clear", "drives_off": "release"}  # an Enable a fault refuses -> what lets its drives go first


def lets_go(msg: dict) -> bool:
    """A command that takes the drives' hold away (Release, motors off, the settle before a board reset): never kept waiting, and it ends the job."""
    key = msg.get("type"), msg.get("action")
    return key in (("power", "release"), ("fw", "settle")) or (key == ("power", "motor") and msg.get("state") == "off")


def _slid_tail(slid: dict[int, float]) -> str:
    """The done result's word on a leg that had turned on its motor: the zeros are right again, and what let it turn is not."""
    return "".join(
        f"; motor {leg + 1} (leg {leg}) had slipped {abs(deg):.1f}°: something between its motor and its crank is loose"
        for leg, deg in slid.items()
    )


class _End(Exception):
    def __init__(self, code: str, why: str):
        super().__init__(why)
        self.code = code


class Recalibrate:
    def __init__(self, live):
        self.live = live
        self.running = False
        self.step: str | None = None
        self.result: dict | None = None
        self._lock = threading.Lock()  # start's check and set
        self._page = None
        self._issuer: tuple = (None, None)
        self._by: dict = {
            "page": None,
            "role": "host",
        }  # who asked, as a Move's `by` (host/served/jobs.py), for the journal row of the end
        self._work: Work | None = None  # the command's that started it (RealLive.work)
        self._session: Any = None  # the session the job was started on (host/served/realsession.py Session)
        self._near = False
        self._held_back = ""  # why the last move home did not start
        self._level_note = ""  # why the level step measured nothing (empty: it stored, or has not run)
        self._level_deg: list[float] | None = None  # the stored level (deg), for the done result's why
        self._found: Any = None  # the zeros it began from (rad)

    @property
    def busy(self) -> bool:
        """It uses the machine: it runs, and nothing has ended it yet."""
        return self.running and self._work is not None and self._work.over is None

    def _seen(self) -> bool:
        return self.live.vision is not None and not self.live.vision.emulated

    def view(self) -> dict | None:
        """The frame's `recalibrate`; None: no camera sees this machine, so there is nothing to offer. A failure no later calibration has
        undone is said from the job journal (host/served/jobs.py) too, so a restart does not lose it."""
        if not self._seen():
            return None
        result = self.result
        if result is None and not self.running and (last := self.live.jobs.last_calibration()) is not None:
            result = None if last["result"]["ok"] else last["result"]
        return {"running": self.running, "step": self.step, "result": result}

    def refusal(self, msg: dict, policy, stop: bool) -> str | None:
        """Why this command waits for the job (None: it goes). One that lets the drives go goes, and ends the job. One that only says what the hold does
        next (verbs.unled) goes too: a keeper says it as its hold ends, and the job which that ended may still be at its last step."""
        if not self.running or stop:
            return None
        if lets_go(msg):
            self.cancel(f"{msg['type']} {msg['action']}")
            return None
        if msg.get("type") not in policy.drives or msg.get("state") == "ask" or verbs.unled(msg):
            return None
        return "under_calibration: a recalibration is running: Stop ends it"

    def cancel(self, why: str) -> bool:
        """Ends the job at its next look at this (the drives hold); False: none runs."""
        if not self.running or self._work is None:
            return False
        self._work.end(why)
        return True

    def start(self, page, issuer: tuple, work: Work) -> None:
        live = self.live
        if not self._seen():
            raise ValueError("calrun.recalibrate: this machine has no camera that sees it")
        with self._lock:
            if self.running:
                raise ValueError("calrun.recalibrate: already running")
            if live.session is None:
                raise ValueError("calrun.recalibrate: no machine is connected")
            self.running, self.result, self.step = True, None, "look"
            self._by = leases.by(live, page)
            self._held_back = ""
            self._level_note, self._level_deg = "", None
            self._found = np.array(live.session.calib.zero, float)
            work.page, work.start = None, False  # (the hub's own: no page's leaving ends it, and no `mode idle`)
            self._page, self._issuer, self._work, self._session = page, issuer, work, live.session
        try:
            threading.Thread(target=live.end.guarded(self._run, "recalibrate"), name="recalibrate", daemon=True).start()
        except BaseException:
            self.running = False
            raise

    def _run(self) -> None:
        slid: dict[int, float] = {}
        try:
            with self.live.under(self._work):
                self._recover()
            slid = slipguard.slid(self._found, self._session.calib.zero)
            code, why = "done", CODES["done"] + self._level_tail() + _slid_tail(slid)
        except _End as e:
            code, why = e.code, str(e)
        except Exception as e:  # noqa: BLE001 a refusal or a bug on the way: the job's result, never the session's end
            code, why = self._sorted(e)
        if code != "done" and isinstance(self._session.host.mode, realmove.Go):
            cut(self._session.host, f"recalibrate: {code}: {why}")
            self.live.hold()
        self.result = {
            "ok": code == "done",
            "code": code,
            "at": time.time(),
            "why": why,
            "slid": {str(i): d for i, d in slid.items()},
        }
        self.live.jobs.calibration(self.result, self._by)
        self.step, self.running = None, False
        jsonlog.event(
            logging.getLogger(__name__),
            logging.INFO if code == "done" else logging.WARNING,
            "recalibrated",
            f"recalibrate: {code}: {why}",
        )

    def _sorted(self, e: Exception) -> tuple[str, str]:
        """The code of a step's own refusal: the Stop, the session or the holder that caused it, else `failed`."""
        why = str(e) or type(e).__name__
        try:
            self._check()
        except _End as end:
            return end.code, why
        if self._holder() is not None:
            return "taken", why
        return "failed", why

    # ---- the steps ----
    def _recover(self) -> None:
        for _ in range(ROUNDS):
            self._look()
            if self._trust() is zeros.ZeroTrust.HOME_VERIFIED and self._near:
                break
            self._home()
        else:
            why = f"no trusted look near home in {ROUNDS} rounds"
            raise _End("not_settled", f"{why}; the move home: {self._held_back}" if self._held_back else why)
        self.step = "settle"
        self._enable()
        if not self._at_home():
            outcome = self._outcome(self._move())
            if outcome != "done":  # (its record's word, not the reads': they may be stale while they show home)
                raise _End("not_settled", f"the move home ended {outcome}")
        self._check()
        self._level()
        self.live.idle.taken(self.live.admitted_epoch())

    def _level(self) -> None:
        """The prepare motion at home: play it recorded under this job's Work, fit the level and the legs (host/cal/prepfit.py),
        store through `calrun.adopt`. No IMU section in the store (or no gyro gains in it), ranges never heard, or a silent IMU:
        not measured (`_level_note`), done as before, unless the stored level is stale (`_level_unmeasured`). A slipped leg or
        a fit past the bars ends the job, storing nothing, as does a motion that did not run its own length to `done`. The
        motion's recording is the tape every routine run keeps; the ESP's stream is the daemon's, tapped by that recording."""
        self.step = "level"
        from host.cal import imucal
        from host.calrun import calreads
        from host.served import realscripts
        from host.session.scriptrun import ScriptRun
        from kin.crank import CrankIK

        live, s = self.live, self._session
        store = calreads.store(s)
        doc = store.read()
        if not isinstance(doc.get(imucal.KEY), dict):
            self._level_note = "the store has no IMU section"
            self._level_unmeasured(store, doc)
            return
        cal = imucal.of(doc)
        if cal.kg is None:
            self._level_note = "the stored IMU section has no gyro gains"
            self._level_unmeasured(store, doc)
            return
        p = s.ready()[0]
        ik = CrankIK(p.rig)
        page = self._page if live.lease is not None and live.lease.holder == self._page else None
        loaded, rec, srec = self._level_setup(page)

        self._again(lambda: realscripts.start(live, page, loaded, rec), PASSING_CODES, PASSING_S)
        mode = s.host.mode
        assert isinstance(mode, ScriptRun)
        self._until(lambda: not isinstance(s.host.mode, ScriptRun), LEVEL_S, "failed", "the level motion did not end")
        if rec is None and live.recs.session_rec is not srec:
            raise _End("failed", "the level motion: its session recording ended under it")
        if not mode.over(s.host.t):
            raise _End("failed", f"the level motion was held before its end ({mode.outcome()})")
        if (outcome := mode.outcome()) != "done":
            raise _End("failed", f"the level motion ended {outcome}")
        st = s.machine.status()
        if st.state != "on":
            raise _End("failed", f"the level motion: the machine is {st.state}" + (f": {st.fault}" if st.fault else ""))
        run, events, trim, meta, simulated = self._level_take(mode, rec, srec)
        if (out := self._level_measure(cal, ik, p.home, run, events, trim, meta, simulated)) is None:
            self._level_unmeasured(store, doc)
            return
        from host.served import routinerun

        name = rec.name if rec is not None else routinerun.run_name(loaded.name, taken=live.recs.names())
        self._level_store(store, doc, name, out)

    def _level_unmeasured(self, store, doc) -> None:
        """A step that measured nothing ends `level` when the stored level is stale (Balance stays refused for it, and
        doing the step again changes nothing); no stored level, or one that still stands: done as before."""
        from host.cal import imucal

        if stale := imucal.trim_why(doc, store.history()):
            raise _End("level", f"level not measured: {self._level_note}; {stale}")

    def _level_rows(self, events, meta, simulated):
        """The taken run's IMU samples (stamp, arrive, force, rate), or None (its why in `_level_note`): ranges unheard."""
        from host.sense import imumount as IM
        from host.tapes import imutape

        cfg = IM.parse_cfg(str(meta.get("imu_cfg") or ""))
        if cfg is None and not simulated:
            self._level_note = "the IMU ranges were never heard"
            return None
        rows = imutape.samples([(e["t"], e["seq"], e["text"]) for e in events if e["kind"] == "aux"], cfg or IM.RESET)
        return (
            np.array([r[5] for r in rows], float),
            np.array([r[0] for r in rows], float),
            np.array([r[2] for r in rows], float).reshape(-1, 3),
            np.array([r[3] for r in rows], float).reshape(-1, 3),
        )

    def _level_measure(self, cal, ik, home, run, events, trim, meta, simulated) -> dict | None:
        """The fit from the taken run, or None (its why in `_level_note`): a silent IMU measures nothing;
        a slipped leg or a fit past the bars ends the job storing nothing."""
        from host.cal import prepfit

        if (got_rows := self._level_rows(events, meta, simulated)) is None:
            return None
        got = prepfit.stills(run, *got_rows, ik, trim)
        if got["why"]:
            self._level_note = "; ".join(got["why"])
            return None
        out = prepfit.fit(got, cal.A, cal.ka, cal.kg, ik, home)
        if out.get("slipped"):
            raise _End("slipped", next(w for w in out["why"] if "slipped" in w))
        if out["why"]:
            raise _End("level", "; ".join(out["why"]))
        return out

    def _level_setup(self, page):
        """The motion as a routine to play (its table sampled here, judged at its start like any routine) and its
        recording: its own, unless a session recording that does not give way already taps the run."""
        import numpy as np
        from host.cal import prepfit
        from host.calrun import calroutine
        from host.routines.model import from_offsets
        from host.rules.scriptmath import offsets as script_offsets
        from host.served import realmodes, realrecord, realscripts, realsessionrec, routinerun
        from host.session.posehold import waypoints

        live = self.live
        script = waypoints(prepfit.POSES, [prepfit.MOVE_S] * len(prepfit.POSES), [prepfit.DWELL_S] * len(prepfit.POSES))
        ts = np.arange(0.0, script.duration + 1e-9, 0.01)
        routine = from_offsets(script_offsets(script, ts), 10_000)
        loaded = routinerun.Loaded(
            "prep-level",
            routine.id,
            routine,
            None,
            {"generator": "waypoints", "params": calroutine.holds(prepfit.POSES, prepfit.DWELL_S, prepfit.MOVE_S)},
        )
        _, spec = live.snapshot()
        srec = live.recs.session_rec
        rec = None
        if srec is None or realsessionrec.auto(srec):
            taken = live.recs.names()
            meta = {
                "script": realscripts.ROUTINE,
                "params": loaded.params,
                **loaded.meta,
                "machine": str(spec),
                **leases.owner_meta(live, page),
            }
            rec = realrecord.ServedRecording(
                routinerun.run_name(loaded.name, taken=taken),
                f"{spec} machine: {loaded.script().label}",
                meta,
                taken=taken,
            )
            realmodes.refuse_second_tap(live, rec)
        return loaded, rec, srec

    def _level_take(self, mode, rec, srec):
        """The motion's run and its aux events: the run's own recording once its tap is handed over, else the session
        recording cut to the motion's span."""
        s = self._session
        if rec is not None:
            self._until(
                lambda: rec._heard is None and rec.ticks() > 0,
                LEVEL_S,
                "failed",
                "the level recording's hand-over did not happen",
            )
            run, _sent, events = rec.kept()
            return run, events, rec.trim, rec.meta, rec.simulated()
        run, _sent, events = srec.snapshot()
        begin, end = mode.t0 + mode.home.T, mode.progress.last or mode.t0 + mode.progress.duration
        return (
            run.between(begin, end),
            [e for e in events if begin <= e["t"] <= end],
            s.host.trim,
            srec.meta,
            srec.simulated(),
        )

    def _level_store(self, store, doc, name: str, out: dict) -> None:
        """The fit's record beside its header (what it was fitted through), adopted by the one writer."""
        self._check()
        import json

        from core import paths
        from host.calrun import caladopt

        d = paths.imu_dir(name)
        d.mkdir(parents=True, exist_ok=True)
        (d / "header.json").write_text(json.dumps({"store": doc}))
        (d / "level.json").write_text(
            json.dumps({k: out[k] for k in ("level_deg", "level_sd_deg", "k", "bias_g", "why")})
        )
        caladopt.adopt(store, "level", name, self._issuer[0], self._issuer[1])
        self._level_deg = [float(x) for x in out["level_deg"]]

    def _level_tail(self) -> str:
        """The done result's word on the level step: stored (its degrees), or not measured (its why)."""
        if self._level_deg is not None:
            x, y = self._level_deg
            return f", level {x:+.2f}° {y:+.2f}°"
        return f", level not measured: {self._level_note}" if self._level_note else ""

    def _look(self) -> None:
        """The drives at rest and the camera's zeros written there; `_near`: whether the stills stood near home."""
        self.step = "look"
        self._rest()
        vc, why = self.live.vision, ""
        for _ in range(TRIES):
            self._until(lambda: not vc.busy, LOOK_S, "failed", "the camera's last job did not end")
            vc.calibrate(*self._issuer, epoch=self.live.admitted_epoch())
            self._until(lambda: not vc.busy, LOOK_S, "failed", "the calibration did not end")
            got = vc.result or {}
            if got.get("ok") and self._trust() is not zeros.ZeroTrust.UNCONFIRMED:
                self._near = bool(got["near"])
                return
            why = str((vc.check or {}).get("msg") if got.get("ok") else got.get("msg"))
        stream = vc.snapshot()["stream"]
        raise _End("no_camera" if stream is None or stream["error"] else "no_view", why)

    def _home(self) -> None:
        """Enable and the move home. How it ended is the next look's to judge: a move refused, or cut short by the camera or a guard, is looked
        at again from where the machine stands."""
        self.step = "home"
        self._enable()
        self._held_back = ""
        try:
            self._move()
        except ValueError as e:
            code, why = self._sorted(e)
            if code != "failed":
                raise _End(code, why) from e
            self._held_back = why
            self._session.log.add("recalibrate_move_refused", why=why)

    # ---- the machine ----
    def _rest(self) -> None:
        s = self._session
        if s.machine.motor_supply() == "off":
            powerverb.motor(self.live, {"state": "on"})
        if s.machine.status().state == "fault":
            self._out_of_fault()
        self._carried_out(lambda state: state not in ("fault", *PASSING), "the fault did not end")
        if s.machine.status().state not in ("off", "stopped"):
            cut(s.host, "recalibrate")
            self.live.hold()
            with stopnote.author(stopnote.HOST):
                s.machine.power("stop")
            self._until(
                lambda: s.machine.status().state in ("off", "stopped"), POWER_S, "failed", "the machine did not stop"
            )
        self._boot_silent()

    def _boot_silent(self) -> None:
        """A leg with no angle (its drive reset, or the supply was off) is let go and booted again, for as long as it is due (host/served/reboots.py)
        and BOOT_S lasts: the camera needs all six. The end without one says what refused it."""
        s = self._session
        if s.machine.qok == QOK_ALL:
            return
        self._check()
        if s.machine.status().state == "stopped":
            s.drive_power("release", by=SELF_BY)
        s.turns.boots.forget()  # (a person asks: also for the legs the wait left to one)
        unanswered: list[str] = []  # why the last try went unanswered

        def attempt() -> None:
            unanswered.clear()
            try:
                s.reprobe()
            except (NotReady, Unanswered) as e:  # (one lost frame: asked again, as a waiting session does)
                if s.machine.status().back is None:
                    raise
                unanswered.append(str(e))

        def reads() -> bool:
            if s.machine.qok == QOK_ALL:
                return True
            # (a waiting session's own looks try its legs; a G474 that reports no drive back counts no try, so it is asked the once)
            if s.waiting is None and s.machine.status().back is not None:
                attempt()
            return False

        attempt()
        self._until(reads, BOOT_S, "no_leg", lambda: "; ".join([self._no_angle(), *unanswered]))

    def _no_angle(self) -> str:
        """The legs that give no angle now, and why where the host knows: the G474 refused the boot, or no whole turn could be named."""
        s = self._session
        silent = [i for i in range(6) if not s.machine.qok >> i & 1]
        said = {**s.turns.boots.refusals(), **s.turns.refused}
        return "; ".join(
            [f"legs {silent} give no angle", *realturn.by_reason(tuple(said[i] for i in silent if i in said))]
        )

    def _out_of_fault(self) -> None:
        """A fault holds power, so it is resumed in place; drives it tripped or dropped are let go instead."""
        s = self._session
        try:
            self._energize("enable")
        except Refused as e:
            if (way := FAULT_OUT.get(e.code or "")) is None:
                raise _End("no_power", str(e)) from e
            if way == "clear":
                self._energize("clear")
            else:
                s.drive_power("release", by=SELF_BY)

    def _carried_out(self, over: Callable[[str], bool], why: str) -> None:
        """Until the board is through with an Enable or a Clear, `over(state)`: a Stop sent into one that switches a leg's drive off and on (firmware/g474/core/fw_power.c
        fw_reenable_legs) leaves that leg off, and the next Enable is refused. A fault it ends in ends the job, in the board's words."""
        left = False  # (the fault the Enable was sent from is still said until the board has taken it)

        def done() -> bool:
            nonlocal left
            st = self._session.machine.status()
            if st.state == "fault" and left:
                raise _End("no_power", st.fault or why)
            left = left or st.state != "fault"
            return over(st.state)

        self._until(done, POWER_S, "no_power", why)

    def _enable(self) -> None:
        s = self._session
        if s.machine.status().state != "on":
            try:
                self._energize("enable")
            except ValueError as e:
                code, why = self._sorted(e)
                raise _End("no_power" if code == "failed" else code, why) from e
        self._carried_out(lambda state: state == "on", "the machine did not come on")
        s.require_on(settle=True)

    def _again(self, attempt: Callable[[], Any], codes, bound_s: float) -> Any:
        """`attempt`'s answer, asked again while it is refused with a code in `codes` (a refusal that passes by itself), at most `bound_s` s: between
        tries `_check` ends the job at once on a Stop or its cancel, as it does everywhere."""
        end = time.monotonic() + bound_s
        while True:
            self._check()
            try:
                return attempt()
            except Refused as e:
                if e.code not in codes or time.monotonic() > end:
                    raise
            time.sleep(POLL_S)

    def _energize(self, action: str) -> None:
        """Enable or Clear, asked again while a just-stopped platform still settles (the board takes neither while it moves) or the daemon has
        yet to confirm the zeros the look wrote (Session.power_rules)."""
        self._again(
            lambda: powerverb.energize_locked(self.live, action, None, self.live.work, by=SELF_BY),
            ("moving", CAL_LATE),
            POWER_S,
        )

    def _move(self) -> str:
        """The move home, made: its job."""
        live, s = self.live, self._session

        def start() -> str | None:
            # (the asking page's lease while it holds it; a page that left leaves the job its own, refused once somebody else has the machine)
            page = self._page if live.lease is not None and live.lease.holder == self._page else None
            return realmove.start(live, page, {"target": s.ready()[0].home.tolist()})

        job = self._again(start, PASSING_CODES, PASSING_S)
        self._until(lambda: not isinstance(s.host.mode, realmove.Go), MOVE_S, "failed", "the move home did not end")
        return job

    def _outcome(self, job: str) -> str:
        """How `job` ended, by its record (host/served/jobs.py): the hold writes it just after the mode goes."""
        record: dict = {}

        def ended() -> bool:
            record.update(self.live.jobs.record(job))
            return record["status"] == "ended"

        self._until(ended, POWER_S, "failed", "the move home's end was not recorded")
        return record["outcome"]

    def _at_home(self) -> bool:
        s = self._session
        with s.runner.lock:
            pose = s.host.measured()
        return bool(tracking.arrived(*tracking.residual(pose, np.asarray(s.ready()[0].home))))

    # ---- what ends it ----
    def _trust(self) -> zeros.ZeroTrust:
        return zeros.trust_of(self._session.machine)

    def _holder(self) -> str | None:
        """Who else has the machine; None: nobody, or the page that asked."""
        lease = self.live.lease
        if lease is not None and lease.holder == self._page:
            return None
        return benchctl.holder(self.live)

    def _check(self) -> None:
        live = self.live
        if live.session is not self._session or live.closed:
            raise _End("disconnected", "the session ended")
        if self._work is not None and (over := self._work.over) is not None:
            raise _End("stopped", over[0])

    def _until(self, done, limit: float, code: str, why: str | Callable[[], str]) -> None:
        end = time.monotonic() + limit
        while True:
            self._check()
            if done():
                self._check()  # (what ended the wait may be what ended the job: the hold that a Stop, or the bench hold's end, puts in)
                return
            if time.monotonic() > end:
                raise _End(code, why if isinstance(why, str) else why())
            time.sleep(POLL_S)
