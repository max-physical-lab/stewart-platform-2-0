"""The plate IMU's sample lines for one read at rest: one stream, many readers (#1065).

The ESP's IMU stream has one owner at a time. A recording keeps it open for the whole powered time (host/served/recimu.py, #1004); the tilt watch
(host/calrun/tiltwatch.py), the slip guard's veto and the whole-turn judge (host/calrun/restwindow.py)
each take a window of it. A stream that is running is listened to and changed in no way (no `imu N`: the rate stays the owner's; no ranges;
no `imu 0`: its end stays the owner's), and one a recording holds is not touched even when its samples stall (`realesp.stream_state`). With none
running or held the reader asks for one and stops it after (restwindow.still_read holds the gate over that changeover, #541). A window is refused,
not guessed: a running stream in ranges other than IM.RANGE (the counts would be mis-scaled) is not read."""

from __future__ import annotations

from collections.abc import Callable

from host.base.refused import Refused
from host.machine import realesp
from host.sense import imumount as IM

STREAM_HZ, SECS, MIN_SAMPLES = 100, 1.0, 50  # Hz asked when no stream runs, s of gravity read at rest, samples it needs
WINDOWS = 3  # reads of SECS at most until MIN_SAMPLES (REAL 12-07, the drives on in the probe: one read gave 45; off and stopped: 100/s)


def take(machine, listening: bool, wait: float) -> dict:
    """One read of up to `wait` s: {lines, lost}. `listening`: the stream is running, so its lines are heard and nothing is sent; else the ESP is asked
    for the stream (it keeps flowing until someone sends `imu 0`)."""
    return realesp.hear(machine.link, wait) if listening else machine.esp(f"imu {STREAM_HZ}", wait=wait)


def read_texts(machine, between: Callable[[], None] | None = None) -> tuple[list[str], list[tuple[int, int]]]:
    """The ESP's lines of one rest window (reads of SECS link s until MIN_SAMPLES, WINDOWS at most) and per read (IMU samples, lines the link lost): which
    one cut REAL's probe read to 45 is in the refusal that follows. `between`: called after each read (the tilt watch looks at the reads there: a move
    and back inside the window is seen, #541).

    Stream flowing (a recording's): listened to; nothing is sent. Held or stalled with no samples (`realesp.stream_state`: the owner's, not ours to take
    over): refused, nothing sent. Neither: the sensor's ranges set (IM.RANGE), the stream asked for, and stopped after. A stream that ends inside the
    window leaves too few samples: the caller refuses it."""
    state = realesp.stream_state(machine) or realesp.OFF  # (no ESP link: the in-process simulator answers `esp` itself)
    if state == realesp.TAIL:
        raise Refused(
            "imu: a recording holds the stream (or it has just ended) and it is not delivering: not read, not changed"
        )
    listening = state == realesp.FLOWING
    if listening and (heard := realesp.stream_ranges(machine)) != IM.RANGE:
        said = "no `imu cfg` answer heard" if heard is None else f"heard {heard}"
        raise Refused(
            f"imu: the stream running is not known to be in the ranges the reads are scaled for ({IM.RANGE}; {said}): not read, not changed"
        )
    if not listening:
        machine.esp(IM.RANGE.command)
    texts: list[str] = []
    reads: list[tuple[int, int]] = []
    try:
        for _ in range(WINDOWS):
            got = take(machine, listening, SECS)
            texts += [ln["text"] for ln in got["lines"]]
            reads.append(
                (sum(IM.parse(ln["text"], IM.RANGE) is not None for ln in got["lines"]), int(got.get("lost", 0)))
            )
            if between is not None:
                between()
            if sum(n for n, _ in reads) >= MIN_SAMPLES:
                break
    finally:
        if not listening:
            machine.esp("imu 0")
    return texts, reads
