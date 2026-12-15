"""End-to-end Python <-> Rust `sp2-daemon` integration and fault-injection tests."""

from __future__ import annotations

import os
import pty
import select
import shutil
import subprocess
import threading
import time
import tty
from pathlib import Path

import numpy as np
import pytest

from core import paths
from core.rig import rig_of
from host.link import wire
from host.link.calmodel import IDENTITY
from host.rtclient.conn import RtClient, RtDaemonProcess
from host.rtclient.env import daemon_bin
from host.rtclient.machine import RtMachine
from host.rtclient.protocol import (
    KIND_BIN_POSE,
    TAPE_SAMPLE_BYTES,
    TELEMETRY_BYTES,
    TapeSample,
    Telemetry,
    pack_fast_target,
)
from host.served.rtrun import RtRunner
from host.session.host import Host
from kin.crank import CrankIK


def _sp2_daemon_binary() -> Path:
    """The daemon binary: built here with cargo when it is absent; a node with no Rust toolchain skips (.github/workflows/rtcore.yml gates Rust)."""
    bin_path = daemon_bin()
    if bin_path.is_file():
        return bin_path
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo" / "bin" / "cargo")
    if not Path(cargo).is_file():
        pytest.skip("no sp2-daemon binary and no cargo on this node")
    manifest = paths.ROOT / "rtcore" / "Cargo.toml"
    subprocess.run([cargo, "build", "--release", "--locked", "--manifest-path", str(manifest), "-p", "sp2-daemon"], check=True)
    return daemon_bin()


class _FakeG474Pty:
    """Minimal fake G474 speaking real COBS+CRC wire protocol over a POSIX PTY."""

    def __init__(self, q0: np.ndarray, cfg_crc: int) -> None:
        self.master_fd, self.slave_fd = pty.openpty()
        tty.setraw(self.slave_fd)
        self.slave_path = os.ttyname(self.slave_fd)
        os.set_blocking(self.master_fd, False)
        self._q = np.asarray(q0, dtype=float).copy()
        self._cfg_crc = cfg_crc
        self._state = "off"
        self._stop_ev = threading.Event()
        self.targets_seen = 0
        self.stops_seen = 0
        self.error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, name="fake-g474", daemon=True)
        self._thread.start()

    def _write_all(self, data: bytes, timeout: float = 0.05) -> bool:
        view = memoryview(data)
        sent = 0
        deadline = time.monotonic() + timeout
        while sent < len(data):
            try:
                n = os.write(self.master_fd, view[sent:])
                sent += n
            except BlockingIOError:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return False
                select.select([], [self.master_fd], [], min(rem, 0.005))
            except OSError:
                return False
        return True

    def _handle_msg(self, msg: object) -> None:
        if isinstance(msg, wire.Target):
            self._tgt = (self._tgt + 1) & 0xFFFF
            self.targets_seen += 1
            if self._state == "on":
                self._q = np.asarray(msg.q, dtype=float)
        elif isinstance(msg, wire.PowerCmd):
            self._ack = msg.seq
            self._state = {"enable": "on", "stop": "stopped", "release": "off", "clear": "off"}.get(msg.action, self._state)
            if msg.action == "stop":
                self.stops_seen += 1
            self._write_all(wire.encode(wire.Reply(msg.seq, True, "ok")), timeout=0.2)
        elif isinstance(msg, wire.ConfigCmd):
            self._ack = msg.seq
            self._cfg_crc = wire.config_crc(msg.addr, msg.sign, msg.turns, msg.current)
            self._write_all(wire.encode(wire.Reply(msg.seq, True, "ok")), timeout=0.2)

    def _emit_status(self, now: float) -> None:
        self._seq = (self._seq + 1) & 0xFFFF
        drives = ("on",) * 6 if self._state == "on" else ("off",) * 6
        st = wire.Status(np.full(6, now, dtype=float), self._q.copy(), self._state, drives, None, False, now, 0.0)
        frame = wire.encode(wire.StatusMsg(self._seq, st, 1, self._cfg_crc, self._tgt, self._ack, wire.QOK_ALL))
        self._write_all(frame, timeout=0.002)

    def _run(self) -> None:
        dec = wire.Decoder()
        origin = time.monotonic()
        next_st = origin
        self._seq = self._tgt = self._ack = 0
        try:
            while not self._stop_ev.is_set():
                wait = max(0.0, min(0.002, next_st - time.monotonic()))
                rlist, _, _ = select.select([self.master_fd], [], [], wait)
                if rlist:
                    try:
                        data = os.read(self.master_fd, 4096)
                    except OSError:
                        data = b""
                    for msg in dec.feed(data):
                        self._handle_msg(msg)
                now_mono = time.monotonic()
                if now_mono >= next_st:
                    next_st = now_mono + 0.002
                    self._emit_status(now_mono - origin)
        except BaseException as exc:
            self.error = exc

    def close(self) -> None:
        self._stop_ev.set()
        self._thread.join(timeout=1.0)
        for fd in (self.master_fd, self.slave_fd):
            try:
                os.close(fd)
            except OSError:
                pass


