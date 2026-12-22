"""SEARCH (space/space.py) is the motion space's code version: its signature
hashes only the inputs, so a change to the code that decides motion_space JSON
went unseen twice (a7ebb50 loosened the mesh test, 23bbc4a changed the trees'
NaN rule; SEARCH stayed). This pins SEARCH with a hash of that code: every
repo source space/pipeline.py imports, transitively (source/closure.py). An
edit there fails this until one of:
  - the output changes: bump SEARCH, run `npm run space` (and space.audit),
    then pin the new pair here;
  - it does not (a comment, a refactor proven bit-identical on the same
    inputs): pin the new hash with SEARCH unchanged — that is the attestation.
control/envelope.py (home.balance, written after) imports the whole plant: not
pinned here."""

SELECTED_BY = (
    "space/*.py",
    "source/*.py",
    "core/*.py",
    "kin/*.py",
    "twin/tessellation.py",
)  # space/pipeline.py's import closure: an edit there reaches this pin only through it, never at distance 1 (source/affected.py)

import hashlib
import json

import numpy as np
import pytest

from source.closure import code_fingerprint, imports
from space.space import SEARCH

# 12-12: space/probe.py's scratch buffer _w -> scratch, a rename only (#616), no table or search rule changed: SEARCH kept. 12-12: kin/crank.py gains CrankIK.newton_args (an accessor), core/paths.py imports its CLI inside main() (#482), source/provenance.py names the display GLB in its product table (#488): no search rule, tolerance or pair walk changed: SEARCH kept.
# 12-13: space/limits.py partner_signature reads the zero placement through core.rig (#839), the same values hashed: SEARCH kept.
# 12-13: space/reseed.py no longer walks a seed whose walk a result already made (6 of 6 round-2 jobs): certified loses duplicates only, extents, crank envelope and home unchanged: SEARCH 15.
# 12-14: the rig is read as the physics reads it (#948), the simulated legs from the calibration store (#919), pool threads within the grant (#886) and dead code deleted (#850): the same search output (PIN_OUTPUT below): SEARCH kept.
# 12-15 (#1148): of the closure only kin/crank.py moved: newton_args removed (#958), forward_any (#1085) then replaced by forward_unique, all for the IMU
# reading; no file of the closure calls them, and the pinned output (PIN_OUTPUT) is unchanged: SEARCH kept.
# #1234: only core.paths.wrong_release (a launcher check) changed in the 68 syntax trees. The sampled
# search output and coarse-step negative control both passed with SEARCH 15 (jobdesk 25292).
# #1460: core/angle.py gains floor2 (moved from control/envelope.py, #1342); of the 68 syntax trees only core/angle.py differs from da7c83322,
# and no file of the closure calls floor2 (control/cone.py and control/envelope.py, outside it, do): the search is unchanged, SEARCH kept.
# 3ec8db45f: source/closure.py's `_direct` (cached) is now `direct` (public, uncached) with `_direct = cache(direct)`: imports() reads each file the same
# way once per process. Of the 68 syntax trees only source/closure.py differs from 342238739 (whose pin 2bc9c3debbddab97 it reproduces), the closure is
# the same 68 files, and the sampled search output (PIN_OUTPUT) still passes: the search is unchanged, SEARCH kept.
PIN = (
    15,
    "d97a16f6bc95ceda",
)  # (SEARCH, the closure's hash) when SEARCH was last decided (12-07: the runtime's mesh queries are compiled (space/nbmesh.py, nbobb.py) in place of coal's: the same accept/reject on 100 000 seeded poses, nominal minima to 3e-14: the same computation, SEARCH unchanged; 12-07: ops split, phases 1-3 (hwc.ops delegates: core/{durable,proc,owner,paths}.py, host/jsonlog.py; the ops.json table in core/paths.py; source/provenance.py's parse of `git describe` is hwc's (#465); twin/tessellation.py stamp_problem and space/scene.py's refusal text (#467)): no computation changed: the same computation, SEARCH unchanged; 12-07: core/paths.py's command line answers `state` with no endpoint table and names its own usage (#456), no space code calls it: the same computation, SEARCH unchanged; 12-07: core/durable.py, core/proc.py, core/owner.py and core/paths.py became thin imports of hw-console's hwc.ops, the same writer, process group, owner note and endpoint table: the same computation, SEARCH unchanged; 12-07: space/project.py gains ball_measures, a vectorised twin of ball_measure read only by the walk cover (space/walkcover.py): the same computation, SEARCH unchanged; 12-07: core/owner.py's busy-port reads (lsof, PortOpenError), no space code reads them: the same computation, SEARCH unchanged; 12-01: exception clauses narrowed in source/imported.py and source/float_env.py, a docstring in core/durable.py: the same computation, SEARCH unchanged; 12-01: one Rz·Ry·Rx forward: space pose_T's closed form moves 1 ulp on about 6 % of entries, so the search's output may change: SEARCH 14, regenerated on felix; 12-01: core/paths.py gains identified_path(), an addition read by no space code: the same computation, SEARCH unchanged; 12-01: the space terms moved to space/terms.py with the same values, every pool through core/procpool (spawn), output files through core/durable, rig_of typed: the same computation, SEARCH unchanged; 12-01: type annotations in space/project.py and space/space.py, no expression changed: re-pinned, SEARCH unchanged; tasks_path() moved space_tasks JSON to <state>, motion_space JSON unchanged: re-pinned, SEARCH unchanged; 12-01: the dedup moves (space/space.py, space/constrain.py -> space/runtime.py, space/constrain.py), closure.named, provenance c1:, docstrings: the same computation, SEARCH unchanged; 12-01: the ladder cache is initialised in space/space.py Space (where project.ladder reads it), not space/runtime.py: the same computation, SEARCH unchanged; 12-02: space/clearance.py's VERSION comment: the same computation, SEARCH unchanged; 12-02: space/cleartables.py decides only whether clearance.npz is remade (kept when its signature holds): the tables and the search are the same computation, SEARCH unchanged; 12-02: the unit constant MM and the record-name pattern have one owner each (core/units.py, core/paths.py), imported where they were copied: the same values, SEARCH unchanged; 12-02: two docstrings name the warm-up's new home (tests/kernwarm.py): the same computation, SEARCH unchanged; 12-02: kin/crank.py and kin/crankkernel.py renames only (CrankIK._candidates -> candidates, the chord state _fk_J and _fold -> fk_jacobian and fold_chord, crankkernel._core -> fill_candidates): the same computation, SEARCH unchanged; 12-02: comments and hoisted imports, no expression changed: the same computation, SEARCH unchanged; 12-02: modules renamed by role, no expression changed: the same computation, SEARCH unchanged; 12-02: source/jitcache.py gains keyed(), a read-only copy of its key table read by no space code: the same computation, SEARCH unchanged; 12-02: space/space.py takes CLEAR from space/terms.py and imports the collision probe in Space.__init__ where a CAD collider is used, so the judge's signature chain loads no coal: the same computation, SEARCH unchanged; 12-02: the signature takes the judged directory's own collision.npz key (default the built assets): the same computation, SEARCH unchanged; 12-02: core/paths.py gains FW_G474, a constant read by no space code: the same computation, SEARCH unchanged; 12-03: renames (space/scene.py _key -> load_key), the products judge reads a judged copy's own built inputs (source/provenance.py), host/rules/dynamics.py reads the drive fit beside its model (#215): the same computation, SEARCH unchanged; 12-03: space/cleartables.py _code -> code and source/provenance.py TERMS gains clearance.npz (#216): the same computation, SEARCH unchanged; 12-03: a term with an absent input reads absent (#167), and the joint-limits table's freshness check moved from space/limits.py to space/limits_load.py (#261): the same computation, SEARCH unchanged; 12-03: space/limits_load.py's docstring names the joint-limits table in prose (the cite guard): the same computation, SEARCH unchanged; 12-03: source/provenance.py terms_now gains its return annotation: the same computation, SEARCH unchanged; 12-03: a noqa reason and ruff-format reflows in the space kernels (#287), and source/provenance.py TERMS gains the ball lag product (#293): the same computation, SEARCH unchanged; 12-03: source/provenance.py gains parse_describe, read by no space code (#277): the same computation, SEARCH unchanged; 12-04: space/pipeline.py unchanged() skips a search whose signature holds (the run, not the computation), and kin/crank.py forward and jacobian go analytic (#326), which no space code calls (space uses CrankIK.solve and the legs' forward): the same computation, SEARCH unchanged; 12-05: plant/plant.py _sync_backlash -> sync_backlash (#348), a rename: the same computation, SEARCH unchanged; 12-05: space/clearstamp.py owns the clearance tables' VERSION and space/clearance.py imports it (#352: the tables are signed with VERSION, not a code hash): the same computation, SEARCH unchanged; 12-05: space/tracked_platform.py Platform keeps its rig (#337, an attribute no computation reads) and ruff-format reflows: the same computation, SEARCH unchanged; 12-06: core/paths.py routines_dir and core/durable.py free_name and move_all (the routines store), read by no space code: the same computation, SEARCH unchanged; 12-06: Drift's trees and the collision meshes come mapped from source/arrays.py (the same arrays, read-only; collision mode reads no model GLB): the same computation, SEARCH unchanged; 12-06: ruff-format reflows at line-length 160 (ADR-0017) in space/drift.py and space/scene.py: the same computation, SEARCH unchanged; 12-13: the platform's zero placement is read through core.rig.zero_placement_of under its new key (#696, #795), core/paths.py gains imu_dir, source/provenance.py derives PATH from core.paths.ASSETS (#797): the same values, SEARCH unchanged; 12-13: #696 step 2: core/rig.py zero_placement_of's refusal text names the rebuild, twin/rig.py no longer writes platform.home, and no space code reads that key (grep-checked): the same values, SEARCH unchanged, attested by reading, not by a bit-identical run of the search; 12-13 (#828): space/space.py gains search_code(), the closure hash that the stored signature and the shared key now carry (the signature, not the search): the same computation, SEARCH unchanged; 12-13 (#832): the closure hash is by syntax tree (source/closure.py code_fingerprint), so a comment or docstring edit leaves the pin: the same computation, SEARCH unchanged; 12-13 (#832): space_signature (the stored judge) drops search_code() and space/__main__.py's shared key takes it: the stored signature moves by intent, the search computes the same motion spaces: the same computation, SEARCH unchanged (the behavioral pin PIN_OUTPUT is the evidence); 12-13 (#886): core/procpool.py shares a job's cores among a pool's workers and space/walkbatch.threads() stays inside the grant: thread counts only, no computation changed: SEARCH unchanged; 12-22 (#1746): FAST/WALK_TOL/run moved from space/space.py to space/terms.py with the same values and code (space/project.py reaches them without importing space.py), Space.clone added and read by project.ladder's twins only, project.ranges' sp annotated: the same computation, SEARCH unchanged)


