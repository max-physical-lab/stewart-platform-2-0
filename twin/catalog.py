"""Parts -> catalog: a hierarchical name, CAD color and finish per solid.

Organization (every solid gets exactly one name, or the build fails):

    frame/{base_plate, top_plate, center_ring, cover, walls/wall_i}
    frame/camera/{board, screw_i, set_screw, header_5pin, header_2pin}
    legs/leg_i/drive/{motor/…, motor_block, gearbox}
    legs/leg_i/{crank, crank_yoke, rod, rod_yoke, fork, mount}/…
    platform/moving_plate         (frame/cover and moving_plate are see-through)

Leg-level groups equal the kinematic bodies (see rig.py); drive/ is static
except the gearbox output, which turns with the crank. Legs are indexed CCW
from +X by crank azimuth; nothing in CAD says which CAN id drives which leg.
"""

from __future__ import annotations

import re
from collections import Counter

import numpy as np

from .features import cylinder_axes
from .step_parts import Part

SUFFIX = re.compile(r"\s*\(\d+\)$")
FINGERPRINT_VOL_TOL = 0.01  # relative: a catalog rule's volume against a part's

# owner path below an arm (instance suffix stripped) -> (volume, group, name)
ARM_RULES = {
    ("",): [(12258, "crank", "hub")],
    ("曲柄",): [(1409, "crank", "shaft"), (814, "crank", "sleeve"),
              (7875, "crank_yoke", "clamp")],
    ("連桿", ""): [(2335, "rod", "end_plate"), (2823, "rod", "rod"), (814, "rod", "sleeve"),
                 (7875, "rod_yoke", "clamp"), (53, "fork", "spacer")],
    ("連桿", "頂部"): [(1409, "fork", "half"), (3844, "mount", "plate"), (1281, "mount", "core")],
}
SUPPORT_RULES = [(196253, "base_plate"), (97422, "top_plate"), (13493, "center_ring"),
                 (34094, "wall")]
MOTOR_PARTS = {"42_Steeper": "stepper", "SERVO42D": "driver_housing",
               "SERVO42D_PCB": "driver_pcb", "5mm-Shift_D-Shift": "shaft",
               "Space_7x3x3": "standoff", "pan cross head_am_B18.6.7M - M3 x 0.5 x 30 "
               "Type I Cross Recessed PHMS --30N": "screw"}

# camera.step (ELP-USBFHD01M-L21 vendor model, unnamed bodies): volume -> leaf.
# board = PCB + lens holder + lens (one solid); screws hold the lens holder.
CAMERA_RULES = [(5697.3, "board"), (33.1, "screw"), (15.3, "set_screw"),
                (124.7, "header_5pin"), (79.7, "header_2pin")]

FINISHES = {  # PBR presets; colors always come from the CAD
    "matte": {"roughness": 0.7, "metalness": 0.0},   # printed / plastic parts
    "satin": {"roughness": 0.45, "metalness": 0.1},  # grey plates
    "rod": {"roughness": 0.3, "metalness": 0.0},
    "metal": {"roughness": 0.35, "metalness": 0.85},  # screws, shafts, standoffs
    "bearing": {"roughness": 0.3, "metalness": 0.9},  # 608ZZ (twin/bearings.py)
    "motor": {"roughness": 0.5, "metalness": 0.5},
    "pcb": {"roughness": 0.6, "metalness": 0.0},
    "clear": {"roughness": 0.1, "metalness": 0.0, "opacity": 0.3},  # "(transparent)"
}
TRANSPARENT_TAG = "(transparent)"  # Shapr3D body-name marker set by the user
MOTOR_FINISH = {"stepper": "motor", "driver_housing": "motor", "driver_pcb": "pcb",
                "driver_pcb_part": "pcb", "shaft": "metal", "screw": "metal",
                "standoff": "metal"}
OTHER_FINISH = {"rod": "rod", "shaft": "rod", "center_ring": "satin",
                "screw": "metal", "set_screw": "metal"}


def finish_of(name: str, body: str) -> str:
    if TRANSPARENT_TAG in body:
        return "clear"
    table = MOTOR_FINISH if "/drive/motor/" in name else OTHER_FINISH
    return table.get(_leaf(name), "matte")


def slug(body: str) -> str:
    """CAD body name -> catalog leaf: 'moving plate(transparent)' -> 'moving_plate'."""
    return re.sub(r"\W+", "_", base(body.replace(TRANSPARENT_TAG, ""))).strip("_").lower()


