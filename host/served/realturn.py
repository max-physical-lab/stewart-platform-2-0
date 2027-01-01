"""The whole-turn recovery of a leg the G474 refused as ambiguous, on a session that waits for its drives (host/served/realreprobe.py).

The decision is host/safety/turnres.py's (pure); this module gathers its inputs and makes the writes:
    camera_crank(s)   the camera's crank for every leg, in the G474 frame: the plate's pose (the fresh, trusted one: host/sense/campose.py) through
                      the host's own IK (host/session/host.py `ik`), minus the calibration's zero error (the frame the reads are in).
    decide(...)       one Pick per ambiguous leg whose retry is due: the reference (the q_ref the host last named, else the last-pose file, else none),
                      the G474's Δ (its HEALTH tail: named_legs), the camera's crank. With no fresh camera pose a leg is refused
                      (the board in the camera's view decides: the plate IMU only detects, it never chooses a turn).
    send(...)         CONFIG with the accepted q_refs (drives off: the G474 takes it only then), recording each attempt.
    settle(...)       after the reads: a leg that was silent in this wait (or relabelled) and reads again is checked against the camera's whole turn
                      (the G474's structured angle, not its text; a relabelled leg against the angle it was given). Only the whole turn is judged:
                      a read past the camera's limit is refused and said; a smaller gap is the same turn. A silent G474 can take a wrong whole turn
                      without naming it (k turns of displacement with a residue inside the window reads as a small move), so with a camera a read
                      leg's whole turn is checked. With no fresh camera angle the leg is unconfirmed (Turns.unconfirmed): the wait keeps the session
                      and says the leg and what would confirm it: a fresh camera pose verifies or refuses it. A camera apply can confirm the reads
                      (Turns.confirm). An emulator
                      (no bench plate: its camera is no evidence) keeps the keeper's continuity check, as before this recovery. The leg the G474
                      named ambiguous still waits, said.
    maybe_apply(...)  the host itself starts the camera apply while the machine is off or stopped (#1668: the camera is the authority and
                      recovery runs with no person); while driven nothing starts (the slip alarm stops the machine first).
    consume_apply(.)    a finished host apply's outcome (`vc.result`: the job reports a refusal as ok=False, it does not raise), read once at
                      the next look: logged, and a refusal retried after APPLY_RETRY_S, bounded per episode (APPLY_MAX_FAILS).
    seed_recovered(.) when every leg reads: the keeper's reference becomes the reads, but only if every leg the recovery did not relabel agrees
                      with the last-pose file (host/safety/continuity.py classify). Otherwise the keeper holds Enable as it does for any doubt.

Nothing here moves a drive; a CONFIG (q_ref) and the reboot the caller makes are the only writes, and they are paced (turnres.RETRY_S)."""

from __future__ import annotations

import enum
import logging
import math
from collections.abc import Mapping

import numpy as np

from hwc.ops import jsonlog
from host.calrun.zerocheck import limit_deg
from host.link.calmodel import TURN
from host.base.linkvocab import LinkError
from host.safety import continuity as c
from host.safety import turnres
from host.safety.turnres import Pick
from .reboots import Reboots

_LOG = logging.getLogger(__name__)

APPLY_RETRY_S = 10.0  # s (session clock) between a refused host apply and the next try: a try itself takes two stills and a judgement, so this
# paces a camera that briefly cannot see without hammering its thread
APPLY_MAX_FAILS = 3  # consecutive refused (or operator-superseded) host applies in one bad-episode after which the host stops asking: that many in a row say the
# camera systematically cannot see or agree, which asking again will not fix — cal vision-apply stays in waiting_view's next for the operator


class Leg(enum.Enum):
    """One leg's whole-turn state in a waiting session, at a look (`states`). Exactly one holds per leg:
    silent     no read, its drive does not answer (waiting for the motor power: nothing the host can do but look again)
    back       no read, its drive answers (the G474's heartbeat): a reboot can take it, and the operator's reboot is let through
    ambiguous  the G474 named it ambiguous: the host is picking (or has sent) its whole turn
    refused    the host cannot stand behind a whole turn: the reason names what is missing (or what disagreed)
    boot failed  no read, and the host's reboots of it keep failing (host/served/reboots.py): it goes on, and names the leg to a person
    unconfirmed  it read again after going silent and no camera angle has confirmed its whole turn yet: the wait names it and the ways out
    resolved   it has an angle and no doubt about its turn (verified against the camera)"""

    SILENT = "silent"
    BACK = "back"
    AMBIGUOUS = "ambiguous"
    REFUSED = "refused"
    BOOT_FAILED = "boot failed"
    UNCONFIRMED = "unconfirmed"
    RESOLVED = "resolved"


