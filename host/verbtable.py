"""The rows of the one verb table (docs/unify-plan/12-verb-catalog.md §3; host/verbs.py derives everything from them).

A new verb is a row here and in 12, in the same commit; a row's name never changes (a new row replaces it). Import through host.verbs
(`verbs.rows()`): this module imports its types from there."""

from __future__ import annotations

from .verbs import ALL, BOTH, CRANK, MACHINE, SIM, Verb, args

BALL_ACTIONS = ("place", "drop", "throw", "flick", "push", "remove")  # the world's hand (host/world.py)
DISTURB_ACTIONS = ("disturb", "undisturb", "stream")  # the world's disturbances (host/disturb.py)
MODE_ENUM = "enum(host.modereg:MODES)"
GESTURE = "a continuous gesture of the page's; an agent uses move or run"


def _power(action: str, **kw) -> Verb:
    return Verb("power", action, rigs=BOTH, drives=True, widget=f"power.{action}", cli=f"power {action}", owner="P1.1", **kw)


def _sim(action: str, **kw) -> Verb:
    kw.setdefault("args", args("params?:params"))
    kw.setdefault("cli", f"sim {action} [k=v …]")
    return Verb("sim", action, kinds=frozenset({SIM}), route_by_action=True, owner="existing", **kw)


