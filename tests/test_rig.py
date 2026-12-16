"""Integration: catalog + rig on the committed STEPs (the CAD model and its catalog are the session's: conftest.py cad_parts, cad_catalog)."""

import json

import numpy as np
import pytest

from twin.rig import BODIES, build_rig
from twin.model import DEFAULT_STEP as STEP


@pytest.fixture(scope="module")
def parts(cad_parts):  # read-only here: the tests that install a part copy the catalog first (cad_catalog)
    return cad_parts


@pytest.fixture(scope="module")
def catalog(cad_catalog):
    return cad_catalog


@pytest.fixture(scope="module")
def rig(parts, catalog):
    return build_rig(parts, catalog)


def test_every_solid_has_a_cad_color(parts):
    assert all(p.color is not None for p in parts)


def test_catalog_names_unique_and_organized(parts, catalog):
    names = [catalog["parts"][p.id]["name"] for p in parts]
    assert len(set(names)) == len(parts) == 212 + 6  # main + camera
    assert {n.split("/")[0] for n in names} == {"frame", "legs", "platform"}
    for i in range(6):  # every leg has the same inventory
        leg = sorted(n.split("/", 2)[2] for n in names if n.startswith(f"legs/leg_{i}/"))
        assert leg == sorted(n.split("/", 2)[2] for n in names if n.startswith("legs/leg_0/"))
    assert all(e["finish"] in catalog["finishes"] for e in catalog["parts"].values())


def test_every_solid_in_exactly_one_body(parts, rig):
    ids = list(rig["frame"]) + list(rig["platform"]["ids"])
    for g in rig["legs"]:
        ids += [pid for b in BODIES for pid in g["bodies"][b]]
    assert sorted(ids) == sorted(p.id for p in parts)


def test_six_identical_legs(rig):
    for key in ("crank_len", "rod_len"):
        vals = [g[key] for g in rig["legs"]]
        assert max(vals) - min(vals) < 1e-3, (key, vals)


def test_joint_axes_meet_and_point_consistently(rig):
    for g in rig["legs"]:
        assert g["check"]["lower_axes_rms_mm"] < 1e-3
        assert g["check"]["upper_axes_rms_mm"] < 1e-3
        assert abs(g["check"]["A_vs_Rc_deg"] - 90) < 0.1
        a = g["joints"][0]["dir"]
        radial = g["pivot"] * np.array([1, 1, 0])
        assert a @ radial > 0, "motor axis A must point outward (gearbox -> hub)"


def test_platform_center_is_symmetric(rig):
    x, y, _ = rig["platform"]["center"]
    assert abs(x) < 1e-3 and abs(y) < 1e-3


def test_mounts_bolted_to_plate(rig):
    """Each mount's 3-hole pattern sits exactly on its own plate triangle,
    its bearing axis R3 becomes vertical, and all legs agree on home."""
    for g in rig["legs"]:
        assert g["check"]["hole_fit_mm"] < 1e-3
        r3 = g["mount"]["R"] @ g["joints"][5]["dir"]
        assert abs(abs(r3[2]) - 1) < 1e-9
        assert g["check"]["home_Rr_vs_R3_deg"] > 30  # far from gimbal lock
    uppers = [g["mount"]["R"] @ g["upper"] + g["mount"]["t"] for g in rig["legs"]]
    assert len({tuple(np.round(u, 3)) for u in uppers}) == 6
    assert np.ptp([u[2] for u in uppers]) < 1e-6


GEARBOX = STEP.parent / "full_gearbox.step"


@pytest.fixture(scope="module")
def gearbox_loaded():
    from twin import gearbox

    return gearbox.load(GEARBOX)


@pytest.fixture(scope="module")
def gearbox_spec(gearbox_loaded):
    return gearbox_loaded[1]


@pytest.fixture(scope="module")
def geared(parts, catalog, gearbox_loaded):
    import copy

    from twin.drive import install

    gparts, spec = gearbox_loaded
    cat = copy.deepcopy(catalog)
    out = install(parts, cat, gparts, spec)
    return spec, out, cat, build_rig(out, cat)


def test_gearbox_measured_ratio(gearbox_spec):
    """Two GT2 stages 20T -> 80T at 60 mm: 1:16, as designed."""
    spec = gearbox_spec
    assert spec["ratio"] == pytest.approx(16.0)
    for s in spec["stages"]:
        assert (s["z_drive"], s["z_driven"]) == (20, 80)
        assert s["pitch_mm"] == pytest.approx(2.0, abs=1e-3)
        assert s["center_mm"] == pytest.approx(60.0, abs=0.05)


