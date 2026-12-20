"""host/calrun/slipguard.py (#374): K rows in a row that put the same leg SAFE_DEG off its read (pixels fitted, beyond the row's σ) hold the
host, refuse Enable (the machine's flag) and mark the file's zeros unsafe, so the zero check (zerocheck.run) must pass again. One bad row,
a row whose pixels do not fit, a fast row within its own σ, or the legs taking turns do not trip it (12-05: leg 2 slipped 9-62° unseen)."""

import threading
from types import SimpleNamespace

import pytest

from host.cal.calstore import CalStore
from host.calrun import consistency, zerocheck
from host.calrun import slipguard as SG
from host.rules import zeros
from host.session.basicmodes import Hold
from tests.calfixtures import GOOD
from tests.doubtrecorder import doubt_recorder
from tests.livestub import live_stub, session_stub

SLIP = [0.1, 0.0, 36.0, 0.2, -0.1, 0.0]


def _row(e, rms_px=0.8, sigma=0.0, ok=True):
    return {"ok": ok, "e_deg": list(e), "rms_px": rms_px, "sigma_deg": sigma, "at": 1.0}


@pytest.fixture
def live(tmp_path):
    path = tmp_path / "calibration.json"
    CalStore(path, fullsync=False).update("host:save", "seed", lambda d: d.update(GOOD), create=True)
    CalStore(path, fullsync=False).update(
        zerocheck.ACTOR,
        "re-zeroed",
        lambda d: d.update({"zeros": zeros.Zeros(zeros.DOUBTED, reason="re-zeroed", rev=5).to_doc()}),
    )
    held = []
    # (no calibration in memory: adopt_rev skips it; the guard's write is the file's)
    session = session_stub(
        machine=SimpleNamespace(zeros_unverified=None, zeros_injected=None),
        calib_path=str(path),
        calib=SimpleNamespace(rev=None),
    )
    live = live_stub(
        session=session, hold=held.append
    )  # (the hub's own fields: its consistency verdict the guard reports to)
    live.held, live.path = held, path
    return live


def test_k_rows_of_one_leg_hold_refuse_and_mark_the_file(live):
    _driven(live, "run")  # (while it drives, the camera's word stands: no gravity window)
    g = SG.SlipGuard(live)
    for _ in range(SG.K - 1):
        g.consume(_row(SLIP))
    assert live.held == [] and live.session.machine.zeros_unverified is None
    g.consume(_row(SLIP))
    assert len(live.held) == 1 and "legs [2]" in live.held[0]
    assert "legs [2] slipped" in live.session.machine.zeros_unverified
    z = CalStore(live.path).read()["zeros"]
    assert (
        (z["state"], z["rev"]) == ("doubted", 5)
        and "legs [2] slipped" in z["reason"]
        and zerocheck.flags(z) is not None
    )  # (a restart refuses too)
    assert g.unwritten is False  # (the file's marker was written: no slip_marker_not_written)
    g.consume(_row(SLIP))
    assert len(live.held) == 1  # (already refused: held once)


@pytest.mark.parametrize(
    "rows",
    [
        [_row(SLIP), _row(SLIP), _row([0.0] * 6), _row(SLIP), _row(SLIP)],  # a good row between: the count starts again
        [_row(SLIP, rms_px=5.0)] * 5,  # the board's pixels do not fit: the row says nothing
        [_row(SLIP, sigma=9.0)] * 5,  # moving fast: 36° is within 3σ of the 11.25° bound
        [_row(SLIP, ok=False)] * 5,  # not judged
        [_row([0, 0, 0, 0, 12.0, 0]), _row([0, 0, 12.0, 0, 0, 0])] * 3,  # the legs take turns: no one leg K in a row
    ],
)
def test_rows_that_do_not_show_one_slipped_leg_do_not_trip(live, rows):
    g = SG.SlipGuard(live)
    for r in rows:
        g.consume(r)
    assert live.held == [] and live.session.machine.zeros_unverified is None


def test_no_session_no_trip(live):
    live.session = None
    g = SG.SlipGuard(live)
    for _ in range(SG.K):
        g.consume(_row(SLIP))
    assert live.held == []


def test_the_zero_checks_clear_takes_the_guards_lock_and_keeps_a_trip_made_meanwhile(live):
    """#374 review r3: zerocheck.run clears the refusal it saw (`before`) through clear_if, under the lock a trip sets it under: a trip that
    lands while the clear waits is never wiped; with no trip, the clear happens."""
    g, m = SG.SlipGuard(live), live.session.machine
    m.zeros_unverified = "re-zeroed"
    with g.lock:  # (a trip mid-way: it holds the lock and sets the flag)
        cleared = []
        t = threading.Thread(target=lambda: cleared.append(g.clear_if(m, "re-zeroed")))
        t.start()
        t.join(0.2)
        assert t.is_alive()  # (the clear waits for the lock)
        m.zeros_unverified = "legs [2] slipped (test)"
    t.join(2.0)
    assert cleared == [False] and m.zeros_unverified == "legs [2] slipped (test)"
    m.zeros_unverified = "re-zeroed"
    assert g.clear_if(m, "re-zeroed") and m.zeros_unverified is None


def test_a_slip_trip_ends_the_turns_proven_state_before_it_doubts_the_zeros(live):
    """Review #1030: a proof taken before the trip is void, so the state ends before the trip's doubt is written (slipguard consume). Mutant: the
    end after the write, or none."""
    m = doubt_recorder()
    live.session.machine = m
    _driven(live, "run")
    g = SG.SlipGuard(live)
    for _ in range(SG.K):
        g.consume(_row(SLIP))
    assert m.zeros_unverified is not None and "legs [2] slipped" in m.zeros_unverified
    assert m.doubts_seen == [False]


def _driven(live, mode):
    """The session's mode by name, and the host's: a hold, unless a run drives."""
    live.session.mode = mode
    live.session.host = SimpleNamespace(mode=SimpleNamespace() if mode == "run" else Hold(label=mode))


def test_camera_alarm_invalidates_existing_doubt_proof_and_holds(live):
    m = doubt_recorder()
    m.zeros_unverified = "previous doubt"
    m.turns_proven = True
    live.session.machine = m
    guard = SG.SlipGuard(live)
    for _ in range(SG.K):
        guard.consume(_row(SLIP))
    assert not m.turns_proven
    assert "legs [2] slipped" in m.zeros_unverified
    assert len(live.held) == 1
    guard.consume(_row(SLIP))
    assert len(live.held) == 1


def test_every_judged_row_is_a_camera_look_of_the_consistency_verdict(live):
    """#1120: the verdict's age is the newest agreeing look. A judged row within SAFE_DEG agrees, one over it does not (one row: no trip), and a row
    whose pixels do not fit judged nothing and is no look."""
    _driven(live, "run")
    g, view = SG.SlipGuard(live), lambda: live.consistency.view(live.session.machine)
    g.consume(_row([0.0] * 6, rms_px=5.0))
    assert view()["by"] == {} and view()["age_s"] is None and not view()["fresh"]
    g.consume(_row([0.0] * 6))
    assert view()["by"][consistency.CAMERA]["agreed"] and view()["fresh"] and view()["consistent"]
    g.consume(_row(SLIP))
    assert not view()["by"][consistency.CAMERA]["agreed"] and live.held == []
    assert view()["fresh"]  # (the agreeing look before it is still the newest agreeing one)
    g.consume(_row(SLIP))
    g.consume(_row(SLIP))
    assert not view()["consistent"] and not view()["fresh"]  # (the trip: the zeros doubted)
