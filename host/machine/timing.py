"""The terms the F5 delivery measurement depends on, as data: timing() is what delivery JSON stores and what the judge
(source/assetsfresh.py delivery_check) compares with the live model. Pure: it loads no simulator (no MuJoCo, no coal), so the
real hub can judge a measurement. host/session/delivery.py measures and documents what the constants mean."""

from __future__ import annotations

from functools import cache
from pathlib import Path

from core import paths
from host.link import usb
from host.link.fwcfg import const
from host.machine.machine import DRIFT, FW_TICK, XTAL
from host.base.rate import HOST_HZ
from hw import can, drive
from hw.drive import DRIVE_TICK
from hw.servo import MACHINE_VDC, load
from source import assetsfresh, closure, provenance
from source.terms import MACRO_DEFAULT, MULTIRATE_DEFAULTS
from twin import materials

OUT = paths.delivery_json()
RATE_INT = round(HOST_HZ)  # the host's tick (host/base/rate.py), integral as delivery JSON has always had it
PHASES = 16
SEEDS = (1, 2, 3)  # the drives' clock draws (machine_clocks); the live tests hold out 4
SECONDS = 2.5
SKIP = 0.5  # s: the start (the host's first move from rest)
REST = 2.0  # s held at rest after the boot before the sweep: each drive's tick fit locks first, as a machine enabled before it moves
F5_RPM = const("F5_RPM")  # the F5 speed field the G474 sends (fw_cfg.h)
WINDOW = 200  # plant steps (20 ms)
BUILT = ("stewart.xml", "rig.json", "servo.json")  # the built files the terms read, by name under web/assets (timing(assets) reads them there)
FILES = (paths.ASSETS / "stewart.xml", paths.rig_json(), paths.ASSETS / "servo.json", materials.PATH)  # the plant's
# (generated: bit for bit; materials.json, the last, written by hand: its data, not its note)
# The G474's code: the core (fw_cfg.h, the drive and bus model's C copy) and the port (src/: hal_core.c turns each frame's SOF into the
# reply's end time on the real board, hal_can.c sets the bit timing). C has no import closure to walk, so the whole of both
# directories: a hand list is what drifted (the port's hal_core.c and hal_can.c were missing and edited without a stamp change).
FIRMWARE = tuple(sorted({*(paths.FW_G474 / "core").glob("*.[ch]"), *(paths.FW_G474 / "src").glob("*.[ch]")}))
# The Python code the measurement runs: every repo module host/session/delivery.py imports, transitively (closure.imports), so the
# stamp moves exactly when one of them changes what it does. The runtime gate reads only this stamp (assetsfresh.delivery_check).
DELIVERY = "host/session/delivery.py"


@cache
def _code_of(rel: str, mtime_ns: int, size: int) -> str:  # (mtime, size: the cache key that follows an edit, as provenance._sha)
    return closure.code_fingerprint([rel])  # comments, docstrings and annotations out: a reworded comment stales nothing


def _code_terms() -> dict:
    """{repo module: its code's fingerprint} over the measurement's import closure."""
    out = {}
    for rel in sorted(closure.imports([DELIVERY])):
        st = (closure.ROOT / rel).stat()
        out[rel] = _code_of(rel, st.st_mtime_ns, st.st_size)
    return out


def timing(assets: Path | None = None) -> dict:
    """The model terms the measurement reads: a change makes the stored measurement stale. `assets`: the built assets the terms are read
    from (default: this checkout's). The judge passes a peer's copy here, so a copy is judged by its own servo, stewart and rig."""
    a = paths.ASSETS if assets is None else Path(assets)
    p, _ = load(a / "servo.json")
    return {
        "rate": RATE_INT,
        "rest": REST,
        "firmware": provenance.digests(FIRMWARE),
        "latency": list(usb.LATENCY),
        "tick_jitter": usb.TICK_JITTER,
        "fw_tick": FW_TICK,
        "xtal": XTAL,
        "drive_tick": DRIVE_TICK,
        "drift": DRIFT,
        "can": [can.CAN_BIT_RATE, [list(x) for x in can.BUSES]],
        "can_jitter": list(drive.REPLY_LATE),
        "drive": [drive.SERVICE, drive.BENCH_SERVE, drive.RX_DEPTH, drive.WRITE],
        "code": _code_terms(),
        "protocol": [PHASES, list(SEEDS), SECONDS, SKIP, F5_RPM, WINDOW],
        "servo": {k: p[k] for k in sorted(p)},
        "vdc": MACHINE_VDC,
        "files": {f"web/assets/{n}": provenance.sha(a / n) for n in BUILT} | provenance.digests(FILES[-1:]),
        "plant": {"macro": MACRO_DEFAULT, **MULTIRATE_DEFAULTS},
    }


def spread(path: Path = OUT) -> float:
    """s: the measured band beyond the even step; refuses a missing or stale measurement (source/assetsfresh.py)."""
    return assetsfresh.delivery_check(path)


def check_rate(rate: float) -> None:
    """The host's tick must be the one the delivery was measured at: its chatter budget (host/rules/plan.py) rests on
    it, so any other rate has no machine (the rigid model, mech.sim --rigid, takes any)."""
    if rate != RATE_INT:
        raise ValueError(f"host rate {rate} Hz: the delivery was measured at {RATE_INT} Hz only (web/assets/delivery.json): rerun `uv run python -m host.session.delivery` at the new rate first")
