"""host/emu/emutime.py: sim.pause and sim.timescale on the emulated machine act on its shared link clock (host/base/clock.py Clock); while
paused only what a paused simulation takes goes, and a Stop (it drives) ends the pause first. End to end: the emulator's world stops
with the host's clock (its drives' read times go on from where they stood, not from the wall)."""

from types import SimpleNamespace

import math
import time

import pytest

from host.served import sessionopen
from host.emu import emutime
from host.session import machsel
from host.contract.verbtable import VERBS as verbs
from hwc.serve.machine import emuadmit
from host.base.clock import MAX_K, Clock
from tests.emufix import powered
from tests.livestub import live_stub


def _live(k=1.0):
    return live_stub(session=SimpleNamespace(clock=Clock(k)), policy=verbs.policy_for("emu"))


def test_a_pause_is_acted_on_at_admission_and_a_paused_machine_takes_only_what_a_paused_sim_does():
    live = _live()
    c = live.session.clock
    assert (
        emuadmit.admit(live.session.clock, verbs, live.policy, {"type": "sim", "action": "pause", "on": True})
        == "acted"
        and c.scale == 0
    )
    with pytest.raises(ValueError, match="paused: Resume first"):
        emuadmit.admit(live.session.clock, verbs, live.policy, {"type": "move", "target": [0, 0, 0, 0, 0, 0]})
    assert (
        emuadmit.admit(live.session.clock, verbs, live.policy, {"type": "sim", "action": "timescale", "k": 2.0}) is True
    )  # (paused_ok: queued)
    emutime.timescale(live, None, {"k": 2.0})
    assert c.scale == 0 and c.k == 2.0  # still paused; the resume runs at 2
    assert (
        emuadmit.admit(live.session.clock, verbs, live.policy, {"type": "power", "action": "stop"}) is True
        and c.scale == 2.0
    )  # a Stop is never held back
    assert emutime.state(c) == {"paused": False, "k": 2.0}
    with pytest.raises(ValueError, match="true or false"):
        emuadmit.admit(live.session.clock, verbs, live.policy, {"type": "sim", "action": "pause", "on": 1})


def test_the_timescale_is_bounded_like_the_sims():
    live = _live()
    for k in (0.0, -1.0, MAX_K * 1.01, math.nan, math.inf):
        with pytest.raises(ValueError, match="want 0 < k"):
            emutime.timescale(live, None, {"k": k})
    emutime.timescale(live, None, {"k": MAX_K})
    assert live.session.clock.scale == MAX_K


def test_the_row_is_on_the_emulator_and_not_on_the_real_machine():
    for name in ("sim.pause", "sim.timescale"):
        v = verbs.find({"type": "sim", "action": name.split(".")[1]})
        assert (
            v is not None
            and verbs.allowed(v, "emu") is None
            and (verbs.allowed(v, "real") or "").startswith("not_on_kind")
        )


def test_the_emulators_world_stops_with_the_hosts_clock():
    s = sessionopen.open_session(machsel.parse("emu"), scale=0.5, emu=powered({"booted": True, "seed": 3}))
    try:
        assert s.wait("stopped", 60), s.status()
        s.clock.sleep(0.5)
        before = float(max(s.status().t))
        s.clock.pause(True)
        time.sleep(1.0)  # wall: 0.5 link s were it running
        s.clock.pause(False)
        s.clock.sleep(0.2)
        after = float(max(s.status().t))
        assert 0.15 < after - before < 0.45, (
            before,
            after,
        )  # went on from where they stood (a running world: +0.5; a read lags a tick)
        assert s.status().state == "stopped" and s.runner.failed is None  # the link lived through it
    finally:
        s.close()
