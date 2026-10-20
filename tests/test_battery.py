"""The stability battery (host/battery.py, host/trial.py, host/frf.py): a
trial's deviation is zero without a disturbance (the reference is the same
run), a ladder climbs to its first failure, the frequency response reads a
known system back."""

import numpy as np
import pytest

from host import battery, frf, trial as T


def test_frf_reads_back_a_known_second_order_system():
    from scipy import signal  # noqa: PLC0415
    t = np.arange(0, 20, T.SAMPLE)
    from host.profiles import series  # noqa: PLC0415
    u = series("chirp", {"f0": 0.5, "f1": 30, "T": 20}, 1e-4)[0]
    u = np.interp(t, (np.arange(len(u)) + 0.5) * 5e-4, u)
    wn, z, k = 2 * np.pi * 8, 0.1, 0.02  # 8 Hz, ζ 0.1, 0.02 mm/N static
    _, y, _ = signal.lsim(([k * wn ** 2], [1, 2 * z * wn, wn ** 2]), u, t)
    tr = np.zeros((len(t), 13))
    tr[:, 0], tr[:, 7], tr[:, 1] = t, u, y
    r = frf.response(tr, 7, 1, 0.5, 30)
    assert r["peak"]["f"] == pytest.approx(8, rel=0.08) and r["peak"]["static"] == pytest.approx(k, rel=0.05)
    assert r["peak"]["gain"] / r["peak"]["static"] == pytest.approx(1 / (2 * z), rel=0.25)
    w = 2 * np.pi * np.array(r["f"])
    true = np.degrees(np.angle(k * wn ** 2 / (wn ** 2 - w ** 2 + 2j * z * wn * w)))  # at each band's center
    near = np.abs(np.array(r["f"]) - 8) < 4
    assert np.array(r["phase"])[near] == pytest.approx(true[near], abs=20) and min(r["coherence"]) > 0.9


def test_a_ladder_climbs_to_its_first_failure(monkeypatch):
    ref = T.reference("stream", battery.SEED, 7.0)
    none = T.trial("stream", {"kind": "tap", "size": 1e-9}, battery.SEED, ref)
    assert none["metrics"]["peakMm"] < 1e-6  # the reference is this run, undisturbed
    monkeypatch.setattr(battery, "HORIZON", 7.0)
    monkeypatch.setitem(battery.LADDERS, "test", ({"kind": "tap", "at": [110, 0], "dir": [0, 0, -1]}, "size", 0.4, 2.0,
                                                  "N·s"))
    battery._init({("stream", 7.0): ref})
    r = battery.ladder(("test", "stream", 3, 1))
    sizes = [x["size"] for x in r["runs"]]
    assert sizes[:2] == [0.4, 0.8] and r["runs"][0]["survived"] is True
    assert r["margin"] is not None and (r["fails"] is None or r["fails"] > r["margin"])
    if r["fails"] is not None:
        assert r["why"] and len(r["runs"]) == sizes.index(r["fails"]) + 2  # the rung that failed, one bisection


def test_the_batterys_chirp_is_a_profile_the_plant_can_play():
    from host.profiles import series
    s, k, dur = series("chirp", {"f0": battery.CHIRP_F[0], "f1": battery.CHIRP_F[1], "T": battery.CHIRP_T, "size": 1.0}, 1e-4)
    assert dur == battery.CHIRP_T and len(s) <= 60_000
