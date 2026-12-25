"""G474 boot, Stop, host silence, link loss and reset through sp2-daemon on the emulator PTY."""

from __future__ import annotations

import os
import signal
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pytest

from host.base.eventlog import DOWN, UP, EventLog
from host.emu.process import launch
from host.link import wire
from host.rtclient.machine import RtMachine
from tests.emufix import SCALE, powered
from tests.rawreplay import replay
from tests.rtstub import daemon_binary


TIMEOUT = 0.5


class Rig:
    def __init__(self, log_path: Path):
        binary = daemon_binary()
        self.emu = launch(timescale=SCALE, **powered({"plant": "crude"}))
        assert self.emu.clock is not None
        self.clock = self.emu.clock
        try:
            log = EventLog(log_path, clock=self.clock, raw=True, raw_by_daemon=True)
            assert log.raw_base is not None
            self.raw_base = log.raw_base
            self.m = RtMachine(
                self.emu.device, self.emu.calib, binary, clock=self.clock, log=log, link_timeout=TIMEOUT
            ).open()
        except BaseException:
            self.emu.close()
            raise

    def until(self, pred, link_s: float = 5.0) -> bool:
        """Wait at most link_s of emulator time, with a wall-clock limit if the emulator stops."""
        end, guard = self.clock.now() + link_s, time.monotonic() + 10 * self.clock.wall(link_s) + 30
        while self.clock.now() < end and time.monotonic() < guard:
            if pred():
                return True
            time.sleep(0.005)
        return False

    def state(self, name: str, link_s: float = 5.0) -> bool:
        return self.until(lambda: self.m.status().state == name, link_s)

    @contextmanager
    def silence(self, sig: signal.Signals):
        os.kill(self.emu.proc.pid, sig)
        try:
            yield
        finally:
            os.kill(self.emu.proc.pid, sig)

    def target_where_it_stands(self) -> None:
        client = self.m.client
        assert client is not None
        snap = client.latest_telemetry()
        assert snap is not None
        client.send_pose_target(snap.pose, 0.05)

    def wire_through_now(self) -> list[tuple[float, int, object]]:
        """Seal the daemon's raw log and exclude shutdown traffic from the test's observations."""
        end, held = self.clock.now(), self.clock.held()
        if os.environ.get("PROBE_WAIT") == "1":
            assert self.until(lambda: self.clock.now() > end)
        begin = self.clock.now()
        self.m.close(stop=False)
        rows = list(replay(self.raw_base))
        power = [(m.action, t - end, t - begin) for t, d, m in rows if d == DOWN and isinstance(m, wire.PowerCmd)]
        with open(os.environ["PROBE_OUT"], "a") as f:
            f.write(f"held={held} waited={begin - end!r} power(action, t-end, t-begin)={power!r}\n")
        return [(t, direction, msg) for t, direction, msg in rows if t <= end]

    def close(self) -> None:
        self.m.close()
        self.emu.close()


@pytest.fixture
def rig(tmp_path):
    r = Rig(tmp_path / "link.jsonl")
    try:
        yield r
    finally:
        r.close()


def _power_actions(rows: list[tuple[float, int, object]]) -> list[str]:
    return [msg.action for _, direction, msg in rows if direction == DOWN and isinstance(msg, wire.PowerCmd)]


def _quiet(m: RtMachine) -> tuple[int, int, int] | None:
    health = m.health()
    return health[-1][1].quiet if health else None


def _held_where_it_stood(m: RtMachine, held: np.ndarray) -> None:
    st = m.status()
    assert st.state == "on" and not st.fault and np.abs(st.q - held).max() < 0.05, st


def test_boot_enable_hold_stop_resume_and_a_refusal_over_the_real_link(rig):
    m = rig.m
    assert rig.state("off", 20), m.status()
    st = m.status()
    assert st.fault is None and np.isfinite(st.q).all() and set(st.drives) == {"off"}
    m.power("stop")
    assert rig.until(lambda: bool(m.log.events("stop_refused")), 2.0)
    assert "stop: not while off" in m.log.events("stop_refused")[-1]["why"]
    assert m.status().state == "off" and set(m.status().drives) == {"off"}

    held = st.q.copy()
    m.power("enable")
    assert rig.state("on", 10), m.status()
    rig.clock.sleep(0.5)
    _held_where_it_stood(m, held)
    m.power("stop")
    assert rig.state("stopped", 5)
    m.power("enable")
    assert rig.state("on", 5)
    assert m.stats["bad"] == 0 and m.stats["losses"] == 0
    rows = rig.wire_through_now()
    statuses = [msg for _, direction, msg in rows if direction == UP and isinstance(msg, wire.StatusMsg)]
    assert statuses and {msg.fw for msg in statuses} == {0xC0DE} and statuses[-1].cfg == m.expect
    assert "release" not in _power_actions(rows)


def test_a_stream_back_before_the_g474_reports_its_hold_is_no_deafness(rig):
    """A TARGET before the first quiet HEALTH cannot clear the hold or cause a link loss."""
    m = rig.m
    assert rig.state("off", 20)
    m.power("enable")
    assert rig.state("on", 10)
    assert rig.until(lambda: bool(m.health()), 2.0)
    seen = m.health()[-1][1]
    assert rig.until(lambda: m.health()[-1][1] is not seen, 1.0)
    # Begin silence just after HEALTH so the board can enter its 250 ms hold before the next 100 ms HEALTH boundary.
    silence = rig.clock.now()
    with rig.silence(signal.SIGUSR2):
        rig.clock.sleep(0.27)
        assert m.motion_hold() is None
    resumed = rig.clock.now()
    rig.target_where_it_stands()
    assert rig.until(lambda: m.motion_hold() is not None, 1.0)
    assert m.lost is None and m.stats["losses"] == 0 and not m.log.events("deaf")
    _check_early_target(rig.wire_through_now(), silence, resumed)


