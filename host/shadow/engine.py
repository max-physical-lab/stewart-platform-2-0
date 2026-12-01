"""The shadow's engine: a simulator fed the bytes that crossed a real machine's link, beside it.
A Worker factory (host/base/worker.py): `Shadow(rig, cal, opts)` builds once in the child; `feed(call, records, info)` replays the
wire tap's records (host/link/wiretap.py; offline: a raw log's) and returns the frame's `shadow` block.

Time: the shadow's plant time is link time plus `shift` (the tape host's). The tape host sends what the real host sent, the
last real TARGET with tag ≤ t − shift − L_down (L_down = off − θ, the downlink's one-way delay, a 10 s sliding minimum),
through its machine's send (host/shadow/machine.py: the C firmware; the real encoder frame, as on the wire). Power commands are applied at their command time once
their REPLY is known (refused: skipped; none within REPLY_TIMEOUT: applied if the real state changed); a reboot is skipped
(the shadow has no per-leg boot) and noted. Anchors (host/shadow/anchor.py) pull the shadow onto the real readings; the plant
runs PULL_S + HOLD_S meanwhile and the shift grows by it. Residuals (host/shadow/metrics.py) are scored at the real read
times against the shadow's crank truth, recorded at every host tick. A call simulates for at most BUDGET wall s; a shadow
more than CATCH_UP s behind skips ahead (masked `behind`) and anchors again.
Not replayed: after a silence fault the real G474 forgets every leg's q (`fw_q_forget`) and refuses enable/release
with qok_bad until each leg reboots, and the shadow skips reboots. Those readings are masked (the machine is not on) and
the block says `unmodeled: "qok_forget"` until the next anchor."""

from __future__ import annotations

import math
import os
import time
from collections import deque

import numpy as np

from plant import joints
from host.session.host import Host
from host.session.hostframe import drawn
from host.base.rate import HOST_HZ
from host.session.runner import Runner

from . import machine as shm
from .anchor import HOLD_S, PULL_S, STILL, Anchors, Pull
from .events import Events, Power, Reply, Status, Target
from .metrics import StateMachine, Windows

BUDGET = 0.035  # wall s a feed call may simulate
LEAD = 0.02  # link s the plant stays behind the newest record (a STATUS in flight may still come)
CHUNK = 0.01  # link s simulated between looks at the events
REPLY_TIMEOUT = 0.5  # s (host/link/linkcore.py REPLY_TIMEOUT): a power command's reply waited for
TRUTH = 8192  # crank-truth samples kept (~10 s at 800 Hz)
LDOWN_S, COVER_S, CATCH_UP = 10.0, 30.0, 1.5  # s: L_down's minimum, the coverage window, the lag that skips ahead


class TapeHost:
    """The real host, replayed: a Host for host/session/runner.py (rate, tick) that sends the real TARGETs (or an anchor's pull)."""

    def __init__(self, rate: float = HOST_HZ):
        self.rate, self.targets = rate, deque()
        self.q: np.ndarray | None = None
        self.shift = self.delay = 0.0  # plant s − link s; L_down
        self.pull: Pull | None = None

    def push(self, tag: float, q) -> None:
        self.targets.append((tag, np.asarray(q, float)))

    def tick(self, t: float, status) -> np.ndarray:
        if self.pull is not None:
            return self.pull(t)
        due = t - self.shift - self.delay
        while self.targets and self.targets[0][0] <= due:
            self.q = self.targets.popleft()[1]
        return status.q if self.q is None else self.q  # nothing sent yet: hold where it reads


