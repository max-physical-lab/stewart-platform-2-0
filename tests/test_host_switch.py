"""host/session/switch.py and host/session/host.py: while the drives are on, the angles the host sends are continuous across its own
source switches (the mode's pose, the cranks held while lost, the reads of a found pose). 2026-12-05 (#384): a found pose whose reads sat
0.0625° under the last command was one tick's step, 40,000 deg/s² on the guard; 2026-12-04 (#361): an Enable with the pose still lost sent
the cranks held before the stop, 4° from where the drives read, and the jump guard stopped the host. A switch that is not a residual (more
than SWITCH_MAX) still reaches the guards."""

from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.base.rate import HOST_HZ
from host.base.linkvocab import Status
from host.rules.level import RAMP_ACC
from host.served.realrun import RealRunner
from host.session.host import Host
from host.session.switch import SWITCH_MAX, SourceSwitch
from host.safety.accel import A_LIM
from tests.manualclock import ManualClock
from tests.machinestub import MachineStub

RESIDUAL = np.radians(0.0625)  # the drives read this far under the command on leg 4 (#384's measured residual)


class Machine(MachineStub):
    """The status the runner reads: the reads (frozen while not on, else the last command's, minus the residual), the drives' state."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[np.ndarray] = []
        self.reads: list[np.ndarray] = []  # the reads each send was made against
        self.states: list[str] = []
        self.t = 0.0
        self.state = "on"
        self.read = np.zeros(6)

    def status(self) -> Status:
        return Status(t=np.full(6, self.t), q=self.read, state=self.state)

    @property
    def msg(self) -> SimpleNamespace:
        return SimpleNamespace(status=self.status())

    def send(self, q, t=None) -> None:
        self.sent.append(np.array(q, float))
        self.reads.append(np.array(self.read, float))
        self.states.append(self.state)

    def power(self, action, leg=None) -> None:
        pass


def _run(host: Host, script, n: int, moved: dict[int, np.ndarray] | None = None):
    """Ticks n times; script(k) -> (drive state, pose lost). `moved[k]`: the drives' reads are moved by that much at tick k (the plate
    moved, not driven). Returns the machine (its sent angles and states); a runner death propagates."""
    m = Machine()
    m.read = host.ik.solve(np.zeros(6), np.zeros(6))  # the drives read pose 0 before the first tick
    r = RealRunner(cast(Any, host), cast(Any, m), cast(Any, ManualClock()))
    orig = host.solve_fk
    pose = np.zeros(6)  # the last pose FK found (Host starts from pose 0): what a lost pose reports

    def solve_fk(q):
        nonlocal pose
        if lost:
            return pose.copy(), "no platform pose (test)"
        pose, why = orig(q)
        return pose.copy(), why

    host.solve_fk = solve_fk
    for k in range(n):
        t = k / HOST_HZ
        m.t = t
        was, m.state, lost = m.state, *script(k)
        if (
            was == "on" and m.state == "on" and m.sent
        ):  # driven: the drives track the command, under it by the residual; otherwise they hold
            m.read = (
                m.sent[-1] - RESIDUAL * np.eye(6)[4]
            )  # (a plate moved while stopped stays in the reads the Enable finds)
        if moved and k in moved:
            m.read = m.read + moved[k]
        r.tick(t)
    return m


def _driven_accel(m: Machine) -> float:
    """Largest |d²q| (deg/s²) of the sent cranks over ticks that were all driven."""
    S = np.array(m.sent)
    on = [s == "on" for s in m.states]
    worst = 0.0
    for k in range(2, len(S)):
        if on[k] and on[k - 1] and on[k - 2]:
            worst = max(worst, float(np.degrees(np.abs(S[k] - 2 * S[k - 1] + S[k - 2]) * HOST_HZ**2).max()))
    return worst


def test_a_found_pose_whose_reads_sit_a_residual_under_the_command_is_no_step(rig_json):
    """#384: stopped and lost, enabled with the pose still lost, then found: the switch to the reads is continuous, under the cap."""
    host = Host(rig_json)
    m = _run(host, lambda k: ("stopped" if 100 <= k < 150 else "on", 100 <= k < 200), 400)
    assert _driven_accel(m) <= A_LIM
    assert host.lost is None


