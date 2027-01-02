"""The real sp2-daemon, built for the gimbal, on the emulated gimbal (`host/emu` `--machine gimbal`), through the host's client, as the product
drives it: supply on, CONFIG, Enable, streamed targets and uploaded paths. Link time is wall time here. The two-hinge model is
tests/test_emu_gimbal.py's."""

import math
import os
import subprocess
import time
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
import pytest

from core import paths
from host.emu.process import launch

from host.rtclient.machine import _cfg_patch

from hw.servo import load
from hwc.motor.conn import RtClient, RtDaemonProcess, RtRpcRefused
from hwc.motor.protocol import Telemetry
from tests.test_emu_gimbal import GIMBAL, MJCF

pytestmark = pytest.mark.slow  # each case powers a board and turns an axis for seconds, in real time

FLAG_STREAM_EXPIRED = 8
TTL_S = 0.2
FIRST_TARGET_DEG = np.array(
    [0.0084, 0.038]
)  # per axis: what the guard's acceleration allows between the held angle and the first TARGET
DRIVE_DEG_S = 1500.0  # pan's, the slower axis
PAN_RANGE_DEG = (
    511 * 360.0 / 6
)  # the drive's F5 coordinate (FW_F5_TURNS motor turns) at pan's output: where the board folds it


def _standing_deg() -> np.ndarray:
    """How far from its command an output may come to rest, per axis: the emulated drive's loops are proportional, so a torque on the
    axis holds it where theirs no longer beats it, plus one F5 count. The torques: friction, the emulator's estimate (host/emu/gimbal.toml),
    and on tilt the weight of MJCF's tilted body at its worst angle (0.3 kg, its centre of mass 40.2 mm off the axis)."""
    friction = np.array(tomllib.loads((paths.ROOT / "host" / "emu" / "gimbal.toml").read_text())["friction_nm"])
    torque = friction + np.array([0.0, 0.3 * 9.81 * math.hypot(0.004, 0.04)])
    (p, fixed), ratio = load(), np.array([6.0, 4.0])
    return np.degrees(torque / (ratio**2 * fixed["j0"] * p["kv"] * p["kp"])) + 360.0 / 16384 / ratio


ARRIVED_DEG = _standing_deg()
Pose = Callable[[float], np.ndarray]  # the target (deg per axis) at a time into a stream


@pytest.fixture(scope="module")
def binary() -> Path:
    env = {**os.environ, "SP2_BUILD_MACHINE": "gimbal"}
    build = ["sh", str(paths.ROOT / "deploy" / "build-rtcore.sh")]
    subprocess.run(build, cwd=paths.ROOT, env=env, check=True)
    named = subprocess.run([*build, "--bin"], cwd=paths.ROOT, env=env, check=True, capture_output=True, text=True)
    return Path(named.stdout.strip())