def _check_early_target(rows: list[tuple[float, int, object]], silence: float, resumed: float) -> None:
    report = next(
        t for t, _, msg in rows if t > silence and isinstance(msg, wire.HealthMsg) and msg.quiet and msg.quiet[1]
    )
    assert any(resumed <= t < report and isinstance(msg, wire.Target) for t, _, msg in rows)
    accepted = {msg.tgt for t, _, msg in rows if t >= resumed and isinstance(msg, wire.StatusMsg)}
    assert len(accepted) == 1, accepted
    assert not any(isinstance(msg, wire.MotionCmd) for _, _, msg in rows)


def test_a_silent_pc_is_a_hold_however_long_and_never_a_release(rig):
    """The firmware holds during a lost downlink and resumes only after an explicit MOTION."""
    m = rig.m
    assert rig.state("off", 20)
    held = m.status().q.copy()
    m.power("enable")
    assert rig.state("on", 10)
    assert rig.until(lambda: (q := _quiet(m)) is not None and q[1] == 0)
    initial = _quiet(m)
    assert initial is not None and initial[1] == 0
    episodes = initial[0]
    with rig.silence(signal.SIGUSR2):
        rig.clock.sleep(0.6)
        _held_where_it_stood(m, held)
        assert rig.until(lambda: m.motion_hold() == episodes + 1, 1.0), _quiet(m)
    retry = rig.clock.now()
    rig.target_where_it_stands()
    rig.clock.sleep(1.0)
    _held_where_it_stood(m, held)
    quiet = _quiet(m)
    assert quiet is not None and quiet[:2] == (episodes + 1, 1), quiet
    assert m.lost is None and m.stats["losses"] == 0 and not m.log.events("deaf")

    resume = rig.clock.now()
    m.resume_motion()
    assert rig.until(lambda: (q := _quiet(m)) is not None and q[1] == 0, 2.0)
    _held_where_it_stood(m, held)
    quiet = _quiet(m)
    assert quiet is not None and quiet[0] == episodes + 1 and quiet[2] >= 1500, quiet
    with rig.silence(signal.SIGUSR2):
        rig.clock.sleep(9.0)
        _held_where_it_stood(m, held)
        assert rig.until(lambda: m.motion_hold() == episodes + 2, 2.0), _quiet(m)
    _check_explicit_resume(rig.wire_through_now(), retry, resume, episodes)


def _check_explicit_resume(rows: list[tuple[float, int, object]], retry: float, resume: float, episodes: int) -> None:
    assert not any(retry <= t < resume and isinstance(msg, wire.Target) for t, _, msg in rows)
    motions = [msg.epoch for t, _, msg in rows if t >= resume and isinstance(msg, wire.MotionCmd)]
    assert motions == [episodes + 1], motions
    assert _power_actions(rows) == ["enable"]


def test_a_lost_uplink_is_the_hosts_stop_never_a_release_and_it_does_not_enable_again(rig):
    m = rig.m
    assert rig.state("off", 20)
    m.power("enable")
    assert rig.state("on", 10)
    with rig.silence(signal.SIGUSR1):
        assert rig.until(
            lambda: m.stats["losses"] >= 1 and any(e["cause"] == "link_loss" for e in m.log.events("stop")), 3.0
        ), m.log.events()[-6:]
        assert m.log.events("lost")[-1]["why"].startswith(("STATUS silence", "STATUS too old to drive"))
        unmute = rig.clock.now()
    assert rig.until(lambda: m.status().fault is None and m.status().state == "stopped", 10.0), (
        m.status().state,
        dict(m.stats),
    )
    assert m.stats["losses"] == 1
    rows = rig.wire_through_now()
    assert any(t <= unmute and isinstance(msg, wire.PowerCmd) and msg.action == "stop" for t, _, msg in rows)
    actions = _power_actions(rows)
    assert "release" not in actions and actions.count("enable") == 1


def test_a_reset_g474_is_sent_its_config_again_and_comes_up_in_fault_until_released(rig):
    m = rig.m
    assert rig.state("off", 20)
    m.power("enable")
    assert rig.state("on", 10)
    reboot = rig.clock.now()
    rig.emu.command("reboot 3")
    assert rig.until(lambda: m.status().state == "fault" and "enabled at power-up" in (m.status().fault or ""), 20.0), (
        m.status()
    )
    assert m.status().state == "fault" and set(m.status().drives) == {"on"}
    assert m.qok == 0
    assert rig.until(lambda: m.msg is not None and m.msg.cfg == m.expect, 5.0), m.log.events("rt_config_reply")
    release = rig.clock.now()
    m.power("release")
    assert rig.state("off", 10)
    assert rig.until(lambda: set(m.status().drives) == {"off"}, 5.0)
    rows = rig.wire_through_now()
    assert any(reboot <= t < release and isinstance(msg, wire.ConfigCmd) and msg.crc == m.expect for t, _, msg in rows)
