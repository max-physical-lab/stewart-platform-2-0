"""One seeded scenario through both SIM stacks, pinning where they must agree.

The offline stack (host/emu/cmachine.py CMachine, plant clock, deterministic) and the served stack
(host/emu/emulator.py behind sp2-daemon, wall/link clock, prod-identical) share the C firmware, the
drives and the plant; they differ in transport and tick ownership. This test drives the same script
through both -- cold boot, CONFIG, Enable, one min-jerk move, hold -- and asserts the final
MachineView (state, drives, fault, qok) is equal and the final pose agrees within TOL_MM/TOL_DEG
(derived below), then the same for a drive trip fault and a one-turn relabel (the Enable gate's
motion-only hold).

Slow: two emulator sessions run wall-paced on top of the plant moves, far above the default tier
(like tests/test_batch_parity.py, the plant-only parity pin this complements across stacks).
"""

import re

import numpy as np
import pytest

from host.served import sessionopen
from core.profile import along
from host.base.machines import const
from host.emu.cmachine import CMachine
from host.link.calmodel import TURN
from host.safety import continuity as cont
from host.safety.lastpose import Keeper
from host.session import machsel
from host.session.host import Host
from hwc.serve.machine.modes import Follow
from host.session.runner import Runner
from tests.calfixtures import verify_zeros
from tests.emufix import SCALE, booted_session, powered
from tests.realws import enable_at_rest

pytestmark = pytest.mark.slow

SEED = 3
LEG = 2
RATE, MOVE_S, HOLD_S = 800, 1.0, 1.5  # s, s: a min-jerk move, then a hold long past settling
TO = np.array([15.0, -10.0, 12.0, 8.0, -5.0, 10.0])  # pose (mm, deg), as in tests/test_cmachine.py
# TOLERANCE (derived, and checked against the measured cross-stack difference the move test
# prints): the stacks share the firmware, drives and plant, so the held pose's droop is common;
# what does not cancel is transport and pose readout -- the served side's TARGETs cross a pty with
# a 0.5 ms one-way stamp (host/emu/emulator.py USB_ONE_WAY), its ticks are wall-paced, and its
# pose is FK from quantized encoder counts (1/1024 crank turn per count, ~0.04 mm at the plate)
# through the host's calibration, where the offline side's pose is the plant's FK. After a 1.5 s
# hold the scheduling part has decayed (the drives hold the setpoint, and a min-jerk arrives with
# zero end velocity, so ms of tick shift is ~0 pose), leaving quantization and the two seeds'
# clock draws (F5 +-50 ppm, drives +-0.5%): a floor of ~0.1 mm. Measured (job 41108): cross-stack
# |diff| <= 0.001 mm / 0.001 deg, each side <= 0.012 mm from TO. The bands are 5x the floor and
# ~500x the measurement, yet 30x below a dropped move (15 mm) and far below a one-turn (22.5 deg
# crank) divergence, so either stack drifting still fails loudly.
TOL_MM, TOL_DEG = 0.5, 0.1


def _view(machine) -> tuple:
    st = machine.status()
    return (st.state, st.drives, st.fault, int(machine.qok))


def _minjerk(host, lock=None):
    """Install the one min-jerk move (from the host's current setpoint to TO) and return its start pose."""
    if lock is None:
        start = host.setpoint.copy()
        host.mode = Follow(lambda t, a=start, b=TO: along(a, b, t / MOVE_S), MOVE_S)
        return start
    with lock:
        start = host.setpoint.copy()
        host.mode = Follow(lambda t, a=start, b=TO: along(a, b, t / MOVE_S), MOVE_S)
        return start


def _cmachine_move(rig) -> tuple[tuple, np.ndarray]:
    """Cold boot -> CONFIG -> Enable -> the move -> hold, on the offline stack; (MachineView, plant pose)."""
    m = CMachine(None, seed=SEED, booted=False)
    m.configure()
    host = Host(rig, RATE)
    m.calibrate_host(host)
    run = Runner(host, m)
    run.advance(m.plant.t + 0.3)
    m.power("enable")
    run.advance(m.plant.t + const("PROVE_T") + 0.5)  # (on after the check stroke of the Enable: #341)
    _minjerk(host)
    run.advance(m.plant.t + MOVE_S + HOLD_S)
    return _view(m), m.plant.pose().copy()


def _emulator_move() -> tuple[tuple, np.ndarray]:
    """The same scenario served: a cold emulator behind the daemon, enabled, moved, held."""
    s = sessionopen.open_session(machsel.parse("emu"), scale=SCALE, prepare=False, emu=powered({"seed": SEED}))
    try:
        assert s.wait("off", 60.0), s.machine.status()
        enable_at_rest(s)
        assert s.wait_driving(), s.machine.status()
        _minjerk(s.host, s.runner.lock)
        s.clock.sleep(MOVE_S + HOLD_S)
        with s.runner.lock:
            pose = s.host.measured().copy()
        return _view(s.machine), pose
    finally:
        s.close()


