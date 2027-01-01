"""The ball lag product (`npm run lag`): `uv run python -m host.session.balllag` fits each ball's default tilt lag on its simulated machine
(host/session/simtrial.py fit_lag at host/machine/balllag.py PROTOCOL) and writes the built assets' ball lag JSON, recorded in the provenance
JSON (source/provenance.py). The real path reads it (host/machine/balllag.py ball_lag) and fits nothing."""

from __future__ import annotations

import json

from hwc.ops import durable
from hw.ball import BALLS
from host.machine.balllag import OUT, PROTOCOL, lag_terms
from host.machine.timing import FILES
from source import kept, provenance


def measure() -> dict:
    """{ball: tau (s)} for every ball in hw.ball.BALLS, each fitted on its own simulated machine."""
    from host.session.simtrial import fit_lag  # lazy: the simulator is loaded here and nowhere on the real path

    return {b: fit_lag(b, **PROTOCOL)["tau"] for b in sorted(BALLS)}


def signature() -> list:
    """What the fit's result is a function of: its terms, its input files, and its code (not a term of the judge's, but a deploy
    fits again when it moves: source/assetsfresh.py lag_code_moved)."""
    return [lag_terms(), provenance.digests(FILES), provenance.code(["host/session/balllag.py"])]


def build() -> None:
    lags = measure()
    durable.replace_file(
        OUT, json.dumps(lags, indent=1, sort_keys=True).encode() + b"\n", fullsync=False
    )  # a product: `npm run lag` regenerates it


def main() -> None:
    kept.make("ball_lag.json", [OUT], signature, build)
    provenance.record(
        "ball_lag.json", "host.session.balllag", "npm run lag", ["host/session/balllag.py"], FILES, lag_terms()
    )


if __name__ == "__main__":
    main()
