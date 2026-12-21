"""End-to-end Python <-> Rust `sp2-daemon` integration and fault-injection tests."""

from __future__ import annotations

import dataclasses
import math
import os
import pty
import select
import signal
import struct
import threading
import time
import tty
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import psutil
import pytest

from core import paths
from core.rig import rig_of
from host.base.clock import Clock, shared_clock
from host.base.eventlog import EventLog
from host.base.linkvocab import FanState, MpwrState
from host.link import wire
from host.link.calmodel import IDENTITY
from host.machine.silence import HostSilence
from host.rtclient.conn import RtClient, RtDaemonProcess, RtRpcRefused
from host.rtclient.env import Binary
from host.rtclient.machine import RtMachine
from host.rtclient.protocol import (
    KIND_BIN_POSE,
    TAPE_SAMPLE_BYTES,
    TELEMETRY_BYTES,
    Telemetry,
    decode_tape_batch,
    pack_fast_target,
)
from host.served import realreprobe, realturn
from host.served import realmove
from host.served.realhold import broken, daemon_dropped
from host.served.rtrun import RtRunner
from host.session.basicmodes import Follow, Hold
from host.session.host import Host
from host.tapes.runlog import SentLog
from kin.crank import CrankIK
from tests.livestub import rt_runner_stub, runner_stub, session_stub
from tests.rtstub import sp2_daemon_binary


def named(path: Path) -> Binary:
    """The daemon a test names, the way SP2_DAEMON_BIN names one: the record RtMachine launches (#1383)."""
    return Binary("env", path, present=path.is_file())


HEALTH_S = 0.1  # the G474 sends its HEALTH at 10 Hz (fw_wire_health)
LAG_S = 2.0  # #1435: the link clock is held this far behind the daemon's wall clock (less the daemon's start delay after the clock file was made)


def _health_frame() -> wire.HealthMsg:
    """A HEALTH frame with every tail set (the layout the G474 sends now): the values the host reads back through the daemon."""
    return wire.HealthMsg(
        seq=7,
        f5_deferred=1,
        f5_clipped=2,
        stray=3,
        bad_crc=4,
        tx_refused=5,
        tec=(6, 7),
        rec=(8, 9),
        asks=(10,) * 6,
        misses=(11,) * 6,
        skips=(12,) * 6,
        slips=(13,) * 6,
        giveups=(14,) * 6,
        reset=3,
        up_ms=500,
        turns=(1, -2, 3, 0, 0, 0),
        turns_crc=48879,
        aux=(1, 2, 3, 4, 5, 6, 7),
        fan=FanState(level=500, pm=480, duty=470, kick=False),
        mpwr=MpwrState(on=True, ms=1200, dwell_ms=0),
        ambiguous=(None, math.radians(1.5), None, None, None, None),
        down=(0, 1, 0, 2),
        quiet=(2, 0, 500),
        tgt=(4, 0, 1),
    )


MOTION_STATUS_GAP_S = 0.05  # s: a STATUS gap after an accepted MOTION, under the daemon's 0.1 s staleness (serial_io.rs MOTION_READ_MAX_AGE_S)


class FakeG474Pty:
    """Minimal fake G474 speaking real COBS+CRC wire protocol over a POSIX PTY. `health`: it also sends its HEALTH frame at 10 Hz."""

    def __init__(self, q0: np.ndarray, cfg_crc: int, health: bool = False) -> None:
        self.master_fd, self.slave_fd = pty.openpty()
        tty.setraw(self.slave_fd)
        self.slave_path = os.ttyname(self.slave_fd)
        os.set_blocking(self.master_fd, False)
        self._q = np.asarray(q0, dtype=float).copy()
        self.cfg_crc = cfg_crc
        self._health = health
        self.silent_on_release = False  # the G474 stops its HEALTH with a release (the act-time gate, #1419)
        self.muted = False  # the board is detached: it reads nothing and says nothing, so the daemon's link goes down
        self.power_actions: list[tuple[str, int | None]] = []
        self.state = "off"
        self.fault: str | None = None  # the fault text every STATUS carries (the G474 rewrites it after a fault)
        self._stop_ev = threading.Event()
        self.targets_seen = 0
        self.stops_seen = 0
        self.statuses_sent = 0  # STATUS frames written to the pty, read or not
        self.cfg_q_ref: tuple | None = (
            None  # the q_ref of the last CONFIG the G474 took (wire rev 2: per leg, float | None)
        )
        self.error: BaseException | None = None
        self.quiet = _health_frame().quiet or (
            0,
            0,
            0,
        )  # HEALTH quiet: host silences begun, held now, the longest ms (SC3, #1199)
        self.held_targets = 0  # TARGETs that came while held: the G474 refuses them
        self.motions: list[tuple[int, bool]] = []  # the MOTION requests: (epoch, accepted)
        self.origins: list[
            tuple[int, ...]
        ] = []  # the ORIGINs read: each leg's whole turn (wire.NO_TURN: kept), answered ok
        self.refuse_origin: str | None = None  # a text: every ORIGIN is refused with it
        self.refuse_motion = (
            False  # True: every MOTION is refused (a board whose hold changed under the host's request)
        )
        self._status_after = 0.0  # no STATUS before this monotonic time (after an accepted MOTION)
        # how the G474 answers a POWER(stop): "ok"; "refuse", as fw_power.c refuses one not taken from its state; "silent", no REPLY
        self.stop_reply = "ok"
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

    def skip_seqs(self, n: int) -> None:
        """The board's next `n` STATUS seqs never go out: the host sees a seq gap of `n`."""
        self._seq = (self._seq + n) & 0xFFFF

    def send_raw(self, data: bytes) -> bool:
        """Write `data` as it is (a corrupt frame, say): True when all of it was written."""
        return self._write_all(data)

    def hold(self) -> None:
        """The G474 begins a host-silence hold (fw_run.c host_silence): it refuses every TARGET until a MOTION names this hold."""
        self.quiet = (self.quiet[0] + 1, 1, self.quiet[2])

    def handle_msg(self, msg: object) -> None:
        if isinstance(msg, wire.Target) and self.quiet[1]:
            self.held_targets += 1
        elif isinstance(msg, wire.MotionCmd):
            ok = bool(self.quiet[1]) and msg.epoch == self.quiet[0] and not self.refuse_motion
            self.motions.append((msg.epoch, ok))
            if ok:
                self.quiet = (self.quiet[0], 0, self.quiet[2])
                # Its next STATUS comes MOTION_STATUS_GAP_S after the REPLY: the daemon must clear the hold from the REPLY itself, or a
                # start the client sends at once is refused as still held (serial_handshake.rs Reply arm).
                self._status_after = time.monotonic() + MOTION_STATUS_GAP_S
            self.answer(msg.seq, ok, "" if ok else "motion: no matching hold")
        elif isinstance(msg, wire.Target):
            self._tgt = (self._tgt + 1) & 0xFFFF
            self.targets_seen += 1
            if self.state == "on":
                self._q = np.asarray(msg.q, dtype=float)
        elif isinstance(msg, wire.PowerCmd):
            self._power(msg)
        elif isinstance(msg, wire.OriginCmd):
            self.origins.append(tuple(msg.turns))
            self.answer(msg.seq, self.refuse_origin is None, self.refuse_origin or "ok")
        elif isinstance(msg, wire.ConfigCmd):
            self.cfg_crc = wire.config_crc(msg.addr, msg.sign, msg.turns, msg.current)
            self.cfg_q_ref = msg.q_ref
            self.answer(msg.seq, True, "ok")
        elif isinstance(
            msg, wire.MpwrCmd
        ):  # the daemon's connect probe (MPWR_QUERY, #1484): the G474 answers MPWR_STATE with its seq
            self._write_all(wire.encode(wire.MpwrState(on=True, ms=0, dwell_ms=0, seq=msg.seq)), timeout=0.2)

    def _power(self, msg: wire.PowerCmd) -> None:
        """A POWER command: the state it leads to, and its REPLY. A Stop is answered as `stop_reply` says."""
        self.power_actions.append((msg.action, msg.leg))
        if msg.action == "stop":
            self.stops_seen += 1
            if self.stop_reply == "refuse":  # (a refused stop changes nothing)
                self.answer(msg.seq, False, f"stop: not while {self.state}")
                return
        if msg.action == "release" and self.silent_on_release:
            self.stop_health()
        self.state = {"enable": "on", "stop": "stopped", "release": "off", "clear": "off"}.get(msg.action, self.state)
        if msg.action == "stop" and self.stop_reply == "silent":
            return
        self.answer(msg.seq, True, "ok")

    def answer(self, seq: int, ok: bool, text: str) -> None:
        """Acknowledge command `seq` in the next STATUS and send its REPLY: what the G474 does for every command it handles."""
        self._ack = seq
        self._write_all(wire.encode(wire.Reply(seq, ok, text)), timeout=0.2)

    def _emit_status(self, now: float) -> None:
        self._seq = (self._seq + 1) & 0xFFFF
        drives = ("on",) * 6 if self.state in ("on", "stopped") else ("off",) * 6
        st = wire.Status(np.full(6, now, dtype=float), self._q.copy(), self.state, drives, self.fault, False, now, 0.0)
        frame = wire.encode(wire.StatusMsg(self._seq, st, 1, self.cfg_crc, self._tgt, self._ack, wire.QOK_ALL))
        if self._write_all(frame, timeout=0.002):
            self.statuses_sent += 1

    def _run(self) -> None:
        dec = wire.Decoder()
        origin = time.monotonic()
        next_st = next_health = origin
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
                        if not self.muted:
                            self.handle_msg(msg)
                now_mono = time.monotonic()
                if now_mono >= next_st and now_mono >= self._status_after:
                    next_st = now_mono + 0.002
                    if not self.muted:
                        self._emit_status(now_mono - origin)
                if self._health and not self.muted and now_mono >= next_health:
                    next_health = now_mono + HEALTH_S
                    self._write_all(wire.encode(dataclasses.replace(_health_frame(), quiet=self.quiet)), timeout=0.002)
        except BaseException as exc:
            self.error = exc

    def stop_health(self) -> None:
        """The G474 goes silent on its HEALTH (its status goes on): the host's last HEALTH ages past the bound."""
        self._health = False

    def close(self) -> None:
        self._stop_ev.set()
        self._thread.join(timeout=1.0)
        for fd in (self.master_fd, self.slave_fd):
            try:
                os.close(fd)
            except OSError:
                pass


