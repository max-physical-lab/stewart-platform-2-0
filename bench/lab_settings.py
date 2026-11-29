"""Operator settings of the single-motor lab: F5 command rate, read rate, reference lead (the measured golden values are the defaults)."""
import math

COMMAND_HZ, LAB_READ_HZ, LEAD_MS, FF_MS2 = 500.0, 500.0, 3.5, 0.0
MOVE_RPM, SPIN_RPM, SPIN_S, RPM_MAX = 3000, 60, 10.0, 3000  # motor-shaft RPM of a position move (F5 speed field) / of a constant-speed run (F6), run time s, protocol max
WORK_MA = 3000  # the working current of every drive: stored in each drive's flash, and put back at every scan if a drive reads otherwise
FRAME_BUDGET_HZ = 1005  # the drive serves one own-id frame per 0.995 ms tick: F5 + reads share it (bench.limits, 2026-11-14)


def _number(value, what):
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None, f"invalid {what}: not a number"
    return (x, "") if math.isfinite(x) else (None, f"invalid {what}: not a finite number")


WIRE_HZ = 4167  # 500 kbit/s: one 8-byte frame is 240 us on the wire


def apply(rig, what: str, value) -> str:
    x, why = _number(value, {"command_hz": "command rate (Hz)", "read_hz": "read rate (Hz)", "lead_ms": "lead (ms)", "ff_ms2": "acceleration feed-forward (ms²)"}[what])
    if x is None:
        return why
    if what in ("command_hz", "read_hz") and x <= 0:
        return f"invalid {what}: must be positive"
    with rig.osc.guard:
        if rig.osc.active:
            return "stop oscillation before changing this setting"
        setattr(rig, {"command_hz": "command_hz", "read_hz": "read_hz", "lead_ms": "lead_s", "ff_ms2": "ff_s2"}[what], x / 1e3 if what == "lead_ms" else x / 1e6 if what == "ff_ms2" else x)
    warn = []
    if rig.command_hz + rig.read_hz > FRAME_BUDGET_HZ:
        warn.append(f"F5 {rig.command_hz:g} + reads {rig.read_hz:g} exceed the drive's ~{FRAME_BUDGET_HZ} frames/s: reads will starve")
    if rig.command_hz > WIRE_HZ:
        warn.append(f"command rate exceeds the wire's {WIRE_HZ} frames/s: the bus saturates")
    if what == "lead_ms" and (x < 0 or x > 20):
        warn.append("lead outside the measured 0–20 ms range")
    return (f"continuous command rate {x:g} Hz" if what == "command_hz" else f"{what} = {x:g}") + "".join(f" · warning: {w}" for w in warn)


def set_speed(rig, what: str, value) -> str:
    """The shared speeds of the motor page: move_rpm (position mode), spin_rpm and spin_s (constant-speed mode). Motor-shaft RPM."""
    x, why = _number(value, what)
    if x is None:
        return why
    lo, hi = {"move_rpm": (1, RPM_MAX), "spin_rpm": (1, RPM_MAX), "spin_s": (0.5, 60.0)}[what]
    x = min(max(x, lo), hi)
    setattr(rig, what, x if what == "spin_s" else round(x))
    return f"{what} {getattr(rig, what):g}"
