"""The rows of the one verb table (host/contract/verbs.py derives everything from them; `uv run python -m host.client verbs` prints what the hub takes).

A new verb is a row here; a row's name never changes (a new row replaces it). Import through host.contract.verbs
(`verbs.rows()`): this module imports its types from there."""

from __future__ import annotations

from dataclasses import replace

from host.base.currents import CURRENT_MAX, CURRENT_MIN, CURRENT_PAGE_DEFAULT
from host.contract.routinerows import ROWS as ROUTINE_ROWS
from host.contract.verbs import BOTH, CRANK, EMU, Verb, args
from host.rules.streamband import OMEGA, OMEGA_MAX, OMEGA_MIN
from host.world.actions import BALL_ACTIONS  # the world's hand and its disturbances: the verb rows name them

SIMULATED = frozenset({EMU})  # the simulated machine: a time to stop (pause, timescale), a world to touch (the hand)
MODE_ENUM = "enum(host.contract.modereg:MODES)"
BALANCE_TRIAL_S = 20.0  # s: the trial a Balance press asks for (the page fills it; must be >= S1_MIN_SECS, host/safety/ladder.py: tests/test_verbs.py pins it)
# secs has no row bound: a row bound is inclusive and cannot say (0, TRIAL_MAX_S]; realmodes.parse is the one check for it.
LENS_SECONDS = (1, 600)  # s: a hand-held lens recording's length (calrun.lens.record; the page and the host read it from hello.verbs)
LENS_SECONDS_DEFAULT = 120
GESTURE = "a continuous gesture of the page's; an agent uses move or run"


def _power(action: str, **kw) -> Verb:
    return Verb("power", action, rigs=BOTH, drives=True, widget=f"power.{action}", cli=f"power {action}", **kw)


def _sim(action: str, **kw) -> Verb:
    kw.setdefault("args", args("params?:params"))  # the CLI's k=v (host/client/cli.py: msg.update)
    kw.setdefault("open_args", True)  # the page's fields are the world's (host/world/disturb.py, host/world/pitch.py): passed as given
    kw.setdefault("cli", f"sim {action} [k=v …]")
    kw.setdefault("kinds", SIMULATED)
    return Verb("sim", action, route_by_action=True, **kw)