class Turns:
    """A waiting session's whole-turn state across its looks: when each leg was last asked (`attempts`), the q_ref the G474 holds for it
    (`applied`, consumed when the leg reads again), the angle a relabel must agree with (`expect`), the legs relabelled and checked (`verified`),
    the refusals the last look said (`refused`: leg -> why) and the set last logged (`said`: logged once per distinct reason; `seen`: the
    per-leg states last logged). `boots`: the reboots the host made for the legs that are not ambiguous."""

    def __init__(self) -> None:
        self.boots = Reboots()
        self.attempts: dict[int, float] = {}
        self.applied: dict[int, float] = {}
        self.expect: dict[int, float] = {}
        self.verified: set[int] = set()
        self.refused: dict[int, str] = {}  # a leg not relabelled: the pick's reason (pruned once the leg is not silent)
        self.bad: dict[
            int, str
        ] = {}  # a leg whose read disagrees with its camera by a whole turn: kept until a camera apply confirms it (confirm); the host starts
        # that apply itself while off or stopped (maybe_apply)
        self.apply_pending: dict | None = (
            None  # the host apply maybe_apply started ({before, legs}) whose outcome no look has read yet:
        )
        # in flight, or finished and unread (consume_apply) — the latch that keeps one start per try
        self.apply_fails: int = 0  # consecutive refused/failed host applies in the current bad-episode
        self.apply_retry_at: float = (
            -math.inf
        )  # session clock (s.clock.now) of the earliest next host start after a refusal
        self.apply_exhausted: bool = False  # APPLY_MAX_FAILS refusals reached: the host starts no more this episode
        self.said: tuple[str, ...] = ()
        self.seen: tuple = ()
        # what the reprobes of this wait found and logged: (fault, drives, silent legs) (host/served/realreprobe.py)
        self.looked: set[tuple] = set()
        self.gone: set[int] = (
            set()
        )  # the legs that gave no read at a look of this wait: a read again is checked against the camera (settle)
        self.unconfirmed: dict[
            int, str
        ] = {}  # a read-again leg with no camera angle yet: kept (and said) until a fresh camera pose confirms it

    def confirm(self, legs) -> list[int]:
        """A camera apply (host/camera/visionzero.py): the legs' reads are the plate's, so they are verified and the wait ends for them. Returns the legs
        confirmed (none: the legs were neither unconfirmed nor refused)."""
        done = [leg for leg in sorted(legs) if leg in self.unconfirmed or leg in self.bad]
        for leg in done:
            self.unconfirmed.pop(leg, None)
            self.bad.pop(leg, None)
            self.verified.add(leg)
        return done


def named_legs(machine) -> dict[int, float | None]:
    """The legs the G474 names ambiguous in its last HEALTH (its structured field, wire rev 3), at any age: the ambiguity persists until a clean
    pick or a CONFIG q_ref takes it off (fw_turn.c, fw_config.c), so a stale HEALTH still holds the leg (#1346). leg -> Δ (rad) from a fresh HEALTH,
    None from a stale one: a stale HEALTH is no answer for the Δ, and a leg without one is refused, never guessed. Empty when no HEALTH has come, or
    the G474 is a layout without the field (its text is for people: a leg is not named from it, so the host refuses it, saying so)."""
    health = machine.health()
    if not health or health[-1][1].ambiguous is None:
        return {}
    fresh = machine.current_health() is not None
    return {i: (d if fresh else None) for i, d in enumerate(health[-1][1].ambiguous) if d is not None}


