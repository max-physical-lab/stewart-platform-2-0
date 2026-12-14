"""host/calrun/imuturn.py: the plate IMU's rest reader (gravity as the mean of the ESP's IMU lines, read again until enough samples)."""

import numpy as np
import pytest

from host.base.refused import Refused
from host.calrun import imuturn, imuwindow


def test_mean_gravity_needs_samples():
    line = "imu 0 0 8192 0 0 0 0 1234567"  # ±4 g: 8192 counts a g
    g = imuturn.mean_gravity([line] * imuwindow.MIN_SAMPLES + ["ok imu 100"])
    assert np.allclose(g, [0, 0, 1])
    with pytest.raises(Refused, match="IMU samples"):
        imuturn.mean_gravity([line] * (imuwindow.MIN_SAMPLES - 1))


@pytest.mark.parametrize("per_read,reads,ok", [(30, 2, True), (10, 3, False)])
def test_gravity_reads_again_until_enough_samples(per_read, reads, ok):
    """REAL 12-07: one 1 s read with the drives on gave 45 samples; reads are added up to WINDOWS until MIN_SAMPLES."""
    sent = []

    class Machine:
        link = None  # (no ESP link: no stream to listen to; the window is asked for)

        def esp(self, text, wait=0.5):
            sent.append(text)
            if text != f"imu {imuwindow.STREAM_HZ}":
                return {"lines": []}
            return {"lines": [{"text": "imu 0 0 8192 0 0 0 0 1234567"}] * per_read, "lost": 3}

    if ok:
        assert np.allclose(imuturn.gravity(Machine()), [0, 0, 1])
    else:
        with pytest.raises(Refused, match=r"30 IMU samples in 3 reads .*\(10, 3\)"):
            imuturn.gravity(Machine())
    assert sent.count(f"imu {imuwindow.STREAM_HZ}") == reads and sent[-1] == "imu 0"
