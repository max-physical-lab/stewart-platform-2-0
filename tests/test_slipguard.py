"""host/calrun/slipguard.py (#374): K rows in a row that put the same leg the camera's limit off its read (pixels fitted, beyond the row's σ) hold the
host, refuse Enable (the machine's flag) and mark the file's zeros unsafe, so the zero check (zerocheck.run) must pass again. One bad row,
a row whose pixels do not fit, a fast row within its own σ, or the legs taking turns do not trip it (12-05: leg 2 slipped 9-62° unseen)."""

from types import SimpleNamespace

import numpy as np
import pytest

from core.rig import rig_of
from kin.crank import ZERO
from host.cal.calstore import CalStore
from host.calrun import consistency, zerocheck
from host.calrun import slipguard as SG
from host.link.calmodel import TURN_DEG
from host.rules import zeros
from hwc.serve.machine.modes import Hold
from kin.crank import CrankIK
from space.scene import home_pose
from tests.calfixtures import GOOD
from tests.doubtrecorder import doubt_recorder
from tests.livestub import live_stub, session_stub

SLIP = [0.1, 0.0, 36.0, 0.2, -0.1, 0.0]


HOME = home_pose().tolist()
AT_PARK_CORRECT = [-0.4, 2.1, -14.5, 5.2, -1.0, 3.3]  # deg: right zeros read at the park pose (REAL 2026-12-22 07:47)


def _row(e, rms_px=0.8, sigma=0.0, ok=True, plate=None):
    return {"ok": ok, "e_deg": list(e), "rms_px": rms_px, "sigma_deg": sigma, "at": 1.0, "plate": plate}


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
        machine=SimpleNamespace(zeros_unverified=None),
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
    g.consume(_row(SLIP))
    assert len(live.held) == 1  # (already refused: held once)


