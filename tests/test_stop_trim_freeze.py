"""A Stop holds everything, the trim ramp and Vision Follow included (round 5). Pinned here: a frozen trim does not move a held
machine, a trim increment a Stop voided is refused before the zero changes, and Follow's estimate is dropped once Follow is off."""

import json
import pytest
import threading
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.served.stopadmission import TrimFreeze
from tests.livestub import session_stub, stops_for

from core import paths
from host.camera import visiontrim
from host.calrun import caltrim
from host.link.wiremsg import Status
from host.session.host import Hold, Host
from kin.crank import ZERO

RIG = json.loads(paths.rig_json().read_text())


def _status(t: float, q: np.ndarray) -> Status:
    return Status(t=np.full(6, t), q=q, state="on", drives=("on",) * 6, fault=None, now=t)


def test_a_frozen_trim_does_not_move_a_held_machine_while_its_zero_is_off():
    host = Host(RIG, 800)
    q_hold = host.ik.solve(ZERO, np.zeros(host.ik.n))
    host.cal = np.array([0.05, 0, 0, 0, 0, 0], float)  # a zero error the trim ramps toward (not yet taken)
    host.trim = np.zeros(6)
    host.trim_frozen = True
    t = 0.0
    for _ in range(200):  # on and held (Hold): the ramp would move the trim toward the zero, frozen it does not
        t += 1 / 800
        host.tick(t, _status(t, q_hold))
    assert np.array_equal(host.trim, np.zeros(6)), "a frozen trim moved a held machine"
    host.trim_frozen = False  # the control: thawed, the same ramp moves
    for _ in range(200):
        t += 1 / 800
        host.tick(t, _status(t, q_hold))
    assert np.abs(host.trim).max() > 0, "the control did not move: the test proves nothing"


class _Live:
    def __init__(self, epoch: int = 0):
        self.epoch = epoch
        self.session = SimpleNamespace(runner=SimpleNamespace(lock=threading.Lock()), host=SimpleNamespace(cal=None), calib=SimpleNamespace(rev=None))

    def admitted_epoch(self) -> int:
        return self.epoch

    def check_stop(self, epoch) -> None:
        if epoch is not None and epoch != self.epoch:
            raise ValueError("not run: a Stop came since")


def test_a_trim_whose_stop_came_after_its_admission_changes_no_zero():
    live = SimpleNamespace(session=session_stub(host=SimpleNamespace(cal=None, trim_frozen=False), calib=SimpleNamespace(rev=None)), vision=None)
    live.stops = stops_for(live)
    epoch = live.stops.admitted_epoch(None)  # the command's admission
    live.stops.admit("stop", "stop", True, {"type": "power", "action": "stop"}, frozenset())  # a Stop lands after it
    live.stops.give_token()
    with pytest.raises(ValueError, match="Stop came"):
        caltrim.trim(live, 0, 2.0, epoch=epoch)
    assert live.session.host.cal is None, "the zero moved after a Stop"


def test_a_follow_estimate_is_dropped_once_follow_is_off(monkeypatch):
    calls = []
    monkeypatch.setattr(visiontrim.caltrim, "trim", lambda *a, **k: calls.append(a))
    vt = visiontrim.VisionTrim(_Live(), clock=lambda: 0.0)
    vt.set_on(True)
    row = {"t_exp": 1e9, "ok": True, "trusted": True, "e_deg": [3.0, 0, 0, 0, 0, 0]}
    for _ in range(visiontrim.N - 1):
        vt.consume(row)
    vt.set_on(False)  # Stop closed Follow before the batch's last row: no estimate runs
    vt.consume(row)
    assert calls == [], "an estimate ran with Follow off"


