"""A compiled routine: a table plus the conditions it was compiled under and the verdict of the walk that judged it. It is an executable, like G-code or
machine code: made once, never edited, run as it is, and good for the machine it was compiled for. A different amplitude, or the same table for another
setup, is a different compiled routine (a different id): compiling never overwrites or updates one that is saved.

The stamp (`stamp_of`) is part of the artifact, and so of its id (`id_of`: sha256 of the table's hash and the stamp's canonical JSON):

  conditions  what the verdict is a function of, one named entry each, compared with the machine's at every Run (`refusal`):
    space      the motion space's signature (the plant's: rig, catalog and joint limits JSON, CLEAR, ERR, SEARCH, the collision meshes' key): the walk asks
               this space whether each pose is in it
    rig        sha256 of the served rig JSON and the drive fit (the assets' servo JSON): the speed rule reads the drive's ceiling and the cranks' kinematics from them
    rate       the host's tick rate, Hz: the walk samples the trajectory at each tick
    home       the home pose the trajectory is about (mm, deg): the offsets are added to it
    accel_cap  the crank's acceleration room, deg/s² (host/safety/accel.py A_PLAN): what every plan and walk is held to
    judge      sha256 of the judge's own source files (JUDGE_FILES): a change to the walk or the speed rule is another judge
  check       the compile's own result: {bad: null | [s, pose] (the first pose outside the motion space), peak, cap, k, accel}, the speed `cap` deg/s being the
              host's ceiling at compile time (a function of `rig` and `judge`: a Run has no ceiling of its own)

A Run reads the stamp and walks nothing: the same conditions, then the stored check is the verdict. Different conditions are a refusal, never a walk. The
id covers the check, so the stored verdict is tied to the file the way the table is (damage and the wrong file are caught; the id is not a seal against
someone who rewrites the folder: nothing in a file could be)."""

from __future__ import annotations

import hashlib
import json
import math
from functools import lru_cache
from typing import Any

from numpy.typing import ArrayLike

from core import paths
from host.safety.accel import A_PLAN

JUDGE_FILES = ("host/safety/admission.py", "host/safety/accel.py", "host/rules/scriptmath.py", "space/walkbatch.py", "host/routines/model.py")
WORDS = {
    "space": "space signature",
    "rig": "rig or drive fit",
    "rate": "tick rate",
    "home": "home pose",
    "accel_cap": "acceleration cap",
    "judge": "judge",
}
CHECK_KEYS = ("peak", "cap", "k", "accel")
Stamp = dict[str, Any]


@lru_cache(maxsize=1)
def _judge() -> str:
    h = hashlib.sha256()
    for name in JUDGE_FILES:
        h.update(name.encode() + b"\0" + (paths.ROOT / name).read_bytes())
    return h.hexdigest()


def rig_hash() -> str:
    """The sha256 of the rig and servo files: the rig-and-drive-fit part of a stamp."""
    h = hashlib.sha256()
    for f in (paths.rig_json(), paths.ASSETS / "servo.json"):
        h.update(f.name.encode() + b"\0" + f.read_bytes())
    return h.hexdigest()


def conditions(signature: str, rate: float, home: ArrayLike) -> dict[str, Any]:
    """This machine's conditions as of now (the rig and the judge are read from the files): what a stamp is made with and a Run compares against."""
    return {
        "space": signature,
        "rig": rig_hash(),
        "rate": float(rate),
        "home": [float(x) for x in home],  # type: ignore[union-attr]  # (a pose: any sequence of numbers)
        "accel_cap": float(A_PLAN),
        "judge": _judge(),
    }


def _plain(x: Any) -> Any:
    """`x` as JSON says it (tuples are lists, numbers are floats or ints as written): the form a stamp is hashed and stored in."""
    return json.loads(json.dumps(x, allow_nan=False))


def stamp_of(cond: dict[str, Any], check: dict[str, Any]) -> Stamp:
    """The stamp of a compile under `cond` whose walk said `check` ({bad, peak, cap, k, accel}). ValueError: a check that is not a verdict."""
    out = _plain({"conditions": cond, "check": {"bad": check.get("bad"), **{k: check.get(k) for k in CHECK_KEYS}}})
    problem = problem_of(out)
    if problem:
        raise ValueError(f"not a stamp: {problem}")
    return out


