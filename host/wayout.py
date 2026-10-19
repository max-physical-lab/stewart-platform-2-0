"""The way out (host/safety.py): what a move from outside the motion space must do
along its line, sample by sample, on the nominal geometry (twin/space.py
Space.report: pairs under the margin with their clearance d, signed: −d is how
deep a pair in contact is, a lower bound (space/depth.py);
joints past their swept range), until a sample is in the space with the error
ball too.

- Contacts: the pairs touching at the start (d <= HOLD: the machine rests on
  them; on the real machine the FK's error can even show them a little into each
  other) must be off (d > HOLD) by the SEPARATE-th sample after the start and
  never touch again (d <= TOUCH); any other pair touching refuses. Until then a
  start's contact may not go deeper than it has been: its depth is a deficit
  like any other, ratcheted below. The depth is a lower bound and monotone only
  while shallow (space/depth.py: past half a thin part's thickness it falls, and
  faces crossing with no vertex inside read 0), so it does not replace
  SEPARATE: it refuses a press at once where SEPARATE would let ~1 mm of part
  motion pass. Past SEPARATE a pair still on is let on only while it is coming
  off, measured: never deeper than SHALLOW since the rest (shallower than any
  thin part's half: there the depth bound is monotone; a part pressed through
  one reads deeper first, 0.3 in tests/test_safety.py) and each sample at least
  FALL less deep than the one before, for LEAVE samples at most. The simulated
  machine sinks into what it rests on (soft contacts and joint limits: felix's
  deploy rested 0.18 mm into L1's crank yoke, its R1 0.49° past its range) and
  comes off that at ~0.034 mm a sample; a pair whose depth reads 0 (faces
  crossing) shows no progress and must be off by SEPARATE.
- Deficits (mm short of the margin, deg past a range) may not grow: each is held
  against its best so far (a ratchet) with CLOSING for the meshes' noise; a new one
  may appear only within CLOSING (a pair at the margin's edge), and that spends it:
  from then on it may not grow at all (each time it appears: gone and back, it is
  new again, capped the same).
Between samples (WAY_STEP) it is ASSUMED to hold: parts move up to ~0.5 mm between
them (0.81 mm measured at 0.25 mm / 0.25°, the yaw collapse's way home)."""

from __future__ import annotations

import re

from space.collide import on_meshes

WAY_STEP = (0.15, 0.15)  # mm, deg: the most any coordinate moves between two samples
CLOSING = (0.01, 0.002)  # mm of clearance, deg of joint: more than this is closing in (the meshes' noise)
TOUCH = 1e-3  # mm: a pair this close touches
HOLD = CLOSING[0]  # mm: a pair the start rests on, until it is farther than this (hysteresis over TOUCH)
SEPARATE = 2  # samples (each moves parts up to ~0.5 mm): what it rests on must be off by then, unless
FALL = 0.01  # mm a sample: ...it comes off at least this much each sample (measured progress)
SHALLOW = 0.25  # mm in at most, ever, while it does (the depth is a monotone lower bound only while shallow)
LEAVE = 40  # samples: and is off by then


def part(name: str) -> str:
    return re.sub(r"^legs/leg_(\d+)/", r"L\1 ", name)  # as web/motion/kinematic.js stopText


def deficits(report: dict, margin: float) -> dict:
    """What keeps a pose out of the space at nominal geometry: {('pair', a, b): mm short
    of the margin (more than the margin: that much into each other), ('joint', leg,
    joint): deg past the range}."""
    out = {}
    for p in report["pairs"]:  # the report's distances are the meshes'
        m = on_meshes(margin, p.get("slack"))
        if p["d"] < m:
            out[("pair", p["a"], p["b"])] = m - p["d"]
    out.update({("joint", j["leg"], j["joint"]): j["past"] for j in report["joints"]})
    return out


def rims(report: dict, margin: float) -> dict:
    """Each reported pair's margin on the meshes (space/collide.py on_meshes at its slack)."""
    return {("pair", p["a"], p["b"]): on_meshes(margin, p.get("slack")) for p in report["pairs"]}


def closing(best: dict, now: dict, rim: dict | None = None) -> str | None:
    """Why `now` is not leaving (deficits against `best`, each the least it has been):
    a new one, or one grown past its best; None if leaving. rim (rims): to say a
    pair's growth past its margin as its depth (the deficit then is rim − d with d < 0)."""
    for k, v in now.items():
        what = f"{part(k[1])} × {part(k[2])}" if k[0] == "pair" else f"L{k[1]} {k[2]}"
        tol = CLOSING[k[0] == "joint"]
        if k not in best:
            if v > tol:  # not a pair jittering at the margin's edge
                return f"{what} closes in"
        elif v > best[k] + tol:
            if k[0] == "pair" and rim is not None and v > rim[k]:
                m = rim[k]
                return f"{what} reads deeper ({v - m:.3f} mm in, at most {max(0.0, best[k] + tol - m):.3f}: a lower bound)"
            unit = "mm short" if k[0] == "pair" else "deg past"
            return f"{what} closes in ({v:.3f} {unit}, at most {best[k] + tol:.3f})"
    return None


class Exit:
    """The rule, fed one sample at a time (feed: why it is not leaving, or None)."""

    def __init__(self, margin: float):
        self.margin, self.best, self.held, self.k = margin, None, None, 0
        self.last: dict = {}  # each held pair's clearance at the last sample
        self.deepest: dict = {}  # and its least

    def feed(self, report: dict) -> str | None:
        """The next sample's `report`; why it is not leaving, or None."""
        d = {(p["a"], p["b"]): p["d"] for p in report["pairs"]}
        if self.held is None:
            self.held = {k for k, v in d.items() if v <= HOLD}  # what it rests on
        self.held &= {k for k, v in d.items() if v <= HOLD}  # once off, never again
        for a, b in sorted(k for k, v in d.items() if v <= TOUCH and k not in self.held):
            return f"{part(a)} × {part(b)} touching"
        now = deficits(report, self.margin)
        why = None if self.best is None else closing(self.best, now, rims(report, self.margin))
        if why:
            return why
        if self.held and self.k >= SEPARATE:
            slow = sorted(k for k in self.held
                          if self.k >= LEAVE or self.deepest[k] < -SHALLOW or d[k] - self.last[k] < FALL)
            if slow:
                a, b = slow[0]
                return f"{part(a)} × {part(b)} does not come off in {SEPARATE} samples (nor {FALL} mm less deep each)"
        self.last = {k: d[k] for k in self.held}
        self.deepest = {k: min(d[k], self.deepest.get(k, d[k])) for k in self.held}
        self.k += 1
        if self.best is None:
            self.best = now
        else:  # a new one's tolerance is spent: it may not grow from here
            self.best = {k: min(self.best[k], v) if k in self.best else v - CLOSING[k[0] == "joint"]
                         for k, v in now.items()}
        return None

    @property
    def clear(self) -> bool:
        """No nominal deficit at the last sample fed (False before the first)."""
        return self.best == {}
