"""The rows of the one verb table (docs/unify-plan/12-verb-catalog.md §3; host/verbs.py derives everything from them).

A new verb is a row here and in 12, in the same commit; a row's name never changes (a new row replaces it). Import through host.verbs
(`verbs.rows()`): this module imports its types from there."""

from __future__ import annotations

from dataclasses import replace

from .currents import CURRENT_MAX, CURRENT_MIN, CURRENT_PAGE_DEFAULT
from .verbs import ALL, BOTH, CRANK, EMU, MACHINE, SIM, Verb, args

BALL_ACTIONS = ("place", "drop", "throw", "flick", "push", "remove")  # the world's hand (host/world.py)
SIMULATED = frozenset({SIM, EMU})  # the simulated machines: a time to stop (pause, timescale), a world to touch (the hand)
DISTURB_ACTIONS = ("disturb", "undisturb", "stream")  # the world's disturbances (host/disturb.py)
MODE_ENUM = "enum(host.modereg:MODES)"
GESTURE = "a continuous gesture of the page's; an agent uses move or run"


def _power(action: str, **kw) -> Verb:
    return Verb("power", action, rigs=BOTH, drives=True, widget=f"power.{action}", cli=f"power {action}", owner="P1.1", **kw)


def _sim(action: str, **kw) -> Verb:
    kw.setdefault("args", args("params?:params"))
    kw.setdefault("cli", f"sim {action} [k=v …]")
    kw.setdefault("kinds", frozenset({SIM}))
    return Verb("sim", action, route_by_action=True, owner="existing", **kw)


