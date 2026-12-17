"""A Stop holds everything, the trim ramp and Vision Follow included (round 5). Pinned here: a frozen trim does not move a held
machine, a trim increment a Stop voided is refused before the zero changes, and Follow's estimate is dropped once Follow is off."""

import json
import pytest
import threading
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from tests.livestub import live_stub, resting_machine, session_stub, stops_for
from tests.trim_freeze_support import drive_host, make_live, run

from core import paths
from host.calrun import caltrim
from host.base.linkvocab import Status
from host.session.host import Hold, Host
from host.served.realmodes import Plan, Request

RIG = json.loads(paths.rig_json().read_text())


def _status(t: float, q: np.ndarray) -> Status:
    return Status(t=np.full(6, t), q=q, state="on", drives=("on",) * 6, fault=None, now=t)


def test_a_stop_admitted_during_an_increments_write_is_admitted_at_once_and_the_write_completes():
    """Round 7 P3, round 17 #203, round 18 (no rollback): a Stop admitted while the zero is written is admitted at once (the admission lock is
    never held over the write), and the write completes: the increment is linearized before the Stop's hold."""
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
            if self.__dict__.get("armed") is None and value is not None:  # (the write's own set, once)
                self.armed = True

                def stop_admission():
                    live.stops.admit("stop", "stop", True, {"type": "power", "action": "stop"}, frozenset())
                    done.set()

                threading.Thread(target=stop_admission, daemon=True).start()
                done.wait(0.3)
                seen["admitted_during_write"] = done.is_set()
            self._cal = value

    host = Host()
    live = live_stub(session=session_stub(host=host, calib=SimpleNamespace(rev=None)), vision=None)
    live.stops = stops_for(live)
    caltrim.trim(live, 0, 2.0, epoch=live.stops.epoch)
    assert seen["admitted_during_write"] is True, (
        "a Stop waited for the increment's write: the admission lock was held over the write"
    )
    assert host.cal is not None, "the increment was not kept although it was linearized before the Stop's hold"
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
    session = session_stub(host=host)
    session.runner.lock = runner_lock  # the lock the test holds
    live = real_live(session, lambda msg: None)
    live.policy = verbs.policy_for("real")
    live.vision = None
    live.stops.queue = StopQueue(
        run=lambda msg: None, answer=lambda p, m, why: None, start=lambda fn: None
    )  # (the Stop's call is not the test's)
    monkeypatch.setattr(reallive.realcmd, "admit", lambda live_, msg, page: True)
    runner_lock.acquire()  # a drive's install (or a zero) holds the runner's lock
    try:
        t = threading.Thread(target=live.command, args=({"type": "power", "action": "stop"}, 1), daemon=True)
        t.start()
        t.join(30)  # the runner's lock stays held until finally: a Stop that waited for it would still be alive here
        assert not t.is_alive(), "the Stop's admission waited for the runner's lock"
        assert host.trim_frozen is True and live.stops.epoch == 1, (
            "the Stop was not admitted and frozen while the runner's lock was held"
        )
    finally:
        runner_lock.release()


