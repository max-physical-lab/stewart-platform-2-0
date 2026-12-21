"""The zeros check write path (host/calrun/zerocheck.py, split from tests/test_zerocheck.py by the module-size ratchet):
refusals while held, the write-match bound and still-age budget, epoch voiding during the still and during the write, and the
wake-window race with a recovery move. Helpers and constants are test_zerocheck's own, imported."""

import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.cal.calstore import CalStore
from host.calrun import calwrites, rezero, zerocheck
from host.rules import zeros
from space.scene import home_pose
from tests.calfixtures import check_vc
from tests.test_zerocheck import NEAR_HOME, OFF_HOME, OFF_HOME_CORRECT, OK_NEAR_HOME
from tests.zerofix import carrier, proof_intact, rezero_once, run_check, still_row, zeros_of


def test_a_check_while_held_on_is_refused_and_stops_nothing(tmp_path, monkeypatch):
    """#1690 review: no check stops or brakes a machine. Held `on` at rest near home, the check's write is refused (off or stopped, at write
    time), nothing is written, and the machine is left held exactly as it was — the operator stops it first."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        assert run_check(monkeypatch, s, still_row(s, OK_NEAR_HOME, NEAR_HOME, later_deg=0.0))[
            "ok"
        ]  # trusted at rest first
        zerocheck.owe(s, "legs slipped (test)")  # doubted again, as a slip doubts them
        for _ in range(100):  # (Enable waits for rest: the re-zero's settle may still be moving)
            try:
                s.drive_power("enable")
                break
            except Exception:  # (the platform is still moving: wait and Enable again)
                s.clock.sleep(0.1)
        for _ in range(100):  # (Enable lands on the runner: wait for the held state)
            if s.machine.status().state == "on":
                break
            s.clock.sleep(0.1)
        assert s.machine.status().state == "on"
        rev = CalStore(path).rev()
        out = run_check(monkeypatch, s, still_row(s, OK_NEAR_HOME, NEAR_HOME, later_deg=0.0))
        assert out["ok"] is False and "the machine is on" in out["msg"] and "nothing checked" in out["msg"]
        assert zeros_of(path).state == zeros.DOUBTED and CalStore(path).rev() == rev  # (nothing written)
        assert s.machine.zeros_unverified is not None
        assert s.machine.status().state == "on"  # (not settled: still held, untouched)
    finally:
        s.close()


def test_calwrites_refuses_while_on_without_naming_camera_kinds(tmp_path, monkeypatch):
    """#1690 review: calwrites.zero_from_truth names its kind (`camera`, `keep_fraction`, required keywords, never both) and refuses while `on`
    with no settling ask left: held, it writes nothing and stops nothing."""
    import pytest
    from host.base.refused import Refused
    from host.cal.calstore import origin_of

    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        assert run_check(monkeypatch, s, still_row(s, OK_NEAR_HOME, NEAR_HOME, later_deg=0.0))["ok"]
        zerocheck.owe(s, "legs slipped (test)")
        for _ in range(100):  # (Enable waits for rest: the re-zero's settle may still be moving)
            try:
                s.drive_power("enable")
                break
            except Exception:  # (the platform is still moving: wait and Enable again)
                s.clock.sleep(0.1)
        for _ in range(100):
            if s.machine.status().state == "on":
                break
            s.clock.sleep(0.1)
        assert s.machine.status().state == "on"
        truth = np.degrees(s.machine.status().q + s.calib.zero_error).tolist()
        rev = CalStore(path).rev()
        with pytest.raises(Refused, match="zero it off or stopped"):
            calwrites.zero_from_truth(
                s,
                list(range(6)),
                truth,
                s.calib.rev,
                10.0,
                origin_of("vision", verb="calrun.vision.apply"),
                camera=True,
                keep_fraction=False,
            )
        assert (
            s.machine.status().state == "on" and CalStore(path).rev() == rev
        )  # (refused: still held, nothing written)
        with pytest.raises(Refused, match="cannot keep the encoder's fraction"):
            calwrites.zero_from_truth(
                s,
                list(range(6)),
                truth,
                s.calib.rev,
                10.0,
                origin_of("vision", verb="calrun.vision.apply"),
                camera=True,
                keep_fraction=True,
            )
        assert s.machine.status().state == "on" and CalStore(path).rev() == rev
    finally:
        s.close()


def test_zero_from_truth_names_its_kind_or_it_is_not_called(tmp_path, monkeypatch):
    """The kind is required, not defaulted: omitting `camera`/`keep_fraction` does not write (TypeError before anything moves)."""
    import pytest

    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        before = CalStore(path).read()
        truth = np.degrees(s.machine.status().q + s.calib.zero_error).tolist()
        with pytest.raises(TypeError):
            calwrites.zero_from_truth(s, list(range(6)), truth, s.calib.rev, 10.0)  # type: ignore[call-arg]  # the kind keywords are omitted on purpose: the unnamed call is the behaviour under test
        after = CalStore(path).read()
        assert after["rev"] == before["rev"] and after["turns"] == before["turns"], "an unnamed zero wrote"
        assert np.allclose(after["zero"], before["zero"]), "an unnamed zero wrote the fraction"
    finally:
        s.close()


def test_motion_between_the_still_and_the_write_refuses_the_write(tmp_path, monkeypatch):
    """#1690 review (defence in depth): the still paired its reads at one pose; the drives now read another (leg 0 moved 5° since). The write
    is refused — a fraction (or a turn) measured at the still's pose is never written at another — and nothing is written."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        rev = CalStore(path).rev()
        out = run_check(monkeypatch, s, still_row(s, OK_NEAR_HOME, NEAR_HOME, later_deg=5.0))
        assert out["ok"] is False and "moved" in out["msg"] and "since the camera still" in out["msg"]
        assert zeros_of(path).state == zeros.DOUBTED and CalStore(path).rev() == rev
        assert s.machine.zeros_unverified is not None
    finally:
        s.close()


