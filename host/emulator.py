"""The emulated G474 on a pty: the real link's code tested end to end without hardware.

    uv run python -m host.emulator [--plant mujoco|crude] [--ball golf] [--seed 0] [--booted] [--timescale 1] [--camera-fd N]
        EMU_DEVICE=/dev/ttys012      (printed once the machine is built: connect a host to it)
        EMU_CALIB={"turns": [...]}   (the CONFIG's homing turns of where its cranks landed: the host's calibration for it)

The process speaks the G474's USB protocol (host/wire.py) on a pty and runs, behind it, the C firmware itself (core + USB codec,
hardened: host/emu/rig.py) over six SERVO42D models on the CAN buses and the MuJoCo plant (host/emu/plants.py; `--plant crude`: a
unit inertia on each shaft, for the link's own tests): host <-> pty <-> firmware <-> drives <-> plant. It runs on the wall clock
(x `timescale`: host/linkio.py Clock, the same scale the host uses): the world advances to the clock's time between reads and the
firmware's bytes go out as it writes them. Cold by default as the live session builds one (lying on its stops, booting to `off`
when the host's CONFIG comes); `--booted`: on at pose 0.

Faults for tests: SIGUSR1 toggles MUTE (the uplink goes silent, the downlink still works), SIGUSR2 DEAF (host frames are ignored: a
G474 whose USB RX hung; its USB_FAULT then fires); and, as lines on stdin (host/emu/process.py: the host's side of this process), the drives' (host/emu/drivelink.py):
`fault <leg> mute|frozen_f5|trip|lose_enable [off]`, and `reboot <cause>` (the firmware powers up again, the drives as they were).
The world (mujoco plant): `ball <act> [json]` (the hand; needs `--camera-fd N`, whose camera looks at the plant and writes its
frames to fd N: host/emu/camwire.py, read by host/emucam.py) and `disturb <json>` (host/emu/worldwire.py) are each answered by one
line on stdout (EMU_BALL, EMU_DISTURB), and every 1/30 plant s an EMU_WORLD line reports what only a simulation knows.

What it does not model: the USB bus (no latency, jitter or loss beyond the pty's; host/usb.py has those for the simulated link),
bus-off and error frames (the buses are balance/can.py's), a wiring other than the identity one."""

from __future__ import annotations

import argparse
import json
import os
import queue
import signal
import sys
import threading
import time
import tty


from .emu import rig as R
from .emu.worldwire import WorldWire
from .realtwin import rig_of
from .linkio import Clock, FdTransport, LinkClosed

CHUNK = 0.004  # plant s the world advances between two looks at the pty


UP_HELD = 2048  # bytes: the board's USB TX ring (firmware/g474/src/usb_cdc.c ring), held while a host reads

class Emulator:
    def __init__(self, rig: R.Rig, clock: Clock, cam=None, world=None):
        self.rig, self.clock, self.cam = rig, clock, cam  # cam: a host/emu/camwire.py CamWire, or None
        self.world = world  # a host/emu/worldwire.py WorldWire (the disturbances, the world report), or None (the crude plant)
        self.wires = [x for x in (cam, world) if x is not None]  # each: next_event() (the world stops there), pump() after
        self.base, self.c0 = rig.world.p.t, clock.now()  # plant s at serving's start
        self.mute = self.deaf = False
        self.cmds: queue.SimpleQueue = queue.SimpleQueue()
        self.stats = {"down": 0, "up": 0, "dropped_up": 0, "behind_max": 0.0}  # behind_max: plant s the clock ran ahead
        self.pending = bytearray()  # the G474's bytes the pty has not taken yet (a USB IN endpoint holds them until the PC reads)
        self.window = [rig.world.p.t, time.perf_counter(), 0.0]  # since the last pace(): plant s at its start, wall at its start, wall s waited
        if world is not None:
            world.pace = self.pace

    def pace(self) -> dict:
        """How fast it ran since the last call (the world report's, once a frame): rt, plant s per wall s; rtMax, plant s per wall s of the
        serving loop's own work (its waits for the clock left out: what it would run at flat out, the timescale's ceiling here)."""
        t, wall = self.rig.world.p.t, time.perf_counter()
        sim, dt, waited = t - self.window[0], wall - self.window[1], self.window[2]
        self.window = [t, wall, 0.0]
        return {"rt": sim / dt if dt > 0 else 0.0, "rtMax": sim / (dt - waited) if dt - waited > 0 else None}

    def command(self, line: str) -> None:
        """`fault <leg> <kind> [off]` or `reboot <cause>`, applied by the serving thread."""
        self.cmds.put(line)

    def _apply(self, line: str) -> None:
        a = line.split()
        if a[0] == "fault" and a[2] == "turn":
            self.rig.world.fault(int(a[1]), "turn", k=int(a[3]))
        elif a[0] == "fault":
            self.rig.world.fault(int(a[1]), a[2], len(a) < 4 or a[3] != "off")
        elif a[0] == "reboot":
            self.rig.reboot(int(a[1]))
        elif a[0] == "ball":  # one EMU_BALL line answers it on stdout (EmuProcess.ball waits for it): what it let go, or why not
            from .emu.camwire import parse_ball

            act, msg = parse_ball(line)
            try:
                if self.cam is None:
                    raise ValueError("the emulator runs without its camera, so it has no ball (--camera-fd)")
                reply = {"info": self.cam.ball(act, msg)}
            except ValueError as e:  # (a flick with no ball, a throw that is not physical: said, the emulator goes on)
                reply = {"refused": f"{act}: {e}"}
            print("EMU_BALL " + json.dumps(reply), flush=True)
        elif a[0] == "disturb":  # one EMU_DISTURB line answers it (host/emu/worldwire.py)
            msg = json.loads(line.split(maxsplit=1)[1])
            reply = {"refused": "the crude plant has no world to disturb (--plant mujoco)"} if self.world is None else self.world.command(msg)
            print("EMU_DISTURB " + json.dumps(reply), flush=True)
        else:
            raise ValueError(f"emulator command {line!r}: fault <leg> <kind> [off] | fault <leg> turn <k> | reboot <cause> | ball <act> [json] "
                             "(--camera-fd) | disturb <json>")

    def _advance(self) -> float:
        """The world on toward the clock's time by at most CHUNK; how far behind it is, plant s."""
        w, ghost = self.rig.world, self.rig.ghost
        want = self.base + self.clock.now() - self.c0
        if ghost:
            ghost.feed(w.p.t)
        w.advance(min([want, w.p.t + CHUNK, *(x.next_event() for x in self.wires)]))
        w._emit()
        for x in self.wires:
            x.pump()
        return want - w.p.t

    def serve(self, tp: FdTransport, stop: threading.Event) -> None:
        w = self.rig.world
        while not stop.is_set():
            while not self.cmds.empty():
                self._apply(self.cmds.get())
            behind = self._advance()
            self.stats["behind_max"] = max(self.stats["behind_max"], behind)
            out = self.rig.app.up_bytes()
            if out and not self.mute:  # as usb_cdc.c: no host yet (the stand-in feeds it), nothing is held; then a ring of UP_HELD, the rest refused
                if self.rig.ghost is not None or len(self.pending) + len(out) > UP_HELD:
                    try:
                        n = 0 if self.pending else tp.write_some(out)
                    except LinkClosed:
                        n = 0
                    self.stats["up"] += n
                    self.stats["dropped_up"] += len(out) - n  # (nobody reads: a real G474 does not wait for the PC either)
                else:
                    self.pending += out
            if self.pending:  # (a pty takes ~1 KB at a time: LOG!'s 2.8 KB was cut at 1022 bytes when the rest was dropped)
                try:
                    n = tp.write_some(self.pending)
                    del self.pending[:n]
                    self.stats["up"] += n
                except LinkClosed:
                    self.stats["dropped_up"] += len(self.pending)
                    self.pending.clear()
            t0 = time.perf_counter()
            data = tp.read(0.0 if behind > 0 else min(self.clock.wall(-behind), 0.005))  # behind: no waiting; ahead: until the clock catches up
            if behind <= 0:
                self.window[2] += time.perf_counter() - t0  # (waiting for the clock: not the loop's work)
            if data and not self.deaf:
                self.rig.ghost = None  # a real host speaks: the stand-in stops
                self.rig.app.rx(w.p.t, data)
                w._emit()
                self.stats["down"] += len(data)