def test_gearbox_installed_on_every_leg(geared):
    _, out, cat, rig = geared
    names = {cat["parts"][p.id]["name"] for p in out}
    for i, g in enumerate(rig["legs"]):
        root = f"legs/leg_{i}/drive"
        assert f"{root}/gearbox" not in names and f"{root}/gearbox/output" in names
        assert g["drive"]["mirrored"] == (i % 2 == 1)  # odd motor blocks are mirror images
        assert [x["gain"] for x in g["drive"]["groups"]] == [16, 4]
        out_ids = set(cat["legs"][i]["output_ids"])
        assert out_ids and out_ids <= set(g["bodies"]["crank"])
        s = [x["s"] for x in g["drive"]["supports"]]
        assert s == pytest.approx([x["s"] for x in rig["legs"][0]["drive"]["supports"]], abs=1e-6)
        for p in out:  # only the output (pulley + inserts) takes part in collisions
            e = cat["parts"][p.id]
            if e["name"].startswith(f"{root}/gearbox/"):
                assert e.get("collide", True) == (p.id in out_ids), e["name"]


ARM = STEP.parent / "arm.step"
BUILT_RIG = STEP.parent.parent / "web" / "assets" / "rig.json"


@pytest.fixture(scope="module")
def built_parts(parts, catalog):
    from twin import arm

    return arm.load(ARM, parts, catalog)


def test_arm_step_holds_the_built_hub_and_housing(built_parts):
    """cad/arm.step: each solid replaces the CAD part it sits on (leg 0's hub, leg 4's motor block)."""
    assert set(built_parts) == {"crank/hub", "drive/motor_block"}
    assert all(p.path[0] == ARM.name for p in built_parts.values())


def test_built_hub_bolts_flush_and_carries_e(parts, catalog, built_parts):
    """The built hub, copied onto every leg by a rotation (six identical printed parts), bolted flush on the output
    pulley: the export has it 3 mm up (its arm bore at the CAD's), the built machine 13 mm from pulley face to crank
    shaft (user, 2026-11-27), so the crank sits 3 mm nearer the gearbox than the CAD's: e = -3."""
    import copy

    from twin.extension import seat_hub

    cat = copy.deepcopy(catalog)
    out, e, at = seat_hub(parts, cat, built_parts["crank/hub"])
    assert at == pytest.approx(3.0, abs=1e-3) and e == pytest.approx(-3.0, abs=1e-3)
    names = {pid: x["name"] for pid, x in cat["parts"].items()}
    hubs = [p for p in out if names[p.id].endswith("/crank/hub")]
    assert len(hubs) == 6 and all(p.path[0] == ARM.name for p in hubs)  # catalog source
    assert not any(names[p.id].endswith("/crank/extension") for p in out)


@pytest.fixture(scope="module")
def flushed_hub(parts, catalog, built_parts):
    """Built crank hub translated flush onto its leg's pulley face, with that leg's (a_pt, a_dir) — computed once across all 3 parametrized refusal cases."""
    from dataclasses import replace

    from twin.extension import _translated
    from twin.hub import seat_of

    at, a_k = seat_of(parts, catalog, built_parts["crank/hub"])
    hub = replace(built_parts["crank/hub"], solid=_translated(built_parts["crank/hub"].solid, -a_k * at))  # flush
    c = hub.solid.center()
    names = {pid: x["name"] for pid, x in catalog["parts"].items()}
    k = min(
        range(6),
        key=lambda i: (next(p for p in parts if names[p.id] == f"legs/leg_{i}/crank/hub").solid.center() - c).length,
    )
    a_pt, a_dir = (np.asarray(v, float) for v in catalog["legs"][k]["A"])
    return hub, a_pt, a_dir


@pytest.mark.parametrize(
    "move, gate",
    [
        ("along", "gearbox-side face"),  # 0.5 mm off the output pulley's face
        ("across", "bolt pattern"),  # 1 mm sideways: face and arm bore still fit
        ("turn", "bolt pattern"),  # 5° about A
    ],
)
def test_a_misplaced_crank_hub_is_refused(parts, catalog, flushed_hub, move, gate):
    from dataclasses import replace

    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
    from OCP.TopoDS import TopoDS
    from build123d import Solid

    from twin.hub import install

    hub, a_pt, a_dir = flushed_hub
    tr = gp_Trsf()
    if move == "turn":
        tr.SetRotation(gp_Ax1(gp_Pnt(*a_pt), gp_Dir(*a_dir)), np.radians(5))
    else:
        side = np.cross(a_dir, [0, 0, 1])
        tr.SetTranslation(gp_Vec(*(0.5 * a_dir if move == "along" else side / np.linalg.norm(side))))
    moved = replace(hub, solid=Solid(TopoDS.Solid(BRepBuilderAPI_Transform(hub.solid.wrapped, tr, True).Shape())))
    with pytest.raises(ValueError, match=gate):
        install(parts, catalog, moved)


