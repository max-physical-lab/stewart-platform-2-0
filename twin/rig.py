"""Parts -> kinematic rig: rigid bodies per leg + joint axes from geometry.

Leg chain (verified on isolated per-solid renders): base --A(motor)--> crank --Rc--> crank_yoke --R1--> rod
--Rr--> rod_yoke --R2--> fork --R3--> mount (rigid with the platform).
Rc+R1 form the lower U-joint, Rr+R2+R3 the upper spherical joint; every
passive joint is a 608 bearing seat (r=11.05 mm) in the printed parts.

Body membership comes from the Shapr3D sub-assembly label plus a volume
fingerprint; every solid must match exactly one rule or the build fails.
"""

from __future__ import annotations

import numpy as np

from .features import cylinder_axes
from .step_parts import Part

CHAIN = ["A", "Rc", "R1", "Rr", "R2", "R3"]
BODIES = ["crank", "crank_yoke", "rod", "rod_yoke", "fork", "mount"]

# (sub-assembly label prefix, volume mm^3) -> (body, part name)
LEG_RULES = [
    ("SOLID", 12258, "crank", "hub"),
    ("曲柄", 1409, "crank", "crank_shaft"),
    ("曲柄", 814, "crank", "crank_sleeve"),
    ("曲柄", 7875, "crank_yoke", "crank_clamp"),
    ("COMPOUND", 2335, "rod", "rod_end_plate"),
    ("COMPOUND", 2823, "rod", "rod"),
    ("COMPOUND", 814, "rod", "rod_sleeve"),
    ("COMPOUND", 7875, "rod_yoke", "rod_clamp"),
    ("COMPOUND", 53, "fork", "fork_spacer"),
    ("頂部", 1409, "fork", "fork_half"),
    ("頂部", 3844, "mount", "mount_plate"),
    ("頂部", 1281, "mount", "mount_core"),
]
VOL_TOL = 0.01  # relative


def _match(label: str, vol: float):
    hits = [r for r in LEG_RULES
            if label.startswith(r[0]) and abs(vol - r[1]) <= VOL_TOL * r[1]]
    if len(hits) != 1:
        raise ValueError(f"{label} vol={vol:.0f}: {len(hits)} rule matches")
    return hits[0][2], hits[0][3]


def _top(p: Part) -> str:
    return p.path[1] if len(p.path) > 1 else ""


def classify(parts: list[Part]) -> dict:
    """Sort solids into frame / platform / per-leg bodies; name every solid."""
    frame, platform, gears, names = [], [], [], {}
    legs: dict[int, dict[str, list[Part]]] = {}
    for p in parts:
        top = _top(p)
        if top == "Arms":
            k = int(p.id.split("-")[2])  # instance index under "Arms"
            body, name = _match(p.path[-1], p.solid.volume)
            legs.setdefault(k, {b: [] for b in BODIES})[body].append(p)
            names[p.id] = f"{body}.{name}"
        elif top == "Gears":
            gears.append(p)  # assigned to a leg's crank by axis proximity
        elif top == "COMPOUND":
            # unnamed in Shapr3D: 220 mm top disk vs 100 mm deck inside base
            is_top = p.solid.bounding_box().size.X > 150
            (platform if is_top else frame).append(p)
            names[p.id] = "platform.top_disk" if is_top else "frame.center_deck"
        else:
            frame.append(p)
            names[p.id] = f"frame.{top.lower()}"
    if len(legs) != 6 or len(gears) != 6:
        raise ValueError(f"expected 6 legs/6 gears, got {len(legs)}/{len(gears)}")
    return {"frame": frame, "platform": platform, "legs": legs,
            "gears": gears, "names": names}


def _axis(p: Part, skip_parallel_to=None) -> tuple[np.ndarray, np.ndarray]:
    """Largest-area cylinder axis (point, unit dir); optionally the largest
    one not parallel to a given direction."""
    for g in cylinder_axes(p.solid):
        d = np.array(g["dir"])
        if skip_parallel_to is not None and abs(d @ skip_parallel_to) > 0.99:
            continue
        return np.array(g["foot"]), d
    raise ValueError(f"no suitable axis on {p.id}")


def closest_point(axes: list[tuple[np.ndarray, np.ndarray]]) -> tuple[np.ndarray, float]:
    """Least-squares point nearest to all lines; returns (point, rms dist)."""
    m, b = np.zeros((3, 3)), np.zeros(3)
    for p, d in axes:
        proj = np.eye(3) - np.outer(d, d)
        m += proj
        b += proj @ p
    x = np.linalg.solve(m, b)
    rms = np.sqrt(np.mean([np.sum(((np.eye(3) - np.outer(d, d)) @ (x - p)) ** 2)
                           for p, d in axes]))
    return x, float(rms)


