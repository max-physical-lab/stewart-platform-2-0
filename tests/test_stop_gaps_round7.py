"""Stop freezes trim and closes Follow before advancing the epoch."""

from __future__ import annotations

import inspect
from types import SimpleNamespace

from typing import Any


from host.served.stopadmission import StopAdmission, TrimFreeze
from tests.livestub import double_live
from host.camera import visioncal
from host.contract import verbs
from host.served import realcmd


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
