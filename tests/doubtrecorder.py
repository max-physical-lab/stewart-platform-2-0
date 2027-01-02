"""The rtcore machine as a test double that records the turns-proven state at each doubt written to its zeros (host/rules/zeros.py). A writer
that doubts the zeros ends the state before it writes, so every recorded flag is False; the rest of the machine is the real one."""

from pathlib import Path

from host.link.calmodel import Calib
from host.rtclient.daemonbin import Binary
from host.rtclient.machine import RtMachine
from tests.manualclock import ManualClock


class DoubtRecorder(RtMachine):
    """`doubts_seen` gets the state's flag at each doubt written (a non-None `zeros_unverified`), `calib_states` at each calibration written;
    each is None until a test asks for the record."""

    doubts_seen: list[bool] | None = None
    calib_states: list[bool] | None = None

    @property
    def zeros_unverified(self) -> str | None:
        return getattr(self, "_doubt", None)

    @zeros_unverified.setter
    def zeros_unverified(self, value: str | None) -> None:
        if value is not None and self.doubts_seen is not None:
            self.doubts_seen.append(self.turns_proof.proven)
        self._doubt = value

    @property
    def calib(self) -> Calib:
        value: Calib | None = getattr(self, "_calib_value", None)
        assert value is not None, "the recorder is built with its calibration (doubt_recorder)"
        return value

    @calib.setter
    def calib(self, value: Calib) -> None:
        if self.calib_states is not None:
            self.calib_states.append(self.turns_proof.proven)
        self._calib_value = value


def doubt_recorder() -> DoubtRecorder:
    """The rtcore machine, unconnected, with the turns-proven state standing (what a camera still at rest leaves) and its zeros trusted."""
    calib = Calib(legmap=(0, 1, 2, 3, 4, 5), sign=(1,) * 6, turns=(0,) * 6, zero=(0.0,) * 6)
    m = DoubtRecorder("/dev/null", calib, Binary("env", Path("sp2-daemon"), present=False), clock=ManualClock())
    m.doubts_seen = []
    m.turns_proof.proven = True
    return m
