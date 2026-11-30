"""host/powerrules.py: one rule set for power on sim, emu and real, both rigs (04 §7.2). Pure and fast."""

import itertools

import numpy as np
import pytest

from host import powerrules as R
from host.fwpower import Power
from host.powerrules import Ctx, View
from host.wiremsg import QOK_ALL, STATES

KINDS, RIGS = ("sim", "emu", "real"), (R.PLATFORM, R.CRANK)
GOOD = View("on", ("on",) * 6, False, QOK_ALL, None, None, 0.01, 0.0, True, None)


def v(**kw) -> View:
    base = dict(GOOD.__dict__)
    base.update(kw)
    return View(**base)


def code(action, view, kind="real", rig=R.PLATFORM, **kw) -> str:
    return R.verdict(action, view, Ctx(kind, rig, **kw)).code


def test_stop_is_never_refused_here():
    for kind, rig, st in itertools.product(KINDS, RIGS, (*STATES, "unknown")):
        bad = v(state=st, link_lost="x", pose_lost="y", qok=0, reads_age=None, host_dead="z", cranks_known=False)
        assert R.verdict("stop", bad, Ctx(kind, rig)).ok
        assert R.can_all(bad, Ctx(kind, rig))["stop"]["ok"]


def test_each_rule_has_its_code():
    assert code("jump", GOOD) == "unknown_action"
    assert code("enable", v(state="off"), force=True) == "force_release_only"
    assert code("reboot", v(state="off"), kind="sim", leg=1) == "not_on_kind"
    assert code("enable", v(state="off", host_dead="boom")) == "host_dead"
    assert code("enable", GOOD) == "state_not_allowed"
    assert code("enable", v(state="off", drives=("tripped",) + ("off",) * 5)) == "tripped"
    assert code("enable", v(state="off", pose_lost="folded")) == "pose_unknown"
    assert code("enable", v(state="off", qok=0x3E)) == "qok_bad"
    assert code("release", v(link_lost="no status")) == "pose_unknown"
    assert code("release", v(qok=0x1F)) == "qok_bad"
    assert code("release", v(reads_age=None)) == "reads_none"
    assert code("release", v(reads_age=0.3)) == "reads_stale"
    assert code("release", v(tilt=7.0)) == "tilted"
    assert code("release", GOOD) == "ok"
    assert code("clear", v(state="fault")) == "not_clearable"
    assert code("clear", v(state="fault", clearable=True)) == "ok"
    assert code("reboot", v(state="off")) == "needs_leg"
    assert code("reboot", v(state="off"), leg=6) == "needs_leg"
    assert code("reboot", v(state="off"), leg=2) == "ok"


def test_force_overrides_the_release_guard_only():
    bad = v(link_lost="x", qok=0, reads_age=None, tilt=30.0)
    assert R.verdict("release", bad, Ctx("real", force=True)).ok
    assert code("release", v(state="off"), force=True) == "state_not_allowed"  # (not the state rule)


def test_legs_rig_skips_pose_and_tilt_only():
    for kind in ("emu", "real"):
        assert code("enable", v(state="off", pose_lost="no pose"), kind, R.CRANK) == "ok"
        assert code("release", v(pose_lost="no pose", tilt=30.0), kind, R.CRANK) == "ok"
        assert code("release", v(cranks_known=False), kind, R.CRANK) == "pose_unknown"
        assert code("release", v(link_lost="x"), kind, R.CRANK) == "pose_unknown"
        assert code("enable", v(state="off", qok=0x3E), kind, R.CRANK) == "qok_bad"
        assert code("release", v(reads_age=0.5), kind, R.CRANK) == "reads_stale"
        assert code("enable", v(state="off", host_dead="x"), kind, R.CRANK) == "host_dead"


def test_one_view_one_code_on_sim_and_emu_but_the_kind_codes():
    views = [GOOD, v(state="off"), v(tilt=9.0), v(reads_age=None), v(reads_age=1.0), v(pose_lost="p"), v(qok=1),
             v(state="fault", clearable=True), v(state="stopped")]
    kind_only = {"not_on_kind", "qok_bad"}
    for view, a in itertools.product(views, ("enable", "release", "clear", "reboot", "stop")):
        s, e = code(a, view, "sim", leg=0), code(a, view, "emu", leg=0)
        assert s == e or kind_only & {s, e}, (a, view, s, e)


def test_messages_keep_the_substrings_the_old_tests_match():
    def msg(a, view, **kw):
        return R.verdict(a, view, Ctx("real", **kw)).message
    assert "encoders give no pose" in msg("release", v(reads_age=None))
    assert "ms old" in msg("release", v(reads_age=1.0))
    assert "tilted" in msg("release", v(tilt=9.0))
    lost = msg("release", v(link_lost="no status for 80 ms"))
    assert "pose is unknown" in lost and "no status for 80 ms" in lost
    assert "not while the pose is unknown" in msg("enable", v(state="off", pose_lost="folded"))
    assert "force overrides the release guard only" in msg("stop", GOOD, force=True)
    assert "not while" in msg("enable", GOOD)
    assert "needs a leg 0-5" in msg("reboot", v(state="off"))
    with pytest.raises(ValueError, match="tilted") as e:
        R.check("release", v(tilt=9.0), Ctx("real"))
    assert e.value.code == "tilted"  # pyright: ignore[reportAttributeAccessIssue]  (Refused carries it)
    assert set(R.WORDS) >= {c for c in (code(a, w, k, leg=0) for a in ("enable", "release", "clear", "reboot") for k in KINDS
                                        for w in (v(state="off"), v(tilt=9.0), GOOD)) if c != "ok"}


