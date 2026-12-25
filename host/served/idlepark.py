"""The end of work on the served machine (user, 2026-12-14): it holds where it is, and when nothing has used it for a while it parks (host/served/realpark.py:
the certified way to PARK_POSE, every leg's theta 79.8 deg, then the drives released). A run's end, a page's leaving and a bench hold let go all end in the hold;
none of them releases. This is the one owner of that end; a measurement or a current change that needs the drives off releases for itself.

The wait is PARK_AFTER s, or what `park --after S` said, for as long as the machine stays with who had it then (host/session/leasing.py turn: nobody new
takes it, no Stop comes) and until it is parked or its drives are off. It is counted while the drives are on, the host holds with nothing under way and nobody has the machine (no hold on the bench, none whose end is still to be judged, no live lease: host/session/leasing.py holder, watch_hold); any motion or holder
starts it anew, and the idle park's own move stops where it is when someone takes the machine (`park --after` takes no
lease: the verb table's `unled`). A script paused and at rest counts as such a hold, for its end does
not come by itself: any page may resume it until the wait is over, then it is held and parked.

A hold the keeper lets go (host/client/keeper.py: on every way out it can run, an end, an error, a TERM) is wound down at once: it says `park --after 0` and this
one owner applies its checks, so an answer that is no is `park.why_not` (the keeper prints it). A hold that merely ran out (kill -9, a crash, the TTL) is not an
end of work but a fault (#953): see the pin below.

The hold is pinned (not parked by itself; frame `park.why_not`) after a Stop that left the drives on, after a bench hold ran out with its holder gone (#953: a
fault; until the next bench hold is taken, #1171), once a park was refused for what does not pass by itself (what does: `_passes`; then the wait is counted anew), and after a move that did not end done (host/served/realmove.py ended): until a motion, `power enable` or the drives off. The pin and the bench hold last seen are a file in the hub's state
directory, so a hub restart keeps them; `park --after` does not lift a pin. A simulated machine's hub has a file of
its own (realsession.own_file), so on one state directory it neither reads nor lifts the real machine's pin. Nothing parks with the pose unknown or a guard tripped. A fault holds power: the
machine is not `on` then, nothing is counted, and `park.why_not` says the fault (a Stop with the drives on likewise: `power enable` takes it again)."""

from __future__ import annotations

import json
import threading
import time
from functools import partial
from pathlib import Path

from core import durable
from host.base.refused import PASSING, Refused
from host.safety.certify import Work
from host.session import leasing
from host.session.host import Hold
from host.session.scriptrun import ScriptRun
from . import realmove, realpark, realsession
from .realscripts import CertifyTimeout

FILE = "idlepark"  # the record of {pinned, hold}: its stem in the hub's state directory, named per machine by realsession.own_file
# s. How long a hold waits is a choice about use, not a thermal limit: a plain hold draws very little and motion hardly warms anything, the supply peaking
# around 20 W (the user's observation, 2026-12-14). The estimate agrees: in SR_vFOC the current follows the load (the set 3 A is only its cap), and gravity at
# home (0.30 N·m a crank) plus the gearbox's friction (<= 0.35) is <= 0.21 A a motor, 0.43 W of copper loss for six. No drive's current or temperature is
# logged (no CAN read for either, no sensor on the G474). `park --after` says another wait.
PARK_AFTER = 600.0
STOPPED = "held after a Stop: `park` parks it, `power enable` takes it again"
LEFT_PAUSED = "a script stood paused with nobody at it: the idle park winds it down"
ENDING = "a hold on the bench has just ended"


def _passes(e: Exception) -> bool:
    """Whether what refused a park passes by itself (host/base/refused.py PASSING), or the certify worker was stuck (it is restarted)."""
    return isinstance(e, CertifyTimeout) or (isinstance(e, Refused) and e.code in PASSING)


def _paused(mode) -> bool:
    return isinstance(mode, ScriptRun) and mode.standing


