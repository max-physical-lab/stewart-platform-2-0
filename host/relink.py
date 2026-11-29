"""The retry of a served machine that was absent when the hub started (13 §A7): the device is looked for again, with a backoff of 1 s,
2 s, 4 s and then 5 s between tries; when it is there, its session is opened and the hub's live session takes it over (RealLive.adopt).

The tries are cheap (a port list, then the open itself, which is the only thing that claims the port). A try that fails keeps its reason
(host/absent.py: the frames say it) and waits longer, so a missing G474 costs a line a few times a minute, not a loop."""

from __future__ import annotations

import threading

from . import machsel, owner
from .linkio import LinkError
from .realsession import Session

BACKOFF = (1.0, 5.0)  # s: the first wait, and the longest


class Relink:
    """A companion of RealLive (start/stop; stopped before the drives are told stop, as the others)."""

    def __init__(self, live, spec: machsel.MachineSpec, scale: float, log_path):
        self.live, self.spec, self.scale, self.log_path = live, spec, scale, log_path
        self.tries = 0
        self._halt = threading.Event()
        self._thread = threading.Thread(target=self._run, name="real-relink", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._halt.set()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(2.0)

    def _run(self) -> None:
        wait = BACKOFF[0]
        while not self._halt.wait(wait):
            self.tries += 1
            try:
                spec = machsel.resolve(self.spec)
                session = Session.open(spec, self.scale if spec.kind == "emu" else 1.0, log_path=self.log_path)
            except (machsel.MachineRefused, LinkError) as e:  # (NoDevice is a MachineRefused: the device is not there yet)
                self.live.session.machine.update(str(e))
                wait = min(wait * 2, BACKOFF[1])
                continue
            if spec.device is not None:
                owner.claim(spec.device, f"host.server {spec}")
            self.live.adopt(session, spec)
            return
