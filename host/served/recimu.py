"""The ESP's IMU stream for a recording (#423): a recording on a machine with an ESP starts the plate IMU at IMU_HZ when no stream is running,
and stops it at its end, restoring what it found (a stream that was on stays on; one the recordings started is stopped).

The recordings share the stream (`Share`, one per ESP): recordings follow each other with no tick between them (the automatic session
recording rolls into its next segment, or gives the tap to an explicit one: host/served/realsessionrec.py, #1004), so the stream a recording
started is kept on while the next one holds it, and the last one out turns it off. Its stop waits for the stream's gate and looks again
before it sends: a recording that began meanwhile keeps the stream on; one that begins while the stop is being sent starts it again once the
stop is answered (its start waits for the same gate).

Before the start it sets the sensor's ranges (IM.RANGE): the ESP keeps what it was last told, so a hub that never heard an answer cannot know
them, and the answer is an AUX line the tape holds (#490). A stream that is on is told them too when no answer was ever heard.

The ESP answers by way of the G474's REPLY, so each send waits. A recording is attached and detached under the tick's lock
(host/served/realmodes.py, realsessionrec.py), so both waits run on threads of their own: the tick never waits on a REPLY. The answer is
read into `report` (meta.imu_stream of the tape): `refused` names a send the link did not take (the recording goes on with no samples).
"""

from __future__ import annotations

import contextlib
import threading
import weakref

from host.machine import realesp
from host.sense import imumount as IM

IMU_HZ = 200  # the rate a recording asks: the campaigns' STREAM_HZ (host/analysis/imurec.py); 200 Hz reads as the stream off on the G474 (#333)
ANSWER_S = 0.5  # s an answer is listened for (realesp.send's wait)


class Share:
    """The recordings' hold on one ESP's stream: how many hold it (`n`), whether a recording turned it on (`ours`: the last one out turns it
    off), a stop being sent (`stopping`) and the latest start's thread (`starter`: a stop waits for it, so a start still waiting for a tilt
    watch's read cannot land after the stop). Read and written under `lock`, never held over a send."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.n, self.ours, self.stopping = 0, False, False
        self.starter: threading.Thread | None = None


_SHARES: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # by the link's Heard (realesp.Heard): a new link is a new ESP's
_SHARES_LOCK = threading.Lock()


def share_of(heard) -> Share:
    with _SHARES_LOCK:
        return _SHARES.setdefault(heard, Share())


class ImuStream:
    """One recording's hold on the ESP's stream: started on a thread at construction when it was off, given up at `stop` (the stream is
    turned off on a thread of its own when this was the last hold and a recording turned it on)."""

    def __init__(self, link, share: Share, was_on: bool, gate: threading.Lock | None = None, held: bool = False, known: bool = True, shared: bool = False):
        """`gate`: the stream's changeover lock (realesp.stream_gate, #541); `held`: this recording took it at construction (a sampler holding it
        means the stream `was_on` is the sampler's: not on, and the start waits on its own thread for the gate). `known`: the link has heard
        the sensor's ranges. `shared`: the stream is the one a recording before this one turned on, kept on for this one (nothing is sent)."""
        self.link, self.share = link, share  # (the share's count already holds this one: begin)
        self.report: dict = {"was": "on" if was_on else "off", "started": False}  # (refused, answer, stopped: set as the sends answer)
        if shared:
            self.report["shared"] = True
        self._gate, self._held = gate, held
        self._start = not was_on
        self.starter = None if was_on and known else threading.Thread(target=self._begin, name="imu-start", daemon=True)
        self._end: threading.Thread | None = None
        self._given_up = False
        if self.starter is not None:
            with share.lock:
                share.starter = self.starter
            self.starter.start()
        elif held and gate is not None:
            gate.release()  # (a stream that was on is not ours to change: nothing to guard)

    def _begin(self) -> None:
        """The start on its own thread, under the gate: a tilt watch's read in progress ends first (its `imu 0` cannot land after our start),
        and so does a stop being sent (it is answered first, then this start turns the stream on again)."""
        gate = self._gate
        if gate is not None and not self._held:
            gate.acquire()  # (a tilt watch read lasts at most WINDOWS s: this thread waits, the tick does not)
        try:
            self._ask(IM.RANGE.command, "cfg")
            if self._start:
                self._ask(f"imu {IMU_HZ}", "start")
                if not self.report["started"]:
                    with self.share.lock:
                        self.share.ours = False  # (not turned on: nothing for the last one out to turn off; the next recording looks again)
        finally:
            if gate is not None:
                gate.release()

    def _ask(self, text: str, what: str) -> None:
        """One send to the ESP and its answer into the report (the link's log keeps the words too: realesp.send logs them)."""
        try:
            lines = realesp.send(self.link, text, wait=ANSWER_S)["lines"]
        except ValueError as e:  # (not sent: no room, no link, the link busy; the G474's refusal)
            self.report["refused" if what == "start" else f"{what}_refused"] = str(e)
            return
        prefix = "ok imu accel=" if what == "cfg" else "ok imu rate="
        answer = next((x["text"] for x in lines if x["text"].startswith(prefix)), None)
        if what == "cfg":
            self.report["cfg"] = answer
        elif what == "start":
            self.report["answer"] = answer
            self.report["started"] = answer == f"ok imu rate={IMU_HZ}"
        else:
            self.report["stopped"] = answer == "ok imu rate=0"

    def stop(self) -> None:
        """Give up this hold. The last one out turns off a stream a recording turned on, on a thread of its own. Does not wait; `settle` does."""
        if not self._given_up:
            self._given_up = True
            self._end = give(self.share, lambda: self._ask("imu 0", "stop"), self._gate)

    def settle(self, timeout: float = 2 * ANSWER_S + 0.5) -> None:
        """Wait (bounded) for the start's answer and the stop's, so the report is what the ESP said."""
        for th in (self.starter, self._end):
            if th is not None:
                th.join(timeout)