def base(label: str) -> str:
    return SUFFIX.sub("", label)


def center(p: Part) -> np.ndarray:
    c = p.solid.center()
    return np.array([c.X, c.Y, c.Z])


def line_dist(x, p, d) -> float:
    v = x - p
    return float(np.linalg.norm(v - (v @ d) * d))


def by_volume(rules, vol: float, what: str):
    hits = [r for r in rules if abs(vol - r[0]) <= FINGERPRINT_VOL_TOL * r[0]]
    if len(hits) != 1:
        raise ValueError(f"{what} vol={vol:.0f}: {len(hits)} rule matches")
    return hits[0]


def assign(items, legs, key) -> dict:
    """One-to-one: each item to the leg minimizing key(item, leg)."""
    out = {id(it): min(range(len(legs)), key=lambda i: key(it, legs[i])) for it in items}
    if sorted(out.values()) != list(range(len(legs))):
        raise ValueError(f"ambiguous leg assignment: {sorted(out.values())}")
    return out


def _srgb(c) -> str:
    """Linear RGB (OCCT) -> sRGB hex (what the CAD shows)."""
    enc = [12.92 * x if x <= 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055 for x in c]
    return "#" + "".join(f"{round(min(1, max(0, x)) * 255):02x}" for x in enc)


def top(p: Part) -> str:
    """Top-level group label below the root assembly."""
    return p.path[1] if len(p.path) > 1 else ""


def build_catalog(all_parts: list[Part]) -> dict:
    main = [p for p in all_parts if not p.ns]  # main STEP; accessories below
    legs = _arm_legs(main)
    names: dict[str, str] = {}
    _name_legs(legs, main, names)
    _name_frame(main, names)
    _name_cameras(all_parts, names)
    _check_names(all_parts, names)
    entries = {p.id: {"name": names[p.id], "color": _srgb(p.color), "cad_body": p.body,
                      "finish": finish_of(names[p.id], p.body)}
               for p in all_parts}
    return {"finishes": FINISHES, "parts": entries, "legs": legs}


def _arm_legs(parts: list[Part]) -> list[dict]:
    """One leg per arm: its hub, the gearbox whose bore points at that hub, and the motor axis
    A (foot, direction gearbox -> hub). Legs are sorted CCW by hub azimuth."""
    arms: dict[int, list] = {}
    for p in parts:
        if top(p) == "Arms":
            owner = tuple(base(s) for s in p.path[3:])
            rule = by_volume(ARM_RULES.get(owner, []), p.solid.volume, "/".join(p.path))
            arms.setdefault(p.idx[2], []).append((p, rule[1], rule[2]))
    hubs = [_only([p for p, _, n in arms[k] if n == "hub"], f"hub of arm {k}")
            for k in sorted(arms)]
    gears = [p for p in parts if top(p) == "Gears"]
    if len(hubs) != 6 or len(gears) != 6:
        raise ValueError(f"expected 6 arms/6 gearboxes, got {len(hubs)}/{len(gears)}")

    # Motor axis A per arm: gearbox bore axis, oriented gearbox -> hub.
    gax = {id(g): cylinder_axes(g.solid)[0] for g in gears}
    g_of = assign(gears, hubs, lambda g, h: line_dist(center(h), gax[id(g)]["foot"],
                                                    gax[id(g)]["dir"]))
    legs = []
    for k, hub in zip(sorted(arms), hubs, strict=True):
        gear = next(g for g in gears if hubs[g_of[id(g)]] is hub)
        d = gax[id(gear)]["dir"]
        d = d if (center(hub) - center(gear)) @ d > 0 else -d
        legs.append({"arm": arms[k], "hub": hub, "gearbox": gear, "output_ids": [gear.id],
                     "A": (gax[id(gear)]["foot"], d)})
    legs.sort(key=lambda g: np.arctan2(*center(g["hub"])[1::-1]) % (2 * np.pi))
    return legs


def _name_legs(legs: list[dict], parts: list[Part], names: dict) -> None:
    """Drive group (gearbox, motor block, stepper motor) and arm parts of each leg."""
    motors: dict[tuple, list[Part]] = {}
    for p in parts:
        if top(p) == "Motors":
            motors.setdefault(p.idx[:3], []).append(p)
    steppers = {k: _only([p for p in v if base(p.path[-1]) == "42_Steeper"], f"stepper {k}")
                for k, v in motors.items()}
    blocks = [p for p in parts if top(p) == "Bases"]
    m_of = assign(list(steppers.values()), legs, _axis_dist)
    b_of = assign(blocks, legs, _axis_dist)

    for i, g in enumerate(legs):
        root = f"legs/leg_{i}"
        names[g["gearbox"].id] = f"{root}/drive/gearbox"
        for b in blocks:
            if b_of[id(b)] == i:
                names[b.id] = f"{root}/drive/motor_block"
        for key, st in steppers.items():
            if m_of[id(st)] == i:
                _name_motor(motors[key], f"{root}/drive/motor", names)
        _name_arm(g, root, names)


