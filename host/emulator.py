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
G474 whose USB RX hung; its USB_FAULT then fires); and, as lines on stdin (EmuProcess.command), the drives' (host/emu/drivelink.py):
`fault <leg> mute|frozen_f5|trip|lose_enable [off]`, and `reboot <cause>` (the firmware powers up again, the drives as they were).
With `--camera-fd N` (mujoco plant) the sim's camera looks at the plant and writes its frames to fd N (host/emu/camwire.py, read by
host/emucam.py), and `ball place|drop|throw|remove [json]` on stdin is the world's hand; without it nothing of this runs.

What it does not model: the USB bus (no latency, jitter or loss beyond the pty's; host/usb.py has those for the simulated link),
bus-off and error frames (the buses are balance/can.py's), a wiring other than the identity one."""

from __future__ import annotations

import argparse
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import tty
from dataclasses import dataclass, field
from pathlib import Path

from host.calib import Calib

from .emu import rig as R
from .linkio import Clock, FdTransport, LinkClosed

READY_TIMEOUT = 300.0  # s launch() waits for the build (a cold one is 5-20 s; a loaded computer more)
CHUNK = 0.004  # plant s the world advances between two looks at the pty


class Emulator:
    def __init__(self, rig: R.Rig, clock: Clock, cam=None):
        self.rig, self.clock, self.cam = rig, clock, cam  # cam: a host/emu/camwire.py CamWire, or None
        self.base, self.c0 = rig.world.p.t, clock.now()  # plant s at serving's start
        self.mute = self.deaf = False
        self.cmds: queue.SimpleQueue = queue.SimpleQueue()
        self.stats = {"down": 0, "up": 0, "dropped_up": 0, "behind_max": 0.0}  # behind_max: plant s the clock ran ahead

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
            from .emu.camwire import parse_ball  # noqa: PLC0415

            act, msg = parse_ball(line)
            try:
                if self.cam is None:
                    raise ValueError("the emulator runs without its camera, so it has no ball (--camera-fd)")
                reply = {"info": self.cam.ball(act, msg)}
            except ValueError as e:  # (a flick with no ball, a throw that is not physical: said, the emulator goes on)
                reply = {"refused": f"{act}: {e}"}
            print("EMU_BALL " + json.dumps(reply), flush=True)
        else:
            raise ValueError(f"emulator command {line!r}: fault <leg> <kind> [off] | fault <leg> turn <k> | reboot <cause> | ball <act> [json] (--camera-fd)")

    def _advance(self) -> float:
        """The world on toward the clock's time by at most CHUNK; how far behind it is, plant s."""
        w, ghost = self.rig.world, self.rig.ghost
        want = self.base + self.clock.now() - self.c0
        if ghost:
            ghost.feed(w.p.t)
        w.advance(min(want, w.p.t + CHUNK) if self.cam is None else min(want, w.p.t + CHUNK, self.cam.next_event()))
        w._emit()
        if self.cam is not None:
            self.cam.pump()
        return want - w.p.t

    def serve(self, tp: FdTransport, stop: threading.Event) -> None:
        w = self.rig.world
        while not stop.is_set():
            while not self.cmds.empty():
                self._apply(self.cmds.get())
            behind = self._advance()
            self.stats["behind_max"] = max(self.stats["behind_max"], behind)
            out = self.rig.app.up_bytes()
            if out and not self.mute:
                try:
                    tp.write(out)
                    self.stats["up"] += len(out)
                except LinkClosed:
                    self.stats["dropped_up"] += len(out)  # (nobody reads: a real G474 does not wait for the PC either)
            data = tp.read(0.0 if behind > 0 else min(self.clock.wall(-behind), 0.005))  # behind: no waiting; ahead: until the clock catches up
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


@dataclass
class EmuProcess:
    proc: subprocess.Popen
    device: str
    calib: Calib
    ball_kind: str = "golf"  # its ball (balance/ball.py BALLS: launch's `ball`)
    replies: queue.SimpleQueue = field(default_factory=queue.SimpleQueue)  # its stdout's EMU_BALL answers (dict), in order
    lock: threading.Lock = field(default_factory=threading.Lock)  # one ball command and its answer at a time

    def __post_init__(self) -> None:
        threading.Thread(target=self._read, name="emu-stdout", daemon=True).start()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:  # (after the two launch lines: launch() read them)
            if line.startswith("EMU_BALL "):
                self.replies.put(json.loads(line[len("EMU_BALL "):]))

    def command(self, line: str) -> None:
        """A line for the emulator's stdin (Emulator.command): a drive's fault, a reboot."""
        assert self.proc.stdin is not None
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def ball(self, act: str, **msg) -> dict | None:
        """The world's hand (host/verbtable.py BALL_ACTIONS; msg as the page's): what a drop or throw let go (pitch.describe), else None;
        ValueError: refused (no ball to flick, a throw that is not physical, no camera). RuntimeError: the emulator did not answer."""
        with self.lock:
            self.command(f"ball {act} {json.dumps(msg)}" if msg else f"ball {act}")
            try:
                reply = self.replies.get(timeout=READY_TIMEOUT)  # (its serving loop applies it within one pass: this only finds a dead one)
            except queue.Empty:
                raise RuntimeError(f"the emulator did not answer `ball {act}` (exit {self.proc.poll()})") from None
        if "refused" in reply:
            raise ValueError(reply["refused"])
        return reply["info"]

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()


def launch(ball: str = "golf", seed: int = 0, booted: bool = False, timescale: float = 1.0, plant: str = "mujoco",
           camera_fd: int | None = None, camera_truth: bool = False, camera_marks: bool = False, clock: str | None = None) -> EmuProcess:
    """The emulator as a child process (its own plant), once it has printed its device and calibration; RuntimeError if it does not come up.
    camera_fd: a pipe's write end the child inherits (the same number there) for its camera's frames (host/emu/camwire.py). clock: the
    host's shared clock file (host/linkio.py Clock `path`): the child reads its link time, pauses and scale changes included (timescale unused)."""
    cmd = [sys.executable, "-m", "host.emulator", "--ball", ball, "--seed", str(seed), "--timescale", str(timescale), "--plant", plant,
           *(["--clock", clock] if clock else [])]
    cam = [] if camera_fd is None else ["--camera-fd", str(camera_fd), *(["--camera-truth"] if camera_truth else []),
                                        *(["--camera-marks"] if camera_marks else [])]
    proc = subprocess.Popen(cmd + (["--booted"] if booted else []) + cam, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                            cwd=Path(__file__).resolve().parent.parent, pass_fds=() if camera_fd is None else (camera_fd,))
    box: list = []

    def read() -> None:
        assert proc.stdout is not None
        box.extend([proc.stdout.readline().strip(), proc.stdout.readline().strip()])

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(READY_TIMEOUT)
    if len(box) < 2 or not box[0].startswith("EMU_DEVICE=") or not box[1].startswith("EMU_CALIB="):
        proc.kill()
        raise RuntimeError(f"the emulator did not come up within {READY_TIMEOUT:.0f} s (it said {box!r}, exit {proc.poll()})")
    d = json.loads(box[1].split("=", 1)[1])
    calib = Calib(tuple(d["legmap"]), tuple(d["sign"]), tuple(d["turns"]), tuple(d["zero"]), {"note": "the emulator's wiring and landing"})
    return EmuProcess(proc, box[0].split("=", 1)[1], calib, ball)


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
        from .emu.markwire import MarkWire  # noqa: PLC0415

        cam = MarkWire(getattr(rig.world.p, "plant", rig.world.p), args.camera_fd, args.seed)
    elif args.camera_fd is not None:
        from .emu.camwire import CamWire  # noqa: PLC0415

        cam = CamWire(getattr(rig.world.p, "plant", rig.world.p), args.camera_fd, args.seed, args.camera_truth)
    emu = Emulator(rig, clock, cam)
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
