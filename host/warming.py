"""The live session's build (host/server.py) and the pages waiting for it.

The build takes seconds: a cold one ~3–5 s on felix (the motion space, the
ball's delay fit, the machine's fall), a restored one about as long (it
builds the same models, then reads the snapshot) — after every deploy or
restart. A page that connects meanwhile waits for its hello; one that asks
(/ws?progress=1: the control page) is told where the build is instead of
nothing: {type: warming, step, of, name, t}
(host/progress.py STEPS: step = its index, of = how many; t: s since the
build began), the latest at once on joining, each next as it starts."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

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
        progress.step("checking the snapshot")
        h = snapshot.head(keep)
    if h is not None:
        try:
            live = Live(rig, emit, ball=h["ball"], powered=h["on"], background=True)
            progress.step("restoring the snapshot")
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

    def build(self, keep: Path | None, emit, loop: asyncio.AbstractEventLoop) -> Live:
        """build(), its steps told to the waiting pages; in an executor thread."""
        self.t0 = time.monotonic()
        try:
            with progress.told(lambda name: loop.call_soon_threadsafe(self._step, name, time.monotonic())):
                return build(keep, emit)
        finally:
            loop.call_soon_threadsafe(self._done)

    def _step(self, name: str, at: float) -> None:
        self.last = json.dumps({"type": "warming", "step": progress.STEPS.index(name), "of": len(progress.STEPS),
                                "name": name, "t": round(at - self.t0, 3)})
        for ws in self.pages:
            self.send(ws, self.last)

    def _done(self) -> None:
        self.last = None

    def wait(self, ws: web.WebSocketResponse) -> None:
        """`ws` waits for its hello: told the build's latest step now, and the next ones."""
        self.pages.add(ws)
        if self.last is not None:
            self.send(ws, self.last)

    def joined(self, ws: web.WebSocketResponse) -> None:
        self.pages.discard(ws)