def begin(machine) -> ImuStream | None:
    """The stream hold for a recording on `machine`: None when the machine has no ESP link (the in-process simulator). A stream a recording
    turned on and no stop is being sent for is shared; else its `was` is read from the samples heard just now (a stop being sent: off), and a
    stream running that no recording started is left as it is."""
    on = realesp.streaming(machine)
    if on is None:
        return None
    gate = realesp.stream_gate(machine)
    heard = machine.link.on_aux  # (a Heard: `streaming` answered None above otherwise)
    known = isinstance(heard, realesp.Heard) and heard.cfg is not None
    share = share_of(heard)
    with share.lock:
        share.n += 1
        kept, restart = share.ours and not share.stopping, share.stopping
        if restart:
            share.ours = True  # (its stop holds the gate: this start waits for the stop's answer, then turns the stream on again)
    if kept:
        return ImuStream(machine.link, share, was_on=True, gate=gate, known=True, shared=True)
    if restart:
        return ImuStream(machine.link, share, was_on=False, gate=gate, known=known)
    held = gate is not None and gate.acquire(blocking=False)  # (never blocks the tick: a sampler holding it is waited for on the start's thread)
    was_on = on and held
    if not was_on:
        with share.lock:
            share.ours = True
    return ImuStream(machine.link, share, was_on=was_on, gate=gate, held=held, known=known)


def give(share: Share, send_stop, gate: threading.Lock | None) -> threading.Thread | None:
    """One hold given up (`share.n` down by one). The last one out of a stream a recording turned on stops it on a thread of its own (returned):
    after the latest start and under the gate (after a tilt watch's read), sent (`send_stop`) only if no hold has been taken since."""
    with share.lock:
        share.n -= 1
        if share.n > 0 or not share.ours:
            return None

    def stop() -> None:
        with share.lock:
            starter = share.starter
        if starter is not None:
            starter.join()  # (its sends are bounded by ANSWER_S each; it waits for the gate only while a tilt watch reads, WINDOWS s at most)
        if gate is not None:
            gate.acquire()
        try:
            with share.lock:
                if share.n > 0 or not share.ours:
                    return  # a recording began since: the stream is its now
                share.stopping = True
            try:
                send_stop()
            finally:
                with share.lock:
                    share.stopping = False
                    if share.n == 0:
                        share.ours = False  # (one that began during the send claimed it: its start, waiting on the gate, turns it on again)
        finally:
            if gate is not None:
                gate.release()

    th = threading.Thread(target=stop, name="imu-stop", daemon=True)
    th.start()
    return th


@contextlib.contextmanager
def pinned(machine):
    """A hold for the length of a hand-over: one recording detached and the next attached under one lock (host/served/realsessionrec.py
    handover). The stop of the one that leaves is then decided after the next one has taken its hold: the stream stays on, nothing is sent."""
    link = None if machine is None else machine.link  # (no machine: a session being closed, host/served/realwall.py)
    heard = None if link is None else link.on_aux  # (one with no ESP link pins nothing)
    if not isinstance(heard, realesp.Heard):
        yield
        return
    share = share_of(heard)
    with share.lock:
        share.n += 1
    try:
        yield
    finally:
        give(share, lambda: _stop_quietly(machine.link), realesp.stream_gate(machine))


def _stop_quietly(link) -> None:
    """The pin's stop (no recording holds the stream: there is no report to put the answer in; the link's log keeps the words)."""
    try:
        realesp.send(link, "imu 0", wait=ANSWER_S)
    except ValueError:  # (not sent: the stream stays on until the next recording's start or a person's `imu 0`)
        pass
