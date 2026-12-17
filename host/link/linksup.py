"""The real link's supervision: connect (the handshake), the silence watchdog, the loss, the reconnect.

(docs/hardware/controller-g474.md §5-6: a silent PC is held by the G474 at its measured pose after 250 ms (host_quiet), for as long as it lasts; here is the PC's half.)

The Supervisor holds the LinkCore (host/link/linkcore.py) and changes the link's state only through the LinkCore's methods.

The handshake (`_connect`) is the one place the host and a G474 that may be powered meet: wait for the first STATUS
(nothing is sent to a machine whose state is not known); refuse a firmware other than the one the calibration names;
if it holds another config, send CONFIG only when it is `off`/`booting` (host/link/wire.py: the CONFIG rule: a changed map under
powered drives would swing a crank a turn), and refuse to connect to a powered one that holds another; a machine found
`on`/`enabling` (a short loss, a host that was killed) is told `stop` and never resumed.

The watchdog (`watch`): no STATUS for `link_timeout` after the pipe was drained, a read or write error, an unparseable
stream, or a reason the frame layer raised (`trouble`: a deaf G474, a foreign firmware) is a LOSS (`lose`): `stop` if the pipe
still writes (brake and hold: never `release`, which lets the platform fall: lessons-from-1.0 D), `lost` set so the Machine
reports `fault` and the host stops driving, the pipe closed, and a reconnect with backoff. Nothing ever enables by itself.
"""

from __future__ import annotations

import logging
import time
import traceback

from . import wire
from .linkcore import CONFIG_STATES, NO_CONFIG, REPLY_TIMEOUT, LinkCore
from .linkio import LinkClosed, PortUnavailable
from host.base.clock import EMU_HANG, HOLD_MAX
from host.base.linkvocab import LinkError, PortOpenError

CONNECT_TIMEOUT = 3.0  # s the handshake waits for each of its steps
RECONNECT = (0.25, 2.0)  # s: the first wait before a new connect, and the most it backs off to
IDLE_STATES = (
    "off",
    "booting",
)  # a loss here needs no stop: the drives are disabled, unless `booting` reports a drive on (`running`)
RUNNING = ("on", "enabling")  # states a connect or a close stops
RELABEL_PACE = 0.2  # s between tries of a relabel the G474 has not taken yet (refused, or its REPLY did not come)
log = logging.getLogger("host.link")


def running(msg: wire.StatusMsg | None) -> bool:
    """The machine may be driving: `on`/`enabling`, or `booting` with a drive reporting on (adopted: it was enabled at power-up
    and is held, not idle: the firmware may refuse a stop there, but a loss or close still says it)."""
    if msg is None:
        return False
    st = msg.status
    return st.state in RUNNING or (st.state == "booting" and "on" in st.drives)


