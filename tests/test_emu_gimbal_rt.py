"""The real sp2-daemon, built for the gimbal, on the emulated gimbal (`host/emu` `--machine gimbal`), through the host's client, as the product
drives it: supply on, CONFIG, Enable, streamed targets and uploaded paths. Link time is wall time here. The two-hinge model is
tests/test_emu_gimbal.py's."""

import math
import os
import subprocess
import time
from pathlib import Path

import numpy as np
import pytest

from core import paths
from host.emu.process import launch
from host.rtclient.conn import RtClient, RtDaemonProcess, RtRpcRefused
from host.rtclient.machine import _cfg_patch
from tests.test_emu_gimbal import GIMBAL, MJCF

pytestmark = pytest.mark.slow  # each case powers a board and turns an axis for seconds, in real time

FLAG_STREAM_EXPIRED = 8
TTL_S = 0.2
FIRST_TARGET_DEG = np.array(
    [0.0084, 0.038]
)  # per axis: what the guard's acceleration allows between the held angle and the first TARGET
DRIVE_DEG_S = 1500.0  # pan's, the slower axis


@pytest.fixture(scope="module")
def binary():
    env = {**os.environ, "SP2_BUILD_MACHINE": "gimbal"}
    build = ["sh", str(paths.ROOT / "deploy" / "build-rtcore.sh")]
    subprocess.run(build, cwd=paths.ROOT, env=env, check=True)
    named = subprocess.run([*build, "--bin"], cwd=paths.ROOT, env=env, check=True, capture_output=True, text=True)
    return Path(named.stdout.strip())


class Bench:
    """One emulated gimbal, and the daemon and client on it now."""

    def __init__(self, binary, tmp: Path):
        self.binary, self.rig = binary, tmp / "rig.json"
        self.rig.write_text('{"kind":"axes"}')
        mjcf = tmp / "two_hinges.xml"
        mjcf.write_text(MJCF)
        self.emu = launch(machine="gimbal", mjcf=mjcf, seed=3)
        self.seen: list = []
        self.proc = self.client = None

    def connect(self) -> None:
        self.seen = []
        self.proc = RtDaemonProcess(
            self.binary, self.emu.device, self.rig, _cfg_patch(self.emu.calib), clock_path=Path(self.emu.clock.path)
        )
        self.client = RtClient(self.proc.sock_path, on_telemetry=self.seen.append, axes=GIMBAL.n)

    def close(self) -> None:
        if self.client is not None:
            self.client.close()
        if self.proc is not None:
            self.proc.close()
        self.emu.close()

    def until(self, ok, timeout_s: float = 10.0):
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            tm = self.client.latest_telemetry()
            if tm is not None and ok(tm):
                return tm
            time.sleep(0.01)
        raise AssertionError(f"not reached: {self.client.latest_telemetry()}")

    def q(self) -> np.ndarray:
        return np.degrees(self.client.latest_telemetry().q_read)

    def enable(self) -> np.ndarray:
        """Configured, then on; the angles as read the moment before the Enable."""
        self.client.rpc("config", {"cfg": _cfg_patch(self.emu.calib)})
        self.until(lambda tm: tm.state in ("off", "stopped"))
        before = self.q()
        self.client.rpc("power", {"action": "enable"}, timeout_s=10.0)
        self.until(lambda tm: tm.state == "on")
        return before

    def power_up(self) -> None:
        self.connect()
        time.sleep(3.0)  # the off-dwell of a board just booted (FW_MPWR_DWELL_S)
        self.client.rpc("mpwr", {"level": 1})
        time.sleep(6.0)  # the drives' boot
        self.enable()

    def stream(self, seconds: float, pose) -> list[tuple[float, np.ndarray, np.ndarray]]:
        """Targets `pose(t)` (deg) at 100 Hz for `seconds`; per step the time, the target and the read."""
        start, log = time.monotonic(), []
        while (t := time.monotonic() - start) < seconds:
            target = pose(t)
            self.client.send_pose_target(target, TTL_S)
            log.append((t, target, self.q()))
            time.sleep(0.01)
        return log

    def faultless(self) -> None:
        bad = [tm for tm in self.seen if tm.state == "fault" or tm.trips or any(tm.relabels)]
        assert not bad, bad[0]


@pytest.fixture
def bench(binary, tmp_path):
    b = Bench(binary, tmp_path)
    try:
        yield b
    finally:
        b.close()


def raised(start, travel, seconds):
    """From `start` by `travel` (deg per axis), rest to rest along a cosine, then standing."""
    return lambda t: start + travel * (1 - math.cos(math.pi * min(t / seconds, 1.0))) / 2


