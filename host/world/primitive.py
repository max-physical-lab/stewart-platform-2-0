"""The one disturbance primitive the gestures and the recipes share (host/world/recipes.py are the recipes).

    {type: sim, action: disturb, target: plate | ball | base, kind: force | torque | accel | mass,
     profile: impulse | hold | stream | periodic | noise, size, point?, dir?, ...}

- target × kind: plate × force (N, at `point` [x, y] mm in the plate's frame, along `dir`, world) | plate ×
  torque (N·m, about `dir`: roll | pitch | yaw or a vector) | base × accel (m/s², the table, along `dir`) | ball ×
  force (N on the ball's center, along `dir`, world) | plate × mass (a weight, `size` kg at `point`).
- profile: impulse (`size` = the impulse: N·s, N·m·s, m/s, or the ball's N·s) | hold (`size` = the level; `T` s
  or, without it, until stopped; `rise` s) | stream (the level is the page's, live: `{action: stream, id, vec}`; ends
  when the page lets go or goes quiet for TTL) | periodic (`size` = amplitude, `f` Hz × `T` s, or a chirp `f0` → `f1`)
  | noise (a recipe's wind: `size` = gust rms, `mean`, `lo`, `hi`, `T`).
`lower` makes a primitive the recipe-shaped message host/world/recipes.py `resolve` checks (so the limits are one
set); `expand` is the other way, from a resolved event (the page says what a gesture equals: `phrase`).
The gestures' own caps (STREAM, HIT) are the verified margins of the stability battery
(reports/baseline/battery: an edge tap 2.69 N·s, a yaw tap 0.905 N·m·s, a side push 135 N), kept under.
"""

from __future__ import annotations

KINDS_P = ("force", "torque", "accel", "mass")
PROFILES = ("impulse", "hold", "stream", "periodic", "noise")
OF = {("plate", "force"): "force", ("plate", "torque"): "torque", ("base", "accel"): "base", ("ball", "force"): "ball"}
# N, N·m, m/s²: a held or streamed level's cap (the ball's: host/world/ballcaps.py, per ball). The table's is under the table-shake
# ladder's worst margin (1.68 m/s² at 0.5 Hz, golf: it is the plate's cone, g·sin(tilt)): a slide or a loop at 8 m/s²
# lost the ball at 1 and 2 Hz in every machine sample (measured with a tool since removed, 2026-10-20)
STREAM = {"force": 60.0, "torque": 3.0, "base": 1.5}
# N·s, N·m·s, m/s: an impulse's cap (the ball's: host/world/ballcaps.py). The torque's 0.5 is 63 % of the lowest stall trip
# (roll 0.795, pitch 0.83, yaw 1.08 N·m·s: docs/impulse-singularity.md); 0.8 was on roll's
HIT = {"force": 2.5, "torque": 0.5, "base": 0.5}
TTL = 1.0  # s of simulated time: a stream the page stopped feeding ends
RECIPE = {"impulse": "tap", "hold": "press", "stream": "drag", "noise": "wind"}
NAME = {  # (shape, on): the word for it
    ("tap", "force"): "Tap",
    ("tap", "torque"): "Twist",
    ("tap", "base"): "Tap",
    ("tap", "ball"): "Tap",
    ("push", "force"): "Push",
    ("push", "torque"): "Twist",
    ("push", "base"): "Shake",
    ("hold", "force"): "Push",
    ("hold", "torque"): "Twist",
    ("hold", "ball"): "Wind",
    ("stream", "force"): "Push",
    ("stream", "torque"): "Twist",
    ("stream", "base"): "Shake",
    ("stream", "ball"): "Wind",
    ("sine", "force"): "Sine",
    ("sine", "torque"): "Torque sine",
    ("sine", "base"): "Shake",
    ("chirp", "force"): "Chirp",
    ("chirp", "torque"): "Torque chirp",
    ("chirp", "base"): "Shake chirp",
    ("wind", "force"): "Wind",
    ("wind", "torque"): "Torque noise",
}
PASS = ("ms", "rise", "T", "f", "f0", "f1", "mean", "lo", "hi", "seed")


def is_primitive(msg: dict) -> bool:
    return msg.get("kind") in KINDS_P or "target" in msg or "profile" in msg


