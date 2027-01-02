"""The host's side of the emulator's process (host/emu/emulator.py, the emulated G474 on a pty): `launch` starts it and waits for its
device and calibration; EmuProcess speaks its stdin/stdout protocol: lines in (`fault`, `reboot`, `ball`, `disturb`), and out one
answer per line (EMU_ANSWER) and the world report (EMU_WORLD, the latest kept). Nothing of the simulator loads
here: the child has it."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

from host.base import machines
from host.link.calmodel import Calib
from hwc.motor.clock import Clock, shared_clock
from hw.ball import BENCH

READY_TIMEOUT = (
    300.0  # s launch() waits for the build (a cold one is 5-20 s; a loaded computer more); an asked line, a dead child
)


@dataclass
class EmuProcess:
    proc: subprocess.Popen
    device: str
    calib: Calib
    ball_kind: str = BENCH  # its ball (hw/ball.py BALLS: launch's `ball`)
    replies: queue.SimpleQueue = field(
        default_factory=queue.SimpleQueue
    )  # its stdout's answers (EMU_ANSWER: dict), in order
    lock: threading.Lock = field(default_factory=threading.Lock)  # one asked command and its answer at a time
    world: dict | None = (
        None  # its latest EMU_WORLD (host/emu/worldwire.py: the ball, the load, the disturbances); None: none yet
    )
    reader: threading.Thread | None = None  # the stdout reader (ends at the child's EOF)
    clock: Clock | None = (
        None  # the file-backed clock launch() made for the child (None: the caller's); removed on close
    )
    # Held open until close(), so the device's name stays this board's: the kernel gives a dead pty's name to the next one opened, and the host
    # of a board that died, still reconnecting, took the board that another host had just started.
    name_fd: int = -1

    def __post_init__(self) -> None:
        self.reader = threading.Thread(target=self._read, name="emu-stdout", daemon=True)
        self.reader.start()
        try:
            self.name_fd = os.open(self.device, os.O_RDWR | os.O_NOCTTY)
        except OSError as e:
            self.close()
            raise RuntimeError(f"the emulator's device cannot be opened (exit {self.proc.poll()}): {e}") from e

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:  # (after the two launch lines: launch() read them)
            kind, _, body = line.partition(" ")
            if kind == "EMU_WORLD":
                self.world = json.loads(body)
            elif kind == "EMU_ANSWER":
                self.replies.put(json.loads(body))

    def ask(self, line: str) -> dict:
        """A line for the emulator's stdin and its answer, one line on stdout (its serving loop applies it within one pass); ValueError: refused.
        RuntimeError: the emulator did not answer (gone)."""
        assert self.proc.stdin is not None
        with self.lock:
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()
            try:
                reply = self.replies.get(timeout=READY_TIMEOUT)
            except queue.Empty:
                raise RuntimeError(
                    f"the emulator did not answer `{line.split()[0]}` (exit {self.proc.poll()})"
                ) from None
        if "refused" in reply:
            raise ValueError(reply["refused"])
        return reply

    def command(self, line: str) -> None:
        """A drive's fault, a reboot (Emulator.command), done when this returns: what the host sends the board next cannot pass it on the way."""
        self.ask(line)

    def ball(self, act: str, **msg) -> dict | None:
        """The world's hand (host/contract/verbtable.py BALL_ACTIONS, or `preview`; msg as the page's): what a drop or throw let go or a preview
        predicts (pitch.describe), else None;
        ValueError: refused (no ball to flick, a throw that is not physical, no camera). RuntimeError: the emulator did not answer."""
        return self.ask(f"ball {act} {json.dumps(msg)}" if msg else f"ball {act}")["info"]

    def disturb(self, msg: dict) -> int | None:
        """A page's sim.disturb or stream (host/emu/worldwire.py): a new event's id, else None; ValueError: refused."""
        return self.ask(f"disturb {json.dumps(msg)}").get("id")

    def close(self) -> None:
        """The child stopped and reaped, and its pipes closed (each one an fd held until GC otherwise: a test run's emulators add up)."""
        _CHILDREN.discard(self.proc)
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        if self.reader is not None:
            self.reader.join(2.0)  # its EOF, now the child is gone: stdout is not closed under a read
        _close_pipes(self.proc, stdout=self.reader is None or not self.reader.is_alive())
        if self.name_fd >= 0:
            os.close(self.name_fd)
            self.name_fd = -1
        if self.clock is not None:
            _drop(self.clock)


_CHILDREN: set[subprocess.Popen] = (
    set()
)  # the emulators launch() started and close() has not stopped: reap_children() ends the rest


def reap_children() -> int:
    """Stop every emulator still running that launch() started (a test session's end: an EmuProcess its test never closed); the number."""
    left = [p for p in _CHILDREN if p.poll() is None]
    for p in left:
        p.terminate()
    for p in left:
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
    _CHILDREN.clear()
    return len(left)


