"""The emulated G474 on a pty: the real link's code tested end to end without hardware.

    uv run python -m host.emu.emulator [--plant mujoco|crude] [--ball tennis] [--seed 0] [--booted] [--powered] [--timescale 1] [--camera-fd N]
    uv run python -m host.emu.emulator --machine gimbal --mjcf <gimbal.xml> [--seed 0] [--timescale 1]
        EMU_DEVICE=/dev/ttys012      (printed once the machine is built: connect a host to it)
        EMU_CALIB={"turns": [...]}   (the CONFIG's homing turns of where its cranks landed: the host's calibration for it)

The process speaks the G474's USB protocol (hwc/motor/wire.py) on a pty and runs, behind it, the C firmware itself (core + USB codec,
host/emu/board.py) over six SERVO42D models on the CAN buses and the MuJoCo plant (host/emu/plants.py; `--plant crude`: a
unit inertia on each shaft, for the link's own tests): host <-> pty <-> firmware <-> drives <-> plant. It runs on the wall clock
(x `timescale`: hwc/motor/clock.py Clock, the same scale the host uses): the world advances to the clock's time between reads and the
firmware's bytes go out as it writes them. Cold by default as the live session builds one (lying on its stops, booting to `off`
when the host's CONFIG comes); `--booted`: on at pose 0.

`--machine` picks one of firmware/g474/machines/: its firmware, drive count, gears, buses and supply switch. Another machine than the
Stewart runs the same process over the MJCF `--mjcf` names; the camera, ball, ESP32, world report, `--booted` and `relabel` are the
Stewart's. A machine with no supply switch has its drives fed as the controller powers up.

Not modelled for the gimbal:
    camera picture          no frames are made
    fan temperature         no fan and no temperature
    IMU noise               no IMU at all
    belt and gear backlash  the output follows the rotor rigidly, and the encoders read it exactly

Faults for tests: SIGUSR1 toggles MUTE (the uplink goes silent, the downlink still works), SIGUSR2 DEAF (host frames are ignored: a
G474 whose USB RX hung; its USB_FAULT then fires); and, as lines on stdin (host/emu/process.py: the host's side of this process; its EOF stops the emulator), the drives' (hwc/motor/emu/drivelink.py):
`fault <leg> mute|frozen_f5|trip|lose_enable [off]`, `fault <leg> one_phase <n>` (its next n enables leave it one phase only), `ec <bus> <tec> <rec>` (the bus's error counters, as its ECR would read), and `reboot <cause>` (the firmware powers up again, the drives as they were).
The world (mujoco plant): `ball <act> [json]` (the hand; needs `--camera-fd N`, whose camera looks at the plant and writes its
frames to fd N: host/emu/camwire.py, read by host/emu/emucam.py) and `disturb <json>` (host/emu/worldwire.py). Each line is answered, once
it is done, by one on stdout (EMU_ANSWER), and every 1/30 plant s an EMU_WORLD line reports what only a simulation knows.

What it does not model: the USB bus (no latency, jitter or loss beyond the pty's; hwc/motor/usb.py has those for the simulated link),
bus-off and error frames (the buses are hwc/motor/emu/can.py's); the ESP32-C3 only as host/emu/espwire.py has it (mujoco plant: its plate IMU, gravity and rate); a wiring other than the identity one only by the drive IDs on the legs (`--addr`: the frames of the IDs a swap names reach the other leg's drive; the CONFIG the host gets stays the identity's).

Boundary (docs/entrypoints.md): this is the served stack -- the only prod-identical simulated machine (the SIM hub, the dev hub,
agentbench, the served/safety/link tests), on the link clock behind sp2-daemon. The offline/batch/replay stack is
host/emu/cmachine.py CMachine (plant clock, deterministic, never served); a test that needs seed-determinism, hidden truth or
many trials uses it, one that needs the daemon, the wire or the hub uses this process. The stacks share the firmware, drives and
plant; tests/test_sim_stack_parity.py pins where they must agree."""

from __future__ import annotations

import logging
import argparse
import fcntl
import json
import math
import os
import queue
from collections import deque
import select
import signal
import struct
import sys
import termios
import threading
import time
import tty
from dataclasses import replace


