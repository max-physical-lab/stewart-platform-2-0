"""The whole-turn recovery of a leg the G474 refused as ambiguous, on a session that waits for its drives (host/served/realreprobe.py).

The decision is host/safety/turnres.py's (pure); this module gathers its inputs and makes the writes:
    camera_crank(s)   the camera's crank for every leg, in the G474 frame: the plate's pose (the fresh, trusted one: host/sense/campose.py) through
                      the host's own IK (host/session/host.py `ik`), minus the calibration's zero error (the frame the reads are in).
    decide(...)       one Pick per ambiguous leg whose retry is due: the reference (the q_ref the host last named, else the last-pose file),
                      the G474's Δ (its HEALTH tail: named_legs), the camera's crank; with no fresh camera pose, the plate IMU's choice of every
                      ambiguous leg's turn at once (_by_gravity).
    send(...)         CONFIG with the accepted q_refs (drives off: the G474 takes it only then), recording each attempt. A turn the IMU chose
                      first owes the zero check (host/calrun/zerocheck.py owe): its probes prove every leg before Enable.
    settle(...)       after the reads: a leg that was silent in this wait (or relabelled) and reads again is checked against the camera's whole turn
                      (the G474's structured angle, not its text; a relabelled leg against the angle it was given). A disagreement is refused and
                      said: a silent G474 can take a wrong whole turn without naming it (k turns of displacement with a residue inside the window
                      reads as a small move), so with a camera a read leg is not trusted on the encoder alone. With no fresh camera angle the leg is
                      unconfirmed (Turns.unconfirmed): the wait keeps the session and says the leg and what would confirm it: the last pose and the
                      plate IMU together confirm it with no one (vouch_at_rest), a fresh camera pose verifies or refuses it, or a landing zero at
                      home confirms the reads (Turns.confirm, host/calrun/calwrites.py platform_zero). An emulator
                      (no bench plate: its camera is no evidence) keeps the keeper's continuity check, as before this recovery. The leg the G474
                      named ambiguous still waits, said.
    seed_recovered(.) when every leg reads: the keeper's reference becomes the reads, but only if every leg the recovery did not relabel agrees
                      with the last-pose file (host/safety/continuity.py classify). Otherwise the keeper holds Enable as it does for any doubt.

Nothing here moves a drive; a CONFIG (q_ref) and the reboot the caller makes are the only writes, and they are paced (turnres.RETRY_S)."""

from __future__ import annotations

import enum
import logging
import math

import numpy as np

from host import jsonlog
from host.base.refused import Refused
from host.link.calmodel import TURN
from host.link.linkio import LinkError
from host.safety import continuity as c
from host.safety import turnres
from host.safety.turnres import Pick

_LOG = logging.getLogger(__name__)


class Leg(enum.Enum):
    """One leg's whole-turn state in a waiting session, at a look (`states`). Exactly one holds per leg:
    silent     no read, its drive does not answer (waiting for the motor power: nothing the host can do but look again)
    back       no read, its drive answers (the G474's heartbeat): a reboot can take it, and the operator's reboot is let through
    ambiguous  the G474 named it ambiguous: the host is picking (or has sent) its whole turn
    refused    the host cannot stand behind a whole turn: the reason names what is missing (or what disagreed)
    unconfirmed  it read again after going silent and no camera angle has confirmed its whole turn yet: the wait names it and the ways out
    resolved   it has an angle and no doubt about its turn (verified against the camera, or confirmed by a landing)"""

    SILENT = "silent"
    BACK = "back"
    AMBIGUOUS = "ambiguous"
    REFUSED = "refused"
    UNCONFIRMED = "unconfirmed"
    RESOLVED = "resolved"


