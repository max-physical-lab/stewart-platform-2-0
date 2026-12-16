"""`python -m evals.agentbench.probe`: how far a sweep can be pushed before the plate stops tracking it, on one emulated hub (what a v2 limit-finding task is calibrated against).

Prints one JSON line: every recorded run's tracking error (`track_mm`) and how it ended, for each amplitude and top frequency asked. A hard time limit (`--limit-s`) ends it, stopping the hub."""

from __future__ import annotations

import argparse
import json
import os
import re
import signal

from .hub import Hub, Reads


def play(hub: Reads, gen: str, params: dict, name: str) -> dict:
    """One generated routine compiled, saved and played once; the plate is at home first. The CLI's closing document of the run."""
    got = hub.cli("routines", "compile", gen, "--params", json.dumps(params))
    saved = hub.cli("routines", "save", name, "--compiled", str((got.get("result") or {}).get("id")))
    twin = re.search(r"already saved as '([^']+)'", str((saved.get("error") or {}).get("message")))
    name = (
        (saved.get("result") or {}).get("name") or (twin.group(1) if twin else name)
    )  # (a host that saves by content says the existing name; an older one refuses and names it: an agent that saved this routine first already holds it under its own name)
    hub.cli("power", "enable")
    hub.cli("move", "--target", "home")
    return hub.cli("run", "--routine", name)


def sweep_params(axis: str, amp: float, f1: float, secs: float = 6.0) -> dict:
    return {
        "components": [{"axis": axis, "amp": amp, "f0": 0.1, "f1": f1, "law": "linear", "phase": 0.0}],
        "secs": secs,
    }


def sweep_run(hub: Reads, axis: str, amp: float, f1: float, secs: float = 6.0) -> dict:
    """One saved sweep routine played once; the plate is brought home before and after. The CLI's closing document of the run."""
    return play(
        hub,
        "sweep",
        sweep_params(axis, amp, f1, secs),
        f"probe-{axis}-{str(amp).replace('.', 'p')}-{str(f1).replace('.', 'p')}",
    )


def _summary(hub: Hub, row: dict) -> dict:
    """A run's name, how it ended, its tracking error (max, rms) and how well the host's loop kept time while it played (the stored recording's `loop`)."""
    meta = (hub.cli("runs", "get", row["name"]).get("result") or {}).get("meta") or {}
    loop = meta.get("loop") or {}
    return {
        "name": row["name"],
        "ended": row.get("ended"),
        "track_mm": (row.get("tracking") or {}).get("track_mm"),
        "loop": {k: loop.get(k) for k in ("overruns", "skipped", "late_by", "max_ms", "mean_ms")},
        "age_ms_max": (((row.get("tracking") or {}).get("read") or {}).get("age_ms") or {}).get("max"),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="evals.agentbench.probe")
    ap.add_argument("--port", type=int, default=8821)
    ap.add_argument("--axis", default="z")
    ap.add_argument("--amp", default="4", help="amplitudes, mm, comma separated")
    ap.add_argument("--f1", default="1,2,4,6", help="top frequencies, Hz, comma separated")
    ap.add_argument("--limit-s", type=int, default=900)
    ns = ap.parse_args(argv)
    signal.alarm(
        ns.limit_s
    )  # (SIGALRM ends the process; the hub is its own process group and the `finally` below stops it on the exception SIGALRM raises)
    signal.signal(
        signal.SIGALRM, lambda *_: (_ for _ in ()).throw(TimeoutError(f"probe over its {ns.limit_s} s limit"))
    )
    out: dict = {"load1": os.getloadavg()[0], "rows": []}
    with Hub(ns.port) as hub:
        for amp in (float(v) for v in ns.amp.split(",")):
            for f1 in (float(v) for v in ns.f1.split(",")):
                res = sweep_run(hub, ns.axis, amp, f1)
                out["rows"].append({"axis": ns.axis, "amp": amp, "f1": f1, "ok": res.get("ok")})
        listing = (hub.cli("runs", "list").get("result") or {}).get("runs") or []
        out["runs"] = [_summary(hub, r) for r in sorted(listing, key=lambda r: r["at"])]
    out["load1_end"] = os.getloadavg()[0]
    print("PROBE " + json.dumps(out, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
