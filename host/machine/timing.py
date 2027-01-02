"""The terms the F5 delivery measurement depends on, as data: timing() is what delivery JSON stores and what the judge
(source/assetsfresh.py delivery_check) compares with the live model. Pure: it loads no simulator (no MuJoCo, no coal), so the
real hub can judge a measurement. host/session/delivery.py measures and documents what the constants mean."""

from __future__ import annotations

from pathlib import Path

from core import paths
from hwc.motor import usb
from host.base.machines import const
from host.machine.machine import FW_TICK
from hwc.motor.emu.clocks import DRIFT, XTAL
from hwc.motor.fwcfg import CORE
from hwc.motor.rate import HOST_HZ
from hwc.motor.emu import can, drive
from hwc.motor.emu.drive import DRIVE_TICK
from hw.supply import BUSES, MACHINE_VDC
from hwc.motor.emu.servo import SERVO_JSON, load
from source import assetsfresh, provenance
from source.terms import MACRO_DEFAULT, MULTIRATE_DEFAULTS
from twin import materials

OUT = paths.delivery_json()
RATE_INT = round(HOST_HZ)  # the host's tick (hwc/motor/rate.py), integral as delivery JSON has always had it
PHASES = 16
SEEDS = (1, 2, 3)  # the drives' clock draws (machine_clocks); the live tests hold out 4
SECONDS = 2.5
SKIP = 0.5  # s: the start (the host's first move from rest)
REST_HOLD_S = 2.0  # s held at rest after the boot before the sweep: each drive's tick fit locks first, as a machine enabled before it moves
F5_RPM = const("F5_RPM")  # the F5 speed field the G474 sends (machine.h)
WINDOW = 200  # plant steps (20 ms)
BUILT = (
    "stewart.xml",
    "rig.json",
)  # the built files the terms read, by name under web/assets (timing(assets) reads them there)
FILES = (paths.ASSETS / "stewart.xml", paths.rig_json(), SERVO_JSON, materials.PATH)  # the plant's
# (the first two generated: bit for bit; the last two in git: their data, not their notes)
# The G474's code: the core (fw_cfg.h, the drive and bus model's C copy) and the port (hal/: hal_core.c turns each frame's SOF into the
# reply's end time on the real board, hal_can.c sets the bit timing). C has no import closure to walk, so the whole of both
# directories: a hand list is what drifted (the port's hal_core.c and hal_can.c were missing and edited without a stamp change).
# Read where hwc is installed, never through firmware/g474's links: a checkout without them read fewer files and called a fresh measurement stale.
FIRMWARE = tuple(sorted({*CORE.glob("*.[ch]"), *(CORE.parent / "hal").glob("*.[ch]")}))
# The Python code the measurement runs: every repo module host/session/delivery.py imports, transitively (closure.imports: 127 files).
# Its code is not a term: any edit in that closure (provenance, the space search, the plant) staled the measurement, 81 commits from
# 12-01 to 12-03, each an hour's remeasure on felix, though none changed what it measures. VERSION is the code's term instead, as
# SEARCH is the motion space's (space/space.py): tests/test_delivery_version.py pins (VERSION, what one seed and phase of it reads), so an edit
# that moves the numbers fails there until its author bumps VERSION (remeasure) or pins the new ones (#742).
DELIVERY = "host/session/delivery.py"
VERSION = 1


def timing(assets: Path | None = None) -> dict:
    """The model terms the measurement reads: a change makes the stored measurement stale. `assets`: the built assets the terms are read
    from (default: this checkout's). The judge passes a peer's copy here, so a copy is judged by its own stewart and rig."""
    a = paths.ASSETS if assets is None else Path(assets)
    p, _ = load()
    return {
        "rate": RATE_INT,
        "rest": REST_HOLD_S,
        "firmware": sorted(provenance.code_token(f) for f in FIRMWARE),
        "latency": list(usb.LATENCY),
        "tick_jitter": usb.TICK_JITTER,
        "fw_tick": FW_TICK,
        "xtal": XTAL,
        "drive_tick": DRIVE_TICK,
        "drift": DRIFT,
        "can": [can.CAN_BIT_RATE, [list(x) for x in BUSES]],
        "can_jitter": list(drive.REPLY_LATE),
        "drive": [drive.SERVICE, drive.BENCH_SERVE, drive.RX_DEPTH, drive.WRITE],
        "version": VERSION,
        "protocol": [PHASES, list(SEEDS), SECONDS, SKIP, F5_RPM, WINDOW],
        "servo": {k: p[k] for k in sorted(p)},
        "vdc": MACHINE_VDC,
        "files": {f"web/assets/{n}": (provenance.content if n == "rig.json" else provenance.sha)(a / n) for n in BUILT}
        | provenance.digests([materials.PATH])
        | {"hwc/motor/emu/servo.json": provenance.content(SERVO_JSON)},  # (a name the same in every environment)
        "plant": {"macro": MACRO_DEFAULT, **MULTIRATE_DEFAULTS},
    }


def spread(path: Path = OUT) -> float:
    """s: the measured band beyond the even step; refuses a missing or stale measurement (source/assetsfresh.py)."""
    return assetsfresh.delivery_check(path)


def check_rate(rate: float) -> None:
    """The host's tick must be the one the delivery was measured at: its chatter budget (host/rules/plan.py) rests on
    it, so any other rate has no machine (the rigid model, mech.sim --rigid, takes any)."""
    if rate != RATE_INT:
        raise ValueError(
            f"host rate {rate} Hz: the delivery was measured at {RATE_INT} Hz only (web/assets/delivery.json): rerun `uv run python -m host.session.delivery` at the new rate first"
        )
