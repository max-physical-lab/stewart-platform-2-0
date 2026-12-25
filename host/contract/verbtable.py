"""The rows of the one verb table (host/contract/verbs.py derives everything from them; `uv run python -m host.client verbs` prints what the hub takes).

A new verb is a row here; a row's name never changes (a new row replaces it). Import through host.contract.verbs
(`verbs.rows()`): this module imports its types from there."""

from __future__ import annotations

from dataclasses import replace

from control.balltests import LEVELS, SECS
from host.base.rigdata import MOVE_SPEED
from host.contract.calrows import CAL_ROWS
from host.contract.modereg import RUNS
from host.contract.routinerows import ROWS as ROUTINE_ROWS
from host.contract.verbs import EMU, ClientOpt, Verb, args, register_rows
from host.rules.streamband import OMEGA, OMEGA_MAX, OMEGA_MIN
from host.world.actions import BALL_ACTIONS, SIM_HELP  # the world's hand and its disturbances: the verb rows name them

SIMULATED = frozenset({EMU})  # the simulated machine: a time to stop (pause, timescale), a world to touch (the hand)
MODE_ENUM = "enum(host.contract.modereg:MODES)"
TEST_ENUM = "enum(control.balltests:TESTS)"
TEST_NAMES = "|".join(f"{mode}1..{mode}{len(levels)}" for mode, levels in LEVELS.items())
BALANCE_MIN_S = 10.0  # s: the shortest trial that can pass (host/safety/ladder.py S1_MIN_SECS: tests/test_verbs.py pins it; ladder is not imported here, it pulls numpy)
BALANCE_OVERRUN_PCT = 0.75  # %: the trial's overrun ceiling (host/safety/ladder.py OVERRUN_MAX x 100: tests/test_ladder_overrun.py pins it)
EMU_LATE_PCT = 0.2  # %: the emulator's (EMU_LATE_MAX x 100: the same test pins it)
BALANCE_TRIAL_S = 20.0  # s: the trial a Balance press asks for (the page fills it; must be >= S1_MIN_SECS, host/safety/ladder.py: tests/test_verbs.py pins it)
# secs has no row bound: a row bound is inclusive and cannot say (0, TRIAL_MAX_S]; realmodes.parse is the one check for it.


def _power(action: str, **kw) -> Verb:
    return Verb("power", action, drives=True, widget=f"power.{action}", cli=f"power {action}", **kw)


def _sim(action: str, **kw) -> Verb:
    kw.setdefault("args", args("params?:params"))  # the CLI's k=v (host/client/cli.py: msg.update)
    kw.setdefault(
        "open_args", True
    )  # the page's fields are the world's (host/world/disturb.py, host/world/pitch.py): passed as given
    kw.setdefault("cli", f"sim {action} [k=v …]")
    kw.setdefault("kinds", SIMULATED)
    kw.setdefault(
        "summary", SIM_HELP[action]
    )  # what it takes and does (host/world/actions.py: the fields the hand accepts)
    return Verb("sim", action, route_by_action=True, **kw)


