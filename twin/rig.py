"""Catalog -> kinematic rig: rigid bodies per leg + joint axes from geometry.

Leg chain (verified on isolated per-solid renders, docs/process/):
base --A(motor)--> crank --Rc--> crank_yoke --R1--> rod --Rr--> rod_yoke
--R2--> fork --R3--> mount. Rc+R1 form the lower U-joint, Rr+R2+R3 the
upper gimbal; every passive joint is a 608 bearing seat (r = 11.05 mm) in
the printed parts.

The CAD does not assemble the mounts onto the moving plate: each is bolted
here through its 3-hole pattern (mating.py), which makes R3 vertical. Home is
the level platform at the height where every crank sits at its CAD angle
(horizontal); `mount` maps a mount from its CAD placement to home.

Axis sign conventions (they define the sign of each joint angle):
A gearbox->hub (outward), Rc pivot->lower, R1 and R2 along A, Rr lower->upper,
R3 along Rr. Positive angles follow the right-hand rule about these.
"""

from __future__ import annotations

import numpy as np

from .camera import camera_rig
from .catalog import line_dist
from .features import cylinder_axes
from .mating import bolt_mount, plate_holes
from .step_parts import Part

CHAIN = ["A", "Rc", "R1", "Rr", "R2", "R3"]
BODIES = ["crank", "crank_yoke", "rod", "rod_yoke", "fork", "mount"]
NOT_PARALLEL_COS = 0.99  # |cos| above this counts as the same direction
AXES_MEET_MM = 0.01  # joint axes must pass this close to their common center
COAXIAL_MM = 0.05  # paired halves must share their bearing axis


def _axis(p: Part, skip_dir=None) -> tuple[np.ndarray, np.ndarray]:
    """Largest-area cylinder axis (point, unit dir), optionally the largest
    one not parallel to skip_dir."""
    for g in cylinder_axes(p.solid):
        if skip_dir is None or abs(g["dir"] @ skip_dir) < NOT_PARALLEL_COS:
            return g["foot"], g["dir"]
    raise ValueError(f"no suitable cylinder axis on part {p.id}")


def _orient(axis, ref) -> tuple[np.ndarray, np.ndarray]:
    p, d = axis
    return p, (d if d @ ref > 0 else -d)


def closest_point(axes) -> tuple[np.ndarray, float]:
    """Least-squares point nearest to all lines; returns (point, rms dist)."""
    m, b = np.zeros((3, 3)), np.zeros(3)
    for p, d in axes:
        proj = np.eye(3) - np.outer(d, d)
        m += proj
        b += proj @ p
    if np.linalg.cond(m) > 1e8:
        raise ValueError("joint axes are (nearly) parallel: no unique center")
    x = np.linalg.solve(m, b)
    rms = float(np.sqrt(np.mean([line_dist(x, p, d) ** 2 for p, d in axes])))
    return x, rms


def _deg(u, v) -> float:
    return float(np.degrees(np.arccos(min(1.0, abs(u @ v)))))


def leg_rig(by_name: dict[str, Part], root: str, a_axis) -> dict:
    """Joint axes (home world coordinates) + derived RUS geometry of one leg."""

    def part(name: str) -> Part:
        if f"{root}/{name}" not in by_name:
            raise ValueError(f"missing part {root}/{name}")
        return by_name[f"{root}/{name}"]

    a_pt, a_dir = a_axis
    rc = _axis(part("crank/shaft"))
    rr = _axis(part("rod/rod"))
    r1 = _orient(_axis(part("crank_yoke/clamp_a"), rc[1]), a_dir)
    r2 = _orient(_axis(part("rod_yoke/clamp_a"), rr[1]), a_dir)
    r3 = _axis(part("mount/plate_lower"))
    for half, ax, skip in (("crank_yoke/clamp_b", r1, rc[1]), ("rod_yoke/clamp_b", r2, rr[1])):
        p, d = _axis(part(half), skip)
        if _deg(d, ax[1]) > 0.1 or line_dist(p, *ax) > COAXIAL_MM:
            raise ValueError(f"{root}/{half} bearing not coaxial with its pair")

    lower, lower_rms = closest_point([rc, r1])
    upper, upper_rms = closest_point([rr, r2, r3])
    for what, rms in (("lower", lower_rms), ("upper", upper_rms)):
        if rms > AXES_MEET_MM:
            raise ValueError(f"{root}: {what} joint axes miss by {rms:.4f} mm")
    pivot = a_pt + ((lower - a_pt) @ a_dir) * a_dir
    rc = _orient(rc, lower - pivot)
    rr = _orient(rr, upper - lower)
    r3 = _orient(r3, rr[1])
    # Idealize: passive axes pass exactly through their joint centers.
    axes = {
        "A": (a_pt, a_dir),
        "Rc": (lower, rc[1]),
        "R1": (lower, r1[1]),
        "Rr": (upper, rr[1]),
        "R2": (upper, r2[1]),
        "R3": (upper, r3[1]),
    }
    return {
        "joints": [{"name": n, "point": axes[n][0], "dir": axes[n][1]} for n in CHAIN],
        "lower": lower,
        "upper": upper,
        "pivot": pivot,
        "crank_len": float(np.linalg.norm(lower - pivot)),
        "rod_len": float(np.linalg.norm(upper - lower)),
        "check": {
            "lower_axes_rms_mm": lower_rms,
            "upper_axes_rms_mm": upper_rms,
            "A_vs_R1_deg": _deg(a_dir, r1[1]),
            "A_vs_Rc_deg": _deg(a_dir, rc[1]),
            "Rr_vs_R3_deg": _deg(rr[1], r3[1]),
        },
    }


