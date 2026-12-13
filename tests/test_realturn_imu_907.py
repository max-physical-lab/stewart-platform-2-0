"""#907: with no fresh camera pose, a named ambiguous leg's whole turn is chosen by the plate IMU's gravity (imuturn.choose: OK_DEG, APART_DEG,
refused unless unique), not refused outright. The zero IMU check before Enable is unchanged (not touched here).

The bench numbers (REAL 2026-12-13, #907): legs 0 and 1 read -0.29 and -6.67 deg; the best whole-turn choice fits the plate's gravity to
0.145 deg, every other choice is at least 1.38 deg off. imuturn's APART gate (5.0 deg) refuses that pair: 1.38 is inside the ~1 deg FK-IMU
agreement the gate was set for. So the bench case is refused here by design; only a fresh camera pose resolves it. The test pins that.
"""

from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import imuturn, slipwatch
from host.link.calmodel import TURN
from host.served import realturn

G_UP = np.array([0.0, 0.0, 1.0])
READS = np.array([math.radians(-0.29), math.radians(-6.67), 0.0, 0.0, 0.0, 0.0])
BENCH_TABLE = [(0.145, (0, 0)), (1.38, (1, 0)), (1.52, (0, 1)), (2.0, (-1, 0))]  # (tilt deg, whole turns of legs 0,1): best, then the rest
UNIQUE_TABLE = [(0.10, (1, 0)), (6.0, (0, 0)), (7.5, (0, 1))]


def _session(reads=READS):
    return SimpleNamespace(
        machine=SimpleNamespace(status=lambda: SimpleNamespace(q=np.asarray(reads, float))),
        host=SimpleNamespace(ik=None),
        calib=SimpleNamespace(zero_error=np.zeros(6)),
        keeper=None,  # (no last pose: a turnres refusal says so, the IMU path needs none)
    )


@pytest.fixture
def window(monkeypatch):
    """A gravity window at rest at READS; `fits` is the table under test."""

    def use(table, reads=READS):
        monkeypatch.setattr(slipwatch, "gravity_window", lambda s, st: (None, np.asarray(reads, float), G_UP))
        monkeypatch.setattr(imuturn, "fits", lambda ik, q, legs, axes, f: list(table))

    return use


def test_the_bench_pair_is_refused_by_the_apart_gate(window):
    window(BENCH_TABLE)
    picks = realturn.imu_picks(_session(), [0, 1])
    assert [p.leg for p in picks] == [0, 1]
    assert all(not p.accepted for p in picks)
    assert "fit alone" in picks[0].why and "next 1.38" in picks[0].why


def test_a_unique_choice_is_taken_as_whole_turns_on_the_reads(window):
    window(UNIQUE_TABLE)
    picks = realturn.imu_picks(_session(), [0, 1])
    assert all(p.accepted for p in picks)
    assert picks[0].q_ref == pytest.approx(READS[0] + TURN)  # k=+1 on leg 0: the read plus one whole turn
    assert picks[1].q_ref == pytest.approx(READS[1])  # k=0 on leg 1: the read as it is


def test_no_plate_window_at_rest_chooses_nothing(monkeypatch):
    monkeypatch.setattr(slipwatch, "gravity_window", lambda s, st: "moved")
    picks = realturn.imu_picks(_session(), [0, 1])
    assert [p.accepted for p in picks] == [False, False]
    assert all("moved" in p.why for p in picks)


def test_decide_sends_a_named_leg_with_no_camera_pose_to_the_imu(monkeypatch):
    """A named ambiguous leg with no camera angle goes to the IMU choice; a leg with one stays on turnres.pick."""
    calls = []
    monkeypatch.setattr(realturn, "camera_crank", lambda s: np.array([0.0, np.nan, 0.0, 0.0, 0.0, 0.0]))
    monkeypatch.setattr(realturn, "imu_picks", lambda s, legs: calls.append(list(legs)) or [])
    turns = realturn.Turns()
    realturn.decide(_session(), turns, {0: 0.1, 1: 0.2}, [0, 1], now=100.0)
    assert calls == [[1]]  # leg 0 has a camera angle (its pick is turnres's); leg 1 has none


def test_decide_never_guesses_a_leg_the_g474_did_not_name(monkeypatch):
    monkeypatch.setattr(realturn, "camera_crank", lambda s: None)
    calls = []
    monkeypatch.setattr(realturn, "imu_picks", lambda s, legs: calls.append(list(legs)) or [])
    turns = realturn.Turns()
    picks = realturn.decide(_session(), turns, {0: 0.1}, [0, 3], now=100.0)
    assert calls == [[0]]
    (leg3,) = [p for p in picks if p.leg == 3]  # leg 3 is not named: refused by turnres, never guessed
    assert not leg3.accepted
