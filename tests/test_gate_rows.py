"""The rows' machine-state need (Verb.power, Verb.crank_power) against the host's own checks.

Each probed row runs the real handler's state check with a fake machine in each state. A state the check refuses raises ValueError
(refused); a state it lets through reaches a sentinel just past the check (where the handler would write), or returns. The accepted
states name the field: all four -> any, {on} -> on, {off} -> off, {off, stopped} -> off-or-stopped. Rows not probed here are the host's
state machine (power.*: frame.power_can) and Follow, which works in any power state."""

from __future__ import annotations

import threading
from types import SimpleNamespace

from tests.livestub import live_stub, resting_machine, session_stub, snapshot_of, stops_for
from typing import Any, cast

import numpy as np
import pytest

from host.calrun import calcurrent, calhandlers, calwrites, caltrim
from host.cal import calib as calmod
from host.cranklevel import rigengine
from host.contract import verbs
from host.base.linkvocab import Status
from host.served import realcmd, realsession
from tests.machinestub import MachineStub

STATES = ("on", "off", "stopped", "fault")


class Reached(Exception):
    """The sentinel: the handler passed its state check and would write now."""


def _machine(state: str):
    return SimpleNamespace(status=lambda: SimpleNamespace(state=state))


def _accepted(fn, state: str) -> bool:
    try:
        fn(state)
    except Reached:
        return True
    except ValueError:
        return False
    return True


def _stop_at_write(monkeypatch, module, name: str) -> None:
    def boom(*_a, **_k):
        raise Reached()

    monkeypatch.setattr(module, name, boom)


def _classify(accepted: set[str]) -> str:
    if accepted == set(STATES):
        return "any"
    if accepted == {"on"}:
        return "on"
    if accepted == {"off"}:
        return "off"
    if accepted == {"off", "stopped"}:
        return "off-or-stopped"
    if accepted == {"on", "stopped"}:
        return "on-or-stopped"
    raise AssertionError(f"no row field names the accepted states {sorted(accepted)}")


def _probe_restore(monkeypatch, tmp_path=None):
    _stop_at_write(monkeypatch, calwrites, "store")  # calwrites.restore: the state check, then the store

    def fn(state):
        live = live_stub(session=SimpleNamespace(machine=_machine(state)))
        calwrites.restore(live, {"rev": 1, "expect_rev": 1})

    return fn


def _probe_current(monkeypatch, tmp_path=None):
    _stop_at_write(monkeypatch, calmod, "store_write")

    def fn(state):
        s = SimpleNamespace(calib=SimpleNamespace(rev=1, zero=(0.0,) * 6), machine=_machine(state))
        calcurrent.write(s, _machine(state), threading.Lock(), [1000.0] * 6)

    return fn


def _probe_vision_check(monkeypatch, tmp_path=None):
    def fn(state):
        vc = SimpleNamespace(check_zeros=lambda: None)
        _stop_at_write(monkeypatch, vc, "check_zeros")
        live = live_stub(vision=vc, session=session_stub(machine=_machine(state)))
        calhandlers.vision_check(live, 1, {})

    return fn


def _probe_zero(monkeypatch, tmp_path=None):
    _stop_at_write(monkeypatch, calwrites.rezero, "rezero")  # _zero: the state check, then the rezero (both rigs)

    def fn(state):
        s = SimpleNamespace(calib=SimpleNamespace(rev=1, zero=(0.0,) * 6), machine=_machine(state))
        calwrites.zero_from_truth(s, [0], [0.0] * 6, 1, False, "manual", 0.0)

    return fn


def _probe_crank_trim(monkeypatch, tmp_path=None):
    _stop_at_write(
        monkeypatch, calwrites, "save_zero"
    )  # the crank rig's trim: on, and the rig's theta known (move_plan)

    def fn(state):
        s = SimpleNamespace(calib=SimpleNamespace(rev=1, zero=(0.0,) * 6), geom=None)
        eng = SimpleNamespace(
            s=s,
            m=_machine(state),
            lock=threading.Lock(),
            c_deg=np.zeros(6),
            zero_deg=np.zeros(6),
            run_live=lambda: False,
            ramp_deg=None,
        )
        calwrites.trim(cast(Any, eng), 0, 1.0)

    return fn