class Shadow:
    def __init__(self, rig: dict | None, cal=None, opts: dict | None = None):
        o = {"seed": 0, "mode": "window", "every": 2.0, "threshold": None, "nice": 10, **(opts or {})}
        if o["nice"]:
            os.nice(o["nice"])
        self.p, self.m = shm.build(np.random.default_rng(o["seed"]), cal=cal, **(o.get("fit") or {}))  # fit: the calibrated plant (plantver)
        self.cal = np.zeros(6) if cal is None else np.asarray(cal, float)
        self.tape = TapeHost()
        self.runner = Runner(self.tape, self.m, None, link=None)  # type: ignore[arg-type] — the tape host is the Host here
        self.runner.on_tick.append(self._record)
        self.truth_t, self.truth_q, self.k, self.recording = np.full(TRUTH, -np.inf), np.zeros((TRUTH, 6)), 0, True
        self.fk = Host(rig).fk if rig else None
        self.events, self.anchors = Events(), Anchors(o["mode"], o["every"])
        self.win, self.sm = Windows(fk=self.fk), StateMachine(o["threshold"])
        self.started = self.met = False  # the link's first record seen; the real machine's first reading
        self.latest = -math.inf  # link s of the newest record
        self.powers: list[list] = []  # [Power, ok: bool | None, state before]
        self.statuses: deque[Status] = deque()
        self.real: Status | None = None
        self.prev: Status | None = None  # the reading before it (the legs' rates)
        self.ldown: deque[tuple[float, float]] = deque()
        self.refused: str | None = None
        self.unmodeled: str | None = None
        self.skipped: list[str] = []  # what the shadow did not replay (reboots)
        self.cover: deque[tuple[float, float]] = deque()  # (link s, link s simulated) per call

    # ---- the plant's side ----
    @property
    def t(self) -> float:
        """The link time the plant is at."""
        return self.p.t - self.tape.shift

    def _record(self, p) -> None:
        if self.recording:
            k = self.k % TRUTH
            self.truth_t[k], self.truth_q[k] = self.t, p.cranks()[0] - p.q0
            self.k += 1

    def crank_at(self, tau) -> np.ndarray | None:
        """The shadow's crank truth (rad from pose 0) at each leg's link time; None when the record does not reach."""
        n = min(self.k, TRUTH)
        if n < 2:
            return None
        idx = np.arange(self.k - n, self.k) % TRUTH
        t, q = self.truth_t[idx], self.truth_q[idx]
        tau = np.asarray(tau, float)
        if tau.min() < t[0] or tau.max() > t[-1]:
            return None
        return np.array([np.interp(tau[i], t, q[:, i]) for i in range(6)])

    def _apply(self, action: str) -> None:
        try:
            self.m.power(action)
        except ValueError as e:
            self.refused = f"{action} ({e})"

    def _anchor(self) -> None:
        real = self.real
        assert real is not None
        self.recording = False
        here = shm.encoders(self.p, self.m)
        pull = self.tape.pull = Pull(self.p.t, here, np.where(np.isfinite(real.q), real.q, here))  # (a leg not read: stays)
        self.runner.advance(pull.end)
        self.tape.pull, self.recording = None, True
        self.tape.shift += PULL_S + HOLD_S
        self.refused = self.unmodeled = None

    # ---- the events ----
    def _take(self, e) -> None:
        if isinstance(e, Target):
            self.tape.push(e.tag, e.q)
        elif isinstance(e, Power):
            if e.action == "reboot":
                self.skipped.append(f"reboot leg {e.leg} at {e.t:.3f}")
            else:
                self.powers.append([e, None, self.real.state if self.real else None])
        elif isinstance(e, Reply):
            for pw in self.powers:
                if pw[0].seq == e.seq:
                    pw[1] = e.ok
            if not e.ok and "qok" in e.text:
                self.unmodeled = "qok_forget"
        elif isinstance(e, Status):
            self.statuses.append(e)
            if self.real is not None and e.state != self.real.state and e.state == "on":
                self.anchors.want(self.t, "power")
            self.prev, self.real = self.real, e

    def _powers_due(self) -> float:
        """Apply the power commands that are due and answered; the link time the plant stops at next (inf: none)."""
        barrier = math.inf
        for pw in list(self.powers):
            e, ok, before = pw
            if ok is None and self.latest - e.t >= REPLY_TIMEOUT:  # no reply: what the real machine did says
                ok = pw[1] = self.real is not None and self.real.state != before
            if ok is not None and e.t <= self.t:
                self.powers.remove(pw)
                if ok:
                    self._apply(e.action)
            else:  # unanswered: wait at it; answered, later: simulate up to it, no further in one go
                barrier = min(barrier, e.t)
        return barrier

    def _score(self, theta: float, paused: bool) -> None:
        while self.statuses:
            s = self.statuses[0]
            if np.nanmax(s.stamp) - theta > self.t:
                return
            self.statuses.popleft()
            off = s.state != "on" or self.m.status().state != "on"
            why = "paused" if paused else "off" if off else "settle" if self.anchors.settling(self.t) else None
            self.win.add(s, theta, self.crank_at, self.cal, why)

    def feed(self, call, records, info: dict) -> dict:
        theta, paused = float(info.get("theta") or 0.0), bool(info.get("paused"))
        if not self.started and records:
            self.tape.shift, self.started = self.p.t - records[0][0], True
        for e in self.events.feed(records):
            self._take(e)
        if self.real is not None and not self.met:  # its first reading: on, an anchor pulls it there; else it lets go too
            self.met = True
            if self.real.state != "on":
                self._apply("release")
        self.latest = max([self.latest, *(r[0] for r in records)])
        if (cal := info.get("cal")) is not None and not np.allclose(cal, self.cal):  # a rezero or ORIGIN: nothing moves
            self.cal = np.asarray(cal, float)
            self.m.set_zero(self.cal)
            self.anchors.want(self.t, "zero")
        if info.get("gap"):
            self.anchors.want(self.t, "gap")
        if self.real is not None and math.isfinite(self.real.off):
            self.ldown.append((self.real.t_rx, self.real.off - theta))
            while self.ldown[0][0] < self.real.t_rx - LDOWN_S:
                self.ldown.popleft()
            self.tape.delay = max(0.0, min(x for _, x in self.ldown))
        if self.latest - self.t > CATCH_UP:  # too far behind: skip ahead, its readings unscored, and anchor again
            gap = self.latest - LEAD - self.t
            self.tape.shift -= gap
            while self.statuses and self.statuses[0].t_rx < self.t:
                self.win.samples.masked["behind"] += 6
                self.statuses.popleft()
            self.anchors.want(self.t, "behind")
        t0, w0 = self.t, time.perf_counter()
        while time.perf_counter() - w0 < BUDGET and not (call and call.cancelled()):
            goal = min(self.latest - LEAD, self._powers_due())
            if self.t >= goal:
                break
            r = self.real
            still = (r is not None and r.state == "on" and r.qok == 0x3F and self.m.status().state == "on"
                     and self._rates_below(STILL))
            if r is not None and r.state == "on" and self.anchors.due(self.t, still):
                self._anchor()
            self.runner.advance(self.p.t + min(CHUNK, goal - self.t))
            self._score(theta, paused)
        self.cover.append((self.latest, self.t - t0))
        while self.cover and self.cover[0][0] < self.latest - COVER_S:
            self.cover.popleft()
        return self.block(info, time.perf_counter() - w0, self.t - t0)

    def _rates_below(self, limit: float) -> bool:
        a, b = self.prev, self.real
        if a is None or b is None:
            return True  # no two readings to tell: taken as still
        dt = b.stamp - a.stamp
        moved = np.isfinite(dt) & (dt > 0) & np.isfinite(b.q - a.q)
        return bool(np.all(np.abs((b.q - a.q)[moved] / dt[moved]) < limit))

    def block(self, info: dict, wall: float, simulated: float) -> dict:
        """Builds the frame's `shadow` block."""
        p, t = self.p, self.t
        real = self.real
        on = real is not None and real.state == "on"
        state, why = self.sm.update(
            self.latest, warming=(on and self.anchors.last is None) or self.anchors.settling(t), paused=bool(info.get("paused")), real_state=real and real.state,
            shadow_state=self.m.status().state, last_status=real and real.t_rx, lag_s=self.latest - t,
            now=self.win.now(), refused=self.refused)
        last = self.win.last or {}
        span = self.cover[-1][0] - self.cover[0][0] if len(self.cover) > 1 else 0.0
        enc = shm.encoders(p, self.m)
        recent = info.get("recent") or {}
        return {"state": state, "why": why, "t": t, "lag_s": self.latest - t, "unmodeled": self.unmodeled,
                "q": [x for leg in joints.rounded(p.d.qpos[drawn(p).adr]) for x in leg],
                "hidden": {"pose": p.pose().tolist()}, "pose": None if self.fk is None else self.fk(enc + self.cal).tolist(),
                "res": {"now": self.win.now(), **{k: last.get(k) for k in ("q", "rms", "max", "bias", "pose", "delay_ms", "n")},
                        "window_s": last.get("window_s", self.win.every), "masked": dict(self.win.samples.masked)},
                "anchor": self.anchors.block(t), "skipped": len(self.skipped),
                "cost": {"rt": simulated / wall if wall > 0 else None,
                         "coverage": sum(s for _, s in list(self.cover)[1:]) / span if span > 0 else None,
                         "tick_p99_ms": recent.get("p99_ms"), "tap_dropped": info.get("tap_dropped")}}
