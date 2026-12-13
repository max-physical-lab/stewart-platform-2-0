"""`python -m evals.agentbench.probe`: how far a sweep can be pushed before the plate stops tracking it, on one emulated hub (what a v2 limit-finding task is calibrated against).

Prints one JSON line: for each top frequency, the recorded run's tracking error (`track_mm`), how it ended, and the run's whole stored summary of the first and the last, so the
fields a grader may read are seen once. A hard time limit (`--limit-s`) ends it, stopping the hub."""

from __future__ import annotations

import argparse
import json
import os
import signal

from .hub import Hub


def sweep_run(hub: Hub, axis: str, amp: float, f1: float, secs: float = 6.0) -> dict:
    """One saved sweep routine played once; the plate is brought home before and after. The CLI's closing document of the run."""
    comp = {"components": [{"axis": axis, "amp": amp, "f0": 0.1, "f1": f1, "law": "linear", "phase": 0.0}], "secs": secs}
    got = hub.cli("routines", "compile", "sweep", "--params", json.dumps(comp))
    name = f"probe-{axis}-{str(f1).replace('.', 'p')}"
    hub.cli("routines", "save", name, "--compiled", str((got.get("result") or {}).get("id")))
    hub.cli("power", "enable")
    hub.cli("move", "--target", "home")
    return hub.cli("run", "--routine", name)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="evals.agentbench.probe")
    ap.add_argument("--port", type=int, default=8821)
    ap.add_argument("--axis", default="z")
    ap.add_argument("--amp", type=float, default=4.0)
    ap.add_argument("--f1", default="1,2,4,6", help="top frequencies, Hz, comma separated")
    ap.add_argument("--limit-s", type=int, default=900)
    ns = ap.parse_args(argv)
    signal.alarm(ns.limit_s)  # (SIGALRM ends the process; the hub is its own process group and the `finally` below stops it on the exception SIGALRM raises)
    signal.signal(signal.SIGALRM, lambda *_: (_ for _ in ()).throw(TimeoutError(f"probe over its {ns.limit_s} s limit")))
    out: dict = {"load1": os.getloadavg()[0], "rows": []}
    with Hub(ns.port) as hub:
        for f1 in (float(v) for v in ns.f1.split(",")):
            res = sweep_run(hub, ns.axis, ns.amp, f1)
            out["rows"].append({"axis": ns.axis, "amp": ns.amp, "f1": f1, "ok": res.get("ok"), "result": res.get("result") or res.get("error")})
        listing = (hub.cli("runs", "list").get("result") or {}).get("runs") or []
        out["runs"] = listing
        doc = (hub.cli("runs", "get", listing[-1]["name"]).get("result") or {}) if listing else {}
        out["recording_keys"], out["recording_meta"] = list(doc), doc.get("meta")
    out["load1_end"] = os.getloadavg()[0]
    print("PROBE " + json.dumps(out, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