def _probe_platform_trim(monkeypatch, tmp_path=None):
    _stop_at_write(monkeypatch, caltrim, "post_job")  # the platform rig's trim: no machine state at all

    def fn(state):
        s = session_stub(
            calib=SimpleNamespace(rev=1, zero=(0.0,) * 6),
            machine=_machine(state),
            host=SimpleNamespace(cal=None, trim_frozen=False),
        )
        live = live_stub(session=s)
        live.stops = stops_for(live)
        caltrim.trim(live, 0, 1.0)

    return fn


def _probe_require_on(monkeypatch, tmp_path=None):
    # stream, move (driving or dry) and the scripts take Session.require_on: the machine on, then the pose known
    def fn(state):
        fake = SimpleNamespace(machine=_machine(state), host=SimpleNamespace(lost=None, power="on"), waiting=None)
        realsession.Session.require_on(cast(Any, fake))

    return fn


def _probe_run_mode(monkeypatch, tmp_path=None):
    # a run mode (stream, move, script): realcmd.mode -> live.session.require_on() (the machine on, the pose known)
    def fn(state):
        realsession.Session.require_on(
            cast(
                Any, SimpleNamespace(machine=_machine(state), host=SimpleNamespace(lost=None, power="on"), waiting=None)
            )
        )

    return fn


def _probe_idle(monkeypatch, tmp_path=None):
    # idle (realcmd.mode): no state check at all, so it is taken in every state
    def fn(state):
        return None

    return fn


class _Machine(MachineStub):
    """The machine's status as the engine's tick reads it (the state, the pose); the only thing a test sets by hand."""

    def __init__(self) -> None:
        super().__init__()
        self.state, self.q, self.fault = "off", np.zeros(6), None

    def status(self):
        return Status(np.zeros(6), self.q, self.state, fault=self.fault)


def _real_engine(monkeypatch, tmp_path, make_run=None):
    """A real rigengine.Engine (its constructor, its tick): the machine is the fake above; everything the engine does is its own code.
    The git commit of the code (provenance: each run's header) is not read here: a fixed value."""
    monkeypatch.setattr(rigengine.provenance, "commit", lambda: {"commit": "test"})
    m = _Machine()
    session = session_stub(
        machine=m,
        clock=SimpleNamespace(now=lambda: 0.0),
        calib=SimpleNamespace(zero_error=np.zeros(6)),
    )
    return m, rigengine.Engine(cast(Any, session), runs_dir=str(tmp_path), machine="emu", make_run=make_run)


def _tick_to(m, eng, state: str) -> None:
    """The real ticks that reach `state`: an on tick (the engine holds where the legs are: c_deg set), then the state's own tick (a
    machine that is not on runs _tick_off: c_deg None, the pending hold dropped). Only the status is set; the engine does the rest."""
    m.state = "on"
    eng.tick(0.0, m.status())
    m.state = state
    eng.tick(0.02, m.status())


def _probe_crank_stream(monkeypatch, tmp_path):
    # the crank rig's stream (rigengine.stream_target, what the page's Stream sends): refused unless the engine holds a pose, which only
    # an on tick leaves (a stopped or off tick runs _tick_off, which clears it)
    def fn(state):
        monkeypatch.setattr(
            rigengine, "to_crank", lambda *_a, **_k: (_ for _ in ()).throw(Reached())
        )  # past the pose check: accepted
        m, eng = _real_engine(monkeypatch, tmp_path)
        _tick_to(m, eng, state)
        eng.stream_target(np.zeros(6), 0)

    return fn


def _probe_crank_run(monkeypatch, tmp_path):
    # the crank rig's run (rigengine.start_run): its own state check (on or stopped; a stopped one is enabled by the run), then the run is
    # made: the make_run sentinel. Args are the page's arrive, where the legs are: a valid run for the sentinel to be reached by
    def made(*_a):
        raise Reached()

    def fn(state):
        m, eng = _real_engine(monkeypatch, tmp_path, make_run=made)
        _tick_to(m, eng, state)
        eng.start_run({"mode": "arrive", "to": [0.0] * 6, "peak": 5.0}, 0)

    return fn


