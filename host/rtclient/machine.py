"""The machine a hub serves (the G474, or the emulator behind its pipe), through `sp2-daemon` over Unix domain socket IPC."""

from __future__ import annotations

import contextlib
import logging
import math
from collections import deque
from dataclasses import replace
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

from core import cpuuse, paths
from kin.tilt import TiltCone
from host import jsonlog
from host.base import stallctx
from host.base.rate import HOST_HZ
from host.link import stopnote, wire
from host.link.calmodel import Calib
from host.base.clock import HOLD_MAX, Clock
from host.base.fwcfg import const
from host.base.eventlog import EventLog
from host.link.linkwatch import LinkWatch
from host.base.linkvocab import AUX_KEEP, FanState, LinkError, MpwrState, Status, Unanswered, aux_lost, board_refusal
from host.base.refused import Refused
from host.machine import espaux, espota
from host.machine.machine import DiagRefused, check_enable, enable_held_refusal
from host.sense.imumount import RANGE as IM_RANGE
from host.machine.silence import HostSilence, current as silence_current, of as silence_of

from .conn import RtClient, RtDaemonProcess, RtError, RtRpcRefused
from .env import Binary
from .protocol import ENGINE_COUNTS, GYRO_STATES, LINK_COUNTS, PROTOCOL, TapeSample, Telemetry, resume_params
from .rises import Rises

_DEFAULT_TTL_S = 0.05
# the daemon's telemetry leaves every TELEM_STRIDE ticks of its loop (rtcore sp2-daemon rt_loop.rs TELEM_STRIDE; tests/test_rtclient_open_deadline.py
# holds the two equal). The loop paces on link time and waits for nothing else: not the serial link, telemetry flows with the link down.
TELEM_STRIDE = 16

_log = logging.getLogger(__name__)


def silence_s(rate_hz: float) -> float:
    """Link s without telemetry after which the daemon is silent: a frame leaves every TELEM_STRIDE ticks (20 ms at 800 Hz), and by the end of the
    G474's host-silence budget past that (FW_USB_QUIET, 250 ms) the board holds against its host by itself."""
    return TELEM_STRIDE / rate_hz + const("USB_QUIET")


def open_telemetry_s(rate_hz: float, clock: Clock) -> float:
    """Wall s open() waits for the daemon's first telemetry before it refuses (#1346 B3: no machine that reports nothing), derived per machine
    kind (#1530). On the real machine link time is the wall, and a daemon that is silent (`silence_s`) is not fit to drive, so the open refuses
    and the relink tries again. On the emulator link time is its clock file's, which is
    held while the emulator's world lags, up to HOLD_MAX (host/base/clock.py: a lag shorter than that is latency, not a loss), and runs at
    the clock's scale. Until 12-19 a flat 3 s, not derived; it refused one emulator open on a loaded oscar (job 34518)."""
    if clock.path is None:
        return silence_s(rate_hz)
    return TELEM_STRIDE / rate_hz / clock.k + HOLD_MAX


# s that close() waits for the outcome of its stop: sp2-daemon tells it within its reply timeout (0.5 s, REPLY_TIMEOUT_S in
# serial_handshake.rs) of the write, which follows the Stop within a tick and a serial pass (#1303)
CLOSE_STOP_S = 1.0
FAULT_TEXT_ROWS = 16  # fault_text rows per state: a fault text the G474 keeps rewriting is not a flood
# the HEALTH frames health() keeps: the G474 sends 10 Hz, so about 7 minutes
HEALTH_KEEP = 4096


def _cfg_patch(calib: Calib, q_ref: tuple[float | None, ...] | None = None) -> dict[str, Any]:
    return {
        "addr": [*map(int, calib.legmap)],
        "sign": [*map(int, calib.sign)],
        "turns": [*map(int, calib.turns)],
        "current": [*map(int, calib.current_ma)],
        "q_ref": None if q_ref is None else [None if (x is None or not np.isfinite(x)) else float(x) for x in q_ref],
    }


def _calib_to_daemon_config(
    calib: Calib,
    link_timeout_s: float | None,
    q_ref: tuple[float | None, ...] | None = None,
    adoptable: frozenset[int] = frozenset(),
) -> dict[str, Any]:
    cfg = _cfg_patch(calib, q_ref)
    if calib.expected_fw is not None:
        cfg["expected_fw"] = int(calib.expected_fw)
    if link_timeout_s is not None:
        cfg["link_timeout_s"] = float(link_timeout_s)
    if adoptable:
        cfg["adoptable"] = [int(x) for x in sorted(adoptable)]
    return cfg


class _AuxLink:
    """Minimal AUX facade over `sp2-daemon` so `espaux`, `TiltWatch`, `realsense` and recordings work on `RtMachine`."""

    msg = None
    stopped: Any = None
    on_aux: Any = None
    _seq: int | None = None

    def __init__(self, m: RtMachine) -> None:
        self._m = m
        self.clock = m.clock
        self.log = m.log
        self._lost = 0
        self._out = 0
        self.cond, self.aux_rx = threading.Condition(), deque[tuple[float, wire.AuxLine]](maxlen=AUX_KEEP)
        self._rep: dict[int, wire.Reply] = {}

    def _next(self) -> int:
        with self.cond:
            self._out = (self._out + 1) & 0xFFFF
            return self._out

    def _mark_waiting(self, _seq: int) -> None:
        pass

    _unmark_waiting = _mark_waiting

    def write(self, msg: wire.AuxCmd) -> None:
        try:
            self._m._call_rpc("aux", {"text": msg.text})
            self._rep[msg.seq] = wire.Reply(msg.seq, True, "")
        except ValueError as e:
            self._rep[msg.seq] = wire.Reply(msg.seq, False, str(e))

    def _await_reply(self, seq: int) -> wire.Reply:
        return self._rep.pop(seq)

    def feed(self, now: float, seq: int, text: str, *, sensor_receipt: float | None = None) -> None:
        m = wire.AuxLine(seq, text)
        with self.cond:
            lost = aux_lost(self._seq, seq)
            self._lost += lost
            self._seq = seq
            self.aux_rx.append((now, m))
            self.cond.notify_all()
        if (hear := self.on_aux) is not None:
            hear(now if sensor_receipt is None else sensor_receipt, m, lost)

    def stats_snapshot(self) -> dict[str, int]:
        return {"aux_lost": self._lost}

    @property
    def lost(self) -> str | None:
        return self._m.lost

    @property
    def up(self) -> bool:
        return self._m.lost is None

    def target_gap_ms(self) -> float | None:
        """The daemon's RT tick lateness max over its recent ring, in ms: the host-load signal. Not a gap between TARGET writes; the name is kept for jobdesk's reader. None until the daemon has measured it (its first telemetry)."""
        if (ms := self._m.stats.get("jitter_max_ms")) is None:
            return None
        return float(ms)


class Abandon(NamedTuple):
    """A motion the daemon abandoned (the `motion_abandoned` event, #1525)."""

    why: str  # the daemon's reason
    mode: str  # the mode it ended: Trajectory or PoseStream
    traj_id: int | None  # a trajectory's: the id it was loaded under (host/served/orders.py path_of); None for a stream


