"""host/served/realturn.py with no camera (#907): the plate IMU picks the ambiguous legs' whole turns, its gates hold, and the zero check is owed."""

import math
from types import SimpleNamespace

import numpy as np
import pytest

from core.rig import rig_of
from host.calrun import imuturn, restwindow, zerocheck
from host.link.calmodel import TURN
from host.safety import continuity as c
from host.served import realturn
from kin.crank import CrankIK

FRAME: c.Frame = {"sign": [1] * 6, "turns": [0] * 6, "cal_rev": 1}
ZERO = np.radians([-3.42, 10.70, -4.39, -8.98, 4.95, 3.08])  # REAL, calibration rev 2007
TRUE = np.radians([-0.29, -6.67, -4.871, 21.151, -16.681, 4.655])  # G474 frame: REAL's rest after the release of 12-13 (#907)
EYE = np.eye(3)


@pytest.fixture(scope="module")
def ik():
    return CrankIK(rig_of())


def session(tmp_path, ik, monkeypatch, refs: dict[int, float]):
    """A waiting session with no camera: the legs of `refs` give no read and were last written at `refs` (deg); the plate stands at TRUE."""
    reads, last = TRUE.copy(), TRUE.copy()
    for leg, deg in refs.items():
        reads[leg], last[leg] = math.nan, math.radians(deg)
    path = str(tmp_path / "last_pose.json")
    c.seed_last_pose(path, list(last), FRAME, 1, 0.0, qok=0x3F)
    calls: list = []
    f = imuturn.vertical(ik, TRUE + ZERO, EYE)
    windows: list = []
    monkeypatch.setattr(restwindow, "gravity_window", lambda s, st: windows.append(1) or (EYE, np.asarray(st.q), f))
    monkeypatch.setattr(zerocheck, "owe", lambda s, why: calls.append("owe"))
    s = SimpleNamespace(
        machine=SimpleNamespace(
            status=lambda: SimpleNamespace(q=list(reads), back=()), health=lambda: [], config_ref=lambda refs: calls.append(("config", refs))
        ),
        keeper=SimpleNamespace(path=path, frame=lambda: FRAME),
        calib=SimpleNamespace(zero_error=ZERO),
        host=SimpleNamespace(t=0.0, ik=ik, camera=SimpleNamespace(fresh=lambda t: None, age=lambda t: None)),
        log=SimpleNamespace(add=lambda *a, **k: None),
    )
    delta = {leg: _delta(TRUE[leg], math.radians(deg)) for leg, deg in refs.items()}
    return s, delta, calls, windows


def _delta(true: float, ref: float) -> float:
    """The G474's Δ: the residue (true mod one turn) placed nearest the reference, less the reference."""
    return (true - ref + TURN / 2) % TURN - TURN / 2


def test_with_no_camera_the_imu_picks_the_turn_and_owes_the_zero_check_before_the_config(tmp_path, ik, monkeypatch):
    ref = math.degrees(TRUE[0]) - 15.0  # past half a turn: the G474's own nearest candidate is a turn low
    s, delta, calls, _ = session(tmp_path, ik, monkeypatch, {0: ref})
    turns = realturn.Turns()
    picks = realturn.decide(s, turns, delta, [0], 10.0)
    assert picks[0].by == "imu" and picks[0].q_ref == pytest.approx(TRUE[0], abs=1e-9)
    assert realturn.send(s, turns, picks, 10.0) == [0]
    assert calls[0] == "owe" and calls[1][0] == "config"


def test_two_legs_gravity_cannot_tell_apart_are_refused_and_asked_once_per_pose(tmp_path, ik, monkeypatch):
    """REAL 12-13: legs 0 and 1 both a turn off the same way lean the plate only 1.38° (under APART_DEG)."""
    s, delta, calls, windows = session(tmp_path, ik, monkeypatch, {0: -8.887, 1: 1.529})
    events: list = []
    s.log = SimpleNamespace(add=lambda kind, **k: events.append((kind, k)))
    turns = realturn.Turns()
    for now in (10.0, 20.0):
        picks = realturn.decide(s, turns, delta, [0, 1], now)
        assert [p.q_ref for p in picks] == [None, None]
        assert "no whole turns fit alone" in picks[0].why and f"≥ {imuturn.APART_DEG}°" in picks[0].why
        assert realturn.send(s, turns, picks, now) == []
    assert calls == [] and len(windows) == 1
    said = realturn.said(s, turns, s.machine.status())
    assert len(said) == 1 and said[0].startswith("legs 0, 1: ") and "`cal vision-measure`" in said[0] and "[" not in said[0]  # (#913)
    tables = [k for kind, k in events if kind == "turn_table"]
    assert len(tables) == 1 and tables[0]["legs"] == [0, 1] and len(tables[0]["table"]) >= 2


