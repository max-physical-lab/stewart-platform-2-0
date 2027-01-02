"""VERSION (twin/buildterms.py) is the twin build's code version: the build record content-hashes its inputs (the STEPs, materials),
not the Python that turns them into the model, so a code edit is unseen by the judge (#336: a proxy rule change left the built model
stale but fresh). This pins VERSION with a fingerprint of that code: every repo module twin/build.py imports, transitively
(source/closure.py), comments, docstrings and annotations out. An edit there fails this until one of:
  - the built model changes (a proxy rule, a mesh, a mass, the MJCF writer): bump VERSION, rebuild (`npm run build`, ~10 min on
    felix), then pin the new pair here;
  - it does not (a refactor, a faster equal computation): pin the new fingerprint with VERSION unchanged, and say why in the
    commit (a byte-identical rebuild is the proof)."""

SELECTED_BY = ("core/*.py", "source/*.py", "twin/*.py")  # twin/build.py's import closure (53 files on 12-05)

from source import provenance
from source.closure import code_fingerprint, imports
from twin.buildterms import VERSION, build_terms

# (VERSION, the closure's code fingerprint) when VERSION was last decided. 12-05: VERSION 1 is the first term (#336); the build it
# names is the 12-04 felix build (twin/fat.py's winding-number inside test: the model and its collision meshes byte-identical to the build
# before it). 12-06: core/paths.py routines_dir and core/durable.py free_name and move_all (the routines store), read by no build code:
# VERSION kept.
# 12-07: VERSION 2, the rig JSON's `imu` section (twin/imu.py measure: the plate IMU's lever arm, read by host/emu/espwire.py). The change
# only adds that section after build_rig (the MJCF, meshes and collision are not touched: unverified byte-for-byte), and the old builds lack it.
# 12-07: core/durable.py, core/proc.py, core/owner.py and core/paths.py became thin imports of hw-console's hwc.ops (the same atomic writer, process
# group, owner note and endpoint table: no build code reads a changed value): VERSION kept.
# 12-07: core/paths.py's command line answers `state` with no endpoint table and names its own usage (#456), which no build code calls: VERSION kept.
# 12-07: ops split, phases 1-3 (hwc.ops delegates: core/{durable,proc,owner,paths}.py, hwc/ops/jsonlog.py; the ops.json table in core/paths.py; source/provenance.py's parse of `git describe` is hwc's (#465); twin/tessellation.py stamp_problem and space/scene.py's refusal text (#467)): no computation changed: VERSION kept. Also since the last pin: twin/tessellation.py collision_stamp streams the GLB hash (#410, the same digest).
# 12-11: VERSION 3, the model GLB's normals are normalized int8 (twin/glb.py quantize_normals, 12-07 21:45) and the build record still read
# VERSION 2 as fresh: the served GLB built before it was stale and nothing noticed (#488). The closure grew by twin/displayterms.py's
# TERMS entry in source/provenance.py (the display model's record, #488): pinned with it.
# 12-13: core/paths.py imu_dir (the IMU campaigns' folder, f9271fafe), which no build code calls: VERSION kept.
# 12-13: VERSION 4, the rig JSON's platform key is zero_placement (was home, #696; the rename shipped without this bump and the judge read
# the old assets as fresh: #795). build_rig (twin/rig.py) writes both keys; the closure also grew by core/rig.py's zero_placement_of.
# 12-13: VERSION kept (#797): source/provenance.py derives its PATH from core.paths.ASSETS (same file), and main() keeps what it built by
# signature (source/kept.py joins the closure); the built model is unchanged.
# 12-13: VERSION 5, the rig JSON drops platform.home (#696 step 2): the emitter writes zero_placement alone, so assets at 4 (both keys) are stale.
# 12-13: VERSION kept (#839): source/kept.py's _lock is now lock (#827), space/limits.py reads the zero placement through core.rig:
# the built model is unchanged.
# 12-13: VERSION kept (#850): c81e0c285 deleted functions only tests called from the closure (twin/decomp.py, kin/tilt.py, ...); the built
# model is unchanged.
# 12-13: VERSION kept (#832, #914, #886): source/kept.py takes a kept result the caller's judge accepts, core/procpool.py shares a job's cores
# among its workers; neither changes what is built.
# 12-13: VERSION 6, the rig JSON's legs[i].motor_id is i + 1 (ADR-0009, #906; was null): assets built at 5 carry null. The closure is 56 files.
# 12-14: provenance hashes the rig as core/rig.py physics reads it (#948): records change, nothing built does.
# #1257: removing the unused camera launcher check from the 56 syntax trees restores the previous fingerprint.
# #1460: core/angle.py gains floor2 (moved from control/envelope.py, #1342); of the 56 syntax trees only core/angle.py differs from da7c83322,
# and no file of the closure calls floor2: the built model is unchanged, VERSION kept.
# 3ec8db45f: source/closure.py's `_direct` (cached) is now `direct` (public, uncached) with `_direct = cache(direct)`: imports() reads each file the same
# way once per process. Of the 56 syntax trees only source/closure.py differs from 342238739 (whose pin 9ca626d1ea628f6e it reproduces), and the
# closure is the same 56 files: the built model is unchanged, VERSION kept.
# 1d9c9a84d, e5cff1131 and this fix: twin/gearbox.py caches its analyzed spec (keyed by STEP hash, code, OCP version and float env) and writes
# that cache through core.durable; the spec a run builds from is the one analyze() returns, so the built model is unchanged, VERSION kept.
# 12-25: source/provenance.py terms_now loses its answer for a built servo.json that is missing (the file is hwc/motor/emu/servo.json in git now): it judges
# records, no build code calls it. Of the 56 syntax trees only that one differs from 19be10701: VERSION kept.
# 01-02: core/durable.py was a re-export of hwc.ops.durable and is gone: the closure imports hwc's writer directly (the same code):
# the built model is unchanged, VERSION kept.
PIN = (
    6,
    "863ec9e13173884a",
)  # (VERSION 6: the rig JSON's legs carry their CAN address; the rebuild is the deploy's prepare)


def test_the_build_is_versioned_with_the_code_it_runs():
    files = sorted(imports(["twin/build.py"]))
    got = (VERSION, code_fingerprint(files))
    assert got == PIN, (
        f"the twin build's code changed (closure of twin/build.py, {len(files)} files): {PIN} -> {got}. If the built model changes, "
        "bump VERSION (twin/buildterms.py) and run `npm run build`; either way, pin (VERSION, fingerprint) in tests/test_build_version.py PIN"
    )


def test_the_judge_reads_the_build_version_as_a_term():
    """The build's freshness check compares VERSION: a record made under another VERSION reads stale."""
    assert provenance.terms_now("build") == build_terms() == {"version": VERSION}


def test_a_build_recorded_under_another_version_is_stale(tmp_path):
    """The broken variant: a record whose version term differs is refused; the same version is not."""
    step = tmp_path / "in.step"
    step.write_text("solid")
    path = tmp_path / "provenance.json"
    provenance.record(
        "build", "twin.build", "npm run build", ["twin/build.py"], [step], {"version": VERSION - 1}, path=path
    )
    assert provenance.stale("build", terms=build_terms(), path=path) == ["term version"]
    provenance.record("build", "twin.build", "npm run build", ["twin/build.py"], [step], build_terms(), path=path)
    assert provenance.stale("build", terms=build_terms(), path=path) == []