def test_an_off_home_still_whose_turns_already_match_proves_without_writing(tmp_path, monkeypatch):
    """#1690 review (refused-path churn): away from home the camera picks the whole turns the file already holds, so the check proves them in
    memory only: no ORIGIN, no rev bump, the fraction still the encoder's, the zeros still doubted. Repeated asks do not churn the store."""
    s, path = rezero_once(tmp_path, monkeypatch)
    carrier(s)
    try:
        rev = CalStore(path).rev()
        fraction = s.calib.zero_error.copy()
        out = run_check(monkeypatch, s, still_row(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=0.0))
        assert out["ok"] is True and out.get("wrote") is False and out["rev"] == rev
        assert "nothing written" in out["msg"] and "fraction is pending near home" in out["msg"]
        assert CalStore(path).rev() == rev and zeros_of(path).state == zeros.DOUBTED
        assert np.allclose(s.calib.zero_error, fraction, atol=1e-9)
        assert zeros.trust_of(s.machine) is zeros.ZeroTrust.WHOLE_TURNS
        out = run_check(monkeypatch, s, still_row(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=0.0))
        assert out["ok"] is True and CalStore(path).rev() == rev  # (the refused-path re-ask writes nothing either)
    finally:
        s.close()


def test_an_off_home_still_while_held_on_proves_nothing(tmp_path, monkeypatch):
    """#1690 review: the prove-only path is no exception to the held rule. Held `on`, an off-home still whose turns already match proves
    nothing (no in-memory proof either), writes nothing, and leaves the machine held untouched."""
    from host.base.refused import Refused

    s, path = rezero_once(tmp_path, monkeypatch)
    carrier(s)
    try:
        for _ in range(100):  # (Enable waits for rest: the re-zero's settle may still be moving)
            try:
                s.drive_power("enable")
                break
            except Refused:
                s.clock.sleep(0.1)
        for _ in range(100):
            if s.machine.status().state == "on":
                break
            s.clock.sleep(0.1)
        assert s.machine.status().state == "on"
        rev = CalStore(path).rev()
        out = run_check(monkeypatch, s, still_row(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=0.0))
        assert out["ok"] is False and "nothing checked" in out["msg"] and "the machine is on" in out["msg"]
        assert CalStore(path).rev() == rev and zeros.trust_of(s.machine) is not zeros.ZeroTrust.WHOLE_TURNS
        assert s.machine.status().state == "on"
    finally:
        s.close()


