"""An emulated G474 on a pty: the real link's code tested end to end without hardware.

    uv run python -m host.emulator [--ball golf] [--seed 0] [--booted] [--timescale 1]
        EMU_DEVICE=/dev/ttys012      (printed once the machine is built: connect a host to it)

The process speaks the G474's USB protocol (host/wire.py) on a pty and runs, behind it, the Python firmware
(host/firmware.py via host/machine.py SimMachine) over the MuJoCo plant (balance/plant.py): host <-> pty <->
emulated G474 <-> simulated plant. It runs on the wall clock (× `timescale`: host/linkio.py Clock, the same
scale the host uses): the plant advances to the clock's time between reads, the host's TARGET frames reach
`SimMachine.send` with their tags (the firmware's playout absorbs the epoch difference as it does the
crystals'), POWER commands reach `power` and are answered, and a STATUS goes out every F5 timer tick. Cold by
default as the live session builds one: lying on its stops, booting to `off`; `--booted`: on at pose 0.

What it does not model: the USB bus (no latency, jitter or loss beyond the pty's; host/usb.py has those for the
simulated link), the CAN buses' faults, a wiring other than the plant's (CONFIG with another leg map or sign is
refused; CONFIG in any state but off/booting is refused: wire.py's rule). Faults for tests are signals: SIGUSR1 toggles MUTE (the uplink goes silent, the downlink still works),
SIGUSR2 toggles DEAF (host frames are ignored: a G474 whose USB RX hung; its USB_FAULT then fires).
"""

from __future__ import annotations

import argparse
import math
import os
import signal
import subprocess
import sys
import threading
import tty
import zlib
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from . import wire
from .calib import IDENTITY
from .linkio import Clock, FdTransport, LinkClosed

LANDING = 1.5  # s a cold machine is left to fall onto its stops (host/live.py LANDING)
CONFIG_STATES = ("off", "booting")  # CONFIG is taken only here (wire.py)
REPORT_HZ = 800.0  # the F5 timer: one STATUS per tick (controller-g474.md §5)
READY_TIMEOUT = 300.0  # s launch() waits for the build (a cold one is 5-20 s; a loaded computer more)
FW_ID = zlib.crc32(Path(__file__).with_name("firmware.py").read_bytes()) & 0xFFFFFFFF  # the Python firmware's source hash


def build(ball: str = "golf", seed: int = 0, booted: bool = False):
    """A SimMachine as the live session builds one (host/live.py _assemble), cold unless `booted`."""
    from balance.plant import Plant  # noqa: PLC0415 — the simulator loads only here

    from .machine import calibrate, machine_clocks, wired  # noqa: PLC0415

    rng = np.random.default_rng(seed)
    clocks, tim = machine_clocks(rng)
    abs0 = rng.uniform(0, 2 * np.pi, 6)
    if booted:
        return wired(Plant(ball, clocks=clocks, abs0=abs0), tim, rng)[0]
    p = Plant(ball, clocks=clocks, powered=False, abs0=abs0)
    cal = calibrate(p, np.zeros(p.n))
    p.advance(LANDING)
    return wired(p, tim, rng, cal=replace(cal, land=p.cranks()[0] - p.q0))[0]


class _NoHost:
    rate = 1.0


