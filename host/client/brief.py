"""The short form of a command's document: what the next decision needs. It only leaves keys out and rounds numbers (nothing is renamed or moved,
so whatever reads a field of the whole document reads it here), and it goes by the shape of the data (a state, a tracking score, a routine, a
recording, a plan, a readiness), never by the verb's name. `--full` on any command prints all of it (host/client/envelope.py applies this
where the document is printed)."""

from __future__ import annotations

from typing import Any

SCORE_KEEPS = (  # of a motion's score (host/base/tracking.py) or the ball's (host/base/ballscore.py)
    "measured",
    "why",
    "secs",
    "planned_s",
    "track_mm",
    "track_mm_by_segment",
    "ball_mm",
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
STATE_QUIET: dict[str, object] = {
    "busy": False,
    "fault": None,
    "next": [],
    "motor": "on",
    "level": [0.0, 0.0],
}  # said only when otherwise
STATE_DROPS = (
    "driver",
    "home",
)  # (the lease's holder is said in `lease` when it matters; home is in `hello` and in the refusals that need it)
BULK = (
    "schema",
    "table",
    "compiled",
    "preview",
    "plot",
    "roundtrip",
    "n",
    "dt_us",
    "created",
)  # of a routine: the machine's, not the reader's
RECORDING = ("name", "ended", "at", "duration_s", "trip", "routine", "tracking", "ball")  # of a recorded run in a list
DIGITS = 4  # decimals of a number


def short(doc: dict) -> dict:
    out = dict(doc)
    if isinstance(state := out.get("state"), dict):
        out["state"] = {
            k: _shaped(v)
            for k, v in state.items()
            if k not in STATE_DROPS and not (k in STATE_QUIET and v == STATE_QUIET[k])
        }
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
    if "secs" in v and (isinstance(v.get("track_mm"), dict) or isinstance(v.get("ball_mm"), dict)):
        return _score(v)
    for rule in (_bundle, _routine, _compiled, _made_move, _recorded, _readiness):
        v = rule(v, listed)
    out = {k: _shaped(x, listed) for k, x in v.items()}
    if isinstance(counts := out.get("counts"), str) and counts.startswith("yes"):
        out["counts"] = "yes"
    return _once(out)


def _bundle(v: dict, listed: bool) -> dict:
    """A recorded run in a list: what tells it apart, how it ended and what it scored. A list of runs goes without the routines beside it."""
    if "runs" in v and "routines" in v:
        return {k: x for k, x in v.items() if k != "routines"}
    if v.get("schema") != "sp2.bundle/1":
        return v
    out = {k: x for k, x in v.items() if k in RECORDING and x is not None}
    if isinstance(routine := out.get("routine"), dict):
        out["routine"] = {"name": routine.get("name")}
    return out


def _routine(v: dict, listed: bool) -> dict:
    """A routine: its recipe only when it is the one thing asked for by name (in a list it is bulk; a draft's was just sent by the caller)."""
    if "recipe" not in v or "compiled" not in v:
        return v
    drop = BULK if not listed and "name" in v else (*BULK, "recipe")
    return {k: x for k, x in v.items() if k not in drop}


def _compiled(v: dict, listed: bool) -> dict:
    """A compile's answer: whether it may run and, of the prediction, the verdict and each segment's error (the advice only when it does not hold)."""
    if not ("check" in v and "duration" in v and "peak" in v):
        return v
    out = {k: x for k, x in v.items() if k != "conditions"}
    if isinstance(check := out.get("check"), dict) and check.get("bad") is None:
        out["check"] = {"bad": None}
    if isinstance(p := out.get("predicted"), dict) and "segments" in p:
        out["predicted"] = _prediction(p)
    return out


def _prediction(p: dict) -> dict:
    advice = () if "holds" not in p or p["holds"] is True else ("note",)
    out = {k: x for k, x in p.items() if k not in ("k", "duration_s", "note", "track_deg") or k in advice}
    out["segments"] = [{k: x for k, x in s.items() if k != "track_deg_max"} for s in p["segments"]]
    return out


def _made_move(v: dict, listed: bool) -> dict:
    """A move that was made: what bounded its plan is the plan's business (`--dry` asks for it)."""
    if "Tmin" not in v or "binding" not in v or v.get("dry"):
        return v
    return {k: x for k, x in v.items() if k not in ("Tmin", "binding", "dry")}


def _recorded(v: dict, listed: bool) -> dict:
    """A recording just made: the name to read it back by, how it ended, its score."""
    return {k: x for k, x in v.items() if k in ("name", "ended", "tracking")} if v.get("type") == "recorded" else v


def _readiness(v: dict, listed: bool) -> dict:
    """One mode's readiness without its empty fields."""
    if "missing" not in v or "ok" not in v:
        return v
    out = {k: x for k, x in v.items() if x is not None and x != []}
    if missing := out.get("missing"):
        out["missing"] = [{k: x for k, x in m.items() if x is not None} for m in missing]
    return out


def _once(out: dict) -> dict:
    """What a reply says twice it says once: a saved routine it has just named, and a recording's score that is the reply's own `score`."""
    if isinstance(routine := out.get("routine"), dict) and "name" in out and routine.get("name") == out["name"]:
        del out["routine"]
    score, made = out.get("score"), out.get("recorded")
    if isinstance(score, dict) and isinstance(loop := score.get("loop"), dict) and "counts" in out:
        out["score"] = {**score, "loop": {"valid": loop.get("valid")}}  # (`counts` says why)
    if (
        isinstance(score, dict)
        and isinstance(made, dict)
        and (said := made.get("tracking"))
        and said.get("track_mm") == score.get("track_mm")
    ):
        out["recorded"] = {k: x for k, x in made.items() if k != "tracking"}
    return out


def _score(v: dict) -> dict:
    out = {k: _rounded(v[k]) for k in SCORE_KEEPS if v.get(k) is not None}
    out.update({k: _rounded(v[k]) for k in SCORE_NONZERO if v.get(k)})
    if (read := out.get("read")) and not read.get(
        "stale_share"
    ):  # every read was fresh: how old the oldest was, and whose
        out["read"] = {"age_ms": {"max": (read.get("age_ms") or {}).get("max")}}
        if read.get("oldest_legs") is not None:  # (a score from the hub's frames knows no legs)
            out["read"]["oldest_legs"] = read["oldest_legs"]
    if loop := out.get("loop"):
        out["loop"] = {"valid": True} if loop.get("valid") else {k: loop.get(k) for k in ("valid", "why")}
    return out


def _rounded(x: Any) -> Any:
    """A score's value: numbers rounded, nothing left out."""
    if isinstance(x, float):
        return round(x, DIGITS)
    if isinstance(x, dict):
        return {k: _rounded(y) for k, y in x.items()}
    return [_rounded(y) for y in x] if isinstance(x, list) else x
