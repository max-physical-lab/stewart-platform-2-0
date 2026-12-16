"""The real machine as a hwc session (host/served/reallive.py), on the emulated G474 (`emu`: a pty and a child process; no serial device is
ever opened): its hello and frames pass hwc's contract and carry the host's joints, it never parks, the lease is host/session/leasing.py's
(the first command of a free lease takes it) and Stop is every page's. Loads the simulator twice (the twin, the emulator's plant): in the lane with n = 2."""

import json
import os
import time

import numpy as np
import pytest
from hwc import wire
from hwc.serve.lease import Lease

from host.session import leasing, machsel
from host.contract import modereg
from host.rules import robotjson
from hw.drop import judge_table
from host.served import reallive
from host.session import modegate
from host.rules.opening import Opening
from host.session.policy import REAL_POLICY
from tests import built
from tests.waiting import first_value

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))  # link s per wall s (the emulator keeps up on a loaded computer)


@pytest.fixture(scope="module")
def session():
    out, lease = [], Lease(REAL_POLICY)
    built.fresh_delivery()
    live = reallive.build(machsel.parse("emu"), Opening(SCALE), out.append, lease)
    live.start()
    live.gate.watch(True)
    yield live, out, lease
    live.stop()


def _wait(out, pred, timeout=30.0, since=0):
    """The first message from `since` on that `pred` takes (by position: two refusals may be equal dicts)."""

    def find():
        return next((m for m in list(out)[since:] if pred(m)), None)

    return first_value(find, timeout, "a matching message")


def _wait_stops_applied(live, timeout=30.0):
    """No Stop is admitted and not yet applied (its token given back by its run)."""
    first_value(lambda: True if not live.stops.pending() else None, timeout, "the earlier Stops applied")


def test_hello_and_frame_pass_the_contract_and_carry_the_hosts_joints(session):
    live, out, _ = session
    frame = json.loads(json.dumps(_wait(out, lambda m: m.get("type") == "frame")))
    hello = json.loads(json.dumps(live.hello()))
    assert wire.check(hello, frame, robotjson.robot_of(live.rig)) == []
    assert (
        {"balls", "kind", "kMax", "disturb"} <= set(hello["sim"])
        and hello["machine"] == "emu"
        and [m["name"] for m in hello["modes"]] == list(modereg.MODES)
    )
    assert {n for n, m in hello["readiness"]["modes"].items() if m["ok"]} == set(modegate.RUNS) and frame[
        "mode"
    ] == "idle"
    q = np.asarray(frame["q"], float)  # the joint vector the pages draw: 6 legs × 6, solved on the host at base.pose
    assert q.shape == (36,) and np.isfinite(q).all() and "joints" not in frame["host"] and "drawn" not in frame["host"]
    assert len(frame["host"]["pose"]) == 6 and np.isfinite(frame["host"]["pose"]).all() and frame["driver"] is None
    assert frame["host"]["tick"]["n"] > 0 and frame["host"]["link"]["sent"] >= 0


def test_the_reallive_hello_on_the_emulator_carries_the_judge_table(session):
    """The hello of host/served/reallive.py (the real path's own builder; its machine here is the emulated G474, `emu`): the judge is at the top
    level, not under sim, which the catch page reads from every machine's hello."""
    live, _, _ = session
    hello = json.loads(json.dumps(live.hello()))
    assert hello["machine"] == "emu" and hello["judge"] == judge_table() and "landed_mm" not in hello["sim"]


def test_the_gate_never_parks_the_host(session):
    live, _, _ = session
    n = live.session.runner.ticks
    live.gate.watch(False)  # the last page left: a sim session parks here, the real machine's tick goes on
    assert live.gate.open
    time.sleep(1.0)
    live.gate.watch(True)
    assert live.session.runner.ticks > n and live.thread.is_alive()


def test_first_command_takes_a_free_lease_and_another_page_is_refused(session):
    live, out, lease = session
    assert (
        live.command({"type": "power", "action": "enable"}, 7) is True
    )  # nobody holds the lease: taken (host/session/leasing.py rule 1)
    lease.take(7, {"type": "power", "action": "enable"})  # what the hub does with a command the session took
    assert live.command({"type": "mode", "mode": "idle"}, 8) is False
    r = _wait(out, lambda m: m.get("type") == "refused" and m.get("to") == 8)
    assert r["re"] == "mode" and "page #7" in r["message"]
    assert (
        live.command({"type": "power", "action": "stop"}, 8) is True and live.command({"type": "stopScript"}, 8) is True
    )
    assert (
        leasing.driver(live) == 7 and live.command({"type": "claim"}, 7) is True
    )  # a claim is taken (bool: the hub's contract; admit says "claimed")
    lease.leave(7)


def test_stopscript_free_on_real(session):
    live, out, lease = session
    lease.take(7, {"type": "claim"})
    assert live.command({"type": "stopScript"}, 8) is True  # a script's Stop: every page's
    assert live.command({"type": "script", "name": "routine", "routine": "x"}, 8) is False
    lease.leave(7)


def test_a_bad_or_malformed_command_is_answered_to_its_page_and_the_session_goes_on(session):
    """host/session/policy.py admit_common and the served command table: each refused to the page that sent it (re: its type, when it has
    one), nothing taken; the session's threads go on."""
    live, out, lease = session
    lease.take(7, {"type": "claim"})
    # Stops sent by earlier tests (this module's session is shared) are applied on their own threads; a Stop's token is held until its state
    # is applied, so a drive sent meanwhile is refused as pending. Wait for them before judging this test's commands.
    _wait_stops_applied(live)
    for msg, re, why in (
        ([1, 2], None, "not list"),
        ({"mode": "stream"}, None, "string type"),
        ({"type": ["power"], "action": "stop"}, None, "string type"),
        ({"type": "teleport"}, "teleport", "unknown command"),
        ({"type": "move"}, "move", "want 6 finite numbers"),
        ({"type": "mode", "mode": "fly"}, "mode", "mode"),
    ):
        n = len(out)
        live.command(msg, 7)
        # the refusal to this page that names this command's type (a refusal an earlier test's Stop sent late is not this command's answer)
        r = _wait(out, lambda m, re=re: m.get("type") == "refused" and m.get("to") == 7 and m.get("re") == re, since=n)
        assert r["re"] == re and why in r["message"], (msg, r)
    n = len(out)
    assert live.command({"type": "stopScript"}, 7) is True  # nothing running: refused when it runs
    assert (
        "no script"
        in _wait(out, lambda m: m.get("type") == "refused" and m.get("re") == "stopScript", since=n)["message"]
    )
    assert live.thread.is_alive() and live.session.runner.ticks > 0
    lease.leave(7)
