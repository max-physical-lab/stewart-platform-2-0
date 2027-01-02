"""The owner's side of the whole-turn continuity check (host/safety/continuity.py is the pure half): the last-pose file, its writes, and the hold on Enable.

    check()     at open and before every Enable: the G474's angles against the file, in the calibration's frame. A leg that is a whole
                turn away (flipped), or between two turns (ambiguous), or no file (or another frame): motion is held until a rezero (Enable is not refused, #1559). Once a pass
                follows the reads (below), a file behind them is only a write not made yet and holds nothing (#944).
    housekeep() on the housekeeping thread, never the control tick: the periodic writes (paced, <= 0.5 Hz), the write at a clean stop, and one when
                the reads of drives that are not on have come to rest elsewhere (a release sags after the stop's write, #907).
    flush()     before `power motor off` (the reads end with the supply): waits for drives that are not on to come to rest, then writes.
                A write follows the live reads while no relabel came since the last sample (the link's `jumps`: each leg's read is judged
                against its own last one, by their G474 stamps: a step the crank cannot make in that time), so a crank that moves, however
                fast, keeps its reference current, across lost STATUS too; the file is judged against the reads only before the first sample.
    trip_driven(why)  the runner's trip seam, asked once on the daemon trip's rising edge. The daemon stops the drives; this holds Enable on every leg
                and marks the reference, so a restart holds too. The daemon is the only judge of a whole-turn read under drive: its drives turn
                the shaft until the read matches the command again, so the angles afterwards agree with the reference while the crank stands a turn off.
    dismiss()   the operator's word that the plate IMU's rotation alarm (ROTATION_ALARM) was the whole machine being turned: that hold, and no other, is
                lifted with the angles as they are read now.
    seed()      a rezero commit (host/calrun/rezero.py, host/served/realsession.py at open): the reference becomes the G474's angles in the frame that
                commit made, and it is the only exit from every other hold, for the legs the commit proved: any other leg in doubt stays held and marked.

Nothing here moves a drive or a turn: the hold only refuses Enable, and the reference is never seeded by the periodic path.
"""

from __future__ import annotations

import math
import os
import threading
import time
from datetime import datetime, timezone
from collections.abc import Callable, Sequence
from typing import Protocol, runtime_checkable

import numpy as np
from numpy.typing import NDArray

from . import continuity as c
from ..link import wire
from ..rules.zeros import TurnsProvenHolder, end_turns_proven, power_lost
from ..link.calmodel import TURN, Calib
from host.base.linkvocab import LinkError
from host.base.linkvocab import Status

HOUSEKEEP = (
    0.1  # s (wall) between housekeeping passes; the file itself is written at most every continuity.MIN_PERIOD_S
)
ROTATION_ALARM = "rotation_alarm"  # the hold's code: the plate IMU turned and the encoders did not
NO_REFERENCE = "turn_doubt: no last_q"
Since = tuple[str | None, float | None]  # why and when (utc s) a doubt began
SETTLE_S = 0.5  # s of STATUS time the reads must hold still, in one state, to be at rest
FLUSH_WAIT_S = 3.0  # s (wall) `flush` waits at most for that: the supply's cut is never held longer


class Clock(Protocol):
    def now(self) -> float: ...


class Log(Protocol):  # host/log's EventLog: add(kind, **fields)
    def add(self, kind: str, **fields: object) -> object: ...


class GateMachine(Protocol):
    """The machine the keeper judges and holds: RtMachine (the live one) or CMachine (the simulated G474: its reads are the plant's, so it never
    relabels a leg, and its `rx` is the plant's now). The keeper sets `enable_check` on it; `check_enable` (host/machine/machine.py) runs it."""

    enable_check: Callable[[], None] | None
    hold_enable: str | None
    boot_ref: (
        Callable[[Calib], tuple[float, ...] | None] | None
    )  # the CONFIG reference the keeper names (Keeper.boot_ref; #517)

    @property
    def clock(self) -> Clock: ...
    @property
    def jumps(self) -> int: ...  # the link's relabel count (host/rtclient/machine.py)
    @property
    def rx(self) -> float: ...  # the host time of the newest STATUS
    @property
    def lost(self) -> str | None: ...
    @property
    def qok(self) -> int: ...
    @property
    def calib(self) -> Calib: ...

    def status(self) -> Status: ...


