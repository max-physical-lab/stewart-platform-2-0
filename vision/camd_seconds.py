"""One line a second in camd's log while a subscriber reads the ball head (event `ball_second`): how the frames came, and what the machine gave camd in that
second. In some ball tests 45 to 64 frames a second reached the law instead of 120, and nothing on record told the causes apart (#1971). Here each has its number:

    fast_ghz low                                the heat clocked the fast cores down (`heat` is macOS's level)
    fast_share low                              macOS ran camd on the efficiency cores (`slow_ghz` is their clock)
    cores_allowed below the machine's 8         macOS held cores back, and the threads waited for the others
    wait high with all cores allowed            other programs' threads held the cores (jobdesk's samples say whose)
    ginstr high                                 more work: the ball was searched for, not tracked
    det_ms above det_cpu_ms while wait is low   camd's threads waited for one another
    frames low with det_ms as usual             the camera or its driver, not the machine

`cores`, `wait` and `ginstr` are per second and for the whole process. A thread of its own writes it: a slow disk must not hold a frame up."""

from __future__ import annotations

import logging
import statistics
import time

from core import cpuuse
from hwc.ops.jsonlog import event

from .sensor import VisionSensor

_LOG = logging.getLogger("vision.camd")
EVERY_S = 1.0


def _frames(sensor: VisionSensor, before: int) -> tuple[int, dict[str, float | int]]:
    """The sensor's count of frames, and what came since it stood at `before`."""
    with sensor.lock:
        count = sensor.n["frames"]
        new = count - before
        walls, cpus, gaps = (list(x)[len(x) - min(new, len(x)) :] for x in (sensor.ms, sensor.cpu_ms, sensor.period))
    said: dict[str, float | int] = {"frames": new}
    if gaps:
        said["gap_ms"] = round(max(gaps) * 1e3, 1)
    if walls:
        said |= {
            "det_ms": round(statistics.median(walls), 1),
            "det_max_ms": round(max(walls), 1),
            "det_cpu_ms": round(statistics.median(cpus), 1),
        }
    return count, said


def _machine(a: cpuuse.Cpu | None, b: cpuuse.Cpu | None, s: float) -> dict[str, float]:
    """What camd's threads got between two readings `s` seconds apart; {} where the kernel does not say."""
    if a is None or b is None:
        return {}
    busy, fast, wait, cycles, fast_cycles, instructions = (y - x for x, y in zip(a, b, strict=True))
    return {
        "cores": round(busy / s, 2),
        "fast_share": round(fast / busy, 2) if busy else 0.0,
        "fast_ghz": round(fast_cycles / fast / 1e9, 2) if fast else 0.0,
        "slow_ghz": round((cycles - fast_cycles) / (busy - fast) / 1e9, 2) if busy > fast else 0.0,
        "wait": round(wait / s, 2),
        "ginstr": round(instructions / s / 1e9, 1),
    }


def log(sensor: VisionSensor) -> None:
    """Until the sensor is stopped."""
    cpu, machine = cpuuse.counters(), {"heat": cpuuse.thermal(), "cores_allowed": cpuuse.allowed()}
    count, at, was = 0, time.monotonic(), cpu()
    while not sensor.stop_flag.wait(EVERY_S):
        now, got = time.monotonic(), cpu()
        count, said = _frames(sensor, count)
        said |= _machine(was, got, now - at)
        said |= {name: value for name, ask in machine.items() if (value := ask()) is not None}
        event(_LOG, logging.INFO, "ball_second", f"{said['frames']} ball frames in {now - at:.1f} s", **said)
        at, was = now, got