class Emulator:
    def __init__(self, machine, clock: Clock, report_hz: float = REPORT_HZ, configured: bool = False):
        from .runner import Runner  # noqa: PLC0415

        self.m, self.clock, self.period = machine, clock, 1 / report_hz
        self.runner = Runner(_NoHost(), machine)  # pyright: ignore[reportArgumentType] — no host: the runner only steps the machine, the kernel's way
        self.runner.next = math.inf
        self.base = machine.t  # plant s at serving's start
        self.c0 = clock.now()
        self.dec = wire.Decoder()
        self.seq = 0
        self.cfg = IDENTITY.config().crc if configured else 0  # (a booted machine was configured before: it holds the plant's wiring)
        self.tgt = self.ack = 0  # STATUS.tgt, .ack: TARGET frames applied, seq of the last POWER/CONFIG processed (wire.py)
        self.mute = self.deaf = False
        self.next_report = machine.t
        self.stats = {"targets": 0, "power": 0, "status": 0, "dropped_up": 0, "behind_max": 0.0}  # behind_max: plant s the clock ran ahead

    def _advance(self) -> float:
        """The plant on toward the clock's time by at most one report period (frames are read between steps, so a stall
        is a plant that runs behind, not a host that looks silent); how far behind it is, plant s."""
        want = self.base + self.clock.now() - self.c0
        self.runner.advance(min(want, self.m.t + self.period))
        return want - self.m.t

    def _handle(self, msg, tp) -> None:
        if self.deaf:
            return
        if isinstance(msg, wire.Target):
            self.m.send(msg.q, msg.tag)
            self.stats["targets"] += 1
            self.tgt = (self.tgt + 1) & 0xFFFF
        elif isinstance(msg, wire.PowerCmd):
            self.stats["power"] += 1
            try:
                self.m.power(msg.action)
                self._put(tp, wire.Reply(msg.seq, True))
            except ValueError as e:
                self._put(tp, wire.Reply(msg.seq, False, str(e)))
            self.ack = msg.seq
        elif isinstance(msg, wire.ConfigCmd):
            state = self.m.status().state
            if state not in CONFIG_STATES:  # the CONFIG rule (wire.py): a map changed under powered drives moves a crank a turn
                self._put(tp, wire.Reply(msg.seq, False, f"config: not while {state} (stop and release the drives, or power-cycle)"))
            elif msg.addr != IDENTITY.legmap or msg.sign != IDENTITY.sign:
                self._put(tp, wire.Reply(msg.seq, False, "the emulated machine is wired as the plant is (legmap 1-6, sign +1)"))
            else:
                self.cfg = msg.crc
                self._put(tp, wire.Reply(msg.seq, True))
            self.ack = msg.seq

    def _put(self, tp: FdTransport, msg) -> None:
        try:
            tp.write(wire.encode(msg))
        except LinkClosed:
            self.stats["dropped_up"] += 1  # (nobody reads: a real G474 does not wait for the PC either)

    def _report(self, tp) -> None:
        if self.mute:
            return
        self.seq = (self.seq + 1) & 0xFFFF
        self._put(tp, wire.StatusMsg(self.seq, self.m.status(), FW_ID, self.cfg, self.tgt, self.ack))
        self.stats["status"] += 1

    def serve(self, tp: FdTransport, stop: threading.Event) -> None:
        while not stop.is_set():
            behind = self._advance()
            self.stats["behind_max"] = max(self.stats["behind_max"], behind)
            data = tp.read(0.0 if behind > 0 else min(self.clock.wall(-behind), 0.05))  # behind: no waiting; ahead: until the clock catches up
            for msg in self.dec.feed(data):
                self._handle(msg, tp)
            if self.m.t >= self.next_report:
                self._report(tp)
                self.next_report = self.m.t + self.period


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

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()


def launch(ball: str = "golf", seed: int = 0, booted: bool = False, timescale: float = 1.0) -> EmuProcess:
    """The emulator as a child process (its own plant), once it has printed its device; RuntimeError if it does not come up."""
    cmd = [sys.executable, "-m", "host.emulator", "--ball", ball, "--seed", str(seed), "--timescale", str(timescale)]
    proc = subprocess.Popen(cmd + (["--booted"] if booted else []), stdout=subprocess.PIPE, text=True,
                            cwd=Path(__file__).resolve().parent.parent)
    box: list = []
    reader = threading.Thread(target=lambda: box.append(proc.stdout.readline()), daemon=True)  # pyright: ignore[reportOptionalMemberAccess]
    reader.start()
    reader.join(READY_TIMEOUT)
    line = box[0].strip() if box else ""
    if not line.startswith("EMU_DEVICE="):
        proc.kill()
        raise RuntimeError(f"the emulator did not come up within {READY_TIMEOUT:.0f} s (it said {line!r}, exit {proc.poll()})")
    return EmuProcess(proc, line.split("=", 1)[1])


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--ball", default="golf")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--booted", action="store_true", help="on at pose 0 instead of cold")
    ap.add_argument("--timescale", type=float, default=1.0, help="link seconds per wall second (the host must use the same)")
    args = ap.parse_args(argv)
    machine = build(args.ball, args.seed, args.booted)
    clock = Clock(args.timescale)
    emu = Emulator(machine, clock, configured=args.booted)
    tp, device, slave = open_pty()
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGUSR1, lambda *_: setattr(emu, "mute", not emu.mute))
    signal.signal(signal.SIGUSR2, lambda *_: setattr(emu, "deaf", not emu.deaf))
    print(f"EMU_DEVICE={device}", flush=True)
    try:
        emu.c0, emu.base = clock.now(), machine.t  # serving starts now
        emu.serve(tp, stop)
    finally:
        tp.close()
        os.close(slave)
        print(f"EMU_DONE {emu.stats}", flush=True)


if __name__ == "__main__":
    main()
