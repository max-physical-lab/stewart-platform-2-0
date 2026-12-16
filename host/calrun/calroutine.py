"""The bring-up recorders' motions, as saved routines: a recorder compiles the generator it needs through the hub's one compile (host/served/realroutines.py
build: the same numbers, the same table, the same walk and stamp a person's plan on /script.html would give), saves it under a name that carries its id (a
compiled routine is its id: the same one is saved once), and runs it through the one script path with its own recording name (`record`; host/served/
realcmd.py), so a step's tape is named as the analysers read it."""

from __future__ import annotations

from core import paths
from host.routines import compiled, store
from host.routines.model import AXES, RoutineError


def saved(live, label: str, gen: str, params: dict) -> str:
    """The name of the saved compiled routine of generator `gen` with `params` on this hub (ValueError: the generator refuses them, or the compile fails):
    `<label>-<id's first 10>`, saved now if it is not saved yet (under this name, or under another one: then that one's)."""
    b = live.routines.build(gen, params)
    rid = compiled.id_of(b.routine.id, b.stamp)
    name = f"{label}-{rid[:10]}"
    try:
        store.save(paths.routines_dir(), name, b.routine, b.recipe, b.stamp)
    except store.NameTaken as e:
        name = e.existing
    except RoutineError as e:
        raise ValueError(f"{gen} {params}: {e}") from e
    if (
        store.meta(paths.routines_dir(), name)["id"] != rid
    ):  # (the name carries 40 bits of the id: a taken name is this routine)
        raise ValueError(f"{gen} {params}: routine name {name!r} is taken by another routine")
    return name


def holds(poses, dwell: float, move: float) -> dict:
    """The waypoints generator's params for the plate taken through `poses` (mm, deg about home), a `move` s to each and `dwell` s held there (the pose-hold the
    camera stage and the leg mapping record: host/session/posehold.py windows says where each dwell is in script time)."""
    return {
        "points": [{**dict(zip(AXES, map(float, pose), strict=True)), "move": move, "dwell": dwell} for pose in poses]
    }


def play(hub, live, page, label: str, gen: str, params: dict, record: str) -> None:
    """Run `gen` with `params` (saved as above) and record it as `record`: the hub's script path (calrecord.Hub.script). A dry run at a smaller scale is another
    routine (the generator's own `scale`), not a multiplier on this one."""
    hub.script(
        live, page, {"type": "script", "name": "routine", "routine": saved(live, label, gen, params), "record": record}
    )
