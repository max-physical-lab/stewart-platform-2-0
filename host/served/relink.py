"""The retry of a served machine that was absent when the hub started (or went absent: an unplugged cable, an emulator opened again): the device is
looked for again, and when it is there its session is opened and the hub's live session takes it over (RealLive.adopt).

Paced by what a try spent (`Pace`). A try that fails before any pipe exists costs nothing: no USB device with the serial, a port another process holds
or whose node is gone (PortOpenError), a refused gate. A try that opened the link and failed (the G474 sent no status) spent its handshake. The next
try waits max(LOOK, what that one spent): at most half the thread's time, and a replug is seen within a second. A dedicated local device is not a
shared resource to back off from, so nothing grows with the number of failures. What the G474 does with the motor power off is not a failure of a
try at all: the session opens connected and waits for its drives (host/served/realpowerup.py), so the cost that once forced a 300 s gap (#398: each
try built the twin and a whole session) is neither paid per try nor per wait. An open that fails for a reason none of these names (a bug, a stale
asset) is logged with its traceback and backs off exponentially to BUG_CAP: the relink goes on (#403: it once ended the thread, the hub absent
for good). A try that fails keeps its reason (host/machine/absent.py: the frames say it, with when the next try is)."""

from __future__ import annotations

import logging
import threading
import time

from host.session import machsel
from host.machine.absent import AbsentMachine
from core import owner
from ..cal.calstore import CalStore, Conflict
from host.base.linkvocab import LinkError, PortOpenError
from . import sessionopen

_LOG = logging.getLogger("host.served.relink")

LOOK = 1.0  # s: the least wait between tries, and before the first one
BUG_CAP = 60.0  # s: the longest wait after a failure the relink does not name (it logs a traceback each time)
RESTART_TRIES = (
    4  # a machine opened again on purpose (`restarting`) stays so for its first tries, then says why it fails
)


class Pace:
    """How long the relink waits after a failed try (pure: the loop passes what the try spent, in seconds)."""

    def __init__(self) -> None:
        self.bug = 0.0  # the wait after the last failure the relink does not name (0: none since a named one)

    def failed(self, spent: float, named: bool) -> float:
        """A try spent `spent` s and failed (`named`: for a reason the relink knows) -> the wait before the next try."""
        if named:
            self.bug = 0.0
            return max(LOOK, spent)
        self.bug = LOOK if self.bug == 0 else min(self.bug * 2, BUG_CAP)
        return max(self.bug, spent)