class Supervisor:
    """The supervision of one LinkCore: the handshake, the watchdog and the reconnect run on the reader thread (`run`)."""

    def __init__(self, link: LinkCore):
        self.link = link
        self.closing = False  # set by a close (or a failed open): `run` ends
        self._held_since: float | None = (
            None  # wall s (the clock's) the link clock's current hold began, as the watch saw it
        )
        self._held_logged = False  # it ran long enough to be in the event log (note_hold)
        self._relabel_at = 0.0  # link s before which the owed relabel is not tried again (RELABEL_PACE)

    def stop_due(self, msg: wire.StatusMsg | None, force: bool = False) -> bool:
        """Whether a loss or a close must say `stop`: the machine may be driving by its last STATUS, or an `enable` went out that no
        STATUS has acknowledged (the newest one may predate it: the G474 may be enabling), or `force`."""
        if force or self.link.enable_seq is not None or msg is None:
            return True
        return msg.status.state not in IDLE_STATES or running(
            msg
        )  # (stopped, fault, clearing: braked drives hear it again, harmlessly)

    # ---- connect ----
    def _connect(self) -> None:
        """One connect attempt: the pipe and the handshake (LinkError, with the reason, otherwise); `lost` clears when it is through."""
        link = self.link
        try:
            tp = link.connect()
        except PortUnavailable as e:  # (no pipe was made: its type is kept, the relink paces it as the free try it was)
            raise PortOpenError(f"cannot open the device: {e}", busy=e.busy, gone=e.gone) from e
        except OSError as e:  # (LinkClosed from a transport; a factory's own FileNotFoundError, …)
            raise LinkError(f"cannot open the device: {e}") from e
        link._begin_connection(tp)
        link.log.add("connect")
        link.watch.connected()
        try:
            self._handshake()
        except (LinkClosed, LinkError) as e:
            link.drop_pipe()
            link.log.add("connect_refused", why=str(e))
            raise (e if isinstance(e, LinkError) else LinkError(str(e))) from e
        link.mark_up()
        link.log.add("up", fw=link.fw, cfg=link.expect)

    def _wait(self, what, done) -> None:
        """Pump until done() (LinkError `what()` otherwise, after CONNECT_TIMEOUT)."""
        link = self.link
        deadline = link.clock.now() + CONNECT_TIMEOUT
        while link.clock.now() < deadline:
            if done():
                return
            link.pump(link.clock.wall(0.01))
        if not done():
            raise LinkError(what())

    def _reply(self, seq: int, what: str) -> wire.Reply:
        """The REPLY to command `seq` sent during the handshake (LinkError if none comes)."""
        link = self.link
        link._mark_waiting(seq)
        deadline = link.clock.now() + REPLY_TIMEOUT
        while seq not in link.replies and link.clock.now() < deadline:
            link.pump(link.clock.wall(0.01))
        link._unmark_waiting(seq)
        rep = link.replies.pop(seq, None)
        if rep is None:
            raise LinkError(f"the G474 did not answer {what} within {REPLY_TIMEOUT:g} s (its USB receive may be deaf)")
        if not isinstance(rep, wire.Reply):
            raise LinkError(f"the G474 answered {what} with a {type(rep).__name__}")
        return rep

    def _motor_on(self) -> bool | None:
        """The motor supply's own answer (an MPWR query, MPWRST) as the handshake pumps for it; None: no answer (a firmware without the switch)."""
        link = self.link
        seq = link._next()
        link._mark_waiting(seq)
        link.write(wire.MpwrCmd(seq, wire.MPWR_QUERY))
        deadline = link.clock.now() + REPLY_TIMEOUT
        while seq not in link.replies and link.clock.now() < deadline:
            link.pump(link.clock.wall(0.01))
        link._unmark_waiting(seq)
        rep = link.replies.pop(seq, None)
        return rep.on if isinstance(rep, wire.MpwrState) else None

    def _dark_unconfigured(self, msg: wire.StatusMsg) -> bool:
        """A G474 that boots with its motor supply off (the switch's pull-down, #512) holds no config (cfg NO_CONFIG) and no drive is powered:
        its firmware takes a CONFIG only while off or booting (fw_config), so the handshake does not refuse it. The config waits for the switch;
        the session waits for power. Any other config held is a wiring the G474 has: refused as before, whatever the switch says."""
        st = msg.status
        return msg.cfg == NO_CONFIG and st.state == "fault" and "on" not in st.drives and self._motor_on() is False

    def _foreign(self, msg: wire.StatusMsg) -> bool:
        """A config held that is neither ours, nor one the G474 keeps (adoptable), nor a dark start's (_dark_unconfigured)."""
        link = self.link
        return msg.cfg != link.expect and msg.cfg not in link.adoptable and not self._dark_unconfigured(msg)

    def _handshake(self) -> None:
        link = self.link
        self._wait(
            lambda: (
                "the G474 sent nothing"
                + (f" that parses ({link.dec.bad} bad frames, last: {link.dec.last_error})" if link.dec.bad else "")
            ),
            lambda: link.conn_status > 0,
        )
        msg = link.msg
        assert msg is not None
        st = msg.status
        if link.expect_fw is not None and msg.fw != link.expect_fw:
            raise LinkError(
                f"the G474 runs firmware {msg.fw:#010x}, the calibration expects {link.expect_fw:#010x}: not driven"
            )
        if self._foreign(msg):  # (an adoptable CRC is the G474 keeps: no CONFIG over an unsettled ORIGIN)
            if (
                st.state not in CONFIG_STATES or "on" in st.drives
            ):  # (booting with drives it found on is powered too: 04 P1.1 Q2)
                raise LinkError(
                    f"the G474 is {st.state} (drives {list(st.drives)}) and holds config {msg.cfg:#010x}, ours is "
                    f"{link.expect:#010x}: a config is not changed under power (a leg would jump a turn, or turn the wrong "
                    "way). Stop and release the drives (plate low, a hand on it), or power-cycle the G474, then connect"
                )
            seq = link._send_config()
            rep = self._reply(seq, "CONFIG")
            if not rep.ok:
                raise LinkError(f"the G474 refused our config: {rep.text or 'no reason given'}")
            self._wait(
                lambda: (
                    f"the G474 accepted our config but reports CRC {link.msg.cfg:#010x}, ours is {link.expect:#010x}"
                    if link.msg
                    else "no STATUS after our config"
                ),
                lambda: link.msg is not None and link.msg.cfg == link.expect,
            )
        st = link.msg.status if link.msg else st
        if running(link.msg):  # found powered (a short loss, a host that was killed): brake and hold it; never resume
            seq = link._next()
            link._mark_waiting(seq)
            link.write(wire.PowerCmd(seq, "stop"), resync=True)
            link.log.add("stop", why=f"found {st.state} at connect")
            rep = self._reply(seq, "stop")
            if not rep.ok and st.state in RUNNING:
                raise LinkError(f"the G474 is {st.state} and refused stop: {rep.text}")
            if not rep.ok:  # booting with adopted drives: stop is refused there (host/link/wire.py: they are held); nothing is sent (qok gates it)
                link.log.add("stop_refused", why=rep.text, state=st.state)

    # ---- the watchdog and the reconnect ----
    def run(self) -> None:
        link = self.link
        wait = RECONNECT[0]
        while not self.closing:
            try:
                if link.lost is None:
                    self.watch()
                    continue
                link.beat_at = None  # (waiting to connect again is not a stuck reader)
                link.clock.sleep(wait)
                if self.closing:
                    break
                try:
                    self._connect()
                    link._count("reconnects")
                    wait = RECONNECT[0]
                except LinkError as e:
                    link.log.add("reconnect_failed", why=str(e))
                    wait = min(wait * 2, RECONNECT[1])
            except Exception as e:  # noqa: BLE001 a bug here must not leave a powered machine unsupervised: stop it, reconnect
                tb = traceback.format_exc()
                log.error("link reader: %s", tb)
                try:
                    self.lose(f"reader error: {e!r}")
                except Exception:  # the loss itself failed: the log has it; the G474's 250 ms is the rest
                    log.exception("link loss")
                try:
                    link.log.add(
                        "reader_error", why=repr(e), tb=tb
                    )  # (after the loss: the pipe is let go whatever the log does)
                except Exception:
                    log.exception("link log")
                wait = min(wait * 2, RECONNECT[1])
                link.clock.sleep(0.05)

    def watch(self) -> None:
        link = self.link
        link.beat_at = time.perf_counter()
        try:
            with link.pump_lock:  # (a diagnosis read owns the pipe while it holds this: host/machine/realdiag.py)
                got = link.pump(link.clock.wall(link.link_timeout / 4))
        except LinkClosed as e:
            self.lose(f"read: {e}")
            return
        now = link.clock.now()  # after the drain: a stall of this host's own is a backlog just read, not a silent G474
        self.note_hold()
        silent = link.clock.world_silence()  # since its world last advanced (None: the real machine, nothing to watch)
        behind = link.clock.world_behind()  # since it was last caught up with the link (the hold's hard bound)
        if (
            silent is not None and silent > EMU_HANG
        ):  # its world has stopped: a dead or stopped child, the link is lost (reconnect goes on)
            self.lose("the emulator stopped running")
        elif (
            behind is not None and behind > HOLD_MAX
        ):  # it creeps, never catching up: as good as stopped for the link's budgets
            self.lose(f"the emulator stayed behind the link for {behind:.1f} s (HOLD_MAX {HOLD_MAX:g} s)")
        elif link.trouble:
            self.lose(link.trouble)
        elif link.dec.bad > link.conn_status + 50 and link.conn_status < 10:  # noise only: not our G474
            self.lose(f"the stream does not parse ({link.dec.last_error})")
        elif not got and now - link.rx > link.link_timeout:
            self.lose(f"no status for {(now - link.rx) * 1e3:.0f} ms")
        if link.lost is None:
            self._relabel()

    def _relabel(self) -> None:
        """The whole turns the G474 still owes (link.relabel: its ORIGIN's fate unknown, or a restored calibration's turns) go as one ORIGIN, once
        it holds our config and is off with every leg's angle. A CONFIG keeps a leg that has its angle (fw_config.c, #524), so this is the only
        frame write that reaches it. ORIGIN is absolute: a repeat is harmless. Refused, or no REPLY, it is tried again after RELABEL_PACE.
        Runs on the reader thread: `_reply` pumps the pipe for the answer, as the handshake does."""
        link = self.link
        msg = link.msg
        if (
            link.relabel is None
            or msg is None
            or msg.cfg != link.expect
            or msg.status.state != "off"
            or msg.qok != wire.QOK_ALL
        ):
            return
        now = link.clock.now()
        if now < self._relabel_at:
            return
        self._relabel_at = now + RELABEL_PACE
        old = (
            link.calib
        )  # the calibration already holds the turns owed: the ORIGIN is its CRC, and nothing else changes
        seq = link._next()
        link._begin_origin(seq, old, old)
        applied = False
        try:
            link.write(wire.OriginCmd(seq, tuple(old.turns)))
            rep = self._reply(seq, "ORIGIN")
            link.log.add("reply", action="origin", seq=seq, ok=rep.ok, text=rep.text, why="relabel")
            applied = rep.ok
            if not rep.ok:
                log.warning("the G474 refused the owed relabel: %s (tried again)", rep.text)
        except LinkClosed as e:  # the pipe is gone: the loss says so; the relabel stays owed (its fate is unknown)
            self.lose(f"write: {e}")
        except LinkError as e:  # not sent, or no REPLY: its fate is unknown, the relabel stays owed
            link.log.add("relabel_unanswered", seq=seq, why=str(e))
        finally:
            link.end_origin(old, applied=applied)

    def note_hold(self) -> None:
        """A hold of the link clock (the emulator's world behind the cap) in the event log, once it has run as long as the silence that loses
        this link (`link_timeout`): its start, and its end with its wall length. A shorter one is the cap at its ordinary work (idle, 10 s: six
        holds, p50 15 ms, longest 51 ms; felix 12-13), and logged they pushed the faults out of the ring (#732)."""
        clock, log_ = self.link.clock, self.link.log
        if not clock.held():
            if self._held_logged and self._held_since is not None:
                log_.add("hold_end", held_wall=round(clock.mono() - self._held_since, 3), silent=clock.world_silence())
            self._held_since, self._held_logged = None, False
        elif self._held_since is None:
            self._held_since = clock.mono()
        elif not self._held_logged and (clock.mono() - self._held_since) * clock.scale >= self.link.link_timeout:
            self._held_logged = True
            log_.add("hold_start", world=clock.world_link(), behind=clock.world_behind())

    def lose(self, why: str, force_stop: bool = False) -> None:
        """The link is lost: stop what runs (if the pipe still takes a write), say so, let the pipe go. The stop is written before
        anything is logged (a log that fails must not cost it). `force_stop`: say it whatever the last STATUS was."""
        link = self.link
        declared, msg, opened = link._mark_lost(why)
        if not declared:
            return
        if (
            not opened
        ):  # no pipe was ever opened (a reader that died before the first connect): the reason is the record. No stop
            link.log.add(
                "lost", why=why, was=None
            )  # (there is no pipe), no snapshot (no link to explain), no loss counted
            with link.cond:
                link.cond.notify_all()
            return
        was = None if msg is None else msg.status.state
        due, stop_err = self.stop_due(msg, force_stop) and not self.closing, None
        if due:
            try:
                link.write(wire.PowerCmd(link._next(), "stop"), resync=True)
            except (LinkClosed, LinkError) as e:
                stop_err = e
        try:
            link.log.add("lost", why=why, was=was)
            link.watch.snapshot("lost", why=why, was=was)
            if due:  # (a failed stop: the G474's own 250 ms holds it)
                link.log.add(
                    "stop" if stop_err is None else "stop_failed",
                    why="link lost" if stop_err is None else str(stop_err),
                )
        finally:  # (whatever the log does, the pipe is let go: an exclusive serial fd that leaks fails every reconnect)
            if due and stop_err is None:
                link.clock.sleep(0.01)  # (a CDC write is on the bus before the port closes)
            link.drop_pipe()
            with link.cond:
                link.cond.notify_all()
