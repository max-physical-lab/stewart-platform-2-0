"""A design study as data: one JSON file holds everything that decides the
result, so a study is reproducible from its file and every output is keyed
by the hash of its normalized content (design/studies/*.json).

{
  "name": "plate-e5",                      kebab-case; output dir <name>-<hash>
  "notes": "...",                          free text (not hashed)
  "design": {
    "fixed":    { "e": 5 },                operator parameters held constant
    "free":     { "r": { "lo": 90, "hi": 160, "step": 2.5 } },
    "boundary": { "beta": { "lo": 4, "hi": 29, "step": 0.1 } }
  },
  "task":     { "half": [25,25,25,15,15,20], "clear": 1.5 },
  "fidelity": { "screen":  { "dirs": 20, "seed": 11, "refine": 3, "method": "root", "verify": 0.25 },
                "certify": { "dirs": 200, "seed": 11, "refine": 6 } },
    rays: 12 axes + dirs seeded random directions (design/coverage.py
    directions; seed 1..2^31-2); method: walk (design/coverage.py: 0.1
    steps + refine bisections) or root (design/method/rays.py: exact IK
    root, mesh checks every verify below it); refine: a mesh stop is
    bisected to 0.1/2^refine. The certify level keeps the screen's seed,
    method and verify, with at least its dirs and refine; an optional
    "proxy" level (the funnel's) is checked as a level too
  "objective": { "baseline": { "r": 120, "beta": 9, "e": 5 } },   or "built"
  "decision":  { "tie": 0.02 },
  "search":    { "strategy": "fibonacci" },   fibonacci | grid (one free
               variable) or funnel (any: also "top", "margin", "calibrate";
               needs fidelity.proxy: design/method/funnel.py)
  "run":       { "workers": 9 }            execution only (not hashed)
}

Parameters: PARAMS (design/ops.py's operators); the built twin's value for
any left out. Variables live on lattices lo + k·step. The boundary variable
is set, per point of the free variables, to its smallest lattice value with
no plate-caused stop on any ray (validity is taken as monotone in it:
invalid below, valid above). The decision: highest Q = J·(s_min / s_min,base)²
over those boundary designs at the certify fidelity; a design within `tie`
(relative) of the best Q ties, and a tie goes to the higher J = min(Kt, Kr)
(both stiffness ratios against the baseline): stability first.

The hash is sha256 of the canonical JSON (space/jsjson.py: JSON.stringify's
numbers), the same as the JS original's (design/method/spec.mjs, deleted
2026-10-19), so the studies run before the port keep their directories.
"""

from __future__ import annotations

import hashlib
import json
import math
import re

from space.jsjson import fixed, stringify

PARAMS = ["r", "beta", "e", "gamma", "rho", "crank", "rod", "scale"]  # design/ops.py operators
LEVELS = ["screen", "certify"]
STRATEGIES = ["fibonacci", "grid", "funnel"]
CALIBRATE = ["axes", "start"]
METHODS = ["root", "walk"]


class SpecError(ValueError):
    pass


def key_value(v: float) -> str:
    """A parameter's key: 6 decimals (the lattice resolution; JS toFixed), −0 as 0."""
    x = fixed(v, 6)
    return "0.000000" if x == "-0.000000" else x


def _fail(msg: str):
    raise SpecError(f"study spec: {msg}")


def _num(x, what: str, ok=lambda _v: True):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or not ok(x):
        _fail(f"{what}: {json.dumps(x)}")
    return x


def _int(v) -> bool:
    return float(v).is_integer()


def _only(o, keys, what: str) -> dict:
    if not isinstance(o, dict):
        _fail(f"{what}: want an object")
    if extra := [k for k in o if k not in keys]:
        _fail(f"{what}: unknown key(s) {', '.join(extra)}")
    return o


def lattice(v: dict) -> list[float]:
    """The values of a lattice, rounded to 1e-6 so a step of 0.1 lands on 8.9."""
    n = math.floor((v["hi"] - v["lo"]) / v["step"] + 1e-9)
    return [float(fixed(v["lo"] + k * v["step"], 6)) for k in range(n + 1)]


def _variable(v, name: str, what: str) -> dict:
    _only(v, ["lo", "hi", "step"], f"{what}.{name}")
    _num(v.get("lo"), f"{what}.{name}.lo")
    _num(v.get("hi"), f"{what}.{name}.hi", lambda x: x >= v["lo"])
    _num(v.get("step"), f"{what}.{name}.step", lambda x: x > 0)
    return {"lo": v["lo"], "hi": v["hi"], "step": v["step"]}


def _params(o, what: str, check) -> dict:
    out = {}
    for k, v in (o or {}).items():
        if k not in PARAMS:
            _fail(f"{what}: unknown parameter {k} (known: {', '.join(PARAMS)})")
        out[k] = check(v, k)
    return out


def _design(d, built: dict) -> dict:
    _only(d, ["fixed", "free", "boundary"], "design")
    fixed_ = _params(d.get("fixed"), "design.fixed", lambda v, k: _num(v, f"design.fixed.{k}"))
    free = _params(d.get("free"), "design.free", lambda v, k: _variable(v, k, "design.free"))
    boundary = _params(d.get("boundary"), "design.boundary", lambda v, k: _variable(v, k, "design.boundary"))
    names = [*fixed_, *free, *boundary]
    if len(set(names)) != len(names):
        _fail("a parameter is listed twice")
    if len(boundary) != 1:
        _fail("design.boundary: want exactly one variable")
    if not free:
        _fail("design.free: want at least one variable")
    missing = {k: built[k] for k in built if k not in names}
    return {"fixed": {**missing, **fixed_}, "free": free, "boundary": boundary}


