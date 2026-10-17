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
Scripts are certified once (web/sim/scenarios.js walked in tests/space.test.mjs,
host/scripts.py pinned to them in tests/test_space.py);
the balancer's tilt stays inside its cap (balance/control.py).
The space must be the one the plant's MJCF was built for (signature).
"""

from __future__ import annotations

import numpy as np

from twin.space import Space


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
        """A stream starts at the host's setpoint: the cursor goes as near it as the
        space allows (a platform lying on its stops is on the boundary)."""
        self.space.reset()
        self.cursor, self.limit = self.space.segment(pose, meshes=False).pose, None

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
        m.segment(start, meshes=False)  # as near the setpoint as the space allows (on the stops: its edge)
        w = m.segment(target, meshes=True)
        if w.stop is not None:
            end = ", ".join(f"{x:.1f}" for x in w.pose)
            raise ValueError(f"the move leaves the motion space at {100 * w.u:.0f} % ({w.stop['text']}); "
                             f"it gets as far as [{end}]")
        self.limit = None
