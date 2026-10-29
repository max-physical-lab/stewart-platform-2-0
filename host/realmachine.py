"""The real G474 behind host/machine.py's `Machine`: the same three calls the simulator answers, over a byte pipe.

    send(q, t)     one TARGET frame (host/wire.py): six crank angles and the host's tick time t, written at once (not while
                   the link is down or its status stale: the host then extrapolates the last reads, which is not a pose to hold)
    status()       the newest STATUS the G474 sent, as the same `Status` SimMachine returns (its own clock's stamps;
                   host/clocksync.py maps them), or a fault one while the link is down
    power(action) a POWER frame, answered by the G474's REPLY: a refusal is the ValueError the simulator raises
`open()` connects, sends the calibration's CONFIG (host/calib.py) and waits for a STATUS that holds it; `close()`
stops the drives (F7: braked and holding, never released) and lets go. The tick is the host's (host/realrun.py):
nothing here sleeps on the host's behalf, a reader thread parses what arrives.

The link is supervised (docs/hardware/controller-g474.md §5-6: a silent PC is the G474's fault after 250 ms and
its drives hold; here is the PC's half). No STATUS for `link_timeout` (the G474 sends one every 1.25 ms), a read or
write error, or an unparseable stream are a LOSS: the host sends `stop` if it can still write (brake and hold:
never `release`, which lets the platform fall: lessons-from-1.0 D), reports `fault: link lost …` at once so the
host stops driving and follows the encoders, closes the pipe and reconnects with backoff. It never enables again
by itself: a recovered machine is found `stopped`/`fault`/`off` (or still `on`, if the loss was short: the host then
holds where it is, host/host.py) and the operator's Enable is what drives. A G474 that reports another config CRC
(it reset) is sent the CONFIG again and held `fault` until it reports ours. Everything is in the event log.
"""

from __future__ import annotations

import math
import threading
from dataclasses import replace
from typing import Callable

import numpy as np

from . import wire
from .calib import Calib
from .linkio import Clock, EventLog, LinkClosed, LinkError, Transport
from .machine import Status

LINK_TIMEOUT = 0.05  # link s without a STATUS: the link is lost (40 of the G474's 1.25 ms reports)
REPLY_TIMEOUT = 0.5  # s a POWER or CONFIG waits for its REPLY
CONNECT_TIMEOUT = 3.0  # s open() waits for a STATUS holding the config
RECONNECT = (0.25, 2.0)  # s: the first wait before a new connect, and the most it backs off to
Q_MAX = 3.0  # rad: a crank angle beyond this is a bug, not a pose (the crank swings -2.5..+1.5 over the full space)
CONFIG_RESEND = 0.2  # s between CONFIGs to a G474 that reports another CRC
IDLE_STATES = ("off", "booting")  # a loss in these needs no stop (the drives are disabled)