class RtMachine:
    has_firmware = True
    _adoptable = frozenset[int]()

    @property
    def adoptable(self) -> frozenset[int]:
        """The config CRCs the G474 may keep with no CONFIG written over them (a calibration journal's pending ORIGIN: machsel passes it,
        reconcile settles it). sp2-daemon owns the set (#1348): it is the spawn config's before open, and a change after open is sent to
        the daemon (`adoptable`), so realsession's clearing after reconcile reaches the one place that acts on it."""
        return self._adoptable

    @adoptable.setter
    def adoptable(self, crcs: frozenset[int]) -> None:
        if self._client is not None:
            self._call_rpc("adoptable", {"crcs": [int(x) for x in sorted(crcs)]})
        self._adoptable = frozenset(crcs)

    boot_ref: Callable[[Calib], tuple[float | None, ...] | None] | None = None
    # the reference sp2-daemon holds for every CONFIG it writes (the handshake's, a resend after a G474 reboot), as last sent; None: unknown
    _ref_sent: tuple[float | None, ...] | None = None
    enable_check: Callable[[], None] | None = None
    hold_enable: str | None = None
    zeros_unverified: str | None = None
    turns_proven: bool = (
        False  # in memory only (a hub restart clears it): the camera's whole-turn proof (host/rules/zeros.py)
    )
    turns_epoch: int = 0  # counts every end of the state: a proof taken across one is void (host/rules/zeros.py)
    turns_writes: int = 0  # origin and set_calib in flight: no proof is set meanwhile (host/rules/zeros.py)
    last_trip: str | None = None
    board_fault: str | None = None
    _motor_supply: str | None = None
    on_tape_cb: Callable[[list[TapeSample]], None] | None = None
    telemetry_cb: Callable[[Telemetry], None] | None = None
    # host time − the daemon's link time, least seen (None: no telemetry with a known link time yet); whether the last telemetry's link time
    # was NaN (logged once when it starts); the tape ticks with no host time (no link offset yet, or no link time of their own): counted
    _link_off: float | None = None
    _link_unknown: bool = False
    _untimed: int = 0
    # the tape samples the daemon dropped since this client connected (its `tape_dropped` event's running total)
    tape_dropped: int = 0
    _proc: RtDaemonProcess | None = None
    _client: RtClient | None = None

    def __init__(
        self,
        device: str,
        calib: Calib,
        binary: Binary,  # the daemon to launch, resolved once by the hub; status reports this record (#1383)
        clock: Clock | None = None,
        log: EventLog | None = None,
        rate_hz: float = HOST_HZ,
        link_timeout: float | None = None,
        rig_path: Path | None = None,
    ) -> None:
        self._device = device
        self.binary = binary
        self._rate_hz = float(rate_hz)
        self._link_timeout = link_timeout
        self._ref_lock = (
            threading.Lock()
        )  # one reference computed and sent at a time: an older one never lands after a newer one
        self._rig_path, self.calib, self.clock = rig_path or (paths.ASSETS / "rig.json"), calib, clock or Clock()
        self.log, self._link_lost = log or EventLog(None, self.clock, raw=False), "not opened"
        self.lock_wait = 0.0
        self.silent_reboots = 0
        self._rises = Rises()
        # guards the turns-proven state's count and flag: an end and a proof's set are serialized (host/rules/zeros.py prove_turns_unless_ended)
        self.turns_lock = threading.Lock()
        self.rx = 0.0
        self._heard: float | None = None  # when the daemon's last telemetry came (host s); None: none yet
        # `jumps` (#1507): the daemon's count of whole-turn relabels, in every board state, read from the same telemetry frame as the reads
        # (Telemetry.relabels), so the keeper (host/safety/lastpose.py), which samples the reads and then the count, never follows a
        # relabelled read its count has not reached. `_jumps_last`: the most it has read (under `_jumps_lock`: never back), for a call with no
        # frame. A daemon counts from 0, so this machine opens one daemon only (`_opened`): a relink builds a new machine and a new keeper, which
        # judges the reference file (host/served/relink.py -> Session.opened). `_relabels_seen`: the last frame's per-leg counts, for the
        # turn_jump line
        self._jumps_last, self._jumps_lock, self._opened = 0, threading.Lock(), False
        self._relabels_seen: tuple[tuple[int, ...], tuple[float, ...]] | None = None
        # the last motion in hand the daemon abandoned and the watchdog has not taken yet (`motion_abandoned` events, #1525: take_abandon)
        self._abandoned: Abandon | None = None
        self._abandon_lock = threading.Lock()
        # the board state the G474's last STATUS said while the link was up (telemetry `board_state`): a lost link's fault names it (`to_status`)
        self._last_said: str | None = None
        # the board state the last `board_state` event told, kept across connections: the daemon
        # tells the first STATUS of each connection, so a reconnect into the same state is no change (#1546)
        self._board_state_seen: str | None = None
        # the fault text the last `board_state` event carried, and the fault_text rows the current state has written
        self._fault_text_seen: str | None = None
        self._fault_text_rows = 0
        # a loss was logged and no connection has come up since: the daemon's failed attempts are the reconnect's (`reconnect_failed`, #1544)
        self._reconnecting = False
        self.link: Any = _AuxLink(self)
        # the G474's HEALTH frames, decoded by sp2-daemon ("health" events, `_on_health`): (host s, HealthMsg), oldest first, for health() and
        # host_silence(); logged by LinkWatch (host/link/linkwatch.py)
        # (host s, HealthMsg); the host s is None while untimed: no link offset yet
        self._health_rx: deque[tuple[float | None, Any]] = deque(maxlen=HEALTH_KEEP)
        # the daemon's own drop counts, told with each HEALTH frame (#1675): snapshots its telemetry ring had no room for,
        # and certified tube targets dropped for want of room; 0 until a frame tells them, shown in `stats` and logged on each rise
        self.daemon_telem_dropped = 0
        self.daemon_tube_overflow = 0
        self._health_lock = threading.Lock()
        self._health = LinkWatch(self.log)
        self._thermal = cpuuse.thermal()  # read as each daemon stall arrives: the level then
        # a held silence of the link reader asks for the machine's picture here (`thread_hold`), as StallWatch asks its snapshot (#1272)
        self._snapshot = stallctx.Snapshot(self._stall_context)
        # the stop outcomes heard (`stop_outcome`, #1303): close() waits for the one of its own stop before the daemon ends
        self._stops = threading.Condition()
        self._stops_heard = 0

    def open(self) -> RtMachine:
        if self._client is not None:
            raise LinkError("RtMachine already open")
        # a second daemon would count relabels from 0: a count the keeper holds could come back (#1507)
        if self._opened:
            raise LinkError("RtMachine opens once: a relink builds a new machine and a new keeper")
        self._opened = True
        ref = self._ref_sent = self._ref(self.calib)
        cfg = _calib_to_daemon_config(self.calib, self._link_timeout, ref, self.adoptable)
        # a connection's HEALTH is its own: the last connection's is not this machine's state (host_silence)
        with self._health_lock:
            self._health_rx.clear()
        self._link_off, self._link_unknown, self._untimed, self._heard = None, False, 0, None
        self._rises.clear()
        try:
            self._proc = RtDaemonProcess(
                self.binary.path,
                self._device,
                self._rig_path,
                cfg,
                self._rate_hz,
                self._link_timeout,
                clock_path=None if self.clock.path is None else Path(self.clock.path),
                raw_base=self.log.raw_base,
            )
            self._client = RtClient(self._proc.sock_path, self.handle_telemetry, self._handle_tape, self.handle_event)
            if (pong := self._client.rpc("ping", timeout_s=2.0)) != f"pong {PROTOCOL}":
                theirs = pong.removeprefix("pong").strip() or "sp2.rt/1"  # (a v1 daemon answered a bare "pong")
                raise LinkError(
                    f"sp2-daemon speaks {theirs}, this host {PROTOCOL}: rebuild it (deploy/build-rtcore.sh)"
                )
            # The daemon's link watch runs (link_watch.rs): it is started before the IPC thread that answered the ping, and a daemon whose watch
            # did not start exits without answering (sp2-daemon lib.rs run_daemon). The link-stall metric's evidence that a watch ran in this
            # session (host/analysis/linkstall.py): without it a session with no silence is NOT MEASURED, never 0 (#1272). It says the watch's
            # thread was started, not that it has looked, nor that it lives on (a later panic of it is not seen); a stale socket file answers nothing (no listener). Its silences reach this log through the daemon's event ring, so a
            # session that lost events (`rt_events_dropped`) reads its counts as a lower bound (linkstall `at_least`).
            self.log.add("stall_watch", who="rust")
            budget = open_telemetry_s(self._rate_hz, self.clock)
            self._link_lost, t0 = None, time.monotonic()
            while self._snap() is None:
                if (why := self.reader_failed) is not None:
                    raise LinkError(why)
                if time.monotonic() - t0 >= budget:
                    raise LinkError(f"sp2-daemon sent no telemetry within {budget:.3g} s of open")
                time.sleep(0.005)
            # how long the first frame took against its budget: the data a later re-derivation reads (#1530)
            self.log.add(
                "rt_open", first_telemetry_ms=round((time.monotonic() - t0) * 1e3, 1), budget_s=round(budget, 3)
            )
        except BaseException as e:
            self.close(stop=False)
            raise LinkError(f"rtcore open failed: {e}") from e
        return self

    def close(self, stop: bool = True) -> None:
        up = self.lost is None
        # the link's counters as it closes, read while the daemon's telemetry is still there (the link's close row, #1325)
        closing = self.stats if self._snap() is not None else None
        client, self._client, proc, self._proc = self._client, None, self._proc, None
        opened = client is not None or proc is not None
        if client is not None:
            if stop and client.connected:
                self._close_stop(client, up)
            if client.connected:
                with contextlib.suppress(RtError):
                    client.rpc("shutdown", timeout_s=0.5)
            client.close()
        if proc is not None:
            proc.close()
        self._link_lost, self._motor_supply, self.board_fault = "closed", None, None
        if opened:  # no telemetry heard: the zeros of no counts
            self.log.add("closed", **(closing or self.stats))
        self.log.close()

    def _close_stop(self, client: RtClient, up: bool) -> None:
        """The close's Stop, and its outcome logged before the daemon ends (`_on_stop_outcome`): once the session ends no client hears it
        (#1303). With the link down the stop is owed to the board, not written, so no outcome comes: none is waited for."""
        with self._stops:
            heard = self._stops_heard
        try:
            client.rpc("stop", timeout_s=0.5)
        except RtError as e:
            self.log.add("stop_failed", cause="operator", why=f"close: the Stop did not reach sp2-daemon: {e}")
            return
        if not up:
            return
        with self._stops:
            if not self._stops.wait_for(lambda: self._stops_heard > heard, CLOSE_STOP_S):
                self.log.add(
                    "stop_failed",
                    cause="operator",
                    why=f"close: sp2-daemon told no outcome of the Stop within {CLOSE_STOP_S:g} s",
                )

    def _on_stop_outcome(self, ev: dict[str, Any]) -> None:
        """A stop sp2-daemon wrote to the board and how it ended (rtcore stop_owed.rs `outcome`, #1303): `stop` when the board took it,
        `stop_refused` when it answered with a refusal, `stop_failed` when it was not written or no reply came. `cause` is who decided it
        (operator, client_eof, connect, link_loss, trip, recovery, recovery_held; and host_died, the host's own stop_failed when its stop did not reach the
        daemon: host/served/rtrun.py `_died`); `why` is the daemon's text, with the board's words. The stop that took is also who stopped
        the machine (host/link/stopnote.py daemon_stop: frame.board and status say it, #1665) and is said in the hub log, where a stop
        otherwise left no line."""
        cause, text = str(ev.get("cause", "")), str(ev.get("text", ""))
        kind = "stop" if ev.get("ok") else "stop_refused" if ev.get("refused") else "stop_failed"
        self.log.add(kind, cause=cause, why=text)
        self.link.stopped = stopnote.daemon_stop(self.link.stopped, cause, text, self.clock.now(), bool(ev.get("ok")))
        jsonlog.event(
            _log,
            logging.INFO if ev.get("ok") else logging.WARNING,
            "machine_stop",
            f"sp2-daemon: {kind} ({cause}): {text}",
            cause=cause,
            outcome=kind,
        )
        with self._stops:
            self._stops_heard += 1
            self._stops.notify_all()

    @property
    def silent(self) -> str | None:
        """Why the daemon's last frame no longer tells how the machine is: no other has come for `silence_s` (#2003). None: they come, or one is there
        that this host has yet to read (a host held up itself says nothing about the daemon)."""
        limit = silence_s(self._rate_hz)
        if (c := self._client) is None or self._heard is None or self.clock.now() - self._heard <= limit or c.unread():
            return None
        return f"sp2-daemon has said nothing for over {limit:.2g} s"

    def telemetry_gap(self, snap: Telemetry | None) -> str | None:
        """Why a frame cannot describe the board now. Unread bytes rule out silence, but cannot make an old sample current."""
        if self._client is None or snap is None:
            return self.silent
        if self.clock.now() - self.host_time(snap.link_s) <= silence_s(self._rate_hz):
            return None
        return self.silent or "stale daemon telemetry"

    def _snap(self) -> Telemetry | None:
        """The daemon's last frame, with the board fields withheld until current. None when disconnected."""
        if (
            (c := self._client) is None
            or not c.connected
            or (self._proc is not None and self._proc.poll() is not None)
            or (s := c.latest_telemetry()) is None
        ):
            return None
        return s if self.telemetry_gap(s) is None else s.unlinked()

    @property
    def client(self) -> RtClient | None:
        return self._client

    @property
    def reader_failed(self) -> str | None:
        if self._proc is not None and (rc := self._proc.poll()) is not None:
            return f"sp2-daemon exited unexpectedly with code {rc}"
        return self._client.rx_error if self._client is not None else None

    @property
    def lost(self) -> str | None:
        if (s := self._snap()) is None:
            return self.reader_failed or self._link_lost or "IPC disconnected"
        # a recorded loss outranks the snapshot: telemetry can trail the link_state report either way
        return self._link_lost or (None if s.link_up else self.telemetry_gap(s) or "link down")

    @property
    def qok(self) -> int:
        return snap.qok if (snap := self._snap()) is not None else 0

    @property
    def jumps(self) -> int:
        """Whole-turn relabels the daemon judged on this machine's reads, any board state (#1507). Read from the latest frame, the one `status()` reads its angles from or a later one; with none, the most read before."""
        if (snap := self._snap()) is None:
            return self._jumps_last
        n = sum(snap.relabels)
        with self._jumps_lock:
            self._jumps_last = max(self._jumps_last, n)
        return n

    @property
    def expect(self) -> int:
        return int(wire.config_crc(self.calib.legmap, self.calib.sign, self.calib.turns, self.calib.current_ma))

    @property
    def msg(self) -> wire.StatusMsg | None:
        """The G474's status as the daemon streams it; `cfg` and `fw` are the config CRC and the firmware id the board reports, never the
        host's `expect` (#1331) or a placeholder (#1860). None while the link is down."""
        s = self._snap()
        return (
            None
            if (s is None or not s.link_up)
            else wire.StatusMsg(s.ticks & 0xFFFF, self.to_status(s), s.fw, s.cfg, s.ticks & 0xFFFF, 0, s.qok)
        )

    @property
    def stats(self) -> dict[str, Any]:
        """The daemon's counters, as the frame's host.link. `link_time_unknown`: the last telemetry carried no link time (the daemon's clock
        file unreadable), so θ holds its last offset (or is NaN before the first one): said while it lasts, cleared when a link time returns.
        `untimed_ticks`: the tape ticks not kept for want of a host time (`timed`). (#1327, rule 13: a held or dropped value is shown, never
        silent.) The link's counters (`sent`, `status`, `missed`, `bad`, `losses`, `reconnects`, `max_gap`, `enables_acked`, `dropped`) are the
        daemon's serial thread's, and the logs' health is this log's, so
        `host.link` reads the same on both runners (#1325); the engine's counts are the daemon's pose filter's crank checks (#1515) and the motions
        its engine abandoned (`abandons`); `gyro_resid_deg` and `gyro_state` are its moving-gyro alarm's (#1617: the residual None while the alarm is not
        watching, and the state says why when it is blind); `aim_age_ms` is the age of the command the plate is following (None: no pose stream is
        followed) and `stream_expired` that no newer one came within its TTL (#1876). `telem_dropped` and `tube_overflow` are sp2-daemon's own drop counts (#1675), as
        its last HEALTH told them (0 until one has: a drop before the first HEALTH is told, and logged, by that frame). The daemon's counts are
        None until its first telemetry, and while none is held: not measured, never 0."""
        unknown = {"link_time_unknown": self._link_unknown, "untimed_ticks": self._untimed, **self.log.health()}
        if (s := self._snap()) is None:
            unmeasured = dict.fromkeys(
                (
                    "ticks",
                    "overruns",
                    "trips",
                    "spacing_violations",
                    "max_gap",
                    *LINK_COUNTS,
                    *ENGINE_COUNTS,
                    "gyro_resid_deg",
                    "gyro_state",
                    "aim_age_ms",
                    "stream_expired",
                )
            )
            return {
                **unmeasured,
                **unknown,
                "telem_dropped": self.daemon_telem_dropped,
                "tube_overflow": self.daemon_tube_overflow,
            }
        # A telemetry without its counter block says None for each count, so the frame shows the gap instead of losing the keys.
        link: dict[str, Any] = s.link if s.link is not None else dict.fromkeys(("max_gap", *LINK_COUNTS))
        engine: dict[str, Any] = s.engine if s.engine is not None else dict.fromkeys(ENGINE_COUNTS)
        return {
            **link,
            **engine,
            **unknown,
            "ticks": s.ticks,
            "overruns": s.overruns,
            "trips": s.trips,
            "spacing_violations": s.spacing_violations,
            "gyro_resid_deg": s.gyro_resid_deg,
            "gyro_state": s.gyro_state,
            "aim_age_ms": s.aim_age_ms,
            "stream_expired": s.stream_expired,
            "jitter_p50_ms": s.jitter_p50_ms,
            "jitter_p99_ms": s.jitter_p99_ms,
            "jitter_max_ms": s.jitter_max_ms,
            "telem_dropped": self.daemon_telem_dropped,
            "tube_overflow": self.daemon_tube_overflow,
        }

    def hear(self, meter: Any) -> None:
        """The ESP's lines into `meter` from here on. The hub asks for the IMU's ranges once itself: the daemon asks as it connects to the board
        and not again while the stream runs, and that answer may have come before this hub listened. The rest window's own ask (imuwindow.py) comes too
        late for a tape begun before the first look: a SIM tape without `imu_cfg` is read at the reset ranges, half the scale (imutape.py `_begin`)."""
        self.link.on_aux = espaux.Heard(meter)
        with contextlib.suppress(ValueError):  # (no ESP behind the G474: no samples to read the ranges of)
            espaux.put(self.link, IM_RANGE.command)

    def status(self) -> Status:
        if (s := self._snap()) is not None:
            return self.to_status(s)
        return Status(
            np.full(6, np.nan),
            np.full(6, np.nan),
            "fault",
            ("off",) * 6,
            self.lost or "no telemetry",
            False,
            float("nan"),
            float("nan"),
        )

    def theta(self, snap: Telemetry) -> float:
        """The G474's clock − the host's link time (host/clock/model.py ClockModel.theta): the daemon's own clock fit (its engine's, sampled on
        the daemon's link time, `link_s`) moved onto the host's clock by the link offset (the least host time − link_s seen). The one θ on
        this runner (#1327): the host fits none of its own. NaN while no telemetry has carried a link time, or while the daemon's fit has
        taken no sample yet (its `theta_s` is NaN then, #1667): unknown, never a guess. The offset only ever falls: a link clock that
        stepped back within one connection would hold it low until the next open()."""
        return math.nan if self._link_off is None else snap.theta_s - self._link_off

    def host_time(self, link_s: float) -> float:
        """A daemon tick's host time: its link time moved by the link offset, the mapping θ takes (a wall-clock offset would drift from the
        host's link clock wherever the two rates differ). NaN while no link time has set the offset, or for a tick that carried none (the
        status's `link_time_unknown` says so)."""
        return math.nan if self._link_off is None else link_s + self._link_off

    def timed(self, samples: list[TapeSample]) -> list[tuple[float, TapeSample]]:
        """The tape's ticks at their host times (host_time); a tick with none (before the first link time, or carrying none) is not kept and
        is counted in the stats' `untimed_ticks`, never dropped unseen (#1327, rule 13)."""
        out = [(t, s) for s in samples if math.isfinite(t := self.host_time(s.link_s))]
        self._untimed += len(samples) - len(out)
        return out

    def to_status(self, snap: Telemetry) -> Status:
        """The Status of host/base/linkvocab.py: each drive's encoder read time and the STATUS's now and off in G474
        s, the legs qok does not set unknown (NaN t and q). #1327: t was this snapshot's time for every valid drive, so a silent drive's
        reads seemed to advance until the G474 gave up on it."""
        valid = np.array([(snap.qok >> i) & 1 for i in range(6)], dtype=bool)
        t_a, q_a = np.where(valid, snap.t_read, np.nan), np.where(valid, snap.q_read, np.nan)
        st = snap.board_state or ("fault" if not snap.link_up else "off")
        fault = self.last_trip if snap.tripped else (self.board_fault if snap.link_up else self._lost_fault(snap))
        return Status(
            t_a,
            q_a,
            st,
            snap.drives,
            fault,
            snap.clearable and snap.link_up,
            snap.board_now_s,
            snap.board_off_s,
            snap.back,
        )

    def _lost_fault(self, snap: Telemetry) -> str:
        """The reason reads are unavailable and the state the board last reported while linked."""
        said = f" (the G474 last said {self._last_said})" if self._last_said is not None else ""
        return f"link lost: {self._link_lost or self.telemetry_gap(snap) or 'link down'}{said}"

    def _call_rpc(self, cmd: str, params: dict[str, Any] | None = None) -> str:
        try:
            return self._require_client().rpc(cmd, params, timeout_s=2.0)
        except RtRpcRefused as e:
            text = str(e)
            # sp2-daemon's own no-answer reports, not the board's refusal: its reply timed out (Unanswered, the board may hold the
            # command), its link to the board was lost, or it answered `refused: <why>` for a command it never sent (the link dropped, a
            # Stop superseded it: serial_io.rs refuse_rpc/drain_offline, whatever the why). No board answer begins `refused:` (its refusals
            # name the action, config, origin or motion), so the form is the daemon's alone. Only the board's own answer is its refusal.
            if text == "reply timeout":
                raise Unanswered(text) from e
            if text.startswith("link lost:") or text.startswith("refused:"):
                raise LinkError(text) from e
            raise board_refusal(text) from e
        except RtError as e:
            raise LinkError(str(e)) from e

    def _begin_confirmed_stop(self) -> None:
        """Send the urgent request now; the public handler awaits its board result after handing over the host Hold."""
        try:
            ticket = self._require_client().begin_rpc("stop_confirm", timeout_s=stopnote.CONFIRM_TIMEOUT_S)
        except RtError as e:
            raise LinkError(str(e)) from e

        def finish() -> None:
            try:
                ticket.wait()
            except RtRpcRefused as e:
                raise ValueError(str(e)) from e
            except RtError as e:
                raise LinkError(str(e)) from e

        try:
            stopnote.defer_confirmation(finish, ticket.cancel, ticket.deadline)
        except BaseException:
            ticket.cancel()
            raise

    def end_turns_proven(self) -> None:
        """Ends the turns-proven state and counts the end: a proof taken across one is void (host/rules/zeros.py). The count is read-modify-write:
        it runs under the lock, so two ends always count twice."""
        with self.turns_lock:
            self.turns_epoch += 1
            self.turns_proven = False

    @contextlib.contextmanager
    def _turns_write(self) -> Iterator[None]:
        """Brackets a command that changes the daemon's turns or the host's calibration (origin, set_calib).
        In flight no proof is set, and one taken across it is void, even if the command fails (host/rules/zeros.py)."""
        with self.turns_lock:
            self.turns_writes += 1
            self.turns_epoch += 1
            self.turns_proven = False
        try:
            yield
        finally:
            with self.turns_lock:
                self.turns_writes -= 1
                self.turns_epoch += 1
                self.turns_proven = False

    def prove_turns(self, proven: bool, epoch: int) -> None:
        """Sets the proof unless an end counted since the check read `epoch`, or a turns write is in flight.
        Under the lock, so an end cannot land between the epoch test and the set (host/rules/zeros.py)."""
        with self.turns_lock:
            if self.turns_epoch == epoch and not self.turns_writes:
                self.turns_proven = proven

    @contextlib.contextmanager
    def proven_send(self, epoch: int) -> Iterator[RtClient]:
        """Yields the daemon client for one recovery lease write (start or renewal) made inside the block. Raises Refused when the
        turns-proven state the move was admitted under (`epoch`) has ended, and RtError when the client is not connected. The write is made
        under turns_lock, so a caller that ends the state waits for the write, which never waits itself (conn.py `_send_raw`). Await the reply
        after the block, not inside it: the reply is read on the rx thread, which may end the state."""
        with self.turns_lock:
            if not (self.turns_proven and self.turns_epoch == epoch):
                raise Refused("the camera's whole-turn proof ended")
            client = self.client
            if client is None or not client.connected:
                raise RtError("sp2-daemon IPC not connected")
            yield client

    def power(self, action: str, leg: int | None = None) -> None:
        if action != "enable":
            self.end_turns_proven()  # any power command but Enable ends the state (host/rules/zeros.py)
        if action == "enable":
            check_enable(self)
            # Enable is not gated by the zeros: an enabled machine holds where its cranks are, read off the encoders (#1559). The zeros gate
            # motion (host/cal/zerogate.py drive_gate). An owed ORIGIN (owed=None here) is sp2-daemon's refusal: it refuses Enable unless the
            # board reports the expected config (serial_handshake.rs enable_refusal, #1348)
            if why := enable_held_refusal(self.qok, None):
                raise ValueError(why)
        if action == "stop" and leg is None:
            if stopnote.confirmation_requested():
                self._begin_confirmed_stop()
            else:
                self._call_rpc("stop")
        else:
            p = {"action": action} if leg is None else {"action": action, "leg": int(leg)}
            up_before = (
                self.lost is None
            )  # (judged before the command: the daemon's loss report may come with its reply timeout)
            try:
                self._call_rpc("power", p)
                if action == "reboot":
                    self.silent_reboots = 0  # (answered: the count is of consecutive silent reboots)
            except Unanswered as e:
                # the daemon's reply timeout (serial_handshake.rs expire_pending) while STATUS flows: the G474 did not hear the command. Unanswered
                # is what the caller branches on (host/served/realreprobe.py _reboot waits on a silent drive). An unanswered Enable ends the link
                # in the daemon (serial_io.rs unanswered_enable), as main's lose(force_stop=enable) does (#1303)
                if not up_before:
                    raise board_refusal(str(e)) from e
                self._unanswered(action)
        self.link.stopped = stopnote.written(self.link.stopped, action, self.clock.now())

    def _unanswered(self, action: str) -> None:
        """A power command with no reply while STATUS flows: a reboot is counted (`silent_reboots`: a drive with no power does not answer it,
        and the host asks again each period); any other command is logged as `no_reply`. Raises Unanswered (a LinkError) in both cases."""
        if action == "reboot":
            self.silent_reboots += 1
            if (
                self.silent_reboots & (self.silent_reboots - 1) == 0
            ):  # (said at the 1st, 2nd, 4th ...: the event ring keeps its history)
                self.log.add("no_reply", action=action, times=self.silent_reboots)
        else:
            self.log.add("no_reply", action=action)
        raise Unanswered(f"power {action}: no reply while the link is up (the G474 did not hear it)")

    @property
    def calib(self) -> Calib:
        """This machine's calibration. A new one moves the CONFIG's reference too (its frame, its home): `refresh_ref`."""
        return self._calib

    @calib.setter
    def calib(self, new: Calib) -> None:
        self._calib = new
        self.refresh_ref()

    def _ref(self, calib: Calib) -> tuple[float | None, ...]:
        """The reference a CONFIG under `calib` carries (#517): the keeper's last pose in its frame, else home."""
        return tuple((self.boot_ref(calib) if self.boot_ref else None) or calib.home_crank())

    def refresh_ref(self) -> None:
        """sp2-daemon writes CONFIG on its own (the handshake, a resend to a board that lost its config: a G474 reboot), so it holds the
        reference those carry, and the host sends it again whenever it moves: a new calibration, and each pose the keeper writes
        (host/safety/lastpose.py `RefHolder`). The daemon derives nothing from the board's reads: after a relabel they are a whole turn off and
        the keeper's reference is not (#1513). Unopened: the spawn config carries it. A refused or lost send is logged (`q_ref_failed`)
        and sent again at the next move; the daemon then keeps the last one it took."""
        if self._client is None:
            return
        with self._ref_lock:
            ref = self._ref(self.calib)
            if ref == self._ref_sent:
                return
            try:
                self._call_rpc("q_ref", {"q_ref": _cfg_patch(self.calib, ref)["q_ref"]})
            except (ValueError, LinkError) as e:
                self._ref_sent = None
                self.log.add("q_ref_failed", why=str(e))
                return
            self._ref_sent = ref

    def origin(self, turns: dict[int, int], origin: dict[str, Any] | None = None) -> None:
        if not turns or any(not 0 <= i < wire.N or type(k) is not int or abs(k) > 500 for i, k in turns.items()):
            raise ValueError(f"origin: invalid turns {turns!r}")
        new = replace(self.calib, turns=tuple(turns.get(i, self.calib.turns[i]) for i in range(wire.N)))
        # a lost reply can follow an applied ORIGIN, and the host's turns are written with it (host/rules/zeros.py)
        with self._turns_write():
            # the row the ORIGIN writes: the turns, the CRC the board is to
            # hold after it, and who asked (`origin`: host/cal/calstore.py origin_of), so the event log says who moved a zero (#1526). No
            # wire seq: the daemon numbers the frame. Only with a client: an ORIGIN that cannot go out has no row (Python's _require_live first).
            self._require_client()
            self.log.add("origin", turns=dict(turns), cfg=new.config().crc, **(origin or {}))
            try:
                text = self._call_rpc("origin", {"turns": [turns.get(i, wire.NO_TURN) for i in range(wire.N)]})
            except ValueError as e:
                # the G474's refusal: the zero did not move, and the log says so after the row above (the reply row)
                self.log.add("reply", action="origin", ok=False, text=str(e))
                raise
            # (a lost reply, LinkError, has no reply row: whether it applied is not known)
            self.log.add("reply", action="origin", ok=True, text=text)
            self.calib = new

    def set_calib(self, new: Calib) -> None:
        """Publish only after the daemon acknowledges the change. A lost reply can follow an applied ORIGIN."""
        # the bracket covers the daemon's turns and zero, and the host's publish (host/rules/zeros.py)
        with self._turns_write():
            try:
                ref = self._ref(new)
                if tuple(new.turns) != tuple(self.calib.turns) and self.qok == 0x3F:
                    self._call_rpc("origin", {"turns": [int(k) for k in new.turns]})
                self._call_rpc("config", {"cfg": _cfg_patch(new, ref)})
            except (ValueError, LinkError) as e:
                # Never assume an RPC failure means nothing changed on the board. Do not retry a partial relabel.
                self._ref_sent = None
                self.hold_enable = f"cal_pending: daemon calibration not confirmed ({e})"
                raise ValueError(self.hold_enable) from e
            # not `ref`: a keeper send computed under the old calibration may land after this CONFIG; the setter's send, behind it on
            # `_ref_lock`, is then the last word (#1513 review)
            self._ref_sent = None
            self.calib = new

    def adopt(self, calib: Calib) -> bool:
        """Take `calib` as this machine's calibration iff the G474 reports its CRC: an ORIGIN it applied before the host could write it down
        (host/calrun/reconcile.py). sp2-daemon checks the board's latest STATUS and, on a match, expects the whole config, its q_ref as
        set_calib gives it, writing no CONFIG (the firmware refuses one unless OFF or BOOTING); if the board later loses it, the daemon's
        CONFIG restores the adopted turns, not the old ones (#1331). False when the board holds another config: the daemon's expected config
        and this machine's calibration stay as they were and the daemon's reason is logged (`adopt_refused`), but the turns proof is void
        even then, as for any turns write (`_turns_write`, set_calib's rule, host/rules/zeros.py). A link failure raises (LinkError): it
        says nothing about the board's config."""
        # the bracket covers the daemon's turns and the host's publish, as set_calib's (host/rules/zeros.py)
        with self._turns_write():
            ref = self._ref(calib)
            try:
                self._call_rpc("adopt", {"cfg": _cfg_patch(calib, ref)})
            except ValueError as e:
                self.log.add("adopt_refused", want=f"{calib.config().crc:#010x}", reason=str(e))
                return False
            # not `ref`: a keeper send computed under the old calibration may land after this CONFIG; the setter's send, behind it on
            # `_ref_lock`, is then the last word (#1513 review)
            self._ref_sent = None
            self.calib = calib
        return True

    def config_ref(self, q_ref: dict[int, float]) -> None:
        if not q_ref or any(not 0 <= i < wire.N for i in q_ref):
            raise ValueError(f"config q_ref: invalid {q_ref!r}")
        try:
            self._call_rpc("config", {"cfg": _cfg_patch(self.calib, tuple(q_ref.get(i) for i in range(wire.N)))})
        finally:
            # that CONFIG names these legs once; the daemon's later ones name the keeper's reference again (`refresh_ref`)
            self._ref_sent = None
            self.refresh_ref()

    def diag(self, wait: float = 1.0) -> dict[str, Any]:
        if not 0 < wait <= 5:
            raise ValueError(f"fw log: wait {wait!r} s: 0 < wait <= 5")
        try:
            text = self._require_client().rpc("diag", {"wait_s": float(wait)}, timeout_s=wait + 2.0)
        except RtRpcRefused as e:
            raise DiagRefused("streaming" if "streaming" in str(e) else "refused", str(e)) from e
        except RtError as e:
            raise DiagRefused("no_link", str(e)) from e
        return {"text": text, "complete": "LOG end\n" in text, "wait": wait}

    def esp(self, text: str, wait: float = 0.5) -> dict[str, Any]:
        return espaux.send(self.link, text, wait)

    def esp_lines(self, n: int = 20) -> list[dict[str, Any]]:
        return espaux.recent(self.link, n)

    def esp_flash(self, image: bytes) -> dict[str, Any]:
        """A firmware image to the ESP32-C3 through the daemon's AUX path, booted and confirmed (espota.flash; the `esp flash` verb)."""
        return espota.flash(self.link, image)

    def _kv(self, cmd: str, params: dict[str, Any]) -> dict[str, str]:
        return dict(tok.split("=", 1) for tok in self._call_rpc(cmd, params).split() if "=" in tok)

    @staticmethod
    def _kv_require(cmd: str, f: dict[str, str], *keys: str) -> None:
        """Every key a kv reply is read for must be in it: a missing key is daemon/hub skew, refused here rather than read as a
        measured default (#1677: level 0, supply 'off')."""
        if missing := [k for k in keys if k not in f]:
            raise ValueError(f"{cmd}: daemon reply {f!r} misses {' '.join(missing)}")

    @staticmethod
    def _kv_bool(cmd: str, f: dict[str, str], key: str) -> bool:
        if f[key] == "true":
            return True
        if f[key] == "false":
            return False
        raise ValueError(f"{cmd}: {key}={f[key]!r} in the daemon reply is not true/false")

    def light(self, level: int) -> wire.LightState:
        f = self._kv("light", {"level": int(level)})
        self._kv_require("light", f, "level")
        return wire.LightState(level=int(f["level"]), seq=0)

    def fan(self, level: int) -> wire.FanState:
        f = self._kv("fan", {"level": int(level)})
        self._kv_require("fan", f, "level", "pm", "duty", "kick")
        return wire.FanState(int(f["level"]), int(f["pm"]), int(f["duty"]), self._kv_bool("fan", f, "kick"), 0)

    def motor_power(self, level: int) -> MpwrState:
        if (
            level != wire.MPWR_QUERY
        ):  # the supply's switch ends the turns-proven state; asking the supply does not (host/rules/zeros.py)
            self.end_turns_proven()
        f = self._kv("mpwr", {"level": int(level)})
        self._kv_require("mpwr", f, "on", "ms", "dwell_ms")
        on, ms, dwell_ms = self._kv_bool("mpwr", f, "on"), int(f["ms"]), int(f["dwell_ms"])
        self._motor_supply = "on" if on else "off"
        return MpwrState(on, ms, dwell_ms, 0)

    def motor_supply(self) -> str | None:
        return self._motor_supply

    def current_health(self) -> tuple[float, Any] | None:
        """The last HEALTH, while it is fresh: it arrived within HEALTH_STALE_S of the host's link time (host/machine/silence.py). None: none has
        come, or the last is stale (the G474 has stopped reporting), so nothing is measured from it."""
        with self._health_lock:
            last = [self._health_rx[-1]] if self._health_rx else []
        return silence_current(last, self.clock.now())

    def host_silence(self) -> HostSilence | None:
        """The host's silence as the last fresh HEALTH says (host/machine/silence.py); None: no fresh HEALTH, so it is not measured."""
        last = self.current_health()
        return silence_of([last] if last is not None else [])

    def health(self) -> list[tuple[float | None, Any]]:
        """The HEALTH frames the daemon forwarded, (host s, HealthMsg), oldest first (the last HEALTH_KEEP); [] until one has come since open.
        A frame that came before any telemetry has a None time (untimed: no age, so no delta and no silence; its ambiguity still holds, #1346)."""
        with self._health_lock:
            return list(self._health_rx)

    def motion_hold(self) -> int | None:
        """The host-silence hold the G474's last fresh HEALTH says is live (its count); None: none, or not measured (SC3, #1199). The daemon
        abandons the motion under way and writes no TARGET while it lasts."""
        hs = self.host_silence()
        return hs.episodes if hs is not None and hs.quiet else None

    def resume_motion(self, cone: TiltCone | None = None) -> None:
        """A new motion's explicit request (SC3, #1199): the daemon writes the MOTION that ends the hold, naming the hold its latest HEALTH says
        (no hold: nothing is written). RtRpcRefused: the G474 refused it, so the hold stands. `cone`: the motion is a stream certified for that whole
        cone, which the daemon follows it in at once instead of along its chords (rtcore engine/region.rs, #1888)."""
        self._require_client().rpc("resume_motion", resume_params(cone), timeout_s=1.0)

    def _require_client(self) -> RtClient:
        client = self.client
        if client is None or not client.connected:
            raise LinkError("sp2-daemon IPC not connected")
        return client

    def handle_telemetry(self, snap: Telemetry) -> None:
        self._heard = now = self.clock.arrival(snap.link_s)
        # A NaN stamp must not latch the offset: min(nan, x) keeps nan. Link-time stamps are NaN
        # while the daemon's clock file is unreadable (#1309).
        if math.isfinite(link := now - snap.link_s):
            self._link_off = link if self._link_off is None else min(self._link_off, link)
            self._link_unknown = False
        elif (
            not self._link_unknown
        ):  # the daemon's clock file is unreadable: θ keeps its last offset, and the gap is said once
            self._link_unknown = True
            self.log.add("rt_link_time_unknown", ticks=snap.ticks, link_off=self._link_off)
        self._rises.watch(self.log, snap, now)
        if snap.link_up:
            # the loss reason belongs to link_state alone: a frame sampled before the loss can land after its report
            self.rx = self.host_time(snap.link_s)
            self._last_said = snap.board_state or self._last_said
        self._log_relabels(snap)
        if self.telemetry_cb is not None:
            self.telemetry_cb(snap)

    def _log_relabels(self, snap: Telemetry) -> None:
        """A leg whose relabel count moved since the last frame is logged `turn_jump`: its read now, and the read the last frame carried (`was`: up to one telemetry period before the relabel, the read the last frame carried)."""
        seen, self._relabels_seen = self._relabels_seen, (tuple(snap.relabels), tuple(snap.q_read))
        if seen is None:
            return
        legs = [i for i, (a, b) in enumerate(zip(seen[0], snap.relabels, strict=True)) if b != a]
        if legs:
            self.log.add(
                "turn_jump",
                legs=legs,
                was=[round(float(seen[1][i]), 4) for i in legs],
                q=[round(float(snap.q_read[i]), 4) for i in legs],
            )

    def _handle_tape(self, samples: list[TapeSample]) -> None:
        if self.on_tape_cb is not None:
            self.on_tape_cb(samples)

    def _daemon_counts(self, ev: dict[str, Any]) -> None:
        """A HEALTH frame's daemon drop counts (#1675): kept on the machine beside the HealthMsg they ride, never inside it, shown in `stats`
        (the frame's host.link), and said in the log once for the frame on which a count rose, with its cause: a drop seen, not only counted."""
        for key, attr, cause in (
            ("telem_dropped", "daemon_telem_dropped", "the daemon's telemetry ring had no room for a snapshot"),
            ("tube_overflow", "daemon_tube_overflow", "the daemon's tube chain had no room for a certified target"),
        ):
            told = ev.get(key)
            if isinstance(told, int) and not isinstance(told, bool):
                was = getattr(self, attr)
                setattr(self, attr, told)
                if told > was:
                    self.log.add(f"rt_{key}", cause=cause, total=told, new=told - was)

    def _on_health(self, ev: dict[str, Any]) -> None:
        """A decoded HEALTH frame from sp2-daemon: its fields are the HealthMsg fields the log keeps (host/link/linkwatch.py `row`); lists come
        as JSON arrays and are read as tuples, the fan and motor tails as their states. A frame the host cannot read is logged, never dropped
        silently. The frame is kept for health(), current_health() and host_silence().

        Its host time is the daemon's receipt on link time (`rx_link_s`: the serial read that carried the frame, on the clock the telemetry's
        `link_s` is stamped with) mapped onto the host clock with the link offset (`_link_off`, the mapping the clock theta takes), so it lands
        on the host clock on SIM as on REAL. A frame the ring or the socket held reads as old as it waited, never as the current state (#1420).
        A frame with no receipt (`rx_s`) is logged and refused; its daemon drop counts are still taken first (`_daemon_counts`), so a refused
        frame does not hide a drop (#1675). A frame whose link receipt is missing or not finite, or that arrives before any
        telemetry has set the offset, is kept untimed (None): its named legs hold at any age, and it measures no silence (#1346)."""
        self._daemon_counts(ev)
        rx = ev.get("rx_s")
        if not isinstance(rx, (int, float)) or isinstance(rx, bool) or not math.isfinite(rx):
            self.log.add("linkwatch_error", where="rt_health", error=f"no usable rx_s in a health frame: {rx!r}")
            return
        rx_link = ev.get("rx_link_s")
        # no telemetry since open: no offset maps this receipt, so its host time is unknown (None). The frame is kept untimed (#1346 Boss ruling):
        # its named legs hold at any age (the ambiguity is latched board state), its delta is None (only a timed, fresh HEALTH gives one), and it
        # measures no silence (silence.current)
        stamp = (
            rx_link + self._link_off
            if self._link_off is not None
            and isinstance(rx_link, (int, float))
            and not isinstance(rx_link, bool)
            and math.isfinite(rx_link)
            else None
        )
        fields: dict[str, Any] = {
            k: tuple(v) if isinstance(v, list) else v
            for k, v in ev.items()
            if k not in ("event", "rx_s", "rx_link_s", "telem_dropped", "tube_overflow")
        }
        try:
            if isinstance(fields.get("fan"), dict):
                fields["fan"] = FanState(**fields["fan"])
            if isinstance(fields.get("mpwr"), dict):
                fields["mpwr"] = MpwrState(**fields["mpwr"])
            msg = wire.HealthMsg(**fields)
        except TypeError as e:
            self.log.add("linkwatch_error", where="rt_health", error=repr(e))
            return
        if stamp is not None:
            self._health.on_health(stamp, msg)
        with self._health_lock:
            self._health_rx.append((stamp, msg))

    def _on_link_state(self, up: bool, reason: str, lost: bool = False) -> None:
        """The daemon's link to the board came up or went down (`link_state`). `lost`: the down report that ends a connection, the loss the
        daemon counts (protocol.rs `LinkState`; a shutdown is none). It is logged as
        `lost` with the daemon's reason and the state the board last said (`was`), before the stop the daemon wrote for it (serial_io.rs
        pushes the report first, #1538). After a loss and until the link is up again, each other down report is a failed attempt of the
        daemon's reconnect (its open or handshake on the retry loop): `reconnect_failed` (#1544). Every other report (up; an open or a handshake that failed before any connection) is `rt_link_state`."""
        self._link_lost, self._motor_supply = (None, self._motor_supply) if up else (reason or "link down", None)
        if not up:
            self.board_fault = None
        else:
            self._health.connected()  # the first HEALTH of a connection is a boot report (linkwatch.LinkWatch.connected)
        if lost:
            self.log.add("lost", why=reason or "link down", was=self._last_said)
        elif not up and self._reconnecting:
            self.log.add("reconnect_failed", why=reason or "link down")
        else:
            self.log.add("rt_link_state", up=up, reason=reason)
        self._reconnecting = (self._reconnecting or lost) and not up

    def handle_event(self, ev: dict[str, Any]) -> None:
        kind, reason = ev.get("event"), str(ev.get("reason", ""))
        # the events whose whole handling is one method of the event (the rest read a field or two here)
        whole = {
            "health": self._on_health,
            "stop_outcome": self._on_stop_outcome,
            "motion_abandoned": self._on_abandoned,
            "tube_exit": self._on_tube_exit,
            "gyro_blind": self._on_gyro_blind,
            "board_state": self._on_board_state,
            "follow_diag": self._health.on_diag,
        }
        if (on := whole.get(str(kind))) is not None:
            on(ev)
        elif kind == "link_state":
            self._on_link_state(bool(ev.get("up", False)), reason, bool(ev.get("lost", False)))
        elif kind in ("thread_stall", "thread_hold", "process_stall"):
            self._on_watch(kind, ev)
        elif kind == "motor_supply":
            on = ev.get("on")
            self._motor_supply = ("on" if on else "off") if isinstance(on, bool) else None
        elif kind == "board_fault":
            self.board_fault = ev.get("fault")
        elif kind == "aux_line":
            self._on_aux_line(ev)
        elif kind in ("trip", "fatal"):
            msg = reason or ("guard trip" if kind == "trip" else "fatal")
            setattr(self, "last_trip" if kind == "trip" else "_link_lost", msg)
            self.log.add(f"rt_{kind}", reason=msg)
        elif isinstance(kind, str) and kind.startswith("raw_"):
            self._on_raw_event(kind, ev)
        else:
            self._on_unlisted_event(kind, ev)

    def _on_aux_line(self, ev: dict[str, Any]) -> None:
        # Sensor observations share the tape clock. Command listeners order replies against the host's send time,
        # using IPC arrival on that same command path, even when the link-offset estimate places the sensor event earlier.
        said = ev.get("rx_link_s")
        link_stamp = float(said) if isinstance(said, (int, float)) and not isinstance(said, bool) else math.nan
        now = self.clock.arrival(link_stamp)
        seq = ev.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool):
            # The daemon always numbers an aux line (AuxLine.seq, a u16). A line without a number is refused here: a raise would close the IPC socket.
            self.log.add("aux_malformed", fields=sorted(ev))
            return
        usable = math.isfinite(stamp := self.host_time(link_stamp)) and stamp <= now and not self._link_unknown
        self.link.feed(now, seq, str(ev.get("text", "")), sensor_receipt=stamp if usable else None)

    def _on_abandoned(self, ev: dict[str, Any]) -> None:
        """The daemon's engine abandoned the motion in hand (sp2-core `invalidate_motion`: a link loss or the G474's hold, a host stall, an
        unreadable link clock, #1525): logged, and kept for the watchdog, which
        ends the move of that trajectory `dropped` with this reason (host/served/realhold.py `daemon_dropped`), not run out and read `short`."""
        traj_id = ev.get("traj_id")
        got = Abandon(
            str(ev.get("reason") or "no reason given"),
            str(ev.get("mode") or "unknown"),
            None if traj_id is None else int(traj_id),
        )
        with self._abandon_lock:
            self._abandoned = got
        self.log.add("motion_abandoned", why=got.why, mode=got.mode, traj_id=got.traj_id)

    def _on_board_state(self, ev: dict[str, Any]) -> None:
        """The daemon's `board_state` (sp2-daemon `BoardState`, #1546): a state change is a `state` row (`state`, `was`, `drives`, `fault`) and
        restarts the count of this state's `fault_text` rows. The same state with a fault text other than the last one told is a `fault_text`
        row (`state`, `fault`), at most FAULT_TEXT_ROWS per state. The daemon reports a state the host last told as the same, so a reconnect
        into the state the board was in writes nothing."""
        state = str(ev["state"])
        fault = None if ev.get("fault") is None else str(ev["fault"])
        if state != self._board_state_seen:
            drives = [str(d) for d in ev.get("drives") or []]
            self.log.add("state", state=state, was=self._board_state_seen, drives=drives, fault=fault)
            self._board_state_seen = state
            self._fault_text_rows = 0
        elif fault and fault != self._fault_text_seen and self._fault_text_rows < FAULT_TEXT_ROWS:
            self._fault_text_rows += 1
            self.log.add("fault_text", state=state, fault=fault)
        self._fault_text_seen = fault

    def _on_tube_exit(self, ev: dict[str, Any]) -> None:
        """The daemon's pose filter left the tube of certified stream targets (sp2-core `Tube::observe`, #1539): the stream the host certified
        was not followed within the certificate's error ball (space/error.py `ERR`). One row per excursion, with the pose it stood at and its
        distance (mm, the ball metric) from the chain; the frame's `tube_exits` counts every tick outside."""
        self.log.add(
            "rt_tube_exit",
            pose=[float(v) for v in ev.get("pose") or []],
            dist_mm=float(ev.get("dist_mm", float("nan"))),
        )

    def _on_gyro_blind(self, ev: dict[str, Any]) -> None:
        """The daemon's moving-gyro alarm, driven, has been blind for longer than a gap and its refill (sp2-core `GyroAlarm::last_blind`, #1617):
        told once per blind, with the cause (`GYRO_STATES`, by the telemetry's code), the daemon's link time it began and how long it had lasted. While
        it lasts the frame's `gyro_state` says the same."""
        state = ev.get("state")
        cause = (
            GYRO_STATES[state]
            if isinstance(state, int) and not isinstance(state, bool) and 0 <= state < len(GYRO_STATES)
            else f"unknown gyro state {state}"
        )
        self.log.add(
            "gyro_blind",
            cause=cause,
            since_link_s=ev.get("since_link_s"),
            blind_s=ev.get("blind_s"),
        )

    def take_abandon(self) -> Abandon | None:
        """The last abandon the daemon reported that has not been taken, once; None: none since the last take."""
        with self._abandon_lock:
            why, self._abandoned = self._abandoned, None
        return why

    def _on_raw_event(self, kind: str, ev: dict[str, Any]) -> None:
        """The daemon's raw link log (rtcore rawlog.rs): a segment's anchor, silence and its end, records dropped, a log that stopped. Every
        `raw_` event is logged; one this host does not know is logged as unlisted, never dropped (rule 13)."""
        if kind == "raw_segment":
            self._on_raw_segment(ev)
        elif kind in ("raw_silent", "raw_resumed"):
            self._on_raw_quiet(kind, ev)
        elif kind == "raw_dropped":
            self.log.add("raw_dropped", dropped=self._measured(ev.get("dropped"), int))
        elif kind == "raw_failed":
            self.log.add(
                "raw_failed",
                errors=self._measured(ev.get("errors"), int),
                dropped=self._measured(ev.get("dropped"), int),
                reason=str(ev.get("reason") or "no reason given"),
            )
        else:
            self._on_unlisted_event(kind, ev)

    def _on_raw_segment(self, ev: dict[str, Any]) -> None:
        """The daemon opened raw segment `segment` (rtcore rawlog.rs). Its anchor is the `clock` line `wall_time` maps by (host/base/eventlog.py,
        #1067): the daemon's link time at that instant (`link_t`, the raw records' clock) and this log's own (`t`, every other row's), read back
        from the monotonic clock the two processes share. On REAL each process starts its own link time, seconds apart (#1892). An anchor with a
        null field (the link clock unreadable) is logged as an error, not guessed: a link time without its wall clock maps to nothing (rule 13)."""
        fields = ("t", "wall", "mono", "scale")
        if any(ev.get(k) is None for k in fields):
            missing = [k for k in fields if ev.get(k) is None]
            self.log.add("raw_segment_untimed", segment=ev.get("segment"), missing=missing)
            return
        self.log.add(
            "clock",
            t=round(self.log.clock.now() - (time.monotonic() - float(ev["mono"])) * float(ev["scale"]), 6),
            link_t=float(ev["t"]),
            wall=float(ev["wall"]),
            mono=float(ev["mono"]),
            scale=float(ev["scale"]),
            segment=int(ev["segment"]),
        )

    def _on_raw_quiet(self, kind: str, ev: dict[str, Any]) -> None:
        """The daemon's raw log went silent with the link up (`raw_silent`: no bytes for a minute, rtcore rawlog.rs QuietWatch) or took
        bytes again (`raw_resumed`). Logged: a raw log that stops growing is a recording that is not being kept (#1319)."""
        if kind == "raw_silent":
            self.log.add("raw_silent", for_s=self._measured(ev.get("for_s"), float))
        else:
            self.log.add("raw_resumed")

    @staticmethod
    def _measured[T](value: object, kind: Callable[[Any], T]) -> T | None:
        """The daemon's field converted, or None where it sent none: a value the daemon did not measure is never 0 (rule 13)."""
        return None if value is None else kind(value)

    def _on_watch(self, kind: str, ev: dict[str, Any]) -> None:
        """The events of the daemon's watch thread (link_watch.rs): a silence of its link reader, or a run gap of the whole daemon."""
        if kind == "process_stall":
            self._on_run_gap(ev)
        else:
            self._on_link_silence(kind, ev)

    def _on_link_silence(self, kind: Any, ev: dict[str, Any]) -> None:
        """A silence of the daemon's link reader (link_watch.rs, #1272). `thread_hold` is its hold cut: the picture of the machine is asked
        for, as StallWatch asks its snapshot, and the hold is logged with the phase the reader was in. `thread_stall` is logged: `ms` is
        exact; `open` marks the report at 1 s of a silence still going, its closing report follows at its end. A field the daemon did
        not send is None: `core_wait_ms` where the kernel does not give it, and `phase` where the watch never held the silence."""
        thread = str(ev.get("thread", ""))
        if kind == "thread_hold":
            # False where a picture was taken less than EVERY_S ago: logged, so the skip is not silent (rule 13)
            picture = self._snapshot.take(thread)
            self.log.add("thread_hold", thread=thread, phase=ev.get("phase"), picture=picture)
            return
        phase = ev.get("phase")
        self.log.add(
            "thread_stall",
            thread=thread,
            ms=self._measured(ev.get("ms"), float),
            open=self._measured(ev.get("open"), bool),
            blind_ms=self._measured(ev.get("blind_ms"), float),
            majflt=self._measured(ev.get("majflt"), int),
            csw=self._measured(ev.get("csw"), int),
            core_wait_ms=self._measured(ev.get("core_wait_ms"), float),
            stacks={thread: [] if phase is None else [str(phase)]},
            thermal=self._thermal(),
        )

    def _on_run_gap(self, ev: dict[str, Any]) -> None:
        """A run gap of the daemon (link_watch.rs RunGap, #1303): its watch thread woke `ms` late. That thread is not the RT tick (which runs
        the Mach time-constraint class on macOS, SCHED_FIFO on Linux, and may have run), so this is no "whole process not run": it is logged as
        `process_stall` with `who="rust"`, and the
        link-stall metric counts it apart from the hub's own run gaps (host/analysis/linkstall.py DAEMON). `core_wait_ms` near `ms`:
        the machine's other load held it off. A field the daemon did not send is None, never 0.
        Not observed on the RT path: the hub process's own run gaps (host/base/stallwatch.py). The hub
        still carries Stop, the pose stream, power and the lease there, but RtRunner starts no StallWatch."""
        self.log.add(
            "process_stall",
            who="rust",
            ms=self._measured(ev.get("ms"), float),
            majflt=self._measured(ev.get("majflt"), int),
            csw=self._measured(ev.get("csw"), int),
            core_wait_ms=self._measured(ev.get("core_wait_ms"), float),
            thermal=self._thermal(),
        )

    def _on_unlisted_event(self, kind: Any, ev: dict[str, Any]) -> None:
        """Events `handle_event` does not route. `config_reply` is the daemon's steady CONFIG outcome (no client waits on it);
        `telemetry_dropped` is the running total of telemetry frames this client missed because its socket or the daemon's IPC
        thread was behind (rtcore client_out.rs, #1328), and `tape_dropped` the running total of tape samples the daemon dropped since this client connected
        because its ring was full (ipc.rs `DropReport`, #1328), and `events_dropped` the running total of ring losses and periodic
        events omitted for a slow reader: each is a gap in what the client got. Any other event is logged,
        never dropped (rule 13)."""
        if kind == "config_reply":
            self.log.add(
                "rt_config_reply", seq=int(ev.get("seq", 0)), ok=bool(ev.get("ok", False)), text=str(ev.get("text", ""))
            )
        elif kind == "reply_unmatched":
            self.log.add("rt_reply_unmatched", id=ev.get("id"), ok=ev.get("ok"), text=str(ev.get("text", "")))
        elif kind in ("telemetry_dropped", "tape_dropped", "events_dropped"):
            dropped = self._measured(ev.get("dropped"), int)
            self.log.add(f"rt_{kind}", dropped=dropped)
            if kind == "tape_dropped" and isinstance(dropped, int):
                self.tape_dropped = dropped  # (RtRunner counts these as ticks a recording lacks, #1528)
            if kind == "events_dropped" and self._snap() is not None:
                # the lost event may be the link_state that cleared the loss: the snapshot judges the link again
                self._link_lost = None
        else:
            self.log.add("rt_event_unknown", event=str(kind))

    def _stall_context(self, **fields: Any) -> None:
        """The picture a held silence asked for (host/base/stallctx.py Snapshot): logged as `stall_context`, from the snapshot's thread."""
        self.log.add("stall_context", **fields)
