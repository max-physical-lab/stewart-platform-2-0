"""One SERVO42D as the bench found it (docs/hardware/servo42d-model.md; the
protection study bench/results/2026-10-17-servo42d-protection, "prot"):
the fitted vFOC cascade (hw/servo.py) inside the drive's own logic.
What the firmware (the G474's C, over the buses: host/emu/world.py) and the physics (plant/plant.py) see.
Units: motor shaft rad, rad/s, s. Coordinates: physical shaft θ (the
plant's, 0 at pose 0); 0x31 reads θ − zero; a command x means the physical
target x + zero + Δ (Δ: §5, unreadable).

Two timings. Lumped (no `clock`; what the JS sim and the fits use): each
command at `f5(t, ...)` acts after its delay, F5 `td` (the fit's: the bench's
one tick phase, below), the others SERVICE (reply 0.55–1.4 ms, id3 §3).
Clocked (`clock` = (period, phase): the live machine, frames off
hw/can.py): t is when the frame's last bit arrives; the drive serves one
frame per tick of its own clock (0.995 ms, §1 C1, FIFO, reads included:
`request`, whose reply leaves REPLY_PROC after the tick), a command acting at its tick, an F5 starting `dead` = td −
BENCH_SERVE after it: the bench sent every F5 0.25 ms after a 0x31 reply
(raw timestamps), so it was served BENCH_SERVE after its send and td is that
phase's delay; here the phase is the tick's (td − 0.09 … td + 0.90 ms from the send).
Frames wait in an RX queue of RX_DEPTH (K1 served 6 queued in order; the
cap ASSUMED): one arriving at a full queue is lost, the newest (ASSUMED,
as bxCAN/FDCAN without overwrite; `dropped`), unseen: it feeds no 0x98.
- F5 `f5`: absolute target. Dropped while tripped (prot §3); while
  disabled by F3 0 it is dropped too (ASSUMED: only the tripped case is
  measured).
- F3 `f3`: enable / disable. F3 0 is refused while running (the reference
  not at rest at the target, or |0x39| over the 0x95 band: §4 0xF1); F3 1
  is void while tripped (prot §3); F3 1 holds the current position: the
  lag it drops shifts Δ (§5 "清落後", prot §4: no catch-up after). Between
  0x3D and its re-enable, F3 1 enables at once in place of it (Δ shifted
  once, by the frozen 0x39) and F3 0 does nothing (ASSUMED: not measured).
- F7 `f7`: brake to rest in ~0.1 s (id3 §2), then hold there (the lag the
  stop drops does not shift Δ: ASSUMED, not measured). An F5 sent before
  it that has not acted yet is dropped (lumped; clocked, its dead < a tick):
  frames act in the order they arrive (ASSUMED: not measured).
- 0x92 `zero`: 0x31 reads 0 here; Δ = −0x39 (with a residual, every later
  absolute command is off by −0x39: id3 §2). Ignored while tripped
  (ASSUMED: not measured).
- 0x3D `clear`: only while tripped. The trip flag drops at once (≤80 ms
  measured); 1.32 s after it is sent the drive re-enables itself in place,
  the reference at the shaft (no catch-up), Δ shifted by the frozen 0x39
  (bus §5: unloaded; whether a shaft that moved while released shifts Δ by
  the frozen or the current lag is ASSUMED, as is 0x39 reading θ − the
  stale reference until then); requests served 215–315 ms after it are
  held back until then (prot §3, C5: deaf but queued).
Monitors, set by the firmware, each its own frame and replied to
(`set_stall` 0x9D, `set_silence` 0x98; 0 = off). A 0x9D write goes to the
drive's flash: its reply comes WRITE (4.75 ms) after it is served, ~5.4 ms after
it is sent as measured (the split ASSUMED), and the drive serves nothing
meanwhile (frames queue: prot §5); 0x00 reads it back
(`stall_config`). A new drive holds the manual's default, off (ASSUMED:
every plant's drives are fresh from the factory, so every cold boot writes):
- 0x9D stall: |0x39| > `stall_err` for `stall_time` + `stall_lag` in a row →
  tripped: disabled, shaft free, 0x39 frozen, LATCHED until 0x3D (prot §3).
- 0x98 silence: no frame for this drive (commands and reads alike, prot §6)
  for `silence` s → hard stop in place, still enabled, F5 target dropped.
One phase (#341, INFERRED from where a hung leg stood still, no phase current was ever measured): an Enable can leave one of the motor's two
phases without current. The torque is then the servo's times sin^2 of the electrical angle from `phase_off`: none at that shaft angle and every
half electrical turn from it (PHASE_PAIRS pole pairs: 0.225 deg of crank), so a slow move sticks there. `phase_next` arms it for the next F3 1
(host/emu/drivelink.py `one_phase`); the F3 0 after it ends it. None: both phases, the torque is the servo's.
Reads: 0x31 `read_pos`, 0x35 `read_abs` (single turn, untouched by 0x92
and Δ), 0x39 `read_err` (θ − reference; frozen while tripped), `tripped`
(0x3E). Not modeled: the 1.5–4° jolt at a re-enable, read quantization (0x31/
0x35 16384, 0x39 51200 per turn), 0x98's ~2 ms past its time (§6), lumped: one
frame per 0.995 ms tick (K1), acc > 0 catch-up past the speed cap (K3: the
fitted cascade clips at it). A disabled drive puts out no torque: the load
back-drives the shaft (plant/plant.py).
"""