def test_search_is_decided_with_the_code_it_versions():
    files = sorted(imports(["space/pipeline.py"]))
    got = (
        SEARCH,
        code_fingerprint(files),
    )  # by syntax tree: a comment or docstring edit does not move it (#828 follow-up)
    assert got == PIN, (
        f"the motion space's code changed (closure of space/pipeline.py, {len(files)} files): {PIN} -> {got}. "
        "If motion_space.json changes, bump SEARCH (space/space.py), regenerate and audit; either way, pin "
        "(SEARCH, hash) in tests/test_space_search.py PIN"
    )


# #832: the judge (space/space.py space_signature) no longer hashes the search's code, so a change to the search is caught here, on its
# output instead of its bytes: one extreme (axis x+, climbed from zero by the pipeline's own search) and the home base at z0 0, rounded
# to 1e-9 and hashed. A change that moves this output fails until it bumps SEARCH and re-pins PIN_OUTPUT. The mutant below proves the pin
# sees a changed certification step: a coarser scan (pipeline.SCAN 4 -> 40 mm) must move the digest.
PIN_OUTPUT = (
    "4738eb3d167ae4b5"  # sha256 (16 hex) of _sample() at SEARCH 15, measured on jobdesk (cloud cce86ee, 12-13, #832)
)


def _plain(x):
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items() if k != "ms"}  # ms is wall time, not output
    if isinstance(x, (list, tuple, np.ndarray)):
        return [_plain(v) for v in x]
    if isinstance(x, (float, np.floating)):
        return round(float(x), 9)
    if isinstance(x, np.integer):
        return int(x)
    return x