def states(turns: Turns, st, named: dict[int, float | None]) -> dict[int, tuple[Leg, str]]:
    """Every leg's state at this look (the Status `st`, the legs the G474 names ambiguous (`named`, named_legs), `turns`): leg -> (Leg, the reason, or "")."""
    back = set(st.back or ())
    failing = turns.boots.words()
    out: dict[int, tuple[Leg, str]] = {}
    for leg in range(len(st.q)):
        if math.isfinite(st.q[leg]):
            if leg in turns.bad:
                out[leg] = (Leg.REFUSED, turns.bad[leg])
            elif leg in turns.verified:
                out[leg] = (Leg.RESOLVED, "verified against the camera")
            elif leg in turns.unconfirmed:
                out[leg] = (Leg.UNCONFIRMED, turns.unconfirmed[leg])
            else:
                out[leg] = (Leg.RESOLVED, "")
        elif leg in turns.refused:
            out[leg] = (Leg.REFUSED, turns.refused[leg])
        elif leg in named:
            out[leg] = (
                Leg.AMBIGUOUS,
                "q_ref sent, the reboot is due"
                if leg in turns.applied
                else "named ambiguous: the host is picking its turn",
            )
        elif leg in failing:
            out[leg] = (Leg.BOOT_FAILED, failing[leg])
        elif leg in back:
            out[leg] = (Leg.BACK, "")
        else:
            out[leg] = (Leg.SILENT, "")
    return out


CAMERA_NEXT = "cal vision-measure"  # one measurement now: its row (`cal vision`) says why the camera gives no pose (corners seen, no model…). The pose itself needs the board in view: the stream runs from the hub's start whatever Live says (visioncal.py), so Live on adds no pose


def waiting_view(s) -> dict | None:
    """What a waiting session says for an agent (frame `power.waiting`, Session.report `waiting`; None: it waits for nothing): the legs that give no read,
    why it waits (`Waiting.why`), each leg that is not resolved with its state and reason (`states`), and `next`: the commands that lead out, which
    the host cannot run for itself (`_ways_out`)."""
    w = s.waiting
    if w is None:
        return None
    states_ = states(s.turns, s.machine.status(), named_legs(s.machine))
    said_in_why = {
        leg for leg, (_, why) in states_.items() if why and why.partition(": ")[2] in w.why
    }  # (said once: not again per leg)
    legs = {
        str(leg): f"{st.value}: {'see why' if leg in said_in_why else why}" if why else st.value
        for leg, (st, why) in states_.items()
        if st is not Leg.RESOLVED
    }
    return {"legs": list(w.legs), "why": w.why, "turns": legs, "next": _ways_out(s, {st for st, _ in states_.values()})}


def _ways_out(s, found: set[Leg]) -> list[str]:
    """The commands for the states `found` among the legs. A leg the camera must pick or verify (ambiguous, unconfirmed, refused) with no fresh camera
    pose has one: the camera. A leg the host's reboots did not bring back has another, first: its drive restarted through the motor supply (off;
    then `power motor on` is the power steps' own). It takes the hold off every drive, so it is a person's to give."""
    needs = found & {Leg.AMBIGUOUS, Leg.UNCONFIRMED, Leg.REFUSED}
    out = [CAMERA_NEXT] if needs and camera_crank(s) is None else []
    if not out and s.turns.bad:
        out = [
            CAMERA_NEXT if camera_crank(s) is None else "cal vision-apply"
        ]  # (a read the camera disagrees with: re-zeroed from the camera, with its pose)
    if Leg.BOOT_FAILED in found and s.machine.motor_supply() == "on":
        out = ["power motor off", *out]
    return out


def next_commands(steps: list[str], waiting: dict | None, back: tuple | None) -> list[str]:
    """The `next` of a frame or a report: the power steps, or, while a session waits (`waiting`: waiting_view), the motor supply's switch (no wait
    refuses it, and without it no encoder reads), the wait's own ways out, then a reboot of a leg whose drive is back (host/served/realreprobe.py
    refuse_while_waiting). The reboot comes last: of a leg the G474 names ambiguous it is refused again (#1131)."""
    if waiting is None:
        return steps
    reboots = [x for x in steps if x.startswith("power reboot ") and int(x.split()[-1]) in (back or ())]
    return [x for x in steps if x == "power motor on"] + waiting["next"] + reboots


