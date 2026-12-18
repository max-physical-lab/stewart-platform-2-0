"""The shadow's engine: a simulator fed the bytes that crossed a real machine's link, offline (host/shadow/replay.py: a raw log's
records, in this process). `Shadow(rig, cal, opts)` builds the machine; `feed(records, theta)` replays the records and the windows
it completes are `win.last` (the residuals: host/shadow/metrics.py).

Time: the shadow's plant time is link time plus `shift` (the tape host's). The tape host sends what the real host sent, the
last real TARGET with tag ≤ t − shift − L_down (L_down = off − θ, the downlink's one-way delay, a 10 s sliding minimum),
through its machine's send (host/shadow/machine.py: the C firmware; the real encoder frame, as on the wire). Power commands are applied at their command time once
their REPLY is known (refused: skipped; none within REPLY_TIMEOUT: applied if the real state changed). The motor supply's switch (MPWR, not a
query) is applied the same way, answered by its MPWRST (or a refusing REPLY); with no answer in REPLY_TIMEOUT it is not applied and noted: no event
says what the G474 did with it (the HEALTH tail is not replayed). A reboot is skipped
(the shadow has no per-leg boot) and noted. Anchors (host/shadow/anchor.py) pull the shadow onto the real readings; the plant
runs PULL_S + HOLD_S meanwhile and the shift grows by it. During the masked settling interval the command blends from
the anchor reading back to the current recorded target. Residuals (host/shadow/metrics.py) are scored at the real read
times against the shadow's crank truth, recorded at every host tick. A call simulates up to its newest record, however long that
takes in wall time: the result is the log's alone (#1066). Across a gap of more than CATCH_UP s in the records it skips ahead (masked
`behind`) and anchors again.
Not replayed: after a silence fault the real G474 forgets every leg's q (`fw_q_forget`) and refuses enable/release
with qok_bad until each leg reboots, and the shadow skips reboots. Those readings are masked (the machine is not on) until the next anchor. Nor a host-silence hold (SC3 #1199): the tape host sends
every tick, so the shadow's firmware never holds; while the real G474 holds, the log has no TARGET and the shadow holds the last one."""

from __future__ import annotations

import math
import os
from collections import deque

import numpy as np

from core.profile import along
from host.clock.model import ClockModel
from host.session.host import Host
from host.base.rate import HOST_HZ
from host.session.runner import Runner

from . import machine as shm
from .anchor import HOLD_S, PULL_S, SETTLE_S, STILL, Anchors, Pull
from .events import Events, Power, Reply, Status, Supply, SupplyState, Target
from .metrics import Windows
from host.link import wire
from host.base.linkvocab import REPLY_TIMEOUT

LEAD = 0.02  # link s the plant stays behind the newest record (a STATUS in flight may still come)
CHUNK = 0.01  # link s simulated between looks at the events
TRUTH = 8192  # crank-truth samples kept (~10 s at 800 Hz)
LDOWN_S, CATCH_UP = 10.0, 1.5  # s: L_down's minimum, the lag that skips ahead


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
        if self.pull is not None and t < self.pull.end:
            return self.pull(t)
        due = t - self.shift - self.delay
        while self.targets and self.targets[0][0] <= due:
            self.q = self.targets.popleft()[1]
        if self.pull is not None:
            # The encoder and the first command can differ even at rest. A step here faults the simulated drives.
            if self.q is None:
                return self.pull.q_to
            if t < self.pull.end + SETTLE_S:
                return along(self.pull.q_to, self.q, (t - self.pull.end) / SETTLE_S)
            self.pull = None
        return status.q if self.q is None else self.q  # nothing sent yet: hold where it reads


