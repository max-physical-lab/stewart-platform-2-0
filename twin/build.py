"""CLI: STEP -> web/assets/{model GLB, collision.npz, catalog JSON, rig JSON, stewart XML, meshes/}.

    uv run python -m twin.build [cad/simplified.step]

Accessory STEPs (twin/model.py) are always added on top of the main one.

With cad/plate_design.json present, the moving plate is replaced by the
designed one (twin/plate.py) and also written to moving_plate STEP (generated in cad/out/)
for import into Shapr3D, with its 1:1 cutting drawing moving_plate.pdf
(twin/drawing.py); its crank extension "e" (mm, needs the gearbox)
moves every crank chain out along its motor axis (twin/extension.py); with
cad/hardware.json its "crank_len" lengthens the crank to the built hardware (twin/crank.py). With
cad/arm.step (the built parts, twin/arm.py) its gearbox housing replaces every motor block (twin/housing.py)
and its crank hub every hub (twin/hub.py), bolted flush on the output pulley: the extension is then the built
hub's, measured, and the design's "e" is not used. With cad/full_gearbox.step
present, every leg gets the detailed belt gearbox (twin/drive.py) and rig JSON its spec. Every
passive joint seat gets its 608ZZ from cad/608zz.step (twin/bearings.py).

Everything is computed before anything is written, so a failing rule or
geometric check never leaves assets with mismatched ids behind. The MuJoCo
model is staged (meshes exported, compiled, home loops checked) first too.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from build123d import export_step

from source import kept, provenance

from . import arm, bearings, crank, gearbox, housing, imu
from .buildterms import build_terms
from .catalog import build_catalog
from .deflection import colliding, collision_arrays, detached, save_collision
from .drawing import PLATE_STEP, drawing, pdf, profile
from .drive import group_inertia, install
from .extension import extend, hub_radius, seat_hub
from .glb import write_glb
from .mjcf import check, export_meshes, to_xml
from .materials import PATH as MATERIALS
from .model import ACCESSORIES, DEFAULT_STEP, ROOT, load_model
from .plate import design_plate, load_design, pair_centers
from .rig import build_rig
from .step_parts import Part
from hwc.ops import durable
from core.paths import ASSETS, hardware_json

PLATE_DESIGN = ROOT / "cad" / "plate_design.json"
PLATE_PDF = PLATE_STEP.with_suffix(".pdf")
GEARBOX_STEP = ROOT / "cad" / "full_gearbox.step"
ARM_STEP = ROOT / "cad" / "arm.step"
HARDWARE = hardware_json()


def _plain(x):
    """numpy -> JSON-ready at full precision: the rig carries rotations and
    joint points whose closure checks fail on rounded values."""
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    if isinstance(x, np.ndarray):
        return [_plain(v) for v in x.tolist()]
    if isinstance(x, (float, np.floating)):
        return float(x)
    return x


def describe(p: Part, entry: dict) -> dict:
    bb = p.solid.bounding_box()
    c = p.solid.center()
    return {
        "id": p.id,
        **entry,
        "cad_body": p.body,
        "cad_path": list(p.path),  # the part's own (a replaced hub)
        "volume": round(p.solid.volume, 1),
        "centroid": [round(c.X, 2), round(c.Y, 2), round(c.Z, 2)],
        "bbox": [
            [round(v, 2) for v in (bb.min.X, bb.min.Y, bb.min.Z)],
            [round(v, 2) for v in (bb.max.X, bb.max.Y, bb.max.Z)],
        ],
    }


def _swap_in(stage: Path, dest: Path) -> None:
    """Move every staged output into dest by rename; a replaced directory is
    first renamed aside into the stage (deleted with it)."""
    for src in sorted(stage.iterdir()):
        target = dest / src.name
        if src.is_dir() and target.exists():
            durable.replace_path(target, stage / f"{src.name}.old", fullsync=False)
        durable.replace_path(src, target, fullsync=False)


def assemble(step: Path = DEFAULT_STEP) -> tuple:
    """The built twin's parts from the CAD -> (parts, catalog, design, pairs, gear, e, hub)."""
    parts = load_model(step)
    design = load_design(PLATE_DESIGN)
    cad_catalog = build_catalog(parts)
    bolted = [g["plate_holes"] for g in build_rig(parts, cad_catalog)["legs"]]
    pairs = pair_centers(bolted)  # CAD plate's pair azimuths: fixed by the base symmetry
    if design:
        names = cad_catalog["parts"]
        if not any(e["name"] == "platform/moving_plate" for e in names.values()):
            raise ValueError("plate design given but the CAD has no platform/moving_plate")
        parts = [
            design_plate(p, design, bolted) if names[p.id]["name"] == "platform/moving_plate" else p for p in parts
        ]
    catalog = build_catalog(parts)
    gear = None
    if GEARBOX_STEP.exists():
        gparts, spec = gearbox.load(GEARBOX_STEP)
        parts = install(parts, catalog, gparts, spec)
        gear = {
            "source": GEARBOX_STEP.name,
            "ratio": spec["ratio"],
            "stages": [{k: v for k, v in s.items() if k != "teeth"} for s in spec["stages"]],
            "groups": group_inertia(gparts, spec),
        }
    if gear:
        gear["output_hub_r"] = hub_radius(catalog["legs"][0]["drive"]["supports"])
    built = arm.load(ARM_STEP, parts, catalog) if ARM_STEP.exists() else {}
    if (box := built.get("drive/motor_block")) is not None:
        parts = housing.install(parts, catalog, box)
    e, hub = (design.get("e", 0) if design else 0), built.get("crank/hub")
    if e or hub is not None:
        if gear is None:
            raise ValueError("a crank extension needs the gearbox (cad/full_gearbox.step)")
        if hub is not None:  # the built hub carries the extension: the design's e is the study's, not the machine's
            parts, e, at = seat_hub(parts, catalog, hub)
            print(
                f"{ARM_STEP.name}: crank hub seated flush on the output pulley ({at:+.3f} mm along A in the file), e {e:+.4f} mm"
            )
        else:
            parts = extend(parts, catalog, e, gear["output_hub_r"])
    crank_len, crank_rest = crank.load(HARDWARE)
    if crank_len is not None:
        parts = crank.lengthen(parts, catalog, crank_len)
    if crank_rest:
        parts = crank.raise_rest(parts, catalog, crank_rest)
    parts = bearings.install(parts, catalog)  # before the rig: bodies collect them by name
    return parts, catalog, design, pairs, gear, e, hub