def test_a_platform_trim_after_a_stop_hold_does_not_move_the_sent_angles(rig_json, tmp_path, monkeypatch):
    """The probe (scratchpad probe_after_stop_test): a settled Hold, a Stop admitted (the real admission hook), then a trim increment
    taken without a check (a Follow increment that got past the epoch). The held machine's sent angles stay put for 800 ticks."""
    from host.cal import calib
    from tests.calfixtures import write_cal_file
    from tests.test_host_trim import run

    cal_path = write_cal_file(
        tmp_path, monkeypatch, {"version": 1, "legmap": [1, 2, 3, 4, 5, 6], "sign": [1, -1, 1, -1, 1, -1], "turns": [0] * 6, "zero": [0.0] * 6, "current_ma": [1000] * 6, "meta": {"by": "test"}}
    )
    h = Host(rig_json)
    s = SimpleNamespace(host=h, runner=SimpleNamespace(lock=threading.Lock()), calib=calib.load(cal_path), machine=None, log=None)
    live = SimpleNamespace(session=s, vision=None)
    live.stops = stops_for(live)
    hold = Hold(h.setpoint.copy())
    run(h, 50, hold)  # settled in Hold (what a Stop leaves)
    TrimFreeze(live).close_and_freeze()  # the Stop's admission hook: Follow closed, the trim frozen
    assert h.trim_frozen is True
    with pytest.raises(ValueError, match="froze the trim"):
        caltrim.trim(live, 2, 0.5)  # refused while frozen, with or without an epoch (round 9 decision 4: the freeze is checked on every trim)
    caltrim.flush()
    sent = run(h, 800, hold)
    moved = np.degrees(np.abs(sent[-1] - sent[0]).max())
    assert moved < 1e-6, f"a held machine moved {moved:.3f} deg after a Stop"


def run(host, n, mode) -> list:
    """Ticks `host` in `mode` for n ticks, returning the sent angles (the same helper as test_host_trim, local so this file stands alone)."""
    from tests.test_host_trim import run as _run

    return _run(host, n, mode)


def _drive_host(rig_json, cal0: float):
    """A host with a calibrated zero error to ramp toward, and its trim at zero (taken, not yet moved)."""
    from host.session.host import Follow

    h = Host(rig_json)
    h.cal = np.array([cal0, 0, 0, 0, 0, 0], float)
    h.trim = np.zeros(6)
    return h, Follow(lambda t: np.zeros(6))


def test_a_stop_during_a_drive_holds_the_trim_through_the_drive_window_and_the_hold_after_it(rig_json):
    """Round 6 block 1: the Stop's freeze is set at admission, before the G474 reply; the drive still ticks until Hold, and the trim must
    not move during those ticks (the old release on the first non-Hold tick moved it 2.79 deg). Then Hold for 800 ticks: no motion."""
    from host.session.host import Hold

    h, drive = _drive_host(rig_json, 0.05)
    h.trim_frozen = True  # the Stop's admission (TrimFreeze.close_and_freeze)
    sent = run(h, 20, drive)  # still driving until the reply
    assert h.trim is not None and np.array_equal(h.trim, np.zeros(6)), "the trim moved in the drive window after a Stop"
    sent += run(h, 800, Hold(h.setpoint.copy()))
    assert np.abs(sent[-1] - sent[0]).max() < 1e-9, "the held machine moved after a Stop"


def test_a_new_drive_installed_after_a_stop_moves_the_trim_again(rig_json):
    """The freeze is cleared by the install of a new drive (reallive.drive, under the runner's lock), not by the mode alone."""
    from types import SimpleNamespace
    import threading

    from host.served import reallive

    h, drive = _drive_host(rig_json, 0.05)
    h.trim_frozen = True
    run(h, 20, drive)
    assert h.trim is not None and np.array_equal(h.trim, np.zeros(6))
    stub = SimpleNamespace(session=SimpleNamespace(runner=SimpleNamespace(lock=threading.Lock()), host=h), check_stop=lambda e: None, started_by=None, recording=None)
    stub.stops = stops_for(stub)
    reallive.RealLive.drive(cast(Any, stub), "page", drive, None)  # the install: the freeze is released under the lock
    run(h, 200, drive)
    assert h.trim is not None and np.abs(h.trim).max() > 0, "a new drive did not move the trim: the freeze outlived its Stop"


def test_rezero_settle_brakes_an_on_machine_and_refuses_one_that_stays_on():
    """Round 6: rezero's settle_for_zero is a power action (the brake a Stop also sends), not a drive. It runs before a zero is taken and
    only leaves the machine off or stopped; a machine that stays on is refused before any zero is written. Its Stop-side effects (Follow
    closed, trim frozen) are the Stop admission's, which a zero taken on an off or stopped machine does not need: documented, pinned here."""
    from types import SimpleNamespace

    from host.calrun import rezero

    states = ["on", "stopped"]
    calls: list = []

    def status():
        return SimpleNamespace(state=states[0])

    def power(a):
        calls.append(a)
        states.pop(0)

    m = SimpleNamespace(status=status, power=power)
    session = SimpleNamespace(machine=m, clock=SimpleNamespace(sleep=lambda s: None))
    rezero.settle_for_zero(session)
    assert calls == ["stop"]

    stuck = SimpleNamespace(status=lambda: SimpleNamespace(state="on"), power=lambda a: None)
    with pytest.raises(ValueError, match="not while on"):
        rezero.settle_for_zero(SimpleNamespace(machine=stuck, clock=SimpleNamespace(sleep=lambda s: None)))