def _telemetry(*head: object) -> bytes:
    """A telemetry payload of `head`, sp2.rt/4's fields (through each leg's relabel count), with sp2.rt/5's link and engine counts and
    sp2.rt/6's re-aimed holds and sp2.rt/7's ticks outside the tube zero (#1325, #1540, #1539): the tests below are about the fields they pack; the layout itself is held by
    tests/test_rtclient_telemetry_golden.py."""
    return struct.pack("<d5BHB18dd3f3QI9dQ6I8Qd6QdQ", *head, *(0,) * 8, 0.0, *(0,) * 6, float("nan"), 0)


def test_protocol_constants_match_rust_layout() -> None:
    assert (
        TELEMETRY_BYTES == 448
    )  # + the board's config CRC, u32 (#1331); + each drive's read time, the board's now and off, the tick's link time (#1327);
    # + the pose filter's spacing violations, u64 (#1495); + each leg's relabel count, 6 u32 (#1507); + the link's counters, 8 u64 and
    # max_gap f64, and the engine's counts, 4 u64 (#1325); + the engine's re-aimed holds, u64 (#1540); + the ticks outside the tube of certified targets, u64 (#1539); + the moving-gyro alarm's residual f64 and state u64 (#1617)
    assert TAPE_SAMPLE_BYTES == 164  # includes each tick's f64 engine setpoint (#1614)
    pkt = pack_fast_target(KIND_BIN_POSE, [0.0, 0.0, 1.0, 0.0, 0.0, 0.0], 0.05)
    assert len(pkt) == 4 + 1 + 56


def test_a_tape_sample_decodes_each_drives_read_time_and_the_ticks_link_time_from_its_tail() -> None:
    """#1327: the tape ends with each drive's read time and the tick's link time (rtcore protocol.rs TapeSample, its test
    a_tape_sample_is_its_size_and_ends_with_each_drives_read_time_and_the_ticks_link_time)."""
    t_read = (1.0, 1.5, 1.25, 1.75, 1.125, 1.875)
    pose = (1.125, 2.25, 3.5, 4.75, 5.0, 6.0)
    row = struct.pack("<d6f6fHBB13d", 9.0, *(0.0,) * 12, 7, 3, 0x3F, *t_read, 2.25, *pose)
    (s,) = decode_tape_batch(row)
    assert (s.t_s, s.status_seq, s.board_state, s.qok, s.t_read, s.link_s) == (9.0, 7, 3, 0x3F, t_read, 2.25)
    assert s.pose == pose


def wait_until(pred, timeout: float = 2.0, step: float = 0.01) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(step)
    return bool(pred())


def test_rtmachine_and_rtrunner_drive_trajectory_and_tape() -> None:
    from host.tapes.runlog import Recorder

    bin_path = sp2_daemon_binary()
    rig = rig_of()
    ik = CrankIK(rig)
    q0 = ik.solve(np.zeros(6))
    board = FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3).open()
        runner = RtRunner(Host(rig, 400.0), machine, machine.clock, rate=400.0)
        tape_rows = SentLog()
        rec = Recorder().attach(runner.host, machine)
        runner.set_recording(tape_rows, rec)
        runner.start()
        try:
            assert wait_until(lambda: machine.qok == wire.QOK_ALL, 3.0), "no valid STATUS before Enable (#1443)"
            with runner.lock:
                machine.power("enable")
            assert wait_until(lambda: machine.status().state == "on", 2.0)
            assert machine.status().drives == ("on",) * 6

            dt = 1.0 / 400.0
            poses = [[0.0, 0.0, 2.0 * 0.5 * (1.0 - np.cos(2.0 * np.pi * k / 39.0)), 0.0, 0.0, 0.0] for k in range(40)]
            q_peak = ik.solve(np.array([0.0, 0.0, 2.0, 0.0, 0.0, 0.0]))
            assert machine.client is not None
            machine.client.load_trajectory(1, dt, poses)
            machine.client.rpc("start_trajectory")
            time.sleep(0.18)

            assert board.error is None and runner.failed is None
            assert board.targets_seen >= 20 and len(tape_rows) >= 20
            min_err = min(float(np.abs(row[1] - q_peak).max()) for row in tape_rows)
            assert min_err < 5e-3, f"tape never reached z=+2 mm peak (min_err={min_err:.5f} rad)"
            assert machine.stats["ticks"] >= 20 and machine.stats["trips"] == 0 and runner.jitter()["n"] >= 20
            runner.set_recording(None, None)
            run = rec.run()
            moving = (run.setpoint[:, 2] > 0.2) & (run.setpoint[:, 2] < 1.8)
            assert moving.sum() >= 5
            assert np.unique(run.setpoint[moving, 2]).size >= 5
            for pose, sent in zip(run.setpoint[moving], run.sent[moving], strict=True):
                expected = np.asarray(ik.solve(pose), dtype=np.float32)
                # The wire sends f32; one ULP permits independent Rust/Python IK rounding.
                assert np.all(np.abs(sent - expected) <= np.abs(np.spacing(expected)))
            machine.power("release")
        finally:
            runner.stop()
            machine.close()
    finally:
        board.close()


def test_recovery_camera_deadline_holds_at_the_fake_boards_measured_pose() -> None:
    """Exercise the Unix-socket protocol and Rust tick with no Python renewals after the first authorization."""
    ik = CrankIK(rig_of())
    q0 = ik.solve(np.zeros(6))
    board = FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    try:
        machine = RtMachine(
            board.slave_path, IDENTITY, named(sp2_daemon_binary()), rate_hz=400.0, link_timeout=0.3
        ).open()
        try:
            assert wait_until(lambda: machine.qok == wire.QOK_ALL, 3.0)
            machine.power("enable")
            assert wait_until(lambda: machine.status().state == "on", 2.0)
            client = machine.client
            assert client is not None
            dt = 1.0 / 400.0
            poses = [[0.0, 0.0, (i * dt) ** 2, 0.0, 0.0, 0.0] for i in range(600)]
            client.load_trajectory(24, dt, poses, recovery=True)
            with pytest.raises(RtRpcRefused):
                client.rpc("start_trajectory")
            client.rpc("start_recovery", {"traj_id": 24, "expires_at": time.monotonic() + 0.16})

            def read_abandon() -> bool:
                if dropped := machine.take_abandon():
                    assert dropped.traj_id == 24 and "camera" in dropped.why
                    return True
                return False

            assert wait_until(read_abandon, 1.0), "the daemon did not end the recovery after the evidence expired"
            assert wait_until(lambda: machine.status().state == "stopped", 1.0), "the board never took the stop"
            assert board.stops_seen == 1
            held = np.asarray(machine.status().q).copy()
            targets = board.targets_seen
            assert np.max(np.abs(held - q0)) > 1.0e-6, "the recovery did not move before its authorization expired"
            with pytest.raises(RtRpcRefused):
                client.rpc("renew_recovery", {"traj_id": 24, "expires_at": time.monotonic() + 0.16})
            time.sleep(0.1)
            np.testing.assert_allclose(machine.status().q, held, atol=1.0e-6)
            assert machine.status().drives == ("on",) * 6  # STOP holds power
            assert board.targets_seen == targets and board.error is None
        finally:
            machine.close()
    finally:
        board.close()