class IdlePark:
    def __init__(self, live):
        self.live = live
        self.since: float | None = None  # when the wait under way began (monotonic); None: in use, or off
        self._said: tuple[float, tuple] | None = (
            None  # `park --after`: the wait's length, and whose turn it was said in
        )
        self.pinned: str | None = None  # why this hold is not to be parked by itself
        self.moved: dict | None = (
            None  # how the last certified move ended (host/served/realmove.py ended): the frames' `moved`
        )
        self.hold_id: str | None = (
            None  # the bench hold last seen live (leasing.watch_hold): one that ends unsaid is a fault, across a restart too
        )
        self.waits_for: str | None = None  # who has the machine, as of the last pass
        self.unfit: str | None = (
            None  # why the drives are not to be wound down: a fault, or a Stop that left them on (as of the last pass)
        )
        self._stops = 0  # the Stop count already answered for: a later one pins the hold
        self._busy = False
        self._path = Path(realsession.own_file(FILE, live.spec.kind == "emu"))
        self.worker: threading.Thread | None = None
        self._load()
        self._written = (self.pinned, self.hold_id)

    def _load(self) -> None:
        try:
            doc = json.loads(self._path.read_text())
            self.pinned, self.hold_id = doc["pinned"], doc["hold"]
        except FileNotFoundError:
            return
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
        ) as e:  # (unknown is not free: held until a motion or `power enable` says otherwise)
            self.pinned = f"the park record cannot be read ({type(e).__name__}): `park` parks it"

    def save(self) -> None:
        """The record written when it changed. Never under the runner's lock: the tick waits on that."""
        now = (self.pinned, self.hold_id)
        if now == self._written:
            return
        self._written = now  # (a write that fails is told once, not on every pass; raised, it would have the watchdog hold each time)
        try:
            durable.replace_file(self._path, json.dumps({"pinned": now[0], "hold": now[1]}).encode())
        except OSError as e:
            self.live.snapshot()[0].log.add("park_record_unwritten", why=str(e))

    def say(self, after: float) -> None:
        """`park --after S`: S s from now, or from the end of what runs. It says the wait only: a pinned hold stays pinned."""
        self._said = after, leasing.turn(self.live)
        if self.since is not None:
            self.since = time.monotonic()

    @property
    def after(self) -> float | None:
        """What `park --after` said, while the machine is still with who had it then."""
        return self._said[0] if self._said is not None and self._said[1] == leasing.turn(self.live) else None

    def pin(self, why: str) -> None:
        self.pinned = why
        self.save()

    def lift(self, why: str) -> None:
        """The pin `why` is no longer what holds the machine (a new bench hold after one that ran out: its holder ends the work, #1171); any other stays."""
        if self.pinned == why:
            self.pinned = None
            self.save()

    def saw_hold(self, hold_id: str | None) -> None:
        self.hold_id = hold_id
        self.save()

    def taken(self, epoch: int) -> None:
        """`power enable`, admitted at Stop count `epoch`: the machine is taken again by hand, and nothing before it pins the hold. Said by the verb: the
        watchdog's passes are 50 ms apart and a `power stop`, `power enable` pair can fall between two."""
        self._stops, self.pinned = epoch, None
        self.save()

    def _wait(self) -> float:
        return PARK_AFTER if (after := self.after) is None else after

    def _why_not(self, s) -> str | None:
        if self.pinned:
            return self.pinned
        if s.host.lost:
            return f"the pose is unknown: {s.host.lost}"
        if s.runner.tripped:
            return f"a guard tripped: {s.runner.tripped}"
        return None

    @staticmethod
    def _unfit(power: str, fault: str | None) -> str | None:
        """Why drives that are not simply `on` are held, not wound down: a fault holds power at the measured pose until it is fixed (#953), and a Stop
        leaves them on where it braked. Drives that are off (parked, released) or not yet read have nothing to say."""
        if fault or power == "fault":
            return f"the machine is faulted ({fault or 'no reason given'}): it holds power where it stands until the fault is fixed"
        if power == "stopped":
            return "stopped with the drives on: they hold where the Stop braked; `power enable` takes the machine again"
        return None

    def view(self, s) -> dict | None:
        """The frame's `park`: {in_s, after_s} of a hold that is waiting, {waits_for, after_s} of one somebody has, {why_not} of one that is not to be
        parked (a fault or a Stop with the drives on too: they hold power), {after_s} said for the next; None: nothing."""
        if self.unfit:
            return {"why_not": self.unfit}
        if self.since is None and self.waits_for is None:
            return None if (after := self.after) is None else {"after_s": after}
        if why := self._why_not(s):
            return {"why_not": why}
        if self.since is None:
            return {"waits_for": self.waits_for, "after_s": self._wait()}
        return {"in_s": round(max(0.0, self._wait() - (time.monotonic() - self.since))), "after_s": self._wait()}

    def _in_use(self, host) -> bool:
        """A motion, a trial, a recording, a certification or a recalibration is under way (a paused script at rest is none, nor is its recording; nor is
        a certification or a recalibration that is over: it installs nothing more, so it is no work that lifts a pin)."""
        live, paused = self.live, _paused(host.mode)
        return (
            not (paused or isinstance(host.mode, Hold))
            or live.trials.trial is not None
            or (live.recs.recording is not None and not paused)
            or (live.planning is not None and live.planning.work.over is None)
            or live.recal.busy
        )

    def watch(self) -> None:
        """One pass of the watchdog (host/served/realhold.py): count the wait, and park when it is over."""
        try:
            self._pass()
        finally:
            self.save()

    def _pass(self) -> None:
        live = self.live
        s, sp = live.snapshot()
        with s.runner.lock:
            power, fault = s.host.power, s.machine.status().fault
            if (
                power != "on" or fault
            ):  # nothing is counted; only drives that are off have nothing left to pin ("unknown": before the first STATUS)
                self.since = self._said = self.waits_for = None
                self.unfit = self._unfit(power, fault)
                self._busy = False
                if power == "off" and not fault:
                    self._stops, self.pinned = live.stops.epoch, None
                return
            self.unfit = None
            working = self._in_use(s.host)
            act = self._working(s.host) if working else self._due(s)
            paused = act and _paused(s.host.mode)
            # (ended under the lock it was judged under: a resume let in after it would be accepted, then cut)
            end = live.hold_locked(LEFT_PAUSED, False, session=s, spec=sp) if paused else None
            # (admitted where `_due` decided: a Stop since voids the park, even one before its thread runs)
            work = leasing.begin(live, Work(live.stops, self._stops)) if act and not working else None
        if work is None:
            if act:
                live.hold(f"the idle park gives way: {self.waits_for}")
            return
        if paused:
            live.hold_after(end, LEFT_PAUSED, session=s)
        self.worker = threading.Thread(
            target=live.end.guarded(partial(self._park, work), "idle-park"), name="idle-park", daemon=True
        )
        self.worker.start()  # (its own thread: the certification takes seconds at worst, and the watchdog's passes must go on)

    def _working(self, host) -> bool:
        """Something runs: the count is over, the pin with it. -> whether it is the idle park's own move and somebody has taken the machine."""
        live = self.live
        self.since = None
        if not self._busy:  # (once, as the work begins: a Stop that ends it must not be taken for one before it)
            self._busy, self._stops = True, live.stops.epoch
        self.pinned = self.waits_for = None
        if not (live.started_by is None and isinstance(host.mode, realmove.Go) and host.mode.park):
            return False
        self.waits_for = leasing.holder(live)
        return self.waits_for is not None

    def _due(self, s) -> bool:
        """The hold has waited its time with nobody having it and nothing against parking."""
        self._busy = False
        if self._stops != self.live.stops.epoch:  # (nothing moves on its own after a Stop)
            self._stops = self.live.stops.epoch
            self.pinned = STOPPED
        # (watch_hold, later in this pass or in the next, says whether that end is a fault, and cancels the start it finds under way)
        self.waits_for = leasing.holder(self.live) or (ENDING if self.hold_id is not None else None)
        if self.waits_for is not None:
            self.since = None
            return False
        now = time.monotonic()
        if self.since is None:
            self.since = now
        if self._why_not(s) or now - self.since < self._wait() or (self.worker is not None and self.worker.is_alive()):
            return False
        s.log.add("idle_park", after_s=self._wait())
        self.since = self._said = None
        return True

    def _park(self, work: Work) -> None:
        try:
            with self.live.under(work):
                realpark.start(self.live, None, {})
        except Exception as e:  # noqa: BLE001 refused (unchecked zeros, no certified way, a Stop meanwhile): the machine stays held, and says why
            if (
                self.live.stops.epoch != work.epoch
            ):  # (`_working` may have taken this Stop for one before the work it saw)
                self.pin(STOPPED)
            elif leasing.holder(self.live) is not None:  # (somebody took it meanwhile: it waits for them, unpinned)
                return
            elif not _passes(e):
                self.pin(f"park refused: {e}")
            self.live.snapshot()[0].log.add("park_refused", why=str(e))


def park(live, page, msg: dict) -> None:
    """The verb: {type: park} parks now; {after: S} only says how long this hold, or the next, waits (nothing moves), and is answered with the
    frame's `park` as it is then: that the wait was taken, or why this hold is not parked."""
    if (after := msg.get("after")) is None:
        realpark.start(live, page, msg)
    elif "speed" in msg or "dry" in msg:
        raise ValueError("park: `after` only sets the wait; it takes no speed and no dry")
    else:
        live.idle.say(float(after))
        live._out(
            {"type": "park", "to": page, "id": msg.get("id"), "ok": True, "data": live.idle.view(live.snapshot()[0])}
        )