def camera_crank(s) -> np.ndarray | None:
    """Every leg's crank angle (G474 frame, rad; NaN where the leg does not close) from the camera's fresh pose, or None with no fresh pose."""
    pose = s.host.finder.camera.fresh(s.host.t)
    if pose is None:
        return None
    q, ok = s.host.ik.reach(pose)  # the host's own IK (pose-0 branches), model frame
    return np.where(ok, q - s.calib.zero_error, np.nan)


def basis(s, turns: Turns, leg: int) -> float | None:
    """The G474-frame angle a leg's refusal is measured from: the q_ref the G474 holds for it (a CONFIG the host made), else the last pose
    the keeper wrote in this calibration's frame (its pre-silence angle: the G474's own reference, host/safety/lastpose.py), else None."""
    if leg in turns.applied:
        return turns.applied[leg]
    keeper = s.keeper
    if keeper is None:
        return None
    last = c.read_last_pose(keeper.path, keeper.frame())
    return None if last is None else float(last.q[leg])


def decide(s, turns: Turns, delta: Mapping[int, float | None], legs: list[int], now: float) -> list[Pick]:
    """One Pick per leg of `legs` (the ambiguous ones the fault text names) whose retry is due. No writes."""
    cam = camera_crank(s)
    due = [leg for leg in legs if now - turns.attempts.get(leg, -math.inf) >= turnres.RETRY_S]
    out = []
    for leg in due:
        crank = None if cam is None or not math.isfinite(cam[leg]) else float(cam[leg])
        out.append(turnres.pick(leg, basis(s, turns, leg), delta.get(leg), crank))
    return out


def _gave(turns: Turns, took: list[tuple[int, float]]) -> None:
    """The q_refs the G474 took: what each leg's read is checked against."""
    for leg, q in took:
        turns.applied[leg] = turns.expect[leg] = q


def _say_refused(turns: Turns, picks: list[Pick], refused: dict[int, str]) -> None:
    """Each asked leg's refusal as of this attempt: kept while it stands, dropped once the leg's q_ref was taken."""
    for p in picks:
        if p.leg in refused:
            turns.refused[p.leg] = refused[p.leg]
        else:
            turns.refused.pop(p.leg, None)


def send(s, turns: Turns, picks: list[Pick], now: float) -> list[int]:
    """CONFIG with the accepted picks' q_refs (drives off; the caller ensures it). A refused CONFIG is said and paced like any attempt. Returns the
    legs the G474 took the reference for: the caller reboots those."""
    refused: dict[int, str] = {p.leg: p.why for p in picks if p.q_ref is None}
    took: list[tuple[int, float]] = [(p.leg, p.q_ref) for p in picks if p.q_ref is not None]
    if took:
        try:
            s.machine.config_ref(dict(took))
        except (
            ValueError,
            LinkError,
        ) as e:  # the G474's words, or no answer (it may have taken the q_ref: the relabel is checked when the leg reads)
            refused.update(
                {leg: f"leg {leg}: the G474 refused its q_ref ({e})" for leg, _ in took}
            )  # refused and paced: the next try waits RETRY_S
            took = []
        else:
            _gave(turns, took)
    for leg in [leg for leg, _ in took] + list(refused):
        turns.attempts[leg] = now
    _say_refused(turns, picks, refused)
    return [leg for leg, _ in took]


def prune(turns: Turns, silent: list[int]) -> None:
    """Forget what no longer holds: a refusal of a leg that reads, or that is no longer silent, is not said any more."""
    for leg in [k for k in turns.refused if k not in silent]:
        del turns.refused[leg]