def test_an_enable_re_aims_the_hold_where_the_machine_is_and_the_host_counts_it_as_resynced() -> None:
    """#1540, through the real sp2-daemon: an Enable turns the machine on where it lies, and the engine re-aims its hold there (sp2-core
    tick.rs `follow_truth`, `resynced`); the telemetry carries the count (sp2.rt/6) and RtRunner mirrors it into the host, so the frame's
    `resynced` says it as the Python runner's host does (host/session/host.py `_truth`). Off, nothing was re-aimed."""
    bin_path = sp2_daemon_binary()
    rig = rig_of()
    q0 = CrankIK(rig).solve(np.zeros(6))
    board = FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3).open()
        runner = RtRunner(Host(rig, 400.0), machine, machine.clock, rate=400.0)
        runner.start()
        try:
            assert wait_until(lambda: machine.qok == wire.QOK_ALL, 3.0), "no valid STATUS before Enable (#1443)"
            assert wait_until(lambda: runner.host.t > 0.0, 3.0), "the runner mirrored no telemetry"
            assert runner.host.resynced == 0, runner.host.resynced
            with runner.lock:
                machine.power("enable")
            assert wait_until(lambda: machine.status().state == "on", 2.0)
            assert wait_until(lambda: runner.host.resynced >= 1, 2.0), (
                runner.host.resynced,
                machine.stats.get("resynced"),
            )
            assert runner.failed is None
        finally:
            runner.stop()
            machine.close()
    finally:
        board.close()


def test_a_host_silence_hold_ends_only_by_resume_motion_and_the_old_motion_never_resumes() -> None:
    """SC3 (#1199), through the real sp2-daemon: when the G474 reports a host-silence hold (HEALTH quiet), the trajectory under way is
    abandoned, no TARGET is written while it lasts and no new motion is taken. `resume_motion` sends one MOTION naming the hold; then a new
    trajectory runs. With no hold, `resume_motion` writes nothing."""
    bin_path = sp2_daemon_binary()
    rig = rig_of()
    q0 = CrankIK(rig).solve(np.zeros(6))
    board = FakeG474Pty(
        q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma), health=True
    )
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3).open()
        try:
            assert wait_until(lambda: machine.qok == wire.QOK_ALL, 3.0), "no valid STATUS before Enable (#1443)"
            machine.power("enable")
            assert wait_until(lambda: machine.status().state == "on", 2.0)
            client = machine.client
            assert client is not None
            dt = 1.0 / 400.0
            slow = [[0.0, 0.0, 2.0 * k / 799.0, 0.0, 0.0, 0.0] for k in range(800)]  # 2 s
            client.rpc("resume_motion")  # no hold: answered, nothing written
            client.load_trajectory(1, dt, slow)
            client.rpc("start_trajectory")
            assert wait_until(lambda: board.targets_seen > 20, 1.0)
            assert board.motions == []

            board.hold()
            assert wait_until(lambda: board.held_targets > 0, 1.0)
            time.sleep(0.3)  # the daemon hears the hold in the next HEALTH (10 Hz) and stops writing TARGETs
            held = board.held_targets
            time.sleep(0.2)
            assert board.held_targets == held, (
                f"TARGETs still written while the board holds ({held} -> {board.held_targets})"
            )
            with pytest.raises(RtRpcRefused):  # no new motion is taken while the board holds
                client.load_trajectory(2, dt, slow[:40])
            seen = board.targets_seen
            time.sleep(0.2)
            assert board.targets_seen == seen, "the old trajectory resumed"

            client.rpc("resume_motion")
            assert (
                board.motions == [(3, True)] and board.quiet[1] == 0
            )  # (the frame's two earlier silences, then this one)
            client.load_trajectory(3, dt, slow[:40])
            client.rpc("start_trajectory")
            assert wait_until(lambda: board.targets_seen > seen + 20, 1.0), "the new trajectory did not run"
            client.rpc("resume_motion")  # the hold is over: nothing written
            assert board.motions == [(3, True)] and board.error is None
            machine.power("release")
        finally:
            machine.close()
    finally:
        board.close()


def test_the_watchdog_leaves_a_run_asked_for_during_a_daemon_hold_to_its_motion() -> None:
    """SC3 (#1199), the watchdog (host/served/realhold.py `broken`) on the daemon's RtMachine.motion_hold: a run installed before the hold
    began is abandoned; one installed during it (`since`: the hold RtMachine said was live at the install) is left to its MOTION, unless
    that was refused (the host in Hold); the MOTION ends the hold and nothing is abandoned. tests/test_silence_hold_watchdog.py: the cases."""

    bin_path = sp2_daemon_binary()
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    board = FakeG474Pty(
        q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma), health=True
    )
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3).open()
        s, run = SimpleNamespace(machine=machine), object()
        try:
            assert wait_until(lambda: machine.qok == wire.QOK_ALL, 3.0), "no valid STATUS before Enable (#1443)"
            machine.power("enable")
            assert wait_until(lambda: machine.status().state == "on", 2.0)
            assert machine.motion_hold() is None
            since = machine.motion_hold()  # (a run installed now, before any hold)
            board.hold()
            assert wait_until(lambda: machine.motion_hold() is not None, 1.0), "the daemon never said the board holds"
            held = machine.motion_hold()
            assert broken(s, None, False, by=1, since=since, mode=run) is not None  # the run from before: abandoned
            assert broken(s, None, False, by=1, since=held, mode=run) is None  # asked for during it: left to its MOTION
            assert broken(s, None, False, by=1, since=held, mode=Hold()) is not None  # its MOTION refused: over
            machine.resume_motion()
            assert board.motions and board.motions[-1][1] and board.quiet[1] == 0
            assert wait_until(lambda: machine.motion_hold() is None, 1.0), "the daemon still says the board holds"
            assert broken(s, None, False, by=1, since=held, mode=run) is None
            machine.power("release")
        finally:
            machine.close()
    finally:
        board.close()


@pytest.mark.parametrize("kind", ["stream", "trajectory"])
def test_a_refused_motion_on_the_daemon_runner_abandons_the_run_once(kind: str) -> None:
    """SC3 (#1199), the daemon runner (host/served/rtrun.py): a motion asked for during a hold sends one MOTION. Refused (the board names
    another hold, or none), the motion is abandoned as on the Python runner (rtcore/crates/sp2-daemon/src/rt_loop.rs): the host holds where it stands, its
    label idle, so the watchdog ends the run (realhold.broken), and no second MOTION is sent for it."""
    bin_path = sp2_daemon_binary()
    rig = rig_of()
    q0 = CrankIK(rig).solve(np.zeros(6))
    board = FakeG474Pty(
        q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma), health=True
    )
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3).open()
        log = EventLog(clock=machine.clock)
        runner = RtRunner(Host(rig, 400.0), machine, machine.clock, rate=400.0, log=log)
        runner.start()
        try:
            assert wait_until(lambda: machine.qok == wire.QOK_ALL, 3.0), "no valid STATUS before Enable (#1443)"
            with runner.lock:
                machine.power("enable")
            assert wait_until(lambda: machine.status().state == "on" and runner.host.power == "on", 2.0)
            board.refuse_motion = True
            board.hold()
            assert wait_until(lambda: machine.motion_hold() is not None, 1.0), "the daemon never said the board holds"
            held = machine.motion_hold()  # (the hold live at the install: RealLive.started_hold)
            with runner.lock:
                if kind == "stream":
                    asked: Any = Follow(lambda s: np.zeros(6))
                else:
                    asked = _Traj()
                runner.host.mode = asked
            assert wait_until(lambda: len(board.motions) >= 1, 1.0), "no MOTION for the motion asked"
            assert wait_until(lambda: runner.host.mode is not asked, 1.0), "the refused motion was not abandoned"
            ticks = runner.ticks
            assert wait_until(
                lambda: runner.ticks >= ticks + 40, 2.0
            )  # (40 more ticks: the sync would have asked again by now)
            mode = runner.host.mode
            assert isinstance(mode, Hold) and mode.label == "idle", mode
            assert board.motions == [(board.quiet[0], False)], board.motions  # one MOTION, refused
            assert [e["kind"] for e in log.ring if e["kind"] == "motion_refused"] == ["motion_refused"]
            # the watchdog ends the run for its reason: the MOTION it was left to is refused, the board still holds
            assert broken(SimpleNamespace(machine=machine), None, False, by=1, since=held, mode=mode) is not None
            machine.power("release")
        finally:
            runner.stop()
            machine.close()
    finally:
        board.close()


def test_a_stop_with_the_drives_off_is_answered_and_the_boards_refusal_is_logged() -> None:
    """#1510, the contract: a Stop is never refused for being redundant (CLAUDE.md §5; the G474's own rule, fw_power.c: a Stop it refuses is
    one with nothing to brake: off, stopped, or booting with no drive adopted). Through the real daemon, a Stop with the drives off is
    answered: the daemon writes it, the board refuses it for its state, and that refusal is the log's `stop_refused` row with the board's
    words, not an error to the caller. The drives stay off. (The Python runner raised the refusal: tests/test_real_emu.py, #1303 drop map.)"""
    bin_path = sp2_daemon_binary()
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    board = FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    board.stop_reply = "refuse"  # as fw_power.c answers a Stop with nothing to brake: "stop: not while off"
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3).open()
        try:
            assert wait_until(lambda: machine.qok == wire.QOK_ALL, 3.0), "no valid STATUS before the Stop"
            assert machine.status().state == "off"
            stops = board.stops_seen
            machine.power("stop")  # answered: no ValueError
            assert wait_until(lambda: board.stops_seen > stops, 1.0), "the daemon never wrote the Stop to the board"
            assert wait_until(lambda: bool(machine.log.events("stop_refused")), 1.0), (
                "the board's refusal was not logged"
            )
            assert "stop: not while off" in machine.log.events("stop_refused")[-1]["why"]
            assert machine.status().state == "off" and set(machine.status().drives) == {"off"}
            assert board.error is None
        finally:
            machine.close()
    finally:
        board.close()


