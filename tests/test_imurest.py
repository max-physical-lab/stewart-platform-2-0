"""host/calrun/tiltwatch.py read_texts: one read at rest is read again until it has enough samples."""

import pytest

from host.calrun import tiltwatch
from host.machine import espaux
from host.sense import imumount as IM
from tests.machinestub import MachineStub


@pytest.mark.parametrize("per_read,reads,ok", [(30, 2, True), (10, 3, False)])
def test_gravity_reads_again_until_enough_samples(monkeypatch, per_read, reads, ok):
    """REAL 12-07: one 1 s read with the drives on gave 45 samples; reads are added up to WINDOWS until MIN_SAMPLES."""
    monkeypatch.setattr(espaux, "flowing", lambda m: True)
    monkeypatch.setattr(espaux, "stream_ranges", lambda m: IM.RANGE)
    lines = [{"text": "imu 0 0 8192 0 0 0 0 1234567"}] * per_read
    monkeypatch.setattr(espaux, "hear", lambda link, wait: {"lines": lines, "lost": 3})
    texts, per_window = tiltwatch.read_texts(MachineStub())
    assert per_window == [(per_read, 3)] * reads and (len(texts) >= tiltwatch.MIN_SAMPLES) is ok