def open_pty() -> tuple[FdTransport, str, int]:
    """(the master as a transport, the slave's path, the slave fd to keep open: the pty never hangs up)."""
    master, slave = os.openpty()
    tty.setraw(slave)
    os.set_blocking(master, False)
    return FdTransport(master, drop_when_full=True), os.ttyname(slave), slave


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--ball", default="golf")
    ap.add_argument("--plant", default="mujoco", choices=("mujoco", "crude"))
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--booted", action="store_true", help="on at pose 0 instead of cold")
    ap.add_argument("--timescale", type=float, default=1.0, help="link seconds per wall second (the host must use the same)")
    ap.add_argument("--clock", default=None, help="the host's shared clock file (host/linkio.py Clock path): its link time, its pauses")
    ap.add_argument("--camera-fd", type=int, default=None, help="write the camera's frames to this fd (host/emu/camwire.py; mujoco plant)")
    ap.add_argument("--camera-truth", action="store_true", help="(tests) each row with the ball's true x, y")
    ap.add_argument("--camera-marks", action="store_true", help="the camera's rows are the board's corners (host/emu/markwire.py), not the ball")
    args = ap.parse_args(argv)
    rig = R.build(args.seed, args.plant, args.booted, args.ball)
    clock = Clock(args.timescale, args.clock)
    cam = None
    if args.camera_fd is not None and args.camera_marks:
        from .emu.markwire import MarkWire

        cam = MarkWire(getattr(rig.world.p, "plant", rig.world.p), args.camera_fd, args.seed)
    elif args.camera_fd is not None:
        from .emu.camwire import CamWire

        cam = CamWire(getattr(rig.world.p, "plant", rig.world.p), args.camera_fd, args.seed, args.camera_truth)
    inner = getattr(rig.world.p, "plant", rig.world.p)
    world = None
    if args.plant == "mujoco":  # (a world to disturb and report; the crude plant is a unit inertia per shaft)
        world = WorldWire(rig.world, inner, args.seed, rig_of(), rig.err)
    emu = Emulator(rig, clock, cam, world)
    tp, device, slave = open_pty()
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGUSR1, lambda *_: setattr(emu, "mute", not emu.mute))
    signal.signal(signal.SIGUSR2, lambda *_: setattr(emu, "deaf", not emu.deaf))
    threading.Thread(target=lambda: [emu.command(line) for line in sys.stdin], daemon=True).start()
    c = rig.calib
    print(f"EMU_DEVICE={device}", flush=True)
    print("EMU_CALIB=" + json.dumps({"legmap": c.legmap, "sign": c.sign, "turns": c.turns, "zero": c.zero}), flush=True)
    try:
        emu.c0, emu.base = clock.now(), rig.world.p.t  # serving starts now
        emu.serve(tp, stop)
    finally:
        tp.close()
        os.close(slave)
        print(f"EMU_DONE {emu.stats}", flush=True)


if __name__ == "__main__":
    main()