class _Traj:
    """A certified motion as RtRunner forwards it: a plan with a length, loaded as a trajectory (rtrun.py _start_traj)."""

    label = "move"
    frame = None

    def __init__(self) -> None:
        self.t0 = 0.0
        self.plan = _Plan()

    def pose(self, t: float, host: object) -> np.ndarray:
        return np.zeros(6)


class _Plan:
    def __init__(self, T: float = 0.5) -> None:
        self.T = T

    def __call__(self, s: float) -> np.ndarray:
        return np.zeros(6)


def test_follow_mode_forwarding_and_lock_held_power() -> None:
    """Verify Follow mode forwarding via PoseFilter and zero deadlock on lock-held RPC."""
    bin_path = sp2_daemon_binary()
    rig = rig_of()
    q0 = CrankIK(rig).solve(np.zeros(6))
    board = FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3).open()
        runner = RtRunner(Host(rig, 400.0), machine, machine.clock, rate=400.0)
        runner.start()
        try:
            assert wait_until(lambda: machine.qok == wire.QOK_ALL, 3.0), "no valid STATUS before Enable (#1443)"
            with runner.lock:
                machine.power("enable")
            end = time.monotonic() + 2.0
            while time.monotonic() < end and machine.status().state != "on":
                time.sleep(0.01)
            with runner.lock:
                runner.host.mode = Follow(
                    lambda el: np.array([0.0, 0.0, min(1.5, 10.0 * el), 0.0, 0.0, 0.0]), duration=0.15
                )
            time.sleep(0.22)
            assert board.error is None and runner.failed is None and machine.stats["trips"] == 0
            machine.power("release")
        finally:
            runner.stop()
            machine.close()
    finally:
        board.close()


def test_abrupt_python_disconnect_triggers_daemon_brake() -> None:
    """Fault injection: if the Python IPC client vanishes abruptly while drives are ON,
    sp2-daemon MUST immediately emit POWER(stop) to the G474 without waiting for Python."""
    bin_path = sp2_daemon_binary()
    rig = rig_of()
    q0 = CrankIK(rig).solve(np.zeros(6))
    board = FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    proc = RtDaemonProcess(
        binary=bin_path,
        serial_device=board.slave_path,
        rig_path=paths.ASSETS / "rig.json",
        config={
            "addr": [1, 2, 3, 4, 5, 6],
            "sign": [1] * 6,
            "turns": [0] * 6,
            "current": list(IDENTITY.current_ma),
            "link_timeout_s": 0.3,
        },
        rate_hz=400.0,
    )
    telem: list[Telemetry] = []
    try:
        client = RtClient(proc.sock_path, on_telemetry=telem.append)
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
        t_drop = time.monotonic()
        client.close()

        deadline = t_drop + 0.5
        while time.monotonic() < deadline and board.stops_seen == 0:
            time.sleep(0.005)
        assert board.error is None
        assert board.stops_seen >= 1, "sp2-daemon did not send POWER(stop) within 0.5 s of IPC EOF"
        assert board.state == "stopped"
    finally:
        proc.close()
        board.close()


def test_120hz_pose_stream_tracks_without_tripping_accel_guard() -> None:
    """Verify PoseFilter smooths 120 Hz Python pose updates into 800 Hz targets with zero trips."""
    bin_path = sp2_daemon_binary()
    rig = rig_of()
    q0 = CrankIK(rig).solve(np.zeros(6))
    board = FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3)
        machine.open()
        try:
            assert wait_until(lambda: machine.qok == wire.QOK_ALL, 3.0), "no valid STATUS before Enable (#1443)"
            machine.power("enable")
            end = time.monotonic() + 2.0
            while time.monotonic() < end and machine.status().state != "on":
                time.sleep(0.01)
            assert machine.client is not None
            # The pose is a function of the clock, not of the loop count (#1453): a sleep that returns late on a loaded node (no real-time
            # class) then sends the pose of that later time on the same 1/120 s grid of deadlines, one the filter tracks, instead of the next
            # sample of a sine that stood still while the sender did (a jump the stream filter and the board's acceleration guard read as a trip).
            period, start = 29.0 / 120.0, time.monotonic()
            for k in range(30):
                if (wait := start + k / 120.0 - time.monotonic()) > 0.0:
                    time.sleep(wait)
                z = 3.0 * float(np.sin(2.0 * np.pi * (time.monotonic() - start) / period))
                machine.client.send_pose_target([0.0, 0.0, z, 0.0, 0.0, 0.0], 0.05)
            time.sleep(0.08)
            assert machine.stats["trips"] == 0
            assert board.targets_seen >= 30
            machine.power("release")
        finally:
            machine.close()
    finally:
        board.close()


def test_decode_telemetry_preserves_dark_boot_back_mask() -> None:
    """Issue #1216: TelemetrySnapshot packs G474 FW_ST_PINGS + back mask in the alignment byte."""

    from host.rtclient import protocol as proto

    def pack_with_back(bb: int) -> Telemetry:
        raw = _telemetry(
            1.0,
            2,
            5,
            0,
            0,
            1,
            0x0555,
            bb,
            *([0.0] * 18),
            0.0,
            0.0,
            0.0,
            0.0,
            1,
            0,
            0,
            0,
            *([math.nan] * 9),
            0,
            *(0,) * 6,
        )
        return proto.decode_telemetry(raw)

    assert pack_with_back(0x00).back is None
    assert pack_with_back(0x80).back == ()
    assert pack_with_back(0x80 | 0b001010).back == (1, 3)


def test_rtmachine_aux_link_supports_realesp_and_esp_lines_age() -> None:
    """Issue #1218: RtMachine.link exposes AUX facade so espaux/TiltWatch/imurec work."""
    from host.clock.latency import LatencyMeter
    from host.clock.registry import Clocks
    from host.machine import espaux

    m = RtMachine("/dev/null", IDENTITY, named(Path("/bin/true")))
    m.hear(LatencyMeter(Clocks(0.01, 1.0)))
    assert espaux.stream_state(m) == espaux.OFF

    m.link.feed(m.clock.now(), 10, "ok imu accel=4 gyro=500 dlpf=3")
    m.link.feed(m.clock.now(), 11, "imu 10 20 16384 0 0 0 2500 0001234")
    assert espaux.stream_state(m) == espaux.FLOWING
    assert espaux.stream_ranges(m) is not None

    rows = m.esp_lines(10)
    assert len(rows) == 2 and all("age" in r and "seq" in r and "text" in r for r in rows)
    assert rows[1]["seq"] == 11 and rows[1]["age"] >= 0.0

    # Missed seq 12 -> aux_lost increments by 1; rate=0 marks stream stopped
    m.link.feed(m.clock.now(), 13, "ok imu rate=0")
    assert m.link.stats_snapshot()["aux_lost"] == 1
    assert espaux.stream_state(m) == espaux.OFF


def test_aux_sensor_timing_does_not_move_command_replies_before_the_send() -> None:
    from host.clock.latency import LatencyMeter
    from host.clock.registry import Clocks
    from host.machine import espaux
    from host.rtclient.protocol import decode_telemetry

    machine = RtMachine("/dev/null", IDENTITY, named(Path("/bin/true")))
    machine.hear(LatencyMeter(Clocks(0.01, 1.0)))
    seen = []
    machine.link.on_aux.tap = lambda received, _line: seen.append(received)
    machine.handle_telemetry(
        decode_telemetry(_telemetry(1.0, *(0,) * 7, *(0.0,) * 22, *(0,) * 4, *(math.nan,) * 8, 1.0, 0, *(0,) * 6))
    )
    received = machine.host_time(0.88)
    sent = machine.clock.now()
    machine.handle_event({"event": "aux_line", "seq": 1, "text": "pong 123", "rx_link_s": 0.88})

    (stamp,) = seen
    assert abs(stamp - received) < 1e-9
    assert sent - stamp >= 0.12
    replies = espaux.listen(machine.link, sent, 0.0)
    assert [row["text"] for row in replies] == ["pong 123"]
    assert machine.esp_lines(1)[0]["age"] < 0.12

    # Earlier daemon builds omit the serial receipt. Their command answers remain readable.
    machine.handle_event({"event": "aux_line", "seq": 2, "text": "pong 456"})
    assert seen[-1] >= sent
    assert machine.link.aux_rx[-1][0] >= sent