def make_live(h, *, ready=None, epoch: int = 0):
    """A RealLive's methods bound to a stub session: the drive, the start and the hold read only these (round 7 P1, P2)."""
    from host.served import reallive

    def unready():
        raise RuntimeError("probe: not ready")

    s = session_stub(host=h, mode="idle", require_on=lambda: None, ready=ready or unready)
    live = SimpleNamespace(
        session=s,
        vision=None,
        started_by=None,
        recording=None,
        trial=None,
        meter=None,
        trial_mark=None,
        hold_tap=None,
        session_rec=None,
        completed=0.0,
        _out=lambda m: None,
        check_stop=lambda e: None,
        admitted_epoch=lambda: epoch,
        lease=SimpleNamespace(holder=None),
        spec=SimpleNamespace(kind="emu"),
        trial_sig="none",
    )
    live.stops = stops_for(live)
    live.stops.epoch = epoch
    for name in ("drive", "start_trial", "hold", "hold_locked", "hold_after"):
        setattr(live, name, (lambda n: lambda *a, **k: getattr(reallive.RealLive, n)(live, *a, **k))(name))
    return live


def test_a_new_drive_after_a_stop_then_the_stops_trailing_hold_leaves_the_trim_frozen(rig_json):
    """Round 7 P1 (the review's probe): a Stop freezes the trim; a new drive is installed after it (a thaw); the Stop's trailing hold lands
    after that drive. The hold owns the freeze: the held machine does not move for 800 ticks."""
    from host.served import reallive

    h, drive = _drive_host(rig_json, 0.05)
    h.trim_frozen = True  # the Stop's admission
    live = make_live(h)
    run(h, 5, drive)
    live.drive("page", drive, None)  # a new drive admitted after the Stop: its install thaws the trim
    run(h, 5, drive)
    reallive.RealLive.hold(cast(Any, live), stopped=True)  # the Stop's trailing hold (round 9 decision 4: the flag is what freezes)
    assert h.trim_frozen is True, "the Stop's trailing hold did not re-assert the freeze"
    sent = run(h, 800, Hold(h.setpoint.copy()))
    assert np.abs(sent[-1] - sent[0]).max() < 1e-9, "the held machine moved after a Stop's hold"


def test_a_start_trial_that_fails_before_its_install_leaves_the_trim_frozen(rig_json):
    """Round 7 P2 (the review's probe): start_trial thawed the trim before its fallible steps (the ready gate); a raise after the thaw
    left the machine held with the trim free (2.79 deg in 800 Held ticks). The thaw is the last step, and a failure re-freezes."""
    from host.served import reallive

    h, _ = _drive_host(rig_json, 0.05)
    h.trim_frozen = True
    live = make_live(h)
    p = SimpleNamespace(request=SimpleNamespace(mode="balance", secs=1.0, record=None), stage="S1", tier="t", scale=1.0)
    with pytest.raises(RuntimeError):
        reallive.RealLive.start_trial(cast(Any, live), "page", p, None, "sig", None)
    assert h.trim_frozen is True, "a start that failed before its install thawed the trim"
    reallive.RealLive.hold(cast(Any, live))
    sent = run(h, 800, Hold(h.setpoint.copy()))
    assert np.abs(sent[-1] - sent[0]).max() < 1e-9, "the held machine moved after a failed start"


def test_a_trial_that_starts_thaws_the_trim_as_its_last_step(rig_json):
    """Round 7 P2, the success path: the trial's Balance is installed, the trim follows it again (the last step of start_trial)."""
    from host.served import reallive

    h, _ = _drive_host(rig_json, 0.05)
    h.trim_frozen = True
    plant = SimpleNamespace(home=np.zeros(6), m=SimpleNamespace(geom=lambda name: SimpleNamespace(size=[0.1, 0.1, 0.01])))
    live = make_live(h, ready=lambda: (plant,))
    p = SimpleNamespace(request=SimpleNamespace(mode="balance", secs=1.0, record=None), stage="S1", tier="t", scale=1.0)
    reallive.RealLive.start_trial(cast(Any, live), "page", p, None, "sig", None)
    assert live.trial is not None, "the trial did not start"
    assert h.trim_frozen is False, "a started trial did not thaw the trim"


