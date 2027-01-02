"""The one physical-state consistency verdict (#1120, STPA SC6): do the encoders' FK, the plate IMU and the camera agree, and how old is that word?

The watches judge and act on their own: the slip guard (host/calrun/slipguard.py, camera vs encoders) and the tilt watch (host/calrun/tiltwatch.py,
IMU vs FK) each hold and doubt the zeros (`machine.zeros_unverified`, the one refusal; the zero check clears it). What none of them said is how old
their last agreeing look is: a quiet watch (no camera, the plate driven, a stream's tail) and a watch that looked and agreed read the same. Each look
is reported here, and the frame shows the verdict (`frame.consistency`, host/served/realframe.py).

`consistent` is the refusal's word, not a second rule: the zeros are not doubted. `age_s` is the time since the newest agreeing look of any watch
(monotonic; a disagreeing look ages nothing: K disagreeing rows trip, one does not). FRESH_S bounds it at rest: a leg creeps at most 0.026°/s held (leg 0: 3.56° in 135 s, host/safety/continuity.py), and the motion
space's error ball E = 1.5 mm is 0.79° of crank, so a look older than 0.79 / 0.026 ≈ 30 s may miss a creep past E. While something drives no host
look bounds it (#1109's move: 158°/s, E in 5 ms): that bound is the board's (SC1–SC3).

Threading: `look` runs on the watches' threads (the vision stream, the tilt watch); dict item assignments, each atomic under the GIL, no lock.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from host.base.refused import LOOK_STALE
from hwc.serve.refused import Reason
from hwc.serve.machine.modes import at_rest

CAMERA, IMU = "camera", "imu"
E_CRANK_DEG = (
    1.5 / 1.9
)  # the error ball E (space/error.py ERR, 1.5 mm of tip) in crank degrees (~1.9 mm of tip per crank degree)
CREEP_DEG_S = (
    3.56 / 135
)  # the worst creep measured held: leg 0, 3.56° in 135 s with no read (host/safety/continuity.py)
FRESH_S = E_CRANK_DEG / CREEP_DEG_S  # s (~30): the newest agreeing look's age bound at rest (the creep bound above)


class Consistency:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._looks: dict[str, tuple[float, bool]] = {}  # watch -> (monotonic s, agreed) of its last look
        self._agreed: dict[
            str, float
        ] = {}  # watch -> monotonic s of its last agreeing look (one disagreeing row before a trip does not age the verdict)
        self._excused = False  # the last admission passed a stale verdict because no watch could look then (`refusal`)

    def look(self, watch: str, agreed: bool) -> None:
        """One judged look of `watch` (CAMERA, IMU): agreed with the encoders or not. A look that judged nothing (no fit, no rest window) is not one."""
        t = self.clock()
        self._looks[watch] = (t, agreed)
        if agreed:
            self._agreed[watch] = t

    def looked(self, watch: str) -> bool:
        """`watch` judged a look within FRESH_S, agreeing or not."""
        got = self._looks.get(watch)
        return got is not None and self.clock() - got[0] <= FRESH_S

    def view(self, machine: Any) -> dict:
        """The frame's `consistency`: {consistent, age_s, fresh, by: {watch: {agreed, age_s}}}. age_s None: no watch has agreed yet."""
        now = self.clock()
        looks = dict(self._looks)
        age = min((now - t for t in list(self._agreed.values())), default=None)
        consistent = machine.zeros_unverified is None
        return {
            "consistent": consistent,
            "age_s": None if age is None else round(age, 1),
            "fresh": consistent and age is not None and age <= FRESH_S,
            "by": {w: {"agreed": agreed, "age_s": round(now - t, 1)} for w, (t, agreed) in sorted(looks.items())},
        }

    def refusal(self, live: Any, installing: bool = False) -> str | None:
        """SC6 (#1120), asked by the driving gate (host/cal/zerogate.py): from rest, a motion starts only on a fresh verdict; a stale one is asked for
        again now. While something already drives no host look bounds it (the board does), and where no watch can look nothing could ever refresh it
        (a re-measure of the IMU itself drives).

        `installing` (#1185): from admission to install a way is certified for up to CERTIFY_S, longer than FRESH_S, so it is asked again. That is under
        the runner's lock, so from memory alone: the admission's excuse stands, and no file is read and no look asked for."""
        if not at_rest(live.session):
            return None
        v = self.view(live.session.machine)
        if not installing:
            self._excused = not v["fresh"] and blind(live) is not None
        if v["fresh"] or self._excused:
            return None
        if not installing:
            kick(live)
        age = "no watch has agreed yet" if v["age_s"] is None else f"the last agreeing look is {v['age_s']:.0f} s old"
        return Reason(
            f"the encoders, IMU and camera are not freshly checked ({age}, at most {FRESH_S:.0f} s); a look is asked for: send it again in a moment",
            LOOK_STALE,
        )


def blind(live: Any) -> str | None:
    """Why no watch can give a look at rest until something changes, so a stale verdict cannot be refreshed (None: one can). The camera: it judged a
    row within FRESH_S (at rest its rows come at 1 Hz). The IMU: the tilt watch's own preconditions; a move and a silent ESP pass by themselves."""
    if live.consistency.looked(CAMERA):
        return None
    from host.cal import imucal  # lazy: the watches import this module
    from host.calrun import calreads  # lazy: the watches import this module
    from host.machine import espaux  # lazy: the watches import this module

    tilt, s = live.tilt, live.session
    if tilt is None or not tilt.on:
        return "the IMU tilt watch is off"
    if espaux.heard(s.machine) is None:
        return "no ESP"
    store = calreads.store(s)
    if imucal.of(store.read()).r_mm is None:
        return "the IMU is not calibrated"
    return imucal.stale_why(store.history())


def kick(live: Any) -> None:
    """Ask the watches for a look now (a stale verdict at admission: the hub just started, camd came back): the tilt watch looks at once (its window is
    ~1 s, and only at rest, tiltwatch.due); the camera's rows need no ask (1 Hz at rest, 15 Hz energized). Returns at once; the verdict shows the look."""
    tilt = live.tilt
    if tilt is not None:
        tilt.look_now()