def test_live_gyro_input_requires_a_serial_stamp_and_keeps_the_recording_tap() -> None:
    from host.clock.latency import LatencyMeter
    from host.clock.registry import Clocks
    from host.rtclient.protocol import decode_telemetry
    from host.sense.imumount import RANGE

    machine = RtMachine("/dev/null", IDENTITY, named(Path("/bin/true")))
    machine.hear(LatencyMeter(Clocks(0.01, 1.0)))
    machine.handle_telemetry(
        decode_telemetry(_telemetry(1.0, *(0,) * 7, *(0.0,) * 22, *(0,) * 4, *(math.nan,) * 8, 1.0, 0, *(0,) * 6))
    )
    heard = machine.link.on_aux
    gyro, recording = [], []
    heard.gyro_tap = gyro.append
    heard.tap = lambda _t, line: recording.append(line.seq)
    received = 0.85

    def line(seq, text, at=None):
        machine.handle_event({"event": "aux_line", "seq": seq, "text": text, "rx_link_s": at})

    line(1, "ok imu accel=4 gyro=500 dlpf=3", received)
    line(2, "ok imu rate=200", received + 0.001)
    line(3, "imu 10 20 16384 32 0 0 2500 0001234", received + 0.01)
    sample = gyro[-1]
    assert sample.sample == pytest.approx(machine.host_time(received + 0.01))
    assert sample.received == pytest.approx(machine.host_time(received + 0.01))
    np.testing.assert_allclose(sample.rate, [32 * RANGE.rad_per_count, 0.0, 0.0])

    line(4, "imu 10 20 16384 32 0 0 2500 0001734")
    assert gyro[-1] is None  # An answer can remain readable without qualifying as a live timed sample.
    line(6, "imu 10 20 16384 32 0 0 2500 0002234", received + 0.11)
    assert gyro[-1] is None  # The missing AUX sequence ends the previous observation.
    line(7, "boot", received + 0.12)
    line(8, "imu 10 20 16384 32 0 0 2500 0000234", received + 0.13)
    assert gyro[-1] is None  # The restarted IMU must explicitly confirm ranges and rate again.
    line(9, "ok imu accel=4 gyro=500 dlpf=3", received + 0.132)
    line(10, "ok imu rate=200", received + 0.133)
    line(11, "imu 10 20 16384 32767 0 0 2500 0000734", received + 0.14)
    assert gyro[-1] is None
    line(12, "imu 10 20 16384 -32768 0 0 2500 0001234", received + 0.145)
    assert gyro[-1] is None
    assert recording == [1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12]


def test_tape_ticks_before_the_first_link_time_are_counted_not_kept_unseen() -> None:
    """#1327 (rule 13): a tape tick is timed by the link offset its telemetry sets; one that comes before any link time has no host time, so it
    is not kept, and the machine's stats (the frame's host.link) count it. Once a telemetry has carried a link time the same ticks are kept."""
    from host.rtclient.protocol import TapeSample, decode_telemetry
    from host.tapes.runlog import Recorder

    m = RtMachine("/dev/null", IDENTITY, named(Path("/bin/true")))
    runner = RtRunner(Host(rig_of(), 400.0), m, m.clock, rate=400.0)
    rec = Recorder().attach(runner.host, m)
    runner.set_recording(SentLog(), rec)
    batch = [
        TapeSample(1.0 + i * 0.0025, (0.0,) * 6, (0.0,) * 6, i + 1, 2, 0x3F, (1.0,) * 6, 1.0 + i * 0.0025, (0.0,) * 6)
        for i in range(4)
    ]
    runner.on_tape(batch)
    assert rec.ticks() == 0 and m.stats["untimed_ticks"] == 4
    m.handle_telemetry(
        decode_telemetry(_telemetry(1.0, *(0,) * 7, *(0.0,) * 22, *(0,) * 4, *(math.nan,) * 8, 1.0, 0, *(0,) * 6))
    )
    runner.on_tape(batch)
    assert rec.ticks() == 4 and m.stats["untimed_ticks"] == 4


def test_a_tick_with_no_link_time_leaves_no_history_a_stop_would_brake_from() -> None:
    """#1327 (fw-safety R1 B1): while the link time is unknown (NaN link_s) the daemon may still move the setpoint, so the setpoint history
    (host.ticks, timed by link time) must not stand as now: a stop then holds where the setpoint is, never brakes back from the last timed
    ticks."""
    from host.rtclient.protocol import decode_telemetry
    from host.session.brake import Brake, stop_mode

    m = RtMachine("/dev/null", IDENTITY, named(Path("/bin/true")))
    runner = RtRunner(Host(rig_of(), 400.0), m, m.clock, rate=400.0)

    def tick(n: int, roll: float, link_s: float) -> None:
        pose = (0.0, 0.0, 0.0, roll, 0.0, 0.0)
        snap = decode_telemetry(
            _telemetry(
                *(1.0, 5, 3, 0, 0x3F, 1, 0x0555, 0),
                *pose,
                *(0.0,) * 12,
                *(0.0,) * 4,
                *(n, 0, 0, 0),
                *(math.nan,) * 8,
                link_s,
                0,
                *(0,) * 6,
            )
        )
        m.handle_telemetry(snap)
        runner.on_telemetry(snap)
        runner.mirror_host()

    tick(1, 1.0, 1.00)
    tick(2, 2.0, 1.02)  # moving: two timed ticks a stop would brake from
    assert len(runner.host.ticks) == 2
    tick(3, 3.0, math.nan)  # the link time is lost while the setpoint goes on
    runner.host.mode = Follow(
        lambda u: np.array([0.0, 0.0, 0.0, 3.0 + u, 0.0, 0.0])
    )  # (a run under way: what a stop brakes)
    mode = stop_mode(runner.host)
    assert not isinstance(mode, Brake) and np.allclose(mode.target, runner.host.setpoint), (type(mode), mode.target)


def test_rtrunner_polls_sensor_records_tape_and_surfaces_board_fault() -> None:
    """Issues #1219, #1220, #1221: RtRunner polls sensor, feeds Recorder from TapeSample, and RtMachine surfaces board_fault."""
    from host.served.realsensor import poll_sensor
    from host.tapes.runlog import Recorder

    rig = rig_of()
    m = RtMachine("/dev/null", IDENTITY, named(Path("/bin/true")))
    runner = RtRunner(Host(rig, 400.0), m, m.clock, rate=400.0)
    rec = Recorder().attach(runner.host, m)
    sent = SentLog()
    runner.set_recording(sent, rec)

    # #1220: TapeSample batches populate Recorder & SentLog so ServedRecording is writable
    from host.rtclient.protocol import TapeSample, decode_telemetry

    # (a telemetry first: its link time sets the offset the tape's ticks are timed by, #1327; a tick with none is not kept)
    m.handle_telemetry(
        decode_telemetry(_telemetry(1.0, *(0,) * 7, *(0.0,) * 22, *(0,) * 4, *(math.nan,) * 8, 1.0, 0, *(0,) * 6))
    )

    batch = [
        TapeSample(
            1.0 + i * 0.0025,
            (0.0,) * 6,
            (0.0,) * 6,
            i + 1,
            2,
            0x3F,
            (1.0 + i * 0.0025,) * 6,
            1.0 + i * 0.0025,
            (0.0,) * 6,
        )
        for i in range(4)
    ]
    runner.on_tape(batch)
    assert rec.ticks() == 4 and rec.spaced() and len(sent) == 4
    runner.set_recording(None, None)

    # #1219: poll_sensor drains sensor frames into runner.host
    seen: list[object] = []

    class _FakeSensor:
        fault = None

        def poll(self):
            return []

        def look(self, frames, _plate):
            seen.append(frames)

    runner.host.setpoint = np.zeros(6)
    poll_sensor(runner, _FakeSensor())
    assert len(seen) == 1

    # #1221: to_status surfaces G474 board_fault text when link is up
    from host.rtclient import protocol as proto

    snap = proto.decode_telemetry(
        _telemetry(
            1.0,
            2,
            3,
            0,
            0,
            1,
            0x0555,
            0,
            *([0.0] * 18),
            0.0,
            0.0,
            0.0,
            0.0,
            1,
            0,
            0,
            0,
            *([math.nan] * 9),
            0,
            *(0,) * 6,
        )
    )
    assert m.to_status(snap).fault is None
    m.board_fault = "leg 1: stall"
    assert m.to_status(snap).fault == "leg 1: stall"

    # #1222: RtRunner populates host.ticks so Host.belief(t) returns actual pose instead of ZERO
    pose = (1.0, -2.0, 32.5, 1.5, -0.5, 0.0)
    snap2 = proto.decode_telemetry(
        _telemetry(
            2.0,
            5,
            3,
            0,
            0x3F,
            1,
            0x0555,
            0,
            *pose,
            *([0.0] * 12),
            0.0,
            0.0,
            0.0,
            0.0,
            2,
            0,
            0,
            0,
            *([2.0] * 6),
            2.0,
            0.0,
            2.0,
            0,
            *(0,) * 6,
        )
    )
    runner.start()
    try:
        assert m.telemetry_cb is not None
        m.telemetry_cb(snap2)
        assert wait_until(lambda: len(runner.host.ticks) >= 1, 1.0)
        got = runner.host.pose_at(2.5)
        assert np.allclose(got, pose, atol=1e-6)
    finally:
        runner.stop()