@runtime_checkable
class RefHolder(Protocol):
    """A machine that keeps the CONFIG's reference elsewhere than its own CONFIG: RtMachine, whose sp2-daemon writes CONFIG on
    its own (host/rtclient/machine.py `refresh_ref`, #1513). A machine that sends its own CONFIG asks `boot_ref` at each one and is not one."""

    def refresh_ref(self) -> None:
        """`boot_ref`'s answer may have moved: send it again if it did."""


def _legs(q: NDArray[np.float64]) -> list[float]:
    """The G474's angles as the continuity check and the file read them: a list of floats (the same values as the array's)."""
    return [float(x) for x in q]


class Pacer:
    """When to write: >= MIN_PERIOD_S since the last attempt (written or failed: a full disk is not retried faster) and some leg moved
    >= MIN_STEP since the last written (the clock is injected); `force` (stop/off, a rezero commit) skips both."""

    def __init__(self) -> None:
        self.t: float = -math.inf
        self.q: tuple[float, ...] | None = None
        self.failures: int = 0
        self.failed_last: bool = False

    def due(self, now: float, q: Sequence[float], force: bool = False) -> bool:
        if force:
            return True
        return now - self.t >= c.MIN_PERIOD_S and self.moved(q)

    def moved(self, q: Sequence[float]) -> bool:
        """Some leg is >= MIN_STEP from the last written (or nothing was written yet)."""
        return self.q is None or max(abs(a - b) for a, b in zip(q, self.q, strict=True)) >= c.MIN_STEP

    def wrote(self, now: float, q: Sequence[float]) -> None:
        self.t, self.q, self.failed_last = now, tuple(q), False

    def failed(self, now: float) -> None:
        """A write attempt that raised (disk full, read-only): it counts for the period, so retries stay <= 1 / MIN_PERIOD_S."""
        self.t, self.failures, self.failed_last = now, self.failures + 1, True