def _digest(out) -> str:
    return hashlib.sha256(json.dumps(_plain(out), sort_keys=True).encode()).hexdigest()[:16]


def _sample() -> dict:
    """The space pipeline._init builds, through public names only (the ratchet, tests/test_private_reach_ratchet.py), and the same
    computations as its extreme and its home base (pipeline._base: run(tilt(...)))."""
    from space import limits_load
    from space.collide import Collider
    from space.error import ERR
    from space.home import tilt
    from space.pipeline import extreme
    from space.scene import load_scene
    from space.space import Space, run

    scene = load_scene()
    sp = Space(scene.rig, Collider(scene), limits_load.from_assets(scene.rig, scene.catalog), err=ERR)
    return {"extreme": extreme(sp, "axis", 0, 1), "base": run(tilt(sp, sp.platform(), 0))}


@pytest.mark.timeout(
    600
)  # the 10-minute hard limit (#832): a run past it fails with its stack instead of holding the gate
def test_the_search_output_is_pinned():
    got = _digest(_sample())
    assert got == PIN_OUTPUT, (
        f"the search's output changed on the pinned sample: {PIN_OUTPUT} -> {got}. Bump SEARCH (space/space.py), run `npm run space`, "
        "then pin the new digest as PIN_OUTPUT in tests/test_space_search.py"
    )


@pytest.mark.timeout(600)
def test_a_changed_certification_step_moves_the_pin(monkeypatch):
    """Mutant (#832): the certification's scan step, broken from 4 mm to 40 mm, must change the sampled output: the pin would fail and the
    search would be remade, not reused."""
    monkeypatch.setattr("space.pipeline.SCAN", 40.0)
    assert PIN_OUTPUT is not None and _digest(_sample()) != PIN_OUTPUT
