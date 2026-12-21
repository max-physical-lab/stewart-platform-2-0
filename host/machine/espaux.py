"""The ESP32-C3 behind the G474 (firmware/g474/core/fw_aux.h): one line to it and the lines it answers (RtMachine.esp, the `esp` verb).

The G474 is a tunnel here: it sends our line on (AUX, answered by a REPLY once queued) and passes up every line the ESP sends that is
not its heartbeat (AUXLINE), unread. What the lines mean is the ESP's (firmware/esp32c3-link/src/main.cpp lists its commands). So an
answer is "the lines that came after ours": `wait` bounds how long we listen, and the listening ends QUIET s after the last line once one
has come (a command answers with one line at once; a stream keeps coming until `wait`).

The ESP's clock (`Heard`, the link's `on_aux`): its `imu` lines carry their sample's time (10 µs units mod 100 s) and its `pong` its
µs since boot (firmware/esp32c3-link/src/main.cpp); each goes to the session host's LatencyMeter (host/clock/latency.py) as an "esp"
sample, and a ping `send` wrote, answered by a pong, as a ping (the downlink: absolute latencies).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import math
import threading

import numpy as np

from host.link import wire
from host.machine.machine import AuxLink
from host.base.linkvocab import LinkClosed
from host.base.linkvocab import LinkBusy, LinkError
from host.sense.imumount import RANGE, RESET, Range, parse, parse_cfg

STREAM_LIVE_S = (
    1.0  # s: a sample heard this recently means a stream is running (a recording's or the tilt watch's to leave alone)
)
LIVE_S = 0.25  # s: a sample heard this recently means the stream is delivering now (STREAM_LIVE_S: one that was a moment ago, or stalled: its tail)
STOP_TAIL_S = LIVE_S  # s: samples heard this long after the ESP said `ok imu rate=0` are the stop's tail (in flight); later ones are a stream turned on again
# whose answer was lost (ANSWER_S): the samples overrule a stale 0 (pre-deploy review of a8996dbda, item 4)
QUIET = (
    0.05  # s of silence after a line that ends an answer (the ESP's one-line answer is back within ~1 ms at 1 Mbaud)
)
WAIT_MAX = 5.0  # s an answer may be listened for (the verb's `wait`)
IMU_HZ = (
    200  # Hz a hold that turns the stream on asks for (host/served/recimu.py's IMU_HZ is this one: one rate, one owner)
)
IMU_RATE_MAX = 200  # Hz an `imu <hz>` stream may ask (#333): the G474 forwards each ESP line as its own AUXLINE, and at 1 kHz that raised
# its CAN tx_refused 5-9x and f5_deferred 1.8x while holding (A/B 2026-12-04; 200 Hz read as the stream off) and a drive's F5 went
# unfollowed for 3.8 s. 2026-12-12 A/B on REAL with the drives held (docs/hardware/controller-g474.md, bench/results/2026-12-12-imu-rate-ab): 200 Hz = off (tx_refused 141 vs 144/s), 500 Hz 245/s, 1000 Hz 598/s: the cap stays. 200 Hz loses nothing the plate's motion has: the gyro filtered at 41 Hz (`imu cfg _ _ 3`) is sampled past Nyquist.


class Full(ValueError):
    """The G474's transmit buffer toward the ESP had no room for the line (a burst ahead of the UART): not sent; try again shortly."""


class NoEsp(ValueError):
    """The G474 has no ESP behind its USART3 (NO_ESP, its own words: the emulator's crude plant, a firmware without the link): no line
    reaches one, now or later. The one reading of that refusal, for every reader of the stream (#1295)."""


class NotSent(ValueError):
    """The link did not carry the line (lost, closed, busy): it may or may not have reached the G474."""


FULL = "transmit buffer is full"  # (the G474's refusal: firmware/g474/core/fw_app.c aux_send)
NO_ESP = "no ESP link on this machine"  # (the G474's refusal when no ESP is behind its USART3: firmware/g474/core/fw_app.c aux_send)
BEAT = "ESP,"  # the ESP's heartbeat body (firmware/esp32c3-link/src/main.cpp: `ESP,<seq>,<up_ms>` every 20 ms): liveness, no sample


