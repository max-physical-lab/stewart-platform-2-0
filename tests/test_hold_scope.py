"""A hold's scope (hwc.serve.control.holdrecord.Hold.scope, hwc SCOPES): a `motion` hold admits its connections the motion, observe and routine verbs and
refuses power off, flash, calibration, zero, restore and inject, and the verb table is the one place that says which is which."""

from host.session.holding import HOLDS as holding
from hwc.serve.control import holdrecord
import json

import pytest

from hwc.serve.verbtable import CODE
from host.contract.verbtable import VERBS as verbs


# what the table refuses a `motion` hold (what the hub's refusal says is outside it); every other row of the table is admitted
REFUSED = {
    "power.release",
    "power.motor",
    "power.reboot",
    "power.inject",
    "fw.log",
    "fw.settle",
    "esp.send",
    "esp.flash",
    "fan.set",
    "cal.vision.live",
    "cal.vision.measure",
    "cal.vision.still",
    "calrun.vision.check",
    "calrun.vision.apply",
    "calrun.recalibrate",
    "calrun.dismiss",
    "calrun.fit",
    "calrun.lens.record",
    "calrun.restore",
    "calrun.current",
    "calrun.adopt",
    "calrun.tilt.watch",
}


def hold(scope: str) -> holdrecord.Hold:
    return holdrecord.Hold("h", "me", "a trial", 0.0, 99.0, 0.0, scope=scope)


def test_under_a_motion_scope_every_verb_of_the_table_is_admitted_or_refused_as_the_table_says():
    out = {v.name for v in verbs.rows() if holding.scope_refusal(hold("motion"), v)}
    assert out == REFUSED, (sorted(out - REFUSED), sorted(REFUSED - out))
    assert {v.name for v in verbs.rows() if v.scope == "bench"} == REFUSED  # (the refusal and the row say the same)
    assert all(holding.scope_refusal(hold("bench"), v) is None for v in verbs.rows())  # (a full hold admits all)


def test_what_a_trial_does_is_admitted_and_a_stop_or_a_read_never_refused():
    motion = {
        "mode",
        "target",
        "stream",
        "move",
        "park",
        "script",
        "routines",
        "runs",
        "rec",
        "readiness",
        "claim",
        "hold",
        "stopScript",
    }
    for v in verbs.rows():
        if v.type in motion or v.observe or v.data or v.stop:
            assert holding.scope_refusal(hold("motion"), v) is None, (
                v.name
            )  # (a read states no scope: every hold admits it)
    assert {"power.enable", "power.clear", "power.stop", "light.set", "calrun.job.stop"} <= {
        v.name for v in verbs.rows() if v.scope == "motion"
    }


def test_a_refusal_names_the_scope_the_verb_and_the_way_out():
    why = holding.scope_refusal(hold("motion"), verbs.find({"type": "power", "action": "release"}))
    assert why and why.startswith("outside_scope: power.release") and "`motion`" in why and "`bench`" in why
    assert CODE.match(why)  # (a stable code the client reads as a result, not a crash)
    assert (
        holding.scope_refusal(hold("motion"), None) is None
    )  # (a message with no row is the admit's business, not the scope's)


def test_a_scope_is_one_of_the_table_and_a_narrow_hold_is_never_widened_by_its_own_connections(tmp_path):
    path = tmp_path / holdrecord.FILE
    with pytest.raises(ValueError, match="scope"):
        holding.take(path, "a", "me", "w", scope="everything")
    assert holding.take(path, "a", "me", "w", scope="motion").scope == "motion"
    assert holding.take(path, "a", "me", "w", scope="motion").since  # its own again, the same scope: renewed
    with pytest.raises(holdrecord.Held, match="cannot become bench"):
        holding.take(path, "a", "me", "w")  # (the default, a full hold: a connection under the id asked for more)
    kept = holding.read(path)
    assert kept is not None and kept.scope == "motion"
    assert kept.public(1.0)["scope"] == "motion"  # (everybody may see it, as the who and why)


def test_a_record_without_a_scope_is_a_full_hold_and_check_refuses_a_narrow_one_for_what_needs_the_bench(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setenv(holding.env, "a")
    path = holding.record_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {"id": "a", "who": "w", "why": "y", "since": 0, "expires": 9e18, "used": 9e18, "boot": holding.boot_id()}
        )
    )  # (written before scopes existed)
    old = holding.read(path)
    assert old is not None and old.scope == "bench" and holding.main("holding", ["check"]) == 0
    holding.release(path)
    holding.take(path, "a", "me", "trial", scope="motion")
    assert (
        holding.main("holding", ["check"]) == holdrecord.REFUSED
    )  # (a flash tool needs the bench, and this holder has the motion only)
    assert "outside_scope" in capsys.readouterr().err