def rows(start, travel, seconds, dt=0.01):
    """The same ground as an uploaded path, minimum jerk."""
    s = np.linspace(0.0, 1.0, round(seconds / dt) + 1)
    return (start + np.outer(s**3 * (10 - 15 * s + 6 * s**2), travel)).tolist()


def test_the_enable_and_the_first_targets_move_nothing(bench):
    bench.power_up()
    held = bench.q()
    time.sleep(1.5)
    moved = max(np.abs(np.degrees(tm.q_read) - held).max() for tm in bench.seen if tm.state == "on")
    assert np.all(np.abs(bench.q() - held) <= FIRST_TARGET_DEG), moved
    bench.faultless()


def test_streamed_three_turns_out_and_back_arrive_whole(bench):
    bench.power_up()
    start = bench.q()
    for travel in (np.array([1080.0, -1080.0]), np.array([-1080.0, 1080.0])):
        move = raised(start, travel, 4.7)  # peak 360 deg/s
        log = bench.stream(5.7, move)
        lags = np.arange(0.0, 0.4, 0.005)
        lag = min(lags, key=lambda d: sum(float(np.sum((q - move(max(t - d, 0.0))) ** 2)) for t, _, q in log))
        behind = max(float(np.abs(q - target).max()) for _, target, q in log)
        print(f"measured lag {lag * 1000:.0f} ms, at most {behind:.1f} deg behind the target")
        start = start + travel
        assert np.abs(bench.q() - start).max() < 0.1, (bench.q(), start)
        assert behind < 90.0
    bench.faultless()


def test_an_uploaded_path_of_turns_is_played_and_one_over_speed_refused(bench):
    bench.power_up()
    start, travel = bench.q(), np.array([900.0, -900.0])
    bench.client.load_trajectory(1, 0.01, rows(start, travel, 4.0))
    bench.client.rpc("start_trajectory", {"traj_id": 1})
    bench.until(lambda tm: np.abs(np.degrees(tm.q_read) - start - travel).max() < 0.1)
    # pan a twentieth over its drive's speed, reached gently enough that no acceleration refuses first
    peak, seconds = 1.05 * DRIVE_DEG_S, 6.0
    t = np.arange(0.0, seconds + 0.005, 0.01)
    pan = peak / 2 * (t - seconds / (2 * math.pi) * np.sin(2 * math.pi * t / seconds))
    here = bench.q()
    with pytest.raises(RtRpcRefused, match="more speed"):
        bench.client.load_trajectory(2, 0.01, (here + np.outer(pan, [1.0, 0.0])).tolist())
    bench.faultless()


def test_a_daemon_killed_in_the_third_turn_is_replaced_without_a_jump(bench):
    bench.power_up()
    start = bench.q()

    def ramp(t):
        return start + np.array([1.0, -1.0]) * 180.0 * (t - 0.5 * (1 - math.exp(-t / 0.5)))

    bench.stream(5.2, ramp)  # some 2.3 turns, still moving
    bench.faultless()
    bench.proc.proc.kill()
    bench.proc.proc.wait()
    last = bench.q()
    bench.client.close()
    bench.proc.close()
    time.sleep(1.0)
    bench.connect()
    stood = bench.until(lambda tm: tm.state != "on")
    # the count of whole turns is the dead daemon's: the new one starts within half a turn, and the angle agrees up to whole turns
    wrapped = (np.degrees(stood.q_read) - last + 180.0) % 360.0 - 180.0
    assert np.abs(wrapped).max() < 30.0, (stood.q_read, last)
    before = bench.enable()
    time.sleep(0.5)
    assert np.abs(bench.q() - before).max() < 1.0, (bench.q(), before)
    here, travel = bench.q(), np.array([90.0, -90.0])
    bench.stream(3.0, raised(here, travel, 2.0))
    assert np.abs(bench.q() - here - travel).max() < 0.1
    bench.faultless()


def test_a_silent_host_holds_and_a_stop_stops(bench):
    bench.power_up()
    start = bench.q()
    bench.stream(1.5, raised(start, np.array([360.0, -360.0]), 3.0))  # left at full stream speed
    bench.until(lambda tm: tm.flags & FLAG_STREAM_EXPIRED)
    time.sleep(1.5)
    held = bench.q()
    time.sleep(1.0)
    assert np.abs(bench.q() - held).max() < 0.05 and bench.client.latest_telemetry().state == "on"
    assert np.all(np.abs(held - start) < 360.0), "it went on to a target it was no longer sent"
    bench.client.rpc("stop")
    bench.until(lambda tm: tm.state != "on")
    stopped = bench.q()
    bench.stream(1.0, lambda t: stopped + 20.0)
    assert np.abs(bench.q() - stopped).max() < 0.5
    bench.faultless()
