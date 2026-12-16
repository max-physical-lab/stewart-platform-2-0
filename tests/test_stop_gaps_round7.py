"""Stop ordering and trim settling: a Stop's freeze and Follow close come before its epoch bump in command(), and a crank power Stop
settles a trim ramp under way to the applied zero, on the fast path and on the thread that waits for a busy lock), and the pinned
VisionCal.set_follow signature (the real method, not a double)."""

from __future__ import annotations

import inspect
import threading
from types import SimpleNamespace

from tests.livestub import power_live
from typing import Any, cast

import numpy as np

from host.calrun import calwrites
from host.served.stopadmission import StopAdmission, TrimFreeze
from tests.livestub import double_live
from host.camera import visioncal
from host.cranklevel import rigverbs
from host.contract import verbs
from host.served import realcmd
from host.session import powerverb
from tests.test_settle_failure import make_engine


def test_a_stop_freezes_and_closes_before_its_epoch_is_bumped(monkeypatch):
    """command() runs the Stop's freeze and Follow close (_stop_everything_trim) before the bump of the epoch. A Follow turned on by
    a command admitted between them would see the new epoch with Follow still open; the order is the admission's."""
    stop_msg = {"type": "power", "action": "stop"}
    policy = verbs.policy_for("real")
    assert policy.key(stop_msg) in verbs.stop_now_keys(), "the probe message is not a Stop"
    seen: list[int] = []
    live: Any = double_live(lambda m: None)

    class _Trim(TrimFreeze):  # the trim: its freeze and close record the epoch at the moment they run
        def close_and_freeze(self) -> None:
            seen.append(live.stops.epoch)

    live.stops = StopAdmission(_Trim(live), run=lambda msg: None, answer=lambda p, m, why: None, start=lambda fn: None)
    live.policy = policy
    live.inbox = SimpleNamespace(put=lambda page, msg: [], empty=lambda: True)
    monkeypatch.setattr(realcmd, "admit", lambda live, msg, page: True)
    assert live.command(stop_msg, page=1) is True
    assert seen == [0], (
        "the freeze and close ran after the epoch was bumped (a Follow admitted between would see the new epoch)"
    )
    assert live.stops.epoch == 1


def _store_ok(monkeypatch) -> None:
    """The zero's write to the store succeeds (the probe's file is a stub): the settle saves what it computed."""
    monkeypatch.setattr(calwrites, "save_zero", lambda base, zero, reason, geom=None, origin=None: base)


def _ramping(eng, applied_deg: float):
    """A crank engine with a trim ramp under way: its command at `c_deg`, its reading `theta_deg` (the zero then reads as applied)."""
    eng.c_deg = np.full(6, 0.5)
    eng.ramp_deg["theta_deg"] = np.full(6, applied_deg + 0.5)  # theta = zero + command; applied zero = theta − c
    return eng


def test_a_power_stop_settles_a_trim_ramp_under_way_on_the_fast_path(monkeypatch):
    """The power Stop, on a lock that is free, settles the zero to the applied one before the stop (in the Stop's own section)."""
    calls: list = []
    _store_ok(monkeypatch)
    eng = _ramping(make_engine(calls), 2.0)
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live: "crank-level")
    monkeypatch.setattr(rigverbs, "crank_power", lambda e, action, leg=None, epoch=None: e.do_stop("operator (page)"))
    live = power_live(eng)
    powerverb.power(cast(Any, live), {"type": "power", "action": "stop"})
    assert np.allclose(eng.zero_deg, 2.0), "the fast-path power Stop did not settle the zero to the applied one"
    assert eng.ramp_deg is None and "stop" in calls


def test_a_power_stop_that_waits_for_a_busy_lock_settles_the_trim_on_its_own_thread(monkeypatch):
    """A zero holds the engine's lock: the power Stop returns after STOP_WAIT_S, and the thread that applies the state settles the zero
    to the applied one, then stops (the stop is never skipped)."""
    calls: list = []
    _store_ok(monkeypatch)
    eng = _ramping(make_engine(calls), 2.0)
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live: "crank-level")
    monkeypatch.setattr(rigverbs, "crank_power", lambda e, action, leg=None, epoch=None: e.do_stop("operator (page)"))
    monkeypatch.setattr(powerverb, "STOP_WAIT_S", 0.05)
    held = threading.Event()
    release = threading.Event()

    def zero():
        with eng.lock:
            held.set()
            release.wait(5)

    holder = threading.Thread(target=zero, daemon=True)
    holder.start()
    assert held.wait(5)
    live = power_live(eng)
    powerverb.power(cast(Any, live), {"type": "power", "action": "stop"})
    release.set()
    for t in threading.enumerate():
        if t.name == "crank-stop-state":
            t.join(5)
    assert np.allclose(eng.zero_deg, 2.0), "the waiting power Stop's thread did not settle the zero"
    assert eng.ramp_deg is None and "stop" in calls


def test_set_follow_takes_the_issuer_and_passes_it_to_the_real_follow():
    """The signature is pinned on the real method: (on, who, client), and the issuer reaches VisionTrim.set_on."""
    params = list(inspect.signature(visioncal.VisionCal.set_follow).parameters)
    assert params == ["self", "on", "who", "client"], f"VisionCal.set_follow signature is {params}"
    got: list = []
    vc: Any = object.__new__(visioncal.VisionCal)
    vc.follow = SimpleNamespace(set_on=lambda on, who=None, client=None: got.append((on, who, client)))
    vc.set_live = lambda on: None
    vc.set_follow(True, "lease holder", "page #3")
    assert got == [(True, "lease holder", "page #3")]
