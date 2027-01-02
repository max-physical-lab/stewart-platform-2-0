"""The platform's idle park (hwc.serve.machine.idlepark): it parks the certified way (host/served/realpark.py: to PARK_POSE, every leg's theta
79.8 deg, then the drives released); a trial, a recording, a certification or a recalibration is use of the machine. A simulated machine's hub has a
pin file of its own (realsession.own_file), so on one state directory it neither reads nor lifts the real machine's pin.
"""

from __future__ import annotations

from typing import Any

from host.base.refused import PASSING
from hwc.serve.machine import idlepark
from hwc.serve.refused import Refused

from . import realmove, realpark, realsession
from .realscripts import CertifyTimeout

FILE = "idlepark"  # the record of {pinned, hold}: its stem in the hub's state directory, named per machine by realsession.own_file


class IdlePark(idlepark.IdlePark):
    def __init__(self, live):
        super().__init__(live, realsession.own_file(FILE, live.spec.kind == "emu"))

    def in_use(self, host: Any) -> bool:
        """A trial, a recording, a certification or a recalibration is under way (a certification or a recalibration that is over is
        none: it installs nothing more, so it is no work that lifts a pin)."""
        live = self.live
        return (
            live.trials.trial is not None
            or live.recs.recording is not None
            or (live.planning is not None and live.planning.work.over is None)
            or live.recal.busy
        )

    def parking(self, host: Any) -> bool:
        return isinstance(host.mode, realmove.Go) and host.mode.park

    def start_park(self, page: Any, msg: dict) -> None:
        realpark.start(self.live, page, msg)

    def passes(self, e: Exception) -> bool:
        """A refusal that passes by itself (host/base/refused.py PASSING), or a certify worker that was stuck (it is restarted)."""
        return isinstance(e, CertifyTimeout) or (isinstance(e, Refused) and e.code in PASSING)
