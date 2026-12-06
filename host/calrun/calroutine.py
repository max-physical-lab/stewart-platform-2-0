"""The bring-up recorders' motions, as saved routines: a recorder compiles the generator it needs (host/routines/compile.py: the same numbers, the same table
a person's plan would give), saves it under a name that carries its id (a routine is its id: the same one is saved once), and runs it through the one
script path with its own recording name (`record`; host/served/realcmd.py), so a step's tape is named as the analysers read it."""

from __future__ import annotations

from core import paths
from host.routines import compile as routine_compile
from host.routines import store
from host.routines.model import AXES, RoutineError


def saved(label: str, gen: str, params: dict) -> str:
    """The name of the saved routine of generator `gen` with `params` (ValueError: the generator refuses them): `<label>-<id's first 10>`, saved now if it
    is not saved yet (under this name, or under another one: then that one's)."""
    try:
        c = routine_compile.compile_routine(gen, params)
        name = f"{label}-{c.routine.id[:10]}"
        try:
            store.save(paths.routines_dir(), name, c.routine, c.recipe)
        except store.NameTaken as e:
            name = e.existing
        if store.meta(paths.routines_dir(), name)["id"] != c.routine.id:  # (the name carries 40 bits of the id: a taken name is this routine)
            raise RoutineError(f"routine name {name!r} is taken by another routine")
    except (RoutineError, FileNotFoundError) as e:
        raise ValueError(f"{gen} {params}: {e}") from e
    return name


def holds(poses, dwell: float, move: float) -> dict:
    """The waypoints generator's params for the plate taken through `poses` (mm, deg about home), a `move` s to each and `dwell` s held there (the pose-hold the
    camera stage and the leg mapping record: host/session/posehold.py windows says where each dwell is in script time)."""
    return {"points": [{**dict(zip(AXES, map(float, pose), strict=True)), "move": move, "dwell": dwell} for pose in poses]}


def play(hub, live, page, label: str, gen: str, params: dict, record: str, amp: float = 1.0) -> None:
    """Run `gen` with `params` (saved as above) at `amp` and record it as `record`: the hub's script path (calrecord.Hub.script)."""
    hub.script(live, page, {"type": "script", "name": "routine", "routine": saved(label, gen, params), "amp": amp, "record": record})