from hwc.ops import jsonlog
from hwc.motor.rate import HOST_HZ
from host.emu import board as B
from host.emu import geomsim
from host.emu.plants import CrudePlant, MjcfPlant, MujocoPlant
from hwc.motor.emu.record import KEEP
from hwc.motor.emu.timing import PassTiming
from host.emu.worldwire import WorldWire
from hwc.motor import wire
from host.link.calmodel import TURN
from hwc.motor.wireframe import cobs_decode, crc16, from_us
from hwc.motor.linkvocab import LinkClosed
from hwc.motor.clock import HOLD_MAX, Clock
from host.emu.ptyio import FdTransport
from core.rig import rig_of
from host.emu.camwire import CamWire
from host.emu.camwire import parse_ball
from hw.ball import BENCH
from host.base.machines import STEWART
from host.base.machines import N

CHUNK = (
    1 / HOST_HZ
)  # plant s the world advances between two looks at the pty: one host tick. The hub's link time follows the world while the world lags (hwc/motor/clock.py
# AHEAD), so a coarser step moved it several host periods at once, and the tick loop restarts its schedule from now at a whole period late
# (host/served/rtrun.py `_loop`: the ticks in between are not run). Measured 12-07, one oscar under 6 busy loops, 20 s of an enabled machine at scale 1:
# 4 ms: 453 and 460 host ticks per link s of 800 (overruns 3432, 2910); one period: 710 and 726 (1080, 897); the world's pace within 5 %.


USB_ONE_WAY = 0.0005  # s: a host frame's way to the board (the real link's round trip, p50 1.06 ms on the REAL hub 11-30: half of it)
CAPACITY_S = 0.5  # wall s the capacity published to the hub is measured over (host/served/emurate.py looks as often)
UP_HELD = 2048  # bytes: the board's USB TX ring (firmware/g474/src/usb_cdc.c ring), held while a host reads
# bytes the pty's input queue (the host's side) is filled to at most, the rest held in `pending` (USB's NAK: a real G474's bytes wait in
# its ring until the PC reads, none is lost on the way). macOS's pty takes 1022 before it refuses a write, but bytes are lost near that
# (11-30, a session at scale 1, 40 power commands with the ring's per-frame refusals in: ungated 2 lost their REPLY, 3 bad frames, 2 links
# lost; gated at 512, none)
PTY_HELD = 512


def relabelled(out: bytes, turns: dict[int, int]) -> bytes:
    """`out`, the G474's bytes on their way to the pty, with its first STATUS's read of each leg in `turns` moved that many whole motor turns
    (TURN), and `turns` emptied; with no STATUS in `out`, both as they were. A relabel of the G474's read with no step in the drive's count
    (#929's mislabel), which the firmware's own restart check (fw_turn.c fw_restart_seen) never sees: the host's relabel detector
    (rtcore/crates/sp2-core/src/safety/turnjump.rs) is its only judge, on either runner (#1516). A frame that does not parse (a
    partial one at the end) is passed on as it came."""
    if not turns:
        return out
    frames = out.split(b"\0")
    for i, raw in enumerate(frames):
        try:
            msg = wire.decode(raw, STEWART) if raw else None
        except wire.WireError:
            continue
        if isinstance(msg, wire.StatusMsg):
            q = msg.status.q.copy()
            for leg, k in turns.items():
                q[leg] += k * TURN
            # (its 0x00 left off: the join puts it back)
            frames[i] = wire.encode(replace(msg, status=replace(msg.status, q=q)), STEWART)[:-1]
            turns.clear()
            return b"\0".join(frames)
    return out


def target_tag(raw: bytes, n: int) -> float | None:
    """The host tag of `raw` (a frame's COBS body) if it is a good TARGET for `n` drives: type, i64 us tag, n x f32, crc16."""
    try:
        body = cobs_decode(raw)
    except wire.WireError:
        return None
    if len(body) != 11 + 4 * n or body[0] != wire.T_TARGET or crc16(body[:-2]) != int.from_bytes(body[-2:], "little"):
        return None
    return from_us(int.from_bytes(body[1:9], "little", signed=True))