def _level(x, L: str) -> dict:
    _only(x, ["dirs", "seed", "refine", "method", "verify"], f"fidelity.{L}")
    method = x.get("method", "root")
    if method not in METHODS:
        _fail(f"fidelity.{L}.method {method}: want {' or '.join(METHODS)}")
    if method == "walk" and "verify" in x:
        _fail(f"fidelity.{L}.verify: only for method root")
    out = {"dirs": _num(x.get("dirs"), f"fidelity.{L}.dirs", lambda v: _int(v) and v >= 0),
           "seed": _num(x.get("seed"), f"fidelity.{L}.seed", lambda v: _int(v) and 1 <= v < 2147483647),
           "refine": _num(x.get("refine"), f"fidelity.{L}.refine", lambda v: _int(v) and v >= 0), "method": method}
    if method == "root":
        out["verify"] = _num(x.get("verify", 0.25), f"fidelity.{L}.verify", lambda v: 0 < v <= 1.5)
    return out


def _fidelity(f, strategy: str) -> dict:
    _only(f, [*LEVELS, "proxy"], "fidelity")
    out = {}
    for L in LEVELS:
        if L not in f:
            _fail(f"fidelity.{L}: missing")
        out[L] = _level(f[L], L)
    if f.get("proxy"):
        out["proxy"] = _level(f["proxy"], "proxy")
    S, C = out["screen"], out["certify"]  # the certificate bounds a screened design through its screen rays
    if (S["seed"] != C["seed"] or S["method"] != C["method"] or S.get("verify") != C.get("verify")
            or C["dirs"] < S["dirs"] or C["refine"] < S["refine"]):
        _fail("fidelity.certify: want the screen's seed, method and verify, and at least its dirs and refine")
    if strategy == "funnel" and "proxy" not in out:
        _fail("search.strategy funnel: needs fidelity.proxy")
    return out


def _search(x, n_free: int) -> dict:
    strategy = x.get("strategy", "fibonacci")
    if strategy not in STRATEGIES:
        _fail(f"search.strategy {strategy}: want {', '.join(STRATEGIES)}")
    if strategy != "funnel":
        _only(x, ["strategy"], f"search ({strategy})")
        if n_free != 1:
            _fail(f"search.strategy {strategy}: exactly one free variable (more: funnel)")
        return {"strategy": strategy}
    _only(x, ["strategy", "top", "margin", "calibrate"], "search")
    calibrate = x.get("calibrate", "axes")
    if calibrate not in CALIBRATE:
        _fail(f"search.calibrate {calibrate}: want {' or '.join(CALIBRATE)}")
    return {"strategy": strategy, "top": _num(x.get("top", 8), "search.top", lambda v: _int(v) and v >= 1),
            "margin": _num(x.get("margin", 0.05), "search.margin", lambda v: 0 <= v < 1), "calibrate": calibrate}


def normalize(raw: dict, built: dict) -> dict:
    """The spec with defaults filled, unknown keys refused; `built` = the built
    twin's parameters, the default for anything the spec leaves out."""
    _only(raw, ["name", "notes", "design", "task", "fidelity", "objective", "decision", "search", "run"], "top level")
    name = raw.get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name):
        _fail(f"name {json.dumps(name)}: kebab-case")
    task = _only(raw.get("task", {}), ["half", "clear"], "task")
    half = task.get("half", [25, 25, 25, 15, 15, 20])
    if not isinstance(half, list) or len(half) != 6:
        _fail("task.half: want 6 numbers")
    for i, x in enumerate(half):
        _num(x, f"task.half[{i}]", lambda v: v > 0)
    obj = _only(raw.get("objective", {}), ["baseline"], "objective")
    baseline = obj.get("baseline", "built")
    if baseline != "built":
        _params(_only(baseline, PARAMS, "objective.baseline"), "objective.baseline",
                lambda v, k: _num(v, f"objective.baseline.{k}"))
    dec = _only(raw.get("decision", {}), ["tie"], "decision")
    run = _only(raw.get("run", {}), ["workers"], "run")
    des = _design(raw.get("design"), built)
    search = _search(raw.get("search", {}), len(des["free"]))
    return {
        "name": name, "notes": raw.get("notes", ""), "design": des,
        "task": {"half": half, "clear": _num(task.get("clear", 1.5), "task.clear", lambda v: v >= 0)},
        "fidelity": _fidelity(raw.get("fidelity", {}), search["strategy"]),
        "objective": {"baseline": "built" if baseline == "built" else {**built, **baseline}},
        "decision": {"tie": _num(dec.get("tie", 0.02), "decision.tie", lambda v: 0 <= v < 1)},
        "search": search,
        "run": {"workers": None if "workers" not in run
                else _num(run["workers"], "run.workers", lambda v: _int(v) and v >= 1)},
    }


def canonical(spec: dict) -> str:
    """Canonical JSON (sorted keys) of what decides the result: not notes or run."""
    def sort(x):
        if isinstance(x, list):
            return [sort(v) for v in x]
        if isinstance(x, dict):
            return {k: sort(x[k]) for k in sorted(x)}
        return x
    return stringify(sort({k: v for k, v in spec.items() if k not in ("notes", "run")}))


def spec_hash(spec: dict) -> str:
    return hashlib.sha256(canonical(spec).encode()).hexdigest()[:12]


def load_spec(file, built: dict) -> tuple[dict, str]:
    with open(file, encoding="utf-8") as f:
        spec = normalize(json.load(f), built)
    return spec, spec_hash(spec)


def design_key(d: dict) -> str:
    """Key of a design: every parameter at 6 decimals (key_value)."""
    return "/".join(f"{k}={key_value(_num(d[k], f'design {k}'))}" for k in sorted(k for k in d if k in PARAMS))
