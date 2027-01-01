"""Full belt gearbox (cad/full_gearbox.step) -> six detailed drives in the twin.

The simplified CAD models each drive as two solids: `drive/motor_block`
(the printed base, same solid as the gearbox Base) and `drive/gearbox`
(an envelope of the output pulley). Here the real gearbox replaces them:

  motor shaft -> motor pulley (20T) -> belt 1 -> intermediate (80T|20T, on a
  fixed 6 mm axle) -> belt 2 -> output pulley (80T) -> crank hub,

with the output coaxial with the motor (axis A). Both stages are open belts,
so every pulley turns the same way as the crank. Tooth counts and pitch are
measured from the tooth profiles, not taken from the drawing title.

Placement: the gearbox Base is registered onto each leg's motor_block by
their principal inertia frames; the sign ambiguity is resolved by mapping
the output axis onto A (output face toward the crank hub). The two legs of
a pair are mirror images, so on one of them the fit is a reflection and the
whole gearbox is built mirrored.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
from dataclasses import replace
from importlib.metadata import version
from pathlib import Path

import numpy as np
from build123d import Solid
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2, gp_Dir, gp_Pln, gp_Pnt, gp_Trsf

from hwc.ops import durable
from source import float_env
from source.closure import code_fingerprint, imports

from .catalog import slug
from .features import cylinder_axes
from .mass import solid_props
from .step_parts import Part, load_parts

GT2_PLD = 0.254  # mm, GT2 pitch line below the tip (OD = z·p/π − 2·PLD)
FIT_MM = 0.05  # registration residual allowed (mm)
FIT_DEG = 0.2  # and axis direction error (deg)
VERT_MM = 0.5  # median vertex match (right flip ~0.06 mm, wrong ones > 4 mm)
ID_BASE = 100  # detailed parts get ids "1<leg>-…", clear of the CAD tree

# (body slug, volume mm³) -> role; the gearbox has no other way to tell
# its two "Part 1"/"Part 2" bodies apart.
ROLES = [
    ("base", 145530.0, "base"),
    ("part_1", 3491.1, "motor_pulley"),
    ("part_2", 28331.6, "intermediate"),
    ("part_3", 37939.5, "output"),
    ("part_1", 1384.8, "tensioner_arm"),
    ("part_2", 135.7, "tensioner_spacer"),
]
ROLE_VOL_TOL = 0.01  # relative: a named gearbox body's volume against its role's ROLES entry


def _role(p: Part) -> str:
    s = slug(p.body)
    for name, vol, role in ROLES:
        if s == name and abs(p.solid.volume - vol) <= ROLE_VOL_TOL * vol:
            return role
    return s


def _section(solid: Solid, p0, n, per_edge: int = 60) -> np.ndarray:
    sec = BRepAlgoAPI_Section(solid.wrapped, gp_Pln(gp_Pnt(*p0), gp_Dir(*n)))
    sec.Build()
    pts, ex = [], TopExp_Explorer(sec.Shape(), TopAbs_EDGE)
    while ex.More():
        c = BRepAdaptor_Curve(TopoDS.Edge(ex.Current()))
        for t in np.linspace(c.FirstParameter(), c.LastParameter(), per_edge):
            q = c.Value(t)
            pts.append((q.X(), q.Y(), q.Z()))
        ex.Next()
    return np.array(pts)


def teeth(solid: Solid, foot: np.ndarray, axis: np.ndarray, h: float) -> dict | None:
    """Tooth count and tip radius of the toothed band crossing height h
    along the axis: FFT of the outer profile r(φ); None if not toothed."""
    pts = _section(solid, foot + h * axis, axis)
    if not len(pts):
        return None
    e1 = np.cross(axis, [1, 0, 0] if abs(axis[0]) < 0.9 else [0, 1, 0])
    e1 /= np.linalg.norm(e1)
    rel = pts - foot
    x, y = rel @ e1, rel @ np.cross(axis, e1)
    r, a = np.hypot(x, y), np.arctan2(y, x)
    keep = r > r.max() - 2.0  # outer boundary only
    bins = ((a[keep] + np.pi) / (2 * np.pi) * 3600).astype(int) % 3600
    prof = np.full(3600, np.nan)
    np.fmax.at(prof, bins, r[keep])
    ok = ~np.isnan(prof)
    if ok.sum() < 1800:
        return None
    prof = np.interp(np.arange(3600), np.flatnonzero(ok), prof[ok], period=3600)
    spec = np.abs(np.fft.rfft(prof - prof.mean()))
    z = int(np.argmax(spec[5:400]) + 5)
    if prof.max() - prof.min() < 0.3 or spec[z] < 5 * np.median(spec[5:400]):
        return None  # round, not toothed
    return {"z": z, "tip_r": float(prof.max()), "root_r": float(prof.min())}


def _bands(solid: Solid, foot, axis, lo: float, hi: float) -> list[dict]:
    """Toothed bands along [lo, hi] (0.5 mm scan), each with its extent."""
    out = []
    for h in np.arange(lo + 0.1, hi, 0.5):
        t = teeth(solid, foot, axis, h)
        if t and out and out[-1]["z"] == t["z"] and h - out[-1]["hi"] < 0.6:
            out[-1]["hi"] = h
        elif t:
            out.append({**t, "lo": h, "hi": h})
    return out


def _principal(solid: Solid):
    v, c, inertia = solid_props(solid.wrapped)
    w, e = np.linalg.eigh(inertia)
    return v, c, w, e


def _vertices(solid: Solid) -> np.ndarray:
    return np.array([(v.X, v.Y, v.Z) for v in solid.vertices()])


def register(src: Solid, dst: Solid, axis_src, axis_dst, proper: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """Isometry (R, t) taking src onto the congruent dst (det R = -1 when
    dst is a mirror copy): of the 8 principal-frame flips, the one that maps
    the oriented line axis_src onto axis_dst ((foot, dir) each) AND every
    vertex of src onto a vertex of dst (median distance; the axis alone cannot
    tell a turn of 180° about itself). Two flips passing both = a symmetric
    base: refused. proper: rotations only (one printed part copied onto
    mirror-symmetric CAD instances, mirror copies included)."""
    vs, cs, ws, es = _principal(src)
    vd, cd, wd, ed = _principal(dst)
    if abs(vs - vd) > 0.005 * vd or np.max(np.abs(ws - wd) / wd) > 0.01:
        raise ValueError(f"solids not congruent: V {vs:.0f}/{vd:.0f}, I {ws}/{wd}")
    ps, pd = _vertices(src), _vertices(dst)
    fits, worst = [], []
    for s in np.array(np.meshgrid([1, -1], [1, -1], [1, -1])).T.reshape(-1, 3):
        r = ed @ np.diag(s) @ es.T
        if proper and np.linalg.det(r) < 0:
            continue
        t = cd - r @ cs
        f, d = r @ axis_src[0] + t, r @ axis_src[1]
        off = f - axis_dst[0]
        miss = np.linalg.norm(off - (off @ axis_dst[1]) * axis_dst[1])
        angle = np.degrees(np.arccos(np.clip(d @ axis_dst[1], -1, 1)))
        q = ps @ r.T + t
        vert = float(np.median([np.min(np.linalg.norm(pd - x, axis=1)) for x in q]))  # robust to small CAD edits
        worst.append((miss, angle, vert))
        if miss < FIT_MM and angle < FIT_DEG and vert < VERT_MM:
            fits.append((vert, r, t))
    if len(fits) != 1:
        raise ValueError(f"{len(fits)} registrations fit (axis miss mm, angle deg, vertex mm): {worst}")
    return fits[0][1], fits[0][2]


def _moved(p: Part, r: np.ndarray, t: np.ndarray, leg: int) -> Part:
    """Copy of p under x -> r·x + t (r may be a reflection)."""
    flip = np.linalg.det(r) < 0
    m = np.diag([1.0, -1.0, 1.0]) if flip else np.eye(3)
    rp = r @ m  # proper rotation after the mirror m (m·m = I)
    tr = gp_Trsf()
    tr.SetValues(
        rp[0, 0], rp[0, 1], rp[0, 2], t[0], rp[1, 0], rp[1, 1], rp[1, 2], t[1], rp[2, 0], rp[2, 1], rp[2, 2], t[2]
    )
    if flip:
        mirror = gp_Trsf()
        mirror.SetMirror(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 1, 0)))
        tr.Multiply(mirror)
    shape = BRepBuilderAPI_Transform(p.solid.wrapped, tr, True).Shape()
    return replace(p, idx=(ID_BASE + leg,) + p.idx, solid=Solid(TopoDS.Solid(shape)))


def open_belt(z1: int, z2: int, pitch: float, center: float) -> dict:
    """Open-belt geometry on the pitch circles: small-pulley wrap, teeth in
    mesh, belt pitch length."""
    r1, r2 = z1 * pitch / (2 * np.pi), z2 * pitch / (2 * np.pi)
    phi = np.arcsin((r2 - r1) / center)
    wrap = np.pi - 2 * phi
    length = 2 * center * np.cos(phi) + np.pi * (r1 + r2) + 2 * phi * (r2 - r1)
    return {
        "wrap_deg": float(np.degrees(wrap)),
        "teeth_in_mesh": float(z1 * wrap / (2 * np.pi)),
        "belt_len_mm": float(length),
        "belt_teeth": float(length / pitch),
    }


def analyze(parts: list[Part]) -> dict:
    """Gearbox spec in its own frame: stages, ratio, pitch, axes."""
    role = {p.id: _role(p) for p in parts}
    one = {r: next(p for p in parts if role[p.id] == r) for r in ("base", "motor_pulley", "intermediate", "output")}
    belts = sorted((p for p in parts if role[p.id] == "belt"), key=lambda p: p.solid.center().Z)
    up = np.array([0.0, 0.0, 1.0])
    axes = {}  # each pulley's own bore/hub axis (centroids are off: flats, set screws)
    for r in ("motor_pulley", "intermediate", "output"):
        c = one[r].solid.center()
        cyl = [g for g in cylinder_axes(one[r].solid) if abs(g["dir"] @ up) > 0.9999]
        axes[r] = min((g["foot"] for g in cyl), key=lambda f: np.hypot(f[0] - c.X, f[1] - c.Y))
    stages = []
    for k, belt in enumerate(belts):  # belt band (z) selects each pulley's teeth
        bb = belt.solid.bounding_box()
        drive, driven = ("motor_pulley", "intermediate") if k == 0 else ("intermediate", "output")
        zs = {}
        for r in (drive, driven):
            band = [b for b in _bands(one[r].solid, axes[r], up, bb.min.Z, bb.max.Z)]
            if len(band) != 1:
                raise ValueError(f"stage {k + 1}: {r} has {len(band)} toothed bands in the belt")
            zs[r] = band[0]
        z1, z2 = zs[drive]["z"], zs[driven]["z"]
        pitch = [np.pi * (2 * b["tip_r"] + 2 * GT2_PLD) / b["z"] for b in (zs[drive], zs[driven])]
        center = float(np.linalg.norm(axes[drive] - axes[driven]))
        stages.append(
            {
                "belt": belt.id,
                "drive": drive,
                "driven": driven,
                "z_drive": z1,
                "z_driven": z2,
                "ratio": z2 / z1,
                "pitch_mm": float(np.mean(pitch)),
                "pitch_spread_mm": float(np.ptp(pitch)),
                "center_mm": center,
                "width_mm": float(bb.max.Z - bb.min.Z),
                "belt_mm3": float(belt.solid.volume),
                **open_belt(z1, z2, float(np.mean(pitch)), center),
                "teeth": zs,
            }
        )
    if len(stages) != 2:
        raise ValueError(f"expected 2 belt stages, found {len(stages)}")
    if np.linalg.norm(axes["motor_pulley"] - axes["output"]) > FIT_MM:
        raise ValueError("motor pulley and output are not coaxial")
    return {
        "role": role,
        "one": one,
        "axes": axes,
        "stages": stages,
        "ratio": float(np.prod([s["ratio"] for s in stages])),
    }


_SPEC_KEEP = 8  # spec caches kept per machine (source/kept.py's KEEP, for this one product)
_SPEC_MEMORY: dict[tuple[str, str], dict] = {}  # (resolved step, its sha256) -> the stored spec (without "one")


def _spec_cache(step: Path) -> tuple[str, Path]:
    """(the STEP's sha256, its spec cache file): keyed by the file's bytes, the code that
    derives the spec (its import closure's fingerprint, twin/tessellation.py's pattern),
    the mesher/library version and the float environment (source/kept.py's key)."""
    sha = hashlib.sha256(step.read_bytes()).hexdigest()
    files = sorted(f for f in imports(["twin/gearbox.py"]) if not f.startswith("source/"))
    key = hashlib.sha256(
        json.dumps(
            [sha, code_fingerprint(files), version("cadquery-ocp-novtk"), float_env.key()], sort_keys=True
        ).encode()
    ).hexdigest()
    root = Path(os.environ.get("SP2_STEP_CACHE") or Path.home() / ".cache" / "sp2-steps") / "gearbox-spec"
    return sha, root / f"{key}.json"


def _stored(spec: dict) -> dict:
    return {
        "v": 1,
        "role": dict(spec["role"]),
        "axes": {r: [float(x) for x in a] for r, a in spec["axes"].items()},
        "stages": copy.deepcopy(spec["stages"]),
        "ratio": float(spec["ratio"]),
    }


def _spec(parts: list[Part], stored: dict) -> dict:
    """The analyze() spec rebuilt from its stored form (`one` from the parts by role); a
    stored spec that does not fit these parts raises, and load() makes it again."""
    role = {str(k): str(v) for k, v in stored["role"].items()}
    if set(role) != {p.id for p in parts}:
        raise ValueError("gearbox spec cache: roles are not these parts")
    one = {r: next(p for p in parts if role[p.id] == r) for r in ("base", "motor_pulley", "intermediate", "output")}
    axes = {r: np.array(a, float) for r, a in stored["axes"].items()}
    stages = copy.deepcopy(stored["stages"])
    if set(axes) != {"motor_pulley", "intermediate", "output"} or len(stages) != 2:
        raise ValueError("gearbox spec cache: axes or stages are not the analyzed ones")
    return {"role": role, "one": one, "axes": axes, "stages": stages, "ratio": float(stored["ratio"])}


def load(step: Path) -> tuple[list[Part], dict]:
    """The gearbox parts and their spec: the spec (the tooth-band scan, ~35 s) is taken
    from this machine's cache when the STEP and the deriving code are unchanged
    (SP2_REMAKE=1 makes it again; SP2_STEP_CACHE moves the cache)."""
    parts = load_parts(step)
    sha, cache = _spec_cache(step)
    mem = (str(step.resolve()), sha)
    stored = _SPEC_MEMORY.get(mem)
    if stored is None and not os.environ.get("SP2_REMAKE") and cache.is_file():
        try:
            stored = json.loads(cache.read_text())
            if stored.get("v") != 1:
                raise ValueError(f"version {stored.get('v')!r}")
            _SPEC_MEMORY[mem] = stored
            print(f"gearbox: spec taken from {cache} (SP2_REMAKE=1 makes it again)", file=sys.stderr)
        except Exception as e:  # noqa: BLE001 (a cache no reader can take is made again below, loudly)
            print(f"gearbox: discarding unreadable spec cache {cache} ({e}); making the spec again", file=sys.stderr)
            stored = None
    if stored is not None:
        try:
            return parts, _spec(parts, stored)
        except Exception as e:  # noqa: BLE001 (the STEP changed shape under the same hash is impossible; a wrong cache is remade loudly)
            print(f"gearbox: discarding spec cache {cache} ({e}); making the spec again", file=sys.stderr)
    spec = analyze(parts)
    stored = _stored(spec)
    _SPEC_MEMORY[mem] = stored
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        body = json.dumps(stored).encode()
        durable.write_file(
            cache, lambda out: out.write(body), fullsync=False
        )  # a cache: lost on a crash, it is made again
        for old in sorted(cache.parent.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[_SPEC_KEEP:]:
            old.unlink(missing_ok=True)
    except OSError as e:
        print(f"gearbox: spec cache {cache} not written ({e}); the spec above stands", file=sys.stderr)
    return parts, spec
