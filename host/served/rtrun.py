"""The Stewart's runner over `sp2-daemon` (hwc.serve.machine.runner.Runner): beside the daemon's telemetry its host reads the camera
(host/served/realsensor.py), and its daemon's crank zeros hold the identified legs' fixed turn from the CAD's."""

from __future__ import annotations

import numpy as np

from hwc.serve.machine.runner import Runner

from host.safety.accel import A_LIM

from .orders import RtOrders
from .realsensor import poll_sensor


class RtRunner(Runner):
    a_lim = A_LIM
    orders_class = RtOrders
    lost_words = "the crank angles have no platform pose"

    def zero_offset(self) -> np.ndarray:
        ik, cad = self.host.ik, self.host.cad
        return (
            np.zeros(6)
            if ik is cad
            else np.arctan2(np.einsum("ij,ij->i", ik.e1, cad.e2), np.einsum("ij,ij->i", ik.e1, cad.e1))
        )

    def sense(self) -> None:
        if (sensor := self.sensor) is None:
            return
        with self.lock:
            poll_sensor(self, sensor)
        if self.log is not None:
            age = self.host.unposed_s
            row = {"age_ms": None if age is None else round(age * 1e3, 1)}
            self._rises.say(self.log, "frames_unposed", self.host.unposed, self.clock.now(), **row)