class Turns:
    """A waiting session's whole-turn state across its looks: when each leg was last asked (`attempts`), the q_ref the G474 holds for it
    (`applied`, consumed when the leg reads again), the angle a relabel must agree with (`expect`), the legs relabelled and checked (`verified`),
    the refusals the last look said (`refused`: leg -> why) and the set last logged (`said`: logged once per distinct reason; `seen`: the
    per-leg states last logged)."""

    def __init__(self) -> None:
        self.attempts: dict[int, float] = {}
        self.applied: dict[int, float] = {}
        self.expect: dict[int, float] = {}
        self.verified: set[int] = set()
        self.by_imu: set[int] = set()  # the legs whose turn the plate IMU chose (no camera, #907)
        self.refused: dict[int, str] = {}  # a leg not relabelled: the pick's reason (pruned once the leg is not silent)
        self.bad: dict[int, str] = {}  # a relabelled leg whose angle disagrees with its camera: kept until the session ends
        self.said: tuple[str, ...] = ()
        self.seen: tuple = ()
        self.looked: tuple = ()  # what the last logged reprobe found: (fault, drives, silent legs) (host/served/realreprobe.py)
        self.gone: set[int] = set()  # the legs that gave no read at a look of this wait: a read again is checked against the camera (settle)
        self.unconfirmed: dict[int, str] = {}  # a read-again leg with no camera angle yet: kept (and said) until a fresh pose or a landing confirms it
        self.slipped: dict[int, str] = {}  # a leg relabelled off the camera (turnres.Pick.slip): unconfirmed once it reads, until a re-zero
        self.rezeroing = False  # a camera re-zero is under way (host/camera/visionzero.py): a disagreeing leg may be relabelled (turnres.pick)
        self.rested: np.ndarray | None = None  # the reads the plate IMU last judged (vouch_at_rest: one gravity window per pose)
        self.judged: tuple | None = None  # (legs, reads, the IMU's choice or why none): one gravity window per pose (_by_gravity)

    def confirm(self, legs) -> list[int]:
        """A re-zero of what these legs read (a landing zero at home: host/calrun/calwrites.py platform_zero, at its publish; a camera re-zero:
        host/camera/visionzero.py): their reads are the plate's, so they are verified and the wait ends for them. Returns the legs confirmed
        (none: the legs were neither unconfirmed nor refused)."""
        done = [leg for leg in sorted(legs) if leg in self.unconfirmed or leg in self.bad or leg in self.slipped]
        for leg in done:
            self.unconfirmed.pop(leg, None)
            self.bad.pop(leg, None)
            self.slipped.pop(leg, None)
            self.verified.add(leg)
        return done


def named_legs(machine) -> dict[int, float]:
    """The legs the G474 names ambiguous (its structured field in the last HEALTH, wire rev 3): leg -> Δ (rad). Empty when no HEALTH has come, or the
    G474 is a layout without the field (its text is for people: a leg is not named from it, so the host refuses it, saying so)."""
    health = machine.health()
    if not health or health[-1][1].ambiguous is None:
        return {}
    return {i: d for i, d in enumerate(health[-1][1].ambiguous) if d is not None}


def states(turns: Turns, st, named: dict[int, float]) -> dict[int, tuple[Leg, str]]:
    """Every leg's state at this look (the Status `st`, the legs the G474 names ambiguous (`named`, named_legs), `turns`): leg -> (Leg, the reason, or "")."""
    back = set(st.back or ())
    out: dict[int, tuple[Leg, str]] = {}
    for leg in range(len(st.q)):
        if math.isfinite(st.q[leg]):
            if leg in turns.bad:
                out[leg] = (Leg.REFUSED, turns.bad[leg])
            elif leg in turns.verified:
                out[leg] = (Leg.RESOLVED, "reads the turn the plate IMU chose" if leg in turns.by_imu else "verified against the camera")
            elif leg in turns.unconfirmed:
                out[leg] = (Leg.UNCONFIRMED, turns.unconfirmed[leg])
            else:
                out[leg] = (Leg.RESOLVED, "")
        elif leg in turns.refused:
            out[leg] = (Leg.REFUSED, turns.refused[leg])
        elif leg in named:
            out[leg] = (Leg.AMBIGUOUS, "q_ref sent, the reboot is due" if leg in turns.applied else "named ambiguous: the host is picking its turn")
        elif leg in back:
            out[leg] = (Leg.BACK, "")
        else:
            out[leg] = (Leg.SILENT, "")
    return out


CAMERA_NEXT = "cal vision-measure"  # one measurement now: its row (`cal vision`) says why the camera gives no pose (corners seen, no model…). The pose itself needs the board in view: the stream runs from the hub's start whatever Live says (visioncal.py), so Live on adds no pose


