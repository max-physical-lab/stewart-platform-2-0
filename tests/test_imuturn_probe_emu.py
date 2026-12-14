"""#340 on the emulated G474 (its firmware, the host's tick and runtime accel guard): three legs a turn mislabelled the way c1204a's boot was
(by a re-zero here), Enable held by the whole-turn continuity, the plate IMU's gravity made from the plate's true pose. zero.apply's imu
truth (host/calrun/imuturn.py truth) is refused by gravity alone, then the probes (the drives on under the lifted hold, one leg at a time
moved relative and back) give the true turns; the host lives, the drives end stopped, the hold is back, no other hold is lifted."""

import itertools
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.base.refused import Refused
from host.calrun import imuturn as T
from host.calrun import rezero
from host.sense import imumount as IM
from tests.calfixtures import seed_cal
from tests.emufix import crude_session

HELD = "turn_doubt: continuity leg 0 a whole turn off (test)"


@pytest.fixture
def mislabelled(tmp_path, monkeypatch):
    """(session, legs, the true calibrated angles): three legs gravity cannot tell apart, mislabelled by a turn each."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    s = crude_session()
    try:
        s.clock.sleep(5.0)
        seed_cal(s.calib, path)
        ik, axes = s.host.ik, IM.sensor_axes()
        q = np.asarray(s.machine.status().q, float) + np.asarray(s.calib.zero_error, float)
        f = T.vertical(ik, q, axes)
        legs, ks = next(
            (list(lg), k)
            for lg, k in itertools.chain(
                [((0, 1, 2), (1, 1, -1))], ((lg, k) for lg in itertools.combinations(range(6), 3) for k in itertools.product((-1, 1), repeat=3))
            )
            if np.isfinite(T.tilt(ik, T.turned(q, list(lg), k), axes, f))
            and len(T.candidates(tab := T.fits(ik, T.turned(q, list(lg), k), list(lg), axes, f))) >= 2
            and tab[0][0] <= T.OK_DEG
        )
        rezero.rezero(s, T.turned(q, legs, ks), legs)  # (the boot's mislabel: the reads a turn off on three legs)
        s.machine.zeros_unverified = None  # (a boot's mislabel is no re-zero: c1204a's zeros were verified, only the turns were off)
        gpc = IM.Range(1, 1, 3).g_per_count

        def esp(text, wait=0.5):  # the ESP's IMU at rest on the plate where the machine really is (its true turns)
            if not text.startswith("imu ") or text in ("imu 0",) or text.startswith("imu cfg"):
                return {"lines": []}
            now = np.asarray(s.machine.status().q, float) + np.asarray(s.calib.zero_error, float)  # (as labelled now: the re-zero is in the G474's reads)
            g = T.vertical(ik, T.turned(now, legs, -np.asarray(ks)), axes)
            c = np.round(g / gpc).astype(int)
            return {"lines": [{"text": f"imu {c[0]} {c[1]} {c[2]} 0 0 0 0 {1234567 + i:07d}"} for i in range(100)]}

        monkeypatch.setattr(s.machine, "esp", esp, raising=False)
        s.machine.hold_enable = HELD
        s.keeper = cast(Any, SimpleNamespace(held=HELD, stop=lambda: None, flush=lambda: None))  # (the continuity's hold: the one the probe may lift)
        yield s, legs, q
    finally:
        s.close()


def test_the_probes_choose_the_true_turns_where_gravity_alone_refuses(mislabelled):
    s, legs, q = mislabelled
    ik, axes = s.host.ik, IM.sensor_axes()
    now = np.asarray(s.machine.status().q, float) + np.asarray(s.calib.zero_error, float)
    with pytest.raises(Refused, match="no whole turns fit alone"):
        T.choose(ik, now, legs, axes, T.gravity(s.machine))
    out = T.truth(s, legs)
    assert s.runner.failed is None, s.runner.failed
    assert np.abs(out - q).max() < np.radians(0.2), np.degrees(out - q)  # the true turns (the cranks back within a fraction of a degree)
    assert s.machine.status().state == "stopped" and s.machine.hold_enable == HELD


def test_the_probe_runs_while_the_zeros_wait_for_their_check(mislabelled):
    """After a re-zero the zeros are unverified and Enable is refused until the zero check clears them; the probe is that check's own motion,
    so its Enable passes and the flag is back after (REAL 12-07: every dark check after a re-zero was refused here)."""
    s, legs, q = mislabelled
    why = s.machine.zeros_unverified = "zeros rev 7 unverified (test)"
    s.machine.hold_enable = None  # (the flag alone: the continuity's hold would refuse first)
    with pytest.raises(ValueError, match="unverified"):
        s.machine.power("enable")
    s.machine.hold_enable = HELD
    out = T.truth(s, legs)
    assert np.abs(out - q).max() < np.radians(0.2), np.degrees(out - q)
    assert s.machine.zeros_unverified == why and s.machine.status().state == "stopped"


def test_another_hold_is_not_lifted(mislabelled):
    s, legs, _ = mislabelled
    s.machine.hold_enable = "cal_pending: rezero 7 outcome unknown (test)"
    with pytest.raises(Refused, match="not the whole-turn continuity"):
        T.truth(s, legs)
    assert s.machine.status().state != "on"


def test_a_stop_during_the_probe_ends_it_and_puts_everything_back(mislabelled):
    """A Stop admitted after the first step (`voided` true from then): Refused at the next step; the drives stopped, the hold back, no turn
    chosen."""
    s, legs, _ = mislabelled
    calls = []

    def voided():
        calls.append(1)
        return len(calls) > 2  # (each step asks twice: before its install and after its rest; the second step's first ask sees the Stop)

    with pytest.raises(Refused, match="the probe ended"):
        T.truth(s, legs, voided)
    assert s.runner.failed is None and s.machine.status().state == "stopped" and s.machine.hold_enable == HELD


def test_an_imu_calibration_older_than_the_zeros_turns_nothing(mislabelled, monkeypatch):
    """#812: the slip path refuses a fit through an IMU calibration the zeros have moved on from (#789); the whole-turn fit writes zeros as well, so it refuses the same."""
    from pathlib import Path

    from host.cal import calhist
    from host.calrun import calreads

    s, legs, _ = mislabelled
    real = calreads.store(s)
    past = [calhist.Entry(1, "", "a", "", ("imu",), "", Path("."), None, ""), calhist.Entry(2, "", "b", "", ("zero",), "", Path("."), None, "vision")]
    monkeypatch.setattr(calreads, "store", lambda _s: SimpleNamespace(read=real.read, history=lambda: past))
    with pytest.raises(ValueError, match=r"zero.apply imu: the IMU calibration \(rev 1\) is older than the zeros \(rev 2 changed zero\)"):
        T.truth(s, legs)
    assert s.machine.status().state != "on"  # (refused before any drive moved)
