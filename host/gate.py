"""Whether the live session runs (host/live.py, host/clock.py).

Two independent reasons stop it: nobody watching (`watched` false: no page
connected, host/server.py) and the user's Pause (`paused`: a sim command,
{type: sim, action: pause, on}; every page sees it, frames and hello
`sim.paused`). Stopped, the session thread parks on a condition (no
wake-ups: ~0 CPU), no simulated time passes and no frames go out; a way out
being certified in the worker process (host/certify.py) parks at its next sample
(`listeners`: the worker's own gate follows this one).
The state stays as it is: opening the gate continues from it at once, no
rebuild (while paused, commands: `admit`). Every change counts (`version`), so a thread doing something
before it waits (host/clock.py park) waits only if nothing changed meanwhile
(a Resume and a Pause while it worked: it looks again). `close()` opens it for
good (the session is stopping: whatever waits must see that)."""

from __future__ import annotations

import threading


class Gate:
    def __init__(self, watched: bool = True):
        self._cv = threading.Condition()
        self.watched, self.paused, self.closed = watched, False, False
        self.version = 0
        self.listeners: list = []  # f(open) after every change: a way out walked in another process (host/certify.py)

    def _set(self, **kw) -> None:
        with self._cv:
            for k, v in kw.items():
                setattr(self, k, v)
            self.version += 1
            self._cv.notify_all()
            now = self.open
        for f in self.listeners:
            f(now)

    def watch(self, on: bool) -> None:
        self._set(watched=on)

    def pause(self, on: bool) -> None:
        self._set(paused=on)

    def close(self) -> None:
        self._set(closed=True)

    def poke(self) -> None:
        """Nothing changed but a parked thread should look again (a command it takes while paused)."""
        self._set()

    @property
    def open(self) -> bool:
        return self.closed or (self.watched and not self.paused)

    def wait(self, version: int | None = None) -> None:
        """Until it opens, or (version given) until anything changed since that version."""
        with self._cv:
            self._cv.wait_for(lambda: self.open or (version is not None and self.version != version))

    def hold(self) -> bool:
        """For a walk's `cancelled` check: parks while the gate is shut; never cancels (False)."""
        if not self.open:
            self.wait()
        return False


# taken while paused (applied at once by the parked thread: no simulated time passes): the timescale, the
# Pitcher's preview, an undisturb (it only takes load off: lease.py FREE), Stop, Release, a script's Stop;
# the rest is refused (nothing moves to act on it). Verified: admit -> inbox -> park() runs _commands()
TAKEN = {("sim", "timescale"), ("sim", "preview"), ("sim", "undisturb"), ("power", "stop"), ("power", "release"),
         ("stopScript", None)}
KINDS = {"mode", "stream", "move", "script", "stopScript", "ranges", "return", "rally", "power", "sim"}  # host/commands.py run's
ACTED = "acted"  # admit's verdict for a Pause or Resume: done here, nothing queued


def admit(live, msg, page) -> bool | str:
    """Whether a page's command goes to the session's inbox (True), or ACTED: Pause and Resume act here, at once
    (the session thread may be parked); while paused only TAKEN goes (the caller pokes the gate), the rest is refused.
    A command is a JSON object with a string `type` of KINDS (and `action`, if any): anything else is refused here,
    before any set or comparison on the session thread takes it apart (and before it takes the lease: host/lease.py)."""
    kind = msg.get("type") if isinstance(msg, dict) else None
    act = msg.get("action") if isinstance(msg, dict) else None
    if not isinstance(kind, str) or not isinstance(act, (str, type(None))):
        what = type(msg).__name__ if not isinstance(msg, dict) else "an object without a string type and action"
        live._out({"type": "refused", "to": page, "re": None,
                   "message": f"a command is a JSON object with a string type (and action), not {what}"})
        return False
    if kind not in KINDS:
        live._out({"type": "refused", "to": page, "re": kind, "message": f"unknown command {kind!r}"})
        return False
    gate = live.gate
    if kind == "sim" and act == "pause":
        if not isinstance(msg.get("on"), bool):
            live._out({"type": "refused", "to": page, "re": "sim", "action": act, "message": "pause: on is true or false"})
        else:
            if not msg["on"]:
                live.still = None  # a page joining from now on is not shown the paused frame
            gate.pause(msg["on"])
            return ACTED
        return False
    if gate.paused and (kind, act if kind in ("sim", "power") else None) not in TAKEN:
        live._out({"type": "refused", "to": page, "re": kind, **({"action": act} if kind == "sim" else {}),
                   "message": "the simulation is paused: Resume first"})
        return False
    return True