from __future__ import annotations

import heapq
import math
from collections import deque

from hw.can import min_frame_time
from hw.servo import Servo


REENABLE = 1.32  # s after 0x3D (prot §3: 1.28–1.38)
DEAF = (0.215, 0.315)  # s after 0x3D: requests served then wait for the end of it
DRIVE_TICK = 0.995e-3  # s, the drive's command tick (servo42d-model §1)
ABS_AXIS = (
    16384  # F5's absAxis counts per motor turn (docs/hardware/g474-delivery.md §4.3; B9): the G474 sends whole ones
)
RX_DEPTH = 6  # frames waiting to be served (ASSUMED cap: K1 saw 6 served in order, deeper untested; manual: none)
BENCH_SERVE = 0.334e-3  # s, bench F5 send → its tick: a 0x31 reply is in 0.41 ms after a tick (REPLY_PROC + its wire), the F5 sent 0.25 later
BRAKE = 0.1  # s, F7 to a stop (id3 §2)
PHASE_PAIRS = 50  # pole pairs of the 1.8 deg stepper: electrical turns per turn of the shaft
STALL_SENT = 19.3e-3  # s, 0x9D trips this long after W counted from the send (21 trips, RMS 10 ms)
AT_TARGET = 200 / 65535 * 2 * math.pi  # rad, the 0x95 band (default 200)
AT_REST = 2 * math.pi / 60  # rad/s (1 RPM): the reference is at rest (it settles to ~1e-6, never exactly)
SERVICE = 0.65e-3  # s, median reply: when a non-motion command acts (id3 §3)
WRITE = 5.4e-3 - SERVICE  # s, a 0x9D write served → replied: its send → reply 5.4 ms (§1) less 0.65 (ASSUMED split)
REPLY_LATE = (
    50e-6,
    0.015,
)  # a drive's reply past its tick: half-normal sigma s (the board's tick-fit error scale), share of 0.2-1 ms uniform tails (the shape is assumed; only the share is measured) (host/emu/world.py `_late`)
REPLY_PROC = (
    0.55e-3 - min_frame_time(2) - min_frame_time(8)
)  # s (0.202), a read served → its reply on the wire: the least round trip (id3 §3) less both wires at their unstuffed least (ASSUMED: all of it after the tick)


def by_phase(a: float, theta: float, off: float | None) -> float:
    """The shaft acceleration `a` the servo asks for, as a drive with no current in one phase gives it (`phase_off`; None: both have theirs)."""
    if off is None:
        return a
    s = math.sin(PHASE_PAIRS * (theta - off))
    return a * s * s