def test_an_end_during_the_still_voids_the_proof_but_not_the_turns_write(tmp_path, monkeypatch):
    """#1690 review (epoch): the epoch is read before the still; an end during it (here the proof ends inside the still) voids the proof. The
    turns write still lands, but the machine does not take WHOLE_TURNS from a stale still."""
    s, path = rezero_once(tmp_path, monkeypatch)
    carrier(s)
    try:
        turns = s.calib.turns
        row = still_row(s, [0.0, 0.0, 0.0, 0.0, 0.0, 22.5 - 4.4], OFF_HOME, later_deg=0.0)

        def still_then_end(_vc, label):
            zeros.end_turns_proven(s.machine)  # (a slip/coverage end while the still is taken)
            return row

        monkeypatch.setattr(zerocheck, "trusted_still", still_then_end)
        out = zerocheck.run(check_vc(s))
        assert out["ok"] is True and "proof voided" in out["msg"]
        assert s.calib.turns[5] == turns[5] + 1  # (the camera's whole turn was written)
        assert zeros.trust_of(s.machine) is zeros.ZeroTrust.UNCONFIRMED  # (but nothing was proven from that still)
    finally:
        s.close()


def test_a_check_that_wakes_behind_a_recovery_move_ends_no_proof_and_takes_no_still(tmp_path, monkeypatch):
    """#1690 round 3 (wake-window race): the check was queued while the machine was off; by the time the vision thread wakes it, a recovery
    move_home (admitted under the whole-turns proof) is installed and the machine is on. Ending the proof at the check's start would void the
    move's epoch and the watchdog would hold the machine mid-move. The check refuses before ending anything: no still, no write, the proof and
    its epoch untouched — first with the recovery mode installed while still off, then held on."""
    s, path = rezero_once(tmp_path, monkeypatch)
    carrier(s)
    try:
        # (prove the turns: WHOLE_TURNS, the state a recovery move_home is admitted under)
        out = run_check(monkeypatch, s, still_row(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=0.0))
        assert out["ok"] is True and zeros.trust_of(s.machine) is zeros.ZeroTrust.WHOLE_TURNS
        epoch = zeros.turns_epoch(s.machine)
        rev = CalStore(path).rev()
        calls: list = []
        row = still_row(s, OFF_HOME_CORRECT, OFF_HOME, later_deg=0.0)

        def recording_still(_vc, label):
            calls.append(label)
            return row

        monkeypatch.setattr(zerocheck, "trusted_still", recording_still)
        # (the wake window: a recovery Go is installed, bound to the proof epoch, the machine not yet read as on)
        host = cast(Any, s.host)  # (the stub mode is no Host mode type: the install is the behaviour under test)
        installed = host.mode
        host.mode = SimpleNamespace(recovery_epoch=epoch, frame=None, label="move", pose=lambda t, h: home_pose())
        try:
            out = zerocheck.run(check_vc(s))
        finally:
            host.mode = installed
        assert out["ok"] is False and "nothing checked" in out["msg"] and "proof is untouched" in out["msg"]
        assert calls == [] and proof_intact(s, epoch) and CalStore(path).rev() == rev
        # (and held on, the plain form of the same race)
        for _ in range(100):  # (Enable waits for rest: the re-zero's settle may still be moving)
            try:
                s.drive_power("enable")
                break
            except Exception:  # (the platform is still moving: wait and Enable again)
                s.clock.sleep(0.1)
        for _ in range(100):
            if s.machine.status().state == "on":
                break
            s.clock.sleep(0.1)
        assert s.machine.status().state == "on"
        out = zerocheck.run(check_vc(s))
        assert out["ok"] is False and "nothing checked" in out["msg"]
        assert calls == [] and proof_intact(s, epoch) and CalStore(path).rev() == rev
        assert s.machine.status().state == "on"  # (not stopped, not braked: the move keeps its machine)
    finally:
        s.close()