def _probe_link_inject(monkeypatch, tmp_path=None):
    # link.inject (realcmd.link_inject): refused unless the G474's own last STATUS says on; past the check it arms the fault: the sentinel
    def fn(state):
        def arm(*_a):
            raise Reached()

        link = SimpleNamespace(
            msg=SimpleNamespace(status=Status(np.zeros(6), np.zeros(6), state=state)),
            inject=SimpleNamespace(arm=arm),
            clock=SimpleNamespace(now=lambda: 0.0),
        )
        live = live_stub(session=session_stub(machine=resting_machine(link=link)))
        realcmd.link_inject(live, 0, {"mode": "drop", "secs": 1.0})

    return fn


# (type, action, rig or None): the probe; None: the same probe on every rig. A rig-keyed probe names the rig it reads (platform, crank-level)
PROBES = {
    ("calrun", "restore", None): _probe_restore,
    ("calrun", "current", None): _probe_current,
    ("calrun", "zero.apply", None): _probe_zero,
    ("calrun", "vision.check", None): _probe_vision_check,
    (
        "calrun",
        "vision.apply",
        None,
    ): _probe_zero,  # visionzero's Calibrate: calwrites.zero_from_truth, both rigs (the row says off-or-stopped)
    ("calrun", "trim", "crank-level"): _probe_crank_trim,
    ("calrun", "trim", "platform"): _probe_platform_trim,
    ("stream", None, "platform"): _probe_require_on,
    ("stream", None, "crank-level"): _probe_crank_stream,
    ("move", None, None): _probe_require_on,
    ("script", None, "platform"): _probe_require_on,
    ("script", None, "crank-level"): _probe_crank_run,
    ("script", "pause", None): _probe_require_on,
    ("script", "resume", None): _probe_require_on,
    ("link", "inject", None): _probe_link_inject,
}
# the states a probe models: the crank engine's fault tick is not probed (what it leaves in c_deg is the tick's own), so the two crank
# probes name on / off / stopped and the fault is a gap in the test, not a claim
PROBED_STATES = {
    ("stream", None, "crank-level"): ("on", "off", "stopped"),
    ("script", None, "crank-level"): ("on", "off", "stopped"),
}
# the rows whose state is a condition of one step, not of the row: the row names the states it needs in its summary (the test pins them)
STEP_LEVEL = {("calrun", "record"): "h5 takes on or off only (host/calrun/calrecord.h5)"}
# the rows whose live state is a set the row fields cannot name (off, on, stopped: a fault refuses): the summary says so
NOT_EXPRESSIBLE = {("calrun", "board.record"): "fault refuses"}
# the mode row is the strictest of its values: a run mode needs on, idle takes any state (realcmd.mode), and the row cannot say per value.
# The page locks Idle while the machine is not on (as before); the host would take it. A known over-lock, reported for the user to veto.
MODE_VALUES = {"stream": _probe_run_mode, "move": _probe_run_mode, "script": _probe_run_mode, "idle": _probe_idle}


def _unprobed(v) -> bool:
    return v.type == "power" or (v.type, v.action) in {("calrun", "vision.follow")}


def _row(type_: str, action: str | None, rig: str | None = None) -> verbs.Verb:
    """The row (type, action): the first one, which a rig-keyed probe reads through power_for(rig)."""
    return next(v for v in verbs.rows() if v.key == (type_, action))


@pytest.mark.parametrize("key", sorted(PROBES, key=str))
def test_a_probed_row_names_the_states_the_host_accepts(monkeypatch, tmp_path, key):
    type_, action, rig = key
    row = _row(type_, action, rig)
    states = PROBED_STATES.get(key, STATES)
    accepted = {s for s in states if _accepted(PROBES[key](monkeypatch, tmp_path), s)}
    for r in (rig,) if rig else ("platform", "crank-level"):
        assert row.power_for(r) == _classify(accepted), (key, r, sorted(accepted))


def test_the_mode_row_is_the_strictest_of_its_values(monkeypatch):
    for name, probe in MODE_VALUES.items():
        accepted = {s for s in STATES if _accepted(probe(monkeypatch, None), s)}
        assert accepted == (set(STATES) if name == "idle" else {"on"}), name
    assert _row("mode", None, None).power == "on"


def test_the_platform_trim_takes_any_state_and_the_crank_trim_needs_on(monkeypatch):
    assert _row("calrun", "trim", None).power_for("platform") == "any"
    assert _row("calrun", "trim", None).power_for("crank-level") == "on"
    assert _classify({s for s in STATES if _accepted(_probe_platform_trim(monkeypatch), s)}) == "any"