def is_beat(text: str) -> bool:
    """True for a heartbeat line (`BEAT`): the link files them, a recording does not keep them (host/served/realrecord.py `_aux`)."""
    return text.startswith(BEAT)


def put(link: AuxLink, text: str) -> None:
    """`text` (a valid line body: wire.aux_body_ok) to the ESP, returned once the G474 has queued it (its REPLY). Full: no room now;
    NoEsp: no ESP behind the G474; ValueError: refused otherwise, or a link that did not take it."""
    seq = link._next()
    link._mark_waiting(seq)
    try:
        link.write(wire.AuxCmd(seq, text))
        rep = link._await_reply(seq)
    except (LinkBusy, LinkClosed, LinkError) as e:
        link._unmark_waiting(seq)
        raise NotSent(f"esp: not sent ({e})") from e
    if not rep.ok:
        raise (Full if FULL in rep.text else NoEsp if NO_ESP in rep.text else ValueError)(f"esp: {rep.text}")


def send(link: AuxLink, text: str, wait: float) -> dict:
    """`text` to the ESP, then its lines for up to `wait` s: {sent, lines: [{t, seq, text}], lost}. `t` is s after our write (the lines
    are taken from then: the reader may file the ESP's answer before this thread has woken from the REPLY).
    ValueError: a bad line, a refusal (no ESP link, its buffer full: the G474's words), or a link that did not take it."""
    if not 0 <= wait <= WAIT_MAX:
        raise ValueError(f"esp: wait {wait!r} s: 0 <= wait <= {WAIT_MAX}")
    if not wire.aux_body_ok(text):
        raise ValueError(f"esp: {text!r}: 1-{wire.AUX_TEXT} printable ASCII characters, no $ or *")
    if (w := text.split())[:1] == ["imu"] and len(w) == 2 and w[1].isdigit() and int(w[1]) > IMU_RATE_MAX:
        raise ValueError(f"esp: {text!r}: an IMU stream above {IMU_RATE_MAX} Hz takes the G474 from its drives (#333)")
    lost0 = link.stats_snapshot().get("aux_lost", 0)
    t0 = link.clock.now()
    try:
        put(link, text)
    except ValueError as e:
        link.log.add("esp", text=text, ok=False, why=str(e))
        raise
    link.log.add("esp", text=text, ok=True)
    got = _listen(link, t0, wait)
    if isinstance(hear := link.on_aux, Heard):
        for t, m in got:
            hear.note_rate(
                m.text, t
            )  # (the link's reader files the answer too, a moment later or earlier: the later one wins)
        if text == "ping":
            hear.pong(t0, got)
    return {"sent": text, "lines": _rows(got, t0), "lost": link.stats_snapshot().get("aux_lost", 0) - lost0}


def listen(link: AuxLink, t0: float, wait: float) -> list[dict]:
    """The ESP's lines that came at or after link time `t0` (our write), until `wait` s after it or QUIET s after the last line."""
    return _rows(_listen(link, t0, wait), t0)


def hear(link: AuxLink, wait: float) -> dict:
    """The ESP's lines for the next `wait` s with nothing sent: {lines: [{t, seq, text}], lost}, as `send` answers. How a stream somebody else keeps
    open (a recording's, #1004) is read: its rate, its ranges and its end stay its owner's (#1065: many readers, one owner)."""
    if not 0 <= wait <= WAIT_MAX:
        raise ValueError(f"esp: wait {wait!r} s: 0 <= wait <= {WAIT_MAX}")
    lost0 = link.stats_snapshot().get("aux_lost", 0)
    t0 = link.clock.now()
    got = _listen(link, t0, wait)
    return {"lines": _rows(got, t0), "lost": link.stats_snapshot().get("aux_lost", 0) - lost0}