def test_protocol_constants_match_rust_layout() -> None:
    assert TELEMETRY_BYTES == 204
    assert TAPE_SAMPLE_BYTES == 60
    pkt = pack_fast_target(KIND_BIN_POSE, [0.0, 0.0, 1.0, 0.0, 0.0, 0.0], 0.05)
    assert len(pkt) == 4 + 1 + 56


def test_rtmachine_and_rtrunner_drive_trajectory_and_tape() -> None:
    bin_path = _sp2_daemon_binary()
    rig = rig_of()
    ik = CrankIK(rig)
    q0 = ik.solve(np.zeros(6))
    board = _FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    try:
        machine = RtMachine(
            device=board.slave_path,
            calib=IDENTITY,
            binary=bin_path,
            rate_hz=400.0,
            link_timeout=0.3,
        )
        machine.open()
        try:
            host = Host(rig, 400.0)
            runner = RtRunner(host, machine, machine.clock, rate=400.0)
            tape_rows: list[tuple[float, np.ndarray]] = []
            runner.sent_log = tape_rows
            runner.start()
            try:
                # Wait for link up.
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and machine.lost is not None:
                    time.sleep(0.01)
                assert machine.lost is None

                machine.power("enable")
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and machine.status().state != "on":
                    time.sleep(0.01)
                assert machine.status().state == "on"

                # Upload and execute a smooth 0.1 s sinusoidal z-trajectory (40 samples @ 400 Hz).
                dt = 1.0 / 400.0
                poses = [[0.0, 0.0, 2.0 * 0.5 * (1.0 - np.cos(2.0 * np.pi * k / 39.0)), 0.0, 0.0, 0.0] for k in range(40)]
                assert machine.client is not None
                machine.client.load_trajectory(1, dt, poses)
                machine.client.rpc("start_trajectory")
                time.sleep(0.18)

                assert board.targets_seen >= 20
                assert len(tape_rows) >= 20
                stats = machine.stats
                assert stats["ticks"] >= 20
                assert stats["trips"] == 0
                assert runner.jitter()["n"] >= 20

                machine.power("release")
            finally:
                runner.stop()
        finally:
            machine.close()
    finally:
        board.close()


def test_abrupt_python_disconnect_triggers_daemon_brake() -> None:
    """Fault injection: if the Python IPC client vanishes abruptly while drives are ON,
    sp2-daemon MUST immediately emit POWER(stop) to the G474 without waiting for Python."""
    bin_path = _sp2_daemon_binary()
    rig = rig_of()
    q0 = CrankIK(rig).solve(np.zeros(6))
    board = _FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    proc = RtDaemonProcess(
        binary=bin_path,
        serial_device=board.slave_path,
        rig_path=paths.ASSETS / "rig.json",
        config={"addr": [1, 2, 3, 4, 5, 6], "sign": [1] * 6, "turns": [0] * 6, "current": list(IDENTITY.current_ma), "link_timeout_s": 0.3},
        rate_hz=400.0,
    )
    telem: list[Telemetry] = []
    tape: list[TapeSample] = []
    try:
        client = RtClient(proc.sock_path, on_telemetry=telem.append, on_tape=tape.extend)
        client.rpc("ping")
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not (telem and telem[-1].link_up):
            time.sleep(0.01)
        assert telem and telem[-1].link_up

        client.rpc("power", {"action": "enable"})
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and telem[-1].state != "on":
            time.sleep(0.01)
        assert telem[-1].state == "on"
        assert board.stops_seen == 0

        # Simulate sudden Python process death by dropping the Unix socket directly.
        client.close()

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and board.stops_seen == 0:
            time.sleep(0.01)
        assert board.stops_seen >= 1, "sp2-daemon did not send POWER(stop) on abrupt IPC EOF"
    finally:
        proc.close()
        board.close()