def test_a_session_on_the_daemon_logs_that_its_stall_watch_runs() -> None:
    """#1303 condition 7 (log:stall_watch): the link-stall metric counts a session only when its log says a stall watch ran in it
    (host/analysis/linkstall.py); a session with no silence and no such line is NOT MEASURED, never 0. On the daemon the watch is its own
    (link_watch.rs), started before the IPC thread that answers the ping: the open that hears the ping logs the line, once."""
    bin_path = sp2_daemon_binary()
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    cfg_crc = wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma)
    board = FakeG474Pty(q0, cfg_crc)
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3).open()
        try:
            assert [(e["kind"], e.get("who")) for e in machine.log.events("stall_watch")] == [("stall_watch", "rust")]
        finally:
            machine.close()
    finally:
        board.close()


def test_a_frozen_daemon_logs_its_run_gap_as_a_process_stall_and_a_running_one_logs_none() -> None:
    """#1303 condition 7 (log:process_stall): the daemon's own run gap (link_watch.rs RunGap: its watch thread woke RUN_GAP_S, 40 ms, or
    more past its period) reaches the session log as `process_stall`, the Python hub's line the link-stall metric counts. The daemon
    frozen for 0.2 s (SIGSTOP, then SIGCONT) logs one, as long as the freeze; the same span running logs none of the freeze's size. A gap
    under half the freeze is the node's own scheduling (a loaded node deschedules the watch thread for 40 ms and more), not the freeze, so
    neither side counts it."""
    frozen_s = 0.2
    big_ms = frozen_s * 1e3 / 2  # half the freeze: a gap this long is the freeze's size
    bin_path = sp2_daemon_binary()
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    cfg_crc = wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma)
    board = FakeG474Pty(q0, cfg_crc)
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=1.0).open()
        try:
            # the daemon this open started: the one child of this process running its binary (no private reach into RtMachine)
            (pid,) = [c.pid for c in psutil.Process().children(recursive=True) if c.cmdline()[:1] == [str(bin_path)]]
            n0 = len(machine.log.events("process_stall"))
            time.sleep(frozen_s + 0.1)  # (running: the looks are 5 ms apart)
            running = [e["ms"] for e in machine.log.events("process_stall")[n0:]]
            assert not [ms for ms in running if ms >= big_ms], f"a running daemon logged run gaps of {running} ms"
            n1 = len(machine.log.events("process_stall"))
            os.kill(pid, signal.SIGSTOP)
            try:
                time.sleep(frozen_s)
            finally:
                os.kill(pid, signal.SIGCONT)

            def big() -> list[dict[str, Any]]:
                return [e for e in machine.log.events("process_stall")[n1:] if e["ms"] >= big_ms]

            assert wait_until(lambda: len(big()) > 0, 2.0), "no process_stall after the freeze"
            (gap,) = big()
            assert frozen_s * 1e3 - 10.0 <= gap["ms"] <= frozen_s * 1e3 + 100.0, gap
            assert (
                gap["who"] == "rust"
                and isinstance(gap["majflt"], int)
                and isinstance(gap["csw"], int)
                and "thermal" in gap
            )
        finally:
            machine.close()
    finally:
        board.close()


def test_the_g474_health_frames_reach_the_host_through_the_daemon() -> None:
    """A3 (#1346): sp2-daemon decodes the G474's HEALTH frame and forwards it as a `health` event, so the host's health() and host_silence()
    read the board's own counters. Before A3 the frame was never forwarded: both were empty, and the frames read quiet false for nothing."""
    bin_path = sp2_daemon_binary()
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    cfg_crc = wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma)
    board = FakeG474Pty(q0, cfg_crc, health=True)
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3).open()
        try:
            # a current HEALTH: a kept frame may be untimed (before the first telemetry) or stale, and neither gives a silence (#1449)
            assert wait_until(lambda: machine.current_health() is not None, 3.0), (
                "no current HEALTH came through the daemon"
            )
            _, msg = machine.health()[-1]
            assert msg.seq == 7 and msg.up_ms == 500 and msg.reset == 3 and msg.tgt == (4, 0, 1)
            assert msg.fan == FanState(level=500, pm=480, duty=470, kick=False)
            assert msg.mpwr == MpwrState(on=True, ms=1200, dwell_ms=0)
            assert msg.ambiguous[0] is None and msg.ambiguous[1] == pytest.approx(math.radians(1.5))
            assert wait_until(lambda: machine.host_silence() == HostSilence(False, 2, 0.5, None), 3.0), (
                machine.host_silence()
            )
            assert machine.log.events("g474_boot") and machine.log.events("health"), (
                "the link's health lines, as the Python link wrote them"
            )
        finally:
            machine.close()
    finally:
        board.close()


class _Camera:
    """The camera's fresh pose, whatever it is: the IK below answers for it (host/served/realturn.camera_crank)."""

    def fresh(self, _t: float) -> object:
        return object()


class _IK:
    """The host's IK: every leg closes, at the crank angles it is given (the model frame)."""

    def __init__(self, q: np.ndarray) -> None:
        self.q = q

    def reach(self, _pose: object) -> tuple[np.ndarray, np.ndarray]:
        return self.q, np.ones(len(self.q), dtype=bool)


class _Host:
    t = 0.0

    def __init__(self, camera: np.ndarray) -> None:
        self.camera = _Camera()
        self.ik = _IK(camera)


class _Calib:
    zero_error = np.zeros(6)


class _Session:
    """What one look of realturn reads from its session: the machine, the camera through the host's IK, and no keeper (so no last-pose file)."""

    keeper = None

    def __init__(self, machine: RtMachine, camera: np.ndarray) -> None:
        self.machine = machine
        self.clock = machine.clock
        self.turns = realturn.Turns()
        self.host = _Host(camera)
        self.calib = _Calib()


def test_a_named_leg_reaches_the_g474_through_the_daemon_only_while_its_health_is_fresh() -> None:
    """#1346 (review of A3): the ambiguous leg the daemon decodes from the G474's HEALTH is the one realturn relabels: named_legs -> decide -> send,
    and the G474 takes the q_ref the camera gives (its residue, reference + Δ, agrees with the camera). When the HEALTH stops, no leg is named."""
    bin_path = sp2_daemon_binary()
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    cfg_crc = wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma)
    board = FakeG474Pty(q0, cfg_crc, health=True)
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3).open()
        try:
            assert wait_until(lambda: machine.current_health() is not None, 3.0), (
                "no fresh HEALTH came through the daemon"
            )
            delta = realturn.named_legs(machine)
            assert delta == {1: pytest.approx(math.radians(1.5))}
            d1 = delta[1]
            assert d1 is not None  # a fresh HEALTH gives the Δ
            reference = 0.8  # the q_ref the host last sent for leg 1 (turns.applied: the G474 holds it)
            camera = np.zeros(6)
            camera[1] = reference + d1  # the camera agrees with the residue, so the relabel takes the camera's angle
            session = _Session(machine, camera)
            turns = realturn.Turns()
            turns.applied[1] = reference
            picks = realturn.decide(session, turns, delta, [1], now=0.0)
            assert [p.leg for p in picks] == [1] and picks[0].q_ref is not None, [p.why for p in picks]
            assert realturn.send(session, turns, picks, now=0.0) == [1]
            assert wait_until(lambda: board.cfg_q_ref is not None, 3.0), "the G474 took no CONFIG"
            assert board.cfg_q_ref is not None
            assert board.cfg_q_ref[1] == pytest.approx(reference + d1)
            board.stop_health()
            assert wait_until(lambda: machine.current_health() is None, 3.0), "a stale HEALTH still counted as fresh"
            assert realturn.named_legs(machine) == {1: None}, "a stale HEALTH must keep leg 1 named with no Δ (#1434)"
        finally:
            machine.close()
    finally:
        board.close()


def test_a_fresh_health_reads_fresh_on_the_host_when_the_link_clock_is_not_the_wall_clock() -> None:
    """#1435: the daemon stamps a HEALTH's receipt on the wall clock, the clock its telemetry t_s is stamped with, so the host's telemetry offset
    maps it once. With the link clock LAG_S behind the wall clock (a clock file whose plant time lags, as the SIM's does), a fresh HEALTH must
    read fresh: a receipt on the link clock counted that lag twice, so every frame read stale."""
    bin_path = sp2_daemon_binary()
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    cfg_crc = wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma)
    board = FakeG474Pty(q0, cfg_crc, health=True)
    clock_path = shared_clock()
    clk = Clock(path=clock_path)
    try:
        _, link0, wall0, scale = clk.recs.read(0)
        assert clk.recs.write(0, (link0 - LAG_S, wall0, scale)), "the clock file's segment is locked"
        machine = RtMachine(
            board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3, clock=clk
        ).open()
        try:
            assert wait_until(lambda: machine.current_health() is not None, 3.0), (
                "a fresh HEALTH reads stale on the host (#1435)"
            )
            current = machine.current_health()
            assert current is not None and current[0] is not None, (
                "the fresh HEALTH went stale or untimed before it was read (#1435)"
            )
            age = machine.clock.now() - current[0]
            assert 0.0 <= age <= 3 * HEALTH_S, f"the HEALTH's host stamp is {age:.3f} s old (#1435)"
        finally:
            machine.close()
    finally:
        board.close()
        clk.detach()
        os.unlink(clock_path)


