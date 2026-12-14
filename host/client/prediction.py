"""`routines compile`'s `predicted`: the hub's simulated machine run of the routine (POST /api/simulate {predict}, host/routines/predict.py), with
whether a tolerance holds. Every hub serves it, the real machine's too (nothing moves). It takes about the routine's own length of computing
(6-10 s for 4-8 s routines, measured), so past AUTO_S it is made only when a tolerance is asked about."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

AUTO_S = 20.0  # s: a routine up to this long is predicted unasked
# the most a recording's worst has read above its prediction, rounded up: 1.146 mm recorded against 0.946 predicted, the worst of 7 emulator
# tour routines. `holds` is judged on predicted x MARGIN: a "holds" that then misses costs a recorded run.
MARGIN = 1.22
WAIT_S = 90.0  # s waited for it at the least: a first call builds the hub's simulator, and the real hub's runs on the efficiency cores
NOTE = "the simulated machine's run of this path, scored as a recording is; the real plate differs"
JUDGED = "`holds` asks track_mm x margin <= tol_mm (emulator recordings have read that much above the prediction; the real plate's is not measured)"
NO_SIM = "this hub serves no prediction (an older build): compile the same parameters with `--hub sim` to predict them"
LONGER = "a segment over: lengthen its move about in proportion (track_mm_max x margin / tol_mm), then compile again"


def of_compile(client: Any, msg: dict, got: dict, tol: float | None, timeout: float) -> dict | None:
    """`predicted` for the compile `msg` answered with `got`; None: the routine may not run, so there is nothing to predict."""
    if not (check := got.get("check")) or check["bad"] is not None:
        return None
    if tol is None and got["duration"] > AUTO_S:
        return {"why": f"a routine over {AUTO_S:g} s is predicted only when asked: `--tol MM`"}
    return predicted(client.url, msg["gen"], msg["params"], tol, timeout)


def predicted(url: str, gen: str, params: dict, tol: float | None, timeout: float) -> dict:
    """The prediction, else {why}: a compile's answer stands without it."""
    body = json.dumps({"predict": {"gen": gen, "params": params}}).encode()
    req = urllib.request.Request(url.rstrip("/") + "/api/simulate", data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=max(timeout, WAIT_S)) as resp:
            got = json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code in (404, 405):
            return {"why": NO_SIM}
        try:
            return {"why": str(json.load(e)["error"])}
        except (ValueError, KeyError, TypeError):
            return {"why": str(e)}
    except (OSError, ValueError) as e:  # (no answer in time, a connection lost, not JSON)
        return {"why": f"not predicted: {e}"}
    return verdict(got, tol)


def verdict(got: dict, tol: float | None) -> dict:
    """The prediction with `tol`'s verdict, on the cautious side (MARGIN): `holds`, and the segments `over`."""
    out = {**got, "note": NOTE}
    if tol is None:
        return out
    over = [s["n"] for s in got["segments"] if s["track_mm_max"] * MARGIN > tol]
    out |= {"tol_mm": tol, "margin": MARGIN, "holds": got["track_mm"]["max"] * MARGIN <= tol, "note": f"{NOTE}. {JUDGED}"}
    return out if out["holds"] else out | {"over": over, "note": f"{NOTE}. {JUDGED}. {LONGER}"}