def test_reboot_legs_follow_the_c_rule():
    # fw_power.c fw_reboot: off or fault, the leg's qok bit 0, its drive off and not enabled; nothing else
    view = v(state="fault", qok=0b111011, drives=("on", "off", "off", "off", "off", "off"))
    assert R.reboot_legs(view) == [2]
    assert R.reboot_legs(v(state="off", qok=0b111110, drives=("on",) + ("off",) * 5)) == []  # leg 0 held
    assert R.reboot_legs(v(state="on", qok=0)) == []
    can = R.can_all(view, Ctx("real"))["reboot"]
    assert can["ok"] and can["legs"] == [2]
    can = R.can_all(v(state="off", drives=("off",) * 6), Ctx("real"))["reboot"]
    assert not can["ok"] and can["code"] == "nothing_to_reboot" and can["legs"] == []
    assert R.can_all(view, Ctx("sim"))["reboot"]["code"] == "not_on_kind"


class _Fw(Power):  # host/fwpower.py's power(), every condition but the state favourable: at rest, none tripped, all enabled, booted
    def __init__(self, state):  # (no FwBase.__init__: only what _power reads)
        self.state, self.REST, self.SETTLE, self.CLEAR_WAIT = state, 1.0, 0.0, 0.0
        self.p = type("P", (), {"t": 0.0, "drives": [None] * 6, "n": 6})()  # pyright: ignore[reportAttributeAccessIssue]  (a stub of the plant: _power reads t, drives, n)
        self.drives, self.qd, self.enabled, self.booted = ["on"] * 6, np.zeros(6), np.ones(6, bool), set(range(6))
        self.q, self.c, self.N, self.braked, self.fault, self.trip_only = np.zeros(6), np.zeros(6), 1.0, False, None, False

    def _tx(self, *a): pass
    def _expect(self, *a): pass
    def _at(self, *a): pass
    def _f5_all(self): pass
    def _rewake(self): pass


def test_state_sets_match_the_python_firmware_model():
    for state, action in itertools.product(STATES, ("enable", "release", "clear")):
        try:
            _Fw(state)._power(action)
            said = None
        except ValueError as e:
            said = str(e)
        fw_not_while = said is not None and "not while" in said
        ours = R.verdict(action, v(state=state, clearable=True), Ctx("sim"))
        assert (not ours.ok and ours.code == "state_not_allowed") == fw_not_while, (state, action, said, ours)


def test_power_can_matches_check():
    """frame.power_can (host/hostframe.py) is null exactly where the verdict is ok, else its code; reboot names its legs."""
    import random

    from host import hostframe

    rng = random.Random(4)
    for _ in range(200):
        v = R.View(rng.choice(["off", "on", "stopped", "fault", "booting", "unknown"]),
                    tuple(rng.choice(["on", "off", "stopped"]) for _ in range(6)), rng.random() < 0.3, rng.choice([0x3F, 0x3E, 0x1F]),
                    rng.choice([None, "lost"]), rng.choice([None, "pose lost"]), rng.choice([None, 0.01, 0.4]), rng.choice([None, 1.0, 7.0]),
                    rng.random() < 0.8, None)
        c = R.Ctx(rng.choice(["sim", "emu", "real"]), rng.choice(["platform", "crank-level"]))
        enc = hostframe.power_can(R.can_all(v, c))
        for a in ("enable", "release", "clear"):
            r = R.verdict(a, v, c)
            assert (enc[a] is None) == r.ok and (r.ok or enc[a] == r.code), (a, v, c)
        assert enc["stop"] is None and (enc["reboot"] is None or isinstance(enc["reboot"], (dict, str)))
        if isinstance(enc["reboot"], dict):
            assert enc["reboot"]["legs"] == R.reboot_legs(v) != []


def test_release_guard_is_the_forceable_set():
    """RELEASE_GUARD (hello.powerForceable: the page's Force… reads it) is exactly the release refusals `force` overrides, each with HINT;
    reads_none among them (the page once copied the set by hand and lost it)."""
    seen = set()
    for kind, rig, link, pose, qok, age, tilt in itertools.product(KINDS, RIGS, (None, "x"), (None, "y"), (QOK_ALL, 0x1F),
                                                                   (None, 0.01, 0.3), (None, 0.0, 7.0)):
        view, c = v(link_lost=link, pose_lost=pose, qok=qok, reads_age=age, tilt=tilt), Ctx(kind, rig)
        r = R.verdict("release", view, c)
        if r.ok:
            continue
        assert (r.code in R.RELEASE_GUARD) == (r.hint == R.HINT) == R.forceable(r), r
        assert R.can_all(view, c)["release"]["forceable"] is R.forceable(r)
        assert R.verdict("release", view, Ctx(kind, rig, force=True)).ok, r  # forceable: force takes it
        seen.add(r.code)
    assert seen == R.RELEASE_GUARD and "reads_none" in seen
    assert not R.forceable(R.verdict("release", v(state="off"), Ctx("real"))) and R.can_all(GOOD, Ctx("real"))["release"]["forceable"] is False


def test_a_continuity_hold_is_drawn_before_enable_is_pressed():
    from host.powerrules import Ctx, View, can_all

    v = View("off", ("off",) * 6, held="cal_pending: continuity leg 4 k=+1 Δ=22.5°")
    got = can_all(v, Ctx("real"))["enable"]
    assert not got["ok"] and got["code"] == "cal_pending" and "leg 4" in got["message"]
    assert can_all(View("off", ("off",) * 6), Ctx("real"))["enable"]["ok"]