_ROWS: tuple[Verb, ...] = (
    # ---- the lease ----
    Verb(
        "claim",
        None,
        paused_ok=True,
        args=args("who?:str"),
        widget="lease.chip",
        cli="claim [--who S]",
        summary="take or renew the lease; every command that drives claims by itself (a client renews each leaseRenewS while it runs)",
    ),
    Verb(
        "claim",
        "take",
        lease="free",
        args=args("who?:str"),
        gui_only=("*",),
        widget="lease.take",
        cli_why="a person's two-step takeover from the playground; an agent claims when the lease lapses",
        summary="take the lease now, from whoever holds it (a person's, from the playground)",
    ),
    *(
        Verb(
            "hold",
            action,
            lease="free",
            paused_ok=True,
            args=args(spec),
            cli_why="`jobdesk real` is the one way to have the bench: it takes, renews and releases for what it runs (host/client/keeper.py)",
            summary=summary,
        )
        for action, spec, summary in (
            (
                None,
                "why:str who?:str ttl_s?:num[1,1800] scope?:enum(host.contract.verbs:SCOPES)",
                "take the bench for this connection's hold: others' commands are refused while it lives; scope motion: its own connections may send only the motion, observe and routine verbs",
            ),
            (
                "renew",
                "ttl_s?:num[1,1800]",
                "carry the hold on (a holder that stops renewing loses it, and the drives are released)",
            ),
            ("release", "", "let the bench go: the drives are released"),
        )
    ),
    Verb(
        "readiness",
        "get",
        lease="free",
        observe=True,
        paused_ok=True,
        args=args(f"mode?:{MODE_ENUM}@"),
        cli="readiness [MODE]",
        summary="which modes may run now, and why not (also hello.readiness): per mode `ok` and `missing` (code + why); `ok` true: none of these refuses it now. Every mode that moves needs the zeros trusted (a move home: the whole turns proven), the drives `on`, the pose known and no script running; balance also its calibration steps, camera, ball, tilt cap, planner and the deploy's stage. Not judged here, each refuses in its own words: the lease, a move under way, an Enable hold, a late host",
    ),
    Verb(
        "sense",
        None,
        lease="free",
        observe=True,
        paused_ok=True,
        client_opts=(ClientOpt("out", "str", "save the camera's picture now (JPEG) to FILE", "FILE"),),
        cli="sense [--out FILE]",
        summary="what the sensors say now, any time, whoever drives the machine: `imu` (the plate's roll and pitch against gravity `tilt_deg`, `accel_g`, `gyro_dps` in the plate's axes, `age_ms`; a running stream's newest sample, else one asked for), `ball` (idle or driven, by balance's own detector on a frame exposed now: `seen`, `xy_mm` on the plate, `radius_mm` measured from its size, `conf` (the detector's 0..1; null from the emulator's camera, which gives none), `t` and `age_ms` of the exposure; `pose_age_ms` only when the plate's pose of that time was worked out: how far the nearest known command is; the first read after a pause opens the camera, seconds; reads within 30 s reuse it) and `camera` (camd's health); a sensor that says nothing answers {why}. --out: the picture too",
    ),
    Verb(
        "job",
        None,
        lease="free",
        observe=True,
        paused_ok=True,
        data=True,
        args=args("job?:str@ list?:int[1,1000]"),  # (1000 records, ~1 kB each with their rows: an answer of ~1 MB)
        cli="job [JOB] [--list [N]]",
        summary="what became of a move or a park, from any client, across a hub restart (the job journal, <state>/jobs.jsonl): JOB, the id its `planned` reply (or its refusal, or `moved`) gave, answers {job, status, outcome, stopped, by, t, target, evidence}; with no JOB (or --list N) the newest N (10) of them, newest first, and `journal`: how far back it goes. `status`: running (sent by this hub run, not ended yet), ended (`outcome` done/short/stale/dropped, `stopped`: a Stop ended it), not_sent (refused before it was sent: `reason`), unknown (sent by an earlier hub run that ended before the move did: it may have moved, and what it did is not known; nothing fills it in later). `by`: the page, its role and its claimed name; `evidence`: the journal's rows. A read: any state, no lease, nothing sent; an id the journal does not hold is refused `not_found` with how far back it goes",
    ),
    # ---- power ----
    _power(
        "enable",
        summary="the drives on, holding where they stand. Drives that were off first move the plate about 3 mm out and back (under 2 s): each leg shows that its motor follows; one that does not is enabled again by itself, a few times at most, then the Enable ends in a fault that names it. A crank loose behind its motor is not seen by this. Also resumes a `stopped` machine, where it stands",
    ),
    _power(
        "release",
        urgent=True,
        only_ends=("*",),
        paused_ok=True,
        summary="the drives off: the platform is let go (any pose: 2.0's gearbox holds it by its friction); the lease holder's, and outside a fault not while a crank moves (`moving`); with the drives already off (after `park`, say) it is a success that sends nothing",
    ),
    _power(
        "stop",
        lease="free",
        urgent=True,
        stop_now=True,
        stop=True,
        paused_ok=True,
        summary="brake and hold (every page's; refused only with no G474 connected, `no_device`: nothing to brake)",
    ),
    _power("clear", summary="clear stall trips"),
    Verb(  # an agent's way to rehearse the recovery (#953): no widget: no page draws it
        "power",
        "inject",
        drives=True,
        cli="power inject",
        summary="a fault with nothing wrong (`injected`), taken only while the drives are on and the platform is at rest: the drives stay enabled at the measured pose, nothing is released, and `power enable` resumes. To rehearse the way out of a fault",
    ),
    Verb(
        "power",
        "reboot",
        drives=True,
        args=args("leg:leg@"),
        cli="power reboot LEG",
        summary="boot one leg's drive again (LEG 0-5: legs are numbered 0-5 everywhere; its crank angle unknown, its drive off and answering)",
    ),
    Verb(  # the 24 V to the drives through the G474's PE4 (host/machine/motorsupply.py): off always; on only idle with every drive off and past the off-dwell
        "power",
        "motor",
        drives=True,
        widget="power.motor",  # the Machine window's one switch (web/control/power.js): reads Motor on or Motor off by host.power.motor
        only_ends=("state", ("off",)),
        args=args("state:enum(host.machine.motorsupply:STATES)@"),
        cli="power motor on|off|ask",
        summary="the 24 V to the drives: off (always taken: the drives go silent at once), on (only idle, no drive on, past the off-dwell: the G474 refuses it), or ask; the G474 answers its own state",
    ),
    # ---- motion and modes ----
    Verb(
        "mode",
        None,
        drives=True,
        power="on",
        only_ends=("mode", RUNS),  # the host holds, under that name (host/served/realcmd.py mode); a trial starts
        args=args(
            f"mode:{MODE_ENUM}@ secs?:num scale?:num record?:slug base?:str at?:xy ctl?:str test?:{TEST_ENUM} seed?:int"
        ),
        widget="bar.modes",
        value_defaults=(("mode", "balance", "secs", BALANCE_TRIAL_S, "test"),),
        cli="mode NAME [--secs S] [--scale S] [--record NAME] [--base K] [--at X,Y] [--ctl K=V,…] "
        f"[--test {TEST_NAMES}] [--seed N]",
        summary=(  # (lines: `mode --help` keeps them; the first is the listing's)
            "switch the mode: only `balance` and `idle` need this verb.\n"
            "`move`, `stream` and `script` start from their own verbs. `mode` keeps naming the last one: `status.busy` says whether anything moves.\n"
            "\n"
            "balance is a ball trial. Example, the ball put down at -35,0 and brought to 20,10:\n"
            "  sim place xy=-35,0\n"
            "  mode balance --secs 14 --at 20,10 --record NAME\n"
            "- the ball must be on the plate first (on the real machine by hand; `sim place xy=X,Y` is where it STARTS). It rests only on a level plate.\n"
            "- --at X,Y is the GOAL the ball is brought to from the first tick (not where it is now), within the target's reach; default 0,0.\n"
            f"- --secs under {BALANCE_MIN_S:g} runs but never passes. --record NAME is used up even by a failed trial.\n"
            "- when its time is up the ball is brought to 0,0 and left at rest there on a level plate (5 s at most), which then holds (mode idle).\n"
            "- --test G4 --seed N runs a ball test instead of --secs: once the ball rests at 0,0 the hub plays the level's points (G) or path (F), or pushes the ball "
            f"itself (H), for {SECS:g} s; a contact with the rail fails it, a run the camera did not see is void (`trial.test`). "
            "`uv run python -m evals.balltests G` (or H, F) climbs the levels.\n"
            "- --ctl e=1.5,plan=0.3 sets this trial's balance law (control/balancer.py ControlSpec); its evidence is not kept.\n"
            f"- check `overrun` (late host ticks, <= {BALANCE_OVERRUN_PCT:g} %) fails a trial on a loaded computer.\n"
            "idle is taken at any power state."
        ),
    ),
    Verb(
        "target",
        None,
        drives=True,
        power="on",
        args=args("x:num@ y:num@"),
        cli="target X Y",
        summary="where the running Balance rests the ball (mm, plate frame), from its next tick; refused when no Balance runs or the point "
        "is beyond the reach (plate radius − S2's estimate margin − the approach overshoot: host/served/realtarget.py)",
    ),
    Verb(
        "ladder",
        "status",
        lease="free",
        paused_ok=True,
        cli="ladder",
        summary="the ladder's evidence on this machine: each stage's done scale, allowance and passed",
    ),
    Verb(
        "stream",
        None,
        drives=True,
        power="on",
        coalesced=True,
        args=args(f"target:pose omega?:num[{OMEGA_MIN:g},{OMEGA_MAX:g}]={OMEGA:g}"),
        widget="target.sliders",
        cli="stream --target x,y,z,roll,pitch,yaw [--omega W]",
        summary="Stream the target pose. Omega sets the filter bandwidth (rad/s) from this target on. Omit it to keep the current bandwidth.",
    ),
    Verb(
        "move",
        None,
        drives=True,
        power="on",
        args=args("target:pose speed?:num[0,1] dry?:bool"),
        widget="move.go",
        client_opts=(ClientOpt("no-wait", "flag", "return with the plan, not when the plate has arrived"),),
        cli="move --target x,y,z,roll,pitch,yaw|home [--speed S] [--dry|--no-dry] [--no-wait]",
        summary="Go: a certified move; the target is a pose (platform: mm and deg, comma-separated in the order x,y,z,roll,pitch,yaw; `home`: the hub's home pose); speed: the share (0, 1] of the rig's own budget the plan uses, "
        f"default {MOVE_SPEED['platform']:g} on the platform; dry: planned only. A platform target is absolute, not an offset: z too (home is `hello.home`, z about 32.5), so a few mm from home is home's z plus them. Its roll and pitch are the base's, not gravity's: `status.level` is the pair that is level to gravity (`stream` too; only `balance` adds it itself). "
        "The reply's `T` is the planned seconds, `Tmin` the shortest at full speed and `binding` the limit that sets it ({kind: speed|torque|accel, leg: 0-5, tau: 0-1, how far along the motion the limit bites}). A plate that tilts rolls a ball on it off (its reply does not say: `state.ball_gone` does)",
    ),
    Verb(
        "park",
        None,
        drives=True,
        power="on",
        only_ends=("after",),  # (when the idle park, the end of work, begins; without it, a move)
        unled=("after",),
        args=args("speed?:num[0,1] dry?:bool after?:num[0,86400]"),
        widget="power.park",
        cli="park [--speed S] [--dry|--no-dry] [--after S]",
        summary="Park, to put the machine away: a certified move to the park pose (x y z 0 0 135 mm, far above home, the cranks near upright where the load barely turns them; NOT home: `move --target home` goes home), then the drives released: the machine ends off, there is nothing more to release (a `power release` then is a success that sends nothing); to use it again `power enable` and go on (a trial and a script go home first). Nothing else releases at the end of work: every run ends holding where it is, and a hold left unused parks by itself (`status.park`: `in_s`; `waits_for`: the bench is held, counted from when that ends (a page that leads shows as `lease`, not here); `why_not`: it will not, and why, and `--after` does not change it). after: only say how long this hold, or the next, waits (`--after 3600`: more is coming; nothing moves); dry: planned only",
    ),
    Verb(
        "script",
        None,
        drives=True,
        power="on",
        args=args("name?:str@ record?:slug routine?:slug"),
        widget="script.run",
        cli="run [NAME] [--record ID] [--routine NAME]",
        summary=(
            "Run a saved routine at its compiled speed and amplitude (`run NAME`). To change the amplitude, "
            "use `routines compile`, then `routines save NAME --compiled ID`. A routine last judged under another setup is judged again first (seconds). "
            "The host takes the plate home first, by a certified way, and ends at the routine's last pose. "
            "A Stop on the way home ends the run. "
            "Every run is recorded under `--record ID` or a stamped name. Give that recording name to `runs get`. "
            f"Tracking numbers are valid only if no more than {BALANCE_OVERRUN_PCT:g} % of host ticks are late or skipped "
            f"(emulator {EMU_LATE_PCT:g} %). The run's checks and `ok` are judged independently. "
            "If the computer was overloaded, repeat the run under another name for usable tracking numbers. "
            "A new run is refused while one is under way."
        ),
    ),
    Verb(
        "script",
        "pause",
        drives=True,
        power="on",
        only_ends=("*",),
        cli="script pause",
        summary="pause the run (holds where it stands)",
    ),
    Verb(
        "script",
        "resume",
        drives=True,
        power="on",
        cli="script resume",
        summary="resume the run",
    ),
    Verb(
        "rec",
        "start",
        lease="free",
        args=args("name?:slug label?:str"),
        widget="rec.start",
        cli="rec start [--name N] [--label L]",
        summary="record the session from now, whatever the machine does (every tick, the camera's frames, the event log, each Stream target as it arrived) as a tape and a replay document, until rec end (at most 2 min)",
    ),
    Verb(
        "rec",
        "end",
        lease="free",
        paused_ok=True,
        widget="rec.end",
        cli="rec end",
        summary="end the session recording: its tape and its replay document are written (the pages are told: recorded)",
    ),
    Verb(
        "rec",
        "auto",
        lease="free",
        paused_ok=True,
        args=args("on:bool"),
        widget="rec.auto",
        cli="rec auto --on|--no-on",
        summary="the automatic recording on or off (kept over a restart; a frame's host.auto_record): it writes each stretch in which the machine moves, 2 s before to 2 s after, and gives way to `rec start`, a routine or a trial",
    ),
    Verb(
        "camd",
        "record",
        drives=True,
        args=args("name:slug@ mode:enum(vision.camd_modes:RECORD_MODES) seconds?:num[1,600]"),
        cli="camd record NAME --mode plate|lens|video [--seconds S]",
        summary="camd records now (plate stills, a lens record, or video), through the hub: the lease holder's command (#1212: control goes through the hub, reads stay direct). Refused while a hub recording holds the camera",
    ),
    Verb(
        "camd",
        "stop",
        drives=True,
        args=args("mode?:enum(vision.camd_modes:RECORD_MODES)"),
        cli="camd stop [--mode plate|lens|video]",
        summary="stop camd's recording (the one `camd record` started)",
    ),
    Verb(
        "camd",
        "profile",
        drives=True,
        args=args("name:enum(vision.camd_modes:PROFILE_NAMES)@"),
        cli="camd profile board|ball",
        summary="switch camd's profile (the camera reopens): refused while camd records or a reader is subscribed, so a switch never lands under a live view (#1212)",
    ),
    *ROUTINE_ROWS,  # (the routines' and the runs' rows: host/contract/routinerows.py)
    Verb(
        "stopScript",
        None,
        lease="free",
        paused_ok=True,
        stop_now=True,
        stop=True,
        widget="script.stop",
        cli="stop-script",
        summary="end the running script, another page's too",
    ),
    Verb(
        "ranges",
        None,
        lease="free",
        coalesced=True,
        args=args("pose:pose box?:vec"),
        widget=None,
        cli_why="the sliders' reachable intervals for the page; an agent uses the geom routes",
    ),
    # ---- the simulated world ----
    # (on the emulated machine too: pause and timescale act on its shared link clock (host/emu/emutime.py); the hand's ball actions and the
    # disturbances and a throw's preview go to the emulator's world (host/emu/emuworld.py); reset and kind open a new emulator (host/emu/emureset.py))
    _sim(
        "pause", pausing=True, paused_ok=False, args=args("on:bool"), widget="bar.pause", cli="sim pause --on|--no-on"
    ),
    _sim("timescale", paused_ok=True, args=args("k:num"), widget="bar.rate", cli="sim timescale --k K"),
    _sim("preview", lease="free", paused_ok=True, widget="pitcher.preview"),
    *(_sim(a, widget=f"pitcher.{a}") for a in BALL_ACTIONS),
    _sim("reset", widget="power.restart", cli="sim reset"),
    _sim("kind", args=args("kind:str@"), widget="pitcher.kind", cli="sim kind NAME"),
    _sim("disturb", widget="disturb.add"),
    _sim("stream", widget="disturb.stream"),
    Verb(
        "fw",
        "log",
        args=args("wait?:num"),
        cli="fw log [--wait S]",
        summary="the G474's console (LOG!: its last lines and counters), read with the drives off",
    ),
    Verb(
        "fw",
        "settle",
        args=args("wait?:num[0,60]"),
        cli="fw settle [--wait S]",
        summary="before a planned G474 reset (a flash): release the drives that hold, wait for the reads to come to rest, write that pose as the reference; answers whether it settled and the crank degrees before and after, never refuses",
    ),
    # ---- the ESP32-C3 behind the G474 (host/machine/espaux.py, espota.py): a line to it through the G474, its lines back, its firmware ----
    Verb(
        "esp",
        "send",
        args=args("text:str@ wait?:num[0,5]"),
        cli="esp send TEXT [--wait S]",
        summary="one line to the ESP32-C3 (its commands: firmware/esp32c3-link/src/main.cpp) and the lines it answers within wait s (0.5); switching its IMU stream (`imu <hz>`, `imu 0`) is refused: the stream's one owner is the hub's share, held with `esp hold`",
    ),
    Verb(
        "esp",
        "hold",
        cli="esp hold",
        summary="hold the ESP32-C3's IMU stream for this connection (host/served/recimu.py's share, the drive's and a recording's hold alike: taken at 200 Hz when off, left as found when on); given back by `esp release` or when this connection ends, so a crashed client cannot leave it on",
    ),
    Verb(
        "esp",
        "release",
        cli="esp release",
        summary="give back this connection's hold on the ESP32-C3's IMU stream (`esp hold`); the last holder out turns it off, every other holder's stream stays on",
    ),
    Verb(
        "esp",
        "flash",
        args=args("image:blob@"),
        cli="esp flash FILE",
        summary="a firmware image (.bin) to the ESP32-C3 through the G474, booted and confirmed (host/machine/espota.py; ~15 s); else it keeps the image it had",
    ),
    Verb(
        "esp",
        "lines",
        lease="free",
        observe=True,
        args=args("n?:int[1,1024]"),
        cli="esp lines [--n N]",
        summary="the ESP32-C3's last n lines (20), whenever they came",
    ),
    # ---- the cooling fan on the G474's PC7 MOSFET gate (host/machine/fan.py; the G474 answers with its own state) ----
    Verb(
        "fan",
        "set",
        coalesced=True,
        args=args("level:num[0,1]@"),
        widget="fan.set",
        cli="fan set LEVEL",
        summary="the cooling fan to level 0-1 (0 off; above it the fan's measured 11-18 % PWM window), and the state the G474 answers; no safety device: any state, the lease like esp send",
    ),
    Verb(
        "fan",
        "get",
        coalesced=True,
        lease="free",
        cli="fan get",
        summary="the cooling fan's state as the G474 reports it (target and pin duty, per mille; kick while the start-up runs)",
    ),
    # ---- the lamp on the G474's PE3 (host/machine/light.py): beside the camera, looking up at the plate ----
    Verb(
        "light",
        "set",
        coalesced=True,
        args=args("level:num[0,1]@ live?:bool"),
        widget="light.set",
        cli="light set LEVEL [--live|--no-live]",
        summary="the lamp to level 0-1 (its PWM duty; 0 off), and the level the G474 answers; it moves nothing: any state, the lease like esp send. live: a level on the way of a slider still moving, not kept as the one to come back to after a restart",
    ),
    Verb(
        "light",
        "get",
        coalesced=True,
        lease="free",
        cli="light get",
        summary="the lamp's level as the G474 reports it",
    ),
    *CAL_ROWS,
)