def _drop(clock: Clock) -> None:
    """Let go of a file this process made for a child, once the child is gone."""
    path = clock.path
    clock.detach()
    if path is not None:
        try:
            os.unlink(path)
        except OSError:
            pass


def _close_pipes(proc: subprocess.Popen, stdout: bool = True) -> None:
    """A child's stdin (a flush to a dead child: BrokenPipeError, nothing to deliver) and its stdout, unless a reader still holds it."""
    for f in (proc.stdin, proc.stdout if stdout else None):
        if f is not None and not f.closed:
            try:
                f.close()
            except OSError:
                pass


def _child_args(
    ball, seed, booted, timescale, plant, camera_fd, camera_truth, camera_marks, clock, addr, unpowered, machine, mjcf
) -> list[str]:
    """The emulator child's command line (`launch`'s arguments, as its own flags)."""
    if machine != "stewart":  # another machine is the shared process over its own headers and model
        folder = machines.header(machine).parent
        cmd = [sys.executable, "-m", "hwc.motor.emu.emulator", "--machine", str(folder)]
        cmd += [
            "--include",
            str(folder.parents[1].parent / "common"),
            "--seed",
            str(seed),
            "--timescale",
            str(timescale),
        ]
        cmd += ([] if mjcf is None else ["--mjcf", str(mjcf)]) + (["--clock", clock] if clock else [])
        return cmd + ([] if unpowered else ["--powered"])
    cmd = [
        sys.executable,
        "-m",
        "host.emu.emulator",
        "--ball",
        ball,
        "--seed",
        str(seed),
        "--timescale",
        str(timescale),
        "--plant",
        plant,
    ]
    cmd += ["--clock", clock] if clock else []
    cmd += ["--booted"] if booted else []
    cmd += [] if unpowered else ["--powered"]  # (the bench starts dark: the emulator's default, #511)
    cmd += [] if addr is None else ["--addr", ",".join(str(x) for x in addr)]
    if camera_fd is not None:
        cmd += (
            ["--camera-fd", str(camera_fd)]
            + (["--camera-truth"] if camera_truth else [])
            + (["--camera-marks"] if camera_marks else [])
        )
    return cmd


def launch(
    ball: str = BENCH,
    seed: int = 0,
    booted: bool = False,
    timescale: float = 1.0,
    plant: str = "mujoco",
    camera_fd: int | None = None,
    camera_truth: bool = False,
    camera_marks: bool = False,
    clock: str | None = None,
    addr: list | None = None,
    unpowered: bool = True,
    machine: str = "stewart",
    mjcf: str | Path | None = None,
) -> EmuProcess:
    """The emulator as a child process (its own plant), once it has printed its device and calibration; RuntimeError if it does not come up.
    camera_fd: a pipe's write end the child inherits (the same number there) for its camera's frames (host/emu/camwire.py). clock: the
    host's shared clock file (hwc/motor/clock.py Clock `path`): the child reads its link time, pauses and scale changes included (timescale unused)."""
    owned = (
        None if clock is not None else Clock(timescale, path=shared_clock())
    )  # no host clock: this process makes the child's, so the caller's time is the emulator's
    clock = clock if owned is None else owned.path
    cmd = _child_args(
        ball,
        seed,
        booted,
        timescale,
        plant,
        camera_fd,
        camera_truth,
        camera_marks,
        clock,
        addr,
        unpowered,
        machine,
        mjcf,
    )
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        cwd=Path(__file__).resolve().parents[2],
        pass_fds=() if camera_fd is None else (camera_fd,),
    )
    _CHILDREN.add(proc)
    box: list = []

    def read() -> None:
        assert proc.stdout is not None
        box.extend([proc.stdout.readline().strip(), proc.stdout.readline().strip()])

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(READY_TIMEOUT)
    if len(box) < 2 or not box[0].startswith("EMU_DEVICE=") or not box[1].startswith("EMU_CALIB="):
        proc.kill()
        proc.wait()
        _CHILDREN.discard(proc)
        reader.join(2.0)
        _close_pipes(proc, stdout=not reader.is_alive())
        if owned is not None:
            _drop(owned)
        raise RuntimeError(
            f"the emulator did not come up within {READY_TIMEOUT:.0f} s (it said {box!r}, exit {proc.poll()})"
        )
    d = json.loads(box[1].split("=", 1)[1])
    calib = Calib(
        tuple(d["legmap"]),
        tuple(d["sign"]),
        tuple(d["turns"]),
        tuple(d["zero"]),
        {"note": "the emulator's wiring and landing"},
        current_ma=tuple(d["current_ma"]),
    )
    return EmuProcess(proc, box[0].split("=", 1)[1], calib, ball, clock=owned)