class Emulator:
    def __init__(self, board: B.Board, clock: Clock, cam=None, world=None, room=lambda: UP_HELD):
        self.board, self.clock, self.cam = board, clock, cam  # cam: a host/emu/camwire.py CamWire, or None
        self.room = (
            room  # bytes the host's side takes now without a loss (pty_room: what the pty's queue has left of PTY_HELD)
        )
        self.world = (
            world  # a host/emu/worldwire.py WorldWire (the disturbances, the world report), or None (the crude plant)
        )
        self.wires = [
            x for x in (cam, world) if x is not None
        ]  # each: next_event() (the world stops there), pump() after
        self.base, self.c0 = (
            board.world.p.t,
            clock.linear(),
        )  # plant s and link s at serving's start (the mapping both ways: _plant_now, stamp)
        self.mute = self.deaf = False
        # `fault <leg> relabel <k>`: the whole turns the next STATUS queued for the pty adds to each leg's read (relabelled)
        self.relabel: dict[int, int] = {}
        self.cmds: queue.SimpleQueue = queue.SimpleQueue()
        self.stats = {"down": 0, "up": 0, "dropped_up": 0, "behind_max": 0.0}  # behind_max: plant s the clock ran ahead
        self._rx_lock, self._rx_buf, self._rx_last = threading.Lock(), bytearray(), -math.inf  # the receive (`_drain`)
        self._rx_sent = 0  # _rx_buf's head bytes the board already has (an unended frame's, a console word: #1509)
        self.pending = (
            bytearray()
        )  # the G474's bytes the pty has not taken yet (a USB IN endpoint holds them until the PC reads)
        self.window = [
            board.world.p.t,
            time.perf_counter(),
            0.0,
        ]  # since the last pace(): plant s at its start, wall at its start, wall s waited
        self.timing = PassTiming()  # the pass gaps and the lag, cumulative (reported in every EMU_WORLD line: pace())
        self.idled, self.mark = (
            0.0,
            (board.world.p.t, time.perf_counter(), 0.0),
        )  # wall s waited on purpose, all told; (plant s, wall, idled) at the last capacity
        if world is not None:
            world.pace = self.pace

    def _ring(self) -> None:
        """The board's USB TX ring as the firmware's writes see it (usb_cdc.c hal_usb_write), from what it holds now (`pending`): a STATUS
        (droppable) is taken only into the next transfer and not while another waits behind a busy endpoint, so STATUS never queues
        behind STATUS (sim_app.c usb_write; until 12-04 it was refused while anything was held); anything else is taken while it fits, and a
        REPLY that does not is the firmware's loss, counted (up_lost). Batches cut whole past the ring (until 11-30) took the REPLYs
        written among the STATUS, and the STATUS that queued made a slow host read stale ones. No host yet (the stand-in): nothing held."""
        if self.board.ghost is None:
            self.board.app.set_busy(bool(self.pending))
            self.board.app.set_room(UP_HELD - len(self.pending))

    def pace(self) -> dict:
        """How fast it ran since the last call (the world report's, once a frame): rt, plant s per wall s; rtMax, plant s per wall s of the
        serving loop's own work (its waits for the clock left out: what it would run at flat out, the timescale's ceiling here)."""
        t, wall = self.board.world.p.t, time.perf_counter()
        sim, dt, waited = t - self.window[0], wall - self.window[1], self.window[2]
        self.window = [t, wall, 0.0]
        return {
            "rt": sim / dt if dt > 0 else 0.0,
            "rtMax": sim / (dt - waited) if dt - waited > 0 else None,
            "timing": self.timing.report(),
        }

    def command(self, line: str) -> None:
        """`fault <leg> <kind> [off]`, `fault <leg> turn|one_phase <k>`, `fault <leg> relabel <k>`, `spin <deg/s>` or `reboot <cause>`, applied by the serving thread."""
        self.cmds.put(line)

    def _fault(self, a: list[str]) -> None:
        if a[2] == "relabel":
            if self.board.world.m.n != N:
                raise ValueError("fault relabel: the Stewart's only (hwc/motor/wire.py reads its STATUS)")
            if not 0 <= (leg := int(a[1])) < N:
                raise ValueError(f"fault relabel: leg {leg} is not in 0-{N - 1}")
            self.relabel[leg] = self.relabel.get(leg, 0) + int(a[3])
        elif a[2] in ("turn", "one_phase"):
            self.board.world.fault(int(a[1]), a[2], k=int(a[3]))
        else:
            self.board.world.fault(int(a[1]), a[2], len(a) < 4 or a[3] != "off")

    def _spin(self, deg_s: float) -> None:
        """The whole machine turned about the vertical (0: put down again); only the plate's gyro sees it."""
        if not (esp := [x for x in self.wires if hasattr(x, "spin")]):
            raise ValueError("spin: the crude plant has no plate IMU (--plant mujoco)")
        esp[0].spin[2] = math.radians(deg_s)

    def _apply(self, line: str) -> None:
        """One line done, then its one answer on stdout (EmuProcess.ask waits for it): what it made, or why not."""
        a, reply = line.split(), {}
        if a[0] == "fault":
            self._fault(a)
        elif a[0] == "ec":  # a bus's error counters (the mock of the G474's ECR): ec <bus> <tec> <rec>
            self.board.app.set_ec(int(a[1]), int(a[2]), int(a[3]))
        elif a[0] == "spin":
            self._spin(float(a[1]))
        elif a[0] == "reboot":
            self.board.reboot(int(a[1]))
        elif a[0] == "ball":
            act, msg = parse_ball(line)
            try:
                if self.cam is None:
                    raise ValueError("the emulator runs without its camera, so it has no ball (--camera-fd)")
                reply = {"info": self.cam.ball(act, msg)}
            except ValueError as e:  # (a flick with no ball, a throw that is not physical: said, the emulator goes on)
                reply = {"refused": f"{act}: {e}"}
        elif a[0] == "disturb":
            msg = json.loads(line.split(maxsplit=1)[1])
            reply = (
                {"refused": "the crude plant has no world to disturb (--plant mujoco)"}
                if self.world is None
                else self.world.command(msg)
            )
        else:
            raise ValueError(
                f"emulator command {line!r}: fault <leg> <kind> [off] | fault <leg> turn <k> | fault <leg> relabel <k> | spin <deg/s> | ec <bus> <tec> <rec> | reboot <cause> | ball <act> [json] (--camera-fd) | disturb <json>"
            )
        print("EMU_ANSWER " + json.dumps(reply), flush=True)

    def _plant_now(self) -> float:
        """The plant s the segment's line is at (where the world should be). Uncapped on purpose: a world that the cap holds back still paces
        toward the line, so it never chases its own progress record."""
        return self.base + self.clock.linear() - self.c0

    def publish(self) -> None:
        """The world's time, in link s (the inverse of _plant_now), to the clock's progress record: the hub's cap and liveness read it. Every
        CAPACITY_S also the plant s per wall s of the loop's own work since, waits left out: what the link rate can be (host/served/emurate.py)."""
        t, wall, capacity = self.board.world.p.t, time.perf_counter(), None
        t0, wall0, idled0 = self.mark
        if wall - wall0 >= CAPACITY_S:
            busy = wall - wall0 - (self.idled - idled0)
            capacity = (t - t0) / busy if t > t0 and busy > 0 else None
            self.mark = (t, wall, self.idled)
        self.clock.publish(self.c0 + t - self.base, capacity)

    def _forgive(self) -> None:
        """Past HOLD_MAX the clock runs free. Simulating the whole gap can leave a slow world forever behind (#930).
        The link can still be up, so the board's clock must advance with the line even though the physics missed that time."""
        behind = self.clock.world_behind()
        if behind is None or behind <= HOLD_MAX:
            return
        world = self.board.world
        p = world.p
        step = math.ceil(self._plant_now() / p.dt) - 1  # leave the last tick to world.step()
        if step <= p.s:
            return
        gap = (step - p.s) * p.dt
        if isinstance(p, MujocoPlant):
            p.plant.flush()
            p.plant.d.time += gap
            p.plant.s = step
        else:
            assert isinstance(p, CrudePlant | MjcfPlant)  # (the others count their own steps)
            p.s = step
        # A skipped span is not work done, either for pace or for the rate governor.
        self.window[0] += gap
        t, wall, idled = self.mark
        self.mark = (t + gap, wall, idled)
        world.step()  # The firmware must see the silence before any queued TARGET can feed its watchdog.

    def _advance(self, until: float | None = None, want: float | None = None) -> float:
        """The world on toward the clock's time (`want`: the caller's, else now; or `until`, earlier) by at most CHUNK; how far behind the
        clock it is, plant s."""
        w, ghost = self.board.world, self.board.ghost
        want = self._plant_now() if want is None else want
        if ghost:
            ghost.feed(w.p.t)
        w.advance(
            min([want if until is None else min(want, until), w.p.t + CHUNK, *(x.next_event() for x in self.wires)])
        )
        w.emit()
        for x in self.wires:
            x.pump()
        return want - w.p.t

    def serve(self, tp: FdTransport, stop: threading.Event) -> None:
        rx = self._usb_rx(tp, stop)
        inbox: deque = deque()  # (plant s it came in, bytes): taken from the receive, applied when the world reaches it
        while not stop.is_set():
            self.timing.start_pass(time.perf_counter())
            while not self.cmds.empty():
                self._apply(self.cmds.get())
            self._ring()
            self._forgive()
            want = (
                self._plant_now()
            )  # (before the drain: whatever the host wrote by now is in the inbox before the world passes it)
            self._drain(tp, rx)
            inbox.extend(self._take(rx, 0.0))
            was = self.board.world.p.t
            behind = self._advance(
                inbox[0][0] if inbox else None, want=want
            )  # one CHUNK at most, never past the next packet
            self.timing.lag(behind)
            self._deliver(inbox, stalled=self.board.world.p.t <= was, want=want)
            self.stats["behind_max"] = max(self.stats["behind_max"], behind)
            self.publish()
            out = self.board.app.up_bytes()
            if out and not self.mute:
                # as usb_cdc.c: before a host has written (a stand-in holds the legs, or nobody yet) nothing waits for one
                if self.board.ghost is not None or not self.stats["down"]:
                    fit = b"" if self.pending else whole_frames(out, self.room())
                    self.stats["dropped_up"] += len(out) - len(
                        fit
                    )  # (nobody reads: a real G474 does not wait for the PC either)
                    out = fit
                self.pending += relabelled(
                    out, self.relabel
                )  # (after the ring's cut: the relabelled STATUS is one the pty gets, not one dropped)
            if (
                self.pending and (room := self.room()) > 0
            ):  # (a pty takes ~1 KB at a time: LOG!'s 2.8 KB was cut at 1022 bytes when the rest was dropped)
                try:
                    n = tp.write_some(self.pending[:room])
                    del self.pending[:n]
                    self.stats["up"] += n
                except LinkClosed:
                    self.stats["dropped_up"] += len(self.pending)
                    self.pending.clear()
            self._ring()  # (a command taken next is answered at once: its REPLY goes into the ring as it is now)
            if behind <= 0 and not inbox:  # ahead of the clock with nothing to apply: wait for the clock, or a packet
                t0 = time.perf_counter()
                inbox.extend(self._take(rx, min(self.clock.wall(-behind), 0.005)))
                waited = time.perf_counter() - t0  # (waiting for the clock: not the loop's work)
                self.window[2] += waited
                self.timing.waited += waited
                self.idled += waited

    def _deliver(self, inbox: deque, stalled: bool, want: float) -> None:
        """The packets the world has reached, each at its plant s (the board stamps a packet in its interrupt). One CHUNK a pass and the
        uplink between, however far behind the world is: a world that caught up to a packet in one go wrote no STATUS for as long
        (400 ms on a loaded oscar: a lost link, 11-30). A world that cannot step finer (`stalled` short of a packet the clock has
        passed) applies it there, as near as it gets."""
        w = self.board.world
        while inbox and (inbox[0][0] <= w.p.t + 1e-9 or (stalled and inbox[0][0] <= want)):
            _, data = inbox.popleft()
            stalled = False
            if not self.deaf:
                self.board.ghost = None  # a real host speaks: the stand-in stops
                self.board.app.rx(w.p.t, data)
                w.emit()
                self.stats["down"] += len(data)

    def _usb_rx(self, tp: FdTransport, stop: threading.Event) -> queue.SimpleQueue:
        """The G474's USB receive: on the board an interrupt puts the PC's packets in a ring while the main loop runs, so a write from the
        PC never waits on it. Here a thread drains the pty into a queue the serving loop takes from at its plant time (read in that loop,
        between plant chunks, the pty's ~1 KB filled whenever a chunk ran long: the host's write waited up to 265 ms, its tick with it).
        Each packet carries the plant s it came in at, as the board's own stamp: applied at the end of a CHUNK instead (up to 4 ms late,
        past the playout's FW_LAG 2.5 ms), the playout ran past its last frame on a fast move's tail, the drive got ahead of the late
        frames, and the firmware's follow check read the target catching up with a still read as a drive not following F5."""
        rx: queue.SimpleQueue = queue.SimpleQueue()

        def run() -> None:
            while not stop.is_set():
                try:
                    if select.select([tp.fd], [], [], 0.05)[0]:
                        self._drain(tp, rx)
                except (LinkClosed, OSError, ValueError) as e:  # (the serving loop raises it, as its own read did)
                    rx.put(e if isinstance(e, LinkClosed) else LinkClosed(str(e)))
                    return

        threading.Thread(target=run, name="emu-usb-rx", daemon=True).start()
        return rx

    def _drain(self, tp: FdTransport, rx: queue.SimpleQueue) -> None:
        """What the pty holds now, read and queued frame by frame, each stamped (`stamp`). Both the receive thread and the serving loop
        call it (one at a time: the lock), so the loop, draining before it moves the world, never passes a packet the host has written:
        on a loaded computer the thread may run late, and a packet it read then was stamped then (a burst of 150 ms of TARGETs at once,
        their count standing still on the G474's own clock: deaf, to the host, 11-30).
        The bytes after the last delimiter are given to the board too, as they came: the board takes each USB packet as it lands, its console
        words matched byte by byte before the deframer (firmware/g474/src/usb_link.c:175-183 hal_core_usb_rx -> dfu_watch :159 -> watch_log
        :138-141), and a console word ("LOG!\n") has no delimiter. Held for the next frame, a host that wrote nothing after it (sp2-daemon's
        `fw log` reads with its writes paused) was never answered (#1509). The frame they begin is stamped whole when its delimiter comes,
        and only its rest is given then. They go at once and move no frame's stamp: every frame is stamped as it was without them."""
        with self._rx_lock:
            while data := tp.read(0.0):
                got = self._plant_now()
                self._rx_buf += data
                while (i := self._rx_buf.find(0)) >= 0:
                    frame = bytes(self._rx_buf[: i + 1])
                    del self._rx_buf[: i + 1]
                    rx.put((self.stamp(frame[:-1], got), frame[self._rx_sent :]))
                    self._rx_sent = 0
                if (
                    len(self._rx_buf) > 2 * wire.MAX_FRAME
                ):  # (no delimiter in a frame's length: noise, passed on as it came)
                    rx.put((self.stamp(b"", got), bytes(self._rx_buf[self._rx_sent :])))
                    self._rx_buf.clear()
                    self._rx_sent = 0
            if len(self._rx_buf) > self._rx_sent:  # the pty is empty: the bytes after the last delimiter go now
                # at once (the last frame's stamp, or the world's now if later), and _rx_last is left as it is: a frame split across reads
                # (a daemon's TARGETs, often, on Linux) would else raise it to the read time and stamp the TARGETs after it off their tags
                # (job 35203: the hold 4 mm off its move's end)
                rx.put((max(self._rx_last, self.board.world.p.t), bytes(self._rx_buf[self._rx_sent :])))
                self._rx_sent = len(self._rx_buf)

    def stamp(self, raw: bytes, got: float) -> float:
        """The plant s a host frame reached the board: a TARGET's at its tag (the host's link time, the clock this world shares) plus
        the wire's way, never later than this process read it (`got`) and never before the last; another frame on a shared clock when it
        was read but never past the world's now (stamped at `got` by a world behind the line, an AUX ahead in the inbox held back the
        TARGETs due after it until the world caught up: their count stood, deaf to the host, #376); with no shared clock, when it was
        read. The board receives in an interrupt as the host writes; this process reads when the computer lets it."""
        at = got
        if self.clock.path is not None and raw:
            tag = target_tag(raw, self.board.world.m.n)
            if tag is not None:
                at = min(got, self.base + tag - self.c0 + USB_ONE_WAY)
            else:
                at = min(got, self.board.world.p.t)
        self._rx_last = max(self._rx_last, at)
        return self._rx_last

    @staticmethod
    def _take(rx: queue.SimpleQueue, wait: float) -> list:
        """[(plant s it came in, bytes)] the receive has taken, in order, waiting up to `wait` wall s for the first."""
        try:
            got = [rx.get(timeout=wait) if wait > 0 else rx.get_nowait()]
        except queue.Empty:
            return []
        while True:
            try:
                got.append(rx.get_nowait())
            except queue.Empty:
                break
        for x in got:
            if isinstance(x, LinkClosed):
                raise x
        return got


