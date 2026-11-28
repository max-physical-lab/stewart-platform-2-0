"""Which modes may run on this machine now, and why not (08 §4.3 `readiness`; 00-R3, 00-R23: not host/ready.py, Session.open's).

`report(live)` is hello.readiness and the `{type: readiness}` message (`readiness.get` sends it again, 12 §3.1). P1 fills `ok` and
`missing` only (stage, tier, scale, tiltCapDeg: null until P5.4). P1's rule: the simulation runs every mode; the real machine
(and its emulator) on the platform rig: idle, move and script, the rest past `stage_max` (P5) and what each needs (modereg
`needs`); the crank-level rig: idle only. Every `missing[].code` is a key of CODES (08 §4.3's table, the only list of them)."""

from __future__ import annotations

from .modereg import MODES

# 08 §4.3: code -> what it means (the `why` a missing entry carries unless it says more). No `ext` (00-R27).
CODES = {
    "rig": "the legs' rig is not the platform's (or its crank lengths do not match the CAD or the calibration's stamp)",
    "signoff": "the calibration is not signed off",
    "power": "the machine is not on",
    "pose": "the pose is unknown",
    "lease": "this page does not hold the lease",
    "busy": "a move or a script is running",
    "step": "a calibration step is not done",
    "camera": "no camera, or a stale, dead or slow one",
    "ball": "not this mode's ball",
    "tilt_cap": "motion_space.json has no Balance cone for this ball (npm run space)",
    "ladder": "the stage before has not passed",
    "planner": "the planner process is not alive or not warm",
    "stage_max": "past this deploy's --stage-max",
    "lag": "the ball's lag fit failed",
}
HINTS: dict[str, str] = {}  # code -> a host.client command line that resolves it (12 §6 test_every_hint_parses); none in P1
RUNS = ("idle", "move", "script")  # what the real host runs in P1 (host/realcmd.py mode)
_rev = [0]


def _missing(code: str, why: str | None = None) -> dict:
    assert code in CODES, code
    return {"code": code, "why": why or CODES[code], "hint": HINTS.get(code)}


def _mode(missing: list[dict]) -> dict:
    return {"ok": not missing, "stage": None, "tier": None, "scale": None, "tiltCapDeg": None, "missing": missing}


def missing(kind: str, rig: str, mode: str) -> list[dict]:
    if kind == "sim":
        return []
    if rig != "platform":
        return [] if mode == "idle" else [_missing("rig", f"rig {rig}: no platform")]
    if mode in RUNS:
        return []
    return [_missing("stage_max", "P5: not on the real machine yet"), *(_missing(c) for c in MODES[mode].needs)]


def report(live, kind: str | None = None, rig: str | None = None) -> dict:
    """The readiness document of `live`'s machine (kind: its spec's, "sim" without one; rig: its rig_kind, else platform)."""
    spec = getattr(live, "spec", None)
    kind = kind or getattr(spec, "kind", None) or "sim"
    kind = kind if kind in ("emu", "real") else "sim"
    rig = rig or str(getattr(live, "rig_kind", None) or "platform")
    return {"rev": _rev[0], "kind": kind, "rig": rig, "modes": {m: _mode(missing(kind, rig, m)) for m in MODES}}


def refusal(doc: dict, mode: str) -> str | None:
    """Why `mode` may not run now (its missing codes and words), or None."""
    m = doc["modes"].get(mode)
    if m is None or m["ok"]:
        return None
    return f"mode {mode}: not ready: " + "; ".join(f"{x['code']}: {x['why']}" for x in m["missing"])
