"""The `routines` rows of the verb table (host/contract/verbtable.py splices them in): compile a generator's parameters, read, list, save and delete a
routine; and the `runs` rows (list, delete: the recorded runs' catalogue and the trash), which share their kind: data only. The handler is host/served/realroutines.py; the routines are host/routines/ (docs/architecture.md).

The routines are on the platform rig only (a routine is a path of the plate; the crank-level rig has none); the runs' rows are on both rigs. Not in `NEEDS_DEVICE_TYPES`: nothing here drives or calibrates
(a compile walks the certify worker's own motion space, a save writes a file); an absent G474 does not stop planning. None of them touches the machine, so
none takes the lease or a power state (`lease="free"`, `power="any"`, taken paused): the routines page plans with no one driving, and the catalogue is one
folder for every hub (SP2_ROUTINES_DIR, deploy/hooks/env.sh; host/routines/store.py keeps two hubs' writes apart). Running a routine is the `script` verb's."""

from __future__ import annotations

from host.contract.verbs import BOTH, ClientOpt, Verb, args

ROWS: tuple[Verb, ...] = (
    Verb(
        "routines",
        "compile",
        lease="free",
        paused_ok=True,
        data=True,  # a plan drives nothing: it is asked at each pause in editing, paused or not
        args=args("gen:str@ params:json req?:int"),
        client_opts=(
            ClientOpt("full", "flag", "print the preview, recipe and stamp too (the command line leaves them out)"),
            ClientOpt("tol", "num", "the worst tracking error wanted: `predicted.holds` says whether it is predicted to hold", "MM"),
        ),
        cli="routines compile GEN --params JSON|FILE|k=v [--req N] [--full] [--tol MM]",  # GEN: brown | excite | sweep | wave | waypoints (host/routines/generators/__init__.py; tests/test_routine_generators.py keeps this list)
        summary="compile a generator's parameters (an object: --params as JSON in place, a FILE holding it, or k=v pairs for its numbers and names; `{}` takes the defaults; `compile --help` lists every generator's parameters and defaults) to a routine and walk it once about home (the motion space, the crank's speed and acceleration) and stamp it with this machine's conditions: a compiled routine, with its own id (the table and the stamp; a recompile for another setup is another routine, never an edit); answered later, "
        "to the asking page: {type: routines, action: compiled|superseded|interrupted, id, req, ok, data|error} (progress words come before, without id/ok). Not run, not saved. On a simulated hub the command line adds `predicted`: the tracking error of a run of it, whole and per segment (a waypoint's move and dwell), from the simulated machine, so a speed can be picked without running (`--tol MM`: whether it holds, judged with a margin for what a recording reads above it; a long routine is predicted only with it; the real machine's hub runs no simulation: ask with --hub sim). A newer compile of the "
        "same page replaces one under way (the older is answered superseded). GEN is one of brown, excite, sweep, wave, waypoints (a wrong name is refused with the list)",
    ),
    Verb(
        "routines",
        "get",
        lease="free",
        observe=True,
        paused_ok=True,
        data=True,
        args=args("name:slug@"),
        cli="routines get NAME",
        summary="a saved routine's document (id, size, spacing, peak, recipe, a small preview, the conditions it was compiled under: `compiled` and `conditions`, a line), answered to this page: {type: routines, action: got, data: {routine}}",
    ),
    Verb(
        "routines",
        "list",
        lease="free",
        observe=True,
        paused_ok=True,
        data=True,
        args=args(""),
        cli="routines list",
        summary="every saved routine of this hub's catalogue (the document of each, with the `conditions` it was compiled under in a line, and `state` unrun|ran, `runs` a count, `last`), answered to this page: {type: routines, action: listed, data: {routines}}",
    ),
    Verb(
        "routines",
        "save",
        lease="free",
        paused_ok=True,
        data=True,
        args=args("name:slug@ compiled:str"),
        cli="routines save NAME --compiled ID",
        summary="save the routine a compile answered with (`compiled`: its id; this hub keeps the last few) as NAME, with the conditions it was compiled under. A name that is taken by another routine is refused; the same compiled routine already saved (under this name or another) is not stored twice, and the command line answers it with the name it is under: `result.name` is the one `run --routine` takes",
    ),
    Verb(
        "routines",
        "delete",
        lease="free",
        paused_ok=True,
        data=True,
        args=args("name:slug@"),
        cli="routines delete NAME",
        summary="move a saved routine's two files to the routines folder's .trash (never an unlink); the runs it made keep their record of it",
    ),
    Verb(
        "runs",
        "list",
        rigs=BOTH,
        lease="free",
        observe=True,
        paused_ok=True,
        data=True,
        widget="runs.list",
        client_opts=(
            ClientOpt("name", "str", "only the runs whose name holds TEXT", "TEXT"),
            ClientOpt("last", "num", "only the N newest", "N"),
        ),
        cli="runs list [--name TEXT] [--last N]",
        summary="the recorded runs, newest first (the message also carries the saved routines), told to this page: {type: runs, runs, routines}; the CLI waits for and prints it: per run its name, how it ended, duration, routine, worst and rms tracking error and whether they count. With --full, also the saved routines, per run its label, kind and sizes, and: `ended` (how it finished: done, stopped, lost, ...) and `trip` (null when it ran to its end, else the same words: a guard trip or fault ends a run; `unknown: ...` when the recording holds no end), `tracking` (its score: host/base/tracking.py; `track_mm.at_s` and `read.age_ms.at_s` say when the worst was; `read.legs_ms[i]` is leg i's own read age (legs are numbered 0-5 everywhere) and `read.oldest_legs` the leg numbers whose reads were oldest, a tie listing all); `at` is the recording file's time in epoch seconds, and the digits after the routine's name are its local MMDDHHMMSS, not the run's start, `events` (how many lines of the session's event log it kept: commands sent and what the machine said, not only faults); the whole recording is `runs get NAME`",
    ),
    Verb(
        "runs",
        "delete",
        rigs=BOTH,
        lease="free",
        paused_ok=True,
        data=True,
        args=args("name:slug@"),
        widget="runs.delete",
        cli="runs delete NAME",
        summary="move a recorded run (its tape, replay document and manifest) to the state's trash folder (never an unlink), the replay list made again, the catalogue told to every page. Data, not the machine: no lease, any power state",
    ),
)
