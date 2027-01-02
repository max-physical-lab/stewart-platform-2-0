"""A machine a hub serves (the G474, or the emulator behind its pipe), through `sp2-daemon` over Unix domain socket IPC: what every machine's
link does (spawn and open, close, the telemetry's reading, the events, the commands and their refusals). A machine's own class says what its
CONFIG is and adds its calibration and its devices (machine.py)."""

from __future__ import annotations

import contextlib
import logging
import math
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple, Self

import numpy as np

from hwc.ops import jsonlog
from host.link import stopnote
from host.base.clock import HOLD_MAX, Clock
from host.base.fwcfg import const
from host.base.eventlog import EventLog
from host.base.linkvocab import LinkError, MpwrState, Status, Unanswered, board_refusal
from host.machine.machine import DiagRefused
from host.machine.silence import HostSilence

from .auxlink import DaemonAuxLink
from .conn import RtClient, RtDaemonProcess, RtError, RtRpcRefused
from .env import Binary
from .eventrows import EventRows, measured
from .health import HealthFeed
from .protocol import ENGINE_COUNTS, LINK_COUNTS, PROTOCOL, TapeSample, Telemetry
from .rises import Rises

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


class Abandon(NamedTuple):
    """A motion the daemon abandoned (the `motion_abandoned` event, #1525)."""

    why: str  # the daemon's reason
    mode: str  # the mode it ended: Trajectory or PoseStream
    traj_id: int | None  # a trajectory's: the id it was loaded under (host/served/orders.py path_of); None for a stream