def waiting_view(s) -> dict | None:
    """What a waiting session says for an agent (frame `power.waiting`, Session.report `waiting`; None: it waits for nothing): the legs that give no read,
    why it waits (`Waiting.why`), each leg that is not resolved with its state and reason (`states`), and `next`: the commands that lead out, which
    the host cannot run for itself. A leg the camera must pick or verify (ambiguous, unconfirmed, refused) with no fresh camera pose has one: the camera."""
    w = s.waiting
    if w is None:
        return None
    states_ = states(s.turns, s.machine.status(), named_legs(s.machine))
    said_in_why = {leg for leg, (_, why) in states_.items() if why and why.partition(": ")[2] in w.why}  # (said once: not again per leg)
    legs = {
        str(leg): f"{st.value}: {'see why' if leg in said_in_why else why}" if why else st.value for leg, (st, why) in states_.items() if st is not Leg.RESOLVED
    }
    needs = any(st in (Leg.AMBIGUOUS, Leg.UNCONFIRMED, Leg.REFUSED) for st, _ in states_.values())
    out = [CAMERA_NEXT] if needs and camera_crank(s) is None else []
    if not out and s.turns.bad:
        out = ["cal vision-apply"]  # (a read the camera disagrees with: re-zeroed from the camera)
    return {"legs": list(w.legs), "why": w.why, "turns": legs, "next": out}


def next_commands(steps: list[str], waiting: dict | None, back: tuple | None) -> list[str]:
    """The `next` of a frame or a report: the power steps, or, while a session waits (`waiting`: waiting_view), only the steps the wait lets through
    (the motor supply's switch, which no wait refuses, and a reboot of a leg whose drive is back: host/served/realreprobe.py refuse_while_waiting)
    and the wait's own ways out."""
    if waiting is None:
        return steps
    return [x for x in steps if x == "power motor on" or (x.startswith("power reboot ") and int(x.split()[-1]) in (back or ()))] + waiting["next"]


def camera_crank(s) -> np.ndarray | None:
    """Every leg's crank angle (G474 frame, rad; NaN where the leg does not close) from the camera's fresh pose, or None with no fresh pose."""
    pose = s.host.camera.fresh(s.host.t)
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


def decide(s, turns: Turns, delta: dict[int, float], legs: list[int], now: float) -> list[Pick]:
    """One Pick per leg of `legs` (the ambiguous ones the fault text names) whose retry is due. No writes."""
    cam = camera_crank(s)
    due = [leg for leg in legs if now - turns.attempts.get(leg, -math.inf) >= turnres.RETRY_S]
    if cam is None and due and not turns.rezeroing:  # (a re-zero is replacing the zero gravity is read with: the camera alone decides)
        got = _by_gravity(s, turns, delta, legs)
        return [turnres.pick_gravity(leg, got if isinstance(got, str) else got[leg]) for leg in due]
    out = []
    for leg in due:
        crank = None if cam is None or not math.isfinite(cam[leg]) else float(cam[leg])
        out.append(turnres.pick(leg, basis(s, turns, leg), delta.get(leg), crank, turns.rezeroing))
    return out


def _turns_of(s, q: np.ndarray, legs: list[int], cal, f: np.ndarray) -> dict[int, float] | str:
    """imuturn.choose as {leg: G474-frame q_ref}, or why none in one line: the choices' table goes to the event log (#913)."""
    from host.calrun import imuturn  # lazy: defers scipy

    zero = s.calib.zero_error
    try:
        out, _ = imuturn.choose(s.host.ik, q + zero, list(legs), cal, f)
    except Refused as e:
        if e.detail is not None:
            table = [[round(a, 3), [int(k) for k in ks]] for a, ks in e.detail]  # (tilt residual deg, whole turns per leg of `legs`)
            s.log.add("turn_table", legs=list(legs), table=table)
        return f"{e}: `{CAMERA_NEXT}` (the board in the camera's view) decides"
    return {leg: float(out[leg] - zero[leg]) for leg in legs}


