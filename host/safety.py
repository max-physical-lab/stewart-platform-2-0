"""The host's geometric safety: where the operator sends the platform is
certified in the motion space before the host goes there.

The motion space is web/motion's predicate (twin/space.py: one node process,
a platform cursor per Space): every leg closes, every joint within its range
(R1 is the mechanical stop: a crank driven past it stalls and trips 0x9D),
no part collision. A query costs 2.3 ms (kinematic) to 36 ms (with the
meshes): fine per operator command, far too slow per 800 Hz tick; so
geometry is certified before execution and timing only chooses when:
- stream: each target is walked from the last certified one on the fast
  mesh wall (space/project.py: the meshes by their bounds alone, every pose
  it passes the mesh test passes; the kinematic tables alone admitted the
  rod 2.7 mm into its motor block, docs/architecture.md); the host streams
  to where the walk stopped, and reports why (`limit`). The walks run off
  the session's thread in the server (host/wallgate.py: 1–20 ms a target), so a
  certified pose comes back a few ms after its target (poll), and every one
  is handed to the host in order, one a poll: the chain the walks certified
  is the host's, each walked from the last. A stream is anchored where the
  host comes to rest (start): a refused start or a dead gate leaves it
  unanchored, the next target starts it anew; a move under the stream holds
  its targets until it ends (host/commands.py). The stream filter's path
  between two certified poses is not a straight line while it turns
  (ASSUMED within the space's margin, motion_space.json `margin`).
- move: the straight line from the setpoint, with the meshes, at Go (and
  the way home a Script run or Balance plans first); a move that stops
  short is refused, with how far it gets. Moves walk a platform of their
  own: a refusal leaves the stream's chain and limit as they were.
- a way out: a platform resting outside the space (a cold machine on its R1
  stops, a released one collapsed onto its parts) can only move by leaving
  what it rests on (host/wayout.py): the line to the target (in the space) is
  sampled from the setpoint on the nominal geometry until a sample is in the
  space with the error ball too; the rest of the line is certified from there
  as any move. Up to there only the nominal geometry must improve: inside the
  error band, a deeper error-ball violation is not ratcheted. A way out costs
  seconds (4–16 s on felix: the samples' reports and checks, then the last
  segment), so the live session walks it off its thread while the host holds
  (host/certify.py; `outside` tells it is one; `cancelled` stops it between samples).
  A stream does not start outside the space: entering Stream there takes the
  way out to home first (host/live.py), its targets waiting until it is in.
Scripts are certified once (web/sim/scenarios.js walked in tests/space.test.mjs,
host/scripts.py pinned to them in tests/test_space.py);
the balancer's tilt stays inside its cap (balance/control.py).
The space must be the one the plant's MJCF was built for (signature).
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np

from space.space import FAST
from twin.space import Space

from .wallgate import WallGate
from .wayout import WAY_STEP, Exit


class BetweenWalls(ValueError):
    """In the mesh test's space but short of the fast wall's: a move inward first (the way out is for outside)."""


class Safety:
    def __init__(self, signature: str | None = None, space: Space | None = None, background: bool = False):
        self.owns = space is None  # close() ends only the sessions Safety opened
        self.space = space or Space()
        if signature is not None and self.space.srv.signature != signature:
            raise RuntimeError(f"motion space {self.space.srv.signature} is not the plant's {signature}: npm run space")
        self.mover = Space(self.space.srv)  # moves are certified on this one: the stream's platform stays put
        self.cursor = np.zeros(6)  # the last certified stream pose handed on
        self.limit: str | None = None  # why the last stream target was cut short
        self.anchored = False  # a stream started (start) and not ended since: its targets walk on
        self.chain: deque = deque()  # certified stream poses back from the gate, not yet handed on
        self.wall = WallGate(background, signature)  # the stream's walks and the slider ranges (host/wallgate.py)
        self.replies: list = []  # the gate's other replies since the last poll (ranges, errors)

    def close(self) -> None:
        """End the sessions Safety opened on the space server (a given `space` is its caller's)."""
        if self.owns:
            self.space.close()
        self.mover.close()
        self.wall.close()

    def start(self, pose) -> None:
        """A stream starts where the host comes to rest (`pose`), which must be in
        the space, the meshes too (ValueError: outside, a move takes the way out),
        and on the fast wall its walks keep to (BetweenWalls: a move inward first;
        one fast check here, ~5 ms, once per stream)."""
        self.leave()
        m = self.mover  # checked on the movers' platform: a refusal leaves the stream's where it was
        m.reset()
        stop = m.check(pose)
        if stop is not None:
            raise ValueError(f"the platform is outside the motion space ({stop['text']}): Move it back in first")
        self.space.reset()
        stop = self.space.check(pose, meshes=FAST)
        if stop is not None:  # in the mesh test's space, short of its bounds' (they are lower bounds)
            raise BetweenWalls(f"the platform is past the fast wall ({stop['text']}): Move it inward first")
        self.wall.start(pose)
        self.cursor, self.anchored = np.asarray(pose, float).copy(), True

    def leave(self) -> None:
        """The stream is over (another mode, a new start): its poses still on the way are dropped."""
        self.wall.leave()
        self.anchored, self.limit = False, None
        self.chain.clear()

    def stream(self, target) -> np.ndarray | None:
        """Walk toward `target` (host/wallgate.py): the next certified pose to hand on
        (the target if reachable, else where the walk stopped); None if none is back yet."""
        if not self.anchored:
            raise ValueError("the stream has no start: start it where the host rests")
        self.wall.stream(target)
        return self.poll()

    def poll(self) -> np.ndarray | None:
        """The oldest certified stream pose back and not handed on (cursor and limit
        with it), None if none; the gate's other replies go to `replies`. A refused
        start or a dead gate ends the stream (unanchored: the next target restarts it)."""
        for msg in self.wall.poll():
            if msg[0] == "streamed":
                self.chain.append(msg)
                continue
            if msg[0] == "error" and (msg[1] == "gate" or msg[1] == "start" and msg[3:] in ((), (self.wall.gen,))):
                self.leave()  # this stream's start refused, or the gate gone
            self.replies.append(msg)
        if not self.chain:
            return None
        got = self.chain.popleft()
        self.cursor, self.limit = np.array(got[2], float), got[3]
        return self.cursor.copy()

    def outside(self, start) -> bool:
        """Resting outside the space: a move from `start` is a way out (seconds: host/certify.py)."""
        self.mover.reset()
        return self.mover.check(start) is not None

    def move(self, start, target, cancelled=lambda: False) -> None:
        """Refuse (ValueError) a straight move that leaves the space; a way out stops
        between its samples once `cancelled()` (ValueError too)."""
        m = self.mover
        m.reset()  # its verdict is the pose's alone, whatever was asked before (twin/space.py)
        if m.check(start) is not None:  # resting outside the space: on its stops, or collapsed onto its parts
            self._way_out(start, target, cancelled)
            self.limit = None
            return
        w = m.segment(target, meshes=True)
        if w.stop is not None:
            end = ", ".join(f"{x:.1f}" for x in w.pose)
            raise ValueError(f"the move leaves the motion space at {100 * w.u:.0f} % ({w.stop['text']}); "
                             f"it gets as far as [{end}]")
        self.limit = None

    def _way_out(self, start, target, cancelled) -> None:
        """Refuse (ValueError) a move from outside the space unless it only leaves what it rests on."""
        m = self.mover
        stop = m.check(target)
        if stop is not None:
            raise ValueError(f"the target is outside the motion space ({stop['text']})")
        a = np.asarray(start, float)
        d = np.asarray(target, float) - a
        n = max(1, math.ceil(max(np.abs(d[:3]).max() / WAY_STEP[0], np.abs(d[3:]).max() / WAY_STEP[1])))
        m.reset()
        rule = Exit(m.margin)
        for k in range(n + 1):
            if cancelled():
                raise ValueError(f"the way out was cancelled at {100 * k / n:.0f} %")
            x, at = a + d * k / n, f"{100 * k / n:.0f} %"
            rep = m.report(x)
            if "reach" in rep:
                raise ValueError(f"the way out leaves the legs' reach (leg {rep['reach']}) at {at}")
            why = rule.feed(rep)
            if why:
                raise ValueError(f"the platform rests outside the motion space and this move does not leave it: "
                                 f"{why} at {at}")
            if rule.clear and m.check(x) is None:  # in the space, the error ball too: the rest as any move
                w = m.segment(target, meshes=True)
                if w.stop is not None:
                    raise ValueError(f"the way out leaves the motion space again ({w.stop['text']})")
                return
        raise ValueError("the way out never enters the motion space")  # the target is in it: not reached
