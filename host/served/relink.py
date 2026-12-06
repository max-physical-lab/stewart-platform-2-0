"""The retry of a served machine that was absent when the hub started: the device is looked for again, and when it is there its
session is opened and the hub's live session takes it over (RealLive.adopt).

Two paces (#398, `Pace`), by what a try spent. A look is free: a port list, a port another process holds or whose node is gone (the open
failed before any pipe existed: PortOpenError), a refused gate. Looks are made every LOOK (1 s): a dedicated local device is not a shared
resource to back off from, and a replug is seen within a second. A full open is expensive: a G474 that is there but whose drives give no read
(motor power off) or do not answer costs ~17 s of reprobe that power-cycles the six drives, a raw link file and the twin it plans with.
Full opens are spaced by a gap that doubles with each expensive failure up to SLOW_CAP (300 s), whatever cheap failures come between:
at most ~5 % of the hub's time and a dozen opens an hour, against one every ~22 s (12-06: an idle REAL hub with motor power off filled
felix's memory overnight). An emulator still starting (`restarting`, its first RESTART_TRIES tries) is paced as a look. An open that
fails for a reason none of these names (a bug, a stale asset) is logged with its traceback and paced as a full open: the relink goes
on (#403: it once ended the thread, the hub absent for good). A try that fails keeps its reason (host/machine/absent.py: the frames say it, with when the next try is)."""

from __future__ import annotations

import logging
import threading
import time

from host.session import machsel
from host.machine.absent import AbsentMachine
from core import owner
from ..cal.calstore import CalStore, Conflict
from ..link.linkio import LinkError, PortOpenError
from ..session.ready import NotReady
from .realsession import Session

_LOG = logging.getLogger("host.served.relink")

LOOK = 1.0  # s: between looks (free tries: no device, a held port, a refused gate), and before the first try
SLOW_CAP = 300.0  # s: the longest gap between full opens that failed expensively (EXPENSIVE)
EXPENSIVE = frozenset({"unread", "no_answer"})  # the causes whose try opened the whole session (the link, the reprobe, the twin)
RESTART_TRIES = 4  # a machine opened again on purpose (`restarting`) stays so for its first tries (paced as looks), then says why it fails


class Pace:
    """When the relink tries next (seconds on time.monotonic's clock; pure: the loop passes `now`)."""

    def __init__(self) -> None:
        self.gap = 0.0  # the gap after the last expensive failure (0: none yet)
        self.open_at = 0.0  # no full open before this

    def until_open(self, now: float) -> float:
        """0 when a full open may start now, else how long until it may."""
        return max(0.0, self.open_at - now)

    def failed(self, costly: bool, now: float) -> float:
        """A try failed at `now` (`costly`: it opened the whole session) -> the wait before the next try."""
        if costly:
            self.gap = LOOK if self.gap == 0 else min(self.gap * 2, SLOW_CAP)
            self.open_at = now + self.gap
            return self.gap
        return LOOK


def cause_of(e: BaseException) -> tuple[str, list[int]]:
    """An open's failure -> (cause, the legs that give no read: only for `unread`)."""
    if isinstance(e, machsel.NoDevice):
        return "no_board", []
    if isinstance(e, (owner.Owned, Conflict)) or (isinstance(e, PortOpenError) and e.busy):
        return "port_held", []
    if isinstance(e, PortOpenError):  # (no pipe was made: the node is gone, or refuses us)
        return ("no_board" if e.gone else "refused"), []
    if isinstance(e, machsel.MachineRefused):
        return "refused", []
    if isinstance(e, NotReady) and e.link is None and e.legs:
        return "unread", list(e.legs)
    if isinstance(e, LinkError):
        return "no_answer", []
    return "refused", []