def _by_gravity(s, turns: Turns, delta: dict[int, float], legs: list[int]) -> dict[int, float] | str:
    """{leg: its G474-frame q_ref} for every leg of `legs` (the ambiguous ones) by the plate IMU's gravity alone, or why there is none: every other
    leg reads, each of `legs` has its residue (reference + Δ), and one choice of whole turns fits alone (imuturn.choose). One gravity window per
    pose: the same reads get the same answer without asking the IMU again."""
    reads = np.asarray(s.machine.status().q, float)
    if silent := [i for i in range(len(reads)) if i not in legs and not math.isfinite(reads[i])]:
        return f"legs {silent} give no read yet (the pose needs them)"
    q = reads.copy()
    for leg in legs:
        ref, step = basis(s, turns, leg), delta.get(leg)
        if ref is None:
            return f"leg {leg} has no reference angle (no last pose, no CONFIG q_ref sent)"
        if step is None:
            return f"leg {leg} has no Δ from the G474 (its HEALTH tail does not name it): its residue is not known"
        q[leg] = ref + step
    if turns.judged is not None:
        was_legs, was, said = turns.judged
        if was_legs == tuple(legs) and np.abs(q - was).max() < SAME_POSE_RAD:
            return said
    from host.calrun import restwindow  # lazy: defers scipy

    try:
        held = restwindow.gravity_window(s, s.machine.status())
    except ValueError as e:  # (too few IMU samples, or the ESP's refusal: Refused is one; the next look asks again)
        return str(e)
    if isinstance(held, str):  # (the IMU's stream is someone else's, or a crank moved: the next look asks again)
        return f"no gravity window ({held})"
    cal, _, f = held
    said = _turns_of(s, q, legs, cal, f)
    turns.judged = (tuple(legs), q, said)
    return said


def _gave(turns: Turns, took: list[tuple[int, float]], slips: dict[int, str]) -> None:
    """The q_refs the G474 took: what each leg's read is checked against, and which were given off the camera (`slips`: leg -> why)."""
    for leg, q in took:
        turns.applied[leg] = turns.expect[leg] = q
        turns.slipped.pop(leg, None)
        if leg in slips:
            turns.slipped[leg] = slips[leg]


def _say_refused(turns: Turns, picks: list[Pick], refused: dict[int, str]) -> None:
    """Each asked leg's refusal as of this attempt: kept while it stands, dropped once the leg's q_ref was taken."""
    for p in picks:
        if p.leg in refused:
            turns.refused[p.leg] = refused[p.leg]
        else:
            turns.refused.pop(p.leg, None)


def _owe_imu(s, turns: Turns, picks: list[Pick], took: list[tuple[int, float]]) -> tuple[list[tuple[int, float]], dict[int, str]]:
    """A turn the plate IMU chose owes the zero check before the G474 gets it, so no Enable can come between (host/calrun/zerocheck.py owe).
    Returns (the q_refs that may go, the refusals): the IMU's legs are refused when the check could not be recorded (a restart would forget it)."""
    imu = sorted(p.leg for p in picks if p.by == "imu" and p.q_ref is not None)
    if not imu:
        return took, {}
    from host.calrun import zerocheck  # lazy: the calibration store

    try:
        zerocheck.owe(s, f"legs {imu}: whole turns chosen by the plate IMU with no camera: the zero check proves every leg before Enable")
    except Exception as e:  # noqa: BLE001 (any failure to record it: the turn is not given)
        why = {leg: f"leg {leg}: the zero check could not be recorded ({e}): the IMU's turn is not given" for leg in imu}
        return [(leg, q) for leg, q in took if leg not in why], why
    turns.by_imu |= set(imu)
    s.log.add("turns_by_imu", legs=imu, q_ref=[round(math.degrees(q), 3) for leg, q in took if leg in imu])
    return took, {}