class Bench:
    """One emulated gimbal, and the daemon and client on it now."""

    proc: RtDaemonProcess
    client: RtClient
    seen: list[Telemetry]
    holds: list[tuple[int, int]]  # each HEALTH's (host silences begun, quiet now)
    relabels: tuple[int, ...]  # the daemon's counts at the Enable: a board booting unpowered may have counted before it

    def __init__(self, binary: Path, tmp: Path):
        self.binary, self.rig = binary, tmp / "rig.json"
        self.rig.write_text('{"kind":"axes"}')
        mjcf = tmp / "two_hinges.xml"
        mjcf.write_text(MJCF)
        self.emu = launch(machine="gimbal", mjcf=mjcf, seed=3)
        try:
            self.connect()
        except BaseException:
            self.emu.close()
            raise

    def connect(self) -> None:
        clock = self.emu.clock
        assert clock is not None and clock.path is not None
        self.seen, self.holds = [], []
        self.proc = RtDaemonProcess(
            self.binary, self.emu.device, self.rig, _cfg_patch(self.emu.calib), clock_path=Path(clock.path)
        )
        self.client = RtClient(self.proc.sock_path, GIMBAL.n, on_telemetry=self.seen.append, on_event=self.heard)

    def heard(self, event: dict) -> None:
        if event.get("event") == "health" and event.get("quiet"):
            self.holds.append((event["quiet"][0], event["quiet"][1]))

    def close(self) -> None:
        self.client.close()
        self.proc.close()
        self.emu.close()

    def until(self, ok: Callable[[Telemetry], object], timeout_s: float = 10.0) -> Telemetry:
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            tm = self.client.latest_telemetry()
            if tm is not None and ok(tm):
                return tm
            time.sleep(0.01)
        raise AssertionError(f"not reached: {self.client.latest_telemetry()}")

    def latest(self) -> Telemetry:
        return self.until(lambda _: True)

    def q(self) -> np.ndarray:
        return np.degrees(self.latest().q_read)

    def commanded(self) -> np.ndarray:
        """Where the daemon holds the axes (deg, whole turns counted): what an uploaded path must start from."""
        return np.array(self.latest().pose)

    def enable(self) -> np.ndarray:
        """Configured, then on; the angles as read the moment before the Enable."""
        if (
            self.latest().state != "stopped"
        ):  # a board a dead daemon left stopped keeps the CONFIG it has, and takes none
            self.client.rpc("config", {"cfg": _cfg_patch(self.emu.calib)})
        self.until(lambda tm: tm.state in ("off", "stopped"))
        before = self.q()
        self.relabels = self.latest().relabels
        self.seen.clear()  # a board booted dark reports a fault until its CONFIG: what is judged starts here
        self.client.rpc("power", {"action": "enable"}, timeout_s=10.0)
        self.until(lambda tm: tm.state == "on")
        return before

    def power_up(self) -> None:
        time.sleep(3.0)  # the off-dwell of a board just booted (FW_MPWR_DWELL_S)
        self.client.rpc("mpwr", {"level": 1})
        time.sleep(6.0)  # the drives' boot
        self.enable()

    def stream(self, seconds: float, pose: Pose) -> list[tuple[float, np.ndarray, np.ndarray]]:
        """Targets `pose(t)` (deg) at 100 Hz for `seconds`; per step the time, the target and the read."""
        start = time.monotonic()
        log: list[tuple[float, np.ndarray, np.ndarray]] = []
        while (t := time.monotonic() - start) < seconds:
            target = pose(t)
            self.client.send_pose_target(target.tolist(), TTL_S)
            log.append((t, target, self.q()))
            time.sleep(0.01)
        return log

    def faultless(self) -> None:
        bad = [
            (tm.t_s, tm.state, tm.trips, tm.relabels)
            for tm in self.seen
            if tm.state == "fault" or tm.trips or tm.relabels != self.relabels
        ]
        assert not bad, bad[:3]


@pytest.fixture
def bench(binary: Path, tmp_path: Path) -> Iterator[Bench]:
    b = Bench(binary, tmp_path)
    try:
        yield b
    finally:
        b.close()


def raised(start: np.ndarray, travel: np.ndarray, seconds: float) -> Pose:
    """From `start` by `travel` (deg per axis), rest to rest along a cosine, then standing."""
    return lambda t: start + travel * (1 - math.cos(math.pi * min(t / seconds, 1.0))) / 2


def rows(start: np.ndarray, travel: np.ndarray, seconds: float, dt: float = 0.01) -> list[list[float]]:
    """The same ground as an uploaded path, minimum jerk."""
    s = np.linspace(0.0, 1.0, round(seconds / dt) + 1)
    return (start + np.outer(s**3 * (10 - 15 * s + 6 * s**2), travel)).tolist()


def test_the_enable_and_the_first_targets_move_nothing(bench: Bench) -> None:
    bench.power_up()
    held = bench.q()
    time.sleep(1.5)
    moved = max(np.abs(np.degrees(tm.q_read) - held).max() for tm in bench.seen if tm.state == "on")
    assert np.all(np.abs(bench.q() - held) <= FIRST_TARGET_DEG), moved
    bench.faultless()


def test_streamed_three_turns_out_and_back_arrive_whole(bench: Bench) -> None:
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
        assert np.all(np.abs(bench.q() - start) <= ARRIVED_DEG), (bench.q(), start, bench.commanded())
        assert behind < 90.0
    bench.faultless()


