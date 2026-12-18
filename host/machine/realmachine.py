"""The real G474 behind host/machine/machine.py's `MachineView`: the same three calls the simulator answers, over a byte pipe.

    send(q, t)     one TARGET frame (host/link/wire.py): six crank angles and the host's tick time t, written at once (not while the link is down or its status
                   stale: the host then extrapolates the last reads, which is not a pose to hold; never a crank angle that is not a pose: non-finite or beyond
                   Q_MAX; none at all while a leg's position is unknown)
    status()       the newest STATUS the G474 sent, as the same `Status` the simulated machine returns (its own clock's stamps; host/clock/model.py maps them; a
                   leg the G474 reports as not valid, STATUS.qok, has NaN for q and t: unknown, not a pose), or a fault one while the link is down
    power(action)  a POWER frame, answered by the G474's REPLY: a refusal is the ValueError the simulator raises. Everything but
                   `stop` needs a live link (no loss, a fresh STATUS holding our config); `stop` goes out whenever a pipe is open

The machine composes two objects: `link` (host/link/linkcore.py LinkCore: the pipe, the frames, the state the reader and the host share) and `supervisor`
(host/link/linksup.py Supervisor: the handshake, the watchdog, the loss, the reconnect, run on the reader thread `thread`). `open()` connects and starts the
reader; `close()` stops the drives (braked and holding, never released) and lets go. The tick is the host's (host/served/realrun.py): nothing here sleeps on the
host's behalf. The G474 is the C firmware (`firmware/g474`, branch claude/fw-g474) or, without hardware, the same C firmware inside host/emu/emulator.py.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import replace
from typing import Callable

import numpy as np

from host.base.threadguard import guarded
from host.link import wire
from host.machine import espota, fan, light, motorsupply, mpwr, realdiag, espaux, silence
from host.machine.machine import DiagRefused, check_enable, enable_refusal, zeros_refusal
from host.link.calmodel import Calib
from host.base.linkvocab import MAX_TURNS, Status
from host.link.linkcore import LINK_TIMEOUT, Q_MAX, LinkCore
from host.link.linkio import Transport
from host.base.clock import Clock
from host.base.linkvocab import REPLY_TIMEOUT, LinkBusy, LinkClosed, LinkError, Unanswered
from host.base.eventlog import EventLog
from host.link.linksup import Supervisor, running


class RealMachine:
    def __init__(
        self,
        connect: Callable[[], Transport],
        calib: Calib,
        clock: Clock | None = None,
        log: EventLog | None = None,
        link_timeout: float = LINK_TIMEOUT,
    ):
        self.link = LinkCore(connect, calib, clock, log, link_timeout)
        self.supervisor = Supervisor(self.link)
        self.boot_ref: Callable[[Calib], tuple[float, ...] | None] | None = (
            None  # the CONFIG's reference (#517): the keeper's (lastpose.py); None: home
        )
        self.link.boot_ref = lambda calib: self.boot_ref(calib) if self.boot_ref is not None else None
        self.thread: threading.Thread | None = None  # the reader: the supervisor's loop, started by open()
        self.silent_reboots = 0  # consecutive reboots the G474 did not answer (a leg whose drive has no power): the log says the 1st, 2nd, 4th ...
        self.reader_failed: str | None = (
            None  # the reader thread's death (host/base/threadguard.py): the host's tick ends the session on it
        )
        self.hold_enable: str | None = (
            None  # set when the calibration journal holds an operation whose outcome is unknown (host/calrun/rezero.py)
        )
        self.zeros_unverified: str | None = (
            None  # set after a re-zero until a still checks it (host/calrun/zerocheck.py): Enable and driving are refused
        )
        self.zeros_injected: str | None = (
            None  # a live test's doubt (calrun.zeros.inject, host/calrun/zerostate.py): refused as a real one, never in the store
        )
        self.enable_check: Callable[[], None] | None = (
            None  # called at each Enable, before the hold (host/safety/lastpose.py: the whole-turn check)
        )

    def adopt(self, calib: Calib) -> bool:
        """Take `calib` as this machine's calibration, if and only if the G474 reports its CRC (ORIGIN applied, the host died before the file
        was written). False: the G474 holds another config, and nothing changed."""
        return self.link._adopt_reported(calib)

    def _reader_died(self, e: BaseException) -> None:
        """The reader thread's death, whatever raised it: the loss is declared and the drives stopped, as for a reader error (host/link/linksup.py
        run), and `reader_failed` says why, which the host's tick reads (host/served/realrun.py RealRunner.loop) and ends the session on."""
        self.reader_failed = f"the link reader thread died: {type(e).__name__}: {e}"
        try:
            self.supervisor.lose(self.reader_failed)
        except Exception:  # (the loss itself failed: the log says so; the tick ends the session all the same)
            logging.getLogger("host.link").exception("link loss after the reader died")

    # ---- lifecycle ----
    def open(self) -> RealMachine:
        """Connect and configure; LinkError (the reason) if the G474 cannot be reached or driven. The log is closed then."""
        if self.thread is not None:
            raise LinkError("already open")
        link = self.link
        try:
            self.supervisor._connect()
        except BaseException as e:
            self.supervisor.closing = True
            link.drop_pipe()
            link.slow.flush()  # (#495: the window still open is written before the log closes)
            link.log.add("open_failed", why=str(e))
            link.log.close()
            raise
        self.thread = threading.Thread(
            target=guarded(self.supervisor.run, self._reader_died), name="real-link", daemon=True
        )
        self.thread.start()
        return self

    def close(self, stop: bool = True) -> None:
        """Stop the drives that are running (braked and holding: never released) and let the link go."""
        link = self.link
        msg = link.msg
        if (
            stop and link.tp is not None and (running(msg) or link.enable_seq is not None)
        ):  # (before `closing`: a loss that
            try:  # the reader declares meanwhile skips its own stop once `closing` is set, and the pipe would be dropped unstopped)
                link.write(wire.PowerCmd(link._next(), "stop"), resync=True)
                link.clock.sleep(0.01)  # (the write is on the bus before the port closes)
                link.log.add("stop", why="close")
            except (LinkClosed, LinkBusy) as e:
                link.log.add("stop_failed", why=str(e))
        self.supervisor.closing = True
        if self.thread is not None:
            self.thread.join(2.0)
        link.drop_pipe()
        link.slow.flush()  # (#495: the window still open is written before the log closes)
        link.log.add("closed", **{**link.stats_snapshot(), **link.log.health()})
        link.log.close()

    # ---- the link's facts, forwarded: the session, the frames and the safety read them on a machine (host/machine/absent.py has the same names) ----
    @property
    def msg(self) -> wire.StatusMsg | None:
        return self.link.msg

    @property
    def lost(self) -> str | None:
        return self.link.lost

    @property
    def stats(self) -> dict:
        return self.link.stats_snapshot()

    @property
    def expect(self) -> int:
        return self.link.expect

    @property
    def clock(self) -> Clock:
        return self.link.clock

    @property
    def log(self) -> EventLog:
        return self.link.log

    @property
    def jumps(self) -> int:
        return self.link.jumps

    @property
    def driven_jumps(self) -> tuple[int, ...]:
        return self.link.driven_jumps

    @property
    def rx(self) -> float:
        return self.link.rx

    @property
    def has_firmware(self) -> bool:
        return self.link.has_firmware

    def health(self) -> list:
        return self.link.health()

    def current_health(self) -> tuple | None:
        """The G474's last HEALTH while it is fresh (host/machine/silence.py current); None: none, or a stale one."""
        return silence.current(self.link.health(), self.clock.now())

    def holds(self, cfg: int) -> bool:
        return self.link.holds(cfg)

    @property
    def calib(self) -> Calib:
        return self.link.calib

    @calib.setter
    def calib(self, calib: Calib) -> None:
        self.link.calib = calib

    @property
    def adoptable(self) -> frozenset[int]:
        return self.link.adoptable

    @adoptable.setter
    def adoptable(self, crcs: frozenset[int]) -> None:
        self.link.adoptable = crcs

    @property
    def lock_wait(self) -> float:
        return self.link.lock_wait

    @lock_wait.setter
    def lock_wait(self, s: float) -> None:
        self.link.lock_wait = s

    # ---- the Machine ----
    @property
    def qok(self) -> int:
        """STATUS.qok of the newest STATUS: bit i set = leg i's angle is valid (0 before any)."""
        msg = self.link.msg
        return 0 if msg is None else msg.qok

    def send(self, q, t: float | None = None) -> None:
        """Crank angles `q` (rad) for host time `t` (default: now). ValueError if the machine is on and `q` is not a pose; dropped
        (counted) while the link is down, unconfigured or stale, or if `q` is not a pose and the machine is not on."""
        link = self.link
        q = np.asarray(q, float)
        msg, now, ready = self._target_status()
        if (
            msg is not None and msg.qok != wire.QOK_ALL
        ):  # a leg's position is unknown: nothing derived from the reads is a target
            link._count("dropped_qok")
            return
        if q.shape != (wire.N,) or not np.isfinite(q).all() or np.abs(q).max() > Q_MAX:
            link._count(
                "bad_q"
            )  # (the host follows the encoders while it is not driving, and a booting machine has none)
            if msg is not None and msg.status.state == "on":
                raise ValueError(
                    f"crank angles {np.round(q, 3).tolist()} are not a pose (|q| > {Q_MAX} rad or not finite)"
                )
            return
        if msg is None or not ready:
            link._count(
                "dropped"
            )  # (a stale status: the host's follow-the-encoders angles are extrapolated from reads that stopped)
            return
        if link.held is not None:  # a host-silence hold: the G474 refuses TARGETs until a MOTION ends it (SC3, #1199)
            link._count("dropped_held")
            return
        try:
            link.inject.write(
                wire.Target(now if t is None else t, q), now, msg.status.state == "on", link.write, link.target_sent
            )
        except (
            LinkBusy
        ):  # not sent: the next tick sends the next target; a holder that overran its budget declares its own loss
            link._count("dropped")
        except LinkClosed as e:
            self.supervisor.lose(f"write: {e}")

    def _target_status(self) -> tuple[wire.StatusMsg | None, float, bool]:
        link = self.link
        with link.lock:
            msg, now = link.msg, link.clock.now()
            ready = (
                link.lost is None
                and msg is not None
                and link.holds(msg.cfg)
                and now - link.rx <= link.link_timeout
                and not link.motion_read_stale(now)
            )
        return msg, now, ready

    def motion_read_refusal(self) -> str | None:
        link = self.link
        with link.lock:
            if link.motion_read_stale(link.clock.now()):
                return "G474 position reads are too old to drive; wait for fresh reads and issue a new motion"
        return None

    def status(self) -> Status:
        link = self.link
        with link.lock:
            msg, lost = link.msg, link.lost
        if msg is None:  # (only before open() returned)
            raise LinkError(f"no status from the G474 ({lost})")
        st = self._known(msg)
        # A STATUS older than link_timeout is not a fault here: the reader decides whether it is a loss once it has drained the pipe (host/link/linksup.py
        # watch); a host stalled by its own work finds a backlog, not silence (#417: a 49 ms stall cut a motion). Nothing is sent meanwhile (`send`): a hold.
        if lost is not None:
            return replace(
                st, state="fault", clearable=False, fault=f"link lost: {lost} (the G474 last said {st.state})"
            )
        if not link.holds(msg.cfg) and not link.dark(msg):  # (a dark start says its own fault: motor power off)
            return replace(
                st,
                state="fault",
                clearable=False,
                fault=link.cfg_note
                or f"the G474 holds config {msg.cfg:#010x}, ours is {link.expect:#010x}: sending it again",
            )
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
        """enable, release, stop, clear, or reboot (`leg` 0-5: that drive; off or fault only). ValueError: refused (the G474's reason, or here: enable while a
        leg's position is unknown); LinkError: no link, or no answer (the link is then declared lost: the supervisor reconnects and stops a machine it finds on;
        except a reboot's: it is Unanswered and the link stays up); Unanswered (a LinkError): no answer while STATUS flowed, with the G474's own ack note
        (processed, or never heard)."""
        if action not in wire.ACTIONS:
            raise ValueError(f"power {action!r}: one of {', '.join(wire.ACTIONS)}")
        if (leg is not None) != (action in wire.LEG_ACTIONS) or (leg is not None and not 0 <= leg < wire.N):
            raise ValueError(
                f"power {action}: " + ("needs a leg 0-5" if action in wire.LEG_ACTIONS else "takes no leg")
            )
        if action == "stop":
            return self._stop()
        if action == "enable":
            check_enable(
                self
            )  # the Enable gate (host/machine/machine.py): the whole-turn check, then the hold; CMachine.power runs the same
        if action == "enable" and (why := zeros_refusal(self.zeros_unverified, self.zeros_injected)):
            raise ValueError(
                f"enable: {why}"
            )  # (a real doubt: the hub's own check clears it; an injected one: calrun.zeros.clear)
        self._require_live(f"power {action}")
        msg = self.link.msg
        assert msg is not None
        if action == "enable" and (why := enable_refusal(msg.qok, self.link.relabel)):
            raise ValueError(why)
        if action == "reboot" and msg.status.state not in ("off", "fault"):
            raise ValueError(f"reboot: not while {msg.status.state} (off or fault only)")
        self.write_power(action, leg)

    def set_calib(self, new) -> None:
        """The calibration the host holds from now (a `calrun.current`: the file's new keys). Its CONFIG is expected from now on, and an off
        G474 holding another is sent ours at once (the supervision: cfg_sent in the past)."""
        if tuple(new.turns) != tuple(
            self.link.calib.turns
        ):  # a whole-turn change is a relabel: its ORIGIN is owed (linksup._relabel), a CONFIG
            self.link.relabel = tuple(new.turns)  # keeps the angles of the legs that have them (fw_config.c, #524)
        self.link._expect_calib(new, cfg_sent=-1e9)

    def origin(self, turns: dict[int, int], origin: dict | None = None) -> None:
        """ORIGIN (host/link/wire.py): set each leg's whole crank turn (`turns`: leg -> k) in the G474's frame, live: nothing moves. Only while off
        or stopped. The calibration this machine holds takes the same turns, so the CRC the G474 reports stays ours; the caller saves it.
        ValueError: refused (the G474's reason); LinkError: no link or no answer (declared lost: the G474 may or may not have applied it)."""
        if not turns or any(not 0 <= i < wire.N or type(k) is not int or abs(k) > MAX_TURNS for i, k in turns.items()):
            raise ValueError(f"origin: want leg (0-{wire.N - 1}) -> whole turn (within ±{MAX_TURNS}), got {turns!r}")
        link = self.link
        self._require_live("origin")
        state = self.status().state
        if state not in ("off", "stopped"):
            raise ValueError(f"origin: not while {state} (off or stopped only: Stop first)")
        old = link.calib
        new = replace(old, turns=tuple(turns.get(i, old.turns[i]) for i in range(wire.N)))
        seq = link._next()
        link._begin_origin(seq, new, old)
        ok = False
        try:
            link.write(wire.OriginCmd(seq, tuple(turns.get(i, wire.NO_TURN) for i in range(wire.N))))
            link.log.add(
                "origin", seq=seq, turns=dict(turns), cfg=link.expect, **(origin or {})
            )  # (origin: who asked, host/cal/calstore.py origin_of)
            rep = link._await_reply(seq)
            link.log.add("reply", action="origin", seq=seq, ok=rep.ok, text=rep.text)
            ok = rep.ok
            if not rep.ok:
                raise ValueError(rep.text or "origin refused")
        except LinkClosed as e:
            link._unmark_waiting(seq)
            self.supervisor.lose(f"write: {e}")
            raise LinkError(f"link lost: {e}") from e
        except LinkBusy as e:  # not sent (the calibration is restored below): refused, the link stays up
            link._unmark_waiting(seq)
            raise LinkError(f"origin not sent: {e}") from e
        except LinkError as e:
            if link.lost is None:
                note = link.ack_note(seq)
                self.supervisor.lose(f"no reply to origin: {note}")
                raise Unanswered(f"origin: {e}: {note}") from e
            raise LinkError(f"origin: {e}") from e
        finally:
            link.end_origin(old, applied=ok)

    def config_ref(self, q_ref: dict[int, float]) -> None:
        """CONFIG with a whole-turn reference per leg (`q_ref`: leg -> crank rad, the G474 frame): the G474 takes that leg's whole turn from it at
        the leg's next origin (wire rev 2; host/link/calmodel.py config). Off only: the G474 takes a CONFIG off or booting. The wiring is the same
        frame, so its CRC is the one the link holds. ValueError: refused (the G474's words); LinkError: no link or no answer, the words say which;
        Unanswered: no reply while STATUS flows (the link stays up: the caller tries again later)."""
        if not q_ref or any(not 0 <= i < wire.N for i in q_ref):
            raise ValueError(f"config q_ref: want legs (0-{wire.N - 1}) -> crank rad, got {q_ref!r}")
        link = self.link
        self._require_live("config q_ref")
        state = self.status().state
        if state != "off":
            raise ValueError(f"config q_ref: not while {state} (off only: Release first)")
        seq = link._next()
        ref = tuple(q_ref.get(i) for i in range(wire.N))
        link._mark_waiting(seq)
        try:
            link.write(link.calib.config(seq, ref))
            link.log.add(
                "config", seq=seq, q_ref={str(i): round(float(x), 6) for i, x in q_ref.items()}, cfg=link.expect
            )
            rep = link._await_reply(seq)
        except LinkBusy as e:  # not sent: refused, the link stays up
            link._unmark_waiting(seq)
            raise LinkError(f"config q_ref not sent: {e}") from e
        except LinkClosed as e:
            link._unmark_waiting(seq)
            self.supervisor.lose(f"write: {e}")
            raise LinkError(f"link lost: {e}") from e
        except LinkError as e:
            if link.lost is None:
                note = link.ack_note(seq)
                raise Unanswered(f"config q_ref: {e}: {note}") from e
            raise LinkError(f"config q_ref: {e}") from e
        link.log.add("reply", action="config", seq=seq, ok=rep.ok, text=rep.text)
        if not rep.ok:
            raise ValueError(rep.text or "config q_ref refused")

    def _require_live(self, what: str) -> None:
        link = self.link
        msg, now = link.msg, link.clock.now()
        if link.lost is not None:
            raise LinkError(
                f"{what}: the link is down ({link.lost}): not sent, and what the drives do cannot be confirmed until the host has reconnected"
            )
        if link.deaf:
            raise LinkError(f"{what}: the G474 is not applying our TARGETs ({link.trouble or 'deaf'})")
        if msg is None or not link.holds(msg.cfg):
            raise LinkError(f"{what}: the G474 does not hold our config yet ({link.cfg_note or 'sending it'})")
        if now - link.rx > link.link_timeout:
            raise LinkError(
                f"{what}: the G474's status is {(now - link.rx) * 1e3:.0f} ms old (> {link.link_timeout * 1e3:.0f} ms)"
            )

    def write_power(self, action: str, leg: int | None = None) -> None:
        link = self.link
        seq = link._next()
        link._mark_waiting(seq)
        if action == "enable":
            link.set_enable_pending(
                seq
            )  # (until a STATUS acknowledges it: a loss before that stops, whatever the state last said)
        try:
            link.write(wire.PowerCmd(seq, action, leg), resync=action == "stop")
        except LinkBusy as e:  # not sent, and the pipe is not known to have failed
            link._unmark_waiting(seq)
            link.log.add("power", action=action, seq=seq, leg=leg, failed=str(e))
            if (
                action == "stop"
            ):  # a stop is never refused: the loss writes it again and lets the pipe go (no TARGETs: the G474 holds after 250 ms)
                self.supervisor.lose(f"power stop not sent: {e}", force_stop=True)
                raise LinkError(f"link lost: power stop not sent ({e})") from e
            raise LinkError(f"power {action}: not sent ({e})") from e  # any other command: refused, the link stays up
        except LinkClosed as e:
            link._unmark_waiting(seq)
            link.log.add("power", action=action, seq=seq, leg=leg, failed=str(e))
            self.supervisor.lose(f"write: {e}")
            raise LinkError(f"link lost: {e}") from e
        link.log.add("power", action=action, seq=seq, leg=leg)
        try:
            rep = link._await_reply(seq)
        except LinkError as e:
            if link.lost is None:  # the link looks alive (STATUS flows) and the command was not answered
                note = link.ack_note(seq)
                if (
                    action != "reboot"
                ):  # (a reboot acts on one disabled leg, nothing drives: asked again, host/served/realpowerup.py)
                    link.log.add("no_reply", action=action, seq=seq, note=note, blind=link.blind)
                    if (
                        not link.blind or action == "enable"
                    ):  # (a host that reads the G474 late has no finding in a missing reply; the G474 holds by itself)
                        self.supervisor.lose(
                            f"no reply to power {action}: {note}", force_stop=action == "enable"
                        )  # (it may have been enabling)
                else:
                    self.silent_reboots += 1
                    if (
                        self.silent_reboots & (self.silent_reboots - 1) == 0
                    ):  # (said at the 1st, 2nd, 4th, 8th ...: the event ring keeps its history)
                        link.log.add("no_reply", action=action, seq=seq, note=note, times=self.silent_reboots)
                raise Unanswered(f"power {action}: {e}: {note}") from e
            raise LinkError(f"power {action}: {e}") from e
        link.log.add("reply", action=action, seq=seq, ok=rep.ok, text=rep.text)
        if action == "reboot":
            self.silent_reboots = 0
        if not rep.ok:
            raise ValueError(rep.text or f"{action} refused")

    def motion_hold(self) -> int | None:
        """The host-silence hold the G474 last said is live (its count, HEALTH quiet); None: none (SC3, #1199)."""
        return self.link.held

    def resume_motion(self) -> None:
        """The host's explicit request for a new motion (SC3, #1199): a MOTION naming the hold under way ends it, and the G474 takes TARGETs
        again. No hold: nothing is sent. LinkError: not sent, or not answered; ValueError: the G474 refused it (its reason: it names another
        hold, or none is under way), so the hold stands."""
        link = self.link
        epoch = link.held
        if epoch is None:
            return
        self._require_live("motion")
        seq = link._next()
        link._mark_waiting(seq)
        try:
            link.write(wire.MotionCmd(seq, epoch))
        except LinkBusy as e:  # not sent, and the pipe is not known to have failed: the hold stands
            link._unmark_waiting(seq)
            raise LinkError(f"motion: not sent ({e})") from e
        except LinkClosed as e:
            link._unmark_waiting(seq)
            self.supervisor.lose(f"write: {e}")
            raise LinkError(f"link lost: {e}") from e
        try:
            rep = link._await_reply(seq)
        except LinkError as e:
            link.log.add("no_reply", action="motion", seq=seq, note=link.ack_note(seq), blind=link.blind)
            raise LinkError(f"motion: {e}") from e
        link.log.add("motion", seq=seq, epoch=epoch, ok=rep.ok, text=rep.text)
        if not rep.ok:
            raise ValueError(rep.text or "motion refused")
        with link.cond:
            if link.held == epoch:  # (a HEALTH after the REPLY says so too; the TARGETs from here on are applied)
                link.held = None
            link.tgt_last = -1  # (the count stood through the hold: the deaf check starts from the next STATUS)

    def _stop(self) -> None:
        """`stop` goes out whenever a pipe is open, a loss in progress included (brake and hold is never the wrong thing to say)."""
        link = self.link
        if link.tp is None:
            raise LinkError(
                f"power stop: no pipe to the G474 ({link.lost}); it holds by itself while the host is silent (T_release lets it go)"
            )
        if link.lost is None:
            self.write_power("stop")
            return
        seq = link._next()
        try:
            link.write(wire.PowerCmd(seq, "stop"), resync=True)
        except LinkClosed as e:
            raise LinkError(f"power stop: {e}") from e
        except LinkBusy as e:  # (the loss in progress holds the line: it writes its own stop and lets the pipe go)
            link.log.add("stop_failed", why=str(e))
            raise LinkError(
                f"link lost ({link.lost}): this stop not sent ({e}); the loss writes its own stop, and the G474 holds after 250 ms"
            ) from e
        link.log.add(
            "stop", why=f"operator, link lost ({link.lost})"
        )  # (no answer is waited for: the pipe is being dropped)

    # ---- the ESP32-C3 behind the G474 (esp.send, esp.lines: host/machine/espaux.py) ----
    def esp(self, text: str, wait: float = 0.5) -> dict:
        """`text` to the ESP32-C3 through the G474, and the lines it answers within `wait` s (espaux.send). Any state: the G474 passes
        the line on without reading it, and nothing on the motor side changes."""
        return espaux.send(self.link, text, wait)

    # ---- the fan (PC7) and the lamp (PE3) on the G474, a per-mille level or a query (host/machine/fan.py, light.py): any machine state ----
    def fan(self, level: int) -> wire.FanState:
        return fan.ask(self.link, level)

    def light(self, level: int) -> wire.LightState:
        return light.ask(self.link, level)

    # ---- the motor supply on the G474's PE4 (power motor on|off|ask: host/machine/mpwr.py) ----
    def motor_power(self, level: int) -> wire.MpwrState:
        """The motor supply to `level` (wire.MPWR_ON / MPWR_OFF, or MPWR_QUERY to only ask), and the state the G474 answers; a refusal is a ValueError."""
        return mpwr.ask(self.link, level)

    def motor_supply(self) -> str | None:
        """'on' or 'off' as the G474's last HEALTH says; None: no HEALTH yet, or a firmware without the switch (host/machine/motorsupply.py supply)."""
        return motorsupply.supply(self.link.health())

    def host_silence(self) -> silence.HostSilence | None:
        """The host's silence as the G474's last fresh HEALTH says (host/machine/silence.py); None: no fresh HEALTH, or a firmware without the tail."""
        last = self.current_health()
        return silence.of([last] if last is not None else [])

    def esp_flash(self, image: bytes) -> dict:
        """A firmware image to the ESP32-C3 through the G474, booted and confirmed (espota.flash: ~15 s for 340 kB)."""
        return espota.flash(self.link, image)

    def hear(self, meter) -> None:
        """The ESP's stamped lines and its pings into `meter` (host/clock/latency.py LatencyMeter: the session host's), as they come."""
        self.link.on_aux = espaux.Heard(meter)

    def esp_lines(self, n: int = 20) -> list[dict]:
        """The ESP's last `n` lines, whenever they came (espaux.recent)."""
        return espaux.recent(self.link, n)

    # ---- the console read (fw.log) ----
    def diag(self, wait: float = 1.0) -> dict:
        """LOG! -> {text, complete, wait}: the console's text (host/machine/realdiag.py), read with the reader held. Refused (DiagRefused, with a
        `code`) while a drive may be on (streaming: nothing is read) or without a live pipe. The reader is held for this read only and is let
        go in a finally; the freshness it had is restored (this host's own silence is not the G474's). The binary frames are not touched:
        they go on being decoded by the reader once it resumes; the ones that come during the read are not decoded."""
        if not 0 < wait <= 5:
            raise ValueError(f"fw log: wait {wait!r} s: 0 < wait <= 5")
        link = self.link
        try:
            st = self.status()
        except LinkError as e:
            raise DiagRefused("no_link", str(e)) from e
        if st.state == "on" or "on" in st.drives:
            raise DiagRefused(
                "streaming",
                f"the drives are {st.state} {list(st.drives)}: Release first (the console is read with the drives off)",
            )
        if link.tp is None or link.lost is not None:
            raise DiagRefused("no_link", str(link.lost or "not connected"))
        if not link.pump_lock.acquire(timeout=REPLY_TIMEOUT):
            raise DiagRefused("busy", "the reader did not let the pipe go")
        raw = bytearray()
        try:
            if not link.wlock.acquire(timeout=link.lock_wait):
                raise DiagRefused("busy", "the pipe's write lock is held")
            try:
                link.tp.write(realdiag.LOG_WORD)
            finally:
                link.wlock.release()
            end = link.clock.now() + wait
            while link.clock.now() < end and not realdiag.done(bytes(raw)):
                raw += link.tp.read(link.clock.wall(0.05))
        except LinkClosed as e:
            raise DiagRefused("no_link", str(e)) from e
        finally:
            link._restamp_rx()  # (the silence was this read's: the reader resumes with a fresh stamp)
            link.pump_lock.release()
        text = realdiag.text_of(bytes(raw))
        return {"text": text, "complete": realdiag.END.decode() in text, "wait": wait}