def _inputs(step: Path) -> list[Path]:
    """The files a build reads: its provenance record's inputs, and its cache signature's."""
    return [
        step,
        *ACCESSORIES.values(),
        PLATE_DESIGN,
        GEARBOX_STEP,
        ARM_STEP,
        HARDWARE,
        bearings.STEP,
        MATERIALS,
        imu.STEP,
    ]


def _signature(step: Path) -> list:
    """What the built files are a function of, for the machine's product cache (source/kept.py): the inputs, the build's code and
    the locked libraries. Stricter than the judge's terms: any edit of the code builds again."""
    return [
        build_terms(),
        provenance.digests(_inputs(step)),
        provenance.code(["twin/build.py"]),
        provenance.digests([ROOT / "uv.lock"]),
    ]


def _produce(step: Path, stage: Path, plate_out: Path) -> None:
    """Build from the CAD into `stage` (the assets) and `plate_out` (the designed plate's STEP and drawing, when there is a design)."""
    stage.mkdir()
    plate_out.mkdir()
    parts, catalog, design, pairs, gear, e, hub = assemble(step)
    # the collision meshes run in a thread beside the proxies (their own pools) and the mesh/export stages: on copies of the shapes
    # made now, before anything below meshes the parts (twin/deflection.py detached); the result is the same as in line
    coll_job = ThreadPoolExecutor(1)
    coll_fut = coll_job.submit(collision_arrays, detached(colliding(parts, catalog)))
    rig = build_rig(parts, catalog)
    rig["imu"] = imu.section(
        rig
    )  # the plate IMU's place from cad/imu.step: the runtime's lever arm (host/sense/imumount.py lever)
    plate = next(p for p in parts if catalog["parts"][p.id]["name"] == "platform/moving_plate")
    plate_profile = profile(plate.solid)  # also refuses a plate a cutting drawing cannot describe
    rig["platform"]["pairs"] = pairs
    rig["platform"]["radius"] = plate_profile["outline"][2]  # mm, the built disk (design studies: plateFor)
    rig["crank_extension"] = e  # mm, already in every leg (design studies extend from here)
    rig["crank_hub"] = ARM_STEP.name if hub else None  # the extension is in this part
    if gear:
        rig["gearbox"] = gear
    cat_json = {
        "source": step.name,
        "finishes": catalog["finishes"],
        "parts": sorted((describe(p, catalog["parts"][p.id]) for p in parts), key=lambda e: e["name"]),
    }
    xml, meshes = to_xml(parts, catalog, rig)
    if design:
        (plate_out / PLATE_PDF.name).write_bytes(pdf(drawing(plate_profile)))
        if not export_step(plate.solid, str(plate_out / PLATE_STEP.name)):
            raise RuntimeError(f"STEP export failed: {plate_out / PLATE_STEP.name}")
    export_meshes(meshes, stage / "meshes")
    (stage / "stewart.xml").write_text(xml)
    check(stage / "stewart.xml")
    write_glb(parts, stage / "model.glb")
    coll = save_collision(coll_fut.result(), stage / "collision.npz", stage / "model.glb")  # space/'s
    coll_job.shutdown()
    (stage / "catalog.json").write_text(json.dumps(cat_json, ensure_ascii=False, indent=1))
    (stage / "rig.json").write_text(json.dumps(_plain(rig), indent=1))
    print(
        f"collision meshes: {coll['triangles']} triangles, {coll['zero']:.0%} slack-free, slack ≤ {coll['max']:.4f} mm, certificates within {coll['eps']:.4f} mm"
    )
    print(f"{len(parts)} solids built")


def main(argv: list[str]) -> None:
    step = Path(argv[0]) if argv else DEFAULT_STEP
    t0 = time.time()
    ASSETS.mkdir(parents=True, exist_ok=True)
    # Stage next to ASSETS (same filesystem: os.replace is a rename), so the old assets are only touched after every output exists
    # and checks out.
    with tempfile.TemporaryDirectory(dir=ASSETS.parent, prefix=".assets-") as tmp:
        stage, plate_out = Path(tmp) / "assets", Path(tmp) / "plate"
        kept.make("build", [stage, plate_out], lambda: _signature(step), lambda: _produce(step, stage, plate_out))
        _swap_in(stage, ASSETS)
        for dest in (PLATE_STEP, PLATE_PDF):
            made = plate_out / dest.name
            if made.exists():  # the cutting drawing and its STEP land together
                dest.parent.mkdir(parents=True, exist_ok=True)
                durable.replace_path(made, dest, fullsync=False)
            else:  # no design: a plate STEP/drawing left from one would be stale
                dest.unlink(missing_ok=True)
    (ASSETS / "inventory.json").unlink(missing_ok=True)  # superseded by catalog JSON
    provenance.record(
        "build", "twin.build", "npm run build", ["twin/build.py"], _inputs(step), build_terms()
    )  # plant/plant.py checks it
    print(f"-> {ASSETS}, {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main(sys.argv[1:])