def test_the_unprobed_rows_are_the_state_machine_or_stop_an_on_machine_themselves():
    unprobed = [v for v in verbs.rows() if _unprobed(v)]
    assert {v.name for v in unprobed} >= {"power.enable", "power.stop", "calrun.vision.follow"}
    assert "calrun.vision.apply" not in {v.name for v in unprobed}, "the Calibrate row is probed (off-or-stopped)"
    for v in unprobed:
        for rig in ("platform", "crank-level"):
            assert v.power_for(rig) == "any", v.name


def test_every_row_with_a_machine_state_need_is_probed_or_named_as_unprobed():
    # (the mode row: test_the_mode_row_is_the_strictest_of_its_values; the target row: its handler refuses unless a Balance runs, which is `on`, host/served/realtarget.py; the park row: realpark.start is realmove.start with park=True, so it is the move row's probe)
    named = {(t, a) for (t, a, _r) in PROBES} | {("mode", None), ("target", None), ("park", None)}
    for v in verbs.rows():
        if v.power != "any" or v.crank_power is not None:
            assert (v.type, v.action) in named, f"{v.name}: power {v.power} not probed"


def test_the_step_level_and_the_inexpressible_rows_say_their_states_in_the_summary():
    rows = {(v.type, v.action): v for v in verbs.rows()}
    for key, text in {**STEP_LEVEL, **NOT_EXPRESSIBLE}.items():
        assert rows[key].power == "any", key
        assert text.split()[0] in rows[key].summary or text in rows[key].summary, (
            f"{key}: the summary must say {text!r}"
        )


def test_hello_publishes_the_state_need_per_rig():
    by = {(r["type"], r["action"]): r for r in verbs.hello_verbs("real", "crank-level")}
    assert by[("calrun", "trim")]["power"] == "on" and by[("calrun", "zero.apply")]["power"] == "off-or-stopped"
    assert by[("calrun", "current")]["power"] == "off" and by[("power", "enable")]["power"] == "any"
    assert by[("script", None)]["power"] == "on-or-stopped", (
        "the crank rig's run takes a stopped machine (start_run, by its real state check)"
    )
    assert by[("stream", None)]["power"] == "on", (
        "the crank rig's stream refuses a stopped machine (its pose is dropped by the stopped tick)"
    )
    plat0 = {(r["type"], r["action"]): r for r in verbs.hello_verbs("real", "platform")}
    assert plat0[("script", None)]["power"] == "on" and plat0[("stream", None)]["power"] == "on"
    assert ("calrun", "current") in {(r["type"], r["action"]) for r in verbs.hello_verbs("real", "platform")}, (
        "both rigs set the current"
    )
    plat = {(r["type"], r["action"]): r for r in verbs.hello_verbs("real", "platform")}
    assert plat[("calrun", "trim")]["power"] == "any"


def test_a_bad_state_need_is_refused_at_import():
    with pytest.raises(AssertionError, match="power 'maybe'"):
        verbs.Verb("x", None, power="maybe")


def test_the_host_checks_the_lease_before_the_pause(monkeypatch):
    # the order gate.js mirrors (link, lease, pause, state): realcmd.admit runs admit_common (verb, bounds, device, lease) and only then
    # emuadmit (the pause). A command another page's lease refuses is said so and never reaches the pause
    from host.served import emuadmit, realcmd
    from host.session import leasing

    said, paused_asked = [], []
    monkeypatch.setattr(leasing, "gui_refusal", lambda *_a: None)
    monkeypatch.setattr(leasing, "leads", lambda *_a, **_k: False)  # another page holds the lease
    monkeypatch.setattr(emuadmit, "admit", lambda *_a: paused_asked.append(1) or True)
    live = live_stub(
        session=SimpleNamespace(machine=None),
        spec=SimpleNamespace(kind=verbs.EMU),
        rig_kind=verbs.CRANK,
        policy=verbs.policy_for(verbs.EMU),
        lease=None,
        _out=said.append,
    )
    live.snapshot = snapshot_of(
        live
    )  # (RealLive.snapshot: the (session, spec) pair admit reads; a connected machine, not an AbsentMachine)
    verdict = realcmd.admit(cast(Any, live), {"type": "sim", "action": "timescale", "k": 1.0}, "#2 page")
    assert verdict is False
    assert said, "the lease refusal is said to its page"
    assert paused_asked == [], "a lease refusal never reaches the emulator's pause check"