def settle(s, turns: Turns, st) -> None:
    """The reads after a look. A leg that was silent in this wait (`gone`) or relabelled (`applied`) and reads again is checked against its whole
    turn: a relabelled leg against the angle it was given (`expect`), any other against the fresh camera pose now. Within the
    camera's limit there (zerocheck.limit_deg) it is the same whole turn and verified (the fraction is not judged here); past that it is another whole turn, refused and said (`bad`,
    kept for the wait until a camera apply settles it). With no camera angle for the leg it stays unconfirmed (`unconfirmed`, said)
    on a bench session: the G474 takes a silent leg's wrong whole turn without a name, and the keeper's flip test (0.75 turn) cannot see an alias
    inside its window. An emulator keeps the keeper's judgment (see gated)."""
    if not turns.bad:
        # (bad empty at a look's entry closes the last episode: an apply confirmed it between looks. The pending outcome is not reset
        # here: consume_apply reads it — a job still in flight keeps its latch, a finished one's outcome is still to be logged.)
        turns.apply_fails = 0
        turns.apply_exhausted = False
        turns.apply_retry_at = -math.inf
    gone = [leg for leg in range(len(st.q)) if not math.isfinite(st.q[leg])]
    turns.gone.update(gone)
    for leg in gone:  # (a leg silent again is confirmed again when it reads: its unconfirmed reason is for a read)
        turns.unconfirmed.pop(leg, None)
    need = _to_check(turns, st)
    cam = camera_crank(s) if any(leg not in turns.applied for leg in need) else None
    for leg in need:
        relabelled = leg in turns.applied
        ref = _reference(turns, leg, cam)
        if ref is None:
            if gated(s):
                turns.unconfirmed[leg] = _unconfirmed_why(s, leg, cam)
            continue
        turns.unconfirmed.pop(leg, None)
        _judge(turns, leg, float(st.q[leg]), ref, TURN / 2 if relabelled else _camera_limit(s))


def consume_apply(s, turns: Turns, vc) -> bool:
    """Read the outcome of the host apply `maybe_apply` started, once, at the first look after the job finished: the job reports a refusal as
    `vc.result` ok=False without raising (host/camera/visionzero.py `calibrate` never raises; host/camera/visioncal.py clears `result` when a
    calibrate is armed and sets it when the job ends), so the outcome is read here, not raised. Logged once (`turn_apply_done`: ok with its rev,
    or the refusal's reason); a refusal arms the next try APPLY_RETRY_S later (session clock) and counts toward APPLY_MAX_FAILS, at which the
    host stops for this episode (logged in the same entry). The finished result is the one written since the start (`pending['before']` is the
    result object at the start) and still armed by the host (`vc.issuer` ("host", None)): a result an operator's own apply wrote instead is not
    the host's outcome — the pending start is dropped and counted as a failure like a refusal (the backoff and the APPLY_MAX_FAILS cap; settle resets
    the counters once a real confirm empties `bad`), not logged as the host's outcome, and a later look retries after the backoff. Read before
    `power_step` in the look: a success there replaces `s.turns`, and the outcome belongs to the turns that started the job. True: an outcome
    was read (or a superseded start dropped)."""
    pending = turns.apply_pending
    if pending is None or vc.busy:
        return False
    result = vc.result
    if result is None or result is pending["before"]:
        return False
    turns.apply_pending = None
    if vc.issuer != ("host", None):
        turns.apply_fails += 1
        turns.apply_exhausted = turns.apply_fails >= APPLY_MAX_FAILS
        turns.apply_retry_at = s.clock.now() + APPLY_RETRY_S
        return True
    legs = pending["legs"]
    ok = bool(result.get("ok"))
    msg = result.get("msg", "")
    kw: dict = {"legs": legs, "ok": ok, "msg": msg}
    if ok:
        kw["rev"] = result.get("rev")
        words = f"whole-turn recovery: the host's camera apply settled legs {legs} (rev {kw['rev']}): {msg}"
    else:
        turns.apply_fails += 1
        turns.apply_exhausted = turns.apply_fails >= APPLY_MAX_FAILS
        turns.apply_retry_at = s.clock.now() + APPLY_RETRY_S
        kw["fails"] = turns.apply_fails
        kw["exhausted"] = turns.apply_exhausted
        words = f"whole-turn recovery: the host's camera apply for legs {legs} was refused: {msg}; " + (
            f"the host stops asking for this episode after {turns.apply_fails} refusals: cal vision-apply remains for the operator"
            if turns.apply_exhausted
            else f"retried after {APPLY_RETRY_S:g} s"
        )
    s.log.add("turn_apply_done", **kw)
    jsonlog.event(_LOG, logging.INFO if ok else logging.WARNING, "turn_apply_done", words)
    return True