def _rows(got: list, t0: float) -> list[dict]:
    return [{"t": round(t - t0, 4), "seq": m.seq, "text": m.text} for t, m in got]


def _listen(link: AuxLink, t0: float, wait: float) -> list:
    """(link time, AuxLine) of `listen`."""
    end = t0 + wait
    with link.cond:
        while True:
            got = []
            for t, m in reversed(link.aux_rx):  # (newest first, only back to t0: the buffer holds AUX_KEEP lines)
                if t < t0:
                    break
                got.append((t, m))
            got.reverse()
            now = link.clock.now()
            stop = end if not got else min(end, got[-1][0] + QUIET)
            if now >= stop:
                return got
            link.cond.wait(link.clock.wall(min(stop - now, 0.05)))


def sample(link: AuxLink, wait: float) -> list[str]:
    """One `imu` sample asked of the ESP -> the lines it answered. It is no stream: the sample does not make `streaming` true, or a recording
    that begins just after would take it for a stream already running and start none."""
    heard = link.on_aux if isinstance(link.on_aux, Heard) else None
    if heard is not None:
        heard.asked += 1
    try:
        return [row["text"] for row in send(link, "imu", wait)["lines"]]
    finally:
        if heard is not None:
            heard.asked = 0  # (an answer that never came awaits nothing)


def _heard(machine) -> Heard | None:
    link = machine.link
    heard = None if link is None else link.on_aux
    return heard if isinstance(heard, Heard) else None


def heard(machine) -> Heard | None:
    """The ESP's `Heard` on `machine` (its link's `on_aux`), or None: no ESP link (the in-process simulator, which answers
    `esp` itself and has no stream share to take)."""
    return _heard(machine)


def streaming(machine) -> bool | None:
    """Whether the ESP's IMU stream is running on `machine`: a sample heard within STREAM_LIVE_S, and the ESP has not said it stopped it (the last `imu N`
    it answered is not 0: the tail of a stream just stopped is no stream, #1069). None: no ESP link (the in-process simulator)."""
    heard = _heard(machine)
    if heard is None:
        return None
    return machine.link.clock.now() - heard.imu_at < STREAM_LIVE_S and not heard.stopped()


def flowing(machine) -> bool:
    """Whether the ESP's IMU stream is delivering now (a sample within LIVE_S, and not stopped: `streaming`): a recording's open stream is. `streaming`
    and not `flowing`: one that stalled within STREAM_LIVE_S, its tail: nothing to listen to, and not yet a stream that is off."""
    heard = _heard(machine)
    return heard is not None and machine.link.clock.now() - heard.imu_at < LIVE_S and not heard.stopped()


FLOWING, TAIL, OFF = "flowing", "tail", "off"


def stream_state(machine) -> str | None:
    """What a reader of the ESP's IMU stream may do (None: no ESP link). FLOWING: samples are coming: listen, send nothing. TAIL: a stream that is not
    delivering but is not off: a recording holds it (`Share`: the owner's word, not the samples': a stalled owner is still the owner, review of #1065), one that
    turned it on, or one that found it running until its owner says it is off (`found`, review of a8996dbda item 5), or it stalled or ended within STREAM_LIVE_S: nothing to listen to and nothing to send over it. OFF: no stream and no hold: the reader may turn one
    on and off, under the gate (#541)."""
    on = streaming(machine)
    if on is None:
        return None
    if flowing(machine):
        return FLOWING
    heard = _heard(machine)
    held = heard is not None and heard.share.n > 0 and (heard.share.ours or (heard.share.found and not heard.stopped()))
    return TAIL if on or held else OFF


def stream_ranges(machine) -> Range | None:
    """The ranges the ESP's imu lines are in: the last `imu cfg` answer heard. None: none heard (or no ESP link)."""
    link = machine.link
    heard = None if link is None else link.on_aux
    return parse_cfg(heard.cfg) if isinstance(heard, Heard) and heard.cfg is not None else None


