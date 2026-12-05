"""host/analysis/imurec.py --wide: every pose axis is swept in each of the three bands (space: large and slow; time: up to fast and small) and
all at once in three noise bands; a script the hub refuses is asked again smaller (nothing moved), anything else is not asked again."""

import numpy as np
import pytest

from host.analysis import imurec as IR


def test_each_axis_is_swept_in_every_band_and_all_axes_together():
    todo = IR.wide_motions()
    chirps = [p for s, p in todo if s == "chirp"]
    assert len(chirps) == 6 * len(IR.BANDS)
    for f0, f1, _, peak in IR.BANDS:
        band = [p for p in chirps if (p["f0"], p["f1"]) == (f0, f1)]
        axes = [int(np.flatnonzero(p["amp"])[0]) for p in band]
        assert sorted(axes) == list(range(6)) and all(np.count_nonzero(p["amp"]) == 1 for p in band)
        assert all(np.isclose(p["amp"][ax], peak[ax]) for p, ax in zip(band, axes, strict=True))
    together = [p for s, p in todo if s != "chirp"]
    assert together and all(np.count_nonzero(p["amp"]) == 6 for p in together)
    assert all(p["secs"] <= 120 for _, p in todo)  # (the hub's recorder's limit)


class Refused(Exception):
    pass


class Hub:
    def __init__(self, refuse: int, err: type[Exception] = Refused):
        self.refuse, self.err, self.asked = refuse, err, []

    def record(self, tag, script, **p):
        self.asked.append(p["amp"])
        if len(self.asked) <= self.refuse:
            raise self.err("too fast")

    def wait_for(self, pred, timeout):
        return True

    def wait_recorded(self, tag, timeout):
        return {"ended": "done"}


def test_a_refused_script_is_asked_again_smaller_until_it_runs():
    hub = Hub(refuse=2)
    ran, rec = IR.run_motion(hub, "t", "chirp", {"amp": [10.0, 0, 0, 0, 0, 0], "secs": 30.0}, log=lambda s: None)
    assert rec["ended"] == "done" and [a[0] for a in hub.asked] == pytest.approx([10.0, 7.0, 4.9])
    assert ran["amp"][0] == pytest.approx(4.9)


def test_refused_every_time_or_any_other_error_is_raised():
    with pytest.raises(Refused):
        IR.run_motion(Hub(refuse=99), "t", "chirp", {"amp": [10.0] * 6, "secs": 30.0}, log=lambda s: None)
    hub = Hub(refuse=1, err=TimeoutError)
    with pytest.raises(TimeoutError):
        IR.run_motion(hub, "t", "chirp", {"amp": [10.0] * 6, "secs": 30.0}, log=lambda s: None)
    assert len(hub.asked) == 1