def test_the_same_cold_boot_move_and_hold_agree_on_both_stacks(rig_json):
    cm_view, cm_pose = _cmachine_move(rig_json)
    emu_view, emu_pose = _emulator_move()
    print(f"\nPARITY move: cmachine {cm_view} pose {cm_pose.round(3)}")
    print(f"PARITY move: emulator {emu_view} pose {emu_pose.round(3)}")
    d = np.abs(cm_pose - emu_pose)
    print(
        f"PARITY move: |diff| mm/deg {d.round(3)}  cm-TO {np.abs(cm_pose - TO).round(3)}  emu-TO {np.abs(emu_pose - TO).round(3)}"
    )
    assert cm_view == emu_view, (cm_view, emu_view)
    assert cm_view[0] == "on" and cm_view[2] is None, cm_view
    assert d[:3].max() <= TOL_MM and d[3:].max() <= TOL_DEG, (cm_pose, emu_pose)
    assert np.abs(cm_pose - TO)[:3].max() <= TOL_MM and np.abs(cm_pose - TO)[3:].max() <= TOL_DEG
    assert np.abs(emu_pose - TO)[:3].max() <= TOL_MM and np.abs(emu_pose - TO)[3:].max() <= TOL_DEG


def test_a_drive_trip_faults_both_stacks_the_same_way():
    m = CMachine(None, seed=SEED)
    for _ in range(2000):  # at rest on the drives, as tests/test_cmachine.py leaves it
        m.step()
    m.world.fault(LEG, "trip")
    for _ in range(1500):
        m.step()
    cm_view = _view(m)

    s = booted_session(scale=SCALE)
    try:
        assert s.wait(("stopped", "off"), 60.0), s.machine.status()
        enable_at_rest(s)
        assert s.wait_driving(), s.machine.status()
        assert s.emulator is not None
        s.emulator.command(f"fault {LEG} trip")
        assert s.wait("fault", 30.0), s.machine.status()
        s.clock.sleep(0.3)
        emu_view = _view(s.machine)
    finally:
        s.close()
    print(f"\nPARITY trip: cmachine {cm_view}")
    print(f"PARITY trip: emulator {emu_view}")
    assert cm_view[0] == emu_view[0] == "fault", (cm_view, emu_view)
    assert cm_view[1] == emu_view[1], (cm_view, emu_view)  # each drive's state
    assert cm_view[3] == emu_view[3], (cm_view, emu_view)  # qok
    assert cm_view[2] is not None and emu_view[2] is not None, (cm_view, emu_view)
    assert cm_view[2] == emu_view[2], (cm_view, emu_view)  # the firmware's fault words, both stacks


def _frame(m: CMachine) -> cont.Frame:
    return {"sign": list(m.calib.sign), "turns": list(m.calib.turns), "cal_rev": m.calib.rev}


def test_a_one_turn_relabel_is_a_motion_only_hold_on_both_stacks(tmp_path, monkeypatch):
    """The relabel reaches each stack by its own road -- a stale last-pose reference offline (the
    reads a whole turn from the reference), a drive count a whole turn off served (fault turn +
    reboot) -- and the outcome is the same on both: Enable succeeds, the whole-turn gate sets the
    motion-only hold naming the leg, and no fault stands."""
    # offline: the reference a whole turn from where the legs read
    m = CMachine(None, seed=SEED, booted=False)
    m.configure()
    path = str(tmp_path / "last_pose.json")
    stale = list(m.status().q)
    stale[LEG] -= TURN
    cont.write_last_pose(path, stale, _frame(m), 1, 0.0)
    keeper = Keeper(m, path)
    m.attach_gate(keeper)
    m.power("enable")  # not refused: a turn doubt holds motion, never Enable (#1559)
    t0 = m.plant.t  # the drives arm over their power-up (seconds of plant time): step until the firmware says on
    while m.plant.t < t0 + 10.0 and m.status().state != "on":
        for _ in range(100):
            m.step()
    cm_view, cm_hold = _view(m), m.hold_enable

    # served: the SIM hub's own Keeper, the relabel on the drive count
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    from host.calrun import rezero
    from host.rules.opening import Opening

    s = sessionopen.opened_session(machsel.parse("emu"), Opening(scale=SCALE, powered=True))
    try:
        s.clock.sleep(5.0)
        assert s.keeper is not None and s.keeper.held is None
        rezero.rezero(s, s.machine.status().q.copy(), range(6))
        verify_zeros(s)
        assert s.emulator is not None
        s.emulator.command(f"fault {LEG} turn -1")
        s.emulator.command("reboot 2")
        assert s.wait("off", 30.0), s.machine.status()
        s.clock.sleep(0.3)
        s.drive_power("enable")
        assert s.wait("on", 30.0), s.machine.status()
        s.clock.sleep(0.3)
        emu_view, emu_hold = _view(s.machine), s.keeper.held
    finally:
        s.close()
    print(f"\nPARITY relabel: cmachine {cm_view} hold={cm_hold!r}")
    print(f"PARITY relabel: emulator {emu_view} hold={emu_hold!r}")
    assert cm_view == emu_view, (cm_view, emu_view)
    assert cm_view[0] == "on" and cm_view[2] is None, cm_view
    pat = rf"continuity leg {LEG} k=[+-]1\b"
    assert cm_hold is not None and re.search(pat, cm_hold), cm_hold
    assert emu_hold is not None and re.search(pat, emu_hold), emu_hold
