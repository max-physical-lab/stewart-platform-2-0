"""The host's geometric safety: where the operator sends the platform is
certified in the motion space before the host goes there.

The motion space is web/motion's predicate (twin/space.py: one node process,
a platform cursor per Space): every leg closes, every joint within its range
(R1 is the mechanical stop: a crank driven past it stalls and trips 0x9D),
no part collision. A query costs 2.3 ms (kinematic) to 36 ms (with the
meshes): fine per operator command, far too slow per 800 Hz tick; so
geometry is certified before execution and timing only chooses when:
- stream: each target is walked from the last certified one (kinematic: the
  joint ranges, which carry the swept part contacts as R1 limits); the host
  streams to where the walk stopped, and reports why (`limit`). The stream
  filter's path between two certified poses is not a straight line while
  it turns (ASSUMED within the space's margin, motion_space.json `margin`).
- move: the straight line from the setpoint, with the meshes, at Go (and
  the way home a Script run or Balance plans first); a move that stops
  short is refused, with how far it gets. Moves walk a platform of their
  own: a refusal leaves the stream's cursor and limit as they were.
- a way out: a platform resting outside the space (a cold machine on its R1
  stops, a released one collapsed onto its parts) can only move by leaving
  what it rests on. The line to the target (which must be in the space) is
  sampled from the setpoint (WAY_STEP) on the nominal geometry (no error
  ball: Space.report) until a sample is in the space, the error ball too;
  from there the rest of the line is certified as any move. Up to there no
  part may touch another, nothing new may come under the margin or past a
  range, and nothing may get worse than it has been (each clearance and
  joint against its best so far: a ratchet, CLOSING once). Between samples
  it is ASSUMED to hold: parts move up to ~0.5 mm between them (0.81 mm
  measured at 0.25 mm / 0.25°, the yaw collapse's way home).
  A stream does not start outside the space: Move it back in first.
Scripts are certified once (web/sim/scenarios.js walked in tests/space.test.mjs,
host/scripts.py pinned to them in tests/test_space.py);
the balancer's tilt stays inside its cap (balance/control.py).
The space must be the one the plant's MJCF was built for (signature).
"""

from __future__ import annotations

import math
import re

import numpy as np

from twin.space import Space


WAY_STEP = (0.15, 0.15)  # mm, deg: the most any coordinate moves between two samples of a way out
CLOSING = (0.01, 0.002)  # mm of clearance, deg of joint: more than this is closing in (the meshes' noise)


def deficits(report: dict, margin: float) -> dict:
    """What keeps a pose out of the space at nominal geometry (Space.report): {('pair', a, b):
    mm short of the margin, ('joint', leg, joint): deg past the range}."""
    out = {("pair", p["a"], p["b"]): margin - p["d"] for p in report["pairs"] if p["d"] < margin}
    out.update({("joint", j["leg"], j["joint"]): j["past"] for j in report["joints"]})
    return out


def _part(name: str) -> str:
    return re.sub(r"^legs/leg_(\d+)/", r"L\1 ", name)  # as web/motion/kinematic.js stopText


def closing(best: dict, now: dict) -> str | None:
    """Why `now` is not leaving (deficits against `best`, each the least it has been):
    a new one, or one grown past its best; None if leaving."""
    for k, v in now.items():
        what = f"{_part(k[1])} × {_part(k[2])}" if k[0] == "pair" else f"L{k[1]} {k[2]}"
        if k not in best:
            return f"{what} closes in"
        if v > best[k] + CLOSING[k[0] == "joint"]:
            return f"{what} closes in ({best[k]:.3f} -> {v:.3f} {'mm short' if k[0] == 'pair' else 'deg past'})"
    return None


