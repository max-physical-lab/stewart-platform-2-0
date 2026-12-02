"""The rows' machine-state need (Verb.power, Verb.crank_power) against the host's own checks.

Each probed row runs the real handler's state check with a fake machine in each state. A state the check refuses raises ValueError
(refused); a state it lets through reaches a sentinel just past the check (where the handler would write), or returns. The accepted
states name the field: all four -> any, {on} -> on, {off} -> off, {off, stopped} -> off-or-stopped. Rows not probed here are the host's
state machine (power.*: frame.power_can) or a handler that stops an on machine itself (the vision calibration, visionzero.py: "an on
machine is stopped first"); the test pins those to any, and says so."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.calrun import calwrites, caltrim
from host.cranklevel import rigengine
from host.contract import verbs
from host.served import realsession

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


def _probe_restore(monkeypatch):
    _stop_at_write(monkeypatch, calwrites, "store")  # calwrites.restore: the state check, then the store

    def fn(state):
        live = SimpleNamespace(session=SimpleNamespace(machine=_machine(state)))
        calwrites.restore(live, {"rev": 1, "expect_rev": 1})
    return fn


def _probe_current(monkeypatch):
    _stop_at_write(monkeypatch, calwrites._calib, "store_write")

    def fn(state):
        s = SimpleNamespace(calib=SimpleNamespace(rev=1), machine=_machine(state))
        eng = SimpleNamespace(s=s, m=_machine(state), lock=threading.Lock())
        calwrites.current(cast(Any, eng), [1000.0] * 6)
    return fn


def _probe_zero(monkeypatch):
    _stop_at_write(monkeypatch, calwrites.rezero, "rezero")  # _zero: the state check, then the rezero (both rigs)

    def fn(state):
        s = SimpleNamespace(calib=SimpleNamespace(rev=1), machine=_machine(state))
        calwrites._zero(s, [0], [0.0] * 6, 1, False, "manual", 0.0)
    return fn


def _probe_crank_trim(monkeypatch):
    _stop_at_write(monkeypatch, calwrites, "_save_zero")  # the crank rig's trim: on, and the rig's theta known (move_plan)

    def fn(state):
        s = SimpleNamespace(calib=SimpleNamespace(rev=1), geom=None)
        eng = SimpleNamespace(s=s, m=_machine(state), lock=threading.Lock(), c_deg=np.zeros(6), zero_deg=np.zeros(6),
                              run_live=lambda: False, ramp_deg=None)
        calwrites.trim(cast(Any, eng), 0, 1.0)
    return fn


def _probe_platform_trim(monkeypatch):
    _stop_at_write(monkeypatch, caltrim, "_post")  # the platform rig's trim: no machine state at all

    def fn(state):
        s = SimpleNamespace(calib=SimpleNamespace(rev=1), machine=_machine(state), runner=SimpleNamespace(lock=threading.Lock()),
                            host=SimpleNamespace(cal=None))
        caltrim.trim(SimpleNamespace(session=s), 0, 1.0)
    return fn


def _probe_require_on(monkeypatch):
    # stream, move (driving or dry) and the scripts take Session.require_on: the machine on, then the pose known
    def fn(state):
        fake = SimpleNamespace(machine=_machine(state), host=SimpleNamespace(lost=None))
        realsession.Session.require_on(cast(Any, fake))
    return fn


def _probe_run_mode(monkeypatch):
    # a run mode (stream, move, script): realcmd.mode -> live.session.require_on() (the machine on, the pose known)
    def fn(state):
        realsession.Session.require_on(cast(Any, SimpleNamespace(machine=_machine(state), host=SimpleNamespace(lost=None))))
    return fn


def _probe_idle(monkeypatch):
    # idle (realcmd.mode): no state check at all, so it is taken in every state
    def fn(state):
        return None
    return fn


def _probe_crank_stream(monkeypatch):
    # the crank rig's stream (rigengine.stream_target): no state check; the drives off hold no pose (c_deg None), a stopped one keeps it
    def fn(state):
        eng = SimpleNamespace(c_deg=None if state == "off" else np.zeros(6), zero_deg=np.zeros(6), ramp_deg=None, run_live=lambda: False)
        monkeypatch.setattr(rigengine, "to_crank", lambda *_a, **_k: (_ for _ in ()).throw(Reached()))
        rigengine.Engine.stream_target(cast(Any, eng), np.zeros(6))
    return fn


def _probe_crank_run(monkeypatch):
    # the crank rig's run (rigengine.start_run): on or stopped (a stopped one enables itself); then the run is made
    def fn(state):
        def make_run(*_a):
            raise Reached()
        monkeypatch.setattr(rigengine, "parse_start", lambda *_a: SimpleNamespace(peak=1.0))
        monkeypatch.setattr(rigengine, "size_run", lambda *_a: 1.0)
        eng = SimpleNamespace(m=SimpleNamespace(status=lambda: SimpleNamespace(state=state, q=np.zeros(6))), theta=lambda _r: np.zeros(6),
                              run_live=lambda: False, ramp_deg=None, make_run=make_run, run_seq=0)
        rigengine.Engine.start_run(cast(Any, eng), {})
    return fn


# (type, action, rig or None): the probe; None: the same probe on every rig. A rig-keyed probe names the rig it reads (platform, crank-level)
PROBES = {
    ("calrun", "restore", None): _probe_restore,
    ("calrun", "current", None): _probe_current,
    ("calrun", "zero.apply", None): _probe_zero,
    ("calrun", "vision.apply", None): _probe_zero,  # visionzero's Calibrate: calwrites._zero, both rigs (the row says off-or-stopped)
    ("calrun", "trim", "crank-level"): _probe_crank_trim,
    ("calrun", "trim", "platform"): _probe_platform_trim,
    ("stream", None, "platform"): _probe_require_on,
    ("stream", None, "crank-level"): _probe_crank_stream,
    ("move", None, None): _probe_require_on,
    ("script", None, "platform"): _probe_require_on,
    ("script", None, "crank-level"): _probe_crank_run,
    ("script", "pause", None): _probe_require_on,
    ("script", "resume", None): _probe_require_on,
}
# the states a probe models: the crank engine's fault tick is not probed (what it leaves in c_deg is the tick's own), so the two crank
# probes name on / off / stopped and the fault is a gap in the test, not a claim
PROBED_STATES = {("stream", None, "crank-level"): ("on", "off", "stopped"), ("script", None, "crank-level"): ("on", "off", "stopped")}
# the rows whose state is a condition of one step, not of the row: the row names the states it needs in its summary (the test pins them)
STEP_LEVEL = {("calrun", "record"): "h5 takes on or off only (host/calrun/calrecord.h5)"}
# the rows whose live state is a set the row fields cannot name (off, on, stopped: a fault refuses): the summary says so
NOT_EXPRESSIBLE = {("calrun", "board.record"): "fault refuses"}
# the mode row is the strictest of its values: a run mode needs on, idle takes any state (realcmd.mode), and the row cannot say per value.
# The page locks Idle while the machine is not on (as before); the host would take it. A known over-lock, reported for the user to veto.
MODE_VALUES = {"stream": _probe_run_mode, "move": _probe_run_mode, "script": _probe_run_mode, "idle": _probe_idle}
# the rows whose field is the host's own and not probed here: the state machine (frame.power_can) and the vision calibration's
# Calibrate and Follow, which stop an on machine themselves (camera/visionzero.py: "an on machine is stopped first and left stopped")
def _unprobed(v) -> bool:
    return v.type == "power" or (v.type, v.action) in {("calrun", "vision.follow")}


def _row(type_: str, action: str | None, rig: str | None = None) -> verbs.Verb:
    """The row (type, action): the first one, which a rig-keyed probe reads through power_for(rig)."""
    return next(v for v in verbs.rows() if v.key == (type_, action))


@pytest.mark.parametrize("key", sorted(PROBES, key=str))
def test_a_probed_row_names_the_states_the_host_accepts(monkeypatch, key):
    type_, action, rig = key
    row = _row(type_, action, rig)
    states = PROBED_STATES.get(key, STATES)
    accepted = {s for s in states if _accepted(PROBES[key](monkeypatch), s)}
    for r in ((rig,) if rig else ("platform", "crank-level")):
        assert row.power_for(r) == _classify(accepted), (key, r, sorted(accepted))


def test_the_mode_row_is_the_strictest_of_its_values(monkeypatch):
    for name, probe in MODE_VALUES.items():
        accepted = {s for s in STATES if _accepted(probe(monkeypatch), s)}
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
    named = {(t, a) for (t, a, _r) in PROBES} | {("mode", None)}  # (the mode row: test_the_mode_row_is_the_strictest_of_its_values)
    for v in verbs.rows():
        if v.power != "any" or v.crank_power is not None:
            assert (v.type, v.action) in named, f"{v.name}: power {v.power} not probed"


def test_the_step_level_and_the_inexpressible_rows_say_their_states_in_the_summary():
    rows = {(v.type, v.action): v for v in verbs.rows()}
    for key, text in {**STEP_LEVEL, **NOT_EXPRESSIBLE}.items():
        assert rows[key].power == "any", key
        assert text.split()[0] in rows[key].summary or text in rows[key].summary, f"{key}: the summary must say {text!r}"


def test_hello_publishes_the_state_need_per_rig():
    by = {(r["type"], r["action"]): r for r in verbs.hello_verbs("real", "crank-level")}
    assert by[("calrun", "trim")]["power"] == "on" and by[("calrun", "zero.apply")]["power"] == "off-or-stopped"
    assert by[("calrun", "current")]["power"] == "off" and by[("power", "enable")]["power"] == "any"
    assert by[("script", None)]["power"] == "on-or-stopped" and by[("stream", None)]["power"] == "on-or-stopped", "the crank rig's run and stream take a stopped machine"
    plat0 = {(r["type"], r["action"]): r for r in verbs.hello_verbs("real", "platform")}
    assert plat0[("script", None)]["power"] == "on" and plat0[("stream", None)]["power"] == "on"
    assert ("calrun", "current") not in {(r["type"], r["action"]) for r in verbs.hello_verbs("real", "platform")}, "the platform refuses current: no row"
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
    live = SimpleNamespace(spec=SimpleNamespace(kind=verbs.EMU), rig_kind=verbs.CRANK, absent=False, policy=verbs.policy_for(verbs.EMU),
                           lease=None, _out=said.append)
    verdict = realcmd.admit(cast(Any, live), {"type": "sim", "action": "timescale", "k": 1.0}, "#2 page")
    assert verdict is False
    assert said, "the lease refusal is said to its page"
    assert paused_asked == [], "a lease refusal never reaches the emulator's pause check"