class _DaemonRuns:
    """Trajectories loaded into the real daemon by its IPC, each under an id as RtRunner loads a Go's; the runner's answer for a Go
    (traj_id_of) is the id it was loaded under, while it is the last one loaded; the watchdog's reads (daemon_dropped) are kept."""

    def __init__(self, machine: RtMachine, clk: Clock) -> None:
        assert machine.client is not None
        self.machine, self.client, self.clk = machine, machine.client, clk
        self.loaded: dict[int, int] = {}  # id(Go) -> the trajectory id it was loaded under
        self.runner = rt_runner_stub(traj_id_of=lambda mode: self.loaded.get(id(mode)))
        self.whys: list[str] = []

    def run(self, go: realmove.Go, traj_id: int) -> None:
        self.client.load_trajectory(
            traj_id, 1.0 / 400.0, [[0.0, 0.0, 2.0 * k / 799.0, 0.0, 0.0, 0.0] for k in range(800)]
        )  # 2 s
        self.client.rpc("start_trajectory")
        self.loaded = {id(go): traj_id}

    def unreadable_clock(self) -> None:
        """The link clock's segment NaN for about 12 daemon ticks, then restored."""
        seg = self.clk.recs.read(0)[1:]
        assert self.clk.recs.write(0, (math.nan, math.nan, math.nan)), "the clock file's segment is locked"
        time.sleep(0.03)
        assert self.clk.recs.write(0, seg), "the clock file's segment is locked"

    def watch_pass(self, go: realmove.Go) -> bool:
        if (why := daemon_dropped(self.machine, self.runner, go)) is not None:
            self.whys.append(why)
        return bool(self.whys)


def _assert_the_clock_is_named(machine: RtMachine) -> None:
    """#1537: the link-down an unreadable link clock caused, and its stop, name the clock, not the board's STATUS, which was fresh."""
    assert wait_until(lambda: bool(machine.log.events("lost")), 1.0), "the link-down was never logged"
    lost = machine.log.events("lost")[-1]["why"]
    stops = [r["why"] for r in machine.log.events("stop") if r["cause"] == "link_loss"]
    clock = "the link clock could not be read"
    assert lost.startswith(clock) and "STATUS too old" not in lost, lost
    assert stops and clock in stops[-1], stops


def test_a_trajectory_the_daemon_drops_on_an_unreadable_link_clock_ends_the_move_dropped_with_its_reason() -> None:
    """#1525, through the real sp2-daemon: a trajectory is loaded under an id, as RtRunner loads a Go's, then the link clock goes unreadable (its
    segment NaN for a few ticks), so the daemon's engine abandons it (sp2-core `invalidate_motion`). The daemon says so (`motion_abandoned`,
    with that id), the machine logs the Python runner's row for it, and the watchdog's read (realhold.daemon_dropped) ends the Go of that id
    `dropped` with the daemon's reason (realmove.ended), where it ran out its time and read `short`. Read late, after a new trajectory took its
    place, the same abandon ends nothing: its id is not the new Go's. (RtRunner's id for a Go, traj_id_of: tests/test_daemon_dropped.py.)"""
    bin_path = sp2_daemon_binary()
    rig = rig_of()
    q0 = CrankIK(rig).solve(np.zeros(6))
    board = FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    clock_path = shared_clock()
    clk = Clock(path=clock_path)
    try:
        machine = RtMachine(
            board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3, clock=clk
        ).open()
        try:
            assert wait_until(lambda: machine.qok == wire.QOK_ALL, 3.0), "no valid STATUS before Enable (#1443)"
            machine.power("enable")
            assert wait_until(lambda: machine.status().state == "on", 2.0)
            runs = _DaemonRuns(machine, clk)
            first, later = realmove.Go(_Plan(T=2.0)), realmove.Go(_Plan(T=2.0))
            runs.run(first, 1)
            assert machine.take_abandon() is None, "an abandon before the link clock failed"
            runs.unreadable_clock()
            assert wait_until(lambda: bool(machine.log.events("motion_abandoned")), 1.0), (
                "the daemon never said it dropped it"
            )
            row = machine.log.events("motion_abandoned")[-1]
            assert (row["why"], row["mode"], row["traj_id"]) == ("the link clock could not be read", "Trajectory", 1), (
                row
            )

            # the unreadable clock also made every STATUS read stale: the daemon took the link as down
            # and stopped the drives (a link_loss stop), so the next trajectory needs a fresh Enable
            assert wait_until(lambda: machine.status().state == "stopped", 1.0), machine.status().state
            _assert_the_clock_is_named(machine)
            assert wait_until(lambda: machine.qok == wire.QOK_ALL, 3.0), (
                "no valid STATUS again after the clock came back"
            )
            machine.power("enable")
            assert wait_until(lambda: machine.status().state == "on", 2.0)
            runs.run(later, 2)  # read late: a new trajectory took the first's place before the watchdog's pass
            assert daemon_dropped(machine, runs.runner, later) is None and later.dropped is None, (
                "a late abandon ended a later Go"
            )
            runs.unreadable_clock()  # the same failure under the later Go, read in time
            assert wait_until(lambda: runs.watch_pass(later), 1.0), (
                "the daemon's abandon of the Go in hand never ended it"
            )
            assert runs.whys == ["the daemon dropped the motion: the link clock could not be read"], runs.whys
            verdict = realmove.ended(session_stub(runner=runner_stub(clock=clk)), later)
            assert verdict["outcome"] == "dropped" and verdict["why"] == "the link clock could not be read", verdict
            assert daemon_dropped(machine, runs.runner, later) is None, "one abandon was read twice"
            assert board.error is None
            machine.power("release")
        finally:
            machine.close()
    finally:
        board.close()
        clk.detach()
        os.unlink(clock_path)


def _assert_lost_then_its_stop(machine: RtMachine, why: str, was: str) -> None:
    """The loss logged as the Python link logs it (host/rtclient/machine.py, parity log:lost, #1538): one `lost` row, with the reason and
    the state the board last said, then the stop the daemon wrote for it; the down edge has that one row, no `rt_link_state` beside it."""
    assert wait_until(lambda: any(e.get("cause") == "link_loss" for e in machine.log.events("stop")), 3.0), (
        machine.log.events()[-8:]
    )
    rows = [e for e in machine.log.events() if e["kind"] in ("lost", "stop", "stop_failed", "rt_link_state")]
    at = [i for i, e in enumerate(rows) if e["kind"] == "lost"]
    assert len(at) == 1, rows
    lost, after = rows[at[0]], rows[at[0] + 1 :]
    assert lost["why"] == why and lost["was"] == was, lost
    assert after and after[0]["kind"] == "stop" and after[0]["cause"] == "link_loss", rows
    assert not [e for e in rows if e["kind"] == "rt_link_state" and not e.get("up")], rows


def _assert_the_reconnect_fails_on_the_silent_board(machine: RtMachine) -> None:
    """After the loss the daemon's reconnect keeps trying; with the board still silent its handshake finds no STATUS
    (serial_handshake.rs CONNECT_TIMEOUT_S, 3 s), and each such attempt is logged `reconnect_failed`, as the Python link logs it
    (host/rtclient/machine.py, parity log:reconnect_failed, #1544), not `rt_link_state`."""
    assert wait_until(lambda: bool(machine.log.events("reconnect_failed")), 8.0), machine.log.events()[-8:]
    first = machine.log.events("reconnect_failed")[0]
    assert first["why"].startswith("handshake: "), first


def test_a_silent_board_on_the_wall_clock_loses_the_link_once_its_silence_passes_the_budget() -> None:
    """#1531, through the real sp2-daemon on REAL's clock (no clock file: the daemon judges on the wall): a talking board keeps the link
    up, and one that goes silent loses it for its STATUS silence past link_timeout. Judging the silence on link time (the
    emulator's held clock) leaves this path as it was: with no file, link time is the wall (link_clock.rs `status_s`). The loss is
    logged `lost` (why, was), then its stop (#1538)."""
    bin_path = sp2_daemon_binary()
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    board = FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3).open()
        try:
            assert machine.clock.path is None, "not REAL's clock: the daemon was given a clock file"
            assert wait_until(lambda: machine.qok == wire.QOK_ALL and machine.lost is None, 3.0), machine.lost
            time.sleep(1.0)  # a talking board: its STATUS keeps the link up, three budgets and more
            downs = [(e.get("reason"), e["t"]) for e in machine.log.events("rt_link_state") if not e.get("up")]
            downs += [(e.get("why"), e["t"]) for e in machine.log.events("lost")]  # (the down edge is `lost`, #1538)
            assert machine.lost is None and downs == [], f"the link went down with the board talking: {downs}"
            board.muted = True
            # the reason travels in the link_state report, which can land after the telemetry that already says the link is down
            assert wait_until(lambda: bool(machine.log.events("lost")), 3.0), (
                "the daemon's link did not go down with the board silent"
            )
            # the loss is the silence's, past the budget (its timing tick by tick: link_clock.rs
            # `with_no_clock_file_a_silence_is_the_wall_time_since_the_status_as_before`)
            assert machine.lost == "STATUS silence > 300 ms", machine.lost
            _assert_lost_then_its_stop(machine, "STATUS silence > 300 ms", "off")
            _assert_the_reconnect_fails_on_the_silent_board(machine)
        finally:
            machine.close()
    finally:
        board.close()


