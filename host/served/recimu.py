"""The ESP's IMU stream for a recording (#423): a recording on a machine with an ESP starts the plate IMU at IMU_HZ when no stream is running,
and stops it at its end, restoring what it found (a stream that was on stays on; one this recording started is stopped).

Before the start it sets the sensor's ranges (IM.RANGE): the ESP keeps what it was last told, so a hub that never heard an answer cannot know
them, and the answer is an AUX line the tape holds (#490). A stream that is on is told them too when no answer was ever heard.

The ESP answers by way of the G474's REPLY, so each send waits. A recording is attached and detached under the tick's lock
(host/served/realmodes.py, realsessionrec.py), so both waits run on threads of their own: the tick never waits on a REPLY. The answer is
read into `report` (meta.imu_stream of the tape): `refused` names a send the link did not take (the recording goes on with no samples).
"""

from __future__ import annotations

import threading

from host.machine import realesp
from host.sense import imumount as IM

IMU_HZ = 200  # the rate a recording asks: the campaigns' STREAM_HZ (host/analysis/imurec.py); 200 Hz reads as the stream off on the G474 (#333)
ANSWER_S = 0.5  # s an answer is listened for (realesp.send's wait)


class ImuStream:
    """One recording's hold on the ESP's stream: started on a thread at construction when it was off, stopped on a thread at `stop`."""

    def __init__(self, link, was_on: bool, gate: threading.Lock | None = None, held: bool = False, known: bool = True):
        """`gate`: the stream's changeover lock (realesp.stream_gate, #541); `held`: this recording took it at construction (a sampler holding it
        means the stream `was_on` is the sampler's: not on, and the start waits on its own thread for the gate). `known`: the link has heard
        the sensor's ranges."""
        self.link = link
        self.report: dict = {"was": "on" if was_on else "off", "started": False}  # (refused, answer, stopped: set as the sends answer)
        self._gate, self._held = gate, held
        self._start = not was_on
        self.starter = None if was_on and known else threading.Thread(target=self._begin, name="imu-start", daemon=True)
        self._end: threading.Thread | None = None
        if self.starter is not None:
            self.starter.start()
        elif held and gate is not None:
            gate.release()  # (a stream that was on is not ours to change: nothing to guard)

    def _begin(self) -> None:
        """The start on its own thread, under the gate: a tilt watch's read in progress ends first (its `imu 0` cannot land after our start)."""
        gate = self._gate
        if gate is not None and not self._held:
            gate.acquire()  # (a tilt watch read lasts at most WINDOWS s: this thread waits, the tick does not)
        try:
            self._ask(IM.RANGE.command, "cfg")
            if self._start:
                self._ask(f"imu {IMU_HZ}", "start")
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
        """Restore the stream: turn it off when this recording started it (the start's answer first). Does not wait; `settle` does."""
        if self._end is not None or self.starter is None:
            return  # (already stopped, or the stream was on before: it is not ours to turn off)
        self._end = threading.Thread(target=self._finish, name="imu-stop", daemon=True)
        self._end.start()

    def _finish(self) -> None:
        if self.starter is not None:
            self.starter.join()
        if self.report["started"]:
            self._ask("imu 0", "stop")

    def settle(self, timeout: float = 2 * ANSWER_S + 0.5) -> None:
        """Wait (bounded) for the start's answer and the stop's, so the report is what the ESP said."""
        for th in (self.starter, self._end):
            if th is not None:
                th.join(timeout)


def begin(machine) -> ImuStream | None:
    """The stream hold for a recording on `machine`: None when the machine has no ESP link (the in-process simulator). Its `was` is read
    from the samples heard just now: a stream running is left as it is."""
    on = realesp.streaming(machine)
    if on is None:
        return None
    gate = realesp.stream_gate(machine)
    held = gate is not None and gate.acquire(blocking=False)  # (never blocks the tick: a sampler holding it is waited for on the start's thread)
    heard = machine.link.on_aux  # (a Heard: `streaming` answered None above otherwise)
    known = isinstance(heard, realesp.Heard) and heard.cfg is not None
    return ImuStream(machine.link, was_on=on and held, gate=gate, held=held, known=known)