def _axis_dist(x: Part, leg: dict) -> float:
    """Distance from a part's center to the leg's motor axis."""
    return line_dist(center(x), *leg["A"])


def _name_frame(parts: list[Part], names: dict) -> None:
    """Static frame (base plate, top plate, center ring, cover, walls), the moving plate."""
    walls = []
    for p in parts:
        if top(p) == "Supports":
            name = by_volume(SUPPORT_RULES, p.solid.volume, "Supports")[1]
            if name == "wall":
                walls.append(p)
            else:
                names[p.id] = f"frame/{name}"
        elif top(p) == "" and len(p.path) == 2:  # unnamed top-level compound
            # named in Shapr3D: "moving plate" (platform) and "cover" (on the base)
            names[p.id] = {"moving_plate": "platform/moving_plate",
                           "cover": "frame/cover"}[slug(p.body)]
    walls.sort(key=lambda w: np.arctan2(*center(w)[1::-1]) % (2 * np.pi))
    for i, w in enumerate(walls):
        names[w.id] = f"frame/walls/wall_{i}"


def _name_cameras(all_parts: list[Part], names: dict) -> None:
    cam: dict[str, list[Part]] = {}
    for p in all_parts:
        if p.ns == "cam":
            cam.setdefault(by_volume(CAMERA_RULES, p.solid.volume, "camera")[1], []).append(p)
    for leaf, items in cam.items():
        _numbered(items, f"frame/camera/{leaf}", names)


def _check_names(parts: list[Part], names: dict) -> None:
    """Every solid has exactly one name and a CAD color, or the build fails."""
    missing = [p.id for p in parts if p.id not in names]
    counts = Counter(names.values())
    dups = [n for n, c in counts.items() if c > 1]
    if missing or dups:
        raise ValueError(f"unnamed parts {missing[:5]}, duplicate names {dups[:5]}")
    if any(p.color is None for p in parts):
        raise ValueError("solids without CAD color")


def _only(items: list, what: str):
    if len(items) != 1:
        raise ValueError(f"expected exactly one {what}, found {len(items)}")
    return items[0]


def _leaf(name: str) -> str:
    return re.sub(r"(_[a-z]|_\d+)$", "", name.rsplit("/", 1)[-1])


def _numbered(items: list[Part], prefix: str, names: dict) -> None:
    for n, p in enumerate(sorted(items, key=lambda p: (p.idx, p.j))):
        names[p.id] = f"{prefix}_{n}" if len(items) > 1 else prefix


def _name_motor(solids: list[Part], root: str, names: dict) -> None:
    kinds: dict[str, list[Part]] = {}
    for p in solids:
        kinds.setdefault(MOTOR_PARTS[base(p.path[-1])], []).append(p)
    for kind, items in kinds.items():
        if kind == "driver_pcb":  # board = largest solid, then its parts
            items = sorted(items, key=lambda p: -p.solid.volume)
            names[items[0].id] = f"{root}/driver_pcb"
            _numbered(items[1:], f"{root}/driver_pcb_part", names)
        else:
            _numbered(items, f"{root}/{kind}", names)


def _name_arm(g: dict, root: str, names: dict) -> None:
    groups: dict[tuple, list[Part]] = {}
    for p, body, name in g["arm"]:
        groups.setdefault((body, name), []).append(p)
    for (body, name), items in groups.items():
        if len(items) == 1:
            names[items[0].id] = f"{root}/{body}/{name}"
            continue
        # pairs: mount plates by height (11 mm apart); the other halves are
        # mirror images across a plane, so position cannot order them
        # robustly — use the CAD solid index, identical on every instance.
        key = (lambda p: center(p)[2]) if body == "mount" else (lambda p: p.j)
        tags = ("lower", "upper") if body == "mount" else ("a", "b")
        for tag, p in zip(tags, sorted(items, key=key), strict=True):
            names[p.id] = f"{root}/{body}/{name}_{tag}"
