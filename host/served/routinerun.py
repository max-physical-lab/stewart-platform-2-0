"""A saved routine as a run on the served machine: `{type: script, name: "routine", routine: <saved name>}` (host/served/realscripts.py start).

A saved routine is a compiled executable, immutable like machine code (host/routines/compiled.py): its table, the conditions it was compiled under and the
verdict of the walk that judged it, all in its id. A different amplitude is a different routine (planned, compiled and saved on /script.html). A run is
`f(saved routine)` and nothing else: the routine is read once (hwc.serve.routines.store `load`: its size and its id are checked) and that one object is
what the record's label and the host's run are given, so what was judged is what runs. The run's `params` carry only `{routine, id, n, dt_us}` (they go
into the event log, a refusal's words and the tape's meta; the table does not). The run is never slowed: a routine whose crank would have to turn faster
than the cap, or past the acceleration limit, was judged so at compile and is refused (`refuse`), so what a routine plays is what it was designed to play.

Every routine run is recorded, under `<routine>-<MMDDHHMMSS>` (the machine is in the manifest: `stamp_name`'s machine-stamped name can pass 64
characters on a real machine's serial)."""

from __future__ import annotations

import time
from collections.abc import Collection
from dataclasses import dataclass

from hwc.motor.rate import HOST_HZ
from hwc.serve.routines import store
from hwc.serve.routines.model import Routine

from host import routines
from host.rules.scriptmath import Script
from host.safety import admission

from . import realrecord, runbundle

NAME = "routine"  # the script name a command gives
MAX_S = realrecord.tap_limit_s(
    realrecord.TAP_BUDGET - realrecord.EVENTS_MAX * realrecord.EVENT_BYTES, HOST_HZ, realrecord.TICK_BYTES
)
ROUTINE_MAX_S = float(int(MAX_S))  # s of routine one recorded run holds in memory (docs: realrecord.tap_limit_s)


@dataclass(frozen=True)
class Loaded:
    """The routine a run is given: `id` is the SAVED routine's (the identity a run is filed under, and what its certificate is of)."""

    name: str
    id: str
    routine: Routine
    stamp: (
        dict | None
    )  # its conditions and verdict (host/routines/compiled.py); None: saved before routines carried them
    recipe: dict | None = (
        None  # the generator and parameters that made it: never read to run it, only to label the score's segments
    )

    @property
    def params(self) -> dict:
        return {"routine": self.name, "id": self.id, "n": self.routine.n, "dt_us": self.routine.dt_us}

    @property
    def meta(self) -> dict:
        """What the recording's meta adds (the manifest and the tape header read this key)."""
        return {"routine": {"name": self.name, "id": self.id}, **({"recipe": self.recipe} if self.recipe else {})}

    def script(self) -> Script:
        return self.routine.script(f"Routine {self.name}")


def resolve(msg: dict) -> Loaded:
    """The routine a script command names, loaded once. ValueError (the command's refusal): no name, none such, damaged."""
    name = store.check_name(msg.get("routine"))
    try:
        doc, r = routines.shelf().load(name)
    except FileNotFoundError as e:
        raise ValueError(str(e)) from e
    return Loaded(name, doc["id"], r, doc["compiled"], doc.get("recipe"))


def refuse(loaded: Loaded) -> None:
    """ValueError unless the run plays as it was compiled to: the compile's walk found every pose in the motion space, the crank within its speed and
    acceleration limits (k = 1.0 exactly: a run is never stretched), and the routine within what a recording holds. The verdict is the stamp's (host/routines/compiled.py):
    nothing is walked here."""
    assert loaded.stamp is not None
    got = loaded.stamp["check"]
    if (refused := admission.refusal(loaded.script().label, loaded.params, got)) is not None:
        raise refused
    if got["k"] > 1.0:
        raise ValueError(
            f"{loaded.script().label}: the crank would have to turn {got['k']:.2f}x past its limit (peak {got['peak']:.0f} deg/s of {got['cap']:.0f}, "
            f"acceleration {got['accel']:.0f} deg/s²): plan a gentler routine (a smaller amplitude or a lower frequency; a routine is never run slower than it was made): not run"
        )
    if loaded.routine.duration > ROUTINE_MAX_S:
        raise ValueError(
            f"{loaded.script().label}: {loaded.routine.duration:.1f} s of routine: a recorded run holds at most {ROUTINE_MAX_S:.0f} s: not run"
        )


def run_name(routine: str, now: float | None = None, taken: Collection[str] = frozenset()) -> str:
    """`<routine>-<MMDDHHMMSS>`, with -2, -3 … when that name is under way (`taken`: RecordingState.names), has a tape or has a document (the check is
    here, before the recording is made)."""
    base = f"{routine}-{time.strftime('%m%d%H%M%S', time.localtime(now))}"
    n = 1
    name = base
    while name in taken or runbundle.tape_file(name).exists() or realrecord.doc_path(name).exists():
        n += 1
        name = f"{base}-{n}"
    return name