def stream_gate(machine) -> threading.Lock | None:
    """The lock that makes the ESP's IMU stream one owner's at its changeovers (#541): the tilt watch's 1 s gravity read (stream on, then off)
    and a recording's start of the stream both hold it, so a recording that begins inside a tilt watch read neither mistakes the tilt watch's stream
    for one that was on nor has it turned off under it. None: no ESP link (the in-process simulator)."""
    link = machine.link
    heard = None if link is None else link.on_aux
    return heard.gate if isinstance(heard, Heard) else None


def recent(link: AuxLink, n: int) -> list[dict]:
    """The last `n` lines the ESP sent (any time), oldest first: {age, seq, text}, `age` s before now."""
    now = link.clock.now()
    with link.cond:
        tail = list(link.aux_rx)[-n:] if n > 0 else []
    return [{"age": round(now - t, 3), "seq": m.seq, "text": m.text} for t, m in tail]


class Share:
    """The holds on one ESP's stream: the recordings' (host/served/recimu.py) and the drive's (host/served/driveimu.py), both taken through
    `recimu.begin`. How many hold it (`n`), whether a hold turned it on (`ours`: the last one out turns it off), a stop being sent (`stopping`) and the
    latest start's thread (`starter`: a stop waits for it, so a start still waiting for a tilt watch's read cannot land after the stop). `found`: a hold
    holds a stream it found running (someone else's: not its to stop, and not a reader's to change while it is held). Read and written under `lock`,
    never held over a send. The readers of the stream (`stream_state`) read `n`, `ours` and `found`: a hold that turned the stream on owns it, flowing or
    stalled; one that found it running holds it until it is said to be off. A recording whose start was refused holds nothing (the session's recording
    runs the whole powered time, #1004: the readers are not blinded for it)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.n = 0
        self.ours = False
        self.stopping = False
        self.found = False
        self.starter: threading.Thread | None = None


def window_hold(machine) -> Callable[[], None] | None:
    """One still window's hold on the stream (host/calrun/imuwindow.py): the share taken synchronously on the caller's thread.
    When no hold has the stream on, the ranges are set and the stream is started here (`IMU_HZ`); when one has, nothing is sent
    (shared). The caller reads by listening (`hear`); the returned give-back (idempotent) ends the hold, the last holder out
    stopping the stream. The sends at take and give-back run under the gate, so they serialize with a recording's changeover
    (`recimu.begin`/`give`); the gate is not held while reading, so a recording that begins inside the window shares the stream
    and the give-back stops nothing while it holds. None: no ESP link (the simulator, which answers `esp` itself). A send the
    link refuses raises as `send` did, the take already undone."""
    heard = _heard(machine)
    if heard is None:
        return None
    share, gate, link = heard.share, heard.gate, machine.link
    with share.lock:
        share.n += 1
        shared = share.ours and not share.stopping
    if not shared:
        gate.acquire()
        try:
            with share.lock:
                if share.ours:
                    shared = True  # (a hold that began while this take waited for the gate turned the stream on)
                else:
                    share.ours = True
            if not shared:
                _window_start(link, share)
        finally:
            gate.release()
    return _window_give(share, gate, link)


def _window_start(link, share: Share) -> None:
    """The stream on for a window hold (under the gate): the ranges, then `imu IMU_HZ`, its answer checked as `recimu` checks
    its start's. A refusal undoes the take (its count, and `ours` when it was the only hold) and raises."""
    try:
        send(link, RANGE.command, wait=0.5)
        lines = send(link, f"imu {IMU_HZ}", wait=0.5)["lines"]
    except ValueError:
        _window_undo(share)
        raise
    if f"ok imu rate={IMU_HZ}" not in [ln["text"] for ln in lines]:
        _window_undo(share)
        raise ValueError(f"esp: imu {IMU_HZ}: the stream did not start (no `ok imu rate={IMU_HZ}` answer)")
    # (the ranges answer is not checked, as the reader's own send never checked it: a refused send raised above)


def _window_undo(share: Share) -> None:
    with share.lock:
        share.n -= 1
        if share.n == 0:
            share.ours = False


