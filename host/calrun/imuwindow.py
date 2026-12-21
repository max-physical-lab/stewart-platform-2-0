"""The plate IMU's sample lines for one read at rest: one stream, many readers (#1065).

The ESP's IMU stream has one owner at a time. A recording keeps it open for the whole powered time (host/served/recimu.py, #1004); the tilt watch
(host/calrun/tiltwatch.py) and the whole-turn diagnostic (host/calrun/restwindow.py)
each take a window of it. A stream that is running is listened to and changed in no way (no `imu N`: the rate stays the owner's; no ranges;
no `imu 0`: its end stays the owner's), and one a recording holds is not touched even when its samples stall (`espaux.stream_state`). With none
running or held the reader takes the share's hold instead of sending a rate of its own (`espaux.window_hold`: the ranges set, the stream
at IMU_HZ, given back after — the last holder out turns it off, so a recording that begins inside the window keeps its stream): exactly one owner
turns the stream on and off. A machine with no ESP link has no share (the in-process simulator answers `esp` itself): there the reader asks for
the stream and stops it, as the only voice on that machine. restwindow refuses a window only when a changeover is already in progress at its
start (the stream's gate held, #541); the share serializes the rest. A window is refused,
not guessed: a running stream in ranges other than IM.RANGE (the counts would be mis-scaled) is not read."""

from __future__ import annotations

from collections.abc import Callable

from host.base.refused import Refused
from host.machine import espaux
from host.sense import imumount as IM

STREAM_HZ = espaux.IMU_HZ  # Hz of a window with no stream running (the share's rate: one owner, one rate)
SECS, MIN_SAMPLES = 1.0, 50  # s of gravity read at rest, samples it needs
WINDOWS = 3  # reads of SECS at most until MIN_SAMPLES (REAL 12-07, the drives on in the probe: one read gave 45; off and stopped: 100/s)


def take(machine, listening: bool, wait: float) -> dict:
    """One read of up to `wait` s: {lines, lost}. `listening`: the stream is running (or held by the share for this window), so its lines are heard
    and nothing is sent; else — a machine with no share, the simulator answering `esp` itself — the ESP is asked for the stream."""
    return espaux.hear(machine.link, wait) if listening else machine.esp(f"imu {STREAM_HZ}", wait=wait)


def read_texts(machine, between: Callable[[], None] | None = None) -> tuple[list[str], list[tuple[int, int]]]:
    """The ESP's lines of one rest window (reads of SECS link s until MIN_SAMPLES, WINDOWS at most) and per read (IMU samples, lines the link lost): which
    one cut REAL's probe read to 45 is in the refusal that follows. `between`: called after each read (the tilt watch looks at the reads there: a move
    and back inside the window is seen, #541).

    Stream flowing (a recording's): listened to; nothing is sent. Held or stalled with no samples (`espaux.stream_state`: the owner's, not ours to take
    over): refused, nothing sent. Neither: the share's hold is taken (`espaux.window_hold` sets IM.RANGE and starts the stream synchronously) and
    given back after; a send the link refuses raises as the send did. A stream that ends inside the window leaves too few samples: the caller refuses it."""
    state = espaux.stream_state(machine) or espaux.OFF  # (no ESP link: the in-process simulator answers `esp` itself)
    if state == espaux.TAIL:
        raise Refused(
            "imu: a recording holds the stream (or it has just ended) and it is not delivering: not read, not changed"
        )
    listening = state == espaux.FLOWING
    if listening and (heard := espaux.stream_ranges(machine)) != IM.RANGE:
        said = "no `imu cfg` answer heard" if heard is None else f"heard {heard}"
        raise Refused(
            f"imu: the stream running is not known to be in the ranges the reads are scaled for ({IM.RANGE}; {said}): not read, not changed"
        )
    listening, give_back = _hold(machine, listening)
    try:
        return _reads(machine, listening, between)
    finally:
        if give_back is not None:
            give_back()
        elif not listening:
            machine.esp("imu 0")


def _hold(machine, listening: bool) -> tuple[bool, Callable[[], None] | None]:
    """(listening, give_back) for a window that is not already listening: the share's hold taken (`espaux.window_hold`, whose
    give-back ends it), or — no ESP link, no share — the simulator's ranges asked for here and its stream stopped by the caller."""
    if listening:
        return True, None
    give_back = espaux.window_hold(machine)
    if give_back is not None:
        return True, give_back
    machine.esp(IM.RANGE.command)
    return False, None


def _reads(machine, listening: bool, between: Callable[[], None] | None) -> tuple[list[str], list[tuple[int, int]]]:
    """Up to WINDOWS reads of SECS until MIN_SAMPLES in all: (texts, per-read (samples, lost))."""
    texts: list[str] = []
    reads: list[tuple[int, int]] = []
    for _ in range(WINDOWS):
        got = take(machine, listening, SECS)
        texts += [ln["text"] for ln in got["lines"]]
        reads.append((sum(IM.parse(ln["text"], IM.RANGE) is not None for ln in got["lines"]), int(got.get("lost", 0))))
        if between is not None:
            between()
        if sum(n for n, _ in reads) >= MIN_SAMPLES:
            break
    return texts, reads
