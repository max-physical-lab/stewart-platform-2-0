"""The short form of a command's document: what the next decision needs. It only leaves keys out and rounds numbers (nothing is renamed or moved,
so whatever reads a field of the whole document reads it here), and it goes by the shape of the data (a state, a tracking score, a routine, a
recording, a plan, a readiness), never by the verb's name. `--full` on any command prints all of it (host/client/envelope.py applies this
where the document is printed)."""

from __future__ import annotations

from typing import Any

SCORE_KEEPS = (  # of a tracking score (host/base/tracking.py): the plate's, or the ball's
    "measured",
    "why",
    "secs",
    "planned_s",
    "track_mm",
    "track_deg",
    "final_mm",
    "final_deg",
    "reach_s",
    "settle_s",
    "late_s",
    "held_s",
    "tol",
    "read",
    "loop",
)
SCORE_NONZERO = ("left_out", "unseen_s", "untracked_s")  # said only when there is some
STATE_QUIET: dict[str, object] = {"busy": False, "fault": None, "next": [], "motor": "on", "level": [0.0, 0.0]}  # said only when otherwise
STATE_DROPS = ("driver", "home")  # (the lease's holder is said in `lease` when it matters; home is in `hello` and in the refusals that need it)
BULK = ("schema", "table", "compiled", "preview", "plot", "roundtrip", "n", "dt_us", "created")  # of a routine: the machine's, not the reader's
RECORDING = ("name", "ended", "at", "duration_s", "trip", "routine", "tracking", "ball")  # of a recorded run in a list
DIGITS = 4  # decimals of a number


def short(doc: dict) -> dict:
    out = dict(doc)
    if isinstance(state := out.get("state"), dict):
        out["state"] = {k: _shaped(v) for k, v in state.items() if k not in STATE_DROPS and not (k in STATE_QUIET and v == STATE_QUIET[k])}
    if "result" in out:
        result = out["result"]
        if isinstance(result, dict) and "to" in result:  # a message addressed to a page: its envelope is not the answer
            result = {k: v for k, v in result.items() if k not in ("type", "to", "rev")}
        out["result"] = _shaped(result)
    return out


def _shaped(v: Any, listed: bool = False) -> Any:
    if isinstance(v, float):
        return round(v, DIGITS)
    if isinstance(v, list):
        return [_shaped(x, listed=True) for x in v]
    if not isinstance(v, dict):
        return v
    if isinstance(v.get("track_mm"), dict) and "secs" in v:
        return _score(v)
    if v.get("schema") == "sp2.bundle/1":  # a recorded run in a list
        v = {k: x for k, x in v.items() if k in RECORDING and x is not None}
        if isinstance(routine := v.get("routine"), dict):
            v["routine"] = {"name": routine.get("name")}
    elif "recipe" in v and "compiled" in v:  # a routine: its recipe only when it is the one thing asked for by name
        drop = BULK if not listed and "name" in v else (*BULK, "recipe")
        v = {k: x for k, x in v.items() if k not in drop}
    if "Tmin" in v and "binding" in v and not v.get("dry"):  # a move that was made: what bounded its plan is the plan's business
        v = {k: x for k, x in v.items() if k not in ("Tmin", "binding", "dry")}
    if v.get("type") == "recorded":
        v = {k: x for k, x in v.items() if k in ("name", "ended", "tracking")}
    if "missing" in v and "ok" in v:  # a mode's readiness
        v = {k: x for k, x in v.items() if x is not None and x != []}
        v = {k: [{a: b for a, b in m.items() if b is not None} for m in x] if k == "missing" else x for k, x in v.items()}
    out = {k: _shaped(x, listed) for k, x in v.items()}
    if isinstance(counts := out.get("counts"), str) and counts.startswith("yes"):
        out["counts"] = "yes"
    return _once(out)


def _once(out: dict) -> dict:
    """What a reply says twice it says once: a saved routine it has just named, and a recording's score that is the reply's own `score`."""
    if isinstance(routine := out.get("routine"), dict) and "name" in out and routine.get("name") == out["name"]:
        del out["routine"]
    score, made = out.get("score"), out.get("recorded")
    if isinstance(score, dict) and isinstance(made, dict) and (said := made.get("tracking")) and said.get("track_mm") == score.get("track_mm"):
        out["recorded"] = {k: x for k, x in made.items() if k != "tracking"}
    return out


def _score(v: dict) -> dict:
    out = {k: _rounded(v[k]) for k in SCORE_KEEPS if v.get(k) is not None}
    out.update({k: _rounded(v[k]) for k in SCORE_NONZERO if v.get(k)})
    if (read := out.get("read")) and not read.get("stale_share"):  # every read was fresh: how old the oldest was, and whose
        out["read"] = {"age_ms": {"max": (read.get("age_ms") or {}).get("max")}, "oldest_legs": read.get("oldest_legs")}
    if (loop := out.get("loop")) and loop.get("valid"):
        out["loop"] = {"valid": True}
    return out


def _rounded(x: Any) -> Any:
    """A score's value: numbers rounded, nothing left out."""
    if isinstance(x, float):
        return round(x, DIGITS)
    if isinstance(x, dict):
        return {k: _rounded(y) for k, y in x.items()}
    return [_rounded(y) for y in x] if isinstance(x, list) else x
