"""The live session's build (host/server.py) and the pages waiting for it.

The build takes seconds: a cold one ~3–5 s on felix (the motion space, the
ball's delay fit, the machine's fall), a restored one about as long (it
builds the same models, then reads the snapshot) — after every deploy or
restart. A page that connects meanwhile waits for its hello; one that asks
(/ws?progress=1: the control page) is told where the build is instead of
nothing: {type: warming, step, of, name, t} (step: its index in the steps
this build takes, of: how many, host/progress.py; t: s since the build
began), the latest at once on joining, each next as it starts. A restore
that fails boots cold: its steps are told anew, from the first."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web

from . import progress, report, snapshot
from .live import Live

WEB = Path(__file__).resolve().parent.parent / "web"


def build(keep: Path | None, emit) -> Live:
    """The session: as it was kept (host/snapshot.py), else cold. Ways out off its thread (host/certify.py)."""
    rig = json.loads((WEB / "assets" / "rig.json").read_text())
    report.warm(rig)  # the frames' IK kernels load here, off the session thread
    live, h = None, None
    if keep is not None:
        progress.plan((progress.CHECK, *progress.BUILD))  # cold, unless the snapshot is this code's
        progress.step(progress.CHECK)
        h = snapshot.head(keep)
    if keep is not None and h is not None:
        progress.plan((*progress.BUILD, progress.RESTORE))
        try:
            live = Live(rig, emit, ball=h["ball"], powered=h["on"], background=True)
            progress.step(progress.RESTORE)
            snapshot.restore(live, keep)
            live.keep = keep
            if live.gate.paused:
                live.still = live._frame()  # what a page joining is shown
            print(f"live session restored at t {live.plant.t:.3f} s (kept {time.time() - h['saved']:.0f} s ago)",
                  flush=True)
            return live
        except Exception as e:  # noqa: BLE001 — not restorable: cold, as before
            print(f"live snapshot not restored ({type(e).__name__}: {e}): cold boot", flush=True)
            snapshot.discard(keep)
            if live is not None:
                live.stop()  # its motion space's sessions (no thread yet)
    if h is not None or keep is None:
        progress.plan(progress.BUILD)
    live = Live(rig, emit, background=True)
    live.keep = keep
    return live


class Warming:
    """The pages waiting for the session's hello, told the build's steps; send(ws, text): Session's."""

    def __init__(self, send):
        self.send = send
        self.pages: set[web.WebSocketResponse] = set()
        self.last: str | None = None  # the build's latest step (its message) while one runs
        self.t0 = 0.0
        self.steps: tuple[str, ...] = ()  # the steps the build takes from here (progress.plan)

    def build(self, keep: Path | None, emit, loop: asyncio.AbstractEventLoop) -> Live:
        """build(), its steps told to the waiting pages; in an executor thread."""
        self.t0 = time.monotonic()

        def soon(fn, *args):  # on the loop, unless it has closed (the server shut down meanwhile)
            if not loop.is_closed():
                try:
                    loop.call_soon_threadsafe(fn, *args)
                except RuntimeError:  # closed between the check and the call
                    pass

        teller = SimpleNamespace(plan=lambda steps: soon(self._plan, steps),
                                 step=lambda name: soon(self._step, name, time.monotonic()))
        try:
            with progress.told(teller):
                return build(keep, emit)
        finally:
            soon(self._done)

    def _plan(self, steps: tuple[str, ...]) -> None:
        self.steps = steps

    def _step(self, name: str, at: float) -> None:
        if name not in self.steps:
            return  # not planned (a build that says no plan): nothing to place it in
        self.last = json.dumps({"type": "warming", "step": self.steps.index(name), "of": len(self.steps),
                                "name": name, "t": round(at - self.t0, 3)})
        for ws in self.pages:
            self.send(ws, self.last)

    def _done(self) -> None:
        self.last, self.steps = None, ()

    def wait(self, ws: web.WebSocketResponse) -> None:
        """`ws` waits for its hello: told the build's latest step now, and the next ones."""
        self.pages.add(ws)
        if self.last is not None:
            self.send(ws, self.last)

    def joined(self, ws: web.WebSocketResponse) -> None:
        self.pages.discard(ws)

