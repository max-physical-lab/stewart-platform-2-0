"""The zero fault classes, recovered by the camera with no person (phase 2): a leg a whole turn off, alternating legs a whole turn off (the #1030
pattern the IMU cannot see), a fraction 3–5° off, and the rest-pose judgement. Each class is replayed through visionzero.calibrate with the
stills faked (tests/test_visionzero.py's Fake); the zero check's trust gate (zerocheck) is pinned here too. Each class fails on its mutant
(the mutation proof is in the commit message)."""

import pytest

from host.calrun import zerocheck
from host.camera import visionzero
from host.link.calmodel import TURN_DEG
from tests.test_visionzero import REST, REST_HOME, Fake, fake_row, whole_turn_calls

TURN = TURN_DEG  # deg of crank per whole turn (the gearbox, host/link/calmodel.py)
CLEAN = (0.1, 0.3, 0.1, 0.2, 0.0, 0.1)  # the verify still once a fault is written


def _run(monkeypatch, tmp_path, e, plate, after=CLEAN, target="board"):
    calls = whole_turn_calls(monkeypatch)
    at = {"target": target, "plate": plate}
    vc = Fake([{**fake_row(e), **at}, {**fake_row(e), **at}, {**fake_row(after), **at}], tmp_path / "calib.json")
    return calls, visionzero.calibrate(vc)


@pytest.mark.parametrize("plate", [REST, REST_HOME], ids=["away", "home"])
def test_one_leg_a_whole_turn_off_is_recovered_by_the_camera(monkeypatch, tmp_path, plate):
    """One leg a whole turn off: away from home the whole turn is written and the encoder's fraction kept; at home the full truth is written."""
    e = (0.1, 0.3, 0.1, 0.2, TURN, 0.1)
    calls, r = _run(monkeypatch, tmp_path, e, plate)
    assert calls == [([4], plate is REST)] and r["ok"] is True and r["near"] is (plate is REST_HOME)


@pytest.mark.parametrize("target", ["board", "stickers"])
@pytest.mark.parametrize("plate", [REST, REST_HOME], ids=["away", "home"])
@pytest.mark.parametrize("sign", [1, -1], ids=["up", "down"])
def test_alternating_legs_a_whole_turn_off_are_recovered_together(monkeypatch, tmp_path, plate, sign, target):
    """#1030: legs 0, 2, 4 a whole turn one way and 1, 3, 5 the other (the pattern the IMU cannot see): all six are named and recovered, judged
    on the board or on the stickers (the sticker check at home is the one that must catch it with the board off)."""
    e = tuple(sign * TURN * (1 if i % 2 == 0 else -1) for i in range(6))
    calls, r = _run(monkeypatch, tmp_path, e, plate, target=target)
    assert calls == [([0, 1, 2, 3, 4, 5], plate is REST)] and r["ok"] is True


@pytest.mark.parametrize("off", [3.0, 4.0, 5.0])
def test_a_fraction_off_near_home_is_recovered(monkeypatch, tmp_path, off):
    """A fraction 3–5° off near home (past threshold(), 2.5°): the full truth is written to the two legs and the verify is within the bound."""
    e = (0.1, 0.3, 0.1, off, -off, 0.1)
    after = (0.1, 0.3, 0.1, 0.2, 0.3, 0.1)
    calls, r = _run(monkeypatch, tmp_path, e, REST_HOME, after=after)
    assert calls == [([3, 4], False)] and r["ok"] is True


@pytest.mark.parametrize("off", [3.0, 4.0, 5.0])
def test_a_fraction_off_away_from_home_is_not_written(monkeypatch, tmp_path, off):
    """Away from home the same fraction is inside the model's error at that pose: nothing is written, so the zeros stay doubted until a still near
    home verifies them (the trust gate below)."""
    e = (0.1, 0.3, 0.1, off, -off, 0.1)
    calls, r = _run(monkeypatch, tmp_path, e, REST)
    assert calls == [] and r["legs"] == [] and r["near"] is False


@pytest.mark.parametrize("plate", [REST, REST_HOME], ids=["away", "home"])
def test_the_rest_pose_judgement_writes_nothing_for_a_model_error(monkeypatch, tmp_path, plate):
    """#1191: the unpowered rest carries a ~4° model error (−4.1, −3.1, +4.5 on legs 0/4/5): it is never written as a fraction away from home."""
    e = (-4.09, 2.15, -1.40, 1.73, -3.06, 4.47)
    calls, r = _run(monkeypatch, tmp_path, e, plate)
    if plate is REST:
        assert calls == [] and r["legs"] == []
    else:
        # at home the same residuals are judged near home: they pass the threshold on legs 0/4/5 and are written as the fraction
        assert calls and calls[0][1] is False


def test_the_zero_check_trusts_only_near_home(monkeypatch):
    """The trust gate (host/calrun/zerocheck.py): a still away from home never verifies the zeros, however small its errors."""
    import numpy as np

    z = {
        "rev": 7,
        "pose_deg": [0.0] * 6,
    }  # (the re-zero's own pose: the still at read_deg is 10° away from it, so it is another pose)
    e = np.zeros(6)
    zero = np.zeros(6)
    row = fake_row(e, plate=REST)
    assert zerocheck.accuracy_refusal(row, z, e, zero) == "the still is not near home"
    row_home = fake_row(e, plate=REST_HOME)
    assert zerocheck.accuracy_refusal(row_home, z, e, zero) is None
