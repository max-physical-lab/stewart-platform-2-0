"""The served machine's wall (emu and real): host/safety/guard.py Safety (its stream walks and the sliders' ranges on
the fast mesh wall, on the wallgate's thread), so every kind certifies a stream and answers ranges the same way (user 11-30:
MIL, SIL and HIL share one format and one state).

The host ticks on the G474's clock, so this companion's thread polls the Safety: each certified stream pose (the target, or where the walk stopped short) is handed in order
to the host's Stream mode (host/session/streammode.py), never a target the wall did not pass; ranges go to the page that asked; a refused
start or a failed walk ends the stream (the host holds where it is) and every page is told.
"""

from __future__ import annotations

import threading

import numpy as np

from host.session.brake import stop_mode

POLL_S = 0.005  # s: a certified pose is handed on within this (a stream walk costs 1-20 ms)


class RealWall:
    def __init__(self, live):
        self.live = live
        self.lock = (
            threading.Lock()
        )  # the Safety's gate is not thread-safe: the command thread sends, this thread polls
        self.mode = None  # the Stream mode the wall's stream feeds (host/session/streammode.py), None: no stream
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def safety(self):
        return self.live.session.ready()[1]  # the twin's Safety (host/served/realtwin.py), its wall in the background

    def start(self) -> None:
        """The thread runs under the session's guard (reallive.py: every thread is guarded): a death of any kind ends the session, not only this wall."""
        self._thread = threading.Thread(target=self.live.end.guarded(self._run, "wall"), name="real-wall", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    @property
    def limit(self) -> str | None:
        return None if self.mode is None else self.safety.limit

    @property
    def walking(self) -> bool:
        with self.lock:
            return self.mode is not None and self.safety.walking

    def anchor(self, mode, pose) -> None:
        """A new stream where the host rests (`pose`), feeding `mode`; ValueError (the simulation's): the pose is outside the wall."""
        with self.lock:
            self.safety.start(np.asarray(pose, float))
            self.mode = mode

    def stream(self, target) -> None:
        """Walk toward `target`: its certified poses come back to this thread's poll, in order (only this thread hands them on)."""
        with self.lock:
            self.safety.send(target)

    def ranges(self, page, pose, box=None) -> None:
        with self.lock:
            self.safety.wall.ranges(page, np.asarray(pose, float), None if box is None else np.asarray(box, float))

    def _run(self) -> None:
        while not self._stop.wait(POLL_S):
            if self.live.session.machine is None or self.live.session._twin is None:
                continue  # no twin yet: nothing was asked of the wall
            self._follow()
            with self.lock:
                got = []
                while (p := self.safety.poll()) is not None:
                    got.append(p)
                replies = (
                    self.safety.drain()
                )  # the wire's messages (host/safety/guard.py drain): the same words as the simulated session's
            for p in got:
                self._hand(p)
            for msg in replies:
                self._reply(msg)

    def _follow(self) -> None:
        """The stream is over once the host left its mode (a Stop, a move, Release): its walks still on the way are dropped."""
        if self.mode is None:
            return
        s = self.live.session
        with s.runner.lock:
            gone = s.host.mode is not self.mode
        if gone:
            with self.lock:
                self.safety.leave()
                self.mode = None

    def _hand(self, pose) -> None:
        if pose is None:
            return
        s = self.live.session
        with s.runner.lock:
            if self.mode is not None and s.host.mode is self.mode:
                self.mode.set(pose)

    def _reply(self, msg: dict) -> None:
        """A wall reply, already in its wire form (Safety.drain): an error also ends a stream the gate left (the host holds)."""
        if msg["type"] == "error":
            s = self.live.session
            if (
                not self.safety.anchored and self.mode is not None
            ):  # Safety.poll left the stream: the host holds where it is
                with s.runner.lock:
                    if s.host.mode is self.mode:
                        s.host.mode = stop_mode(s.host)
                self.mode = None
        self.live._out(msg)