class Drive:
    """The command and state logic of one drive. plant/bankview.py's DriveView is the same logic over a bank's
    arrays: it overrides only the transport (f5, _send, _at, _drop_f5_before, _servo_idle) and step."""

    def __init__(self, p: dict, td: float | None = None, abs0: float = 0.0, clock=None):
        self.servo = Servo(p, 0.0, 0.0)  # its delay is the drive's, below
        self.td = p["td"] if td is None else td
        self.stall_lag = STALL_SENT - p["td"]  # past W: the bench's lag from the send less its F5 delay
        self.clock = clock  # (period, phase) s: clocked; None: lumped
        if clock:
            self.period, self.next_tick = clock[0], clock[1]
            self.dead = self.td - BENCH_SERVE
        self.rx: deque = deque()  # clocked: (t arrived, n, f5?, fn(θ)) not served yet, RX_DEPTH at most
        self.dropped = 0  # clocked: frames lost to a full RX FIFO
        self.served = 0.0  # clocked: the tick the last request was served at
        self.busy = -math.inf  # clocked: writing its flash until then (a 0x9D): serves nothing
        self.abs0 = abs0  # rad: the magnet's angle at pose 0 (0x35 = (θ + abs0) mod 2π)
        self.queue: list = []  # heap of (t due, n, f5?, fn(θ)): commands in flight, served by due time then order
        self.n = 0
        self.enabled = self.tripped = self.stopped = self.braking = False
        self.zero_at, self.delta = 0.0, 0.0
        self.stall_err = self.stall_time = self.silence = 0.0
        self.over_since = self.reenable_at = None
        self.frozen = 0.0  # 0x39 when it tripped
        self.deaf = (math.inf, -math.inf)  # served in this window: held back to its end
        self.heard = 0.0  # t of the last frame for this drive
        self.theta = self.omega = 0.0  # the shaft at the last step
        self.refused = 0  # F3 0 refused while running (a firmware fault if it happens)
        self.phase_off = (
            None  # rad: enabled with one phase only, no torque at this shaft angle (and every half electrical turn)
        )
        self.phase_next: float | None = None  # rad: its next F3 1 leaves it so

    # ---- commands ----
    def _send(self, t: float, delay: float, fn, f5: bool = False) -> None:
        if self.clock and len(self.rx) >= RX_DEPTH:  # full: the newest is lost, unseen (acked on the wire)
            self.dropped += 1
            return
        self.n += 1
        if self.clock:
            self.rx.append((t, self.n, f5, fn))
            self.heard = max(self.heard, t)
            return
        heapq.heappush(self.queue, (t + delay, self.n, f5, fn))
        self.heard = max(self.heard, t + delay)

    def f5(self, t: float, target: float, speed_rpm: float, acc: int) -> None:
        def run(th):
            if self.enabled:
                self.stopped = self.braking = False
                self.servo.command(-math.inf, target + self.zero_at + self.delta, speed_rpm, acc)

        self._send(t, self.td, run, f5=True)

    def f3(self, t: float, on: bool) -> None:
        self._send(t, SERVICE, lambda th: self._enable(th) if on else self._disable(th))

    def f7(self, t: float) -> None:
        n = self.n + 1  # this frame's

        def run(th):
            self._drop_f5_before(n)  # an F5 before it never acts after it
            if self.enabled:
                om, sv = self.omega, self.servo
                self._servo_idle()
                sv.r, sv.rd = th, om
                # the reference brakes at slew (its speed never passes |om| on the way to its target); the velocity loop's own correction is
                # not clipped to |om| — in a slow move that clip leaves a load free to push the shaft off the braking reference, and the
                # snap back when the hold engages reads as a jolt no real Stop makes (#2033)
                sv.v, sv.slew = math.inf, max(abs(om), 1e-3) / BRAKE
                sv.target = th + om * BRAKE / 2  # constant deceleration to rest in BRAKE
                self.braking = True

        self._send(t, SERVICE, run)

    def zero(self, t: float) -> None:
        def run(th):
            if not self.tripped:
                self.zero_at, self.delta = th, -self.read_err()

        self._send(t, SERVICE, run)

    def clear(self, t: float) -> None:
        def run(th):
            if self.tripped:
                self.tripped, self.over_since = False, None  # 0x3E drops; still disabled
                self.reenable_at = t + REENABLE  # from the send, like the deaf window
                self.deaf = (t + DEAF[0], t + DEAF[1])

        self._send(t, SERVICE, run)

    def request(self, t: float, fn) -> None:
        """A read request arriving at t: fn(t served) when the drive answers
        (reads it then: read_pos, read_abs, read_err, tripped, enabled).
        Lumped: answered at once."""
        if self.clock:

            def run(th):
                done = self.served + REPLY_PROC
                self._at(done, lambda th: fn(done))

            self._send(t, 0.0, run)
        else:
            self.heard = max(self.heard, t + SERVICE)
            fn(t)

    def poll(self, t: float) -> None:
        """A read request: a frame for this drive (feeds 0x98)."""
        self.heard = max(self.heard, t + SERVICE)

    def set_stall(self, t: float, err: float, time: float, fn=None) -> None:
        """0x9D write (motor rad, s; 0 turns it off): the drive's own flash.
        fn(t of its reply), WRITE after it is served."""

        def act():
            self.stall_err, self.stall_time = err, time

        self._write(t, act, WRITE, fn)

    def set_silence(self, t: float, silence: float, fn=None) -> None:
        """0x98 (s; 0 turns it off): fn(t of its reply)."""

        def act():
            self.silence = silence

        self._write(t, act, 0.0, fn)

    def stall_config(self) -> tuple[float, float]:
        """0x00 of 0x9D, a read: what 0x9D holds (motor rad, s)."""
        return self.stall_err, self.stall_time

    def _write(self, t: float, act, takes: float, fn) -> None:
        """A setting that replies: act() when served, the reply `takes` later,
        the drive serving nothing meanwhile (frames queue). Lumped: acts
        SERVICE after t, replied at once (as a read)."""
        fn = fn or (lambda tr: None)
        if not self.clock:
            self._send(t, SERVICE, lambda th: act())
            fn(t)
            return

        def run(th):
            act()
            if not takes:
                fn(self.served)
                return
            done = self.busy = self.served + takes
            self._at(done, lambda th: fn(done))

        self._send(t, 0.0, run)

    # ---- transport (DriveView overrides these over the bank's arrays) ----
    def _at(self, done: float, fn) -> None:
        """A callback due at `done`, after the frames already in flight (a reply)."""
        self.n += 1
        heapq.heappush(self.queue, (done, self.n, False, fn))

    def _drop_f5_before(self, n: int) -> None:
        """F7: the F5s sent before frame n are dropped."""
        self.queue = [c for c in self.queue if not (c[2] and c[1] < n)]
        heapq.heapify(self.queue)

    def _servo_idle(self) -> None:
        """The servo's pending commands dropped (its reference holds or brakes)."""
        self.servo.queue.clear()

    def found_enabled(self, th: float, delta: float = 0.0) -> None:
        """Enabled when the firmware first asks (the G474 reset under it, or its supply cycled), holding where it stands (θ = `th`): its
        own reference, not one a test left at 0. `delta`: its command coordinates' offset from its reading (§5), unreadable on the bus."""
        self._hold_here(th)
        self.enabled, self.delta = True, delta

    # ---- state changes ----
    def _hold_here(self, th: float) -> None:
        sv = self.servo
        self._servo_idle()
        sv.target = sv.r = th
        sv.rd, sv.v, sv.slew = 0.0, math.inf, math.inf
        self.braking = False

    def _at_rest(self) -> bool:
        sv = self.servo
        return abs(sv.r - sv.target) <= AT_TARGET and abs(sv.rd) <= AT_REST

    def _enable(self, th: float) -> None:
        if self.enabled or self.tripped:  # F3 1 is void while tripped
            return
        cleared, self.reenable_at = self.reenable_at is not None, None  # in place of 0x3D's own re-enable
        self.delta += self.frozen if cleared else self.read_err()  # the numbers it was told now mean here (§5)
        self._hold_here(th)
        self.enabled, self.stopped, self.over_since = True, False, None
        self.phase_off, self.phase_next = self.phase_next, None

    def _disable(self, th: float) -> None:
        if not self.enabled:
            return
        if not self._at_rest() or abs(self.read_err()) > AT_TARGET:
            self.refused += 1  # running: refused (§2)
            return
        self.enabled, self.phase_off = False, None

    # ---- reads ----
    def read_pos(self) -> float:
        """0x31: the shaft in the read coordinates."""
        return self.theta - self.zero_at

    def read_abs(self) -> float:
        """0x35 mod 16384: the shaft's single-turn absolute angle, [0, 2π)."""
        return (self.theta + self.abs0) % (2 * math.pi)

    def read_err(self) -> float:
        """0x39: the shaft less the reference (negative while it lags behind)."""
        return self.frozen if self.tripped else self.theta - self.servo.r

    # ---- one DT step ----
    def step(self, t: float, theta: float, omega: float) -> float:
        """The drive at time t on the shaft (θ, ω) -> α_cmd (0: no torque)."""
        theta, omega = float(theta), float(omega)
        self.theta, self.omega = theta, omega
        while self.clock and self.next_tick <= t:  # one frame per tick (C1)
            tk = self.next_tick
            self.next_tick += self.period
            if self.rx and self.rx[0][0] <= tk and tk >= self.busy and not self.deaf[0] <= tk < self.deaf[1]:
                _, n, f5, fn = self.rx.popleft()
                if f5:
                    heapq.heappush(self.queue, (tk + self.dead, n, True, fn))
                else:
                    self.served = tk
                    fn(theta)
        while self.queue and self.queue[0][0] <= t:
            due = self.queue[0][0]
            if self.deaf[0] <= due < self.deaf[1] and t < self.deaf[1]:
                break  # deaf: served once it hears again, in order
            heapq.heappop(self.queue)[3](theta)
        if self.reenable_at is not None and t >= self.reenable_at:  # 1.32 s after 0x3D
            self.reenable_at = None
            self.delta += self.frozen  # shifted by the lag it dropped, as frozen at the trip (bus §5)
            self._hold_here(theta)
            self.enabled, self.stopped = True, False
        if not self.enabled:
            return 0.0
        if self.silence and not self.stopped and t - self.heard > self.silence:
            self._hold_here(theta)  # 0x98: hard stop, still enabled, the target dropped
            self.stopped = True
        sv = self.servo
        a = sv.step(t, theta, omega)
        if self.braking and self._at_rest():
            self._hold_here(sv.target)  # at rest: holds there as after an F5
        if self.stall_err and abs(theta - sv.r) > self.stall_err:
            self.over_since = t if self.over_since is None else self.over_since
            if t - self.over_since >= self.stall_time + self.stall_lag:
                self.frozen = theta - sv.r
                self.enabled, self.tripped = False, True  # latched until 0x3D
                return 0.0
        else:
            self.over_since = None
        return by_phase(a, theta, self.phase_off)
