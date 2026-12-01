"""The real G474 behind host/machine/machine.py's `Machine`: the same three calls the simulator answers, over a byte pipe.

    send(q, t)     one TARGET frame (host/link/wire.py): six crank angles and the host's tick time t, written at once (not while
                   the link is down or its status stale: the host then extrapolates the last reads, which is not a pose to hold;
                   never a crank angle that is not a pose: non-finite or beyond Q_MAX; none at all while a leg's position is unknown)
    status()       the newest STATUS the G474 sent, as the same `Status` the simulated machine returns (its own clock's stamps;
                   host/link/clocksync.py maps them; a leg the G474 reports as not valid, STATUS.qok, has NaN for q and t: unknown, not a
                   pose), or a fault one while the link is down
    power(action)  a POWER frame, answered by the G474's REPLY: a refusal is the ValueError the simulator raises. Everything but
                   `stop` needs a live link (no loss, a fresh STATUS holding our config); `stop` goes out whenever a pipe is open
`open()` connects (host/link/linksup.py: the handshake: no CONFIG to a powered G474, a machine found on is stopped) and starts the
reader thread; `close()` stops the drives (braked and holding, never released) and lets go. The tick is the host's
(host/served/realrun.py): nothing here sleeps on the host's behalf. Supervision (the watchdog, the loss, the reconnect) is
host/link/linksup.py, the frames host/link/linkcore.py; the G474 is the C firmware (`firmware/g474`, branch claude/fw-g474) or, without
hardware, the same C firmware inside host/emu/emulator.py.
"""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import Callable

import numpy as np

from host.link import wire
from host.machine import realdiag
from host.link.calmodel import Calib
from host.link.wiremsg import MAX_TURNS
from host.link.linkcore import LINK_TIMEOUT, LOCK_WAIT, Q_MAX, REPLY_TIMEOUT
from host.link.linkio import Clock, EventLog, LinkClosed, LinkError, Transport
from host.link.linksup import CONNECT_TIMEOUT, RECONNECT, RUNNING, Supervisor, running  # noqa: F401 — re-exported
from host.link.wiremsg import Status


class DiagRefused(ValueError):
    """`diag` refused: `code` names why (streaming: a drive may be on; no_link: no live pipe; busy: the reader or the writer did not let go)."""

    def __init__(self, code: str, why: str):
        super().__init__(f"fw log refused ({code}): {why}")
        self.code = code