def test_enable_with_the_pose_lost_sends_the_reads_the_drives_are_at(rig_json):
    """#361: stopped and lost, the plate moved 4° on leg 1 meanwhile; Enable with the pose still lost sends the reads (the drives' truth),
    not the cranks held before the stop (the jump guard stopped the host at 4.0°)."""
    host = Host(rig_json)
    moved = {120: np.radians(np.array([0, 4.0, 0, 0, 0, 0]))}
    m = _run(host, lambda k: ("stopped" if 100 <= k < 150 else "on", 100 <= k < 180), 200, moved=moved)
    first_on = m.states.index("on", 101)
    assert np.abs(m.sent[first_on] - m.reads[first_on]).max() < np.radians(
        0.01
    )  # Enable: the cranks are where the drives read
    assert _driven_accel(m) <= A_LIM


def test_a_switch_that_is_not_a_residual_still_reaches_the_guard(rig_json):
    """A found pose 3° off the last command while driven is not a tracking residual: it is passed on, and the jump guard refuses it."""
    host = Host(rig_json)
    moved = {111: np.radians(np.array([0, 0, 0, 3.0, 0, 0]))}
    with pytest.raises(
        RuntimeError, match="jumped .*source: truth"
    ):  # the message names the source the host sent from (#361's evidence)
        _run(host, lambda k: ("stopped" if 100 <= k < 110 else "on", 100 <= k < 111), 130, moved=moved)


def test_the_switch_takes_its_offset_out_at_the_trim_ramp_rate(rig_json):
    """SourceSwitch: a residual switch becomes an offset the ramp takes out at RAMP_ACC, so the sent angles never step more than that."""
    sw = SourceSwitch(HOST_HZ)
    a = np.zeros(6)
    b = np.zeros(6)
    b[4] = RESIDUAL
    sw(a, ("mode", True), True, 0.0)
    out = [sw(b, ("truth", True), True, k / HOST_HZ) for k in range(1, 200)]
    assert np.abs(out[0] - a).max() < np.abs(b - a).max()  # not a step to the reads
    assert np.allclose(out[-1], b)  # and it arrives
    seq = np.vstack([a, *out])
    acc = np.abs(np.diff(seq, n=2, axis=0)) * HOST_HZ**2
    assert np.degrees(acc).max() <= np.degrees(RAMP_ACC) * (1 + 1e-6)
    assert SWITCH_MAX > RESIDUAL


def test_the_switch_takes_out_a_held_residual_passes_a_larger_one_on_and_keeps_each():
    """SourceSwitch alone: a difference within SWITCH_MAX is an offset the ramp takes to 0 (each tick's step under the trim's cap); one
    above it is sent as it is (the guards decide); both are counted and kept (`seen`: the runner's `source_switch` row); power off clears."""
    sw = SourceSwitch(HOST_HZ)
    dt = 1 / HOST_HZ
    q0 = np.zeros(6)
    sw(q0, ("mode", True), True, 0.0)
    small = q0 - 0.9 * SWITCH_MAX
    sent = [sw(small, ("truth", True), True, dt)]
    assert np.allclose(sent[0], q0, atol=1e-5) and sw.switches == 1 and sw.seen is not None and sw.seen["taken"] is True
    for k in range(2, 4000):
        sent.append(sw(small, ("truth", True), True, k * dt))
    assert np.allclose(sent[-1], small, atol=1e-9)  # (taken out)
    acc = np.abs(np.diff(np.asarray(sent), 2, axis=0)).max() / dt**2
    assert acc <= RAMP_ACC * 1.01
    big = small - 2 * SWITCH_MAX
    assert np.allclose(sw(big, ("mode", True), True, 4000 * dt), big)  # (passed on: the guards decide)
    assert sw.switches == 2 and sw.seen["taken"] is False
    sw(small, ("truth", True), False, 4001 * dt)  # (power off: nothing is continued)
    assert sw.off is None and sw.last is None