def home_heave(info: dict, bolt: dict) -> float:
    """Plate lift (mm, from its CAD height) that closes the leg with the
    crank at its CAD angle: |U + dz·z - lower| = rod length, upper root."""
    v = bolt["R"] @ info["upper"] + bolt["t"] - info["lower"]
    disc = v[2] ** 2 - v @ v + info["rod_len"] ** 2
    if disc < 0:
        raise ValueError("bolted mount out of reach with the crank at its CAD angle")
    return float(-v[2] + np.sqrt(disc))


def build_rig(parts: list[Part], catalog: dict) -> dict:
    names = {pid: e["name"] for pid, e in catalog["parts"].items()}
    by_name = {names[p.id]: p for p in parts}
    by_id = {p.id: p for p in parts}
    holes, under, up = plate_holes(by_name["platform/moving_plate"])
    legs, moving, bolts = [], set(), []
    for i, g in enumerate(catalog["legs"]):
        root = f"legs/leg_{i}"
        info = leg_rig(by_name, root, g["A"])
        bodies = {b: sorted(pid for pid, n in names.items() if n.startswith(f"{root}/{b}/")) for b in BODIES}
        bodies["crank"].extend(g["output_ids"])  # gearbox output turns with the crank
        moving.update(pid for ids in bodies.values() for pid in ids)
        bolts.append(bolt_mount([by_id[pid] for pid in bodies["mount"]], holes, under, up, info["joints"][-1]["dir"]))
        # ADR-0009: leg i's drive is CAN address i + 1 (bus (motor_id - 1) // 3: FDCAN2 = 1-3, FDCAN1 = 4-6), #906
        legs.append(
            {"index": i, "motor_id": i + 1, **info, "bodies": bodies, **({"drive": g["drive"]} if "drive" in g else {})}
        )
    seats = {tuple(np.round(b["triplet"], 3)) for b in bolts}
    if len(seats) != len(legs):
        raise ValueError(f"mounts share plate hole triangles: {sorted(seats)}")
    lifts = [home_heave(info, b) for info, b in zip(legs, bolts, strict=True)]
    if max(lifts) - min(lifts) > 1e-6:
        raise ValueError(f"legs disagree on the home height: {lifts}")
    lift = float(np.mean(lifts))
    for g, b in zip(legs, bolts, strict=True):
        g["mount"] = {"R": b["R"], "t": b["t"] + [0, 0, lift]}
        g["check"]["hole_fit_mm"] = b["hole_fit_mm"]
        g["plate_holes"] = b["holes"]  # its bolt-hole triangle, plate at CAD height
        rod = g["mount"]["R"] @ g["upper"] + g["mount"]["t"] - g["lower"]
        g["check"]["home_Rr_vs_R3_deg"] = _deg(rod / np.linalg.norm(rod), b["R"] @ g["joints"][-1]["dir"])
    platform = sorted(pid for pid, n in names.items() if n.startswith("platform/"))
    zero = {
        "R": np.eye(3),
        "t": np.array([0.0, 0.0, lift]),
    }  # the platform at pose 0: the CAD export's placement, lifted
    return {
        "chain": CHAIN,
        "bodies": BODIES,
        "note": "legs CCW from +X by crank azimuth; motor_id = leg + 1 (the CAN address, ADR-0009; not measured: the bench's legmap is calibration's)",
        "frame": sorted(pid for pid in names if pid not in moving and pid not in platform),
        "platform": {
            "ids": platform,
            "zero_placement": zero,
            "center": np.mean([g["mount"]["R"] @ g["upper"] + g["mount"]["t"] for g in legs], axis=0),
        },
        "legs": legs,
        "camera": camera_rig(
            by_name["frame/camera/board"], by_name["frame/cover"], by_name["platform/moving_plate"], lift
        ),
    }
