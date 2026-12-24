"""The calibration rows of the one verb table (host/contract/verbtable.py splices them in, in their order): the reads are free; the writes
and the drives are calrun's (lease, drives: dropped by Stop). Pure data: the Verb constructors and the names the rows use."""

from __future__ import annotations

from host.base.currents import CURRENT_MAX, CURRENT_MIN, CURRENT_PAGE_DEFAULT
from host.contract.verbs import Verb, args

LENS_SECONDS = (
    1,
    600,
)  # s: a hand-held lens recording's length (calrun.lens.record; the page and the host read it from hello.verbs)
LENS_SECONDS_DEFAULT = 120

CAL_ROWS: tuple[Verb, ...] = (
    # ---- calibration: the reads are free; the writes and the drives are calrun's (lease, drives: dropped by Stop) ----
    Verb(
        "cal",
        "status",
        lease="free",
        observe=True,
        paused_ok=True,
        cli="cal status",
        summary="the calibration file now: rev, zero (the encoder zeros), zeros (whether they are trusted), turns, trims, current_ma (the file's; "
        "current_live_ma is what the drives run, applied_rev the rev the hub loaded)",
    ),
    Verb(
        "cal",
        "history",
        lease="free",
        observe=True,
        paused_ok=True,
        args=args("limit?:int key?:str"),
        cli="cal history [--limit N] [--key K]",
        summary="the file's revs, newest last (`--limit N`: the newest N, 50 unless said, at most 200): actor, reason, keys written, and `changed` ({key: {from, to}} against the rev before, where the values are short; `long` names the other changed keys). `--key K` (e.g. zero): the newest N revs that wrote K, with its value before and after however long; K's first write says `initial: true`, not a change",
    ),
    Verb(
        "cal",
        "diff",
        lease="free",
        observe=True,
        paused_ok=True,
        args=args("a:int@ b:int@"),
        cli="cal diff A B",
        summary="what changed from rev A to rev B: {from, to, changed: {key: {from, to}}}; `cal history` already tells the short values, and `cal history --key K` one key's",
    ),
    Verb(
        "cal",
        "job",
        lease="free",
        observe=True,
        cli="cal job",
        summary="the current calibration job: its state and progress",
    ),
    Verb(
        "cal",
        "wiring",
        lease="free",
        cli="cal wiring",
        summary="the wiring check, no motion: link, firmware, CONFIG, each drive (ID, leg, bus), each bus's TEC/REC, encoders still (host/calrun/wiring.py)",
    ),
    Verb(
        "cal",
        "next",
        lease="free",
        observe=True,
        cli="cal next [--all|--no-all]",
        args=args("all?:bool"),
        summary="the bring-up's next step (step, title, human, gate); all=true: the whole list with each status (host/cal/bringup_steps: next_info, step_list)",
    ),
    # vision calibration (host/camera/visioncal.py): reading the camera drives no motor, so free; the machines' (a camera, camd)
    Verb(
        "cal",
        "vision",
        lease="free",
        paused_ok=True,
        args=args("since?:num"),
        cli="cal vision [--since T]",
        summary="the vision calibration: Live or not, and its rows after `since` (per leg true − read deg, rms, rms_px, corners, why)",
    ),
    Verb(
        "cal",
        "vision.live",
        lease="free",
        args=args("on:bool"),
        cli="cal vision-live --on|--no-on",
        summary="vision calibration Live (measure back to back, a timeline) or Off",
    ),
    Verb(
        "cal",
        "vision.measure",
        lease="free",
        cli="cal vision-measure",
        summary="one vision measurement now (its row comes in cal.vision)",
    ),
    Verb(
        "cal",
        "vision.still",
        lease="free",
        args=args("frames?:int"),
        cli="cal vision-still [--frames N]",
        summary="one still now, not judged: the encoders (rad) and camd's raw corners (ids, px) over N frames at rest (8..48; host/analysis/imurec.py's holds), or why there is none",
    ),
    Verb(
        "calrun",
        "vision.check",
        drives=True,
        lease="lease",
        power="off-or-stopped",
        cli="cal vision-check",
        summary="write the pending zeros from a camera still at rest (off or stopped; refused while on, nothing is stopped for it), without enabling "
        "or moving. Near home the write is trusted by the same commit; away from home it writes/proves the whole turns only (nothing written when "
        "they already match) and the fraction waits for a still near home. No pending zeros means no still. An injected doubt remains. Poll cal "
        "vision until busy is false, then read check. No page control sends it",
    ),
    Verb(
        "calrun",
        "vision.apply",
        drives=True,
        lease="lease",
        power="off-or-stopped",
        cli="cal vision-apply",
        summary="calibrate from two agreeing camera stills with the machine off or stopped (refused while on). Nothing moves, nothing is stopped "
        "for it. Near home every leg takes the camera's whole turn and fraction, trusted by the same write; away from home whole turns only (the "
        "fraction pending near home: zeros stay doubted). For a single still at rest use cal vision-check. Progress in cal vision. No page control sends it: `recalibrate` does all of it",
    ),
    Verb(
        "calrun",
        "recalibrate",
        drives=True,
        lease="lease",
        widget="recalibrate",
        cli="cal recalibrate",
        summary="recover the zeros from any pose, on or off: look with the camera, move home slowly, look again there, write the camera's zeros, "
        "then hold at home on trusted zeros. Turns the drives on and moves. Waits for the end and says it (`code`, `why`); any Stop ends it where "
        "it stands. Other driving verbs are refused while it runs; Release and Motor off end it",
    ),
    Verb(
        "calrun",
        "vision.follow",
        drives=True,
        lease="lease",
        only_ends=("on", (False,)),  # (off ends its increments, which turn the cranks)
        args=args("on:bool"),
        cli="cal vision-follow --on|--no-on",
        summary="Follow: vision Live on and its trusted rows trim each leg it sees off, as increments in any state (host/camera/visiontrim.py: "
        "the median of 6 rows past a 3-sigma deadband, any size; off: Live stays); its increments in cal.vision follow. No page control sends it",
    ),
    Verb(
        "calrun",
        "zeros.inject",
        drives=True,
        lease="lease",
        args=args("legs?:legs reason?:str"),
        cli="cal zeros-inject [--legs L] [--reason TEXT]",
        summary="the zeros doubted by injection (host/calrun/zerostate.py): Enable and the drives refuse it as a real doubt, shown as injected in "
        "readiness and frames; the store is not written; lifted by `cal zeros-clear` or a hub restart (every machine kind); no page control sends it",
    ),
    Verb(
        "calrun",
        "zeros.clear",
        drives=True,
        lease="lease",
        cli="cal zeros-clear",
        summary="lift an injected zeros doubt (calrun.zeros.inject) and nothing else: a real doubt still refuses; with no injection it does nothing; no page control sends it",
    ),
    Verb(
        "calrun",
        "dismiss",
        drives=True,
        lease="lease",
        widget="cal-dismiss",
        cli="cal dismiss",
        summary="dismiss the rotation alarm (`held` rotation_alarm: the plate IMU turned and the cranks did not) when the machine itself was turned: "
        "motion is allowed again, with no calibration; nothing moves, no zero is written and the drives stay as they are (stopped: `power enable` "
        "next). Refused for any other hold, and when a leg's position was lost since: `cal recalibrate`",
    ),
    Verb(
        "calrun",
        "job.stop",
        drives=True,
        lease="free",
        paused_ok=True,
        stop=True,
        widget="cal-job-stop",
        cli="cal job-stop",
        summary="stop the calibration job, or the lens record under way (camd's /stop: its frames so far kept); the job's state says stopped. Through emuadmit it also ends a paused emulator's pause (clock.pause(False)): a stop drives. The Machine window's Stop while a recalibration runs",
    ),
    Verb(
        "calrun",
        "step.run",
        drives=True,
        args=args("step:enum(host.calrun.caljobs:STEP_RUNS)@ name:slug@"),
        cli="cal step-run STEP NAME",
        summary="a bring-up step's analysis as a job: validate = the sim-vs-real gate, into the store. No page control sends it (the CLI: cal step-run)",
    ),
    Verb(
        "calrun",
        "fit",
        drives=True,
        args=args("step:enum(host.calrun.caljobs:FIT_STEPS)@ recs:str@"),
        cli="cal fit STEP RECS",
        summary="a fit of recorded boards (host.calrun.boardcal lens|selfcal, skipwatch baseline), as a job. No page control sends it",
    ),
    Verb(
        "calrun",
        "lens.record",
        drives=True,
        args=args(f"name:slug@ seconds?:int[{LENS_SECONDS[0]},{LENS_SECONDS[1]}]={LENS_SECONDS_DEFAULT}"),
        cli="cal lens-record NAME [--seconds S]",
        summary="camd records a lens run for the hand-held board (no machine moves). No page control sends it",
    ),
    Verb(
        "calrun",
        "restore",
        drives=True,
        power="off",
        args=args("rev:int@ expect_rev:int"),
        cli="cal restore REV --expect-rev N",
        summary="the file as it was at a rev, as a new rev (off only). No page control sends it",
    ),
    Verb(
        "calrun",
        "record",
        drives=True,
        lease="lease",
        args=args("step:str@ scale?:num collect?:bool"),
        cli="cal record STEP [--scale S] [--collect|--no-collect]",
        summary="one bring-up step recorded through the hub into runs/ (host/calrun/calrecord.py RECORDABLE; the others say why not). The machine state is per step, not in this row: h5 takes on or off only (calrecord.h5); the others are named there. No page control sends it (the CLI: cal record)",
    ),
    Verb(
        "calrun",
        "current",
        drives=True,
        power="off",
        args=args(f"ma:ma6[{CURRENT_MIN},{CURRENT_MAX}]={CURRENT_PAGE_DEFAULT}@ trial?:bool end?:bool"),
        cli="cal current MA [--trial|--no-trial] [--end|--no-end]",
        summary="the drives' working current (off only; host/calrun/calcurrent.py). No page control sends it",
    ),
    Verb(
        "calrun",
        "adopt",
        drives=True,  # (type-level: every calrun row)
        args=args("kind:enum(host.calrun.caladopt:KINDS)@ name:slug@"),
        cli="cal adopt KIND NAME",
        summary="store a measurement the system made, if it passed its gate (the hub holds the calibration, so it is the writer; host/calrun/caladopt.py). No page control sends it: `imurec level`, `imurec calibrate` and `ident.camlatency lamp --save` do",
    ),
    Verb(
        "calrun",
        "tilt.watch",
        drives=True,
        lease="lease",
        args=args("on:bool"),
        cli="cal tilt-watch --on|--no-on",
        summary="the IMU tilt watch (host/rules/zeroswatch.py), armed from the hub's start: at rest the plate IMU's tilt is held against the encoders' FK; CONFIRM_HOLDS looks in a row over the threshold doubt the zeros (Enable refused; the motor holds where it is while powered), told in status and on the page (logged whole to tiltwatch.jsonl). --no-on disarms until the next start. No page control sends it (the CLI: cal tilt-watch)",
    ),
)