class RealMachine:
    def __init__(self, connect: Callable[[], Transport], calib: Calib, clock: Clock | None = None,
                 log: EventLog | None = None, link_timeout: float = LINK_TIMEOUT, reconnect: bool = True,
                 stop_on_loss: bool = True):
        self.connect, self.calib = connect, calib
        self.clock = clock or Clock()
        self.log = log or EventLog(clock=self.clock)
        self.link_timeout, self.auto_reconnect, self.stop_on_loss = link_timeout, reconnect, stop_on_loss
        self.expect = calib.config().crc  # the config CRC the G474 must report
        self.lock, self.wlock = threading.Lock(), threading.Lock()  # state; writes
        self.cond = threading.Condition(self.lock)
        self.tp: Transport | None = None
        self.dec = wire.Decoder()
        self.msg: wire.StatusMsg | None = None  # the newest STATUS (kept across a loss: its last word)
        self.ready = self.heard = False  # on this connection: a STATUS came / one holding our config came
        self.rx = -math.inf  # link time of the last valid frame
        self.lost: str | None = "not opened"
        self.closing = False
        self.seq = 0  # the next command's
        self.replies: dict[int, wire.Reply] = {}
        self.fw: int | None = None
        self.last_state: str | None = None
        self.cfg_sent = -math.inf
        self.rx_seq: int | None = None
        self.stats = {"sent": 0, "dropped": 0, "status": 0, "missed": 0, "bad": 0, "losses": 0, "reconnects": 0, "max_gap": 0.0}
        self.thread: threading.Thread | None = None

    # ---- lifecycle ----
    def open(self) -> RealMachine:
        """Connect and configure; LinkError if no STATUS holding our config comes within CONNECT_TIMEOUT."""
        if self.thread is not None:
            raise LinkError("already open")
        self._connect()
        self.thread = threading.Thread(target=self._run, name="real-link", daemon=True)
        self.thread.start()
        return self

    def _connect(self) -> None:
        """One connect attempt: the pipe, CONFIG, and the wait for a STATUS that holds it (LinkError otherwise)."""
        try:
            tp = self.connect()
        except OSError as e:  # (LinkClosed from a transport; a factory's own FileNotFoundError, …)
            raise LinkError(f"cannot open the device: {e}") from e
        with self.lock:
            self.tp, self.dec, self.ready, self.heard, self.rx_seq, self.replies = tp, wire.Decoder(), False, False, None, {}
        self.log.add("connect")
        deadline = self.clock.now() + CONNECT_TIMEOUT
        try:
            self._send_config()
            while self.clock.now() < deadline:
                self._pump(self.clock.wall(0.01))
                if self.ready:
                    break
            else:
                msg = self.msg
                raise LinkError("no STATUS holding our config: " + (
                    "the G474 sent nothing" if msg is None or not self.heard
                    else f"it holds CRC {msg.cfg:#x}, we sent {self.expect:#x}"))
        except (LinkClosed, LinkError) as e:
            self._drop_pipe()
            raise (e if isinstance(e, LinkError) else LinkError(str(e))) from e
        with self.lock:
            self.lost = None
        self.log.add("up", fw=self.fw, cfg=self.expect)

    def close(self, stop: bool = True) -> None:
        """Stop the drives that are running (braked and holding: never released) and let the link go."""
        self.closing = True
        if stop and self.lost is None and self.msg is not None and self.msg.status.state in ("on", "enabling"):
            try:
                self._write(wire.PowerCmd(self._next(), "stop"))
                self.log.add("stop", why="close")
            except LinkClosed:
                pass
        if self.thread is not None:
            self.thread.join(2.0)
        self._drop_pipe()
        self.log.add("closed", **self.stats)
        self.log.close()

    # ---- the Machine ----
    def send(self, q, t: float | None = None) -> None:
        """Crank angles `q` (rad) for host time `t` (default: now). Dropped (counted) while the link is down or unconfigured."""
        q = np.asarray(q, float)
        msg = self.msg
        if msg is not None and msg.status.state == "on" and (not np.isfinite(q).all() or np.abs(q).max() > Q_MAX):
            raise ValueError(f"crank angles {np.round(q, 3).tolist()} are not a pose (|q| > {Q_MAX} rad or not finite)")
        if self.lost is not None or msg is None or msg.cfg != self.expect or self.clock.now() - self.rx > self.link_timeout:
            self.stats["dropped"] += 1  # (a stale status: the host's follow-the-encoders angles are extrapolated from reads that stopped)
            return
        try:
            self._write(wire.Target(self.clock.now() if t is None else t, q))
            self.stats["sent"] += 1
        except LinkClosed as e:
            self._lose(f"write: {e}")

    def status(self) -> Status:
        with self.lock:
            msg, lost, age = self.msg, self.lost, self.clock.now() - self.rx
        if msg is None:  # (only before open() returned)
            raise LinkError(f"no status from the G474 ({lost})")
        st = msg.status
        if lost is None and age > self.link_timeout:  # (the reader decides whether it is a loss, once it has drained the pipe:
            lost = f"no status for {age * 1e3:.0f} ms"  # a host stalled by its own work finds a backlog, not silence)
        if lost is not None:
            return replace(st, state="fault", clearable=False, fault=f"link lost: {lost} (the G474 last said {st.state})")
        if msg.cfg != self.expect:
            return replace(st, state="fault", clearable=False,
                           fault=f"the G474 holds config {msg.cfg:#010x}, ours is {self.expect:#010x}: sending it again")
        return st

    def power(self, action: str) -> None:
        """enable, release, stop or clear. ValueError: the G474 refused (its reason); LinkError: no answer."""
        if action not in wire.ACTIONS:
            raise ValueError(f"power {action!r}: enable, release, stop or clear")
        if self.lost is not None:
            raise LinkError(f"power {action}: the link is down ({self.lost})")
        seq = self._next()
        self.log.add("power", action=action, seq=seq)
        self._write_or_lose(wire.PowerCmd(seq, action))
        rep = self._await_reply(seq)
        self.log.add("reply", action=action, seq=seq, ok=rep.ok, text=rep.text)
        if not rep.ok:
            raise ValueError(rep.text or f"{action} refused")

    # ---- the link ----
    def _next(self) -> int:
        with self.lock:
            self.seq = (self.seq + 1) & 0xFFFF
            return self.seq

    def _write(self, msg) -> None:
        tp = self.tp
        if tp is None:
            raise LinkClosed("no pipe")
        data = wire.encode(msg)
        with self.wlock:
            tp.write(data)

    def _write_or_lose(self, msg) -> None:
        try:
            self._write(msg)
        except LinkClosed as e:
            self._lose(f"write: {e}")
            raise LinkError(f"link lost: {e}") from e

    def _send_config(self) -> None:
        self.cfg_sent = self.clock.now()
        self._write(self.calib.config(self._next()))
        self.log.add("config", cfg=self.expect, legmap=list(self.calib.legmap), sign=list(self.calib.sign), turns=list(self.calib.turns))

    def _await_reply(self, seq: int) -> wire.Reply:
        deadline = self.clock.now() + REPLY_TIMEOUT
        with self.cond:
            while seq not in self.replies:
                left = deadline - self.clock.now()
                if left <= 0 or self.lost is not None:
                    raise LinkError(f"no reply to command {seq}" + (f" ({self.lost})" if self.lost else ""))
                self.cond.wait(self.clock.wall(min(left, 0.05)))
            return self.replies.pop(seq)

    def _pump(self, timeout: float) -> None:
        """Read what arrives (up to `timeout` wall s) and take every frame in it."""
        tp = self.tp
        if tp is None:
            return
        data = tp.read(timeout)
        if data:
            now = self.clock.now()
            for m in self.dec.feed(data):
                self._on(m, now)
            self.stats["bad"] = self.dec.bad

    def _on(self, m, now: float) -> None:
        with self.cond:
            if isinstance(m, wire.Reply):
                self.replies[m.seq] = m
                self.cond.notify_all()
                return
            if not isinstance(m, wire.StatusMsg):
                return
            gap = now - self.rx
            if math.isfinite(gap):
                self.stats["max_gap"] = max(self.stats["max_gap"], gap)
            if self.rx_seq is not None and (miss := (m.seq - self.rx_seq - 1) & 0xFFFF) and miss < 1000:
                self.stats["missed"] += miss
            self.rx_seq, self.rx, self.msg = m.seq, now, m
            self.heard, self.ready = True, self.ready or m.cfg == self.expect
            self.stats["status"] += 1
            old_fw, old_state, self.fw, self.last_state = self.fw, self.last_state, m.fw, m.status.state
        if m.fw != old_fw:
            self.log.add("firmware", fw=m.fw, was=old_fw)
        if m.status.state != old_state:
            self.log.add("state", state=m.status.state, was=old_state, drives=list(m.status.drives), fault=m.status.fault)
        if m.cfg != self.expect and now - self.cfg_sent > CONFIG_RESEND:  # it reset, or never got ours
            try:
                self._send_config()
            except LinkClosed:
                pass  # the supervisor sees it

    def _run(self) -> None:
        """The reader: frames in, the silence watchdog, and the reconnect after a loss."""
        wait = RECONNECT[0]
        while not self.closing:
            if self.lost is not None:
                if not self.auto_reconnect:
                    self.clock.sleep(0.05)
                    continue
                self.clock.sleep(wait)
                try:
                    self._connect()
                    self.stats["reconnects"] += 1
                    wait = RECONNECT[0]
                except LinkError as e:
                    self.log.add("reconnect_failed", why=str(e))
                    wait = min(wait * 2, RECONNECT[1])
                continue
            try:
                self._pump(self.clock.wall(self.link_timeout / 4))
            except LinkClosed as e:
                self._lose(f"read: {e}")
                continue
            if self.dec.bad > self.stats["status"] + 50 and self.stats["status"] < 10:  # noise only: not our G474
                self._lose(f"the stream does not parse ({self.dec.last_error})")
            elif self.clock.now() - self.rx > self.link_timeout:
                self._lose(f"no status for {(self.clock.now() - self.rx) * 1e3:.0f} ms")

    def _lose(self, why: str) -> None:
        """The link is lost: stop what runs (if the pipe still takes a write), say so, let the pipe go."""
        with self.lock:
            if self.lost is not None:
                return
            self.lost = why
            was = None if self.msg is None else self.msg.status.state
            self.stats["losses"] += 1
        self.log.add("lost", why=why, was=was)
        if self.stop_on_loss and was not in IDLE_STATES and not self.closing:
            try:
                self._write(wire.PowerCmd(self._next(), "stop"))
                self.log.add("stop", why="link lost")
                self.clock.sleep(0.01)  # (a CDC write is on the bus before the port closes)
            except LinkClosed as e:
                self.log.add("stop_failed", why=str(e))  # the G474's own USB_FAULT (250 ms) holds it
        self._drop_pipe()
        with self.cond:
            self.cond.notify_all()

    def _drop_pipe(self) -> None:
        tp, self.tp = self.tp, None
        if tp is not None:
            tp.close()
