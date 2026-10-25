"""host/rallier.py Rally's learners (a mixin): the landing's bias (host/wallearn.py Aim), e_w and the wall's face from
each wall bounce (host/wallearn.py observe), the contacts' frames turned with a new mount tilt, and which strikes the
host could not fly as planned (`_clamped`: the bias learner's anti-windup)."""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING

import numpy as np

from rally import nbwall

from . import wallearn
from .returner import WINDOW

AIM_DT = 0.08  # s: a strike this close to when the one before planned it to come down is that one's landing
CLAMP_LEAD = 0.3  # s before a strike's contact from which a pose the host could not reach marks it clamped


class RallyLearn:
    if TYPE_CHECKING:
        from balance.ball import Ball
        from balance.camera import Camera
        from rally.orbit import Setup
        from rally.plan import Dribble, RallyPlanner
        from returning.plan import Strike

        from .rallier import RallySpec
        from .wallflight import WallFlight

        cam: Camera
        ball: Ball
        setup: Setup
        spec: RallySpec
        flight: WallFlight
        planner: RallyPlanner
        dribble: Dribble
        bias: wallearn.Aim | None
        strike: Strike | None
        past: deque
        struck: int
        stats: dict
        frames: deque
        T0: np.ndarray
        ew: tuple[float, float]
        ew_used: tuple | None
        wd: tuple[float, float]

    def _clamped(self, t: float, host) -> None:
        """The strike in force marked `clamped` when the host could not reach the pose it asked for (host/host.py
        `unreachable`: the last tick's, held at the last setpoint) within CLAMP_LEAD before its contact through its
        window: its landing says what the clamp did, not what the bias is (host/wallearn.py Aim anti-windup)."""
        st = self.strike
        if (st is None or host is None or not getattr(host, "unreachable", False)
                or not st.t_c - CLAMP_LEAD <= t <= st.t_c + WINDOW / 2):
            return
        if not getattr(st, "clamped", False):
            st.clamped = True  # pyright: ignore[reportAttributeAccessIssue]  (as kind, aimed: host/rallier.py _plan)
            self.stats["clamped"] = self.stats.get("clamped", 0) + 1

    def _turn(self, Rd) -> None:
        """The frames kept for the contacts' fits (host/retlearn.py) turned with a new mount tilt."""
        e = self.cam.eye
        self.frames = type(self.frames)(((t, e + Rd @ (z - e), Rd @ C @ Rd.T) for t, z, C in self.frames),
                                        maxlen=self.frames.maxlen)

    def _learn_aim(self, st) -> None:
        """The landing's bias (host/wallearn.py Aim): strike st's incoming ball (its plan at near range) says where the
        strike before it came down against where that one aimed; the planner aims against the bias from now."""
        prev = self.past[-1] if self.past else None
        if (self.bias is None or prev is None or self.struck < 2 or getattr(prev, "aimed", None) is None
                or getattr(prev, "kind", "") != "rally" or getattr(st, "kind", "") != "rally"
                or abs(st.t_c - prev.t_c - prev.tf) > AIM_DT):
            return  # (the serve's strike, a dribble, a ball lost and found: not the deadbeat's steady landing)
        if self.bias.take(self.bias.landing(st.C, st.v_in, self.T0[2]) - prev.aimed[:2],
                          clamped=bool(getattr(prev, "clamped", False))):
            self.planner.T = self.T0 - np.array([*self.bias.b, 0.0])
            self.stats["bias"].append(self.bias.b.tolist())

    def _ew(self) -> None:
        f = self.flight
        if f.wall_at is None or f.x is None or f.n < self.spec.ew_frames or self.ew_used == (f.resets, f.walls):
            return
        self.ew_used = (f.resets, f.walls)
        e_obs, d_obs = wallearn.observe(f, self.ball)
        if d_obs is not None and self.spec.wall_learn:
            m0 = self.wd[0]
            self.wd = wallearn.fuse(self.wd, m0 + d_obs, self.spec.wall_obs ** 2)  # (d_obs: off the face believed now)
            self.stats["wall"].append(m0 + d_obs)
            f.d += self.wd[0] - m0
            f.d_sigma = float(np.sqrt(self.wd[1]))
            for p in (self.planner, self.dribble):
                p.set_face(p.W[nbwall.D] + (self.wd[0] - m0) * 1e-3)
        if e_obs is None:
            return
        m, _ = self.ew = wallearn.fuse(self.ew, e_obs, (self.spec.ew_obs * self.setup.wall.e) ** 2)
        self.stats["ew"].append(e_obs)
        for p in (self.planner, self.dribble):
            p.set_wall(m)
        f.e = m
