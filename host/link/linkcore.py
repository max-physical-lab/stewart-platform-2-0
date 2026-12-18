"""The real link's frame layer: the pipe, what is written and read, the newest STATUS and the replies waited for.

`LinkCore` owns the link: the pipe, the frames, the connection state, `lost`/`up` and the calibration it expects. It knows nothing of
supervision (host/link/linksup.py: the Supervisor holds a LinkCore and runs connect, watchdog, loss, reconnect) or of the Machine
calls (host/machine/realmachine.py: RealMachine holds both). Everything is shared state under `lock`/`cond` (the
reader thread, the host's tick and the operator's commands all touch it); a write has its own lock and a short timeout
(host/link/linkio.py WRITE_TIMEOUT), so no thread waits long on another's.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Callable

from . import linkrx, stopnote, wire
from .calmodel import Calib
from .faulttext import FaultText
from host.base.fwcfg import const
from .linkio import FW_SILENCE_S, REAL_LOCK_WAIT, WRITE_STALL_S, Transport
from host.base.clock import Clock
from host.base.linkvocab import AUX_KEEP, REPLY_TIMEOUT, LinkBusy, LinkClosed, LinkError
from host.base.eventlog import EventLog
from .lagwatch import LagWatch, flush
from .wirehealth import HEALTH_STALE_S
from .linkwatch import LinkWatch
from .rtt import Rtt
from .slowwrite import SlowWrites
from .targetgap import TargetFault, TargetGap
from .turnjump import TurnJumps

NOT_OPENED = "not opened"  # LinkCore.lost before any connect: the link is down, and nothing has said why yet
LINK_TIMEOUT = 0.05  # link s without a STATUS: the link is lost. Host-side STATUS gaps in a W-C session (1,324,244 within a connection): p50 1.25,
# p99 1.65, p99.99 6.84 ms, max 108.6 ms; over 10 ms 57, over 20 ms 9, over 50 ms 2 (both host stalls, 87.6 and 108.6 ms). All 146 W-C
# disconnects were write timeouts; none was a STATUS silence. 50 ms is about 7 x p99.99 (k = 8 would give 55 ms).
MOTION_READ_MAX_AGE = const(
    "READ_FRESH"
)  # use the board's position freshness budget, below its host silence budget (#1119)
Q_MAX = 3.0  # rad: a crank angle beyond this is a bug, not a pose (the crank swings -2.5..+1.5 over the full space)
CONFIG_RESEND = 0.2  # s between CONFIGs to a G474 that reset (reports another CRC while off/booting)
NO_CONFIG = 0  # the CRC a G474 reports until it is given a config (a dark start, #512)
CONFIG_STATES = ("off", "booting")  # the G474 takes a CONFIG only here (host/link/wire.py: the CONFIG rule)
DRAIN = 64  # reads one `pump` takes at most while the pipe still has bytes (a backlog of a stalled host)
IDLE_GATHER = 0.004  # link s the reader lets STATUS frames pile up while the tick rests (about 3 frames, 280 B; the emulator's pty holds 512)
DEAF_STALL = 0.04  # link s the G474's applied-TARGET count may stand still while we send before it is deaf
DEAF_WINDOW = 0.01  # s a TARGET is given to be applied before it counts as sent-and-ignored
DEAF_FRAMES = 16  # TARGETs written (and old enough) during a stall that make it deaf
# A host silence this close to the G474's own budget may have begun its hold (SC3, #1199), which its next HEALTH says (within HEALTH_STALE_S).
# Until then a TARGET count that stands is the hold's refusal, not deafness. The margin covers the gap the host measures at its writes
# against the one the G474 measures at their arrival (named, not measured).
HOLD_MARGIN_S = 0.05


HEALTH_KEEP = 4096  # HEALTH frames kept (10 Hz)
SLOW_WRITE = 0.002  # s: a write that took longer is counted (`slow_writes`, one line a window: host/link/slowwrite.py)
SLOW_WRITE_LINE = 0.02  # s: a slow write over this is also its own `slow_write` line (#495: the rest are counted only)


class LinkCore:
    lock_wait = REAL_LOCK_WAIT  # s a write waits for another thread's: the real port's write budget; machsel gives the emulator EMU_LOCK_WAIT
    idle = False  # the tick rests (host/served/realrun.py): the reader batches
    held: int | None  # the host-silence hold the G474 says is live (set in __init__, SC3 #1199)
    wake_tick: Callable[[], None] = staticmethod(
        lambda: None
    )  # the runner's, set as it starts: an Enable wakes the resting tick

    def __init__(
        self,
        connect: Callable[[], Transport],
        calib: Calib,
        clock: Clock | None,
        log: EventLog | None,
        link_timeout: float,
    ):
        self.connect, self.calib = connect, calib
        self.clock = clock or Clock()
        self.log = log or EventLog(clock=self.clock)
        self.link_timeout = link_timeout
        self.expect = calib.config().crc  # the config CRC the G474 must report
        self.expect_was: int | None = (
            None  # while an ORIGIN is in flight: the CRC the G474 reports until it has applied it (also ours)
        )
        self.relabel: tuple[int, ...] | None = (
            None  # the whole turns the G474 still owes (its ORIGIN's fate unknown, or a restored calibration's):
        )
        # an ORIGIN once it is off with every angle (linksup._relabel); a CONFIG never moves a leg that has its angle (fw_config.c, #524)
        # the CONFIG's q_ref (#517): the keeper's last pose; None: home (calib.home_crank)
        self.boot_ref: Callable[[Calib], tuple[float, ...] | None] | None = None
        self.adoptable: frozenset[int] = (
            frozenset()
        )  # CRCs a calibration journal says the G474 may hold (host/calrun/rezero.py journal_crcs): taken as they are, reconcile decides
        self.expect_fw = calib.expected_fw  # the firmware hash it must report, if the calibration names one
        self.lock, self.wlock = threading.Lock(), threading.Lock()  # state; writes
        self.pump_lock = (
            threading.Lock()
        )  # held by the reader while it pumps the pipe; a diagnosis read takes it (host/machine/realdiag.py)
        self.beat_at: float | None = (
            None  # perf_counter of the reader's last turn (None: the link is down), for the stall watch (host/base/stallwatch.py)
        )
        self.cond = threading.Condition(self.lock)
        self.tp: Transport | None = None
        self.dec = wire.Decoder()
        self.msg: wire.StatusMsg | None = None  # the newest STATUS (kept across a loss: its last word)
        self.conn_status = 0  # STATUS frames on this connection
        self.up = False  # connected and past the handshake (a runtime CONFIG resend is the reader's only then)
        self.rx = -math.inf  # link time of the last valid frame
        self.lost: str | None = NOT_OPENED
        # deaf: TARGETs we send are not applied (STATUS.tgt stands still): its USB receive hears nothing. held: the host-silence hold the
        # G474 last said is live (HEALTH quiet's count, host/link/linkrx.py), None: none; while it lasts the G474 refuses every TARGET, so
        # none is written and its standing count is no deafness; only a MOTION naming it ends it (SC3, #1199)
        # hold_unheard_until: link time until which a standing count may be a hold no HEALTH has told of yet (`target_sent`)
        self.deaf, self.held, self.hold_unheard_until = False, None, -math.inf
        self.sent_times: deque[float] = deque(maxlen=512)  # link time of each TARGET written on this connection
        # jumps: STATUS-to-STATUS steps of a leg of half a turn or more, a relabel (host/safety/lastpose.py follows the reads while none comes);
        # driven_jumps: those seen with the drives on, per leg (#929: no CONFIG or ORIGIN re-labels a leg then)
        self.jumps, self.driven_jumps = 0, (0,) * wire.N
        self.turns = TurnJumps(wire.N)  # each leg's reads judged for a whole-turn relabel (host/link/turnjump.py)
        self.tgt_last, self.tgt_changed, self.tgt_changed_g = (
            -1,
            -math.inf,
            math.nan,
        )  # the G474's applied-TARGET count; when it last moved (link s, G474 s)
        self.lagwatch = (
            LagWatch()
        )  # how late the STATUS are read, and the least STATUS arrival − its G474 time (all connections)
        self.trouble: str | None = (
            None  # a reason the reader must declare the link lost (a deaf G474, a foreign firmware)
        )
        self.enable_seq: int | None = (
            None  # the last `enable` written and not yet seen processed (STATUS.ack): the state it left is unknown
        )
        self.stopped: stopnote.Stop | None = None  # who stopped the machine and when, since it was last driven (#777)
        self.seq = 0  # the next command's
        self.waiting: set[int] = set()  # seqs whose REPLY somebody waits for; any other REPLY is logged and dropped
        self.replies: dict[
            int, wire.Answer
        ] = {}  # (a FAN is answered by a FanState, an MPWR by a MpwrState, or a Reply that refuses it)
        self.fw: int | None = None
        self.last_state: str | None = None
        self.fault = FaultText()
        self.cfg_sent, self.cfg_seq, self.cfg_note = -math.inf, -1, ""
        self.rx_seq: int | None = None
        self.bad_done = 0  # unparseable frames on earlier connections
        self.health_rx: deque = deque(
            maxlen=HEALTH_KEEP
        )  # (host s, HealthMsg) of the G474's diagnostic frames: 10 Hz, ~7 min kept
        self.aux_rx: deque = deque(
            maxlen=AUX_KEEP
        )  # (host s, AuxLine): the ESP32-C3's lines through the G474, oldest first
        self.aux_seq: int | None = (
            None  # the last AUXLINE's seq: a jump is lines the G474's USB could not take (stats aux_lost)
        )
        self.on_aux: Callable[[float, wire.AuxLine, int], None] | None = (
            None  # (now, AuxLine, lost) for each line, on the reader thread after it is filed (espaux.Heard: the ESP's clock)
        )
        self._stats_lock = threading.Lock()  # leaf lock: guards `stats` and `sent_times` (never nests another lock)
        self.stats = {
            "sent": 0,
            "dropped": 0,
            "status": 0,
            "missed": 0,
            "bad": 0,
            "bad_q": 0,
            "losses": 0,
            "reconnects": 0,
            "max_gap": 0.0,
            "write_stall_n": 0,
            "write_stall_max_ms": 0.0,
            "log_errors": 0,
            "raw_dropped": 0,
            "lag_flushes": 0,  # times the input was thrown away because the reader was not catching up (host/link/lagwatch.py)
            "enables_acked": 0,  # the Enables the G474 has processed (STATUS.ack passed their seq): a client tells its Enable was answered by this rising (#984)
        }  # write stalls past WRITE_STALL_S: counted, never a fault
        self.gap, self.inject = (
            TargetGap(),
            TargetFault(),
        )  # the TARGETs while on: their worst gap (/api/deploy `loop`, under _stats_lock), `link inject`
        self.slow = SlowWrites(
            self.log, self.clock, SLOW_WRITE, SLOW_WRITE_LINE
        )  # (#495: counted per second, not a line each)
        self.watch = LinkWatch(
            self.log, self.health, self.stats_snapshot
        )  # what explains a fault afterwards (host/link/linkwatch.py)
        self.rtt = (
            Rtt()
        )  # X47b: the USB round trip from STATUS.ack of POWER/CONFIG/ORIGIN, probes included (host/link/rtt.py)
        self._bad_crc: int | None = (
            None  # the G474's rejected-frame count at the last health frame (X47b: corroboration)
        )

    def holds(self, cfg: int) -> bool:
        """`cfg` (a STATUS's) is our config: the one we expect, or, while an ORIGIN is in flight, the one before it."""
        return cfg == self.expect or cfg == self.expect_was or cfg in self.adoptable

    @staticmethod
    def dark(m: wire.StatusMsg) -> bool:
        """A STATUS of a core that has no config yet and nothing powered (a dark start, #512): its own fault text ("motor power off") says why it waits."""
        return m.cfg == NO_CONFIG and m.status.state == "fault" and "on" not in m.status.drives

    def stats_snapshot(self) -> dict:
        """Thread-safe copy of the link counters (never races with concurrent key inserts from rtt/health)."""
        with self._stats_lock:
            return dict(self.stats)

    # ---- the link's state, changed by the supervisor and the machine (each method takes the lock its change always took) ----
    def _count(self, key: str, n: int = 1) -> None:
        with self._stats_lock:
            self.stats[key] = self.stats.get(key, 0) + n

    def _begin_connection(self, tp: Transport) -> None:
        """A new pipe: the connection's state starts empty; the handshake runs on it next."""
        with self.lock:
            self.bad_done += self.dec.bad
            self.tp = tp
            self.dec = wire.Decoder()
            self.conn_status = 0
            self.rx_seq = None
            self.waiting = set()
            self.replies = {}
            self.up = False
            self.deaf = False
            self.held, self.hold_unheard_until = None, -math.inf
            self.trouble = None
            self.cfg_note = ""
            self.enable_seq = None
            self.rtt.reset()  # X47b: a new connection re-aligns the TARGET count and drops the old seqs (host/link/rtt.py)
            self._bad_crc = None
            self.lagwatch.reset()
            with self._stats_lock:
                self.sent_times.clear()
                self.gap.last = None
            self.tgt_last, self.tgt_changed = -1, self.clock.now()

    def mark_up(self) -> None:
        """The handshake is through: the link is up and its runtime rules apply."""
        with self.lock:
            self.lost, self.up = None, True

    def _mark_lost(self, why: str) -> tuple[bool, wire.StatusMsg | None, bool]:
        """The link is lost (the first call wins). (True, the newest STATUS, opened) if this call declared it, (False, None, True) if it was
        lost already. `opened` is False for a loss before any pipe was opened (NOT_OPENED and no pipe: a reader that died before the first
        connect): nothing was open, so it is not counted as a loss. NOT_OPENED is no loss yet: the first real reason replaces it."""
        with self.lock:
            if self.lost is not None and self.lost != NOT_OPENED:
                return False, None, True
            opened = self.lost != NOT_OPENED or self.tp is not None
            self.lost, self.up = why, False
            if opened:
                with self._stats_lock:
                    self.stats["losses"] += 1
            return True, self.msg, opened

    def drop_pipe(self) -> None:
        """Let the pipe go. Under the write lock: a write in flight (the tick's TARGET, the stop worker's G474 stop) finishes or fails
        first, so the port is never closed under it (#273: pyserial then raised a TypeError from select on a None fd). A write holds the
        lock for at most its own transport timeout, so this waits boundedly; a writer queued behind it finds the pipe gone (`write`)."""
        with self.wlock:
            tp, self.tp = self.tp, None
            if tp is not None:
                tp.close()

    def _mark_waiting(self, seq: int) -> None:
        self.waiting.add(seq)

    def _unmark_waiting(self, seq: int) -> None:
        self.waiting.discard(seq)

    def set_enable_pending(self, seq: int) -> None:
        """An `enable` went out: until a STATUS acknowledges it, the state it left is unknown (a loss before that stops)."""
        self.enable_seq, self.idle = seq, False  # (first: the woken tick must see it pending)
        self.wake_tick()

    def target_sent(self, now: float, frame: wire.Target | None = None) -> None:
        """A TARGET was written at link time `now`. One the host made more than the G474's silence budget ago (a `link inject` delay's burst) is a backlog to
        the G474: it drops it and does not count it (fw_admit.c, #1116), so it is no TARGET the deaf check can say went unheard."""
        stale = frame is not None and now - frame.tag > FW_SILENCE_S
        with self._stats_lock:
            if not stale:
                if self.sent_times and now - self.sent_times[-1] >= FW_SILENCE_S - HOLD_MARGIN_S:
                    self.hold_unheard_until = now + HEALTH_STALE_S  # (the G474 may hold since: its HEALTH will say)
                self.sent_times.append(now)
            self.stats["sent"] += 1
            self.gap.note(now, self.last_state == "on")

    def beats(self) -> dict[str, Callable[[], float | None]]:
        """The stall watch's (host/base/stallwatch.py): the reader's turn, and the last TARGET written with the drives on. That silence is what
        the G474 holds on (and lets go past T_release), whether the tick was late or `send` refused on a stale STATUS (#945)."""
        return {"real-link": lambda: self.beat_at, "target": lambda: self.gap.beat if self.lost is None else None}

    def target_gap_ms(self) -> float:
        with self._stats_lock:
            return self.gap.ms(self.clock.now(), self.lost is None)

    def _restamp_rx(self) -> None:
        """The silence of a diagnosis read was its own: the reader resumes with a fresh stamp (host/machine/realmachine.py diag)."""
        self.rx = self.clock.now()

    def _adopt_reported(self, calib: Calib) -> bool:
        """`calib` becomes the calibration iff the G474 reports its CRC; False and nothing changed otherwise."""
        with self.cond:
            if self.msg is None or self.msg.cfg != calib.config().crc:
                return False
            self.calib = calib
            self.expect = calib.config().crc
            self.expect_was = None
            self.cfg_note = ""
        return True

    def _expect_calib(self, calib: Calib, cfg_sent: float) -> None:
        """`calib` is the calibration from now on; `cfg_sent` is when the CONFIG was last sent (the supervision's resend clock)."""
        with self.cond:
            self.calib, self.expect = calib, calib.config().crc
            self.cfg_sent = cfg_sent

    def _begin_origin(self, seq: int, new: Calib, old: Calib) -> None:
        """An ORIGIN is in flight: `new` is expected, the CRC before it is still accepted until it is applied."""
        with self.cond:
            self.waiting.add(seq)
            self.calib, self.expect, self.expect_was = new, new.config().crc, old.config().crc
            self.cfg_sent = (
                self.clock.now()
            )  # (a STATUS before the G474 has applied it must not look like a reset to send our CONFIG over)

    def end_origin(self, old: Calib, applied: bool) -> None:
        """The ORIGIN is answered: refused keeps `old`; applied owes nothing; lost in flight owes its turns again (an ORIGIN is absolute: harmless)."""
        with self.cond:
            if not applied and self.lost is None:  # refused: ours stays what it was
                self.calib, self.expect = old, old.config().crc
            elif not applied:  # lost in flight: its fate is unknown
                self.relabel = tuple(self.calib.turns)
            else:
                self.relabel = None
            self.expect_was = None

    # ---- writing ----
    def _next(self) -> int:
        with self.lock:
            self.seq = (self.seq + 1) & 0xFFFF
            return self.seq

    has_firmware = True  # a G474 answers over the link

    def health(self) -> list:
        with self.cond:
            return list(self.health_rx)

    def write(self, msg, resync: bool = False) -> None:
        """One frame down the pipe, then the raw log (queued: the pipe never waits for a disk). `resync`: a 0x00 goes first, so a
        frame cut short by an earlier write that timed out (a prefix stays in the pipe) ends there and this one is read whole
        (both decoders skip the empty frame): the stop that loss, close and the handshake write is never swallowed."""
        tp = self.tp
        if tp is None:
            raise LinkClosed("no pipe")
        data = wire.encode(msg)
        if resync:
            data = b"\x00" + data
        if not self.wlock.acquire(timeout=self.lock_wait):
            raise LinkBusy(f"write lock held past {self.lock_wait * 1e3:.0f} ms")
        if (
            self.tp is not tp
        ):  # the pipe changed while this frame waited for the lock: never write to a closed port (#273)
            self.wlock.release()
            if self.tp is None:  # let go (a loss or a close): the link is down
                raise LinkClosed("pipe let go before the write")
            raise LinkBusy(
                "the pipe was replaced while this frame waited: not sent"
            )  # a new connection is up: not a loss of it
        rtt_seq = (
            msg.seq if isinstance(msg, (wire.PowerCmd, wire.ConfigCmd, wire.OriginCmd)) else None
        )  # X47b: the seq the ack will name
        # X47b: both sources record a write BEFORE it is written. A G474 that applies it can answer in a STATUS the reader handles before
        # this thread returns: recorded after, that STATUS counts a TARGET the meter has not seen (a false reset, measured on the logs).
        t_rtt = self.clock.now()
        if isinstance(msg, wire.PowerCmd):
            self.stopped = stopnote.written(self.stopped, msg.action, t_rtt)
        if rtt_seq is not None:
            self.rtt.ack.sent(rtt_seq, t_rtt)
        t0 = time.monotonic()
        done = False
        try:
            tp.write(data)
            done = True
        finally:
            slow = time.monotonic() - t0
            self.wlock.release()
            if not done and rtt_seq is not None:
                self.rtt.ack.discard(rtt_seq)  # the command never left: no ack can come
            if (
                done and slow > WRITE_STALL_S
            ):  # a stall the write budget rode out (X43): counted in the status and the log, not a fault
                ms = round(slow * 1e3, 2)
                with self._stats_lock:
                    self.stats["write_stall_n"] += 1
                    self.stats["write_stall_max_ms"] = max(self.stats["write_stall_max_ms"], ms)
                self.log.add("write_stall", ms=ms, msg=type(msg).__name__)
            self.slow.note(
                slow, type(msg).__name__, t_rtt
            )  # (counted per window; over SLOW_WRITE_LINE also its own line: host/link/slowwrite.py)
            if self.log.raw is not None:  # (also a write that failed: what was tried is data; `down` never raises)
                self.log.raw.down(data)

    def _send_config(self, wait: bool = True) -> int:
        """CONFIG; `wait`: somebody collects the REPLY (the handshake), else it is only logged (the runtime resend)."""
        seq = self._next()
        self.cfg_sent, self.cfg_seq = self.clock.now(), seq
        if wait:
            self.waiting.add(seq)
        ref = (
            self.boot_ref(self.calib) if self.boot_ref is not None else None
        )  # every CONFIG carries a reference (#517)
        self.write(self.calib.config(seq, ref or self.calib.home_crank()))
        self.log.add(
            "config",
            seq=seq,
            cfg=self.expect,
            legmap=list(self.calib.legmap),
            sign=list(self.calib.sign),
            turns=list(self.calib.turns),
        )
        return seq

    def _await_reply(self, seq: int) -> wire.Reply:
        """The REPLY to command `seq` (a POWER, CONFIG, ORIGIN or AUX)."""
        got = self._await_answer(seq)
        if not isinstance(got, wire.Reply):
            raise LinkError(f"command {seq} was answered with a {type(got).__name__}, not a REPLY")
        return got

    def _await_answer(self, seq: int) -> wire.Answer:
        """The reader delivers it (the tick's or the operator's thread waits here): a REPLY, or a FANST (to a FAN) or an MPWRST (to an MPWR)."""
        deadline = self.clock.now() + REPLY_TIMEOUT
        try:
            with self.cond:
                while seq not in self.replies:
                    left = deadline - self.clock.now()
                    if left <= 0 or self.lost is not None:
                        raise LinkError(f"no reply to command {seq}" + (f" ({self.lost})" if self.lost else ""))
                    self.cond.wait(self.clock.wall(min(left, 0.05)))
                return self.replies.pop(seq)
        finally:
            self.waiting.discard(seq)
            self.replies.pop(seq, None)

    # ---- reading ----
    def pump(self, timeout: float) -> bool:
        """Read what arrives (up to `timeout` wall s for the first bytes), then everything already in the pipe, and take every
        frame; True if a valid STATUS came. The pipe is drained before anyone judges the silence: a host stalled by its own
        work finds a backlog, not a quiet G474."""
        tp = self.tp
        if tp is None:
            return False
        got = False
        if self.idle:
            self.clock.sleep(IDLE_GATHER)
        data = tp.read(timeout)
        for _ in range(DRAIN):
            if not data:
                break
            now = self.clock.now()
            if self.log.raw is not None:
                self.log.raw.up(data)
            for m in self.dec.feed(data):
                got = self.on_frame(m, now) or got
            data = tp.read(0.0)
        if self.lagwatch.act:
            self._catch_up()
        self.slow.due()  # (#495: a window of slow writes is written when it is over, even if no write comes after it)
        health = self.log.health()  # (#325: what the logs lost, in the frame as it happens, not only at close)
        with self._stats_lock:
            self.stats["bad"] = self.bad_done + self.dec.bad
            self.stats.update(health)
        return got

    def on_frame(self, m, now: float) -> bool:
        """One frame in; True if it was a STATUS."""
        if not isinstance(m, wire.StatusMsg):
            linkrx.on_other(self, m, now)
            return False
        with self.cond:
            gap = now - self.rx
            miss = (m.seq - self.rx_seq - 1) & 0xFFFF if self.rx_seq is not None else 0
            self.rx_seq, self.rx, self.msg = m.seq, now, m
            enable_acked = (
                self.enable_seq is not None and (m.ack - self.enable_seq) & 0xFFFF < 0x8000
            )  # it was processed: this STATUS shows what came of it
            if enable_acked:
                self.enable_seq = None
            self.conn_status += 1
            with self._stats_lock:
                self.stats["enables_acked"] += (
                    enable_acked  # (after self.msg above: a reader of the count reads the status after it, never one before)
                )
                if math.isfinite(gap):
                    self.stats["max_gap"] = max(self.stats["max_gap"], gap)
                if 0 < miss < 1000:
                    self.stats["missed"] += miss
                self.stats["status"] += 1
            old_fw, old_state, self.fw, self.last_state = self.fw, self.last_state, m.fw, m.status.state
            old_fault = self.fault.seen(m.status.fault)
            if self.up:
                self.check_heard(m, now)
        if self.rtt.ack.on_status(m.ack, now):  # X47b: a POWER/CONFIG/ORIGIN this STATUS acknowledges
            fields = self.rtt.fields()
            with self._stats_lock:
                self.stats.update(fields)
        if m.fw != old_fw:
            self.log.add("firmware", fw=m.fw, was=old_fw, expected=self.expect_fw)
        self.fault.log(m, old_state, old_fault, self.log, self.watch)
        self.track_turns(m, old_state, miss > 0)
        if self.up:
            self.supervise_status(m, now)
        return True

    def track_turns(self, m: wire.StatusMsg, old_state: str | None, lost: bool = False) -> None:
        """A relabel (host/link/turnjump.py) counts a jump and is logged; with the drives on it counts per leg too. `lost`: STATUS went missing before this one."""
        driven = "on" in (old_state, m.status.state)
        if got := self.turns.judge(m.qok, m.status.q, m.status.t, driven, lost):
            self.jumps += 1
            if driven:
                self.driven_jumps = tuple(n + any(i == leg for leg, _ in got) for i, n in enumerate(self.driven_jumps))
            self.log.add(
                "turn_jump",
                legs=[i for i, _ in got],
                was=[round(w, 4) for _, w in got],
                q=[round(float(m.status.q[i]), 4) for i, _ in got],
            )

    def supervise_status(self, m: wire.StatusMsg, now: float) -> None:
        """Runtime rules on a STATUS (the supervisor adds the loss): the CONFIG resend of a G474 that reset, the firmware it runs."""
        st = m.status
        if not self.holds(m.cfg):
            # a dark start (#512): no wiring is held, so nothing is re-mapped under the drives' power-up (fw_config takes it while booting)
            unconfigured = m.cfg == NO_CONFIG
            if st.state in CONFIG_STATES and (
                "on" not in st.drives or unconfigured
            ):  # (booting with drives it found on is powered: never under power, Q2)
                if now - self.cfg_sent > CONFIG_RESEND:  # it reset (booting/off, another CRC): it takes ours now
                    try:
                        self._send_config(wait=False)
                    except (LinkClosed, LinkError):
                        pass  # the supervisor sees it; a busy lock (LinkBusy) is retried at the next STATUS
            elif not self.dark(m) and not self.cfg_note.startswith(
                "powered:"
            ):  # (a dark start holds no wiring: nothing to say about power)
                self.cfg_note = (
                    f"powered: the G474 is {st.state} and holds config {m.cfg:#010x}, not sent again under power"
                )
                self.log.add("config_mismatch_powered", state=st.state, cfg=m.cfg, expect=self.expect)
        if self.expect_fw is not None and m.fw != self.expect_fw:
            self.trouble = f"the G474 now runs firmware {m.fw:#010x}, the calibration expects {self.expect_fw:#010x}"

    def check_heard(self, m: wire.StatusMsg, now: float) -> None:
        """The G474 counts the TARGETs it applies (STATUS.tgt, any state): while we write TARGETs and the count stands still it is
        deaf (its USB receive hung), whatever else its STATUS says. Only a stall is looked at, so a frame the wire lost costs nothing.
        The stall is timed on the G474's own clock (STATUS.now), not by when its STATUS reached us: an emulator a loaded computer held
        for 150 ms sends its STATUS late, each with the count as it was then, and read by our clock that was a deaf G474 (11-30).
        Only the TARGETs due are counted: those at or before the emulator's published world. A TARGET past the world is not yet owed
        (an emulator held behind the cap has not reached it), so it cannot make a G474 look deaf; a live emulator under load still applies
        every due TARGET as its world passes it, and a deaf one does not, whether or not it is held."""
        made = self.lagwatch.made(m.status.now, now)
        self.lagwatch.note(now, max(0.0, now - made))
        if m.tgt != self.tgt_last:
            self.tgt_last, self.tgt_changed, self.tgt_changed_g = m.tgt, now, m.status.now
            return
        stood = m.status.now - self.tgt_changed_g
        if (
            self.deaf
            or self.held is not None
            or now < self.hold_unheard_until
            or (stood if math.isfinite(stood) else now - self.tgt_changed) < DEAF_STALL
        ):  # (a hold refuses TARGETs: a count that stands then is the hold's, heard of or not yet, SC3 #1199)
            return
        changed = self.tgt_changed_g + self.lagwatch.least
        lo, hi = (changed if math.isfinite(changed) else self.tgt_changed), made - DEAF_WINDOW
        due = self.clock.world_link()  # None: a real machine, every TARGET is owed
        with self._stats_lock:
            sent = tuple(self.sent_times)
        n = sum(1 for ts in sent if lo < ts < hi and (due is None or ts <= due))
        if n >= DEAF_FRAMES:
            self.deaf = True
            self.trouble = f"the G474 applied none of our last {n} TARGETs (tgt stands at {m.tgt}): its USB receive hears nothing, or drops what it hears"
            self.log.add(
                "deaf",
                tgt=m.tgt,
                sent=n,
                stalled=round(now - self.tgt_changed, 4),
                state=m.status.state,
                late=round(now - made, 4),
            )

    @property
    def lag(self) -> float:  # s: how far behind real time the newest STATUS was read (host/link/lagwatch.py)
        return self.lagwatch.lag

    def motion_read_stale(self, now: float) -> bool:
        """Call with the link lock held so the STATUS, receipt time and measured lag belong to one read."""
        return now - self.rx + self.lag >= MOTION_READ_MAX_AGE

    @property
    def blind(
        self,
    ) -> bool:  # read later than the link's own timeout after the G474 sent it: a judgment from it (no reply, no ack) is not a finding
        return self.lag > self.link_timeout

    def _catch_up(self) -> None:
        """The reader is not catching up (host/link/lagwatch.py): throw the input away, or, after the flush did not help, lose the link."""
        act, lag = self.lagwatch.take(), self.lag
        if act == "give_up":
            self.trouble = f"the host reads the G474 {lag:.1f} s late and flushing its input did not bring it back"
            self.log.add("lag_give_up", lag=round(lag, 3))
        elif flush(self.tp):
            self.dec.buf.clear()  # (a frame cut by the flush must not be glued to the next bytes)
            with self._stats_lock:
                self.stats["lag_flushes"] += 1
            self.log.add("lag_flush", lag=round(lag, 3))

    def ack_note(self, seq: int) -> str:
        """Why a command got no REPLY, from the G474's own `ack`: it processed it (the answer was lost) or it did not hear it."""
        msg = self.msg
        if self.blind:  # (#1109: the last STATUS read was 13 s old; its ack said 194 while the G474 had processed 196)
            return f"unknown: the host reads the G474 {self.lag:.1f} s late (the STATUS it has says ack {msg.ack if msg else '?'}, command {seq})"
        if msg is not None and msg.ack == seq:
            return "the G474 processed it (STATUS.ack) but the REPLY did not arrive"
        return f"the G474 never processed it (STATUS.ack {msg.ack if msg else '?'}, command {seq}): its USB receive may be deaf"