@pytest.mark.parametrize(
    "rows",
    [
        [_row(SLIP), _row(SLIP), _row([0.0] * 6), _row(SLIP), _row(SLIP)],  # a good row between: the count starts again
        [_row(SLIP, rms_px=5.0)] * 5,  # the board's pixels do not fit: the row says nothing
        [_row(SLIP, sigma=9.0)] * 5,  # moving fast: 36° is within 3σ of the bound
        [_row(AT_PARK_CORRECT)] * 5,  # the camera's own error away from home
        [_row(SLIP, ok=False)] * 5,  # not judged
        [_row([0, 0, 0, 0, 20.0, 0]), _row([0, 0, 20.0, 0, 0, 0])] * 3,  # the legs take turns: no one leg K in a row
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
    doc = CalStore(live.path, fullsync=False).read()  # (#2047: the slipped leg is data in the file, not only words)
    assert doc["zeros"]["legs"] == [2] and "legs [2] slipped" in doc["zeros"]["reason"]


def _driven(live, mode):
    """The session's mode by name, and the host's: a hold, unless a run drives."""
    live.session.mode = mode
    live.session.host = SimpleNamespace(mode=SimpleNamespace() if mode == "run" else Hold(ZERO, label=mode))


def test_camera_alarm_invalidates_existing_doubt_proof_and_holds(live):
    m = doubt_recorder()
    m.zeros_unverified = "previous doubt"
    m.turns_proof.proven = True
    live.session.machine = m
    guard = SG.SlipGuard(live)
    for _ in range(SG.K):
        guard.consume(_row(SLIP))
    assert not m.turns_proof.proven
    assert "legs [2] slipped" in m.zeros_unverified
    assert len(live.held) == 1
    guard.consume(_row(SLIP))
    assert len(live.held) == 1


def test_every_judged_row_is_a_camera_look_of_the_consistency_verdict(live):
    """#1120: the verdict's age is the newest agreeing look. A judged row within the limit agrees, one over it does not (one row: no trip), and a row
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


@pytest.mark.parametrize(("e", "plate"), [(12.0, HOME), (17.0, None)])
def test_the_limit_is_half_a_turn_at_home_and_wider_elsewhere(live, e, plate):
    _driven(live, "run")
    g = SG.SlipGuard(live)
    for _ in range(SG.K):
        g.consume(_row([0, 0, e, 0, 0, 0], plate=plate))
    assert len(live.held) == 1 and "legs [2]" in live.held[0]


def test_a_row_exposed_before_a_new_zero_judges_nothing(live, monkeypatch):
    """REAL 2026-12-22 07:47:18: a row exposed before the home calibration arrived 10 ms after its write and doubted the new zeros."""
    now = [10.0]
    monkeypatch.setattr(SG.time, "monotonic", lambda: now[0])
    live.session.calib = SimpleNamespace(rev=5, turns=(0,) * 6, zero=(0.0,) * 6)
    g = SG.SlipGuard(live)
    assert g.current({"t_exp": 9.9})
    live.session.calib = SimpleNamespace(rev=6, turns=(0,) * 6, zero=(0.0, 0.0, 0.2, 0.0, 0.0, 0.0))
    now[0] = 20.0
    assert not g.current({"t_exp": 19.9})
    now[0] = 20.2
    assert g.current({"t_exp": 20.1})


def test_a_fine_trim_of_the_zero_keeps_the_rows(live, monkeypatch):
    monkeypatch.setattr(SG.time, "monotonic", lambda: 10.0)
    live.session.calib = SimpleNamespace(rev=5, turns=(0,) * 6, zero=(0.0,) * 6)
    g = SG.SlipGuard(live)
    assert g.current({"t_exp": 9.0})
    live.session.calib = SimpleNamespace(rev=6, turns=(0,) * 6, zero=(0.001,) * 6)
    assert g.current({"t_exp": 9.1})


def test_no_trip_while_a_zero_write_is_between_the_board_and_the_file(live):
    _driven(live, "run")
    CalStore(live.path, fullsync=False).update("host:rezero", "pending", lambda d: d.update({"pending": {"id": "x"}}))
    g = SG.SlipGuard(live)
    for _ in range(SG.K):
        g.consume(_row(SLIP))
    assert live.held == [] and live.session.machine.zeros_unverified is None
    CalStore(live.path, fullsync=False).update("host:rezero", "published", lambda d: d.pop("pending"))
    for _ in range(SG.K):
        g.consume(_row(SLIP))
    assert len(live.held) == 1


def test_the_page_is_told_the_slipped_leg_while_that_doubt_holds(live):
    _driven(live, "run")
    g = SG.SlipGuard(live)
    live.vision = SimpleNamespace(slip=g)
    assert zerocheck.doubted_legs(live) == []
    for _ in range(SG.K):
        g.consume(_row(SLIP))
    assert zerocheck.doubted_legs(live) == [2]
    live.session.machine.zeros_unverified = "the plate IMU disagrees"
    assert zerocheck.doubted_legs(live) == []


def test_a_whole_turn_the_park_pose_hides_is_seen_near_home(live):
    """The park pose's own error can take most of a wrong turn away (22.5° - 14.5°): there it reads like right zeros, near home it cannot."""
    wrong = [0.0, 0.0, TURN_DEG, 0.0, 0.0, 0.0]
    assert SG.over(_row([a + b for a, b in zip(wrong, AT_PARK_CORRECT, strict=True)])) == set()
    assert SG.over(_row(wrong, plate=HOME)) == {2}


def test_a_row_with_no_plate_pose_is_judged_where_its_cranks_put_the_plate():
    read = np.degrees(CrankIK(rig_of()).solve(home_pose()))
    e = [0.0, 0.0, 13.0, 0.0, 0.0, 0.0]
    assert SG.over({**_row(e), "read_deg": (read - e).tolist()}) == {2}  # (13° counts near home only)
    assert SG.over(_row(e)) == set()