def send(s, turns: Turns, picks: list[Pick], now: float) -> list[int]:
    """CONFIG with the accepted picks' q_refs (drives off; the caller ensures it). A refused CONFIG is said and paced like any attempt. Returns the
    legs the G474 took the reference for: the caller reboots those."""
    refused: dict[int, str] = {p.leg: p.why for p in picks if p.q_ref is None}
    took: list[tuple[int, float]] = [(p.leg, p.q_ref) for p in picks if p.q_ref is not None]
    took, unowed = _owe_imu(s, turns, picks, took)
    refused.update(unowed)
    if took:
        try:
            s.machine.config_ref(dict(took))
        except (ValueError, LinkError) as e:  # the G474's words, or no answer (it may have taken the q_ref: the relabel is checked when the leg reads)
            refused.update({leg: f"leg {leg}: the G474 refused its q_ref ({e})" for leg, _ in took})  # refused and paced: the next try waits RETRY_S
            took = []
        else:
            _gave(turns, took, {p.leg: p.why for p in picks if p.slip is not None})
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
    turn: a relabelled leg against the angle it was given (`expect`), any other against the fresh camera pose now. Within turnres.AGREE it is
    verified; past it, refused and said (`bad`, kept for the wait). With no camera angle for the leg it stays unconfirmed (`unconfirmed`, said)
    on a bench session: the G474 takes a silent leg's wrong whole turn without a name, and the keeper's flip test (0.75 turn) cannot see an alias
    inside its window. An emulator keeps the keeper's judgment (see gated)."""
    gone = [leg for leg in range(len(st.q)) if not math.isfinite(st.q[leg])]
    turns.gone.update(gone)
    for leg in gone:  # (a leg silent again is confirmed again when it reads: its unconfirmed reason is for a read)
        turns.unconfirmed.pop(leg, None)
    need = _to_check(turns, st)
    cam = camera_crank(s) if any(leg not in turns.applied for leg in need) else None
    for leg in need:
        if leg in turns.slipped:  # read on the encoder's turn, off the camera: only a re-zero (Turns.confirm) settles it
            turns.applied.pop(leg, None)
            turns.expect.pop(leg, None)
            turns.attempts.pop(leg, None)
            turns.unconfirmed[leg] = turns.slipped[leg]
            continue
        ref = _reference(turns, leg, cam)
        if ref is None:
            if gated(s):
                turns.unconfirmed[leg] = _unconfirmed_why(s, leg, cam)
            continue
        turns.unconfirmed.pop(leg, None)
        _judge(turns, leg, float(st.q[leg]), ref)
    if turns.unconfirmed and not (turns.bad or turns.slipped):
        vouch_at_rest(s, turns, st)


SAME_POSE_RAD = math.radians(0.1)  # crank: reads within this of the ones the IMU judged are the same pose


def vouch_at_rest(s, turns: Turns, st) -> None:
    """Confirms the unconfirmed legs on two witnesses that need no camera and no person (a plate with no board on it never gets a camera pose):
    the reads continue the keeper's last pose (every crank not already given a turn here, within a quarter turn of it) and the plate IMU's gravity fits them (within
    slipsolve.CLEAN_DEG; one leg a whole turn off leans the plate ≥ 7.7°). What neither sees: several legs moved by whole turns while unpowered,
    ending with the tilt and the residues as they were; so with two or more legs the reference marks as jumped under drive (#929) nothing is
    vouched. Either witness silent: nothing changes, the legs stay unconfirmed."""
    reads = np.asarray(st.q, float)
    if s.keeper is None or not np.isfinite(reads).all() or (turns.rested is not None and np.abs(reads - turns.rested).max() < SAME_POSE_RAD):
        return
    last = c.read_last_pose(s.keeper.path, s.keeper.frame())
    if last is None or len(last.doubt) > 1 or any(v.holds for i, v in enumerate(c.classify(last.q, st.q, TURN)) if i not in turns.verified):
        return  # (a leg already given its turn differs from the last pose by design; the IMU's tilt below is over every read, it included)
    from host.calrun import restwindow, slipsolve  # lazy: defers scipy

    tilt = restwindow.rest_tilt(s)
    if tilt is None:  # (the IMU's stream is someone else's: the next look asks again)
        return
    turns.rested = reads
    if tilt > slipsolve.CLEAN_DEG:
        jsonlog.event(_LOG, logging.WARNING, "turns_not_vouched", f"whole-turn recovery: the plate IMU puts the reads {tilt:.2f}° off: not confirmed")
        return
    legs = turns.confirm(list(turns.unconfirmed))
    s.log.add("turns_vouched", legs=legs, tilt_deg=round(tilt, 3))
    jsonlog.event(_LOG, logging.INFO, "turns_vouched", f"whole-turn recovery: legs {legs} continue the last pose and fit the plate IMU ({tilt:.2f}°)")