def test_a_stop_admitted_during_an_increments_write_is_admitted_at_once_and_rolls_the_write_back():
    """Round 7 P3, round 17 #203: the increment's check passed, a Stop is admitted while the zero is written. The Stop is admitted at once (the
    admission lock is never held over the write), and StopAdmission.commit's second check sees it: the increment is rolled back and refused."""
    seen: dict = {}
    done = threading.Event()

    class Host:
        trim_frozen = False

        def __init__(self):
            self._cal = None

        @property
        def cal(self):
            return self._cal

        @cal.setter
        def cal(self, value):
            """The zero's write: a Stop tries its admission now; it is not held by the write."""

            if self.__dict__.get("armed") is None and value is not None:  # (the write's own set, once; the rollback's set is not a write)
                self.armed = True

                def stop_admission():
                    live.stops.admit("stop", "stop", True, {"type": "power", "action": "stop"}, frozenset())
                    done.set()

                threading.Thread(target=stop_admission, daemon=True).start()
                done.wait(0.3)
                seen["admitted_during_write"] = done.is_set()
            self._cal = value

    host = Host()
    live = SimpleNamespace(session=session_stub(host=host, calib=SimpleNamespace(rev=None)), vision=None)
    live.stops = stops_for(live)
    with pytest.raises(ValueError, match="Stop came"):
        caltrim.trim(live, 0, 2.0, epoch=live.stops.epoch)
    assert seen["admitted_during_write"] is True, "a Stop waited for the increment's write: the admission lock was held over the write"
    assert host.cal is None, "the increment a Stop came during was not rolled back"
    assert done.wait(5), "the Stop was never admitted"


def test_a_stop_is_admitted_under_the_admission_lock_alone_while_the_runners_lock_is_held(monkeypatch):
    """Round 10 BLOCK (rewrite of round 9 nit 5, which took the runner's lock in admit): a Stop's freeze, epoch bump and token are written under
    the admission lock (`_stops`) alone, so a Stop is admitted at once while an install or a zero holds the runner's lock. The drive's thaw is
    ordered by the same admission lock (thaw_if_no_stop), not by the runner's lock."""

    from host.served import reallive
    from host.served.realstops import StopQueue
    from host.contract import verbs
    from tests.livestub import real_live

    runner_lock = threading.Lock()
    host = SimpleNamespace(trim_frozen=False)
    session = SimpleNamespace(runner=SimpleNamespace(lock=runner_lock), host=host, log=SimpleNamespace(add=lambda *a, **k: None))
    live = real_live(session, lambda msg: None)
    live.policy = verbs.policy_for("real")
    live.vision = None
    live.stops.queue = StopQueue(run=lambda msg: None, answer=lambda p, m, why: None, start=lambda fn: None)  # (the Stop's call is not the test's)
    monkeypatch.setattr(reallive.realcmd, "admit", lambda live_, msg, page: True)
    runner_lock.acquire()  # a drive's install (or a zero) holds the runner's lock
    try:
        t = threading.Thread(target=live.command, args=({"type": "power", "action": "stop"}, 1), daemon=True)
        t.start()
        t.join(30)  # the runner's lock stays held until finally: a Stop that waited for it would still be alive here
        assert not t.is_alive(), "the Stop's admission waited for the runner's lock"
        assert host.trim_frozen is True and live.stops.epoch == 1, "the Stop was not admitted and frozen while the runner's lock was held"
    finally:
        runner_lock.release()


def _real(h, *, ready=None):
    """A real RealLive (its constructor's fields) on a stub session around the host `h`: the holds, the start and the adopt read only these."""
    from tests.livestub import real_live

    def unready():
        raise RuntimeError("probe: not ready")

    s = SimpleNamespace(
        runner=SimpleNamespace(lock=threading.RLock(), mark=lambda: 0, since=lambda m: {"overruns": 0, "ticks": 1}),
        host=h,
        mode="idle",
        require_on=lambda *a, **k: None,
        log=SimpleNamespace(add=lambda *a, **k: None),
        ready=ready or unready,
        machine=None,
        close=lambda stop=False: None,
    )
    live = real_live(s, lambda msg: None)
    live.vision = None
    live.lease = _Lease()  # (a lease is a weak key: leasing.py)
    return live


class _Lease:
    holder = None


