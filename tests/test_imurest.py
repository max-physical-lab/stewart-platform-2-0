"""host/calrun/imuwindow.py: one read at rest is read again until it has enough samples."""

import pytest

from host.calrun import imuwindow
from tests.machinestub import MachineStub


@pytest.mark.parametrize("per_read,reads,ok", [(30, 2, True), (10, 3, False)])
def test_gravity_reads_again_until_enough_samples(per_read, reads, ok):
    """REAL 12-07: one 1 s read with the drives on gave 45 samples; reads are added up to WINDOWS until MIN_SAMPLES."""
    sent = []

    class Machine(MachineStub):
        def esp(self, text, wait=0.5):
            sent.append(text)
            if text != f"imu {imuwindow.STREAM_HZ}":
                return {"lines": []}
            return {"lines": [{"text": "imu 0 0 8192 0 0 0 0 1234567"}] * per_read, "lost": 3}

    texts, per_window = imuwindow.read_texts(Machine())
    assert per_window == [(per_read, 3)] * reads and (len(texts) >= imuwindow.MIN_SAMPLES) is ok
    assert sent.count(f"imu {imuwindow.STREAM_HZ}") == reads and sent[-1] == "imu 0"
