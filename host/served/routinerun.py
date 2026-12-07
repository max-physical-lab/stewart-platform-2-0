"""A saved routine as a run on the served machine: `{type: script, name: "routine", routine: <saved name>, amp?}` (host/served/realscripts.py start).

One routine run is `f(saved routine, amp)`: the table is read once (host/routines/store.py `load`: its size and its id are checked), scaled by `amp`
once (`amp` is the operator's dry-run multiplier, 0 < amp ≤ 1; a routine is not a rung of the ladder), and that one object is what the record's label,
the certify worker (the table itself, not a path to it: the worker's folders are its first session's) and the host's run are given: nothing is read
twice, so what was certified is what runs. The run's `params` carry only `{routine, id, n, dt_us, amp}` (they go into the event log, a refusal's words
and the tape's meta; the table does not). The run is never slowed: a routine whose crank would have to turn faster than the cap, or past the
acceleration limit, is refused (`refuse`), so what a routine plays is what it was designed to play.

Every routine run is recorded, under `<routine>-<MMDDHHMMSS>` (the machine is in the manifest: `stamp_name`'s machine-stamped name can pass 64
characters on a real machine's serial)."""

from __future__ import annotations

import time
from dataclasses import dataclass

from core import paths
from host.base.rate import HOST_HZ
from host.routines import store
from host.routines.model import Routine, scale_samples
from host.rules.scriptmath import Script

from . import realrecord

NAME = "routine"  # the script name a command gives
MAX_S = realrecord.tap_limit_s(realrecord.TAP_BUDGET - realrecord.EVENTS_MAX * realrecord.EVENT_BYTES, HOST_HZ, realrecord.TICK_BYTES)
ROUTINE_MAX_S = float(int(MAX_S))  # s of way home plus routine one recorded run holds in memory (docs: realrecord.tap_limit_s)


@dataclass(frozen=True)
class Loaded:
    """The routine a run is given: `routine` is the table already scaled by `amp`; `id` is the SAVED routine's (the identity a run is filed under)."""

    name: str
    id: str
    amp: float
    routine: Routine

    @property
    def params(self) -> dict:
        return {"routine": self.name, "id": self.id, "n": self.routine.n, "dt_us": self.routine.dt_us, "amp": self.amp}

    @property
    def meta(self) -> dict:
        """What the recording's meta adds (the manifest and the tape header read these two keys)."""
        return {"routine": {"name": self.name, "id": self.id}, "amp": self.amp}

    def script(self) -> Script:
        return self.routine.script(f"Routine {self.name}" + ("" if self.amp == 1.0 else f" ×{self.amp:g}"))


def resolve(msg: dict) -> Loaded:
    """The routine a script command names, loaded and scaled once. ValueError (the command's refusal): no name, none such, damaged, a bad amp."""
    name = store.check_name(msg.get("routine"))
    amp = msg.get("amp", 1.0)
    try:
        doc, r = store.load(paths.routines_dir(), name)
    except FileNotFoundError as e:
        raise ValueError(str(e)) from e
    scaled = scale_samples(r.samples, amp)  # ValueError: amp not a number in (0, 1]
    return Loaded(name, doc["id"], float(amp), Routine(scaled, r.dt_us))


def refuse(loaded: Loaded, got: dict, way_s: float) -> None:
    """ValueError unless the run plays as designed: the crank within its speed and acceleration limits (k = 1.0 exactly: a run is never stretched),
    and the way home plus the routine within what a recording holds."""
    if got["k"] > 1.0:
        raise ValueError(
            f"{loaded.script().label}: the crank would have to turn {got['k']:.2f}x past its limit (peak {got['peak']:.0f} deg/s of {got['cap']:.0f}, "
            f"acceleration {got['accel']:.0f} deg/s²): lower amp or the frequency (a routine is never run slower than it was made): not run"
        )
    total = way_s + loaded.routine.duration
    if total > ROUTINE_MAX_S:
        raise ValueError(
            f"{loaded.script().label}: {way_s:.1f} s home and {loaded.routine.duration:.1f} s of routine is {total:.0f} s: a recorded run holds at most {ROUTINE_MAX_S:.0f} s: not run"
        )


def run_name(routine: str, now: float | None = None) -> str:
    """`<routine>-<MMDDHHMMSS>`, with -2, -3 … when that name has a tape or a document (the check is here, before the recording is made)."""
    base = f"{routine}-{time.strftime('%m%d%H%M%S', time.localtime(now))}"
    n = 1
    name = base
    while realrecord.tape_path(name).exists() or realrecord.doc_path(name).exists():
        n += 1
        name = f"{base}-{n}"
    return name