def test_a_hold_that_is_not_a_stop_leaves_the_freeze_as_it_is(rig_json):
    """Round 9 decision 4: only a Stop freezes the trim (its trailing hold passes `stopped`). A watchdog's hold on an UNFROZEN trim leaves it
    unfrozen, so the trim keeps repairing the held machine (user 11-30: in any mode except after a Stop); a hold on a frozen trim leaves it
    frozen (a hold re-asserts nothing and thaws nothing)."""
    from host.session.host import Hold

    h, _ = _drive_host(rig_json, 0.05)
    live = _real(h)
    live.hold("page #1 no longer leads (the lease is None)")  # the watchdog's, no Stop
    assert h.trim_frozen is False, "a watchdog hold froze an unfrozen trim (only a Stop may)"
    run(h, 200, Hold(h.setpoint.copy()))
    assert h.trim is not None and np.abs(h.trim).max() > 0, "a held machine's trim does not repair after a non-Stop hold"

    h.trim_frozen = True  # a Stop's freeze, then a watchdog hold
    live.hold("the watchdog again")
    assert h.trim_frozen is True, "a non-Stop hold thawed a frozen trim"


def test_a_stops_trailing_hold_freezes_the_trim(rig_json):
    """Round 9 decision 4: the Stop's own hold (its `stopped` flag) freezes the trim, after a drive that thawed it (the freeze is the hold's)."""
    h, _ = _drive_host(rig_json, 0.05)
    live = _real(h)
    assert h.trim_frozen is False
    live.hold(keep_label=True, stopped=True)
    assert h.trim_frozen is True, "a Stop's trailing hold did not freeze the trim"


def test_an_adopt_hold_does_not_freeze_an_unfrozen_trim(rig_json):
    """Round 9 decision 4: the adopt's hold is not a Stop: the adopted session's trim is not frozen by it (it was not frozen before)."""
    h, _ = _drive_host(rig_json, 0.05)
    live = _real(h)
    h2, _ = _drive_host(rig_json, 0.05)
    new = SimpleNamespace(
        runner=SimpleNamespace(lock=threading.RLock(), mark=lambda: 0, since=lambda m: {"overruns": 0, "ticks": 1}),
        host=h2,
        mode="idle",
        log=SimpleNamespace(add=lambda *a, **k: None),
        machine=None,
        close=lambda stop=False: None,
    )
    live.adopt(cast(Any, new), SimpleNamespace(kind="platform"), None)
    assert h2.trim_frozen is False, "the adopt's hold froze the adopted trim"


def test_a_start_trial_that_fails_keeps_the_freeze_it_had_and_creates_none(rig_json):
    """start_trial's failure leaves the freeze as it was (the re-freeze applies only where a Stop had frozen it). Before the thaw
    (the last step) nothing changed; a failed start on an unfrozen trim must not create a freeze (realmodes' hold does not either)."""
    from host.served import reallive

    for before in (False, True):
        h, _ = _drive_host(rig_json, 0.05)
        h.trim_frozen = before
        live = _real(h)  # its ready gate raises
        p = SimpleNamespace(request=SimpleNamespace(mode="balance", secs=1.0, record=None), stage="S1", tier="t", scale=1.0)
        with pytest.raises(RuntimeError):
            reallive.RealLive.start_trial(cast(Any, live), "page", p, None, "sig", None)
        assert h.trim_frozen is before, f"a failed start changed the freeze (it was {before})"


def test_follow_cannot_be_on_while_the_trim_is_frozen(rig_json, monkeypatch):
    """Round 9 decision 4 (the claim, now enforced): a Stop closes Follow and freezes the trim; a Follow turned on after it is refused until a
    new drive's install thaws the trim (calhandlers.vision_follow -> RealLive.follow_on, under the admission lock). Once thawed, it is allowed."""
    from host.calrun import calhandlers, calreads
    from host.camera import visioncal

    h, _ = _drive_host(rig_json, 0.05)
    live = _real(h)
    calls: list = []
    live.vision = SimpleNamespace(set_follow=lambda on, who=None, client=None: calls.append(on))
    monkeypatch.setattr(calreads, "answer", lambda *a, **k: None)
    monkeypatch.setattr(visioncal, "verb", lambda live_, msg: {})
    h.trim_frozen = True
    with pytest.raises(ValueError, match="froze the trim"):
        calhandlers.vision_follow(live, 1, {"on": True})
    assert calls == [], "Follow turned on while the trim was frozen"
    h.trim_frozen = False  # a new drive's install thawed it
    calhandlers.vision_follow(live, 1, {"on": True})
    assert calls == [True], "Follow was refused after the trim was thawed"