# the rows that move or calibrate: an absent machine (no G474 plugged in, host/machine/absent.py) refuses them (the real admit's device check)
NEEDS_DEVICE_TYPES = frozenset({"power", "mode", "move", "park", "script", "stopScript", "calrun", "stream"})
# the rows a hold of scope `motion` refuses (verbs.SCOPES): powering down, flashing (fw, esp), calibrating, zeroing, restoring, injecting; a stop (calrun.job.stop) and the reads stay everybody's
BENCH_ONLY = frozenset(
    {
        "power.release",
        "power.motor",
        "power.reboot",
        "power.inject",
        "fw.log",
        "fw.settle",
        "esp.send",
        "esp.hold",
        "esp.release",
        "esp.flash",
        "fan.set",
        "cal.vision.live",
        "cal.vision.measure",
        "cal.vision.still",
        *(v.name for v in CAL_ROWS if v.type == "calrun" and not v.stop),
    }
)
assert BENCH_ONLY <= {v.name for v in _ROWS}, sorted(
    BENCH_ONLY - {v.name for v in _ROWS}
)  # (a name that matches no row guards nothing)
VERBS: tuple[Verb, ...] = tuple(
    replace(
        v,
        needs_device=v.needs_device or v.type in NEEDS_DEVICE_TYPES,
        scope="bench" if v.name in BENCH_ONLY else v.scope,
    )
    for v in _ROWS
)
assert len({v.key for v in VERBS}) == len(VERBS), "a (type, action) row twice"
for t in {v.type for v in VERBS}:
    assert len({(v.drives, v.coalesced) for v in VERBS if v.type == t}) == 1, (
        f"{t}: drives / coalesced differ within the type"
    )
register_rows(VERBS)  # the table verbs.rows() reads (verbs.py cannot import this module: it imports Verb from there)