class Shadow:
    def __init__(self, rig: dict | None, cal=None, opts: dict | None = None):
        o = {"seed": 0, "mode": "window", "every": 2.0, "nice": 10, **(opts or {})}
        if o["nice"]:
            os.nice(o["nice"])
        self.p, self.m = shm.build(np.random.default_rng(o["seed"]), cal=cal)
        self.cal = np.zeros(6) if cal is None else np.asarray(cal, float)
        self.tape = TapeHost()
        self.runner = Runner(self.tape, self.m, None, link=None)  # type: ignore[arg-type] — the tape host is the Host here
        self.runner.on_tick.append(self._record)
        self.truth_t = np.full(TRUTH, -np.inf)
        self.truth_q = np.zeros((TRUTH, 6))
        self.k = 0
        self.recording = True
        self.fk = Host(rig).fk if rig else None
        self.events, self.anchors = Events(), Anchors(o["mode"], o["every"])
        self.win = Windows(fk=self.fk)
        self.switches: deque[tuple[float, np.ndarray]] = (
            deque()
        )  # (link time, zero error): the host's later calibrations, by time
        self.started = self.met = False  # the link's first record seen; the real machine's first reading
        self.latest = -math.inf  # link s of the newest record
        self.commands: list[
            list
        ] = []  # [Power or Supply, ok: bool | None, the real state before (a Power)]: applied once answered
        self.statuses: deque[Status] = deque()
        self.real: Status | None = None
        self.prev: Status | None = None  # the reading before it (the legs' rates)
        self.ldown: deque[tuple[float, float]] = deque()
        self.skipped: list[str] = []  # what the shadow did not replay (reboots, refused commands)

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
        except ValueError as e:  # the shadow's own machine refused it: not replayed, and noted
            self.skipped.append(f"{action} refused ({e})")

    def _apply_command(self, e: Power | Supply) -> None:
        """An answered command on the shadow's machine, through the machine's owner of it: a power action (CMachine.power), or the motor
        supply's switch (CMachine.motor_power: the C firmware's MPWR, its drives unpowered on an OFF)."""
        if not isinstance(e, Supply):
            self._apply(e.action)
            return
        try:
            self.m.motor_power(e.level)
        except (
            ValueError
        ) as err:  # the shadow's own machine refused it (an ON inside its off-dwell): not replayed, and noted
            self.skipped.append(f"motor power {e.level} refused ({err})")

    def _anchor(self) -> None:
        real = self.real
        assert real is not None
        self.recording = False
        # Start the commanded path where the previous command ended. The encoder can still be overshooting it.
        here = self.tape.q if self.tape.q is not None else shm.encoders(self.p, self.m)
        pull = self.tape.pull = Pull(
            self.p.t, here, np.where(np.isfinite(real.q), real.q, here)
        )  # (a leg not read: stays)
        self.runner.advance(pull.end)
        self.recording = True
        self.tape.shift += PULL_S + HOLD_S

    def switch_cal(self, t: float, cal) -> None:
        """The host took another calibration at link time `t` (its `calibration` event): the zero error from then on. Given in time order."""
        self.switches.append((t, np.asarray(cal, float)))

    # ---- the events ----
    def _take(self, e) -> None:
        if isinstance(e, Target):
            self.tape.push(e.tag, e.q)
        elif isinstance(e, Power):
            if e.action == "reboot":
                self.skipped.append(f"reboot leg {e.leg} at {e.t:.3f}")
            else:
                self.commands.append([e, None, self.real.state if self.real else None])
        elif isinstance(e, Supply):
            if e.level != wire.MPWR_QUERY:  # an ask changes nothing
                self.commands.append([e, None, None])
        elif isinstance(e, Reply):
            self._answered(e.seq, e.ok)
        elif isinstance(e, SupplyState):  # the G474 took the switch: its MPWRST answers the MPWR
            self._answered(e.seq, True)
        elif isinstance(e, Status):
            self.statuses.append(e)
            if self.real is not None and e.state != self.real.state and e.state == "on":
                self.anchors.want(self.t, "power")
            self.prev, self.real = self.real, e

    def _answered(self, seq: int, ok: bool) -> None:
        for c in self.commands:
            if c[0].seq == seq:
                c[1] = ok

    def _unanswered(self, c: list) -> bool:
        """Whether a command with no answer in REPLY_TIMEOUT took effect: a power command, by what the real machine did; a motor supply's
        switch, not (no event says what the G474 did with it: noted, not replayed)."""
        e, _, before = c
        if isinstance(e, Supply):
            self.skipped.append(f"motor power {e.level} at {e.t:.3f}: no answer, not replayed")
            return False
        return self.real is not None and self.real.state != before

    def _commands_due(self) -> float:
        """Apply the calibrations and the answered commands that are due; the link time the plant stops at next (inf: none)."""
        while self.switches and self.switches[0][0] <= self.t:
            self.cal = self.switches.popleft()[1]
            self.m.set_zero(self.cal)
        barrier = self.switches[0][0] if self.switches else math.inf
        for c in list(self.commands):
            e, ok, _ = c
            if ok is None and self.latest - e.t >= REPLY_TIMEOUT:  # no reply: see _unanswered
                ok = c[1] = self._unanswered(c)
            if ok is not None and e.t <= self.t:
                self.commands.remove(c)
                if ok:
                    self._apply_command(e)
            else:  # unanswered: wait at it; answered, later: simulate up to it, no further in one go
                barrier = min(barrier, e.t)
        return barrier

    def _score(self, theta: float) -> None:
        while self.statuses:
            s = self.statuses[0]
            if (
                s.stamp - theta > self.t
            ).any():  # a read still ahead of the plant; a NaN stamp (no reading) waits for nothing
                return
            self.statuses.popleft()
            off = s.state != "on" or self.m.status().state != "on"
            why = "off" if off else "settle" if self.anchors.settling(self.t) else None
            self.win.add(s, theta, self.crank_at, self.cal, why)

    def _ingest(self, records, theta: float | ClockModel) -> float:
        if not self.started and records:
            self.tape.shift, self.started = self.p.t - records[0][0], True
        for e in self.events.iter_events(records):
            if isinstance(theta, ClockModel) and isinstance(e, Status):
                theta.sample(e.t_rx, e.now, e.off)
            self._take(e)
        return theta.theta if isinstance(theta, ClockModel) else theta

    def feed(self, records, theta: float | ClockModel) -> None:
        """Replays `records` (link time, direction, bytes) at host-to-link offset `theta`, then simulates up to the newest record; the
        windows it completes are in `win`. With a clock, use the offset after the group's last STATUS."""
        theta = self._ingest(records, theta)
        if (
            self.real is not None and not self.met
        ):  # its first reading: on, an anchor pulls it there; else it lets go too
            self.met = True
            if self.real.state != "on":
                self._apply("release")
        self.latest = max([self.latest, *(r[0] for r in records)])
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
        while True:
            goal = min(self.latest - LEAD, self._commands_due())
            if self.t >= goal:
                break
            r = self.real
            still = (
                r is not None
                and r.state == "on"
                and r.qok == 0x3F
                and self.m.status().state == "on"
                and self._rates_below(STILL)
            )
            if r is not None and r.state == "on" and self.anchors.due(self.t, still):
                self._anchor()
            self.runner.advance(self.p.t + min(CHUNK, goal - self.t))
            self._score(theta)

    def _rates_below(self, limit: float) -> bool:
        a, b = self.prev, self.real
        if a is None or b is None:
            return True  # no two readings to tell: taken as still
        dt = b.stamp - a.stamp
        moved = np.isfinite(dt) & (dt > 0) & np.isfinite(b.q - a.q)
        return bool(np.all(np.abs((b.q - a.q)[moved] / dt[moved]) < limit))