VERBS: tuple[Verb, ...] = (
    # ---- the lease (12 §3.1) ----
    Verb("claim", None, rigs=BOTH, paused_ok=True, args=args("who?:str"), widget="lease.chip", cli="claim [--who S]", agent_arm=True,
         summary="take or renew the lease (a client sends one each leaseRenewS while it drives)", owner="P1.3"),
    Verb("claim", "take", rigs=BOTH, lease="free", args=args("who?:str"), gui_only=("*",), widget="lease.take",
         cli_why="a person's two-step takeover from the playground (U2); an agent claims when the lease lapses",
         summary="take the lease now, from whoever holds it (a person's, from the playground)", owner="P1.3b"),
    Verb("agent", "arm", kinds=MACHINE, rigs=BOTH, lease="free", paused_ok=True, args=args("minutes:int"), gui_only=("*",),
         widget="agent.arm", cli_why="only the user arms agents, from the playground (00-R16, U12)",
         summary="let agent connections drive this machine for 1..30 minutes (a person's, from the playground)", owner="P1.11"),
    Verb("readiness", "get", rigs=BOTH, lease="free", paused_ok=True, args=args(f"mode?:{MODE_ENUM}@"), cli="readiness [MODE]",
         summary="which modes may run now, and why not (08 §4.3; also hello.readiness)", owner="P1.4"),
    # ---- power (12 §3.2) ----
    _power("enable", agent_arm=True, summary="the drives on, holding where they stand"),
    _power("release", urgent=True, paused_ok=True, args=args("force?:bool hand_on_plate?:bool"), gui_only=("force", "hand_on_plate"),
           agent_arm=True, summary="the drives off: the platform is let go (guarded: level, known, at pose 0)"),
    _power("stop", lease="free", urgent=True, paused_ok=True, summary="brake and hold (every page's, never refused here)"),
    _power("clear", agent_arm=True, summary="clear stall trips"),
    Verb("power", "reboot", kinds=MACHINE, rigs=BOTH, drives=True, args=args("leg:leg@"), widget="power.reboot", cli="power reboot LEG",
         agent_arm=True, summary="boot one leg's drive again (its crank angle unknown, its drive off)", owner="P1.1"),
    # ---- motion and modes (12 §3.3) ----
    Verb("mode", None, drives=True, args=args(f"mode:{MODE_ENUM}@ secs?:num scale?:num record?:slug base?:str"), widget="bar.modes",
         cli="mode NAME [--secs S] [--scale S] [--record NAME] [--base K]", agent_arm=True,
         summary="switch the mode; balance on the real machine is a timed trial (08 §P5.5: secs, scale, record)", owner="P1.4"),
    Verb("ladder", "status", kinds=MACHINE, rigs=BOTH, lease="free", paused_ok=True, cli="ladder", owner="P5.5",
         summary="the ladder's evidence on this machine: each stage's done scale, allowance and passed (08 §4.4)"),
    Verb("stream", None, kinds=frozenset({SIM}), drives=True, coalesced=True, args=args("pose:pose"), widget="target.sliders",
         cli_why=GESTURE, summary="the sliders' target, streamed", owner="existing"),
    Verb("move", None, drives=True, args=args("target:pose speed?:num dry?:bool"), widget="move.go",
         cli="move --target x,y,z,r,p,w [--speed S] [--dry]", agent_arm=True, summary="Go: a certified move to a pose (dry: planned only)",
         owner="P1.2"),
    Verb("script", None, drives=True, args=args("name:str@ params?:params record?:slug"), widget="script.run",
         cli="run NAME [k=v …] [--record ID]", agent_arm=True, summary="run a script (record: tape it as a run)", owner="P1.2"),
    Verb("stopScript", None, lease="free", paused_ok=True, widget="script.stop", cli="stop-script", summary="end the running script",
         owner="P1.3"),
    Verb("ranges", None, kinds=frozenset({SIM}), lease="free", coalesced=True, args=args("pose:pose params?:params"), widget=None,
         cli_why="the sliders' reachable intervals for the page; an agent uses the geom routes", owner="existing"),
    Verb("return", None, kinds=frozenset({SIM}), args=args("distance?:num azimuth?:num height?:num"), widget="ret.aim",
         cli="return [--distance D] [--azimuth A] [--height H]", agent_arm=True, summary="Return's target (emu/real from P5.7)",
         owner="P1.2"),
    Verb("rally", None, kinds=frozenset({SIM}), args=args("params?:params"), widget="rally.aim", cli="rally [k=v …]", agent_arm=True,
         summary="Rally's wall (emu/real from P5.7)", owner="P1.2"),
    # ---- the simulated world (12 §3.4) ----
    _sim("pause", pausing=True, paused_ok=False, args=args("on:bool"), widget="bar.pause", cli="sim pause --on|--no-on"),
    _sim("timescale", paused_ok=True, args=args("k:num"), widget="bar.rate", cli="sim timescale --k K"),
    _sim("preview", lease="free", paused_ok=True, widget="pitcher.preview"),
    _sim("undisturb", lease="free", paused_ok=True, widget="disturb.off"),
    *(_sim(a, widget=f"pitcher.{a}") for a in BALL_ACTIONS),
    _sim("reset", cli="sim reset"),  # no widget: the page has no Reset (a new ball, sim.kind, rebuilds)
    _sim("kind", args=args("kind:str@"), widget="pitcher.kind", cli="sim kind NAME"),
    _sim("disturb", widget="disturb.add"),
    _sim("stream", widget="disturb.stream"),
    # ---- the crank-level rig (12 §3.6, P1.7): the legs' verbs, and the calibration verbs that act on the running machine ----
    Verb("legs", "start", kinds=MACHINE, rigs=frozenset({CRANK}), args=args("mode?:enum(host.crankrig.crankmap:LEG_MOVES) to?:num peak:num gate?:num traj?:traj dt?:num cmd_sha1?:str"),
         cli="legs start --traj FILE [--dt S] [--peak P] [--gate G]", agent_arm=True, summary="a run of the legs: arrive, roundtrip or a sampled trajectory",
         owner="P1.7"),
    Verb("legs", "pause", kinds=MACHINE, rigs=frozenset({CRANK}), cli="legs pause", agent_arm=True, summary="pause the run (holds where it stands)", owner="P1.7"),
    Verb("legs", "resume", kinds=MACHINE, rigs=frozenset({CRANK}), cli="legs resume", agent_arm=True, summary="resume the run", owner="P1.7"),
    Verb("legs", "move", kinds=MACHINE, rigs=frozenset({CRANK}), args=args("legs:legs@ theta:num@ peak?:num"), cli="legs move LEGS THETA [--peak P]",
         agent_arm=True, summary="move legs to a theta (min-jerk, at most peak deg/s)", owner="P1.7"),
    Verb("legs", "recover", kinds=MACHINE, rigs=frozenset({CRANK}), cli="legs recover", agent_arm=True,
         summary="the way out of a fault that needs no one at the machine (host/crankrig/recover.py)", owner="P1.7"),
    Verb("fw", "log", kinds=MACHINE, rigs=BOTH, args=args("wait?:num"), cli="fw log [--wait S]", agent_arm=True,
         summary="the G474's console (LOG!: its last lines and counters), read with the drives off (13 §A4)", owner="P1.9b"),
    # ---- calibration (12 §3.5, P3.5a): the reads are free; the writes and the drives are calrun's (lease, drives: dropped by Stop) ----
    Verb("cal", "status", kinds=ALL, rigs=BOTH, lease="free", cli="cal status", summary="the calibration file: rev, sign-off verdict, zero, turns, trims",
         owner="P3.5a"),
    Verb("cal", "history", kinds=ALL, rigs=BOTH, lease="free", args=args("limit?:int"), cli="cal history [--limit N]",
         summary="the file's revs, newest last (actor, reason, keys)", owner="P3.5a"),
    Verb("cal", "diff", kinds=ALL, rigs=BOTH, lease="free", args=args("a:int@ b:int@"), cli="cal diff A B",
         summary="what changed between two revs (keys: the old and new values)", owner="P3.5a"),
    Verb("cal", "job", kinds=ALL, rigs=BOTH, lease="free", cli="cal job", summary="the current calibration job: its state and progress (06 P3.5b)",
         owner="P3.5b"),
    Verb("cal", "next", kinds=ALL, rigs=BOTH, lease="free", cli="cal next [--all]", args=args("all?:bool"),
         summary="the bring-up's next step (step, title, human, gate); all=true: the whole list with each status (ident/steps: next_info, step_list; 06 P3.5a)", owner="P3.5a"),
    Verb("calrun", "step.run", kinds=MACHINE, rigs=BOTH, drives=True, args=args("step:enum(host.caljobs:STEP_RUNS)@ name:slug@"),
         cli="cal step-run STEP NAME", summary="a bring-up step's analysis as a job: validate = the sim-vs-real gate, into the store (13 A8)",
         owner="P2.10"),
    Verb("calrun", "fit", kinds=MACHINE, rigs=BOTH, drives=True, args=args("step:enum(host.caljobs:FIT_STEPS)@ recs:str@"),
         cli="cal fit STEP RECS", summary="a fit of recorded boards (ident.boardcal lens|selfcal, skipwatch baseline), as a job (06 P3.5b)",
         owner="P3.5b"),
    Verb("calrun", "lens.record", kinds=MACHINE, rigs=BOTH, drives=True, args=args("name:slug@ seconds?:int"),
         cli="cal lens-record NAME [--seconds S]", summary="camd records a lens run for the hand-held board (no machine moves; 06 P3.5b)", owner="P3.5b"),
    Verb("calrun", "signoff", kinds=MACHINE, rigs=BOTH, drives=True, args=args("statement:str basis:str expect_rev:int"), gui_only=("*",),
         cli_why="U3 (2026-11-28): a sign-off is the user's own act, at the playground only", summary="the operator's sign-off of the wiring (calsign.signoff)",
         owner="P3.5a"),
    Verb("calrun", "restore", kinds=MACHINE, rigs=BOTH, drives=True, args=args("rev:int@ expect_rev:int"), cli="cal restore REV --expect-rev N",
         agent_arm=True, summary="the file as it was at a rev, as a new rev (off only; a sign-off is not restored)", owner="P3.5a"),
    Verb("calrun", "board.record", kinds=MACHINE, rigs=frozenset({CRANK}), drives=True, lease="lease", args=args("name:slug@ scale?:num"),
         cli="cal board-record NAME [--scale K]", agent_arm=True,
         summary="the board calibration's still poses, driven by the hub (06 P3.6; the crank-level rig: the catalog's 'platform' is P3.6's own note)", owner="P3.6"),
    Verb("calrun", "record", kinds=MACHINE, rigs=BOTH, drives=True, lease="lease",
         args=args("step:str@ scale?:num collect?:bool"), cli="cal record STEP [--scale S] [--collect]", agent_arm=True,
         summary="one bring-up step recorded through the hub into runs/ (host/calrecord.py RECORDABLE; the others say why not)", owner="P3.5c"),
    Verb("calrun", "trim", kinds=MACHINE, rigs=frozenset({CRANK}), drives=True, args=args("leg:leg@ deg:num@"), cli="cal trim LEG DEG", agent_arm=True,
         summary="move one leg's zero by DEG (|deg| <= 2) while it is on", owner="P1.7"),
    Verb("calrun", "current", kinds=MACHINE, rigs=BOTH, drives=True, args=args("ma:ma6@"), cli="cal current MA", agent_arm=True,
         summary="the drives' working current (off only)", owner="P1.7"),
    Verb("calrun", "zero.apply", kinds=MACHINE, rigs=BOTH, drives=True,
         args=args("source:enum(host.calverbs:ZERO_SOURCES) legs:legs truth_deg?:deg6 expect_rev:int keep_fraction?:bool"),
         cli="cal zero --source S --legs L [--truth-deg a,b,c,d,e,f] --expect-rev N [--keep-fraction]", agent_arm=True,
         summary="make legs read the given theta (host/rezero.py: the only re-zero)", owner="P1.7"),
    Verb("calrun", "skip.watch", kinds=MACHINE, rigs=frozenset({CRANK}), drives=True, lease="lease", args=args("on:bool apply?:bool"), cli="cal skip-watch --on|--no-on [--apply]",
         summary="the skip monitor: each landing at pose 0 is checked with two stills; with apply, an agreeing skip waits for zero.apply source skip (never automatic; 06 P3.7)",
         owner="P3.7"),
    # ---- the shadow (12 §3.1, P2.4c): beside the real machine when SP2_SHADOW=1 at start; refused when the session has none ----
    Verb("shadow", "on", kinds=MACHINE, lease="free", cli="shadow on", summary="the shadow beside this machine: on (tap and child)", owner="P2.4c"),
    Verb("shadow", "off", kinds=MACHINE, lease="free", cli="shadow off", summary="the shadow off: the tap comes off, the child idles", owner="P2.4c"),
)
assert {v.type for v in VERBS if v.type in ("claim", "power", "mode")} and ALL  # (ALL: the default kinds)