def gated(s) -> bool:
    """Whether a read-again leg with no camera angle waits (unconfirmed). True on the bench (`s.emulator` None). An emulator does not wait: it has no
    bench plate to check a whole turn against (its camera is no evidence), so its keeper judges the leg as before. Its camera still judges a leg
    when it has a fresh pose (settle)."""
    return s.emulator is None


def _unconfirmed_why(s, leg: int, cam: np.ndarray | None) -> str:
    """What the wait says about a read-again leg: the leg, why the camera gives it no angle (`_camera_gap`), and the ways out (a fresh pose verifies or
    refuses it; a landing at home confirms it)."""
    return (
        f"leg {leg}: no fresh camera pose to confirm its whole turn (it read again after going silent; {_camera_gap(s, leg, cam)}): "
        "it is confirmed by itself when the reads continue the last pose and fit the plate IMU; a fresh pose verifies or refuses it; "
        "with the plate at home, Stop and a landing zero confirm the reads"
    )


def _camera_gap(s, leg: int, cam: np.ndarray | None) -> str:
    """Why the camera has no angle for this leg, in words that stay the same while the cause does (the wait logs a change of words, #577: a plate away
    from home sat unconfirmed with the camera streaming, and nothing said which of these it was)."""
    if cam is not None:
        return f"the camera's pose does not close leg {leg}"
    age = s.host.camera.age(s.host.t)
    if age is None:
        return "the camera has given no pose in this session"
    return "the camera's last pose is newer than the host's last tick" if age < 0 else "the camera's last pose is older than the freshness limit"


def _to_check(turns: Turns, st) -> list[int]:
    """The read legs whose turn is not verified yet and that were relabelled or silent in this wait."""
    return [
        leg
        for leg in range(len(st.q))
        if math.isfinite(st.q[leg]) and leg not in turns.verified and leg not in turns.bad and (leg in turns.applied or leg in turns.gone)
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


def _judge(turns: Turns, leg: int, read: float, ref: float) -> None:
    """Verified within turnres.AGREE of the reference; past it, refused and said (kept for the wait)."""
    gap = read - ref
    if abs(gap) <= turnres.AGREE:
        turns.verified.add(leg)
        turns.refused.pop(leg, None)
    else:
        turns.bad[leg] = f"leg {leg}: reads {math.degrees(read):.1f}°, {math.degrees(gap):+.2f}° from the camera's (> {turnres.AGREE_DEG:.2f}°): not trusted"


def said(s, turns: Turns, st) -> list[str]:
    """The refusals, as the waiting session says them (one line per reason, naming its legs); logged when the set changes (once per distinct reason, not per look). The per-leg states
    (`states`) are logged the same way, when any leg's state changes."""
    words = (
        tuple(turns.refused[leg] for leg in sorted(turns.refused))
        + tuple(turns.bad[leg] for leg in sorted(turns.bad))
        + tuple(turns.unconfirmed[leg] for leg in sorted(turns.unconfirmed))
    )
    words = _by_reason(words)
    if words != turns.said:
        turns.said = words
        s.log.add("turn_refused", why=list(words))
        jsonlog.event(_LOG, logging.INFO, "turn_refused", "whole-turn recovery: " + ("; ".join(words) if words else "nothing refused"))
    seen = tuple((leg, state.value, why) for leg, (state, why) in sorted(states(turns, st, named_legs(s.machine)).items()))
    if seen != turns.seen:
        # (logged only while a leg is in doubt, now or at the last look: a plain power-up of every leg is not a recovery and writes nothing)
        if any(v != Leg.RESOLVED.value for _, v, _ in seen + turns.seen):
            s.log.add("turn_states", legs=[list(x) for x in seen])
        turns.seen = seen
    return list(words)


def _by_reason(words: tuple[str, ...]) -> tuple[str, ...]:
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
        return False  # (a leg that jumped under drive needs its own proof: its read agrees with the file either way, #929)
    reads = np.asarray(s.machine.status().q, float)
    verdicts = c.classify(last.q, reads.tolist(), TURN)
    if any(v.kind != "ok" for i, v in enumerate(verdicts) if i not in turns.verified):
        return False
    keeper.seed(s.calib, None, angles=reads.tolist(), proved=sorted(turns.verified))
    s.log.add("turn_seeded", legs=sorted(turns.verified))
    return True