def whole_frames(out: bytes, room: int) -> bytes:
    """The frames of `out` that fit in `room` bytes, each whole (up to the last delimiter there; none: nothing). A frame cut at the room's edge
    stayed half in the host's decoder and the next bytes, the REPLY to its CONFIG, were read as its end: a bad CRC, the REPLY lost (#716: 9 of 40
    opens on a Linux node, 12-13)."""
    return out[: out.rfind(0, 0, room) + 1]


def pty_room(slave: int):
    """What the pty's input queue has left of PTY_HELD, now (the host's unread bytes: FIONREAD on the slave)."""

    def room() -> int:
        return max(0, PTY_HELD - struct.unpack("i", fcntl.ioctl(slave, termios.FIONREAD, b"\0\0\0\0"))[0])

    return room


def open_pty() -> tuple[FdTransport, str, int]:
    """(the master as a transport, the slave's path, the slave fd to keep open: the pty never hangs up)."""
    master, slave = os.openpty()
    tty.setraw(slave)
    os.set_blocking(master, False)
    return FdTransport(master, drop_when_full=True), os.ttyname(slave), slave


def _parse(argv) -> argparse.Namespace:
    """The emulator's command line."""
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--ball", default=BENCH)
    ap.add_argument("--plant", default="mujoco", choices=("mujoco", "crude"))
    ap.add_argument("--machine", default="stewart", help="a directory of firmware/g474/machines/")
    ap.add_argument("--mjcf", default=None, help="the model of a machine other than the Stewart (mujoco plant)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--booted", action="store_true", help="on at pose 0 instead of cold")
    ap.add_argument(
        "--powered",
        action="store_true",
        help="the motor supply's switch (MPWR) is ON from the boot, the drives fed and answering; the default is the bench's: switch off, every drive dark until the host's `power motor on` (#511). `power motor off|on` act as on the bench either way (#594)",
    )
    ap.add_argument(
        "--addr",
        default=None,
        help="the drive ID on each leg, comma-separated (default 1..n): a wiring other than the identity one, by ID",
    )
    ap.add_argument(
        "--timescale", type=float, default=1.0, help="link seconds per wall second (the host must use the same)"
    )
    ap.add_argument(
        "--clock",
        default=None,
        help="the host's shared clock file (hwc/motor/clock.py Clock path): its link time, its pauses",
    )
    ap.add_argument(
        "--camera-fd",
        type=int,
        default=None,
        help="write the camera's frames to this fd (host/emu/camwire.py; mujoco plant)",
    )
    ap.add_argument("--camera-truth", action="store_true", help="(tests) each row with the ball's true x, y")
    ap.add_argument(
        "--camera-marks",
        action="store_true",
        help="the camera's rows are the board's corners (host/emu/markwire.py), not the ball",
    )
    ap.add_argument(
        "--geometry",
        default="identified",
        choices=("identified", "cad"),
        help="the legs the machine is built on: identified (host/emu/geomsim.py: the calibration store's accepted fit) or cad",
    )
    return ap.parse_args(argv)


