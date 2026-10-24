"""The gear ratio as a what-if: other pulleys on the built gearbox (docs/mechanics.md §4, the ratio lever).

`SP2_GEAR="20:60,20:80"` (each stage's drive:driven teeth) puts other pulleys on every drive, through the
whole machine, in every process that reads the environment (lane / pool workers inherit it): the plant's
drives (balance/params.py drive -> armature, gear η·N, the kernel's N), the host's dynamics and budgets
(host/dynamics.py, host/plan.py, host/streambudget.py), the G474 firmware model's N (host/firmware.py) and the
Catch planners' crank-rate caps (catching/machine.py, catching/trial.py). rig.json stays as built: every
consumer reads the drive through `spec` / `ratio` instead of rig["gearbox"].

What changes with the teeth (the centre distances stay the CAD's 60 mm; the tensioner takes up the
difference): each stage's ratio, its open-belt geometry (twin/belt.py: wrap, teeth in mesh, length) and
the belt's volume (× its length), and the intermediate group's inertia: the driven pulley of stage 1
dominates it (80T: 25.5 mm pitch radius vs the 20T's 6.4 mm), so the group scales as (z/z_built)⁴, a
printed disc of the same face width (ASSUMED; the reflected intermediate is ~3 % of the drive's inertia at
the crank). The drive pulleys (20T) stay: their inertia split is not in rig.json, and every candidate
keeps them. A stage-2 driven pulley other than the built 80T is refused: it turns with the crank, and its
mass is in the crank's meshes (the CAD's 80T).
"""

from __future__ import annotations

import os

from twin.belt import open_belt

ENV = "SP2_GEAR"
# N -> the stage teeth that realise it on the built gearbox: one pulley swapped (stage 1's driven), the
# motor pulley, the output pulley, both centre distances and the tensioner kept
CANDIDATES = {8: "20:40,20:80", 9: "20:45,20:80", 10: "20:50,20:80", 12: "20:60,20:80", 14: "20:70,20:80",
              16: "20:80,20:80"}


def teeth(value: str | None = None) -> tuple[tuple[int, int], ...] | None:
    """((drive, driven) per stage) from `value` (default: the environment's SP2_GEAR); None: as built."""
    v = os.environ.get(ENV, "") if value is None else value
    if not v.strip():
        return None
    try:
        out = tuple(tuple(int(z) for z in s.split(":")) for s in v.split(","))
    except ValueError:
        raise ValueError(f"{ENV}={v!r}: want drive:driven teeth per stage, e.g. 20:60,20:80") from None
    if len(out) != 2 or any(len(s) != 2 or min(s) < 10 for s in out):
        raise ValueError(f"{ENV}={v!r}: want two stages of drive:driven teeth (≥ 10 each), e.g. 20:60,20:80")
    return out  # pyright: ignore[reportReturnType]


def stamp() -> str:
    """The what-if in force ('' as built): for caches keyed by the drive."""
    return os.environ.get(ENV, "").strip()


def spec(rig: dict, value: str | None = None) -> dict:
    """rig["gearbox"] with the what-if's pulleys (`value`, default the environment's); as built when none,
    or when they are the built ones (the same dict: bit-for-bit main)."""
    gb = rig.get("gearbox")
    want = teeth(value)
    if not gb or want is None:
        return gb
    built = tuple((s["z_drive"], s["z_driven"]) for s in gb["stages"])
    if want == built:
        return gb
    if any(w[0] != b[0] for w, b in zip(want, built)):
        raise ValueError(f"{ENV}: the drive pulleys stay {[b[0] for b in built]}T (their inertia is not split in rig.json)")
    if want[1][1] != built[1][1]:
        raise ValueError(f"{ENV}: the output pulley stays {built[1][1]}T (its mass is in the crank's meshes)")
    stages = []
    for (z1, z2), s in zip(want, gb["stages"]):
        geo = open_belt(z1, z2, s["pitch_mm"], s["center_mm"])
        stages.append({**s, "z_drive": z1, "z_driven": z2, "ratio": z2 / z1, **geo,
                       "belt_mm3": s["belt_mm3"] * geo["belt_len_mm"] / s["belt_len_mm"]})
    k = (want[0][1] / built[0][1]) ** 4
    groups = {**gb["groups"], "intermediate": {**gb["groups"]["intermediate"],
                                               "I_axis_mm5": gb["groups"]["intermediate"]["I_axis_mm5"] * k}}
    return {**gb, "ratio": float(stages[0]["ratio"] * stages[1]["ratio"]), "stages": stages, "groups": groups,
            "what_if": ",".join(f"{a}:{b}" for a, b in want)}


def ratio(rig: dict) -> float:
    """The gearbox's N, the what-if's where one is in force."""
    return float(spec(rig)["ratio"])