def cause_of(e: BaseException) -> str:
    """An open's failure -> its cause (host/machine/absent.py CAUSES)."""
    if isinstance(e, machsel.NoDevice):
        return "no_board"
    if isinstance(e, (owner.Owned, Conflict)) or (isinstance(e, PortOpenError) and e.busy):
        return "port_held"
    if isinstance(e, PortOpenError):  # (no pipe was made: the node is gone, or refuses us)
        return "no_board" if e.gone else "refused"
    if isinstance(e, machsel.MachineRefused):
        return "refused"
    if isinstance(e, LinkError):
        return "no_answer"
    return "refused"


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
            began = time.monotonic()
            try:
                self.live.retry_pending_release()  # a release that stayed pending goes first (its marker and note are this hub's stale claim)
                spec = machsel.resolve(self.spec)
                # the same order as realbuild.build: the port is claimed under the calibration store's lock before the gate reads the calibration.
                # A try with no device claims nothing (resolve raises first). A try that claims and then fails its open releases the claim, so the
                # note names the port's holder only while a session of this hub is open on it.
                if spec.device is not None:
                    token = CalStore().port.claim(spec.device, f"host.server {spec}")
                if self.halt.is_set():  # stop() came during the claim: nothing is opened, the claim goes
                    self._let_go(token)
                    return
                try:
                    session = sessionopen.opened_session(spec, self.live.opening, self.live.twin)
                except BaseException:
                    self._let_go(token)
                    raise
            except Exception as e:  # noqa: BLE001 -- every failure of a try is the relink's to report and pace: one that escapes ends the thread (#403)
                if self.halt.is_set():  # stopped while it tried: the hub's session is no longer this relink's to mark
                    return
                wait = self._failed(e, pace, time.monotonic() - began)
                continue
            try:
                self._adopt(session, spec, token)
            except Exception as e:  # noqa: BLE001 -- as above: an adoption that failed before installing the session is tried again
                if (
                    self.halt.is_set() or self.live.session is session
                ):  # stopped, or adopted (the session is RealLive's now): done
                    _LOG.exception(
                        "relink: the adoption failed after stop() or after the session was installed: the relink ends"
                    )
                    return
                wait = self._failed(e, pace, time.monotonic() - began)
                continue
            return

    def _failed(self, e: Exception, pace: Pace, spent: float) -> float:
        """A try's failure after `spent` s: the absent machine says why and when the next try is -> the wait. One the relink does not name (#403) is
        logged with its traceback and backs off."""
        m = self.live.session.machine
        named = isinstance(
            e, (machsel.MachineRefused, LinkError, owner.Owned, Conflict)
        )  # (NoDevice is a MachineRefused: not there yet)
        if not named:
            _LOG.exception("relink: the open failed for a reason the relink does not name; next try backs off")
        restarting = (
            m.cause == "restarting" and self.tries <= RESTART_TRIES
        )  # an emulator still starting: its failed tries are its start
        wait = pace.failed(spent, named)
        m.update(f"{e} (next try in {wait:.0f} s)", "restarting" if restarting else cause_of(e))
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
    """A companion of RealLive for a connected real:sn: session: when its link is down AND its port is gone, or the serial is on another port
    than the session holds (the USB was pulled, and a replug re-enumerates it under another /dev/cu.*), the session is taken down to an absent
    one and host/served/relink.py looks for the device again.

    A link that is down while its port is still there stays what it is (a silent drive: link_down, the machine's own reconnect). Once the port is
    gone the host cannot reach the drives: its close() cannot write to them. What keeps them safe is the firmware's own silence handling (the
    no-reply fault). The host commands nothing while the device is absent, and when it returns it adopts the session in hold: nothing
    resumes by itself (RealLive.demote, RealLive.adopt)."""

    def __init__(self, live, period: float = 0.5):
        self.live, self.period = live, period
        self.halt = threading.Event()
        self._thread = threading.Thread(target=self.watch, name="real-unplug", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    def stop(self) -> None:
        # Joins under RealLive._closing (the shutdown holds it while it stops the companions). Nothing in RealLive.demote waits on `_closing`,
        # and demote is what this thread may be inside, so the join completes.
        self.halt.set()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(2.0)

    def check(self) -> bool:
        """One look: True when the session was taken down (the thread ends). A serial that resolves to the port the session holds is the
        link's own reconnect's to make; one that resolves to another port (a quick replug re-enumerated the G474 under another /dev/cu.*)
        is the same as a missing one: the session holds a port that is gone (#532)."""
        live = self.live
        s, spec = live.snapshot()
        if isinstance(s.machine, AbsentMachine) or spec.serial is None or s.machine.lost is None:
            return False  # (connected, or not a device by serial: nothing to judge)
        try:
            found = machsel.resolve(machsel.MachineSpec(spec.kind, None, spec.serial))
        except machsel.NoDevice as e:
            live.demote(str(e))
            return True
        if found.device != spec.device:
            live.demote(
                f"the G474 re-enumerated: serial {spec.serial!r} is on {found.device}, the session holds {spec.device} (gone)"
            )
            return True
        return False  # (the port is there: the link's own reconnect goes on)

    def watch(self) -> None:
        wait, pace = self.period, Pace()
        while not self.halt.wait(wait):
            try:
                if self.check():
                    return
                wait, pace = self.period, Pace()
            except Exception:  # noqa: BLE001 -- as Relink.run: a look that raises is logged and tried again; one that escapes ends the watch for good (#532)
                wait = pace.failed(0.0, named=False)
                _LOG.exception("unplug: the look failed; the next one is in %.0f s", wait)
