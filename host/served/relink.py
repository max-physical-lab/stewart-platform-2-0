"""The retry of a served machine that was absent when the hub started: the device is looked for again, with a backoff of 1 s,
2 s, 4 s and then 5 s between tries; when it is there, its session is opened and the hub's live session takes it over (RealLive.adopt).

The tries are cheap (a port list, then the open itself, which is the only thing that claims the port). A try that fails keeps its reason
(host/machine/absent.py: the frames say it) and waits longer, so a missing G474 costs a line a few times a minute, not a loop."""

from __future__ import annotations

import threading

from host.session import machsel
from core import owner
from ..cal.calstore import CalStore, Conflict
from ..link.linkio import LinkError
from ..session.ready import NotReady
from .realsession import Session

BACKOFF = (1.0, 5.0)  # s: the first wait, and the longest
RESTART_TRIES = 4  # a machine opened again on purpose (`restarting`) stays so for its first tries (1 + 2 + 4 + 5 s), then says why it fails


def cause_of(e: BaseException) -> tuple[str, list[int]]:
    """An open's failure -> (cause, the legs that give no read: only for `unread`)."""
    if isinstance(e, machsel.NoDevice):
        return "no_board", []
    if isinstance(e, (owner.Owned, Conflict)):
        return "port_held", []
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
        """Opens as the hub's first session was opened (live.opening, read at each try); `first`: s before the first try (BACKOFF's)."""
        self.live, self.spec, self.first = live, spec, first
        self.tries = 0
        self._halt = threading.Event()
        self._thread = threading.Thread(target=self._run, name="real-relink", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def request_stop(self) -> None:
        """Asks the try to end, without waiting: from here no session is adopted (the halt check is made under RealLive.swap, the lock that
        also serialises the swap of the session), and a claim already made is let go by the try itself."""
        self._halt.set()

    def stop(self) -> None:
        self.request_stop()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(2.0)

    def _let_go(self, token: str | None) -> None:
        if token is not None:
            self.live.release_claim(token)  # (a release the store refuses stays pending, and the next try takes it up)

    def _run(self) -> None:
        wait = BACKOFF[0] if self.first is None else self.first
        while not self._halt.wait(wait):
            self.tries += 1
            token = None
            self.live.retry_pending_release()  # a release that stayed pending goes first (its marker and note are this hub's stale claim)
            try:
                spec = machsel.resolve(self.spec)
                # the same order as realbuild.build: the port is claimed under the calibration store's lock before the gate reads the calibration.
                # A try with no device claims nothing (resolve raises first). A try that claims and then fails its open releases the claim, so the
                # note names the port's holder only while a session of this hub is open on it.
                if spec.device is not None:
                    token = CalStore().claim_serial(spec.device, f"host.server {spec}")
                if self._halt.is_set():  # stop() came during the claim: nothing is opened, the claim goes
                    self._let_go(token)
                    return
                try:
                    session = Session.opened(spec, self.live.opening)
                except BaseException:
                    self._let_go(token)
                    raise
            except (machsel.MachineRefused, LinkError, owner.Owned, Conflict) as e:  # (NoDevice is a MachineRefused: the device is not there yet)
                m = self.live.session.machine
                cause, legs = cause_of(e)
                if m.cause == "restarting" and self.tries <= RESTART_TRIES:  # an emulator still starting: its failed tries are its start
                    cause = "restarting"
                m.update(str(e), cause, legs)
                wait = min(max(wait, BACKOFF[0]) * 2, BACKOFF[1])
                continue
            with self.live.swap:  # the halt check and the adoption are one step against RealLive.demote and its shutdown, which swap the session
                # under the same lock: a try halted before this point never adopts, and one that adopted is closed by the swap, never left unmarked
                if self._halt.is_set():  # stop() came during the open: the session is not adopted, and the port goes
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
            return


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

    def stop(self) -> None:
        # Joins under RealLive._closing (the shutdown holds it while it stops the companions). Nothing in RealLive.demote waits on `_closing`,
        # and demote is what this thread may be inside, so the join completes.
        self._halt.set()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(2.0)

    def check(self) -> bool:
        """One look: True when the session was taken down (the thread ends)."""
        live = self.live
        if live.absent or live.spec.serial is None or live.session.machine.lost is None:
            return False  # (connected, or not a device by serial: nothing to judge)
        try:
            machsel.resolve(machsel.MachineSpec(live.spec.kind, None, live.spec.serial))
        except machsel.NoDevice as e:
            live.demote(str(e))
            return True
        return False  # (the port is there: the link's own reconnect goes on)

    def _run(self) -> None:
        while not self._halt.wait(self.period):
            if self.check():
                return