class Keeper:
    def __init__(self, machine: GateMachine, path: str, log: Log | None = None) -> None:
        self.machine: GateMachine = machine
        self.path: str = path
        self.log: Log | None = log
        os.makedirs(
            os.path.dirname(path) or ".", exist_ok=True
        )  # (the state dir may be new on a host: the reference's tmp file lives beside it)
        self.clock: Clock = machine.clock
        self.pacer = Pacer()
        last = c.read_last_pose(path)  # (any frame: only the sequence number carries on from it)
        self.seq: int = last.seq if last is not None else 0
        self._marked = last is not None and last.rest  # the file says its pose is a settled rest
        self.held: str | None = None  # the hold this keeper set; only a seed, or `dismiss` for its one alarm, clears it
        self._power: tuple[str, int] | None = (
            None  # (state, qok) at the last pass: an observed power loss ends the turns-proven state
        )
        # Only a machine that carries the turns-proven state has its power watched: the simulated one (host/emu/cmachine.py) carries none, and a
        # watch there would be a second STATUS per pass (its qok is a STATUS of its own).
        self._carries_state: bool = isinstance(machine, TurnsProvenHolder)
        self.doubted: tuple[
            int, ...
        ] = ()  # the legs that hold names as in doubt, as data (#392: the page offers the IMU for them; () otherwise)
        self.paused = False  # the session waits for a leg's whole turn: no pass writes, the reference stays the pose before (realreprobe.await_turns)
        self._prev: str | None = None  # the machine's state at the last pass (a stop is a transition out of `on`)
        self._owed = False  # a clean stop's write is due and not yet made
        self._still: tuple[str, tuple[float, ...], float] | None = (
            None  # (state, reads, STATUS time) the reads have held still since
        )
        self._trail: tuple[float, ...] | None = (
            None  # the last sample that did not jump a turn; None until a pass has judged the file
        )
        self._jumps = 0  # the link's relabel count at that sample (host/rtclient/daemonmachine.py `jumps`)
        self.mark: tuple[
            int, ...
        ] = ()  # legs the reference file is yet to be marked in doubt for (the next pass writes it)
        self._since: Since = (
            None,
            None,
        )  # why and when the standing doubt began, for the file (LastPose.doubt_why, doubt_t)
        self._lk = threading.Lock()  # the in-memory state and check (Enable): never held across a durable write (its fsync can take hundreds of ms)
        self._wlk = threading.Lock()  # every write of the reference (a pass, a seed), one at a time: a seed never lands between a pass's sample and its write
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None
        machine.enable_check = (
            self.check
        )  # (host/rtclient/machine.py power: called before the hold check, at each Enable)
        machine.boot_ref = self.boot_ref  # the CONFIG's reference while the file holds the frame (#517)
        # told now and after each write of a new pose (a pass, a seed): a machine that keeps the CONFIG's reference elsewhere (RefHolder)
        self._ref_holder: RefHolder | None = machine if isinstance(machine, RefHolder) else None
        self._ref_moved()

    def frame(self, calib: Calib | None = None) -> c.Frame:
        cal = self.machine.calib if calib is None else calib
        return {"sign": list(cal.sign), "turns": list(cal.turns), "cal_rev": cal.rev}

    def boot_ref(self, calib: Calib) -> tuple[float, ...] | None:
        """The G474 angles at the last rest, as a CONFIG's reference (#517: every CONFIG carries one), while the file holds `calib`'s frame
        and every angle is within the CONFIG's range. None: the caller sends home instead."""
        last = c.read_last_pose(self.path, self.frame(calib))
        if last is None or any(abs(x) > wire.QREF_MAX for x in last.q):
            return None
        return last.q

    # ---- the check ----
    def trip_driven(self, why: str, rotation: bool = False) -> None:
        """The runner's trip seam (`doubt`), called once per daemon trip on its rising edge with the trip's reason. The daemon stopped the drives
        wherever it found the plate, so the pose the file holds is no zero source: every leg is doubted (held, marked in the file for the next
        pass). A trip ends the turns-proven state (host/rules/zeros.py). `rotation`: the trip is the plate IMU's rotation guard and no other came
        with it; that alone, from angles followed until then, is the hold `dismiss` may lift: a machine turned by hand trips it as a slipped crank does."""
        end_turns_proven(self.machine)
        legs = tuple(range(wire.N))
        with self._lk:
            clean = is_rotation_alarm(self.held) or (
                self.held is None
                and not self.mark
                and self.machine.hold_enable is None
                and not self.paused
                and self._followed(self.machine.jumps)
            )
            self.mark = tuple(sorted({*self.mark, *legs}))
            if clean and rotation:
                self._hold(f"{ROTATION_ALARM}: {why}, or the whole machine was turned", legs)
            else:
                self._hold(f"turn_doubt: guard trip ({why})", legs)

    def dismiss(self, who: str | None = None) -> str:
        """calrun.dismiss: the operator says the machine itself was turned, so the rotation alarm is no slip. Lifts that hold and returns its words;
        the reference becomes the angles read now. No zero is written and nothing is enabled or moved. ValueError, the hold left as it stands: another
        hold (a calibration lifts it), a safety stop, angles that are not live or not followed since the warning, a new trip meanwhile, or the reference
        not written."""
        m = self.machine
        with self._wlk:
            with self._lk:
                held, jumps = self.held, m.jumps
                if held is None:
                    raise ValueError("no warning to dismiss")
                if not is_rotation_alarm(held):
                    raise ValueError(f"not a warning that can be dismissed: {held}")
                st = self._status_or_none()
                if st is not None and st.state == "fault":
                    raise ValueError("clear the safety stop first (power clear)")
                followed = not self.paused and self._followed(jumps)
                if st is None or m.lost is not None or m.qok != wire.QOK_ALL or not followed:
                    raise ValueError("a leg's position was lost since the warning: calibrate (cal recalibrate)")
                if not c.may_write(
                    linked=m.lost is None,
                    state=st.state,
                    qok=m.qok,
                    q=(q := _legs(st.q)),
                    age_s=self.clock.now() - m.rx,
                    reference_ok=followed,
                ):
                    raise ValueError("the angles are not live: read them, then dismiss again")
            try:
                c.seed_last_pose(self.path, q, self.frame(), self.seq + 1, time.time(), qok=m.qok)
            except (OSError, ValueError) as e:
                raise ValueError(f"the warning stands, its dismissal could not be recorded: {e}") from e
            with self._lk:
                self.seq += 1
                changed = self.held is not held or m.jumps != jumps
                if changed:
                    self.mark = tuple(range(wire.N))
            if changed:
                self._write_mark()  # (the file just written says no doubt)
                raise ValueError("the machine's state changed meanwhile: read the warning again")
            with self._lk:
                self._trail, self._jumps, self.mark = tuple(q), jumps, ()
                self.pacer.wrote(self.clock.now(), q)
                self._marked = False
                self._lift()
                self._note("dismiss", seq=self.seq, why=held, who=who)
        self._ref_moved()
        return held

    def _lift(self) -> None:
        """Under `_lk`: this keeper's hold ends; another's on the machine (a calibration write in doubt) stands."""
        if self.held is not None and self.machine.hold_enable == self.held:
            self.machine.hold_enable = None
        self.held, self.doubted = None, ()
        self._since = (None, None)

    def _alarm_seen(self, st: Status | None) -> None:
        """Under `_lk`, each pass: angles not followed without a break since a rotation alarm say nothing of the cranks, even once they read again
        (a crank moved unread comes back by an alias), so the alarm becomes a doubt that only a calibration lifts."""
        m = self.machine
        if not is_rotation_alarm(self.held):
            return
        if st is None or m.lost is not None or m.qok != wire.QOK_ALL or self.paused or not self._followed(m.jumps):
            why = "turn_doubt: a leg's position was lost during a rotation alarm"
            self._hold(why, tuple(range(wire.N)))

    def check(self) -> None:
        """Hold Enable when the angles disagree with the reference or there is none. Sticky: only `seed` (a rezero commit) lifts it.
        No valid STATUS yet is no decision (the machine refuses Enable without one anyway, and the next call judges)."""
        with self._lk:
            if self.held is not None:
                return
            try:
                judged = self._judge()
            except LinkError:
                return
            if judged is not None:
                self._hold(*judged)

    def _judge(self) -> tuple[str, tuple[int, ...], Since | None] | None:
        """None: the G474 stands where the reference says (or cannot be judged yet); else what `_hold` takes: its message, the legs in doubt and,
        for a doubt the file kept, why and when it began."""
        m = self.machine
        if m.qok != wire.QOK_ALL:
            return None
        st = m.status()
        last = c.read_last_pose(self.path, self.frame())
        if last is None:
            return NO_REFERENCE, (), None
        if last.doubt:  # (marked by a run before this one: the reads may well agree with it)
            return _kept_why(last), last.doubt, (last.doubt_why, last.doubt_t)
        if not self.paused and self._followed(m.jumps):
            return (
                None  # (the writes' own rule: an Enable may come before the pass that writes where a move ended, #944)
            )
        bad = [(i, v) for i, v in enumerate(c.classify(last.q, _legs(st.q), TURN)) if v.holds]
        if not bad:
            return None
        return "turn_doubt: continuity " + "; ".join(_word(i, v) for i, v in bad), tuple(i for i, _ in bad), None

    def _hold(self, msg: str, doubted: tuple[int, ...] = (), since: Since | None = None) -> None:
        """Enable is held with `msg`. `since`: why and when the doubt began, where it is older than this hold."""
        ours = self.machine.hold_enable in (
            None,
            self.held,
        )  # (a reconcile hold already says why: it stands, and this one is the same refusal)
        self.held, self.doubted = msg, tuple(doubted)
        if doubted:
            self._since = since or (msg, time.time())
        if ours:
            self.machine.hold_enable = msg
        self._note("hold", why=msg)

    # ---- the writes ----
    def _status_or_none(self) -> Status | None:
        """The machine's STATUS, or None while there is none (the link is down)."""
        try:
            return self.machine.status()
        except LinkError:
            return None

    def _power_seen(self, st: Status | None) -> None:
        """Power lost since the last pass, seen in that pass's own STATUS read with no command (host/rules/zeros.py power_lost), or the link down
        (`st` None: the drives cannot be seen then): the turns-proven state ends; a camera still proves the turns again. Never raises. Only a
        machine that carries the state is watched (`_carries_state`); any other machine's pass reads nothing more than before."""
        if not self._carries_state:
            return
        m = self.machine
        if st is None:  # (no STATUS yet: nothing is seen, so nothing stands)
            end_turns_proven(m)
            self._power = None
            return
        now = (st.state, int(m.qok))
        prev, self._power = self._power, now
        if m.lost is not None or (prev is not None and power_lost(prev, now)):
            end_turns_proven(m)

    def _watch_paused(self) -> None:
        """A paused pass writes and reads nothing, except that a machine carrying the state still has its power loss seen (host/rules/zeros.py)."""
        if self._carries_state:
            self._power_seen(self._status_or_none())

    def housekeep(self, flush: bool = False) -> None:
        """One pass: the sample and the decision under `_lk`, then the write (if any) outside it, so Enable's check never waits for the fsync.
        `flush`: write now if a write is allowed at all, moved or not."""
        with self._wlk:
            self._write_mark()
            with self._lk:
                plan = self._sample(flush)
            if plan is not None:
                self._write(*plan)

    def flush(self, wait_s: float | None = None) -> bool:
        """Before the motor supply is cut: the reads end with it, so where the drives have sagged to goes to disk now. Drives that are not on get
        at most `wait_s` (FLUSH_WAIT_S) to come to rest first; on ones are held where they are. True: the write was of a rest (not on, the reads still for
        SETTLE_S). Never raises: the cut goes on whatever became of the write."""
        end = time.monotonic() + (FLUSH_WAIT_S if wait_s is None else wait_s)
        rested = False
        try:
            while time.monotonic() < end:
                m = self.machine
                st = m.status()
                if st.state == "on" or m.qok != wire.QOK_ALL:
                    break
                with self._lk:
                    if self._settled(st.state, _legs(st.q), m.rx):
                        rested = True
                        break
                time.sleep(HOUSEKEEP)
            self.housekeep(flush=True)
        except Exception as e:  # noqa: BLE001 (the supply is cut whatever became of the write)
            self._note("flush_failed", why=repr(e))
            return False
        return rested

    def _settled(self, state: str, q: Sequence[float], rx: float) -> bool:
        """The reads have held within MIN_STEP for SETTLE_S of STATUS time in this state. A change of state starts over: a just released
        crank is still for a moment before it sags."""
        if not math.isfinite(rx):
            self._still = None
            return False
        s = self._still
        if s is None or s[0] != state or max(abs(a - b) for a, b in zip(q, s[1], strict=True)) >= c.MIN_STEP:
            self._still = (state, tuple(q), rx)
            return False
        return rx - s[2] >= SETTLE_S

    def _at_rest(self, state: str, q: Sequence[float], rx: float) -> bool:
        """The drives are not on and the reads have held still: what a write marks `rest` (host/safety/continuity.py LastPose.rest). Every pass keeps
        the rest's clock, so it is asked first."""
        return self._settled(state, q, rx) and state != "on"

    def _unpaced(self, rest: bool, q: Sequence[float], flush: bool) -> str | None:
        """Why this pass's write does not wait for the pacer ('flush', 'stop', 'rest'), or None. A rest is written when the pose moved, and once more when
        the file does not yet say it is a rest (a stop's or a periodic write, or a file from before the mark): a reader (the wiring check) judges only those."""
        due = rest and (self.pacer.moved(q) or not self._marked)
        return "flush" if flush else "stop" if self._owed else "rest" if due else None

    def _write_mark(self) -> None:
        """Under `_wlk`: the reference keeps its pose and names the legs in doubt, so a session after this one holds them too."""
        with self._lk:  # (a trip sets both)
            legs, since = self.mark, self._since
        if not legs or (last := c.read_last_pose(self.path, self.frame())) is None:
            return
        why, at = _origin(since, last)
        try:
            c.write_last_pose(
                self.path,
                last.q,
                last.frame,
                self.seq + 1,
                time.time(),
                last.rest,
                tuple(sorted({*last.doubt, *legs})),
                doubt_why=why,
                doubt_t=at,
            )
        except (OSError, ValueError) as e:  # (owed still: the next pass tries again)
            self._note("write_failed", why=repr(e))
            return
        with self._lk:
            self.seq += 1
            self.mark = tuple(i for i in self.mark if i not in legs)
        self._note("write", seq=self.seq, why="doubt")

    def _sample(self, flush: bool = False) -> tuple[list[float], float, str | None, c.Frame, bool] | None:
        """The reads and the frame they are counted in, sampled together, and the write they allow: (q, now, why, frame, rest), or None.
        `why` names a write the pacing does not hold back ('stop', 'rest', 'flush'); None: a periodic one."""
        m = self.machine
        if self.paused:  # no pass writes now; the power watch still runs where the state is
            self._alarm_seen(None)
            self._watch_paused()
            return None
        st = self._status_or_none()
        self._power_seen(st)
        self._alarm_seen(st)
        if st is None:
            return None
        if self._prev == "on" and st.state in ("stopped", "off"):
            self._owed = (
                True  # (the stop's write is owed until one is made: a pass with qok not ALL does not forfeit it)
            )
        self._prev = st.state
        q = _legs(st.q)
        qok = m.qok
        now = self.clock.now()
        frame = self.frame()
        if qok != wire.QOK_ALL or not all(math.isfinite(x) for x in q):
            return None  # (never a write over a leg whose angle is unknown: may_write would refuse it too)
        rest = self._at_rest(st.state, q, m.rx)
        why = self._unpaced(rest, q, flush)
        jumps: int = m.jumps  # (after the sample: a relabel between the two is counted against it, never missed)
        ok = self._continuous(q, frame, jumps)
        if ok:
            self._trail, self._jumps = tuple(q), jumps
        if self.pacer.failed_last and now - self.pacer.t < c.MIN_PERIOD_S:
            return None  # (a failed write is not retried faster than the period, a stop's included)
        if not (why or self.pacer.due(now, q)):
            return None
        if c.may_write(linked=m.lost is None, state=st.state, qok=qok, q=q, age_s=now - m.rx, reference_ok=ok):
            return (q, now, why, frame, rest)
        return None

    def _continuous(self, q: Sequence[float], frame: c.Frame, jumps: int) -> bool:
        """The reference may follow q: no hold pending, and no relabel since the last sample (before the first one, q as the file)."""
        if (
            self.machine.hold_enable is not None or self.held is not None
        ):  # (its own hold too: the IMU probe lifts Enable's for the probe, #340)
            return False
        if self._trail is None:
            return c.reference_ok(c.read_last_pose(self.path, frame), q, TURN, hold_pending=False)
        return self._followed(jumps)

    def _followed(self, jumps: int) -> bool:
        """The reads are followed from a sample that agreed with the reference, with no relabel since: the crank's motion is what moved them."""
        return self._trail is not None and jumps == self._jumps

    def _write(self, q: Sequence[float], now: float, why: str | None, frame: c.Frame, rest: bool) -> None:
        """The durable write, called under `_wlk` and not `_lk`: `seq` is read and written only under `_wlk`, the state under `_lk`."""
        seq = self.seq + 1
        try:
            c.write_last_pose(self.path, q, frame, seq, time.time(), rest)
        except (OSError, ValueError) as e:
            with self._lk:
                self.pacer.failed(now)
            self._note("write_failed", why=repr(e))
            return
        with self._lk:
            self.seq = seq
            self.pacer.wrote(now, q)
            self._marked = rest
            self._owed = False
        if why:
            self._note("write", seq=seq, why=why)
        self._ref_moved()

    def _unproved(self, proved: Sequence[int]) -> tuple[int, ...]:
        """The legs in doubt (held, or marked in the file, whatever its frame) that a commit proving `proved` leaves in doubt."""
        last = c.read_last_pose(self.path)
        return tuple(sorted({*self.doubted, *self.mark, *(() if last is None else last.doubt)} - set(proved)))

    def seed(
        self, calib: Calib, rev: int | None, angles: Sequence[float] | None = None, proved: Sequence[int] = ()
    ) -> None:
        """A rezero commit: the reference becomes the G474's angles (its turns are `calib`'s, the commit's). `proved`: the legs whose whole turn
        this commit settled (the ones it zeroed); a doubted leg outside it stays held (#935). `angles`: where a simulated machine truly stood,
        where the real one has only its reads (CMachine._boot: the previous session's stop, not the boot's own pick). Never raises: the commit has happened and rezero does not undo it on an error here, so a reference that cannot be written holds
        Enable instead."""
        m = self.machine
        # a rezero commit writes new zeros: what was proven about the old ones stands no more (host/rules/zeros.py)
        end_turns_proven(m)
        with self._wlk:
            left = self._unproved(proved)
            since = _origin(self._since, c.read_last_pose(self.path))  # (it survives a commit that leaves the doubt)
            try:
                q = _legs(m.status().q if angles is None else np.asarray(angles, float))
                c.seed_last_pose(
                    self.path,
                    q,
                    self.frame(calib),
                    self.seq + 1,
                    time.time(),
                    qok=m.qok,
                    doubt=left,
                    doubt_why=since[0],
                    doubt_t=since[1],
                )
            except Exception as e:  # noqa: BLE001 (any failure: the commit stands, the hold is what is left to do)
                with self._lk:
                    self._hold(
                        f"turn_doubt: no last_q (the reference after rev {rev} was not recorded: {e})",
                        left,
                    )
                return
            with self._lk:
                self.seq += 1
                self._trail, self._jumps = (
                    (tuple(q) if angles is None else None),
                    m.jumps,
                )  # (given angles are not reads that were followed)
                self.mark = ()
                self.pacer.wrote(self.clock.now(), q)
                self._marked = False  # (seed_last_pose writes it unmarked: the plate may still move)
                self._lift()
                if left:
                    self._hold(_left_why(left), left, since)
                self._note("seed", seq=self.seq, rev=rev)
            self._ref_moved()

    def _ref_moved(self) -> None:
        """`boot_ref` is this keeper's now, or the file holds a new pose: its answer may have moved."""
        if self._ref_holder is not None:
            self._ref_holder.refresh_ref()

    # ---- the housekeeping thread ----
    def start(self) -> None:
        self.thread = threading.Thread(target=self._loop, name="host-continuity", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self.thread is not None:
            self.thread.join(2.0)

    def _loop(self) -> None:
        while not self._stop.wait(HOUSEKEEP):
            try:
                self.housekeep()
            except Exception as e:  # noqa: BLE001 (a bad pass is logged; the session it keeps going)
                self._note("housekeep_failed", why=repr(e))

    def _note(self, kind: str, **kw: object) -> None:
        if self.log is not None:
            self.log.add(
                "continuity", what=kind, **kw
            )  # (EventLog.add's first parameter is the kind: `what` is this keeper's own)


def is_rotation_alarm(held: str | None) -> bool:
    return held is not None and held.split(":", 1)[0] == ROTATION_ALARM


def _left_why(legs: Sequence[int]) -> str:
    return "turn_doubt: continuity " + "; ".join(f"leg {i} turn unknown, re-zero it" for i in legs)


def _origin(since: Since, last: c.LastPose | None) -> Since:
    """Why and when the standing doubt began: this process's word, else the file's (a commit at open comes before the first look at it)."""
    return since if since[0] is not None or last is None else (last.doubt_why, last.doubt_t)


def _kept_why(last: c.LastPose) -> str:
    """A doubt from before this process, with the reason the file kept. It is a turn_doubt whatever raised it: nobody followed the angles across
    the restart, so a rotation alarm can no longer be dismissed (`_alarm_seen`), only calibrated away."""
    if last.doubt_why is None:
        return _left_why(last.doubt)
    at = "" if last.doubt_t is None else f"{datetime.fromtimestamp(last.doubt_t, timezone.utc):%Y-%m-%dT%H:%M:%SZ}, "
    return f"turn_doubt: {last.doubt_why.removeprefix('turn_doubt: ')} ({at}before a restart)"


def _word(i: int, v: c.Verdict) -> str:
    if v.kind == "flipped":
        return f"leg {i} k={v.k:+d} Δ={math.degrees(v.delta):.1f}°"
    if v.kind == "ambiguous":
        return f"leg {i} ambiguous Δ={math.degrees(v.delta):.1f}°"
    return f"leg {i} no angle"
