"""Rally in the live session (host/automodes.py, host/commands.py `rally`): the wall rally's host mode (host/rallier.py,
docs/rally.md) with the pieces a session adds — the wall's setup from the page, the wall in the plant, and a tally.

The setup (`AIM`, set by {type: rally, distance?, azimuth?, height?, offset?}; mm, deg, mm, mm): the wall's distance
from the plate's center at home, its azimuth, the aim height H over the plate's top (docs/rally.md §3: D 300, H 800,
azimuth 270). `offset` is the simulated world's own: how far the real face stands from the taped distance (mm, + toward
the machine; the host believes `distance` and learns the face off each bounce, host/wallearn.py): the page shows what it
has learned (its offset from the taped face, the same sign). A new setup (any of the four) is a new mode: it is entered
again (home first, the belief and the tally begun anew). The wall exists in the plant only while the mode is Rally (`wall`).

The tally (`Tallied`, state()["rally"]): a rally is a run of strikes that connected; `hits` (all of them, since the mode
was entered), `streak` (this rally's), `best`, `last` (the length of the last one that ended) and `end` (how: "miss",
a strike the ball did not meet; "lost", a phantom reseed or no connected strike for TIMEOUT s). A rally that ended is
waited out as Return's gone ball: the next ball (the serve, a drop onto the plate) begins the next. `miss`: the last
strike's contact error, the host's own reading (the filter's ball nearest the strike's contact point, mm).
"""

from __future__ import annotations

import math

import numpy as np

from balance.ball import BALLS
from balance.wall import Wall
from catching.offtick import offtick
from rally.orbit import Setup

from .plan import plan_path
from .rallier import Rally
from .rate import RATE

AIM = {"distance": 300.0, "azimuth": 270.0, "height": 800.0, "offset": 0.0}  # mm, deg, mm, mm
RANGE = {"distance": (250.0, 600.0), "azimuth": (-360.0, 360.0), "height": (400.0, 1500.0), "offset": (-20.0, 20.0)}
# (the frame of the screened grid, docs/rally.md §3.1: D 0.25–0.6 m × H 0.4–1.5 m, not every cell of it plans (D 0.4 m needs H ≥ 1.25 m: the planner
# refuses the others); the offset is validated to ±5 mm only (docs/rally.md §4.4), the rest of ±20 is untested)
BALL = "tennis"  # the ball the rally's orbit and law were made for (docs/rally.md §5)
TIMEOUT = 2.0  # s without a connected strike: the rally is lost (a period is ~0.77 s; the recovery's dribble buys one)


def setup(aim: dict) -> Setup:
    """The host's belief: the taped wall (m inside)."""
    return Setup(Wall(distance=aim["distance"] * 1e-3, azimuth=aim["azimuth"]), aim["height"] * 1e-3)


def wall(live, mode: str | None) -> None:
    """The plant's wall: the world's own face (the taped distance − `offset`) while the mode is Rally, none else."""
    a = live.rally_aim
    live.plant.set_wall(Wall(distance=(a["distance"] - a["offset"]) * 1e-3, azimuth=a["azimuth"]) if mode == "rally" else None,
                        live.sensor.cam.center)


def configure(live, msg: dict, page=None) -> None:
    """{type: rally, distance?, azimuth?, height?, offset?}: the setup kept for the mode, in force at once if it is
    Rally's (a new orbit: entered again; refused with nothing changed if it cannot be)."""
    new = dict(live.rally_aim)
    for k, (lo, hi) in RANGE.items():
        if k in msg:
            x = msg[k]
            if not isinstance(x, (int, float)) or isinstance(x, bool) or not (math.isfinite(x) and lo <= x <= hi):
                raise ValueError(f"rally: {k} {x!r}: a number in [{lo:g}, {hi:g}]")
            new[k] = float(x)
    old, live.rally_aim = live.rally_aim, new
    if live.mode != "rally" or new == old:
        return
    try:
        live._set_mode("rally", page)  # (the offset too: a wall that moved mid-rally is no wall the host learned)
    except Exception:
        live.rally_aim = old
        raise
    if (job := live.certifier.job) is not None:  # the way home is certified on the worker: refused later (changed, cancelled, failed), the old setup back
        job.undo = lambda: setattr(live, "rally_aim", old) if live.rally_aim is new else None


def of(live, approach):
    """The live session's Rally (host/automodes.py offticks it): its ball and camera, home first (`approach`), as
    host/returner.py of; the wall set in the plant (`wall`) by the mode's entry (host/live.py _enter)."""
    if live.ball != BALL:
        raise ValueError(f"rally: the {live.ball} ball is not the rally's: it is planned for the {BALL} (choose it in the Pitcher)")
    home = np.asarray(live.plant.home, float)
    glide = lambda sp: plan_path(live.motion.planner, RATE, [np.asarray(sp, float), home], 0.5)
    r = LiveRally(BALLS[live.ball], live.sensor.cam, setup(live.rally_aim), approach=approach, base=live.plant.home, glide=glide)
    carry(live, r)
    return r


