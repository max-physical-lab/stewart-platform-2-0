"""host/safety/powerview.py: the View's crank speed is the fastest of the legs that read, so one unread leg cannot hide a moving one."""

import numpy as np

from host.safety import powerrules as R
from host.safety import powerview


def test_one_unread_leg_does_not_hide_the_others_speed():
    qd = np.array([np.nan, 0.0, 2.0, 0.0, 0.0, 0.0])
    speed = powerview.fastest_crank(qd)
    assert speed == 2.0
    assert (
        R.verdict("release", R.View("on", ("on",) * 6, False, 0x3F, crank_speed=speed), R.Ctx("real", R.PLATFORM)).code
        == "moving"
    )


def test_no_leg_reading_is_no_speed():
    assert powerview.fastest_crank(np.full(6, np.nan)) is None
    assert powerview.fastest_crank(np.array([-3.0, 1.0, 0, 0, 0, 0])) == 3.0


def test_the_view_reads_the_speed_through_the_helper_not_through_a_bare_max():
    """#649 was in the wiring: `view` took np.abs(qd).max(), which one NaN leg turned into NaN, so a moving drive read as no speed."""
    from types import SimpleNamespace
    from typing import Any, cast

    st = SimpleNamespace(state="on", drives=("on",) * 6, clearable=False, q=np.zeros(6), t=np.zeros(6))
    machine = SimpleNamespace(status=lambda: st, qok=0x3F, hold_enable=None, motor_supply=lambda: None, lost=None)
    host = SimpleNamespace(enc=SimpleNamespace(qd=np.array([np.nan, 0.0, 2.0, 0.0, 0.0, 0.0])), lost=None)
    v = powerview.view(cast(Any, host), cast(Any, machine))
    assert v.crank_speed == 2.0


def test_a_lost_link_offers_nothing():
    """#730: in a `link lost` fault `next` said `power release`, which the machine always refused (`link is down`)."""
    from types import SimpleNamespace
    from typing import Any, cast

    st = SimpleNamespace(state="fault", drives=("on",) * 6, clearable=False, q=np.zeros(6), t=np.zeros(6))
    machine = SimpleNamespace(
        status=lambda: st, qok=0x3F, hold_enable=None, motor_supply=lambda: "off", lost="link lost: silent 250 ms"
    )
    v = powerview.view(cast(Any, SimpleNamespace(enc=None, lost=None)), cast(Any, machine), recal=())
    ctx = R.Ctx("real", R.PLATFORM)
    assert R.next_steps(v, ctx) == []
    for action in ("enable", "clear"):
        r = R.verdict(action, v, ctx)
        assert r.code == "link_down" and "link is down (link lost: silent 250 ms)" in r.message, action
    assert R.verdict("stop", v, ctx).ok and R.verdict("release", v, ctx).ok  # (a release is the machine's to refuse)


def test_the_crank_rigs_view_carries_a_lost_link_too():
    """3090c4329: the crank-level rig's power checks read `crank()`, which must carry `link` as `view()` does: with the link down enable and
    clear answer link_down there, and `next` offers nothing."""
    from types import SimpleNamespace
    from typing import Any, cast

    from host.base.rigdata import CRANK

    st = SimpleNamespace(state="fault", drives=("on",) * 6, clearable=False)
    machine = SimpleNamespace(
        status=lambda: st, qok=0x3F, hold_enable=None, motor_supply=lambda: "off", lost="link lost: silent 250 ms"
    )
    eng = SimpleNamespace(
        m=machine
    )  # (the crank rig's engine, not a served Session: `crank` reads its machine and its runner's failure)
    eng.runner = SimpleNamespace(failed=None)
    v = powerview.crank(cast(Any, eng), 0.0)
    ctx = R.Ctx("real", CRANK)
    assert R.next_steps(v, ctx) == []
    for action in ("enable", "clear"):
        r = R.verdict(action, v, ctx)
        assert r.code == "link_down" and "link is down (link lost: silent 250 ms)" in r.message, action