_ROWS: tuple[Verb, ...] = (
    # ---- the lease ----
    Verb(
        "claim",
        None,
        rigs=BOTH,
        paused_ok=True,
        args=args("who?:str"),
        widget="lease.chip",
        cli="claim [--who S]",
        summary="take or renew the lease (a client sends one each leaseRenewS while it drives)",
    ),
    Verb(
        "claim",
        "take",
        rigs=BOTH,
        lease="free",
        args=args("who?:str"),
        gui_only=("*",),
        widget="lease.take",
        cli_why="a person's two-step takeover from the playground; an agent claims when the lease lapses",
        summary="take the lease now, from whoever holds it (a person's, from the playground)",
    ),
    Verb("readiness", "get", rigs=BOTH, lease="free", paused_ok=True, args=args(f"mode?:{MODE_ENUM}@"), cli="readiness [MODE]", summary="which modes may run now, and why not (also hello.readiness)"),
    # ---- power ----
    _power("enable", summary="the drives on, holding where they stand"),
    _power("release", urgent=True, paused_ok=True, summary="the drives off: the platform is let go (any pose: 2.0's gearbox holds it by its friction)"),
    _power("stop", lease="free", urgent=True, stop_now=True, stop=True, paused_ok=True, summary="brake and hold (every page's, never refused here)"),
    _power("clear", summary="clear stall trips"),
    Verb("power", "recover", rigs=frozenset({CRANK}), drives=True, cli="power recover", summary="the way out of a fault that needs no one at the machine (host/safety/recover.py)"),
    Verb(
        "power", "reboot", rigs=BOTH, drives=True, args=args("leg:leg@"), widget="power.reboot", cli="power reboot LEG", summary="boot one leg's drive again (its crank angle unknown, its drive off)"
    ),
    # ---- motion and modes ----
    Verb(
        "mode",
        None,
        drives=True,
        power="on",
        args=args(f"mode:{MODE_ENUM}@ secs?:num scale?:num record?:slug base?:str"),
        widget="bar.modes",
        value_defaults=(("mode", "balance", "secs", BALANCE_TRIAL_S),),
        cli="mode NAME [--secs S] [--scale S] [--record NAME] [--base K]",
        summary="switch the mode; balance on the real machine is a timed trial (secs, scale, record). power is the strictest of its values: idle takes any state (host/served/realcmd.mode has no state check; the page reads mode:idle as any)",
    ),
    Verb("ladder", "status", rigs=BOTH, lease="free", paused_ok=True, cli="ladder", summary="the ladder's evidence on this machine: each stage's done scale, allowance and passed"),
    Verb(
        "stream",
        None,
        drives=True,
        power="on",
        coalesced=True,
        rigs=BOTH,
        args=args(f"target:pose|deg6|num omega?:num[{OMEGA_MIN:g},{OMEGA_MAX:g}]={OMEGA:g}"),
        widget="target.sliders",
        cli_why=GESTURE,
        summary="the sliders' target, streamed (the platform's pose; the crank-level rig's theta, one or six); omega: the stream filter's bandwidth "
        "(rad/s) from this target on, left out: the filter keeps its own (host/rules/streamband.py: its range is the filter's integration). "
        "Crank rig: a stopped machine refuses it (its pose is dropped by the stopped tick; rigengine.stream_target); refused while a move or a run is under way (press-then-refuse, known gap)",
    ),
    Verb(
        "move",
        None,
        drives=True,
        power="on",
        rigs=BOTH,
        args=args("target:pose|deg6|num legs?:legs speed?:num[0,1] dry?:bool"),
        widget="move.go",
        cli="move --target x,y,z,r,p,w [--legs L] [--speed S] [--dry]",
        summary="Go: a certified move; the target is a pose (platform) or the crank-level rig's theta (one, or six); dry: planned only",
    ),
    Verb(
        "script",
        None,
        drives=True,
        power="on",
        crank_power="on-or-stopped",
        rigs=BOTH,
        args=args("name?:str@ traj?:traj dt?:num to?:num peak?:num gate?:num cmd_sha1?:str replay_of?:str params?:params record?:slug routine?:slug amp?:num"),
        widget="script.run",
        cli="run [NAME] [--traj FILE --dt S] [--to T] [--peak P] [--gate G] [k=v …] [--record ID] | run routine --routine NAME [--amp A]",
        summary="run a script: a registry script (its params), a saved routine (`run routine --routine NAME`, amp 0<amp≤1 its dry-run multiplier (the table's, a routine is not on the ladder); always recorded, never slowed: refused past the crank's limits), or on the crank-level rig arrive, roundtrip, or a sampled traj (record: tape it). Crank rig: a stopped machine is enabled first (rigengine.start_run); a run under way refuses at the press (known gap: press-then-refuse)",
    ),
    Verb("script", "pause", drives=True, power="on", rigs=BOTH, cli="script pause", summary="pause the run (holds where it stands; the one script clock on both rigs)"),
    Verb("script", "resume", drives=True, power="on", rigs=BOTH, cli="script resume", summary="resume the run (the one script clock on both rigs)"),
    Verb(
        "rec",
        "start",
        lease="free",
        args=args("name?:slug label?:str"),
        widget="rec.start",
        cli="rec start [--name N] [--label L]",
        summary="record the session from now, whatever the machine does (every tick, the camera's frames, the event log, each Stream target as it arrived) as a tape and a replay document, until rec end (at most 2 min)",
    ),
    Verb("rec", "end", lease="free", paused_ok=True, widget="rec.end", cli="rec end", summary="end the session recording: its tape and its replay document are written (the pages are told: recorded)"),
    Verb(
        "runs",
        "list",
        rigs=BOTH,
        lease="free",
        paused_ok=True,
        widget="runs.list",
        cli="runs list",
        summary="the recorded runs, newest first (name, label, kind, how it ended, duration, sizes), told to this page: {type: runs, runs}",
    ),
    Verb(
        "runs",
        "delete",
        rigs=BOTH,
        lease="lease",
        args=args("name:slug@"),
        widget="runs.delete",
        cli="runs delete NAME",
        summary="move a recorded run (its tape, replay document and manifest) to the state's trash folder (never an unlink), the replay list made again, the catalogue told to every page",
    ),
    *ROUTINE_ROWS,  # (the routines: host/contract/routinerows.py)
    Verb("stopScript", None, rigs=BOTH, lease="free", paused_ok=True, stop_now=True, stop=True, widget="script.stop", cli="stop-script", summary="end the running script"),
    Verb("ranges", None, lease="free", coalesced=True, args=args("pose:pose box?:vec"), widget=None, cli_why="the sliders' reachable intervals for the page; an agent uses the geom routes"),
    # ---- the simulated world ----
    # (on the emulated machine too: pause and timescale act on its shared link clock (host/emu/emutime.py); the hand's ball actions and the
    # disturbances and a throw's preview go to the emulator's world (host/emu/emuworld.py); reset and kind open a new emulator (host/emu/emureset.py))
    _sim("pause", pausing=True, paused_ok=False, args=args("on:bool"), widget="bar.pause", cli="sim pause --on|--no-on"),
    _sim("timescale", paused_ok=True, args=args("k:num"), widget="bar.rate", cli="sim timescale --k K"),
    _sim("preview", lease="free", paused_ok=True, widget="pitcher.preview"),
    _sim("undisturb", lease="free", paused_ok=True, widget="disturb.off"),
    *(_sim(a, widget=f"pitcher.{a}") for a in BALL_ACTIONS),
    _sim("reset", cli="sim reset"),  # no widget: the page has no Reset (a new ball, sim.kind, rebuilds)
    _sim("kind", args=args("kind:str@"), widget="pitcher.kind", cli="sim kind NAME"),
    _sim("disturb", widget="disturb.add"),
    _sim("stream", widget="disturb.stream"),
    # ---- the crank-level rig: the legs' verbs, and the calibration verbs that act on the running machine ----
    Verb("fw", "log", rigs=BOTH, args=args("wait?:num"), cli="fw log [--wait S]", summary="the G474's console (LOG!: its last lines and counters), read with the drives off"),
    # ---- the ESP32-C3 behind the G474 (host/machine/realesp.py, espflash.py): a line to it through the G474, its lines back, its firmware ----
    Verb(
        "esp",
        "send",
        rigs=BOTH,
        args=args("text:str@ wait?:num[0,5]"),
        cli="esp send TEXT [--wait S]",
        summary="one line to the ESP32-C3 (its commands: firmware/esp32c3-link/src/main.cpp) and the lines it answers within wait s (0.5)",
    ),
    Verb(
        "esp",
        "flash",
        rigs=BOTH,
        args=args("image:blob@"),
        cli="esp flash FILE",
        summary="a firmware image (.bin) to the ESP32-C3 through the G474, booted and confirmed (host/machine/espflash.py; ~15 s); else it keeps the image it had",
    ),
    Verb("esp", "lines", rigs=BOTH, lease="free", args=args("n?:int[1,1024]"), cli="esp lines [--n N]", summary="the ESP32-C3's last n lines (20), whenever they came"),
    # ---- calibration: the reads are free; the writes and the drives are calrun's (lease, drives: dropped by Stop) ----
    Verb("cal", "status", rigs=BOTH, lease="free", paused_ok=True, widget="cal-header", cli="cal status", summary="the calibration file: rev, zero, turns, trims"),
    Verb(
        "cal",
        "history",
        rigs=BOTH,
        lease="free",
        paused_ok=True,
        args=args("limit?:int"),
        widget="cal-history",
        cli="cal history [--limit N]",
        summary="the file's revs, newest last (actor, reason, keys)",
    ),
    Verb(
        "cal",
        "diff",
        rigs=BOTH,
        lease="free",
        paused_ok=True,
        args=args("a:int@ b:int@"),
        widget="cal-history",
        cli="cal diff A B",
        summary="what changed between two revs (keys: the old and new values)",
    ),
    Verb("cal", "job", rigs=BOTH, lease="free", cli="cal job", summary="the current calibration job: its state and progress"),
    Verb(
        "cal",
        "wiring",
        rigs=BOTH,
        lease="free",
        cli="cal wiring",
        widget="cal-wiring",
        summary="the wiring check, no motion: link, firmware, CONFIG, each drive (ID, leg, bus), each bus's TEC/REC, encoders still (host/calrun/wiring.py)",
    ),
    Verb(
        "cal",
        "next",
        rigs=BOTH,
        lease="free",
        cli="cal next [--all]",
        args=args("all?:bool"),
        summary="the bring-up's next step (step, title, human, gate); all=true: the whole list with each status (host/cal/bringup_steps: next_info, step_list)",
    ),
    # vision calibration (host/camera/visioncal.py): reading the camera drives no motor, so free; the machines' (a camera, camd)
    Verb(
        "cal",
        "vision",
        rigs=BOTH,
        lease="free",
        paused_ok=True,
        args=args("since?:num"),
        cli="cal vision [--since T]",
        summary="the vision calibration: Live or not, and its rows after `since` (per leg true − read deg, rms, rms_px, corners, why)",
    ),
    Verb(
        "cal",
        "vision.live",
        rigs=BOTH,
        lease="free",
        args=args("on:bool"),
        widget="cal-vision-live",
        cli="cal vision-live --on|--no-on",
        summary="vision calibration Live (measure back to back, a timeline) or Off",
    ),
    Verb("cal", "vision.measure", rigs=BOTH, lease="free", widget="cal-vision-measure", cli="cal vision-measure", summary="one vision measurement now (its row comes in cal.vision)"),
    Verb(
        "cal",
        "vision.still",
        rigs=BOTH,
        lease="free",
        args=args("frames?:int"),
        cli="cal vision-still [--frames N]",
        summary="one still now, not judged: the encoders (rad) and camd's raw corners (ids, px) over N frames at rest (8..48; host/analysis/geomrec.py's stills), or why there is none",
    ),
    Verb(
        "cal",
        "vision.tau",
        rigs=BOTH,
        lease="free",
        widget="cal-vision-tau",
        cli="cal vision-tau",
        summary="the camera's time offset τ from the motion Live streamed (host/camera/visiondelay.py): Live on and the cranks moving with an accelerating "
        "motion; a measured τ is used by the rows from then on (cal.vision's tau: s, sd_s, lag)",
    ),
    Verb(
        "calrun",
        "vision.apply",
        rigs=BOTH,
        drives=True,
        lease="lease",
        power="off-or-stopped",
        widget="cal-vision-apply",
        cli="cal vision-apply",
        summary="calibrate from the camera: the legs it sees off by the skip limit or more re-zeroed to where it sees them, then checked "
        "(host/camera/visionzero.py: two stills, rezero, one more still; off or stopped, refused on (calwrites.zero_from_truth), nothing moves); progress in cal.vision",
    ),
    Verb(
        "calrun",
        "vision.follow",
        rigs=BOTH,
        drives=True,
        lease="lease",
        args=args("on:bool"),
        widget="cal-vision-follow",
        cli="cal vision-follow --on|--no-on",
        summary="Follow: vision Live on and its trusted rows trim each leg it sees off, as increments in any state (host/camera/visiontrim.py: "
        "the median of 6 rows past a 3-sigma deadband, any size; off: Live stays); its increments in cal.vision follow",
    ),
    Verb(
        "calrun",
        "job.stop",
        rigs=BOTH,
        drives=True,
        lease="free",
        paused_ok=True,
        stop=True,
        widget="cal-job-stop",
        cli="cal job-stop",
        summary="stop the calibration job, or the lens record under way (camd's /stop: its frames so far kept); the job's state says stopped. Through emuadmit it also ends a paused emulator's pause (clock.pause(False)): a stop drives. The Calibrate card's Stop, shown while a job or a lens record runs (the CLI cal job-stop too)",
    ),
    Verb(
        "calrun",
        "step.run",
        rigs=BOTH,
        drives=True,
        args=args("step:enum(host.calrun.caljobs:STEP_RUNS)@ name:slug@"),
        cli="cal step-run STEP NAME",
        summary="a bring-up step's analysis as a job: validate = the sim-vs-real gate, into the store. No page control sends it (the CLI: cal step-run)",
    ),
    Verb(
        "calrun",
        "fit",
        rigs=BOTH,
        drives=True,
        args=args("step:enum(host.calrun.caljobs:FIT_STEPS)@ recs:str@"),
        widget="cal-fit-<step>",
        cli="cal fit STEP RECS",
        summary="a fit of recorded boards (host.calrun.boardcal lens|selfcal, skipwatch baseline), as a job",
    ),
    Verb(
        "calrun",
        "lens.record",
        rigs=BOTH,
        drives=True,
        args=args(f"name:slug@ seconds?:int[{LENS_SECONDS[0]},{LENS_SECONDS[1]}]={LENS_SECONDS_DEFAULT}"),
        widget="cal-lens-record",
        cli="cal lens-record NAME [--seconds S]",
        summary="camd records a lens run for the hand-held board (no machine moves)",
    ),
    Verb(
        "calrun",
        "restore",
        rigs=BOTH,
        drives=True,
        power="off",
        args=args("rev:int@ expect_rev:int"),
        widget="cal-restore",
        cli="cal restore REV --expect-rev N",
        summary="the file as it was at a rev, as a new rev (off only)",
    ),
    Verb(
        "calrun",
        "board.record",
        rigs=frozenset({CRANK}),
        drives=True,
        lease="lease",
        args=args("name:slug@ scale?:num"),
        cli="cal board-record NAME [--scale K]",
        summary="the board calibration's still poses, driven by the hub (crank-level rig). The live state must be off, on or stopped (boardrec.LIVE_STATES: a fault refuses). No page control sends it (the CLI: cal board-record)",
    ),
    Verb(
        "calrun",
        "record",
        rigs=BOTH,
        drives=True,
        lease="lease",
        args=args("step:str@ scale?:num collect?:bool"),
        cli="cal record STEP [--scale S] [--collect]",
        summary="one bring-up step recorded through the hub into runs/ (host/calrun/calrecord.py RECORDABLE; the others say why not). The machine state is per step, not in this row: h5 takes on or off only (calrecord.h5); the others are named there. No page control sends it (the CLI: cal record)",
    ),
    Verb(
        "calrun",
        "trim",
        rigs=BOTH,
        drives=True,
        crank_power="on",
        args=args("leg:leg[0,5]@ deg:num[-2,2]@"),
        widget="cal-trim-<leg>±",
        cli="cal trim LEG DEG",
        summary="move one leg's zero by DEG (|deg| <= 2, not 0): an increment, taken in any state on the platform rig (host/calrun/caltrim.py; the crank rig: while it is on, and not while a run or a move is under way: calwrites.trim refuses those at the press, after the page sent it (known gap: press-then-refuse))",
    ),
    Verb(
        "calrun",
        "current",
        rigs=frozenset({CRANK}),
        drives=True,
        power="off",
        args=args(f"ma:ma6[{CURRENT_MIN},{CURRENT_MAX}]={CURRENT_PAGE_DEFAULT}@"),
        widget="cal-current",
        cli="cal current MA",
        summary="the drives' working current (off only; the crank-level rig only: the platform refuses it)",
    ),
    Verb(
        "calrun",
        "zero.apply",
        rigs=BOTH,
        drives=True,
        power="off-or-stopped",
        widget="cal-zero-apply-<source>",
        args=args("source:enum(host.calrun.calwrites:ZERO_SOURCES) legs:legs truth_deg?:deg6 expect_rev?:int keep_fraction?:bool"),
        cli="cal zero --source S --legs L [--truth-deg a,b,c,d,e,f] [--expect-rev N] [--keep-fraction]",
        summary="make legs read the given theta (host/calrun/rezero.py: the only re-zero)",
    ),
    Verb(
        "calrun",
        "skip.watch",
        rigs=frozenset({CRANK}),
        drives=True,
        lease="lease",
        args=args("on:bool apply?:bool"),
        cli="cal skip-watch --on|--no-on [--apply]",
        summary="the skip monitor: each landing at pose 0 is checked with two stills; with apply, an agreeing skip waits for zero.apply source skip (never automatic). No page control sends it (the CLI: cal skip-watch)",
    ),
    # ---- the shadow: beside the real machine when SP2_SHADOW=1 at start; refused when the session has none ----
    Verb("shadow", "on", lease="free", cli="shadow on", summary="the shadow beside this machine: on (tap and child)"),
    Verb("shadow", "off", lease="free", cli="shadow off", summary="the shadow off: the tap comes off, the child idles"),
)

# the rows that move or calibrate: an absent machine (no G474 plugged in, host/machine/absent.py) refuses them (the real admit's device check)
NEEDS_DEVICE_TYPES = frozenset({"power", "mode", "move", "script", "stopScript", "calrun", "stream"})
VERBS: tuple[Verb, ...] = tuple(replace(v, needs_device=True) if v.type in NEEDS_DEVICE_TYPES else v for v in _ROWS)
