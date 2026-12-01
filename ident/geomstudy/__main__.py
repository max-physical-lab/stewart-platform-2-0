"""uv run python -m ident.geomstudy <steps…> [--data DIR] [--jobs N] [--max-nfev N] [--only A,B]: the steps and what each writes are in the package."""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from . import DATA, DOC, HEAVY, LIGHT
from . import data as D


def run() -> None:
    ap = argparse.ArgumentParser(description="The geometric identification study's experiments (ident/geomstudy).")
    ap.add_argument("steps", nargs="+", choices=(*HEAVY, *LIGHT))
    ap.add_argument("--data", type=Path, default=DATA)
    ap.add_argument("--jobs", type=int, default=3, help="variants' fits at a time")
    ap.add_argument("--max-nfev", type=int, default=300)
    ap.add_argument("--only", help="variants: these names only (comma-separated)")
    a = ap.parse_args()
    from . import experiments as X  # lazy: defers numba/scipy

    for step in [s for s in (*HEAVY, *LIGHT) if s in a.steps]:  # (in dependency order: rep and the plots read main)
        t0 = time.time()
        if step == "main":
            D.write("main", X.main(a.data, a.max_nfev), a.data)
        elif step == "anchor":
            from .anchor import anchor  # lazy: defers numba/scipy

            D.write("anchor", anchor(a.data), a.data)
        elif step == "jumps":
            from .jumps import jumps  # lazy: defers numba/scipy

            D.write("jumps", jumps(a.data), a.data)
        elif step == "variants":
            X.variants(a.data, a.jobs, a.max_nfev, only=None if a.only is None else a.only.split(","))
        elif step == "load":
            D.write("load", X.load(a.data), a.data)
        elif step == "rep":
            D.write("rep", X.rep(a.data), a.data)
        elif step == "pilot":
            D.write("pilot", X.pilot(a.data, a.max_nfev), a.data)
        elif step == "plots":
            from .plots import draw  # lazy: defers numba/scipy

            draw(D.read("main", a.data), a.data / "plots", D.read("jumps", a.data))
        elif step == "summary":
            from .summary import render  # lazy: defers numba/scipy

            print(render(a.data))
            continue
        elif step == "doc":
            from .summary import parts, synced  # lazy: defers numba/scipy

            DOC.write_text(synced(DOC.read_text(), parts(a.data)))
        print(f"geomstudy: {step} in {time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    run()