def test_built_housing_replaces_every_motor_block(geared, built_parts):
    """The printed housing on every leg (a mirror copy on the odd legs, as the CAD's blocks): same faces along A,
    a bore on A; a housing shifted along A is refused."""
    import copy
    from dataclasses import replace

    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Trsf, gp_Vec
    from OCP.TopoDS import TopoDS
    from build123d import Solid

    from twin.housing import install

    _, out, cat, _ = geared
    cat = copy.deepcopy(cat)
    box = built_parts["drive/motor_block"]
    done = install(out, cat, box)
    names = {pid: x["name"] for pid, x in cat["parts"].items()}
    blocks = [p for p in done if names.get(p.id, "").endswith("/drive/motor_block")]
    assert len(blocks) == 6 and all(p.body == box.body and p.path[0] == ARM.name for p in blocks)
    assert all(p.solid.volume == pytest.approx(box.solid.volume, rel=1e-6) for p in blocks)
    tr = gp_Trsf()
    tr.SetTranslation(gp_Vec(*(0.5 * np.asarray(cat["legs"][4]["A"][1], float))))
    moved = replace(box, solid=Solid(TopoDS.Solid(BRepBuilderAPI_Transform(box.solid.wrapped, tr, True).Shape())))
    with pytest.raises(ValueError, match="faces along A"):
        install(out, cat, moved)


def test_built_crank_joints_are_the_cad_ones_moved_e_along_a(rig):
    """rig JSON (generated in web/assets/) (npm run build): A stays, Rc/R1 move e along A; e is the built hub's, bolted flush (-3)."""
    built = json.loads(BUILT_RIG.read_text())
    e = built["crank_extension"]
    assert built["crank_hub"] == ARM.name and e == pytest.approx(-3.0, abs=1e-3)
    for cad, now in zip(rig["legs"], built["legs"], strict=True):
        a = np.array(cad["joints"][0]["dir"])
        assert now["joints"][0]["point"] == pytest.approx(cad["joints"][0]["point"], abs=1e-9)
        for k in (1, 2):  # along A only: cad/hardware.json's crank_len and crank_rest_deg move them across A
            moved = np.array(now["joints"][k]["point"]) - np.array(cad["joints"][k]["point"])
            assert moved @ a == pytest.approx(e, abs=1e-6)


def test_camera_static_under_the_cover(parts, catalog, rig):
    """The camera sits on the frame inside the center ring, right below the
    small transparent cover, its board level."""
    by_name = {catalog["parts"][p.id]["name"]: p for p in parts}
    cam = [p for n, p in by_name.items() if n.startswith("frame/camera/")]
    assert sorted(n.split("/")[-1] for n in by_name if n.startswith("frame/camera/")) == [
        "board",
        "header_2pin",
        "header_5pin",
        "screw_0",
        "screw_1",
        "set_screw",
    ]
    assert {p.id for p in cam} <= set(rig["frame"])
    cover = by_name["frame/cover"].solid.bounding_box()
    ring = by_name["frame/center_ring"].solid.bounding_box()
    for p in cam:
        b = p.solid.bounding_box()
        assert b.max.Z < cover.min.Z  # below the cover, not touching it
        assert b.min.Z > ring.min.Z - 10
        assert max(abs(b.min.X), abs(b.max.X), abs(b.min.Y), abs(b.max.Y)) < ring.max.X


def test_camera_optics_through_acrylic(rig):
    """Pinhole on the lens axis looking straight up; 102 deg diagonal on a
    4:3 sensor; the acrylic slabs shrink the field on the plate top."""
    cam = rig["camera"]
    np.testing.assert_allclose(cam["dir"], [0, 0, 1], atol=1e-9)
    np.testing.assert_allclose(cam["position"][:2], [0, 0], atol=1e-6)
    th, tv = (np.tan(np.radians(cam[k]) / 2) for k in ("fov_h_deg", "fov_v_deg"))
    assert abs(np.hypot(th, tv) - np.tan(np.radians(51))) < 1e-9
    assert abs(th / tv - 4 / 3) < 1e-9
    f = cam["home_plate_top"]
    for k in ("h", "v", "diag"):
        assert 0 < f["pinhole"][k] - f["refracted"][k] < 6
    assert f["refracted"]["h"] > 110 > f["refracted"]["v"]  # plate r=110 overflows in v


def test_each_leg_names_its_can_address_and_the_bus_the_host_splits(rig):
    """#906 (ADR-0009): leg i's drive is CAN address i + 1, and that address sits on the bus host/calrun/wiring.py's split (board.h) gives:
    the rig names the wire, so the 0-based leg and the 1-based ID are one fact in the data, not a note."""
    from host.calrun.wiring import buses

    spans = [range(b["ids"][0], b["ids"][1] + 1) for b in buses()]
    ids = [leg["motor_id"] for leg in rig["legs"]]
    assert ids == list(range(1, len(rig["legs"]) + 1))
    assert [sum(i in s for s in spans) for i in ids] == [1] * len(ids)  # each ID on exactly one bus
    assert [next(b for b, s in enumerate(spans) if i in s) for i in ids] == [
        0,
        0,
        0,
        1,
        1,
        1,
    ]  # FDCAN2: legs 0-2; FDCAN1: legs 3-5


def test_flat_slab_optics():
    from twin.camera import reach, slab_shift

    assert reach(0.0, 0, [(10, 16)], 30) == 0
    assert abs(reach(np.radians(45), 0, [], 30) - 30) < 1e-12
    assert reach(np.radians(45), 0, [(10, 16)], 30) < 30  # refraction bends inward
    assert slab_shift(0.0, 6) == 0 and 0.3 < slab_shift(np.radians(10), 6) < 0.4