def _camera(args: argparse.Namespace, board: B.Board):
    """The camera's wire (`--camera-fd`), or None."""
    if args.camera_fd is None:
        return None
    if args.machine != "stewart":
        raise SystemExit(f"--camera-fd: {args.machine} has no simulated camera")
    plant = board.world.p
    plant = (
        plant.plant if isinstance(plant, MujocoPlant) else plant
    )  # (the MuJoCo adapter's plant; the crude plant is its own)
    if args.camera_marks:
        from host.emu.markwire import MarkWire  # lazy: defers cv2/numba

        return MarkWire(plant, args.camera_fd, args.seed)
    return CamWire(plant, args.camera_fd, args.seed, args.camera_truth)


def esp_wires(plant: str, board: B.Board, seed: int) -> list:
    """The ESP32-C3 and its plate IMU on USART3 (host/emu/espwire.py): on the mujoco plant (a plate to ride on); none on the crude one."""
    if plant != "mujoco":
        return []
    from host.emu.espwire import EspWire  # lazy: scipy

    return [EspWire(board, seed)]


def main(argv=None) -> None:
    jsonlog.configure()  # the host's one log format (hwc.ops.jsonlog): the emulator's stderr lines are JSON too
    args = _parse(argv)
    stewart = args.machine == "stewart"
    twin = stewart and args.plant == "mujoco"  # plant/plant.py's machine, with the world around it
    ident = None if args.geometry == "cad" or not twin else geomsim.load_or_refuse(rig_of())
    mech = None if ident is None else ident["legs"]
    lash = None if ident is None else ident["lash"]
    jsonlog.event(
        logging.getLogger(__name__),
        logging.INFO,
        "geometry",
        f"emulator geometry: {'identified' if mech is not None else 'CAD'}{'' if lash is None else ', with the drives backlash'}",
    )
    board = B.build(
        args.seed,
        args.plant,
        args.booted,
        args.ball,
        mech=mech,
        lash=lash,
        keep=KEEP,
        addr=None if args.addr is None else [int(x) for x in args.addr.split(",")],
        powered=args.powered,
        machine=args.machine,
        mjcf=args.mjcf,
    )  # runs for days: bounded records
    clock = Clock(args.timescale, args.clock)
    cam = _camera(args, board)
    world = None
    if twin:  # (a world to disturb and report; the other plants have none)
        assert isinstance(board.world.p, MujocoPlant)
        inner = board.world.p.plant  # plant/plant.py's Plant
        world = WorldWire(board.world, inner, inner.host_ik, board.err)  # (the host's frame: the machine's own IK)
    tp, device, slave = open_pty()
    emu = Emulator(board, clock, cam, world, pty_room(slave))
    if stewart:
        emu.wires += esp_wires(args.plant, board, args.seed)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGUSR1, lambda *_: setattr(emu, "mute", not emu.mute))
    signal.signal(signal.SIGUSR2, lambda *_: setattr(emu, "deaf", not emu.deaf))

    def commands() -> None:
        try:
            for line in sys.stdin:
                emu.command(line)
        finally:  # EOF (or no stdin): the host holds the write end, so its end means the host is gone; the emulator goes with it
            stop.set()

    threading.Thread(target=commands, name="emu-stdin", daemon=True).start()
    c = board.calib
    emu.publish()  # the hub's cap has its first world before the device is announced
    print(f"EMU_DEVICE={device}", flush=True)
    said = {"legmap": c.legmap, "sign": c.sign, "turns": c.turns, "zero": c.zero, "current_ma": c.current_ma}
    print("EMU_CALIB=" + json.dumps(said), flush=True)
    sys.setswitchinterval(
        5e-4
    )  # the receive thread gets the GIL within 0.5 ms of a plant step's, not 5 (the hub's is host/server.py main's)
    try:
        emu.serve(tp, stop)
    finally:
        tp.close()
        os.close(slave)
        print(f"EMU_DONE {emu.stats}", flush=True)


if __name__ == "__main__":
    main()