def maybe_apply(s, turns: Turns, vc, epoch: int | None) -> bool:
    """Start the camera apply (`vc.calibrate`, host/camera/visioncal.py) for the current bad-episode (#1668): the camera is the absolute
    authority and recovery runs with no person, so a leg a whole turn off (`bad` non-empty) starts it itself, logged with its cause — while the
    machine is off or stopped, the apply verb's own gate (host/contract/calrows.py). While driven nothing starts: the slip alarm stops the machine
    first, and a look once stopped starts it then. The pending latch (`apply_pending`) is set only on a start and cleared only when a look reads
    the finished job's outcome (consume_apply), so a refused apply — result ok=False, nothing raised — is retried after APPLY_RETRY_S until
    APPLY_MAX_FAILS in the episode, then left to the operator (`cal vision-apply` stays in waiting_view's next); settle resets the counters when
    a look finds `bad` empty. Nothing starts while the vision thread is busy (a job in flight) or stopping: a later look retries. `epoch`: the
    Stop count the start is admitted under (live.admitted_epoch), read afresh at each start: a Stop since voids its write (the job's own check,
    host/camera/visionzero.py). True: started."""
    if not turns.bad or turns.apply_pending is not None or turns.apply_exhausted or vc.busy:
        return False
    if s.clock.now() < turns.apply_retry_at:
        return False
    if s.machine.status().state not in ("off", "stopped"):
        return False
    before = vc.result
    try:
        vc.calibrate(who="host", epoch=epoch)
    except ValueError:  # (busy or stopping raced the check above: a later look retries, still nothing pending)
        return False
    legs = sorted(turns.bad)
    turns.apply_pending = {"before": before, "legs": legs}
    why = "; ".join(turns.bad[leg] for leg in legs)
    s.log.add("turn_apply", legs=legs, why=why)
    jsonlog.event(
        _LOG,
        logging.INFO,
        "turn_apply",
        f"whole-turn recovery: the host starts the camera apply for legs {legs} (off or stopped, a whole turn off the camera): {why}",
    )
    return True


def gated(s) -> bool:
    """Whether a read-again leg with no camera angle waits (unconfirmed). True on the bench (`s.emulator` None). An emulator does not wait: it has no
    bench plate to check a whole turn against (its camera is no evidence), so its keeper judges the leg as before. Its camera still judges a leg
    when it has a fresh pose (settle)."""
    return s.emulator is None


def _unconfirmed_why(s, leg: int, cam: np.ndarray | None) -> str:
    """What the wait says about a read-again leg: the leg, why the camera gives it no angle (`_camera_gap`), and the ways out (a fresh pose verifies or
    refuses it; a camera re-zero also confirms it)."""
    return (
        f"leg {leg}: no fresh camera pose to confirm its whole turn (it read again after going silent; {_camera_gap(s, leg, cam)}): "
        "a fresh camera pose verifies or refuses it; "
        "Stop, then use cal vision-apply to calibrate from the camera"
    )


def _camera_gap(s, leg: int, cam: np.ndarray | None) -> str:
    """Why the camera has no angle for this leg, in words that stay the same while the cause does (the wait logs a change of words, #577: a plate away
    from home sat unconfirmed with the camera streaming, and nothing said which of these it was)."""
    if cam is not None:
        return f"the camera's pose does not close leg {leg}"
    age = s.host.finder.camera.age(s.host.t)
    if age is None:
        return "the camera has given no pose in this session"
    return (
        "the camera's last pose is newer than the host's last tick"
        if age < 0
        else "the camera's last pose is older than the freshness limit"
    )


def _camera_limit(s) -> float:
    """How far (rad) a read may be from the camera's crank at the camera's pose now and still be the same whole turn."""
    return math.radians(limit_deg(s.host.finder.camera.fresh(s.host.t)))


def _to_check(turns: Turns, st) -> list[int]:
    """The read legs whose turn is not verified yet and that were relabelled or silent in this wait."""
    return [
        leg
        for leg in range(len(st.q))
        if math.isfinite(st.q[leg])
        and leg not in turns.verified
        and leg not in turns.bad
        and (leg in turns.applied or leg in turns.gone)
    ]


def _reference(turns: Turns, leg: int, cam: np.ndarray | None) -> float | None:
    """The angle a read leg is checked against: the one it was given (a relabelled leg's q_ref, consumed here), else the camera's crank now.
    None: no camera angle for the leg (the keeper judges it)."""
    if leg in turns.applied:
        turns.applied.pop(leg)
        turns.attempts.pop(leg, None)
        return turns.expect.pop(leg)
    if cam is None or not math.isfinite(cam[leg]):
        return None
    return float(cam[leg])


