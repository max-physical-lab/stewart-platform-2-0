"""What a balance trial must show to pass, and whether a run's loop kept time. The thresholds are the bring-up proposal, not yet confirmed:
this file is the one place the program reads them from."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypedDict

from host.cal.calfile import Check

BALL_MM = 20.0  # mm: the ball stays this near where it should rest (chosen: under one ball radius; not yet confirmed)
HOLD_S = 3.0  # s it stays there on end (REAL 2026-12-12: runs pushed by hand held 4.5 and 6.0 s between pushes, a stuck ball 0 s)


class Summary(TypedDict):
    """What `checks` reads: a trial's summary (host/safety/trialmeter.py Meter.summary)."""

    ended: str
    secs: float
    overrun: float
    lost: bool
    seen_frac: float
    lost_resets: int
    held_s: float


def _c(name: str, value: float | str | bool | None, limit: str, ok: object) -> Check:
    return Check(name, value, limit, bool(ok))


# The share of host ticks that started a whole period or more late (hwc/serve/machine/runner.py `overruns`). It is a regression detector, not a control bound: the loop
# tolerates far more (a late tick delays one command by its lateness, <= 15 ms in every REAL run against the firmware's 250 ms hold; the camera it acts on is itself
# 10.6 +- 1.8 ms late), and the cost is not the lever (the balance law's frame() p50 0.07-0.10 ms, p99 0.3-0.45 ms, pose() p99 0.12-0.17 ms of the 1.25 ms period,
# #606; the late ticks are the OS's wake and the lock the camera thread holds). So the ceiling is the healthy floor and its spread: four REAL runs on felix,
# 0.487, 0.458, 0.605, 0.586 % (mean 0.534, sd 0.072), mean + 3 sd = 0.75 %. The former 0.5 % (no derivation, 7bc8e4657) failed two of the four.
OVERRUN_MAX = 0.0075


# The emulator's ceiling is far lower: there the late ticks are a loaded computer's, and its tracking suffers long before the real machine's healthy
# floor. About 20 emulated sweeps of ~4800 ticks (2026-12-13): at or below 0.19 % they agreed with one another; at 0.33, 0.40, 0.58 and 0.85 % they
# read 30 to 130 % high (one at 0.40 % did not). The real machine's own healthy runs sit at 0.46-0.61 %, so it keeps OVERRUN_MAX.
EMU_LATE_MAX = 0.002


def loop_health(loop: Mapping[str, Any] | None, machine: object) -> dict[str, Any]:
    """`{"loop": ...}` to merge into a run's score (`tracking.loop`): how the host loop kept time while it ran, and whether the run's tracking
    numbers count (`valid`): the share of ticks late within the machine's ceiling (EMU_LATE_MAX, else OVERRUN_MAX). `valid` false:
    do not use them; true is not a proof, a load these counts do not show can still raise them (`load1` is kept beside them). `{}`: the run kept
    no loop counts."""
    if not loop or not loop.get("ticks") or "overruns" not in loop:  # (a tape from before the loop kept these)
        return {}
    # (`skipped`: the ticks never run that a recording from before the realtime daemon counted)
    share = (loop["overruns"] + (loop.get("skipped") or 0)) / loop["ticks"]
    ceiling = EMU_LATE_MAX if str(machine).startswith("emu") else OVERRUN_MAX
    ok = share <= ceiling
    why = (
        None
        if ok
        else f"{share * 100:.2f} % of the host's ticks ran late (more than {ceiling * 100:g} %): the computer was loaded. Only the tracking numbers are in doubt (they may read high; the run's checks and `ok` are judged on their own): for usable numbers, run it again under another name"
    )
    return {
        "loop": {
            **{k: loop.get(k) for k in ("ticks", "overruns", "max_ms", "load1")},
            "valid": ok,
            "why": why,
        }
    }


MIN_SECS = 10.0  # s: the shortest trial that counts (its checks read the second half of a trial this long)


def checks(s: Summary) -> list[Check]:
    """A trial's checks: ended done, at least MIN_SECS, no overrun, no lost reading, and the ball. It is judged by where the ball was
    seen, not by the plate, which stands off home by whatever tilt holds the ball (a base that is not level, friction), nor by the
    estimate, which runs off the plate while a hand hides the ball (#603). Seen in >= 80 % of the samples after the first sighting, no
    LOST reset after it, and in the second half held within BALL_MM of where it should rest for HOLD_S on end: a hand's push breaks the
    stretch, not the verdict; a ball not held never makes one."""
    return [
        _c("ended", s["ended"], "done", s["ended"] == "done"),
        _c("secs", s["secs"], f">= {MIN_SECS:g} s", s["secs"] >= MIN_SECS),
        _c(
            "overrun", round(s["overrun"] * 100, 4), f"<= {OVERRUN_MAX * 100:g} %", s["overrun"] <= OVERRUN_MAX
        ),  # (the value in the limit's own unit: a fraction beside "%" read as passing)
        _c("lost", s["lost"], "none", not s["lost"]),
        _c("seen after first sight", s["seen_frac"], ">= 0.80", s["seen_frac"] >= 0.8),
        _c("LOST resets after sight", s["lost_resets"], "0", s["lost_resets"] == 0),
        _c(
            "ball held, 2nd half only: the pass mark (report score.held_s, the whole trial)",
            s["held_s"],
            f">= {HOLD_S:g} s within {BALL_MM:g} mm, in the second half",
            s["held_s"] >= HOLD_S,
        ),
    ]
