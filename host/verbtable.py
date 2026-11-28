"""The rows of the one verb table (docs/unify-plan/12-verb-catalog.md §3; host/verbs.py derives everything from them).

A new verb is a row here and in 12, in the same commit; a row's name never changes (a new row replaces it). Import through host.verbs
(`verbs.rows()`): this module imports its types from there."""

from __future__ import annotations

from .verbs import ALL, BOTH, MACHINE, SIM, Verb, args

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
    Verb("mode", None, drives=True, args=args(f"mode:{MODE_ENUM}@"), widget="bar.modes", cli="mode NAME", agent_arm=True,
         summary="switch the mode", owner="P1.4"),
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
)
assert {v.type for v in VERBS if v.type in ("claim", "power", "mode")} and ALL  # (ALL: the default kinds)
