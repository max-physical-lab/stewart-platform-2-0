"""The ball lag the real path balances with, read as data: each ball's default tilt lag (s), fitted once on its simulated machine by
`npm run lag` (host/session/balllag.py, which runs host/session/simtrial.py fit_lag at PROTOCOL) into the built assets (the ball lag JSON) and
recorded in the provenance JSON. ball_lag() reads it and steps no simulated machine. Pure: it loads no simulator (no MuJoCo, no coal),
so the real hub can judge it (source/assetsfresh.py lag_check)."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from core import paths
from hwc.motor.rate import HOST_HZ
from hw.ball import BALLS
from hwc.motor.emu.servo import load
from source import assetsfresh

OUT = paths.ASSETS / "ball_lag.json"
# fit_lag's arguments for the product: its own defaults (host/session/simtrial.py), named here so the terms can hold them (LAG_SEED = 0)
PROTOCOL = {"f": 4.0, "amp": 3.0, "settle": 0.5, "cycles": 4, "seed": 0, "rate": HOST_HZ}


def lag_terms() -> dict:
    """What the fit depends on besides the built files: the protocol, each ball's physics and the drive's numbers (source/provenance.py TERMS)."""
    return {"protocol": PROTOCOL, "balls": {name: asdict(BALLS[name]) for name in sorted(BALLS)}, "servo": load()[0]}


def ball_lag(ball: str, path: Path | None = None) -> float:
    """s: the ball's default tilt lag. RuntimeError, with the reason and the command that makes it, when the product is missing, stale,
    or has no entry for the ball: the real path refuses Balance with it (host/served/realtwin.py, host/session/modectx.py)."""
    lags = assetsfresh.lag_check(OUT if path is None else path)
    if ball not in lags:
        raise RuntimeError(f"no lag for {ball} in ball_lag.json: run `npm run lag`")
    return lags[ball]