class DaemonMachine:
    has_firmware = True
    enable_check: Callable[[], None] | None = None
    hold_enable: str | None = None
    zeros_unverified: str | None = None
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
        binary: Binary,  # the daemon to launch, resolved once by the hub; status reports this record (#1383)
        n: int,  # the drives of the machine
        clock: Clock,
        log: EventLog,
        health: HealthFeed,  # the G474's HEALTH frames, decoded by sp2-daemon ("health" events)
        rows: EventRows,  # the rows of the events that change nothing here
        rate_hz: float,
        link_timeout: float | None,
        rig_path: Path,
        raised: Callable[[], bool],  # whether the daemon is to run at the raised scheduling class, asked at open
    ) -> None:
        self._device, self.binary, self.n = device, binary, n
        self.clock, self.log, self._health, self._rows = clock, log, health, rows
        self._rate_hz, self._link_timeout = float(rate_hz), link_timeout
        self._rig_path, self._raised = rig_path, raised
        self._link_lost: str | None = "not opened"
        self.lock_wait = 0.0
        self.silent_reboots = 0
        self._rises = Rises()
        self.rx = 0.0
        self._heard: float | None = None  # when the daemon's last telemetry came (host s); None: none yet
        # `jumps` (#1507): the daemon's count of whole-turn relabels, in every board state, read from the same telemetry frame as the reads
        # (Telemetry.relabels), so the keeper (host/safety/lastpose.py), which samples the reads and then the count, never follows a
        # relabelled read its count has not reached. `_jumps_last`: the most it has read (under `_jumps_lock`: never back), for a call with no
        # frame. A daemon counts from 0, so this machine opens one daemon only (`_opened`): a relink builds a new machine and a new keeper, which
        # judges the reference file (host/served/relink.py -> opened_session)
        self._jumps_last, self._jumps_lock, self._opened = 0, threading.Lock(), False
        # the last motion in hand the daemon abandoned and the watchdog has not taken yet (`motion_abandoned` events, #1525: take_abandon)
        self._abandoned: Abandon | None = None
        self._abandon_lock = threading.Lock()
        # the board state the G474's last STATUS said while the link was up (telemetry `board_state`): a lost link's fault names it (`to_status`)
        self._last_said: str | None = None
        # a loss was logged and no connection has come up since: the daemon's failed attempts are the reconnect's (`reconnect_failed`, #1544)
        self._reconnecting = False
        self.link: Any = DaemonAuxLink(
            self.clock,
            self.log,
            lambda cmd, params: self._call_rpc(cmd, params),
            lambda: self.lost,
            lambda: self.stats.get("jitter_max_ms"),
        )
        # the stop outcomes heard (`stop_outcome`, #1303): close() waits for the one of its own stop before the daemon ends
        self._stops = threading.Condition()
        self._stops_heard = 0

    def _spawn_config(self) -> dict[str, Any]:
        """The CONFIG sp2-daemon is spawned with, the machine's own."""
        raise NotImplementedError

    def _handlers(self) -> dict[str, Callable[[dict[str, Any]], None]]:
        """The daemon's events whose whole handling is one method of the event (`handle_event` reads a field or two of the rest)."""
        return {
            "health": lambda e: self._health.take(e, self._link_off),
            "stop_outcome": self._on_stop_outcome,
            "motion_abandoned": self._on_abandoned,
            "board_state": self._rows.board_state,
            "follow_diag": self._health.on_diag,
        }

    def open(self) -> Self:
        if self._client is not None:
            raise LinkError(f"{type(self).__name__} already open")
        # a second daemon would count relabels from 0: a count the keeper holds could come back (#1507)
        if self._opened:
            raise LinkError(f"{type(self).__name__} opens once: a relink builds a new machine and a new keeper")
        self._opened = True
        cfg = self._spawn_config()
        # a connection's HEALTH is its own: the last connection's is not this machine's state (host_silence)
        self._health.clear()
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
                raised=self._raised(),
            )
            self._client = RtClient(
                self._proc.sock_path, self.n, self.handle_telemetry, self._handle_tape, self.handle_event
            )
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

    def _snap(self) -> Telemetry | None:
        """The daemon's last frame; None: no daemon. While it is silent the frame says of the board what one with the link down does: nothing."""
        if (
            (c := self._client) is None
            or not c.connected
            or (self._proc is not None and self._proc.poll() is not None)
            or (s := c.latest_telemetry()) is None
        ):
            return None
        return s if self.silent is None else s.unlinked()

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
        return self._link_lost or (None if s.link_up else self.silent or "link down")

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
            return {**unmeasured, **unknown, **self._health.drops}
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
            **self._health.drops,
        }

    def status(self) -> Status:
        if (s := self._snap()) is not None:
            return self.to_status(s)
        return Status(
            np.full(self.n, np.nan),
            np.full(self.n, np.nan),
            "fault",
            ("off",) * self.n,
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
        valid = np.array([(snap.qok >> i) & 1 for i in range(len(snap.q_read))], dtype=bool)
        t_a, q_a = np.where(valid, snap.t_read, np.nan), np.where(valid, snap.q_read, np.nan)
        st = snap.board_state or ("fault" if not snap.link_up else "off")
        fault = self.last_trip if snap.tripped else (self.board_fault if snap.link_up else self._lost_fault())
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

    def _lost_fault(self) -> str:
        """A lost link's fault (#1532): the daemon's reason, or that it is silent, and the state the board last said while the link was up, when it said one."""
        said = f" (the G474 last said {self._last_said})" if self._last_said is not None else ""
        return f"link lost: {self._link_lost or self.silent or 'link down'}{said}"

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

    def power(self, action: str, leg: int | None = None) -> None:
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

    def motor_power(self, level: int) -> MpwrState:
        f = self._kv("mpwr", {"level": int(level)})
        self._kv_require("mpwr", f, "on", "ms", "dwell_ms")
        on, ms, dwell_ms = self._kv_bool("mpwr", f, "on"), int(f["ms"]), int(f["dwell_ms"])
        self._motor_supply = "on" if on else "off"
        return MpwrState(on, ms, dwell_ms, 0)

    def motor_supply(self) -> str | None:
        return self._motor_supply

    def current_health(self) -> tuple[float, Any] | None:
        """The last HEALTH while it is fresh (HealthFeed.current)."""
        return self._health.current()

    def host_silence(self) -> HostSilence | None:
        """The host's silence as the last fresh HEALTH says; None: not measured (HealthFeed.silence)."""
        return self._health.silence()

    def health(self) -> list[tuple[float | None, Any]]:
        """The HEALTH frames the daemon forwarded since open, (host s, HealthMsg), oldest first (HealthFeed.all)."""
        return self._health.all()

    def motion_hold(self) -> int | None:
        """The host-silence hold the G474's last fresh HEALTH says is live (its count); None: none, or not measured (SC3, #1199). The daemon
        abandons the motion under way and writes no TARGET while it lasts."""
        hs = self.host_silence()
        return hs.episodes if hs is not None and hs.quiet else None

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
        self._rows.relabels(snap)
        if self.telemetry_cb is not None:
            self.telemetry_cb(snap)

    def _handle_tape(self, samples: list[TapeSample]) -> None:
        if self.on_tape_cb is not None:
            self.on_tape_cb(samples)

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
            self._health.connected()
        if lost:
            self.log.add("lost", why=reason or "link down", was=self._last_said)
        elif not up and self._reconnecting:
            self.log.add("reconnect_failed", why=reason or "link down")
        else:
            self.log.add("rt_link_state", up=up, reason=reason)
        self._reconnecting = (self._reconnecting or lost) and not up

    def handle_event(self, ev: dict[str, Any]) -> None:
        kind, reason = ev.get("event"), str(ev.get("reason", ""))
        if (on := self._handlers().get(str(kind))) is not None:
            on(ev)
        elif kind == "link_state":
            self._on_link_state(bool(ev.get("up", False)), reason, bool(ev.get("lost", False)))
        elif kind in ("thread_stall", "thread_hold", "process_stall"):
            self._rows.watch(kind, ev)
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
            self._rows.raw(kind, ev)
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
        ends the move of that trajectory `dropped` with this reason (host/served/realwatch.py `daemon_dropped`), not run out and read `short`."""
        traj_id = ev.get("traj_id")
        got = Abandon(
            str(ev.get("reason") or "no reason given"),
            str(ev.get("mode") or "unknown"),
            None if traj_id is None else int(traj_id),
        )
        with self._abandon_lock:
            self._abandoned = got
        self.log.add("motion_abandoned", why=got.why, mode=got.mode, traj_id=got.traj_id)

    def take_abandon(self) -> Abandon | None:
        """The last abandon the daemon reported that has not been taken, once; None: none since the last take."""
        with self._abandon_lock:
            why, self._abandoned = self._abandoned, None
        return why

    def _on_unlisted_event(self, kind: Any, ev: dict[str, Any]) -> None:
        """Events `handle_event` does not route. `config_reply` is the daemon's steady CONFIG outcome (no client waits on it);
        `telemetry_dropped` is the running total of telemetry frames this client missed because its socket or the daemon's IPC
        thread was behind (rtcore client_out.rs, #1328), and `tape_dropped` the running total of tape samples the daemon dropped since this client connected
        because its ring was full (ipc.rs `DropReport`, #1328), and `events_dropped` the running total of one-shot events the daemon's
        threads could not queue to the IPC thread (event_tx.rs, #1458): each is a gap in what the client got. Any other event is logged,
        never dropped (rule 13)."""
        if kind == "config_reply":
            self.log.add(
                "rt_config_reply", seq=int(ev.get("seq", 0)), ok=bool(ev.get("ok", False)), text=str(ev.get("text", ""))
            )
        elif kind == "reply_unmatched":
            self.log.add("rt_reply_unmatched", id=ev.get("id"), ok=ev.get("ok"), text=str(ev.get("text", "")))
        elif kind in ("telemetry_dropped", "tape_dropped", "events_dropped"):
            dropped = measured(ev.get("dropped"), int)
            self.log.add(f"rt_{kind}", dropped=dropped)
            if kind == "tape_dropped" and isinstance(dropped, int):
                self.tape_dropped = dropped  # (RtRunner counts these as ticks a recording lacks, #1528)
            if kind == "events_dropped" and self._snap() is not None:
                # the lost event may be the link_state that cleared the loss: the snapshot judges the link again
                self._link_lost = None
        else:
            self._rows.unknown(kind)