def test_the_script_stop_and_the_platform_power_stop_each_freeze_the_trim(rig_json, monkeypatch):
    """Round 9 decision 4: the two Stops' trailing holds pass `stopped` (realscripts.stop: stopScript; powerverb.power: the platform's stop).
    A power action that is not a Stop (release) does not freeze."""
    from host.served import realscripts
    from host.session import powerverb

    h, _ = _drive_host(rig_json, 0.05)
    live = _real(h)
    cast(Any, h).mode = SimpleNamespace()  # a mode that moves the host (anything but a Hold): the Stop holds it
    realscripts.stop(live)
    assert h.trim_frozen is True, "stopScript's hold did not freeze the trim"

    h.trim_frozen = False
    live.session.drive_power = lambda action, leg=None: None  # the platform rig's power action (its G474 answer is not the test's)
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live_: "platform")
    powerverb.power(live, {"type": "power", "action": "release"})
    assert h.trim_frozen is False, "a release (not a Stop) froze the trim"
    powerverb.power(live, {"type": "power", "action": "stop"})
    assert h.trim_frozen is True, "the platform power Stop's hold did not freeze the trim"


def test_a_frozen_trim_is_kept_when_no_pose_closes_on_its_zero(rig_json, monkeypatch):
    """Round 9 nit 9 (the probe): when the zero error closes on no pose, the host drops the trim and the calibrated zero (a zero no machine could
    have). Dropped while FROZEN (a Stop holds everything), the held machine is sent its untrimmed angles at the next tick: it moves by the whole
    trim. A frozen trim is kept (the freeze holds it where it is); the sent angles do not move at the no-pose tick or after it."""
    from tests.test_host_trim import run as tick_run

    h = Host(rig_json)
    h.cal = np.array([0.02, 0, 0, 0, 0, 0], float)
    h.trim = np.array([0.02, 0, 0, 0, 0, 0], float)
    h.trim_frozen = True
    before = tick_run(h, 30, Hold(h.setpoint.copy()))

    def no_pose(*a, **k):
        raise ValueError("probe: no pose closes on this zero")

    monkeypatch.setattr(h.ik, "forward", no_pose)
    after = tick_run(h, 30, Hold(h.setpoint.copy()))
    jump = np.abs(np.array(after) - before[-1]).max()  # (the whole series: the drop moved the machine one tick later, not at once)
    assert jump < 1e-9, f"a frozen trim dropped at a no-pose tick moved the held machine by {jump:.4f} rad"
    assert h.trim is not None, "a frozen trim was cleared"
    assert h.trim_frozen is True


def test_a_drive_whose_install_fails_before_it_installs_leaves_the_freeze_as_it_was(rig_json):
    """A drive's thaw is its last step (after the recording's attach, the mode's install): a drive that fails before it leaves
    the freeze as it was, frozen or not, and the machine keeps its Stop's freeze."""
    h, drive = _drive_host(rig_json, 0.05)
    h.trim_frozen = True
    live = _real(h)
    live.session.machine = None

    class Failing:
        def attach(self, *a, **k):
            raise RuntimeError("probe: the recording cannot attach")

    with pytest.raises(RuntimeError):
        live.drive("page", drive, Failing())
    assert h.trim_frozen is True, "a drive that failed before its install thawed the trim"
    assert live.started_by is None and h.mode is not drive, "the failed drive was installed"


def test_a_drive_admitted_before_a_stop_that_has_finished_does_not_thaw_the_freeze():
    """#178: the epoch term of thaw_if_no_stop decides here. The drive checked at epoch e0; a Stop was admitted after it and applied (no token
    is pending, so only the epoch moved). The stale drive's thaw must not clear the Stop's freeze; a drive that checks the current epoch does."""
    h = SimpleNamespace(trim_frozen=False, t=0.0, setpoint=np.zeros(6), trim=None, cal=None)
    live = make_live(cast(Any, h))
    e0 = live.stops.epoch
    live.stops.admit("stop-key", "stop", True, {"type": "power", "action": "stop"}, frozenset())  # admitted: freezes, bumps the epoch, takes a token
    live.stops.give_token()  # applied: no token pending
    assert live.stops.tokens == 0 and live.stops.epoch == e0 + 1 and h.trim_frozen is True
    live.stops.thaw_if_no_stop(e0)
    assert h.trim_frozen is True, "a drive that checked before a finished Stop thawed the Stop's freeze"
    live.stops.thaw_if_no_stop(live.stops.epoch)  # (the control: a drive that checked after the Stop does thaw)
    assert h.trim_frozen is False