def problem_of(stamp: object) -> str | None:
    """Why `stamp` (read from a file, or made) is not a stamp, or None: the shape a loader and a Run rely on."""
    if not isinstance(stamp, dict) or set(stamp) != {"conditions", "check"}:
        return "want {conditions, check}"
    return _problem_conditions(stamp["conditions"]) or _problem_check(stamp["check"])


def _number(x: object) -> bool:
    return isinstance(x, int | float) and not isinstance(x, bool)


def _problem_conditions(cond: object) -> str | None:
    if not isinstance(cond, dict) or set(cond) != set(WORDS):
        return f"conditions: want {sorted(WORDS)}"
    if not (_number(cond["rate"]) and cond["rate"] > 0 and _number(cond["accel_cap"])):
        return "conditions: rate and accel_cap are numbers"
    if not (isinstance(cond["home"], list) and len(cond["home"]) == 6 and all(_number(x) for x in cond["home"])):
        return "conditions: home is six numbers"
    if not all(isinstance(cond[k], str) and cond[k] for k in ("space", "rig", "judge")):
        return "conditions: space, rig and judge are text"
    return None


def _problem_check(check: object) -> str | None:
    if not isinstance(check, dict) or set(check) != {"bad", *CHECK_KEYS}:
        return f"check: want {{bad, {', '.join(CHECK_KEYS)}}}"
    if not all(_number(check[k]) and math.isfinite(check[k]) for k in CHECK_KEYS):
        return "check: peak, cap, k and accel are finite numbers"
    bad = check["bad"]
    if bad is not None and not (isinstance(bad, list) and len(bad) == 2 and _number(bad[0]) and isinstance(bad[1], list)):
        return "check: bad is null or [s, pose]"
    return None


def id_of(table_id: str, stamp: Stamp) -> str:
    """The compiled routine's id: its table's id and its stamp, so the same table compiled under two setups is two routines."""
    return hashlib.sha256(table_id.encode() + b"\0" + json.dumps(stamp, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _word(name: str, v: Any) -> str:
    if name in ("space", "rig", "judge"):
        return str(v)[:8]
    if name == "home":
        return "(" + ", ".join(f"{x:g}" for x in (round(float(y), 2) for y in v)) + ")"
    if name == "rate":
        return f"{v:g} Hz"
    return f"{v:g} deg/s²"


def mismatch(stamp: Stamp, now: dict[str, Any]) -> list[str]:
    """Where a stamp's conditions are not `now`'s, each as `<what>: stamped X, this machine Y`."""
    cond = stamp["conditions"]
    return [f"{WORDS[k]}: stamped {_word(k, cond[k])}, this machine {_word(k, now[k])}" for k in WORDS if cond[k] != now[k]]


def refusal(stamp: Stamp | None, now: dict[str, Any]) -> str | None:
    """Why a Run of a routine stamped `stamp` is refused on a machine whose conditions are `now`, or None: it was compiled for this machine."""
    if stamp is None:
        return "not compiled (saved before routines carried their conditions): recompile it on the Routines page"
    if differs := mismatch(stamp, now):
        return f"compiled for another machine ({'; '.join(differs)}): recompile"
    return None


def brief(stamp: Stamp | None) -> str:
    """The stamp's conditions in a line (the page's and the CLI's): `space 3fa9c1d2 · rig 9b21e07c · 800 Hz · home (0, 0, 30.2, 0, 0, 0) · caps 1370 deg/s, 4943 deg/s²`."""
    if stamp is None:
        return "not compiled (no conditions): recompile"
    c, k = stamp["conditions"], stamp["check"]
    return (
        f"space {_word('space', c['space'])} · rig {_word('rig', c['rig'])} · {_word('rate', c['rate'])} · home {_word('home', c['home'])}"
        f" · caps {k['cap']:.0f} deg/s, {c['accel_cap']:.0f} deg/s²"
    )