@pytest.mark.parametrize("later_deg, written", [(0.24, True), (0.26, False)])
def test_the_write_match_bound_is_a_quarter_degree_on_both_sides(tmp_path, monkeypatch, later_deg, written):
    """#1690 round 3: WRITE_MATCH_DEG itself is pinned, not only its distant points. The drives read leg 0 `later_deg` from the still's
    paired read: just inside 0.25° the fraction is written (and trusted near home); just outside the write refuses and nothing is written.
    (Mutating the constant to 2.0 made the outside case pass before this test existed.)"""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        rev = CalStore(path).rev()
        out = run_check(monkeypatch, s, still_row(s, OK_NEAR_HOME, NEAR_HOME, later_deg=later_deg))
        if written:
            assert out["ok"] is True and zeros_of(path).state == zeros.TRUSTED
        else:
            assert out["ok"] is False and "moved" in out["msg"] and "since the camera still" in out["msg"]
            assert zeros_of(path).state == zeros.DOUBTED and CalStore(path).rev() == rev
            assert s.machine.zeros_unverified is not None
    finally:
        s.close()


def test_an_end_during_the_write_voids_the_proof_but_not_the_turns_write(tmp_path, monkeypatch):
    """#1690 round 3 (write-path epoch): the proof is taken against the epoch captured before the write (rezero compares it at its round,
    and publishes the epoch its own ends left). An end during the write's staging — after the still, before ORIGIN — voids the proof: the
    turns are still written, but the machine does not take WHOLE_TURNS from a check an external end crossed. (Proving with a fresh epoch
    read after the write forgave exactly this end.)"""
    s, path = rezero_once(tmp_path, monkeypatch)
    carrier(s)
    try:
        turns = s.calib.turns
        row = still_row(s, [0.0, 0.0, 0.0, 0.0, 0.0, 22.5 - 4.4], OFF_HOME, later_deg=0.0)
        real_still = rezero.still

        def still_then_end(session, seconds=0.3):
            zeros.end_turns_proven(s.machine)  # (an external end while the write stages, after the camera still)
            return real_still(session, seconds)

        monkeypatch.setattr(rezero, "still", still_then_end)
        out = run_check(monkeypatch, s, row)
        assert out["ok"] is True and "proof voided" in out["msg"] and "unproven" in out["msg"]
        assert s.calib.turns[5] == turns[5] + 1  # (the camera's whole turn was written)
        assert zeros.trust_of(s.machine) is zeros.ZeroTrust.UNCONFIRMED  # (but nothing was proven across the end)
    finally:
        s.close()


def test_a_still_older_than_the_write_latency_budget_writes_nothing(tmp_path, monkeypatch):
    """#1690 round 3: WRITE_MATCH_DEG assumes a still-to-write latency budget — (0.25 − 0.05)° at the held creep of 0.026°/s is ≈7.7 s
    (rezero.STILL_WRITE_MAX_S). A still older than the budget refuses the write (its reads may have crept past the match unseen); the same
    still inside the budget writes. Age is measured from the still row's own time, never silently passed."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        rev = CalStore(path).rev()
        stale = still_row(s, OK_NEAR_HOME, NEAR_HOME, later_deg=0.0)
        stale["at"] = time.time() - (rezero.STILL_WRITE_MAX_S + 5.0)
        out = run_check(monkeypatch, s, stale)
        assert out["ok"] is False and "old" in out["msg"] and "measure again" in out["msg"]
        assert zeros_of(path).state == zeros.DOUBTED and CalStore(path).rev() == rev
        fresh = still_row(s, OK_NEAR_HOME, NEAR_HOME, later_deg=0.0)
        fresh["at"] = time.time() - (rezero.STILL_WRITE_MAX_S - 2.0)
        out = run_check(monkeypatch, s, fresh)
        assert out["ok"] is True and zeros_of(path).state == zeros.TRUSTED
    finally:
        s.close()