class Safety:
    def __init__(self, signature: str | None = None, space: Space | None = None):
        self.owns = space is None  # close() ends only the sessions Safety opened
        self.space = space or Space()
        if signature is not None and self.space.srv.signature != signature:
            raise RuntimeError(f"motion space {self.space.srv.signature} is not the plant's {signature}: npm run space")
        self.mover = Space(self.space.srv)  # moves are certified on this one: the stream's platform stays put
        self.cursor = np.zeros(6)  # the last certified pose (the Space's platform is there)
        self.limit: str | None = None  # why the last stream target was cut short

    def close(self) -> None:
        """End the sessions Safety opened on the space server (a given `space` is its caller's)."""
        if self.owns:
            self.space.close()
        self.mover.close()

    def start(self, pose) -> None:
        """A stream starts at the host's setpoint, which must be in the space, the
        meshes too (ValueError: outside it, a move takes the way out). Its walks are
        kinematic: a collapsed platform can pass them with its legs touching."""
        m = self.mover  # checked on the movers' platform: a refusal leaves the stream's where it was
        m.reset()
        m.forget()
        stop = m.check(pose)
        if stop is not None:
            raise ValueError(f"the platform is outside the motion space ({stop['text']}): Move it back in first")
        self.space.reset()
        self.space.check(pose, meshes=False)  # the stream's platform there (it passed the meshes too)
        self.cursor, self.limit = np.asarray(pose, float).copy(), None

    def stream(self, target) -> np.ndarray:
        """The certified pose toward `target`: the target if reachable, else where the walk stopped."""
        w = self.space.segment(target, meshes=False)
        self.cursor, self.limit = w.pose, None if w.stop is None else w.stop["text"]
        return self.cursor.copy()

    def move(self, start, target) -> None:
        """Refuse (ValueError) a straight move that leaves the space."""
        m = self.mover
        m.reset()
        m.forget()  # its verdict its own: near a boundary a memo of earlier walks can let it farther (twin/space.py)
        if m.check(start) is not None:  # resting outside the space: on its stops, or collapsed onto its parts
            self._way_out(start, target)
            self.limit = None
            return
        w = m.segment(target, meshes=True)
        if w.stop is not None:
            end = ", ".join(f"{x:.1f}" for x in w.pose)
            raise ValueError(f"the move leaves the motion space at {100 * w.u:.0f} % ({w.stop['text']}); "
                             f"it gets as far as [{end}]")
        self.limit = None

    def _way_out(self, start, target) -> None:
        """Refuse (ValueError) a move from outside the space unless it only leaves what it rests on."""
        m = self.mover
        stop = m.check(target)
        if stop is not None:
            raise ValueError(f"the target is outside the motion space ({stop['text']})")
        a = np.asarray(start, float)
        d = np.asarray(target, float) - a
        n = max(1, math.ceil(max(np.abs(d[:3]).max() / WAY_STEP[0], np.abs(d[3:]).max() / WAY_STEP[1])))
        m.reset()
        best = None
        for k in range(n + 1):
            x, at = a + d * k / n, f"{100 * k / n:.0f} %"
            rep = m.report(x)
            if "reach" in rep:
                raise ValueError(f"the way out leaves the legs' reach (leg {rep['reach']}) at {at}")
            touch = [p for p in rep["pairs"] if p["d"] <= 0]
            if touch:  # how deep is not measured: no way out through a contact
                raise ValueError(f"the way out has {_part(touch[0]['a'])} × {_part(touch[0]['b'])} touching at {at}")
            now = deficits(rep, m.margin)
            why = None if best is None else closing(best, now)
            if why:
                raise ValueError(f"the platform rests outside the motion space and this move does not leave it: "
                                 f"{why} at {at}")
            best = now if best is None else {key: min(best[key], v) for key, v in now.items()}
            if not now and m.check(x) is None:  # in the space, the error ball too: the rest as any move
                w = m.segment(target, meshes=True)
                if w.stop is not None:
                    raise ValueError(f"the way out leaves the motion space again ({w.stop['text']})")
                return
        raise ValueError("the way out never enters the motion space")  # the target is in it: not reached