def test_each_change_of_the_boards_state_is_logged_once_as_the_python_links_state_row() -> None:
    """#1546, through the real sp2-daemon: the G474's STATUS names a new state (off, then on at Enable, stopped at Stop): one `state` row each,
    with the drives and the state before, written as the daemon tells it, not as the 50 Hz telemetry samples it. A
    STATUS that repeats the state writes none: the rows are three in all, over a board that sent several hundred."""
    bin_path = sp2_daemon_binary()
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    board = FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3).open()
        try:
            assert wait_until(lambda: machine.qok == wire.QOK_ALL and machine.lost is None, 3.0), machine.lost
            machine.power("enable")
            assert wait_until(lambda: machine.status().state == "on", 3.0), "the G474 did not enable"
            machine.power("stop")
            assert wait_until(lambda: machine.status().state == "stopped", 3.0), "the G474 did not stop"
            time.sleep(0.3)  # the board keeps sending STATUS in `stopped`: none of those is a change
            rows = [(e["state"], e["was"], tuple(e["drives"]), e["fault"]) for e in machine.log.events("state")]
            assert rows == [
                ("off", None, ("off",) * 6, None),
                ("on", "off", ("on",) * 6, None),
                ("stopped", "on", ("on",) * 6, None),  # the board stops TARGETs and keeps the drives on
            ], rows
        finally:
            machine.close()
    finally:
        board.close()


def test_a_changed_fault_text_under_the_same_state_is_logged_as_a_fault_text_row() -> None:
    """#1303 (log:fault_text), through the real sp2-daemon: the G474 rewrites its fault text while the state stays `fault`. Each new text is one
    `fault_text` row with the state; the text the board repeats is none."""
    bin_path = sp2_daemon_binary()
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    board = FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3).open()
        try:
            assert wait_until(lambda: machine.qok == wire.QOK_ALL and machine.lost is None, 3.0), machine.lost
            board.state, board.fault = "fault", "leg 3: crank error"
            assert wait_until(lambda: machine.status().state == "fault", 3.0), "the G474 did not fault"
            board.fault = "leg 3: crank error; leg 1: 0x39 error"
            assert wait_until(lambda: len(machine.log.events("fault_text")) == 1, 3.0), "no fault_text row"
            time.sleep(0.3)  # the board keeps sending the same text: none of those is a row
            rows = [(e["state"], e["fault"]) for e in machine.log.events("fault_text")]
            assert rows == [("fault", "leg 3: crank error; leg 1: 0x39 error")], rows
        finally:
            machine.close()
    finally:
        board.close()


@pytest.mark.parametrize(
    "health_stops_with_release",
    [True, False],
    ids=["health_stops_with_the_release", "health_stays_fresh"],
)
def test_the_act_time_gate_reads_the_health_the_release_left_and_sends_only_what_it_names(
    health_stops_with_release: bool,
) -> None:
    """#1419 (review of #1346): a leg the HEALTH names before the drives go off is acted on from a read taken after the release. A HEALTH the
    G474 stopped sending with the release names nothing then: no CONFIG and no reboot for that leg, whatever q_ref it had before. A HEALTH
    that stays fresh names it again, and the leg gets the camera's q_ref and its reboot."""
    bin_path = sp2_daemon_binary()
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    cfg_crc = wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma)
    board = FakeG474Pty(q0, cfg_crc, health=True)
    board.silent_on_release = health_stops_with_release
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(bin_path), rate_hz=400.0, link_timeout=0.3).open()
        try:
            assert wait_until(lambda: machine.current_health() is not None, 3.0), (
                "no fresh HEALTH came through the daemon"
            )
            machine.power("enable")
            assert wait_until(lambda: machine.status().state == "on", 3.0), "the G474 did not enable"
            delta = realturn.named_legs(machine)
            assert delta == {1: pytest.approx(math.radians(1.5))}
            d1 = delta[1]
            assert d1 is not None  # a fresh HEALTH gives the Δ
            reference = 0.8  # the q_ref the host last sent for leg 1 (turns.applied: the G474 holds it)
            camera = np.zeros(6)
            camera[1] = reference + d1
            session = _Session(machine, camera)
            session.turns.applied[1] = reference
            rebooted = realreprobe.recover_then_reboot(session, machine.status(), [1], off_wait=2.0)
            if health_stops_with_release:
                assert rebooted == [], "a leg the release left unnamed is not rebooted"
                assert board.cfg_q_ref is None, "a leg the release left unnamed gets no CONFIG"
                assert ("reboot", 1) not in board.power_actions
            else:
                assert rebooted == [1]
                assert wait_until(lambda: board.cfg_q_ref is not None, 3.0), "the G474 took no CONFIG"
                sent = board.cfg_q_ref
                assert sent is not None
                assert sent[1] == pytest.approx(reference + d1)
                assert ("reboot", 1) in board.power_actions
        finally:
            machine.close()
    finally:
        board.close()


def test_a_lost_links_fault_says_link_lost_and_what_the_g474_last_said() -> None:
    """#1532: the daemon's lost link reads as the Python runner's (host/rtclient/machine.py status): `link lost: <why> (the G474 last said
    <state>)`, the daemon's reason and the state of the board's last STATUS while the link was up; before any, the reason alone."""
    from host.rtclient.protocol import decode_telemetry

    m = RtMachine("/dev/null", IDENTITY, named(Path("/bin/true")))

    def snap(board: int, up: bool):
        return decode_telemetry(
            _telemetry(
                1.0,
                5,
                board,
                0,
                0x3F,
                int(up),
                0x0555,
                0,
                *(0.0,) * 22,
                *(1, 0, 0, 0),
                *(math.nan,) * 8,
                1.0,
                0,
                *(0,) * 6,
            )
        )

    m.handle_event({"event": "link_state", "up": False, "reason": ""})
    assert m.to_status(snap(255, False)).fault == "link lost: link down"
    m.handle_telemetry(snap(3, True))  # the board said "on"
    m.handle_event({"event": "link_state", "up": False, "reason": "STATUS silence > 50 ms"})
    down = m.to_status(snap(255, False))
    assert down.fault == "link lost: STATUS silence > 50 ms (the G474 last said on)", down.fault


def test_only_the_report_that_ends_a_connection_is_logged_lost_with_what_the_board_last_said() -> None:
    """#1538 (parity log:lost): the daemon's down report that ends a connection (`lost`, the loss it counts) is the Python link's `lost` row,
    the reason and the state of the board's last STATUS while up (`was`); an up, or an open or a handshake that failed while the link was
    already down, is `rt_link_state`, never a second loss; after a loss and until the link is up, those failures are the reconnect's
    attempts, `reconnect_failed` (#1544, parity log:reconnect_failed)."""
    from host.rtclient.protocol import decode_telemetry

    m = RtMachine("/dev/null", IDENTITY, named(Path("/bin/true")))
    up = decode_telemetry(
        _telemetry(1.0, 5, 3, 0, 0x3F, 1, 0x0555, 0, *(0.0,) * 22, *(1, 0, 0, 0), *(math.nan,) * 8, 1.0, 0, *(0,) * 6)
    )
    m.handle_event({"event": "link_state", "up": False, "reason": "handshake: no STATUS", "lost": False})
    m.handle_event({"event": "link_state", "up": True, "reason": "connected", "lost": False})
    m.handle_telemetry(up)  # the board said "on"
    m.handle_event({"event": "link_state", "up": False, "reason": "STATUS silence > 50 ms", "lost": True})
    m.handle_event({"event": "link_state", "up": False, "reason": "open /dev/x: gone", "lost": False})
    m.handle_event({"event": "link_state", "up": True, "reason": "connected", "lost": False})
    m.handle_event({"event": "link_state", "up": False, "reason": "handshake: no STATUS", "lost": False})
    rows = [
        (e["kind"], e.get("why", e.get("reason")), e.get("was"), e.get("up"))
        for e in m.log.events()
        if "link" in e["kind"] or e["kind"] in ("lost", "reconnect_failed")
    ]
    assert rows == [
        ("rt_link_state", "handshake: no STATUS", None, False),
        ("rt_link_state", "connected", None, True),
        ("lost", "STATUS silence > 50 ms", "on", None),
        ("reconnect_failed", "open /dev/x: gone", None, None),  # (#1544: an attempt of the reconnect after the loss)
        ("rt_link_state", "connected", None, True),
        ("rt_link_state", "handshake: no STATUS", None, False),  # (up again since: no loss to reconnect from)
    ], rows