def _window_give(share: Share, gate, link) -> Callable[[], None]:
    """A window hold's give-back: the count down at once; the last holder out of a stream a hold turned on stops it, under the
    gate and rechecked there (a hold taken since keeps it on), mirroring `recimu.give` on the caller's own thread."""
    given = False

    def give() -> None:
        nonlocal given
        if given:
            return
        given = True
        with share.lock:
            share.n -= 1
            if share.n == 0:
                share.found = False
            last = share.n == 0 and share.ours
        if not last:
            return
        gate.acquire()
        try:
            with share.lock:
                if share.n > 0 or not share.ours:
                    return  # (a hold began since: the stream is its now; the gate is released by the finally)
                share.stopping = True
            try:
                send(link, "imu 0", wait=0.5)
            except ValueError:
                pass  # (given back either way: a stop never sent leaves the stream for the next hold to share)
            finally:
                with share.lock:
                    share.stopping = False
                    if share.n == 0:
                        share.ours = False
        finally:
            gate.release()

    return give


@dataclass(frozen=True)
class GyroArrival:
    """A streamed gyro sample on the host's tape clock, with its sensor-frame rate in rad/s."""

    sample: float
    received: float
    rate: np.ndarray


def _gyro_arrival(now: float, lag: float, rate: np.ndarray, counts: list[str]) -> GyroArrival | None:
    if not math.isfinite(lag) or not all(-32768 < int(count) < 32767 for count in counts):
        return None
    return GyroArrival(now - lag, now, rate)


