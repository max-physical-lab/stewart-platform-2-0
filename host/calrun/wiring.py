"""The wiring check (`cal wiring`): "I touched the wiring, is everything OK?", with no motion.

`check` reads the machine's STATUS and HEALTH over a short window (the link's own reads; nothing is commanded, nothing is written) and
returns one line per fact: {name, ok, warn, value, expect, wire}. A failing line names the likely wire (the bus, the drive's ID and leg,
the pins from firmware/g474/include/board.h). It runs the same on the simulated machine (host/emu/cmachine.py), the emulator behind its
pty and the real link, since it only uses the Machine protocol (host/machine/machine.py).

What it cannot see: two drives whose IDs are swapped, when the calibration holds no landing pose to compare the cranks with (a swap moves
each crank only by the difference of the two legs' landing angles, and the drives answer with their own IDs, so the bus is silent about
it). That is the motion tier's job (legmap), not this check's; the line for it says so and passes with a warning.
"""

from __future__ import annotations

import math

import numpy as np

from host.cal.bringup_steps import H5_PASS
from host.calrun.canpoll import STILL_DEG
from host.link.fwcfg import const, drive_can_buses
from host.link.calmodel import TURN_DEG
from host.link.wiremsg import AUX_NEVER, N

WINDOW_S = 1.0  # s the check reads over (the no-motion test: a machine at rest shows no encoder change beyond STILL_DEG)
POLLS = 10  # reads over the window: one HEALTH frame (10 Hz) is seen by at least one of them
READ_FRESH = const("READ_FRESH")  # s: a read older than this is not where the leg is (fw_cfg.h)
# HEALTH's per-leg unanswered counts that must not grow in a clean window. Not gated: skips and slips (a healthy sim grows slips 1-4 a s; a
# bus fault makes a healthy leg skip a slot): they are timing, and the fault they point at shows as misses and giveups.
COUNTERS = ("misses", "giveups")


def line(name: str, ok: bool, value, expect: str, wire: str = "", warn: bool = False, checked: bool = True) -> dict:
    """`checked` False: the line did not test what it names (no landing reference, drives not off): it passes as a warning, and the
    verdict says the check is incomplete (complete)."""
    return {"name": name, "ok": bool(ok), "warn": bool(warn), "checked": bool(checked), "value": value, "expect": expect, "wire": wire}


def buses() -> list[dict]:
    """The drive buses in the core's order (bus 0 = list position 0): the FDCAN instance and its pins, read from board.h."""
    rows = drive_can_buses()
    per = N // len(rows)
    return [{"bus": b, "inst": inst, "pins": f"{rx} rx, {tx} tx", "ids": (b * per + 1, b * per + per)} for b, (inst, rx, tx) in enumerate(rows)]


def _bus_label(b: dict) -> str:
    return f"{b['inst']} ({b['pins']}, IDs {b['ids'][0]}–{b['ids'][1]})"


def _bus_of(buses: list[dict], drive_id: int) -> dict:
    return next(b for b in buses if b["ids"][0] <= drive_id <= b["ids"][1])


def _sample(machine, wait, seconds: float, polls: int) -> tuple[list, list]:
    """(STATUS samples, HEALTH frames that arrived in the window). Each sample: (Status, StatusMsg). HEALTH is read at every poll, so the
    firmware's bounded TX buffer never fills between two reads (host/emu/cmachine.py health)."""
    samples, frames = [], []
    seen = machine.health()
    last = seen[-1] if seen else None  # (frames before the window are not the window's)
    for k in range(polls + 1):
        samples.append((machine.status(), machine.msg))
        now = machine.health()
        if last is None:
            frames += now
        else:
            idx = next((i for i, x in enumerate(now) if x is last), -1)
            frames += now[idx + 1 :]
        if now:
            last = now[-1]
        if k < polls:
            wait(seconds / polls)
    return samples, frames