def _named(body: list[Part], names: dict, suffix: str) -> Part:
    return next(p for p in body if names[p.id].endswith(suffix))


def _line_dist(x: np.ndarray, p: np.ndarray, d: np.ndarray) -> float:
    return float(np.linalg.norm((np.eye(3) - np.outer(d, d)) @ (x - p)))


def leg_joints(leg: dict[str, list[Part]], gears: dict[str, tuple], names: dict) -> dict:
    """Joint axes in home (world) coordinates + derived RUS geometry.

    `gears` maps gear part -> its axis; the gearbox (simplified to one solid
    in CAD) rides on the motor axis A and turns with the crank.
    """
    hub = _named(leg["crank"], names, ".hub")
    c = hub.solid.center()
    hc = np.array([c.X, c.Y, c.Z])
    gear = min(gears, key=lambda g: _line_dist(hc, *gears[g]))
    leg["crank"].append(gear)
    names[gear.id] = "crank.gearbox"

    rc = _axis(_named(leg["crank"], names, ".crank_shaft"))
    rr = _axis(_named(leg["rod"], names, ".rod"))
    axes = {
        "A": gears[gear],
        "Rc": rc,
        "R1": _axis(_named(leg["crank_yoke"], names, ".crank_clamp"), rc[1]),
        "Rr": rr,
        "R2": _axis(_named(leg["rod_yoke"], names, ".rod_clamp"), rr[1]),
        "R3": _axis(_named(leg["mount"], names, ".mount_plate")),
    }
    lower, lower_rms = closest_point([axes["Rc"], axes["R1"]])
    upper, upper_rms = closest_point([axes["Rr"], axes["R2"], axes["R3"]])
    # Idealize: passive axes pass exactly through their joint centers (the
    # CAD misses by ~1e-3 mm; the raw rms is kept in "check").
    for n in ("Rc", "R1"):
        axes[n] = (lower, axes[n][1])
    for n in ("Rr", "R2", "R3"):
        axes[n] = (upper, axes[n][1])
    a_pt, a_dir = axes["A"]
    # crank pivot = foot of the lower joint center on the motor axis
    pivot = a_pt + ((lower - a_pt) @ a_dir) * a_dir
    deg = lambda u, v: float(np.degrees(np.arccos(min(1.0, abs(u @ v)))))
    return {
        "joints": [{"name": n, "point": axes[n][0].round(4).tolist(),
                    "dir": axes[n][1].round(6).tolist()} for n in CHAIN],
        "lower": lower.round(4).tolist(), "upper": upper.round(4).tolist(),
        "pivot": pivot.round(4).tolist(),
        "crank_len": round(float(np.linalg.norm(lower - pivot)), 4),
        "rod_len": round(float(np.linalg.norm(upper - lower)), 4),
        "check": {  # geometric sanity, reported not enforced
            "lower_axes_rms_mm": round(lower_rms, 4),
            "upper_axes_rms_mm": round(upper_rms, 4),
            "A_vs_R1_deg": round(deg(a_dir, axes["R1"][1]), 3),
            "A_vs_Rc_deg": round(deg(a_dir, axes["Rc"][1]), 3),
            "Rr_vs_R3_deg": round(deg(axes["Rr"][1], axes["R3"][1]), 3),
        },
    }


def build_rig(parts: list[Part]) -> dict:
    c = classify(parts)
    names = c["names"]
    gears = {g: _axis(g) for g in c["gears"]}  # tooth faces: compute once
    legs = []
    for k in sorted(c["legs"]):
        leg = c["legs"][k]
        info = leg_joints(leg, gears, names)
        info["bodies"] = {b: [p.id for p in leg[b]] for b in BODIES}
        legs.append(info)
    # Order legs CCW from +X by crank pivot azimuth (no wiring info in CAD).
    legs.sort(key=lambda g: np.arctan2(g["pivot"][1], g["pivot"][0]) % (2 * np.pi))
    for i, g in enumerate(legs):
        g["index"] = i
        for b, ids in g["bodies"].items():
            for pid in ids:
                names[pid] = f"leg{i}.{names[pid]}"
    mounts = [pid for g in legs for pid in g["bodies"]["mount"]]
    plat = [p.id for p in c["platform"]] + mounts
    center = np.mean([g["upper"] for g in legs], axis=0)
    return {
        "chain": CHAIN, "bodies": BODIES,
        "frame": [p.id for p in c["frame"]],
        "platform": {"ids": plat, "center": center.round(4).tolist()},
        "legs": legs, "names": names,
    }