def carry(live, r: Rally) -> None:
    """The camera's learners outlive the mode's entry (docs/rally.md §4.13). The frames' noise (host/wallearn.py Noise: pixel and
    diameter) and the mount's tilt (host/tiltlearn.py TiltLearn: the serves' reads, the tilt in use) are properties of the
    camera and its mount, not of the wall: a slider that re-enters the mode (a new wall), or a visit to another mode, must not
    send the next serve in with the 0.6 px guess and no tilt (the first serve of an entry is the one that suffers them: the
    rest state's gate, the filter's R, §4.12). The wall's learners (place, e_w, the landing's bias) belong to the setup and
    start anew. Kept on the session (`live.rally_cam`); the learners themselves are the sessions' objects, shared by the
    entries one after the other (only the current mode's tick thread feeds them)."""
    kept: dict = live.__dict__.setdefault("rally_cam", {})
    f = r.flight
    if f.noise is not None:
        f.noise = kept.setdefault("noise", f.noise)
    if "tl" in kept:
        f.tl = kept["tl"]
        f.tl.faults = f.faults
        f.tl.end()  # (the serve the last entry left open is over)
        f.tilt = f.tl.tilt()
    else:
        kept["tl"] = f.tl


class Tallied(Rally):
    OFF_KEEP = Rally.OFF_KEEP | {"tally"}  # (the tick thread's own: not sent to the planner's worker)

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.tally = {"hits": 0, "streak": 0, "best": 0, "last": None, "end": None, "miss": None, "t": -np.inf, "rallies": 0}

    def pose(self, t: float, host) -> np.ndarray:
        out = super().pose(t, host)
        y = self.tally
        if y["streak"] and t - y["t"] > TIMEOUT:
            self._end("lost")
        return out

    def _reseed(self, st, host) -> None:
        """Rally's; the strike's contact error read before the filter starts over on its outcome, then counted."""
        miss = self._miss(st) if self.flight.at(st.t_c)["ok"] else None
        n = self.stats["reseed"]
        super()._reseed(st, host)
        y = self.tally
        y["miss"] = miss
        if self.stats["reseed"] == n:  # the ball did not meet it
            self._end("miss")
            return
        y["t"] = st.t_c
        if getattr(st, "kind", "rally") == "rally":
            y["hits"] += 1
            y["streak"] += 1
            y["end"] = None

    def frame(self, f, host) -> None:
        phantoms = self.stats["phantom"]
        super().frame(f, host)
        if self.stats["phantom"] > phantoms:
            self._end("lost")

    def _end(self, why: str) -> None:
        y = self.tally
        if y["streak"]:
            y["best"], y["last"], y["end"], y["streak"] = max(y["best"], y["streak"]), y["streak"], why, 0
            y["rallies"] += 1

    def state(self, t: float) -> dict:
        out = super().state(t)
        w, y = self.setup.wall, self.tally
        n, c = w.out(), self.cam.center
        face = float(n[0] * c[0] + n[1] * c[1]) - w.distance * 1e3 + self.wd[0]  # mm: {n·p = face}, the host's belief: the taped
        # face + what it has learned (wd: + toward the room)
        top = float(c[2] + self.z_b + self.cam.plate_top)
        out["rally"].update(
            {k: y[k] for k in ("hits", "streak", "last", "end", "miss", "rallies")}, best=max(y["best"], y["streak"]),
            wall={"n": [float(n[0]), float(n[1])], "d": face, "top": top, "aim": [
                float(c[0] + n[0] * (self.wd[0] - w.distance * 1e3)), float(c[1] + n[1] * (self.wd[0] - w.distance * 1e3)),
                top + self.setup.height * 1e3]},
            learn={"offset": self.wd[0], "sigma": float(np.sqrt(self.wd[1])), "nOffset": len(self.stats["wall"]), "ew": self.ew[0],
                   "ewSigma": float(np.sqrt(self.ew[1])), "nEw": len(self.stats["ew"]),
                   "tiltReads": len(self.flight.tl.reads), "faults": self.flight.faults.total,  # (faults: a learner that raised, ever)
                   "atRest": self.flight.rest})  # (a serve's ball not yet let go: host/wallrest.py)
        return out


LiveRally = offtick(Tallied)  # the live host's Rally (module level: tests swap it)


def warm() -> None:
    """Rally's modules imported and its planner called once on the nominal orbit's ball (its numba kernels loaded from the
    cache: ~4 s of imports and ~0.1 s of plan): the server's (host/report.py warm) and the planner process's (catching/
    offwire.py _serve), so the first serve is not planned late."""
    from balance.camera import Camera
    from catching.machine import assets
    from catching.traj import Path

    r = Rally(BALLS[BALL], Camera(assets()[0]), setup(AIM))
    x = r.planner.track[round((r.planner.nominal["t1"] + 0.06) / 1e-3)]
    r.planner.spin = x[6:9]
    r.planner.plan(0.015, tuple(Path(0.0, 0.0).cruise(0.01) for _ in range(3)), 0.0, x[:3] * 1e3, x[3:6] * 1e3)
