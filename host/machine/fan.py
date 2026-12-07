"""The cooling fan behind the ESP32-C3 (firmware/esp32c3-link/src/fan.cpp, words in firmware/esp32c3-link/src/fanline.h): one line to it through the G474's AUX
tunnel (host/machine/realesp.py) and the state it answers. The fan is a MOSFET (LR7843, low side) on a 25 kHz PWM gate; it is no
safety device (nothing here looks at power, the lease is the page's own like any other non-motion verb).

History: the fan was driven by the G474 bridge image's `f <per-mille>` (removed with the bridge, commit 02a910e09; the gate was on PC7); its
measured run window is the one below (operator, 2026-11-14, commit 2937c4f0a: "Mapped 11-18 %"). The level of this verb is the page's 0-1
on that window, so a slider never sits where the fan does nothing: 0 is off, anything above is 11-18 % duty. The answer is the board's
(`pm` asked, `duty` on the pin now, `kick` while the start-up runs), never what was asked."""

from __future__ import annotations

import re
from collections.abc import Callable

WINDOW = (0.11, 0.18)  # the gate's duty at level 0+ and at level 1: the fan stops under 11 % and saturates near 18 %
WAIT = 0.3  # s an answer is listened for (the ESP's one-line answer is back within ~1 ms; a stream of imu lines ends it at `wait`)
ANSWER = re.compile(r"^fan pm=(\d+) duty=(\d+) kick=([01])$")
OLD = "the ESP32-C3's firmware has no fan command (flash firmware/esp32c3-link: esp flash)"


def pm_of(level: float) -> int:
    """The gate's duty per mille for a level 0-1: 0 is off, above it the measured window."""
    if not 0.0 <= level <= 1.0:
        raise ValueError(f"fan: level {level!r}: 0 <= level <= 1")
    return 0 if level == 0 else round(1000 * (WINDOW[0] + (WINDOW[1] - WINDOW[0]) * level))


def level_of(pm: int) -> float | None:
    """The level a duty per mille is (0 for off); None: outside the window (the board is somewhere this verb does not put it)."""
    if pm == 0:
        return 0.0
    lo, hi = (round(1000 * w) for w in WINDOW)
    return round((pm - lo) / (hi - lo), 3) if lo <= pm <= hi else None


def parse(lines: list[dict]) -> dict:
    """The board's state from the lines that came after ours: {pm, duty, applied, kick, level, line} (duty and applied are shares 0-1;
    `applied` is the pin now, `duty` the target). ValueError: an old firmware, or no answer."""
    for ln in lines:
        text = ln["text"]
        if m := ANSWER.match(text):
            pm, applied, kick = int(m[1]), int(m[2]), m[3] == "1"
            return {"pm": pm, "duty": pm / 1000, "applied": applied / 1000, "kick": kick, "level": level_of(pm), "line": text}
        if text.startswith("? fan"):
            raise ValueError(f"fan: {text}" if "<pm" in text else f"fan: {OLD}")
    raise ValueError("fan: the ESP32-C3 did not answer (no ESP on the link, or its firmware is not running)")


Esp = Callable[[str, float], dict]  # RealMachine.esp / AbsentMachine.esp: (line, wait) -> {sent, lines, lost}


def _ask(esp: Esp, line: str) -> dict:
    """One line to the board and its answer. A line that was already on the wire (the tail of an IMU stream, a stale `ok`) can end the listening
    before the answer: the board is alive then, and both verbs are idempotent, so one more ask is safe."""
    got = esp(line, WAIT)["lines"]
    try:
        return parse(got)
    except ValueError as e:
        if not got or "did not answer" not in str(e):
            raise
    return parse(esp(line, WAIT)["lines"])


def get(esp: Esp) -> dict:
    """The fan's state, as the board says it."""
    return _ask(esp, "fan")


def set_level(esp: Esp, level: float) -> dict:
    """The fan to `level` (0 off, 1 the top of its window), and the state the board answers."""
    return _ask(esp, f"fan {pm_of(level)}")