def test_the_imu_waits_until_every_other_leg_reads(tmp_path, ik, monkeypatch):
    s, delta, _, windows = session(tmp_path, ik, monkeypatch, {0: -8.887, 1: 1.529})
    picks = realturn.decide(s, realturn.Turns(), {0: delta[0]}, [0], 10.0)  # leg 1 is silent, not named
    assert picks[0].q_ref is None and "legs [1] give no read yet" in picks[0].why and windows == []


def test_a_named_leg_without_a_delta_is_refused_not_guessed(tmp_path, ik, monkeypatch):
    s, delta, _, windows = session(tmp_path, ik, monkeypatch, {0: -8.887, 1: 1.529})
    picks = realturn.decide(s, realturn.Turns(), {0: delta[0]}, [0, 1], 10.0)
    assert [p.q_ref for p in picks] == [None, None] and "leg 1 has no Δ" in picks[0].why and windows == []


def test_the_imu_chooses_nothing_while_a_camera_re_zero_is_under_way(tmp_path, ik, monkeypatch):
    s, delta, _, windows = session(tmp_path, ik, monkeypatch, {0: math.degrees(TRUE[0]) - 15.0})
    turns = realturn.Turns()
    turns.rezeroing = True
    picks = realturn.decide(s, turns, delta, [0], 10.0)
    assert picks[0].q_ref is None and "no fresh trusted camera pose" in picks[0].why and windows == []


def test_a_leg_given_its_turn_does_not_stop_the_others_being_vouched(tmp_path, ik, monkeypatch):
    s, _, _, _ = session(tmp_path, ik, monkeypatch, {0: math.degrees(TRUE[0]) - 22.5})
    s.machine.status = lambda: SimpleNamespace(q=list(TRUE))
    monkeypatch.setattr(restwindow, "rest_tilt", lambda s: 0.1)
    turns = realturn.Turns()
    turns.verified.add(0)
    turns.unconfirmed = {leg: f"leg {leg}: unconfirmed" for leg in (2, 3, 4, 5)}
    realturn.vouch_at_rest(s, turns, s.machine.status())
    assert turns.unconfirmed == {} and turns.verified == {0, 2, 3, 4, 5}


@pytest.mark.parametrize(("doubt", "vouched"), [((2,), True), ((2, 3), False)])
def test_two_legs_that_jumped_under_drive_are_never_vouched_by_the_imu(tmp_path, ik, monkeypatch, doubt, vouched):
    """#929: two legs a turn off can lean the plate too little for the IMU, and their reads match the file either way."""
    s, _, _, _ = session(tmp_path, ik, monkeypatch, {})
    c.write_last_pose(s.keeper.path, list(TRUE), FRAME, 2, 0.0, doubt=doubt)
    monkeypatch.setattr(restwindow, "rest_tilt", lambda s: 0.1)
    turns = realturn.Turns()
    turns.unconfirmed = {leg: f"leg {leg}: unconfirmed" for leg in range(6)}
    realturn.vouch_at_rest(s, turns, s.machine.status())
    assert turns.verified == (set(range(6)) if vouched else set())


@pytest.mark.parametrize(("verified", "seeded"), [({0}, False), ({0, 2}, True)])
def test_a_leg_that_jumped_under_drive_is_not_seeded_past_without_its_own_proof(tmp_path, ik, monkeypatch, verified, seeded):
    s, _, _, _ = session(tmp_path, ik, monkeypatch, {})
    c.write_last_pose(s.keeper.path, list(TRUE), FRAME, 2, 0.0, doubt=(2,))
    seeds: list = []
    s.keeper.seed = lambda *a, **k: seeds.append(a)
    turns = realturn.Turns()
    turns.verified |= verified
    assert realturn.seed_recovered(s, turns) is seeded and bool(seeds) is seeded
