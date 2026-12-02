"""The terms the F5 delivery measurement depends on, as data: timing() is what delivery.json stores and what the judge
(source/assetsfresh.py delivery_check) compares with the live model. Pure: it loads no simulator (no MuJoCo, no coal), so the
real hub can judge a measurement. host/session/delivery.py measures and documents what the constants mean."""

from __future__ import annotations

from pathlib import Path

from core import paths
from host.link import usb
from host.link.fwcfg import const
from host.machine.machine import DRIFT, FW_TICK, XTAL
from host.base.rate import HOST_HZ
from hw import can, drive
from hw.drive import DRIVE_TICK
from hw.servo import MACHINE_VDC, load
from source.terms import MACRO_DEFAULT, MULTIRATE_DEFAULTS
from source import assetsfresh, provenance
from twin import materials

OUT = paths.delivery_json()
RATE_INT = round(HOST_HZ)  # the host's tick (host/base/rate.py), integral as delivery.json has always had it
PHASES = 16
SEEDS = (1, 2, 3)  # the drives' clock draws (machine_clocks); the live tests hold out 4
SECONDS = 2.5
SKIP = 0.5  # s: the start (the host's first move from rest)
REST = 2.0  # s held at rest after the boot before the sweep: each drive's tick fit locks first, as a machine enabled before it moves
F5_RPM = const("F5_RPM")  # the F5 speed field the G474 sends (fw_cfg.h)
WINDOW = 200  # plant steps (20 ms)
FILES = (paths.ASSETS / "stewart.xml", paths.rig_json(), paths.ASSETS / "servo.json", materials.PATH)  # the plant's
# (generated: bit for bit; materials.json, the last, written by hand: its data, not its note)
FIRMWARE = tuple(sorted((paths.FW_G474 / "core").glob("*.[ch]")))  # the G474's code, every line of it but its comments: its delivery
EMU = paths.ROOT / "host" / "emu"
# the drive's model and the emulator's bus wiring: the runtime gate (assetsfresh.delivery_check) reads only this stamp, so an edit to
# either makes delivery.json stale (world.py delivers and marks the frames; lib.py and applib.py bind the core they run on)
DRIVE_CODE = (Path(drive.__file__),)
BUS_CODE = (EMU / "world.py", EMU / "lib.py", EMU / "applib.py")


def timing() -> dict:
    """The model terms the measurement reads: a change makes the stored measurement stale."""
    p, _ = load()
    return {"rate": RATE_INT, "rest": REST, "firmware": provenance.digests(FIRMWARE), "latency": list(usb.LATENCY),
            "tick_jitter": usb.TICK_JITTER, "fw_tick": FW_TICK, "xtal": XTAL, "drive_tick": DRIVE_TICK, "drift": DRIFT,
            "can": [can.CAN_BIT_RATE, [list(x) for x in can.BUSES], provenance.digests([Path(can.__file__)])], "can_jitter": list(drive.REPLY_LATE),
            "drive": [drive.SERVICE, drive.BENCH_SERVE, drive.RX_DEPTH, drive.WRITE], "drive_code": provenance.digests(DRIVE_CODE),
            "bus_code": provenance.digests(BUS_CODE),
            "protocol": [PHASES, list(SEEDS), SECONDS, SKIP, F5_RPM, WINDOW],
            "servo": {k: p[k] for k in sorted(p)}, "vdc": MACHINE_VDC,
            "files": provenance.digests(FILES[:-1], raw=True) | provenance.digests(FILES[-1:]),
            "plant": {"macro": MACRO_DEFAULT, **MULTIRATE_DEFAULTS}}


def spread(path: Path = OUT) -> float:
    """s: the measured band beyond the even step; refuses a missing or stale measurement (source/assetsfresh.py)."""
    return assetsfresh.delivery_check(path)


def check_rate(rate: float) -> None:
    """The host's tick must be the one the delivery was measured at: its chatter budget (host/rules/plan.py) rests on
    it, so any other rate has no machine (the rigid model, mech.sim --rigid, takes any)."""
    if rate != RATE_INT:
        raise ValueError(f"host rate {rate} Hz: the delivery was measured at {RATE_INT} Hz only "
                         f"(web/assets/delivery.json): rerun `uv run python -m host.session.delivery` at the new rate first")