class RealMachine(Supervisor):
    def __init__(self, connect: Callable[[], Transport], calib: Calib, clock: Clock | None = None,
                 log: EventLog | None = None, link_timeout: float = LINK_TIMEOUT):
        super().__init__(connect, calib, clock, log, link_timeout)
        self.hold_enable: str | None = None  # set when the calibration journal holds an operation whose outcome is unknown (host/calrun/rezero.py)
        self.zeros_unverified: str | None = None  # set after a re-zero until a still checks it (host/calrun/zerocheck.py): Enable and driving are refused
        self.enable_check: Callable[[], None] | None = None  # called at each Enable, before the hold (host/safety/lastpose.py: the whole-turn check)

    def adopt(self, calib: Calib) -> bool:
        """Take `calib` as this machine's calibration, if and only if the G474 reports its CRC (ORIGIN applied, the host died before the file
        was written). False: the G474 holds another config, and nothing changed."""
        with self.cond:
            if self.msg is None or self.msg.cfg != calib.config().crc:
                return False
            self.calib, self.expect, self.expect_was, self.cfg_note = calib, calib.config().crc, None, ""
        return True

    # ---- lifecycle ----
    def open(self) -> RealMachine:
        """Connect and configure; LinkError (the reason) if the G474 cannot be reached or driven. The log is closed then."""
        if self.thread is not None:
            raise LinkError("already open")
        try:
            self._connect()
        except BaseException as e:
            self.closing = True
            self._drop_pipe()
            self.log.add("open_failed", why=str(e))
            self.log.close()
            raise
        self.thread = threading.Thread(target=self._run, name="real-link", daemon=True)
        self.thread.start()
        return self

    def close(self, stop: bool = True) -> None:
        """Stop the drives that are running (braked and holding: never released) and let the link go."""
        msg = self.msg
        if stop and self.tp is not None and (running(msg) or self.enable_seq is not None):  # (before `closing`: a loss that
            try:  # the reader declares meanwhile skips its own stop once `closing` is set, and the pipe would be dropped unstopped)
                self._write(wire.PowerCmd(self._next(), "stop"), resync=True)
                self.clock.sleep(0.01)  # (the write is on the bus before the port closes)
                self.log.add("stop", why="close")
            except LinkClosed as e:
                self.log.add("stop_failed", why=str(e))
        self.closing = True
        if self.thread is not None:
            self.thread.join(2.0)
        self._drop_pipe()
        self.log.add("closed", **self.stats, **self.log.health())
        self.log.close()

    # ---- the Machine ----
    @property
    def qok(self) -> int:
        """STATUS.qok of the newest STATUS: bit i set = leg i's angle is valid (0 before any)."""
        msg = self.msg
        return 0 if msg is None else msg.qok

    def send(self, q, t: float | None = None) -> None:
        """Crank angles `q` (rad) for host time `t` (default: now). ValueError if the machine is on and `q` is not a pose; dropped
        (counted) while the link is down, unconfigured or stale, or if `q` is not a pose and the machine is not on."""
        q = np.asarray(q, float)
        msg = self.msg
        if msg is not None and msg.qok != wire.QOK_ALL:  # a leg's position is unknown: nothing derived from the reads is a target
            self.stats["dropped_qok"] = self.stats.get("dropped_qok", 0) + 1
            return
        if q.shape != (wire.N,) or not np.isfinite(q).all() or np.abs(q).max() > Q_MAX:
            self.stats["bad_q"] += 1  # (the host follows the encoders while it is not driving, and a booting machine has none)
            if msg is not None and msg.status.state == "on":
                raise ValueError(f"crank angles {np.round(q, 3).tolist()} are not a pose (|q| > {Q_MAX} rad or not finite)")
            return
        now = self.clock.now()
        if self.lost is not None or msg is None or not self.holds(msg.cfg) or now - self.rx > self.link_timeout:
            self.stats["dropped"] += 1  # (a stale status: the host's follow-the-encoders angles are extrapolated from reads that stopped)
            return
        try:
            self._write(wire.Target(now if t is None else t, q))
            self.last_send = now
            self.sent_times.append(now)
            self.stats["sent"] += 1
        except LinkClosed as e:
            self._lose(f"write: {e}")

    def status(self) -> Status:
        with self.lock:
            msg, lost, age = self.msg, self.lost, self.clock.now() - self.rx
        if msg is None:  # (only before open() returned)
            raise LinkError(f"no status from the G474 ({lost})")
        st = self._known(msg)
        if lost is None and age > self.link_timeout:  # (the reader decides whether it is a loss, once it has drained the pipe:
            lost = f"no status for {age * 1e3:.0f} ms"  # a host stalled by its own work finds a backlog, not silence)
        if lost is not None:
            return replace(st, state="fault", clearable=False, fault=f"link lost: {lost} (the G474 last said {st.state})")
        if not self.holds(msg.cfg):
            return replace(st, state="fault", clearable=False,
                           fault=self.cfg_note or f"the G474 holds config {msg.cfg:#010x}, ours is {self.expect:#010x}: sending it again")
        return st

    @staticmethod
    def _known(msg: wire.StatusMsg) -> Status:
        """The Status with the legs the G474 does not know (qok) as unknown: NaN q and t, which the host reads as no pose."""
        st = msg.status
        bad = msg.bad_legs
        if not bad:
            return st
        q, t = st.q.copy(), st.t.copy()
        q[bad], t[bad] = np.nan, np.nan
        return replace(st, q=q, t=t)

    def power(self, action: str, leg: int | None = None) -> None:
        """enable, release, stop, clear, or reboot (`leg` 0-5: that drive; off or fault only). ValueError: refused (the G474's
        reason, or here: enable while a leg's position is unknown; the G474 itself asks twice for a release over unknown legs);
        LinkError: no link, or no answer (the link is then declared lost: the supervisor reconnects and stops a machine it finds on)."""
        if action not in wire.ACTIONS:
            raise ValueError(f"power {action!r}: one of {', '.join(wire.ACTIONS)}")
        if (leg is not None) != (action in wire.LEG_ACTIONS) or (leg is not None and not 0 <= leg < wire.N):
            raise ValueError(f"power {action}: " + ("needs a leg 0-5" if action in wire.LEG_ACTIONS else "takes no leg"))
        if action == "stop":
            return self._stop()
        if action == "enable" and self.enable_check is not None:
            self.enable_check()  # (a G474 reset since the last Enable may have relabelled a leg: judged again here, not once at open)
        if action == "enable" and self.hold_enable:  # (the message starts `cal_pending:`, which becomes the verdict code)
            raise ValueError(f"enable: {self.hold_enable}")
        if action == "enable" and self.zeros_unverified:  # (the hub's own check clears it; the page's gate asks for it first)
            raise ValueError(f"enable: {self.zeros_unverified}")
        self._require_live(f"power {action}")
        msg = self.msg
        assert msg is not None
        if action == "enable" and msg.qok != wire.QOK_ALL:
            raise ValueError(f"enable: legs {msg.bad_legs} have no valid position after a reset (STATUS.qok {msg.qok:#04x}): "
                             "the platform's pose is unknown; Stop, support it, Release, then `power reboot <leg>` for each of those legs")
        if action == "reboot" and msg.status.state not in ("off", "fault"):
            raise ValueError(f"reboot: not while {msg.status.state} (off or fault only)")
        self._command(action, leg)

    def set_calib(self, new) -> None:
        """The calibration the host holds from now (a `calrun.current`: the file's new keys). Its CONFIG is expected from now on, and an off
        G474 holding another is sent ours at once (the supervision: cfg_sent in the past)."""
        with self.cond:
            self.calib, self.expect = new, new.config().crc
            self.cfg_sent = -1e9

    def origin(self, turns: dict[int, int], origin: dict | None = None) -> None:
        """ORIGIN (host/link/wire.py): set each leg's whole crank turn (`turns`: leg -> k) in the G474's frame, live: nothing moves. Only while off
        or stopped. The calibration this machine holds takes the same turns, so the CRC the G474 reports stays ours; the caller saves it.
        ValueError: refused (the G474's reason); LinkError: no link or no answer (declared lost: the G474 may or may not have applied it)."""
        if not turns or any(not 0 <= i < wire.N or type(k) is not int or abs(k) > MAX_TURNS for i, k in turns.items()):
            raise ValueError(f"origin: want leg (0-{wire.N - 1}) -> whole turn (within ±{MAX_TURNS}), got {turns!r}")
        self._require_live("origin")
        state = self.status().state
        if state not in ("off", "stopped"):
            raise ValueError(f"origin: not while {state} (off or stopped only: Stop first)")
        old = self.calib
        new = replace(old, turns=tuple(turns.get(i, old.turns[i]) for i in range(wire.N)))
        seq = self._next()
        with self.cond:
            self.waiting.add(seq)
            self.calib, self.expect, self.expect_was = new, new.config().crc, old.config().crc
            self.cfg_sent = self.clock.now()  # (a STATUS before the G474 has applied it must not look like a reset to send our CONFIG over)
        ok = False
        try:
            self._write(wire.OriginCmd(seq, tuple(turns.get(i, wire.NO_TURN) for i in range(wire.N))))
            self.log.add("origin", seq=seq, turns=dict(turns), cfg=self.expect, **(origin or {}))  # (origin: who asked, host/cal/calstore.py origin_of)
            rep = self._await_reply(seq)
            self.log.add("reply", action="origin", seq=seq, ok=rep.ok, text=rep.text)
            ok = rep.ok
            if not rep.ok:
                raise ValueError(rep.text or "origin refused")
        except LinkClosed as e:
            self.waiting.discard(seq)
            self._lose(f"write: {e}")
            raise LinkError(f"link lost: {e}") from e
        except LinkError as e:
            if self.lost is None:
                self._lose(f"no reply to origin: {self._ack_note(seq)}")
            raise LinkError(f"origin: {e}") from e
        finally:
            with self.cond:
                if not ok and self.lost is None:  # refused: ours stays what it was
                    self.calib, self.expect = old, old.config().crc
                self.expect_was = None

    def _require_live(self, what: str) -> None:
        msg, now = self.msg, self.clock.now()
        if self.lost is not None:
            raise LinkError(f"{what}: the link is down ({self.lost})")
        if self.deaf:
            raise LinkError(f"{what}: the G474 is not applying our TARGETs ({self.trouble or 'deaf'})")
        if msg is None or not self.holds(msg.cfg):
            raise LinkError(f"{what}: the G474 does not hold our config yet ({self.cfg_note or 'sending it'})")
        if now - self.rx > self.link_timeout:
            raise LinkError(f"{what}: the G474's status is {(now - self.rx) * 1e3:.0f} ms old (> {self.link_timeout * 1e3:.0f} ms)")

    def _command(self, action: str, leg: int | None = None) -> None:
        seq = self._next()
        self.waiting.add(seq)
        if action == "enable":
            self.enable_seq = seq  # (until a STATUS acknowledges it: a loss before that stops, whatever the state last said)
        try:
            self._write(wire.PowerCmd(seq, action, leg), resync=action == "stop")
        except LinkClosed as e:
            self.waiting.discard(seq)
            self.log.add("power", action=action, seq=seq, leg=leg, failed=str(e))
            self._lose(f"write: {e}")
            raise LinkError(f"link lost: {e}") from e
        self.log.add("power", action=action, seq=seq, leg=leg)
        try:
            rep = self._await_reply(seq)
        except LinkError as e:
            if self.lost is None:  # the link looks alive (STATUS flows) and the command was not answered: the G474 does not hear us
                note = self._ack_note(seq)
                self.log.add("no_reply", action=action, seq=seq, note=note)
                self._lose(f"no reply to power {action}: {note}", force_stop=action == "enable")  # (it may have been enabling)
            raise LinkError(f"power {action}: {e}") from e
        self.log.add("reply", action=action, seq=seq, ok=rep.ok, text=rep.text)
        if not rep.ok:
            raise ValueError(rep.text or f"{action} refused")

    def _stop(self) -> None:
        """`stop` goes out whenever a pipe is open, a loss in progress included (brake and hold is never the wrong thing to say)."""
        if self.tp is None:
            raise LinkError(f"power stop: no pipe to the G474 ({self.lost}); it holds by itself after 250 ms of silence")
        if self.lost is None:
            self._command("stop")
            return
        seq = self._next()
        try:
            self._write(wire.PowerCmd(seq, "stop"), resync=True)
        except LinkClosed as e:
            raise LinkError(f"power stop: {e}") from e
        self.log.add("stop", why=f"operator, link lost ({self.lost})")  # (no answer is waited for: the pipe is being dropped)

    # ---- the console read (fw.log) ----
    def diag(self, wait: float = 1.0) -> dict:
        """LOG! -> {text, complete, wait}: the console's text (host/machine/realdiag.py), read with the reader held. Refused (DiagRefused, with a
        `code`) while a drive may be on (streaming: nothing is read) or without a live pipe. The reader is held for this read only and is let
        go in a finally; the freshness it had is restored (this host's own silence is not the G474's). The binary frames are not touched:
        they go on being decoded by the reader once it resumes; the ones that come during the read are not decoded."""
        if not 0 < wait <= 5:
            raise ValueError(f"fw log: wait {wait!r} s: 0 < wait <= 5")
        try:
            st = self.status()
        except LinkError as e:
            raise DiagRefused("no_link", str(e)) from e
        if st.state == "on" or "on" in st.drives:
            raise DiagRefused("streaming", f"the drives are {st.state} {list(st.drives)}: Release first (the console is read with the drives off)")
        if self.tp is None or self.lost is not None:
            raise DiagRefused("no_link", str(self.lost or "not connected"))
        if not self.pump_lock.acquire(timeout=REPLY_TIMEOUT):
            raise DiagRefused("busy", "the reader did not let the pipe go")
        raw = bytearray()
        try:
            if not self.wlock.acquire(timeout=LOCK_WAIT):
                raise DiagRefused("busy", "the pipe's write lock is held")
            try:
                self.tp.write(realdiag.LOG_WORD)
            finally:
                self.wlock.release()
            end = self.clock.now() + wait
            while self.clock.now() < end and not realdiag.done(bytes(raw)):
                raw += self.tp.read(self.clock.wall(0.05))
        except LinkClosed as e:
            raise DiagRefused("no_link", str(e)) from e
        finally:
            self.rx = self.clock.now()  # (the silence was this read's: the reader resumes with a fresh stamp)
            self.pump_lock.release()
        text = realdiag.text_of(bytes(raw))
        return {"text": text, "complete": realdiag.END.decode() in text, "wait": wait}
