"""The ESP's IMU stream for a recording (#423): a recording on a machine with an ESP starts the plate IMU at IMU_HZ when no stream is running,
and stops it at its end, restoring what it found (a stream that was on stays on; one this recording started is stopped).

The ESP answers by way of the G474's REPLY, so each send waits. A recording is attached and detached under the tick's lock
(host/served/realmodes.py, realsessionrec.py), so both waits run on threads of their own: the tick never waits on a REPLY. The answer is
read into `report` (meta.imu_stream of the tape): `refused` names a send the link did not take (the recording goes on with no samples).
"""

from __future__ import annotations

import threading

from host.machine import realesp

IMU_HZ = 200  # the rate a recording asks: the campaigns' STREAM_HZ (host/analysis/imurec.py); 200 Hz reads as the stream off on the G474 (#333)
LIVE_S = 1.0  # s: a sample heard this recently means a stream is running, not this recording's to start or stop
ANSWER_S = 0.5  # s an answer is listened for (realesp.send's wait)


class ImuStream:
    """One recording's hold on the ESP's stream: started on a thread at construction when it was off, stopped on a thread at `stop`."""

    def __init__(self, link, was_on: bool):
        self.link = link
        self.report: dict = {"was": "on" if was_on else "off", "started": False}  # (refused, answer, stopped: set as the sends answer)
        self._start = None if was_on else threading.Thread(target=self._ask, args=(f"imu {IMU_HZ}", "start"), name="imu-start", daemon=True)
        self._end: threading.Thread | None = None
        if self._start is not None:
            self._start.start()

    def _ask(self, text: str, what: str) -> None:
        """One send to the ESP and its answer into the report (the link's log keeps the words too: realesp.send logs them)."""
        try:
            lines = realesp.send(self.link, text, wait=ANSWER_S)["lines"]
        except ValueError as e:  # (not sent: no room, no link, the link busy; the G474's refusal)
            self.report["refused" if what == "start" else "stop_refused"] = str(e)
            return
        answer = next((x["text"] for x in lines if x["text"].startswith("ok imu rate=")), None)
        if what == "start":
            self.report["answer"] = answer
            self.report["started"] = answer == f"ok imu rate={IMU_HZ}"
        else:
            self.report["stopped"] = answer == "ok imu rate=0"

    def stop(self) -> None:
        """Restore the stream: turn it off when this recording started it (the start's answer first). Does not wait; `settle` does."""
        if self._end is not None or self._start is None:
            return  # (already stopped, or the stream was on before: it is not ours to turn off)
        self._end = threading.Thread(target=self._finish, name="imu-stop", daemon=True)
        self._end.start()

    def _finish(self) -> None:
        if self._start is not None:
            self._start.join()
        if self.report["started"]:
            self._ask("imu 0", "stop")

    def settle(self, timeout: float = 2 * ANSWER_S + 0.5) -> None:
        """Wait (bounded) for the start's answer and the stop's, so the report is what the ESP said."""
        for th in (self._start, self._end):
            if th is not None:
                th.join(timeout)


def begin(machine) -> ImuStream | None:
    """The stream hold for a recording on `machine`: None when the machine has no ESP link (the in-process simulator). Its `was` is read
    from the samples heard just now: a stream running is left as it is."""
    link = getattr(machine, "link", None)
    heard = None if link is None else getattr(link, "on_aux", None)
    clock = getattr(link, "clock", None)  # (a link without a clock cannot be asked anything: a LinkCore has one)
    if heard is None or clock is None or not hasattr(heard, "imu_at"):
        return None
    return ImuStream(link, was_on=clock.now() - heard.imu_at < LIVE_S)
