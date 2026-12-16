"""`routines compile`'s `predicted`: the hub's simulated machine run of the routine (POST /api/simulate {predict}, host/routines/predict.py), with
whether a tolerance holds. Every hub serves it, the real machine's too (nothing moves). It takes about the routine's own length of computing
(6-10 s for 4-8 s routines, measured), so past AUTO_S it is made only when a tolerance is asked about."""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from typing import Any

AUTO_S = 20.0  # s: a routine up to this long is predicted unasked
LONG_S = (
    60.0  # s: a longer one only when `--timeout` covers its computing: a silent wait of minutes reads as a hang (#1141)
)
COMPUTE_S = 1.5  # s of computing a second of the routine, the most measured
# the most a recording's worst has read above its prediction, rounded up: 1.146 mm recorded against 0.946 predicted, the worst of 7 emulator
# tour routines. `holds` is judged on predicted x MARGIN: a "holds" that then misses costs a recorded run.
MARGIN = 1.22
WAIT_S = 90.0  # s waited for it at the least: a first call builds the hub's simulator, and the real hub's runs on the efficiency cores
PER_S = 3.0  # s waited a second of the routine: computing takes 1.25-1.5 (6-10 s for 4-8 s routines), doubled for a loaded hub
NOTE = "the simulated machine's run of this path, scored as a recording is; the real plate differs"
JUDGED = f"`holds` asks track_mm x margin <= tol_mm (margin {MARGIN:g}: of 7 emulator tour routines, the worst recorded 1.146 mm where 0.946 was predicted; a real machine's hub says its own allow_mm)"
NO_SIM = "this hub serves no prediction (an older build): compile the same parameters with `--hub sim` to predict them"
LONGER = "a segment over: lengthen its move about in proportion (track_mm_max x margin / tol_mm), then compile again"
# the real machine's hub answers with `allow_mm` (host/routines/predict.py REAL_ALLOW_MM): added to its prediction, in place of MARGIN
REAL_JUDGED = "`holds` asks track_mm + allow_mm <= tol_mm (95% of 112 recorded real moves read no more; a slower move does not shrink allow_mm)"
REAL_LONGER = (
    "a segment over: lengthen its move about in proportion (track_mm_max / (tol_mm - allow_mm)), then compile again"
)
UNJUDGED = "`holds` is null: a tol_mm at or under allow_mm cannot be judged on the real machine (recorded moves read up to allow_mm over the prediction): compare track_mm and record a run"


def of_compile(client: Any, msg: dict, got: dict, tol: float | None, timeout: float, asked: float) -> dict | None:
    """`predicted` for the compile `msg` answered with `got`; None: the routine may not run, so there is nothing to predict. `asked`: `--timeout`."""
    if not (check := got.get("check")) or check["bad"] is not None:
        return None
    if tol is None and got["duration"] > AUTO_S:
        return {"why": f"a routine over {AUTO_S:g} s is predicted only when asked: `--tol MM`"}
    if got["duration"] > LONG_S and asked < (takes := got["duration"] * COMPUTE_S):
        short = (
            f"predict a shorter part of it (`routines compile` of its first points), or `--timeout {takes:.0f}` to wait"
        )
        return {"why": f"not predicted: a {got['duration']:g} s routine takes about {takes:.0f} s to compute: {short}"}
    return predicted(client.url, msg["gen"], msg["params"], tol, timeout, got["duration"])


def predicted(url: str, gen: str, params: dict, tol: float | None, timeout: float, duration: float = 0.0) -> dict:
    """The prediction of a routine `duration` s long, else {why}: a compile's answer stands without it."""
    wait = max(timeout, WAIT_S, duration * PER_S)
    if duration > AUTO_S:
        line = f"predicting the tracking error of this {duration:g} s routine: up to about {duration * COMPUTE_S:.0f} s of computing, not a hang (gives up at {wait:.0f} s)"
        print(line, file=sys.stderr, flush=True)
    body = json.dumps({"predict": {"gen": gen, "params": params}}).encode()
    req = urllib.request.Request(
        url.rstrip("/") + "/api/simulate", data=body, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=wait) as resp:
            got = json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code in (404, 405):
            return {"why": NO_SIM}
        try:
            return {"why": str(json.load(e)["error"])}
        except (ValueError, KeyError, TypeError):
            return {"why": str(e)}
    except (OSError, ValueError) as e:  # (no answer in time, a connection lost, not JSON)
        if isinstance(e.reason if isinstance(e, urllib.error.URLError) else e, TimeoutError):
            late = f"no answer in {wait:.0f} s for this {duration:g} s routine (the hub may still be computing it)"
            return {
                "why": f"not predicted: {late}: `host.client --timeout S routines compile ...` waits longer, or compile fewer of its points at a time"
            }
        return {"why": f"not predicted: {e}"}
    return verdict(got, tol)


def verdict(got: dict, tol: float | None) -> dict:
    """The prediction with `tol`'s verdict, on the cautious side (MARGIN, or the real hub's allow_mm): `holds`, and the segments `over`."""
    out = {**got, "note": NOTE}
    if tol is None:
        return out
    add = got.get("allow_mm")
    if add and tol <= add:  # (not a verdict on the routine: no routine could pass, a zero-length one included)
        return out | {"tol_mm": tol, "holds": None, "note": f"{NOTE}. {UNJUDGED}"}
    factor, judged, longer = (1.0, REAL_JUDGED, REAL_LONGER) if add else (MARGIN, JUDGED, LONGER)
    extra = add or 0.0
    over = [s["n"] for s in got["segments"] if s["track_mm_max"] * factor + extra > tol]
    out |= {"tol_mm": tol, "holds": got["track_mm"]["max"] * factor + extra <= tol, "note": f"{NOTE}. {judged}"}
    out |= {} if add else {"margin": MARGIN}
    return out if out["holds"] else out | {"over": over, "note": f"{NOTE}. {judged}. {longer}"}