def _judge(turns: Turns, leg: int, read: float, ref: float, limit: float) -> None:
    """The whole turn only: a read within `limit` (rad) of its reference is the same whole turn and verified (the fraction is the encoder's and
    is not judged against the camera). A read further away is another whole turn: `bad` and said until a camera apply settles it."""
    gap = read - ref
    if abs(gap) < limit:
        turns.verified.add(leg)
        turns.refused.pop(leg, None)
        turns.bad.pop(leg, None)
    else:
        turns.bad[leg] = (
            f"leg {leg}: reads {math.degrees(read):.1f}°, {math.degrees(gap):+.2f}° from the camera's (a whole turn off): "
            "cal vision-apply relabels it from the camera"
        )


def said(s, turns: Turns, st) -> list[str]:
    """The refusals, as the waiting session says them (one line per reason, naming its legs); logged when the set changes (once per distinct reason, not per look). The per-leg states
    (`states`) are logged the same way, when any leg's state changes; the words of a boot that keeps failing count its tries, one after another for as
    long as it fails, and are logged once, as the leg is handed over (host/served/realreprobe.py)."""
    words = (
        tuple(turns.refused[leg] for leg in sorted(turns.refused))
        + tuple(turns.bad[leg] for leg in sorted(turns.bad))
        + tuple(turns.unconfirmed[leg] for leg in sorted(turns.unconfirmed))
    )
    words = by_reason(words)
    if words != turns.said:
        turns.said = words
        s.log.add("turn_refused", why=list(words))
        jsonlog.event(
            _LOG,
            logging.INFO,
            "turn_refused",
            "whole-turn recovery: " + ("; ".join(words) if words else "nothing refused"),
        )
    seen = tuple(
        (leg, state.value, "" if state is Leg.BOOT_FAILED else why)
        for leg, (state, why) in sorted(states(turns, st, named_legs(s.machine)).items())
    )
    if seen != turns.seen:
        # (logged only while a leg is in doubt, now or at the last look: a plain power-up of every leg is not a recovery and writes nothing)
        if any(v != Leg.RESOLVED.value for _, v, _ in seen + turns.seen):
            s.log.add("turn_states", legs=[list(x) for x in seen])
        turns.seen = seen
    return list(words)


def by_reason(words: tuple[str, ...]) -> tuple[str, ...]:
    """`leg N: reason` lines with each reason once, naming every leg it holds for."""
    legs: dict[str, list[str]] = {}
    for word in words:
        head, _, why = word.partition(": ")
        legs.setdefault(why, []).append(head.removeprefix("leg "))
    return tuple(f"leg{'s' if len(n) > 1 else ''} {', '.join(n)}: {why}" for why, n in legs.items())


def seed_recovered(s, turns: Turns) -> bool:
    """Every leg reads. When this recovery relabelled legs (all verified against the camera) and every other leg agrees with the last-pose file,
    the keeper's reference becomes the reads (keeper.seed), so Enable is not held by the pre-gap file. False: nothing seeded (the keeper judges
    the file as it would for any doubt: the operator's path)."""
    if not turns.verified or turns.refused or turns.bad or turns.unconfirmed:
        return False
    keeper = s.keeper
    if keeper is None:
        return False
    last = c.read_last_pose(keeper.path, keeper.frame())
    if last is None or set(last.doubt) - turns.verified:
        return (
            False  # (a leg that jumped under drive needs its own proof: its read agrees with the file either way, #929)
        )
    reads = np.asarray(s.machine.status().q, float)
    # a leg with no valid read (qok clear, #1303) is no pose: nothing seeds (every leg must read)
    if not np.all(np.isfinite(reads)):
        return False
    verdicts = c.classify(last.q, reads.tolist(), TURN)
    if any(v.kind != "ok" for i, v in enumerate(verdicts) if i not in turns.verified):
        return False
    keeper.seed(s.calib, None, angles=reads.tolist(), proved=sorted(turns.verified))
    s.log.add("turn_seeded", legs=sorted(turns.verified))
    return True