def _status_lines(samples: list, calib) -> tuple[list[dict], np.ndarray]:
    """The link's STATUS facts: reads advancing, the firmware hash, the CONFIG crc, the fault, the encoders still. -> (lines, advanced)."""
    st1, msg1 = samples[-1]
    ts = np.array([st.t for st, _ in samples], float)  # (polls+1, N): each drive's last read time (G474 s)
    qs = np.array([st.q for st, _ in samples], float)
    # read advancing in the window's second half: a read still in flight from before the window (a drive just muted answers once more,
    # as its request left) is not a live drive
    late = ts[len(ts) // 2 :]
    advanced = np.array([bool(np.isfinite(late[:, i]).any() and np.nanmax(late[:, i]) > np.nanmin(late[:, i])) for i in range(N)])
    lines = [
        line(
            "STATUS advancing",
            bool(advanced.any()),
            int(advanced.sum()),
            f"{N} drives' reads move",
            "" if bool(advanced.any()) else "the G474 is not sending STATUS: its USB cable, or it reset (see fw log)",
        )
    ]
    fw = calib.expected_fw
    if fw is None:
        lines.append(line("firmware hash", True, hex(msg1.fw), "not pinned (meta.fw): logged only", warn=True))
    else:
        lines.append(
            line(
                "firmware hash",
                msg1.fw == fw,
                hex(msg1.fw),
                hex(fw),
                "the G474 runs another build than the calibration was made with: flash the matching build, or re-make the calibration",
            )
        )
    want = calib.config().crc
    lines.append(
        line(
            "CONFIG crc",
            msg1.cfg == want,
            hex(msg1.cfg),
            hex(want),
            "the file's legmap, sign, turns or current_ma differ from what the G474 holds: reconnect (a CONFIG is sent at connect); a re-zero that moved the turns changes it too",
        )
    )
    lines.append(line("fault", st1.fault is None, st1.fault or "none", "none", "the fault text names the wire (see fw log)" if st1.fault else ""))
    moved = float(np.nanmax(np.abs(qs - qs[0]))) if len(qs) else 0.0
    lines.append(
        line(
            "encoders still",
            moved <= math.radians(STILL_DEG),
            f"{math.degrees(moved):.3f} deg",
            f"<= {STILL_DEG} deg",
            "a leg moved during the check: a drive follows a target that is not its own (a swapped ID, a drive on the wrong leg) or the plate is being moved; the check is for a machine at rest",
        )
    )
    return lines, advanced


def _silent_lines(advanced: np.ndarray, buses: list[dict], ids: list[int]) -> tuple[list[dict], dict]:
    """A bus whose drives are all silent is one line (its cable, transceiver or supply). -> (lines, {leg: silent | None}), None = covered."""
    silent: dict = {i: not bool(advanced[i]) for i in range(N)}
    lines = []
    for b in buses:
        legs = [i for i in range(N) if b["ids"][0] <= ids[i] <= b["ids"][1]]
        if legs and all(silent[i] for i in legs):
            lines.append(
                line(
                    f"{_bus_label(b)} drives",
                    False,
                    f"{len(legs)} of {len(legs)} silent",
                    "every drive on the bus answers",
                    f"{b['inst']}: all {len(legs)} drives silent: that bus's cable, its transceiver (VP230) or its supply",
                )
            )
            for i in legs:
                silent[i] = None
    return lines, silent


def _drive_line(i: int, drive_id: int, bus: dict, silent, msg, frames: list, tripped: set[int], seconds: float) -> dict:
    """One drive's line: silent, its q not valid, tripped, or unanswered requests in the window (misses, giveups)."""
    problems = []
    if silent:
        problems.append(f"silent: no encoder read in {seconds:g} s")
    if not (msg.qok >> i) & 1:
        problems.append("its q is not valid (STATUS.qok)")
    if i in tripped:
        problems.append("tripped (its drive's protection)")
    if frames:
        grown = {k: float(getattr(frames[-1][1], k)[i] - getattr(frames[0][1], k)[i]) for k in COUNTERS}  # (HEALTH's counts are per leg)
        bad = {k: v for k, v in grown.items() if v > 0}
        if bad:
            problems.append("unanswered: " + ", ".join(f"{k} +{v:g}" for k, v in bad.items()))
    wire = f"{_bus_label(bus)}: its CAN pigtail or its ID setting" if problems else ""
    if i in tripped:
        wire = "the drive's own protection: check its load and its wire; clear it on the page"
    value = "; ".join(problems) if problems else "reads moving, no unanswered requests"
    return line(f"ID {drive_id} (leg {i})", not problems, value, "reads moving, qok set, no unanswered requests", wire)


def _bus_error_lines(buses: list[dict], frames: list) -> list[dict]:
    """Each bus's TEC and REC over the window (the worst seen): zero, or the line says which wire it is."""
    if not frames:
        return [line("bus error counters", True, "no HEALTH frame in the window", "TEC = REC = 0", warn=True)]
    lines = []
    for b in buses:
        k = b["bus"]
        tec = max(m.tec[k] for _, m in frames)
        rec = max(m.rec[k] for _, m in frames)
        name = f"{_bus_label(b)} errors"
        if tec == 0 and rec == 0:
            lines.append(line(name, True, "TEC 0 REC 0", "TEC = REC = 0"))
        elif rec == 0:
            lines.append(line(name, False, f"TEC {tec} REC {rec}", "TEC = REC = 0", "no ACK on the bus: loose CANH/CANL, a missing 120 Ω, or every drive off"))
        else:
            lines.append(
                line(name, False, f"TEC {tec} REC {rec}", "TEC = REC = 0", "bad frames on the bus: noise, a stub too long, or a drive at another bit rate")
            )
    return lines


ESP_FRESH_MS = 1000  # the ESP32-C3 sends a line every 20 ms (firmware/esp32c3-link): silent for a second is not linked


def esp_line(frames: list) -> dict:
    """The ESP32-C3 link on USART3 (HEALTH aux, firmware/g474/core/fw_aux.h). Optional hardware: a warning, never a failure."""
    name, expect = "ESP link (USART3)", f"a good line within {ESP_FRESH_MS} ms"
    aux = [(t, m.aux) for t, m in frames if m.aux is not None]
    if not aux:
        why = "no HEALTH frame in the window" if not frames else "this firmware has no ESP link (HEALTH without the aux tail)"
        return line(name, True, why, expect, warn=True)
    (t0, a0), (t1, a1) = aux[0], aux[-1]
    _, good, bad, uart_err, gaps, last_seq, age_ms = a1
    rate = (good - a0[1]) / (t1 - t0) if t1 > t0 else None
    value = f"good {good}" + (f" ({rate:.0f}/s)" if rate is not None else "") + f", bad {bad}, uart errors {uart_err}, missed {gaps}, last seq {last_seq}"
    if age_ms == AUX_NEVER:
        return line(name, True, "nothing heard since boot", expect, "ESP GPIO10 (TX) to G474 B11 (RX), a common GND, the ESP powered", warn=True)
    if age_ms > ESP_FRESH_MS:
        return line(name, True, f"silent {age_ms / 1000:.1f} s; {value}", expect, "the ESP reset or lost power, or its TX wire came loose", warn=True)
    return line(name, True, value, expect)


def landing_of(doc: dict) -> dict | None:
    """The rest pose the bring-up recorded (the calibration file's `homing` section, host/link/calmodel.py: host q in deg, and its spread), or None while the section lacks it."""
    h = doc.get("homing") or {}
    if "landing_deg" not in h:
        return None
    return {"deg": [float(x) for x in h["landing_deg"]], "spread": float(h.get("landing_spread_deg", 0.0))}


def qs_of(samples: list) -> np.ndarray:
    return np.array([st.q for st, _ in samples], float)


def wrapped_deg(d: float) -> float:
    """The distance d (deg) modulo one crank turn, to the nearest: a leg whose turns count differs from the landing's by k shows 0."""
    return abs((d + TURN_DEG / 2) % TURN_DEG - TURN_DEG / 2)


def landing_lines(landing: dict | None, st, buses: list[dict], ids: list[int], qs: np.ndarray) -> list[dict]:
    """Each leg's crank against the recorded landing, with the drives off and still, modulo one crank turn (wrapped_deg: the CONFIG's turns
    count is not part of the landing, and a later rezero moves it). A leg off its landing by more than the tolerance
    (max of H5_PASS, the owner's bound on a repeatable landing, and twice the recorded spread) names its ID: two drives swapped (their
    magnets' zeros differ, a residue mod one turn) or a plate not on its blocks. The motion tier is what tells which. No section: one warning."""
    if landing is None:
        return [
            line(
                "rest pose vs landing",
                True,
                "not checked",
                "the calibration's homing.landing_deg",
                "the calibration holds no landing reference: a swap of two drives is not seen here, the motion tier (legmap) is",
                warn=True,
                checked=False,
            )
        ]
    if st.state != "off":
        return [
            line(
                "rest pose vs landing",
                True,
                f"not checked: {st.state}",
                "the drives off",
                "the landing is compared with the drives off",
                warn=True,
                checked=False,
            )
        ]
    tol = max(H5_PASS, 2 * landing["spread"])
    q = np.degrees(qs[-1])
    out = []
    for i in range(N):
        d = wrapped_deg(float(q[i]) - landing["deg"][i])
        bus = _bus_of(buses, ids[i])
        out.append(
            line(
                f"ID {ids[i]} (leg {i}) at landing",
                d <= tol,
                f"{d:.2f} deg off (tol {tol:.2f})",
                f"within {tol:.2f} deg",
                f"two drives swapped on {bus['inst']} (their magnets' zeros differ), or the plate is not on its blocks; the motion tier proves which"
                if d > tol
                else "",
            )
        )
    return out


def check(machine, calib, wait, seconds: float = WINDOW_S, polls: int = POLLS, landing: dict | None = None) -> list[dict]:
    """The wiring lines of `machine` against `calib` (the calibration the host would send: its legmap, sign, turns, current, and the
    firmware hash it pins). `wait(dt)` lets time pass (the clock's sleep, or the simulation's advance). `landing`: landing_of(the file), the
    rest pose the cranks are compared with when the drives are off. Writes nothing."""
    if machine.lost is not None:
        return [line("link up", False, machine.lost, "the link is up", "the USB cable, or the host process that holds the pipe")]
    if not machine.has_firmware:
        return [line("link up", False, "no G474 answers", "a G474 answers", "the USB cable or the board's power")]
    samples, frames = _sample(machine, wait, seconds, polls)
    st1, msg1 = samples[-1]
    lines, advanced = _status_lines(samples, calib)
    bus_rows, ids = buses(), list(calib.legmap)
    silent_lines, silent = _silent_lines(advanced, bus_rows, ids)
    lines += silent_lines
    tripped = {i for i, d in enumerate(st1.drives) if d == "tripped"}
    for i in range(N):
        if silent[i] is not None:
            lines.append(_drive_line(i, ids[i], _bus_of(bus_rows, ids[i]), silent[i], msg1, frames, tripped, seconds))
    lines += _bus_error_lines(bus_rows, frames)
    lines.append(esp_line(frames))
    lines += landing_lines(landing, st1, bus_rows, ids, qs_of(samples))
    return lines


# The lines the motion tier (ident/wiring_motion.py) resolves: a landing line ("ID k (leg i) at landing") that fails while its drive's own
# line passes (a swap: the drive answers, from the wrong leg; or a plate off its blocks), and the encoders' stillness: the camera decides which. A failing line of any other name is a fact that
# makes a move unsafe or meaningless, so the motion tier refuses (one owner: this module; the motion tier imports it).
LANDING_SUFFIX = " at landing"
RESOLVED_BY_MOTION = ("encoders still",)


def resolved_by_motion(name: str) -> bool:
    return name in RESOLVED_BY_MOTION or name.endswith(LANDING_SUFFIX)


def passed(lines: list[dict]) -> bool:
    """Every line passes (warnings pass)."""
    return all(x["ok"] for x in lines)


def complete(lines: list[dict]) -> bool:
    """Every line tested what it names: False while a line is unchecked (a passing warning that is not a verdict, e.g. no landing)."""
    return all(x.get("checked", True) for x in lines)
