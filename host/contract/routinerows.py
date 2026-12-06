"""The `routines` rows of the verb table (host/contract/verbtable.py splices them in): compile a generator's parameters, read, save and delete a
routine. The handler is host/served/realroutines.py; the routines are host/routines/ (docs/architecture.md).

On the platform rig only (a routine is a path of the plate; the crank-level rig has none). Not in `NEEDS_DEVICE_TYPES`: nothing here drives or calibrates
(a compile walks the certify worker's own motion space, a save writes a file); an absent G474 does not stop planning. None of them touches the machine, so
none takes the lease or a power state (`lease="free"`, `power="any"`, taken paused): the routines page plans with no one driving, and the catalogue is one
folder for every hub (SP2_ROUTINES_DIR, deploy/svc-env.sh; host/routines/store.py keeps two hubs' writes apart). Running a routine is the `script` verb's."""

from __future__ import annotations

from host.contract.verbs import Verb, args

ROWS: tuple[Verb, ...] = (
    Verb(
        "routines",
        "compile",
        lease="free",
        paused_ok=True,  # a plan drives nothing: it is asked at each pause in editing, paused or not
        args=args("gen:str@ params:json req?:int"),
        cli="routines compile GEN --params FILE",
        summary="compile a generator's parameters (an object: --params FILE) to a routine and judge it about home (the motion space, the crank's speed and acceleration at amp 1); answered later, "
        "to the asking page: {type: routines, action: compiled|superseded|interrupted, id, req, ok, data|error} (progress words come before, without id/ok). Not run, not saved. A newer compile of the "
        "same page replaces one under way (the older is answered superseded)",
    ),
    Verb(
        "routines",
        "get",
        lease="free",
        paused_ok=True,
        args=args("name:slug@"),
        cli="routines get NAME",
        summary="a saved routine's document (id, size, spacing, peak, recipe, a small preview), answered to this page: {type: routines, action: got, data: {routine}}",
    ),
    Verb(
        "routines",
        "list",
        lease="free",
        paused_ok=True,
        args=args(""),
        cli="routines list",
        summary="every saved routine of this hub's catalogue (the document of each, and `state` unrun|ran, `runs` a count, `last`), answered to this page: {type: routines, action: listed, data: {routines}}",
    ),
    Verb(
        "routines",
        "save",
        lease="free",
        paused_ok=True,
        args=args("name:slug@ compiled:str"),
        cli="routines save NAME --compiled ID",
        summary="save the routine a compile answered with (`compiled`: its id; this hub keeps the last few) as NAME. A name that is taken, or a routine already saved, is refused with the name it is under",
    ),
    Verb(
        "routines",
        "delete",
        lease="free",
        paused_ok=True,
        args=args("name:slug@"),
        cli="routines delete NAME",
        summary="move a saved routine's two files to the routines folder's .trash (never an unlink); the runs it made keep their record of it",
    ),
)
