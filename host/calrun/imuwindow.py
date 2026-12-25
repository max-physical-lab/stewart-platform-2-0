"""The plate IMU's sample lines for one read at rest. The daemon keeps the ESP's IMU stream on, at IM.RANGE (rtcore/crates/sp2-daemon/src/imu_range.rs),
so a reader listens, and any number may read at once. It sends one line, and only when this hub never heard the ranges (`imu cfg`'s answer lost, or a
restart taken from a pong): the daemon does not ask again while the stream runs. A window is refused, not guessed: with no stream, or with one whose
ranges are not known to be IM.RANGE (the counts would be mis-scaled)."""

from __future__ import annotations

from collections.abc import Callable

from host.base.refused import Refused
from host.machine import espaux
from host.sense import imumount as IM

SECS, MIN_SAMPLES = 1.0, 50  # s of gravity read at rest, samples it needs
WINDOWS = 3  # reads of SECS at most until MIN_SAMPLES (REAL 12-07, the drives on in the probe: one read gave 45; off and stopped: 100/s)


def read_texts(machine, between: Callable[[], None] | None = None) -> tuple[list[str], list[tuple[int, int]]]:
    """The ESP's lines of one rest window (reads of SECS link s until MIN_SAMPLES, WINDOWS at most) and per read (IMU samples, lines the link lost): which
    one cut REAL's probe read to 45 is in the refusal that follows. `between`: called after each read (the tilt watch looks at the reads there: a move
    and back inside the window is seen, #541). A stream that ends inside the window leaves too few samples: the caller refuses it."""
    if not espaux.flowing(machine):
        raise Refused("imu: the ESP32-C3 sends no samples (the daemon asks for its stream every 2 s): not read")
    if espaux.stream_ranges(machine) is None:
        machine.esp(IM.RANGE.command)
    if (heard := espaux.stream_ranges(machine)) != IM.RANGE:
        said = "no `imu cfg` answer heard" if heard is None else f"heard {heard}"
        raise Refused(
            f"imu: the stream is not known to be in the ranges the reads are scaled for ({IM.RANGE}; {said}): not read"
        )
    texts: list[str] = []
    reads: list[tuple[int, int]] = []
    for _ in range(WINDOWS):
        got = espaux.hear(machine.link, SECS)
        texts += [ln["text"] for ln in got["lines"]]
        reads.append((sum(IM.parse(ln["text"], IM.RANGE) is not None for ln in got["lines"]), got["lost"]))
        if between is not None:
            between()
        if sum(n for n, _ in reads) >= MIN_SAMPLES:
            break
    return texts, reads
