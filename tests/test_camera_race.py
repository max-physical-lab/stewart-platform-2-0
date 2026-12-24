"""The control's one red (crl-t-r2): the train's own look test, with the tick slowed at the one place it lets the readers go."""

import time

import pytest

from host.served.realsensor import RealSensor
from tests import test_sense_ball as sb


@pytest.mark.parametrize("where", ["none", "unlinger", "_end"])
def test_the_look_test_with_a_tick_that_is_late(monkeypatch, where):
    if where == "unlinger":  # late before it takes the readers' hold off
        was = RealSensor.unlinger
        monkeypatch.setattr(RealSensor, "unlinger", lambda self: (time.sleep(0.2) if self.lingering else None, was(self))[1])
    if where == "_end":  # late between taking it off and releasing it
        end = RealSensor._end
        monkeypatch.setattr(RealSensor, "_end", staticmethod(lambda kept: (time.sleep(0.2) if kept else None, end(kept))[1]))
    sb.test_camd_lost_while_only_readers_look_leaves_the_camera_usable()