def test_an_uploaded_path_of_turns_is_played_and_one_over_speed_refused(bench: Bench) -> None:
    bench.power_up()
    start, travel = bench.commanded(), np.array([900.0, -900.0])
    bench.client.load_trajectory(1, 0.01, rows(start, travel, 4.0))
    bench.client.rpc("start_trajectory", {"traj_id": 1})
    bench.until(lambda tm: np.all(np.abs(np.degrees(tm.q_read) - start - travel) <= ARRIVED_DEG))
    # pan a twentieth over its drive's speed, reached gently enough that no acceleration refuses first
    peak, seconds = 1.05 * DRIVE_DEG_S, 6.0
    t = np.arange(0.0, seconds + 0.005, 0.01)
    pan = peak / 2 * (t - seconds / (2 * math.pi) * np.sin(2 * math.pi * t / seconds))
    here = bench.commanded()
    with pytest.raises(RtRpcRefused, match="more speed"):
        bench.client.load_trajectory(2, 0.01, (here + np.outer(pan, [1.0, 0.0])).tolist())
    bench.faultless()


def test_a_daemon_killed_in_the_third_turn_is_replaced_without_a_jump(bench: Bench) -> None:
    bench.power_up()
    start = bench.q()

    def ramp(t: float) -> np.ndarray:
        return start + np.array([1.0, -1.0]) * 180.0 * (t - 0.5 * (1 - math.exp(-t / 0.5)))

    bench.stream(5.2, ramp)  # some 2.3 turns, still moving
    bench.faultless()
    last = bench.q()  # the client of a dead daemon reads nothing
    bench.proc.proc.kill()
    bench.proc.proc.wait()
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
    assert np.all(np.abs(bench.q() - here - travel) <= ARRIVED_DEG), (bench.q(), here + travel)
    bench.faultless()


def test_a_silent_host_holds_and_a_stop_stops(bench: Bench) -> None:
    bench.power_up()
    start = bench.q()
    bench.stream(1.5, raised(start, np.array([360.0, -360.0]), 3.0))  # left at full stream speed
    bench.until(lambda tm: tm.flags & FLAG_STREAM_EXPIRED)
    time.sleep(1.5)
    held = bench.q()
    time.sleep(1.0)
    assert np.abs(bench.q() - held).max() < 0.05 and bench.latest().state == "on"
    assert np.all(np.abs(held - start) < 360.0), "it went on to a target it was no longer sent"
    bench.client.rpc("stop")
    bench.until(lambda tm: tm.state != "on")
    stopped = bench.q()
    bench.stream(1.0, lambda t: stopped + 20.0)
    assert np.abs(bench.q() - stopped).max() < 0.5
    bench.faultless()


@pytest.mark.xfail(raises=AssertionError, reason="#2222: pan stall-trips soon after the fold", strict=False)
def test_a_stream_past_the_drives_range_is_folded_and_goes_on_by_itself(bench: Bench) -> None:
    bench.power_up()
    start, begun = bench.q(), bench.holds[-1][0]

    # pan one way, well under the drive's 1500 deg/s: nearer to it, one tick two periods late trips the daemon's jump guard
    def ramp(t: float) -> np.ndarray:
        return start + np.array([900.0 * (t - 1.5 * (1 - math.exp(-t / 1.5))), 0.0])

    log = bench.stream(40.0, ramp)
    went = bench.q()[0] - start[0]
    assert went > PAN_RANGE_DEG + 1000.0, (went, bench.holds[-5:])
    assert bench.q()[0] - log[-50][2][0] > 300.0, "the stream did not go on"
    # one hold, the fold's, and it ended: a second would be the host's silence, which nothing ends
    assert bench.holds[-1] == (begun + 1, 0), sorted(set(bench.holds))
    bench.faultless()


@pytest.mark.parametrize("far", [2000.0, 6000.0, 12000.0])
def test_diag_catch_up_with_no_fold(bench: Bench, far: float) -> None:
    """DIAG (not for merge): the daemon's catch-up to a pan target far ahead, nowhere near the drive's range end."""
    bench.power_up()
    start = bench.q()
    log = bench.stream(far / 1000.0 + 5.0, lambda t: start + np.array([far, 0.0]))
    tm = bench.latest()
    peak = max((log[i + 10][2][0] - log[i][2][0]) / (log[i + 10][0] - log[i][0]) for i in range(len(log) - 10))
    print("DIAG far", far, "state", tm.state, "went", bench.q()[0] - start[0], "peak deg/s", peak, "holds", sorted(set(bench.holds)))
    print("DIAG fault", tm.fault if hasattr(tm, "fault") else [e for e in bench.other if "fault" in e[1]][:2])