def _real(h, *, ready=None):
    """A real RealLive (its constructor's fields) on a stub session around the host `h`: the holds, the start and the adopt read only these."""
    from tests.livestub import real_live

    def unready():
        raise RuntimeError("probe: not ready")

    s = session_stub(
        host=h,
        mode="idle",
        require_on=lambda *a, **k: None,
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

    h, _ = drive_host(rig_json, 0.05)
    live = _real(h)
    live.hold("page #1 no longer leads (the lease is None)")  # the watchdog's, no Stop
    assert h.trim_frozen is False, "a watchdog hold froze an unfrozen trim (only a Stop may)"
    run(h, 200, Hold(h.setpoint.copy()))
    assert h.trim is not None and np.abs(h.trim).max() > 0, (
        "a held machine's trim does not repair after a non-Stop hold"
    )

    h.trim_frozen = True  # a Stop's freeze, then a watchdog hold
    live.hold("the watchdog again")
    assert h.trim_frozen is True, "a non-Stop hold thawed a frozen trim"


def test_a_stops_trailing_hold_freezes_the_trim(rig_json):
    """Round 9 decision 4: the Stop's own hold (its `stopped` flag) freezes the trim, after a drive that thawed it (the freeze is the hold's)."""
    h, _ = drive_host(rig_json, 0.05)
    live = _real(h)
    assert h.trim_frozen is False
    live.hold(label=None, stopped=True)
    assert h.trim_frozen is True, "a Stop's trailing hold did not freeze the trim"


def test_an_adopt_hold_does_not_freeze_an_unfrozen_trim(rig_json):
    """Round 9 decision 4: the adopt's hold is not a Stop: the adopted session's trim is not frozen by it (it was not frozen before)."""
    h, _ = drive_host(rig_json, 0.05)
    live = _real(h)
    h2, _ = drive_host(rig_json, 0.05)
    new = session_stub(host=h2, mode="idle", machine=None, close=lambda stop=False: None)
    live.adopt(cast(Any, new), SimpleNamespace(kind="platform"), None)
    assert h2.trim_frozen is False, "the adopt's hold froze the adopted trim"


def test_a_start_trial_that_fails_keeps_the_freeze_it_had_and_creates_none(rig_json):
    """start_trial's failure leaves the freeze as it was (the re-freeze applies only where a Stop had frozen it). Before the thaw
    (the last step) nothing changed; a failed start on an unfrozen trim must not create a freeze (realmodes' hold does not either)."""
    from host.served import reallive

    for before in (False, True):
        h, _ = drive_host(rig_json, 0.05)
        h.trim_frozen = before
        live = _real(h)  # its ready gate raises
        p = Plan(Request("balance", 1.0, 1.0, None, "home"), "S1", 1.0)
        with pytest.raises(RuntimeError):
            reallive.RealLive.start_trial(cast(Any, live), "page", p, None, "sig", None)
        assert h.trim_frozen is before, f"a failed start changed the freeze (it was {before})"


def test_follow_cannot_be_on_while_the_trim_is_frozen(rig_json, monkeypatch):
    """Round 9 decision 4 (the claim, now enforced): a Stop closes Follow and freezes the trim; a Follow turned on after it is refused until a
    new drive's install thaws the trim (calhandlers.vision_follow -> RealLive.follow_on, under the admission lock). Once thawed, it is allowed."""
    from host.calrun import calhandlers, calreads
    from host.camera import visioncal

    h, _ = drive_host(rig_json, 0.05)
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

    h, _ = drive_host(rig_json, 0.05)
    live = _real(h)
    cast(Any, h).mode = SimpleNamespace(
        label="script"
    )  # a mode that moves the host (anything but a Hold): the Stop holds it
    realscripts.stop(live)
    assert h.trim_frozen is True, "stopScript's hold did not freeze the trim"

    h.trim_frozen = False
    live.session.drive_power = lambda action, leg=None: (
        None
    )  # the platform rig's power action (its G474 answer is not the test's)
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
    jump = np.abs(
        np.array(after) - before[-1]
    ).max()  # (the whole series: the drop moved the machine one tick later, not at once)
    assert jump < 1e-9, f"a frozen trim dropped at a no-pose tick moved the held machine by {jump:.4f} rad"
    assert h.trim is not None, "a frozen trim was cleared"
    assert h.trim_frozen is True


def test_a_drive_whose_install_fails_before_it_installs_leaves_the_freeze_as_it_was(rig_json):
    """A drive's thaw is its last step (after the recording's attach, the mode's install): a drive that fails before it leaves
    the freeze as it was, frozen or not, and the machine keeps its Stop's freeze."""
    h, drive = drive_host(rig_json, 0.05)
    h.trim_frozen = True
    live = _real(h)
    live.session.machine = resting_machine()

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
    live.stops.admit(
        "stop-key", "stop", True, {"type": "power", "action": "stop"}, frozenset()
    )  # admitted: freezes, bumps the epoch, takes a token
    live.stops.give_token()  # applied: no token pending
    assert live.stops.tokens == 0 and live.stops.epoch == e0 + 1 and h.trim_frozen is True
    live.stops.thaw_if_no_stop(e0)
    assert h.trim_frozen is True, "a drive that checked before a finished Stop thawed the Stop's freeze"
    live.stops.thaw_if_no_stop(live.stops.epoch)  # (the control: a drive that checked after the Stop does thaw)
    assert h.trim_frozen is False


def test_a_frozen_trim_of_a_driven_machine_stays_when_its_pose_is_lost():
    """A Stop's freeze holds an energised machine's trim whether or not its pose is known: a lost pose took the frame at once (the branch of an
    undriven machine, #563), and the sent angles stepped by the whole trim left in one tick (3 deg here, of drives that were on)."""
    h: Any = object.__new__(Host)
    h.rate, h.trim_t, h.freeze, h.power = 800.0, None, SimpleNamespace(value=True), "on"
    held, want = np.radians([3.0, 0, 0, 0, 0, 0]), np.zeros(6)
    for lost in ("no encoder pose", None):
        h.lost, h.trim, h.trim_v, h.trim_t = lost, held.copy(), None, None
        h.trim_target = lambda: want.copy()
        h.retrim(1.0)
        assert h.trim is not None and np.allclose(h.trim, held), (
            f"lost={lost!r}: the frozen trim moved to {np.degrees(h.trim)}"
        )
    h.power, h.lost, h.trim, h.trim_t = (
        "off",
        None,
        held.copy(),
        None,
    )  # the control (#563): nothing driven, the frozen trim follows the zero
    h.retrim(2.0)
    assert h.trim is not None and np.allclose(h.trim, want)