_ROWS: tuple[Verb, ...] = (
    # ---- the lease (12 §3.1) ----
    Verb("claim", None, rigs=BOTH, paused_ok=True, args=args("who?:str"), widget="lease.chip", cli="claim [--who S]",
         summary="take or renew the lease (a client sends one each leaseRenewS while it drives)", owner="P1.3"),
    Verb("claim", "take", rigs=BOTH, lease="free", args=args("who?:str"), gui_only=("*",), widget="lease.take",
         cli_why="a person's two-step takeover from the playground (U2); an agent claims when the lease lapses",
         summary="take the lease now, from whoever holds it (a person's, from the playground)", owner="P1.3b"),
    Verb("readiness", "get", rigs=BOTH, lease="free", paused_ok=True, args=args(f"mode?:{MODE_ENUM}@"), cli="readiness [MODE]",
         summary="which modes may run now, and why not (08 §4.3; also hello.readiness)", owner="P1.4"),
    # ---- power (12 §3.2) ----
    _power("enable", summary="the drives on, holding where they stand"),
    _power("release", urgent=True, paused_ok=True, args=args("force?:bool hand_on_plate?:bool"), gui_only=("force", "hand_on_plate"), summary="the drives off: the platform is let go (guarded: level, known, at pose 0)"),
    _power("stop", lease="free", urgent=True, paused_ok=True, summary="brake and hold (every page's, never refused here)"),
    _power("clear", summary="clear stall trips"),
    Verb("power", "recover", kinds=MACHINE, rigs=frozenset({CRANK}), drives=True, cli="power recover",
         summary="the way out of a fault that needs no one at the machine (host/recover.py)", owner="P1.14b2"),
    Verb("power", "reboot", kinds=MACHINE, rigs=BOTH, drives=True, args=args("leg:leg@"), widget="power.reboot", cli="power reboot LEG", summary="boot one leg's drive again (its crank angle unknown, its drive off)", owner="P1.1"),
    # ---- motion and modes (12 §3.3) ----
    Verb("mode", None, drives=True, args=args(f"mode:{MODE_ENUM}@ secs?:num scale?:num record?:slug base?:str"), widget="bar.modes",
         cli="mode NAME [--secs S] [--scale S] [--record NAME] [--base K]",
         summary="switch the mode; balance on the real machine is a timed trial (08 §P5.5: secs, scale, record)", owner="P1.4"),
    Verb("ladder", "status", kinds=MACHINE, rigs=BOTH, lease="free", paused_ok=True, cli="ladder", owner="P5.5",
         summary="the ladder's evidence on this machine: each stage's done scale, allowance and passed (08 §4.4)"),
    Verb("stream", None, drives=True, coalesced=True, rigs=BOTH, args=args("target:pose|deg6|num"), widget="target.sliders",
         cli_why=GESTURE, summary="the sliders' target, streamed (the sim's pose; the crank-level rig's theta, one or six; the platform's real stream is not built yet)",
         owner="P1.14b2"),
    Verb("move", None, drives=True, rigs=BOTH, args=args("target:pose|deg6|num legs?:legs speed?:num[0,1] dry?:bool"), widget="move.go",
         cli="move --target x,y,z,r,p,w [--legs L] [--speed S] [--dry]",
         summary="Go: a certified move; the target is a pose (platform) or the crank-level rig's theta (one, or six); dry: planned only",
         owner="P1.2"),
    Verb("script", None, drives=True, rigs=BOTH, args=args("name?:str@ traj?:traj dt?:num to?:num peak?:num gate?:num cmd_sha1?:str params?:params record?:slug"),
         widget="script.run", cli="run [NAME] [--traj FILE --dt S] [--to T] [--peak P] [--gate G] [k=v …] [--record ID]",
         summary="run a script: a registry script (its params), or on the crank-level rig arrive, roundtrip, or a sampled traj (record: tape it)",
         owner="P1.2"),
    Verb("script", "pause", drives=True, rigs=BOTH, kinds=MACHINE, cli="script pause",
         summary="pause the run (holds where it stands; the one script clock on both rigs)", owner="P1.14b2"),
    Verb("script", "resume", drives=True, rigs=BOTH, kinds=MACHINE, cli="script resume",
         summary="resume the run (the one script clock on both rigs)", owner="P1.14b2"),
    Verb("stopScript", None, lease="free", paused_ok=True, widget="script.stop", cli="stop-script", summary="end the running script",
         owner="P1.3"),
    Verb("ranges", None, lease="free", coalesced=True, args=args("pose:pose params?:params"), widget=None,
         cli_why="the sliders' reachable intervals for the page; an agent uses the geom routes", owner="existing"),
    # ---- the simulated world (12 §3.4) ----
    # (on the emulated machine too: pause and timescale act on its shared link clock (host/emutime.py); the hand's ball actions and the
    # disturbances and a throw's preview go to the emulator's world (host/emuworld.py); reset and kind open a new emulator (host/emureset.py))
    _sim("pause", kinds=SIMULATED, pausing=True, paused_ok=False, args=args("on:bool"), widget="bar.pause", cli="sim pause --on|--no-on"),
    _sim("timescale", kinds=SIMULATED, paused_ok=True, args=args("k:num"), widget="bar.rate", cli="sim timescale --k K"),
    _sim("preview", kinds=SIMULATED, lease="free", paused_ok=True, widget="pitcher.preview"),
    _sim("undisturb", kinds=SIMULATED, lease="free", paused_ok=True, widget="disturb.off"),
    *(_sim(a, kinds=SIMULATED, widget=f"pitcher.{a}") for a in BALL_ACTIONS),
    _sim("reset", kinds=SIMULATED, cli="sim reset"),  # no widget: the page has no Reset (a new ball, sim.kind, rebuilds)
    _sim("kind", kinds=SIMULATED, args=args("kind:str@"), widget="pitcher.kind", cli="sim kind NAME"),
    _sim("disturb", kinds=SIMULATED, widget="disturb.add"),
    _sim("stream", kinds=SIMULATED, widget="disturb.stream"),
    # ---- the crank-level rig (12 §3.6, P1.7): the legs' verbs, and the calibration verbs that act on the running machine ----
    Verb("fw", "log", kinds=MACHINE, rigs=BOTH, args=args("wait?:num"), cli="fw log [--wait S]",
         summary="the G474's console (LOG!: its last lines and counters), read with the drives off (13 §A4)", owner="P1.9b"),
    # ---- calibration (12 §3.5, P3.5a): the reads are free; the writes and the drives are calrun's (lease, drives: dropped by Stop) ----
    Verb("cal", "status", kinds=ALL, rigs=BOTH, lease="free", cli="cal status", summary="the calibration file: rev, zero, turns, trims",
         owner="P3.5a"),
    Verb("cal", "history", kinds=ALL, rigs=BOTH, lease="free", args=args("limit?:int"), cli="cal history [--limit N]",
         summary="the file's revs, newest last (actor, reason, keys)", owner="P3.5a"),
    Verb("cal", "diff", kinds=ALL, rigs=BOTH, lease="free", args=args("a:int@ b:int@"), cli="cal diff A B",
         summary="what changed between two revs (keys: the old and new values)", owner="P3.5a"),
    Verb("cal", "job", kinds=ALL, rigs=BOTH, lease="free", cli="cal job", summary="the current calibration job: its state and progress (06 P3.5b)",
         owner="P3.5b"),
    Verb("cal", "next", kinds=ALL, rigs=BOTH, lease="free", cli="cal next [--all]", args=args("all?:bool"),
         summary="the bring-up's next step (step, title, human, gate); all=true: the whole list with each status (ident/steps: next_info, step_list; 06 P3.5a)", owner="P3.5a"),
    # vision calibration (user 11-30, host/visioncal.py): reading the camera drives no motor, so free; the machines' (a camera, camd)
    Verb("cal", "vision", kinds=MACHINE, rigs=BOTH, lease="free", args=args("since?:num"), cli="cal vision [--since T]",
         summary="the vision calibration: Live or not, and its rows after `since` (per leg true − read deg, rms, rms_px, corners, why)", owner="11-30"),
    Verb("cal", "vision.live", kinds=MACHINE, rigs=BOTH, lease="free", args=args("on:bool"), cli="cal vision-live --on|--no-on",
         summary="vision calibration Live (measure back to back, a timeline) or Off", owner="11-30"),
    Verb("cal", "vision.measure", kinds=MACHINE, rigs=BOTH, lease="free", cli="cal vision-measure",
         summary="one vision measurement now (its row comes in cal.vision)", owner="11-30"),
    Verb("cal", "vision.tau", kinds=MACHINE, rigs=BOTH, lease="free", cli="cal vision-tau",
         summary="the camera's time offset τ from the motion Live streamed (host/visiondelay.py): Live on and the cranks moving with an accelerating "
                 "motion; a measured τ is used by the rows from then on (cal.vision's tau: s, sd_s, lag)", owner="12-01"),
    Verb("calrun", "vision.apply", kinds=MACHINE, rigs=BOTH, drives=True, lease="lease", cli="cal vision-apply",
         summary="calibrate from the camera: the legs it sees off by the skip limit or more re-zeroed to where it sees them, then checked "
                 "(host/visionzero.py: two stills, rezero, one more still; off or stopped, nothing moves); progress in cal.vision", owner="11-30"),
    Verb("calrun", "vision.follow", kinds=MACHINE, rigs=BOTH, drives=True, lease="lease", args=args("on:bool"), cli="cal vision-follow --on|--no-on",
         summary="Follow: vision Live on and its trusted rows trim each leg it sees off, as increments in any state (host/visiontrim.py: "
                 "the median of 6 rows past a 3-sigma deadband, any size; off: Live stays); its increments in cal.vision follow", owner="11-30"),
    Verb("calrun", "step.run", kinds=MACHINE, rigs=BOTH, drives=True, args=args("step:enum(host.caljobs:STEP_RUNS)@ name:slug@"),
         cli="cal step-run STEP NAME", summary="a bring-up step's analysis as a job: validate = the sim-vs-real gate, into the store (13 A8)",
         owner="P2.10"),
    Verb("calrun", "fit", kinds=MACHINE, rigs=BOTH, drives=True, args=args("step:enum(host.caljobs:FIT_STEPS)@ recs:str@"),
         cli="cal fit STEP RECS", summary="a fit of recorded boards (ident.boardcal lens|selfcal, skipwatch baseline), as a job (06 P3.5b)",
         owner="P3.5b"),
    Verb("calrun", "lens.record", kinds=MACHINE, rigs=BOTH, drives=True, args=args("name:slug@ seconds?:int"),
         cli="cal lens-record NAME [--seconds S]", summary="camd records a lens run for the hand-held board (no machine moves; 06 P3.5b)", owner="P3.5b"),
    Verb("calrun", "restore", kinds=MACHINE, rigs=BOTH, drives=True, args=args("rev:int@ expect_rev:int"), cli="cal restore REV --expect-rev N", summary="the file as it was at a rev, as a new rev (off only)", owner="P3.5a"),
    Verb("calrun", "board.record", kinds=MACHINE, rigs=frozenset({CRANK}), drives=True, lease="lease", args=args("name:slug@ scale?:num"),
         cli="cal board-record NAME [--scale K]",
         summary="the board calibration's still poses, driven by the hub (06 P3.6; the crank-level rig: the catalog's 'platform' is P3.6's own note)", owner="P3.6"),
    Verb("calrun", "record", kinds=MACHINE, rigs=BOTH, drives=True, lease="lease",
         args=args("step:str@ scale?:num collect?:bool"), cli="cal record STEP [--scale S] [--collect]",
         summary="one bring-up step recorded through the hub into runs/ (host/calrecord.py RECORDABLE; the others say why not)", owner="P3.5c"),
    Verb("calrun", "trim", kinds=MACHINE, rigs=BOTH, drives=True, args=args("leg:leg[0,5]@ deg:num[-2,2]@"), cli="cal trim LEG DEG",
         summary="move one leg's zero by DEG (|deg| <= 2, not 0): an increment, taken in any state on the platform rig (host/caltrim.py; the crank rig: while it is on)",
         owner="P1.7"),
    Verb("calrun", "current", kinds=MACHINE, rigs=BOTH, drives=True, args=args(f"ma:ma6[{CURRENT_MIN},{CURRENT_MAX}]={CURRENT_PAGE_DEFAULT}@"), cli="cal current MA",
         summary="the drives' working current (off only)", owner="P1.7"),
    Verb("calrun", "zero.apply", kinds=MACHINE, rigs=BOTH, drives=True,
         args=args("source:enum(host.calwrites:ZERO_SOURCES) legs:legs truth_deg?:deg6 expect_rev?:int keep_fraction?:bool"),
         cli="cal zero --source S --legs L [--truth-deg a,b,c,d,e,f] [--expect-rev N] [--keep-fraction]",
         summary="make legs read the given theta (host/rezero.py: the only re-zero)", owner="P1.7"),
    Verb("calrun", "skip.watch", kinds=MACHINE, rigs=frozenset({CRANK}), drives=True, lease="lease", args=args("on:bool apply?:bool"), cli="cal skip-watch --on|--no-on [--apply]",
         summary="the skip monitor: each landing at pose 0 is checked with two stills; with apply, an agreeing skip waits for zero.apply source skip (never automatic; 06 P3.7)",
         owner="P3.7"),
    # ---- the shadow (12 §3.1, P2.4c): beside the real machine when SP2_SHADOW=1 at start; refused when the session has none ----
    Verb("shadow", "on", kinds=MACHINE, lease="free", cli="shadow on", summary="the shadow beside this machine: on (tap and child)", owner="P2.4c"),
    Verb("shadow", "off", kinds=MACHINE, lease="free", cli="shadow off", summary="the shadow off: the tap comes off, the child idles", owner="P2.4c"),
)
assert {v.type for v in _ROWS if v.type in ("claim", "power", "mode")} and ALL  # (ALL: the default kinds)

# the rows that move or calibrate: an absent machine (no G474 plugged in, host/absent.py) refuses them (the real admit's device check)
NEEDS_DEVICE_TYPES = frozenset({"power", "mode", "move", "script", "stopScript", "calrun", "stream"})
VERBS: tuple[Verb, ...] = tuple(replace(v, needs_device=True) if v.type in NEEDS_DEVICE_TYPES else v for v in _ROWS)