class Heard:
    """The ESP's stamped lines into a LatencyMeter, as the link's reader files them (`on_aux`). An `imu` line's stamp is the ESP's clock
    in 10 µs units mod 100 s (firmware/esp32c3-link/src/imu.cpp): placed in the 100 s nearest the ESP's time at its arrival by the clock's
    map (a line is never 50 s late), or, before any map, as it is (an ESP up under 100 s: its time; later, its time less whole 100 s,
    which the first pong's whole time moves the least past at once). A `pong` carries the ESP's µs since boot, whole. `boot` (sent at
    every start) and `rebooting` begin the ESP's clock anew: its map is dropped. A lost `boot` (sent once) leaves the old map until the
    first pong after it: that pong's time (µs since boot, 64-bit, so it only rises within one boot) is lower than the last one heard, and
    is taken as the restart the `boot` would have told (the map dropped, the ranges forgotten); until it, the lines of a restart are up to
    REBASE late in the table (an ESP that was up longer than REBASE: taken as a restart at once)."""

    WRAP = 100.0  # s: the imu stamp's range
    REBASE = (
        WRAP / 2
    )  # s: the ESP's clock map's rebase. Its restarts are told (`boot`), so a late line is latency up to half the stamp's
    # range, not a restart: the G474's 1 s (fw_cfg.h PLAY_REBASE) would take a reader's 1.2 s stall for one and zero its latencies

    def __init__(self, meter):
        self.meter = meter
        self.cfg: str | None = (
            None  # the last `imu cfg` answer heard (`ok imu accel=… gyro=… dlpf=…`): the ranges the imu lines are in
        )
        self.tap: Callable[[float, Any], None] | None = (
            None  # a recording's AUX tap while one runs (host/served/realrecord.py _aux)
        )
        self.gyro_tap: Callable[[GyroArrival | None], None] | None = None
        self.pong_us = (
            -1
        )  # the last pong's µs since boot: lower next time means the ESP restarted and its `boot` line was lost
        self.imu_at = (
            -math.inf
        )  # link s of the last `imu` sample heard: a stream is running while these come (host/served/recimu.py)
        self.asked = 0  # answers awaited to single samples (`sample`): they are no stream
        self.gate = threading.Lock()  # the stream's changeover: held while a sampler (the tilt watch) or a recording's start turns it on or off (#541)
        self.share = Share()  # the recordings' hold on the stream (host/served/recimu.py)
        self.rate: int | None = (
            None  # the last `ok imu rate=N` the ESP answered: 0 is a stream stopped, whatever samples are still in flight; None: none heard
        )
        self.rate_at = -math.inf  # link s of that answer (`note_rate`: the later one wins, whoever files it first)
        meter.reset("esp", self.REBASE)

    def __call__(self, now: float, m, lost: int, *, serial_receipt: bool = False) -> None:
        if (tap := self.tap) is not None:
            tap(now, m)
        if lost:
            self._drop_gyro()
        if parse_cfg(m.text) is not None and self.cfg != m.text:
            self.cfg = m.text
            self._drop_gyro()
        self.note_rate(m.text, now)
        f = m.text.split() or [""]
        if f[0] in ("boot", "rebooting"):
            self.cfg = None  # (its ranges are the reset ones again: what it was told before is gone)
            self.rate = None  # (and its stream is off: the samples alone say what runs)
            self.meter.reset("esp", self.REBASE)
            self._drop_gyro()
        elif f[0] == "imu" and len(f) == 9:
            self._imu(now, m.text, f[4:7], lost, serial_receipt)
        elif f[0] == "pong" and len(f) == 2 and f[1].isdigit():
            self._restarted_if_earlier(int(f[1]))
            self.meter.heard("pong", "esp", int(f[1]) * 1e-6, now, lost=lost)

    def _drop_gyro(self) -> None:
        if self.gyro_tap is not None:
            self.gyro_tap(None)

    def _imu(self, now: float, text: str, counts: list[str], lost: int, serial_receipt: bool) -> None:
        gyro_tap = self.gyro_tap
        cfg = parse_cfg(self.cfg) if gyro_tap is not None and self.cfg is not None else None
        sample = parse(text, cfg or RESET)
        if sample is None:
            self._drop_gyro()
            return
        requested = bool(self.asked)
        if requested:
            self.asked -= 1
        else:
            self.imu_at = now
        frac = sample[3]
        near = self.meter.local("esp", now)
        esp = frac if math.isnan(near) else frac + self.WRAP * round((near - frac) / self.WRAP)
        arrival_lag = self.meter.heard("imu", "esp", esp, now, lost=lost)
        if gyro_tap is not None and not requested:
            eligible = serial_receipt and cfg == RANGE and self.rate == IMU_RATE_MAX and not lost
            gyro_tap(_gyro_arrival(now, arrival_lag, sample[1], counts) if eligible else None)

    def stopped(self) -> bool:
        """The ESP said it stopped the stream (`ok imu rate=0`) and nothing but its tail (STOP_TAIL_S) has come since: a 0 whose later answer was lost
        is overruled by the samples that keep coming."""
        return self.rate == 0 and self.imu_at <= self.rate_at + STOP_TAIL_S

    def note_rate(self, text: str, at: float) -> None:
        """An `ok imu rate=N` line (the ESP's answer to `imu N`) heard at link time `at`: the stream's rate as the ESP last said it. Filed by the link's
        reader (`__call__`) and by `send` once its answer is in (so a sender that goes on at once sees its own answer, whichever got there first); the
        later answer wins."""
        if text.startswith("ok imu rate=") and text[12:].isdigit() and at >= self.rate_at:
            new_rate = int(text[12:])
            if new_rate != self.rate:
                self._drop_gyro()
            self.rate, self.rate_at = new_rate, at

    def _restarted_if_earlier(self, us: int) -> None:
        """A pong's time lower than the last one heard: the ESP restarted and its `boot` line (sent once) did not arrive: as that line."""
        if us < self.pong_us:
            self.cfg = None
            self.meter.reset("esp", self.REBASE)
            self._drop_gyro()
        self.pong_us = us

    def pong(self, sent: float, got: list) -> None:
        """A ping written at `sent` and the lines after it: the first pong is its answer (one ping is answered at once)."""
        for t, m in got:
            f = m.text.split() or [""]
            if f[0] == "pong" and len(f) == 2 and f[1].isdigit():
                self._restarted_if_earlier(int(f[1]))
                self.meter.ping("esp", sent, int(f[1]) * 1e-6, t)
                return
