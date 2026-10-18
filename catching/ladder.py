"""The oracle's ladder: drops from rest at heights up to 20 m, plate still vs the catch.

Impact speed with drag (catching/drop.py); each drop run as catching/oracle.py
catch() in both modes; plus four traced catches (0.1 and 1 m, both balls).

    uv run python -m catching.ladder [-o design/out/catching]   (felix: ~70 min single-process)
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from balance.ball import BALLS

from .drop import impact_speed
from .oracle import catch

LADDER = (0.01, 0.02, 0.04, 0.07, 0.1, 0.2, 0.3, 0.5, 0.7, 1.0, 1.5, 2.0, 3.0, 5.0, 10.0, 20.0)  # m drops
SHOW = ("ball", "mode", "h_m", "v_imp", "touches", "holds", "hop_mm", "land_v_rel", "first_peak_N", "settle",
        "follow_err_deg", "tripped", "error")


def v_of(h: float, ball: str) -> float:
    return float(1e3 * impact_speed([h], BALLS[ball])[0])


def sweep(heights_m=LADDER, balls=("golf", "pingpong")) -> list[dict]:
    out = []
    for ball in balls:
        for h in heights_m:
            v = v_of(h, ball)
            for mode in ("still", "catch"):
                try:
                    out.append({"h_m": h, **catch(mode, v, ball)})
                except (ValueError, RuntimeError) as err:
                    out.append({"h_m": h, "mode": mode, "ball": ball, "v_imp": v, "error": str(err)})
                print(json.dumps({k: out[-1].get(k) for k in SHOW}), flush=True)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("-o", "--out", default="design/out/catching")
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    traces = {f"{b}-{h:g}": catch("catch", v_of(h, b), b, trace=True)["trace"]
              for b in ("golf", "pingpong") for h in (0.1, 1.0)}
    (out / "oracle_traces.json").write_text(json.dumps(traces))
    (out / "oracle.json").write_text(json.dumps(sweep(), indent=1))


if __name__ == "__main__":
    main()