def lower(msg: dict) -> dict:
    """The recipe-shaped message of a primitive (raises ValueError on a malformed one; limits are `resolve`'s)."""
    ex = {k: v for k, v in msg.items() if k not in ("type", "action")}
    if bad := set(ex) - {"target", "kind", "profile", "size", "point", "dir", *PASS}:
        raise ValueError(f"disturb: unknown fields {sorted(bad)}")
    target, kind, prof = ex.get("target", "plate"), ex.get("kind"), ex.get("profile")
    if kind == "mass":
        if target != "plate":
            raise ValueError("disturb: a mass stands on the plate")
        return {"kind": "weight", "mass": ex.get("size", 0.1), **({"at": ex["point"]} if "point" in ex else {})}
    on = OF.get((str(target), str(kind)))
    if on is None:
        raise ValueError(f"disturb: target {target!r} × kind {kind!r}: one of {sorted(OF)} or a plate mass")
    if prof not in PROFILES:
        raise ValueError(f"disturb: profile {prof!r}: one of {list(PROFILES)}")
    if prof == "periodic":
        if on == "ball":
            raise ValueError("disturb: no periodic load on the ball")
        name = "chirp" if "f1" in ex else "sine"
        out: dict = {"kind": name}
    else:
        name = RECIPE[prof]
        out = {"kind": name}
        if prof == "hold" and "T" in ex:  # bounded: a push that rises and holds for T
            out = {"kind": "push", "hold": ex["T"], "rise": ex.get("rise", 0.15)}
            ex = {k: v for k, v in ex.items() if k not in ("T", "rise")}
        elif prof == "hold" and on == "base":
            raise ValueError("disturb: the table's hold needs a duration T (it would travel without end)")
    out["on"] = on
    if "size" in ex:
        out["size"] = ex["size"]
    for k in PASS:
        if k in ex:
            out[k] = ex[k]
    if "point" in ex and on in ("force",):
        out["at"] = ex["point"]
    if "dir" in ex:
        out["axis" if on == "torque" else "dir"] = ex["dir"]
    if on == "torque" and "axis" not in out:
        out["axis"] = "yaw"
    if on in ("force", "ball", "base") and name != "weight":
        out.setdefault("dir", [1, 0, 0] if on != "force" or prof != "impulse" else [0, 0, -1])
    return out


def expand(ev: dict) -> dict:
    """The primitive a resolved event is (the page's vocabulary: what a recipe means)."""
    if ev["kind"] == "weight":
        return {"target": "plate", "kind": "mass", "size": ev["mass"], "point": ev["at"]}
    on, shape = ev["on"], ev["shape"]
    prof = {"tap": "impulse", "push": "hold", "hold": "hold", "stream": "stream", "sine": "periodic", "chirp": "periodic", "wind": "noise"}[shape]
    p = {
        "target": "base" if on == "base" else "ball" if on == "ball" else "plate",
        "kind": "accel" if on == "base" else "torque" if on == "torque" else "force",
        "profile": prof,
        "size": ev["size"],
    }
    if on == "force":
        p["point"] = ev["at"]
    if on == "torque":
        p["dir"] = ev["axis"]
    elif "dir" in ev:
        p["dir"] = ev["dir"]
    for k in PASS:
        if k in ev:
            p[k] = ev[k]
    if shape == "push":
        p["T"], p["rise"] = ev["hold"], ev["rise"]
        p.pop("hold", None)
    return p


def phrase(ev: dict) -> str:
    """'Tap 0.04 N·s @ (30, −12)', 'Sine 1.8 Hz 2.1 N': the event in the shared words."""
    if ev["kind"] == "weight":
        return f"Weight {ev['mass']:g} kg @ ({ev['at'][0]:.0f}, {ev['at'][1]:.0f})".replace("-", "−")
    name = NAME.get((ev["shape"], ev["on"]), ev["kind"])
    if ev["shape"] == "push" and ev["on"] == "force" and ev.get("rise") == 0:
        name = "Step"
    s = f"{name} {ev['size']:.3g} {ev['unit']}"
    if ev["shape"] == "sine":
        s += f" {ev['f']:g} Hz"
    elif ev["shape"] == "chirp":
        s += f" {ev['f0']:g}–{ev['f1']:g} Hz"
    if ev["on"] == "force" and "at" in ev:
        s += f" @ ({ev['at'][0]:.0f}, {ev['at'][1]:.0f})"
    return s.replace("-", "−")