class Relink:
    """A companion of RealLive (start/stop; stopped before the drives are told stop, as the others)."""

    def __init__(self, live, spec: machsel.MachineSpec, first: float | None = None):
        """Opens as the hub's first session was opened (live.opening, read at each try); `first`: s before the first try (LOOK's)."""
        self.live, self.spec, self.first = live, spec, first
        self.tries = 0
        self.halt = threading.Event()
        self._thread = threading.Thread(target=self.run, name="real-relink", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    def request_stop(self) -> None:
        """Asks the try to end, without waiting: from here no session is adopted (the halt check is made under RealLive.swap, the lock that
        also serialises the swap of the session), and a claim already made is let go by the try itself."""
        self.halt.set()

    def stop(self) -> None:
        self.request_stop()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(2.0)

    def _let_go(self, token: str | None) -> None:
        if token is not None:
            self.live.release_claim(token)  # (a release the store refuses stays pending, and the next try takes it up)

    def run(self) -> None:
        """The relink's loop (start() runs it in its thread): tries until a session is adopted or `halt` is set."""
        wait = LOOK if self.first is None else self.first
        pace = Pace()
        while not self.halt.wait(wait):
            self.tries += 1
            token = None
            try:
                self.live.retry_pending_release()  # a release that stayed pending goes first (its marker and note are this hub's stale claim)
                spec = machsel.resolve(self.spec)
                if (wait := pace.until_open(time.monotonic())) > 0:  # there, but its last full open failed too recently (`Pace`)
                    continue
                # the same order as realbuild.build: the port is claimed under the calibration store's lock before the gate reads the calibration.
                # A try with no device claims nothing (resolve raises first). A try that claims and then fails its open releases the claim, so the
                # note names the port's holder only while a session of this hub is open on it.
                if spec.device is not None:
                    token = CalStore().claim_serial(spec.device, f"host.server {spec}")
                if self.halt.is_set():  # stop() came during the claim: nothing is opened, the claim goes
                    self._let_go(token)
                    return
                try:
                    session = Session.opened(spec, self.live.opening)
                except BaseException:
                    self._let_go(token)
                    raise
            except Exception as e:  # noqa: BLE001 -- every failure of a try is the relink's to report and pace: one that escapes ends the thread (#403)
                if self.halt.is_set():  # stopped while it tried: the hub's session is no longer this relink's to mark
                    return
                wait = self._failed(e, pace)
                continue
            try:
                self._adopt(session, spec, token)
            except Exception as e:  # noqa: BLE001 -- as above: an adoption that failed before installing the session is tried again
                if self.halt.is_set() or self.live.session is session:  # stopped, or adopted (the session is RealLive's now): done
                    _LOG.exception("relink: the adoption failed after stop() or after the session was installed: the relink ends")
                    return
                wait = self._failed(e, pace)
                continue
            return

    def _failed(self, e: Exception, pace: Pace) -> float:
        """A try's failure: the absent machine says why and when the next try is -> the wait. One the relink does not name (#403) is logged
        with its traceback and paced as a full open's."""
        m = self.live.session.machine
        cause, legs = cause_of(e)
        named = isinstance(e, (machsel.MachineRefused, LinkError, owner.Owned, Conflict))  # (NoDevice is a MachineRefused: not there yet)
        if not named:
            _LOG.exception("relink: the open failed for a reason the relink does not name; next try paced as a full open's")
        restarting = m.cause == "restarting" and self.tries <= RESTART_TRIES  # an emulator still starting: its failed tries are its start
        now = time.monotonic()
        wait = pace.failed((cause in EXPENSIVE or not named) and not restarting, now)
        nxt = max(wait, pace.until_open(now)) if cause != "no_board" else wait  # (a device there waits out the gap; one not there is looked for)
        m.update(f"{e} (next try in {nxt:.0f} s)", "restarting" if restarting else cause, legs)
        return wait

    def _adopt(self, session, spec: machsel.MachineSpec, token) -> None:
        """The opened session to the hub's live one, unless stop() came first (then it is closed and its port let go)."""
        with self.live.swap:  # the halt check and the adoption are one step against RealLive.demote and its shutdown, which swap the session
            # under the same lock: a try halted before this point never adopts, and one that adopted is closed by the swap, never left unmarked
            if self.halt.is_set():  # stop() came during the open: the session is not adopted, and the port goes
                try:
                    session.close()
                finally:
                    self._let_go(token)
                return
            try:
                self.live.adopt(session, spec, token)
            except BaseException:
                # adopt installs the session and the claim as its first step: one it did not take is this try's to close and let go
                # (one it took is RealLive's, closed and released by its shutdown or demote)
                if self.live.session is not session:
                    try:
                        session.close()
                    finally:
                        self._let_go(token)
                raise


class Unplug:
    """A companion of RealLive for a connected real:sn: session: when its link is down AND its port is gone (the USB was pulled, and a replug
    re-enumerates it under another /dev/cu.*), the session is taken down to an absent one and host/served/relink.py looks for the device again.

    A link that is down while its port is still there stays what it is (a silent drive: link_down, the machine's own reconnect). Once the port is
    gone the host cannot reach the drives: its close() cannot write to them. What keeps them safe is the firmware's own silence handling (the
    no-reply fault). The host commands nothing while the device is absent, and when it returns it adopts the session in hold: nothing
    resumes by itself (RealLive.demote, RealLive.adopt)."""

    def __init__(self, live, period: float = 0.5):
        self.live, self.period = live, period
        self._halt = threading.Event()
        self._thread = threading.Thread(target=self._run, name="real-unplug", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    def stop(self) -> None:
        # Joins under RealLive._closing (the shutdown holds it while it stops the companions). Nothing in RealLive.demote waits on `_closing`,
        # and demote is what this thread may be inside, so the join completes.
        self._halt.set()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(2.0)

    def check(self) -> bool:
        """One look: True when the session was taken down (the thread ends)."""
        live = self.live
        s, spec = live.snapshot() if hasattr(live, "snapshot") else (live.session, live.spec)
        if isinstance(s.machine, AbsentMachine) or spec.serial is None or s.machine.lost is None:
            return False  # (connected, or not a device by serial: nothing to judge)
        try:
            machsel.resolve(machsel.MachineSpec(spec.kind, None, spec.serial))
        except machsel.NoDevice as e:
            live.demote(str(e))
            return True
        return False  # (the port is there: the link's own reconnect goes on)

    def _run(self) -> None:
        while not self._halt.wait(self.period):
            if self.check():
                return
