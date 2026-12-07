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

from source.closure import fingerprint, imports
from space.space import SEARCH

PIN = (
    14,
    "11ebc930ad4e56e7",
)  # (SEARCH, the closure's hash) when SEARCH was last decided (12-07: core/paths.py's command line answers `state` with no endpoint table and names its own usage (#456), no space code calls it: the same computation, SEARCH unchanged; 12-07: core/durable.py, core/proc.py, core/owner.py and core/paths.py became thin imports of hw-console's hwc.ops, the same writer, process group, owner note and endpoint table: the same computation, SEARCH unchanged; 12-07: space/project.py gains ball_measures, a vectorised twin of ball_measure read only by the walk cover (space/walkcover.py): the same computation, SEARCH unchanged; 12-07: core/owner.py's busy-port reads (lsof, PortOpenError), no space code reads them: the same computation, SEARCH unchanged; 12-01: exception clauses narrowed in source/imported.py and source/float_env.py, a docstring in core/durable.py: the same computation, SEARCH unchanged; 12-01: one Rz·Ry·Rx forward: space pose_T's closed form moves 1 ulp on about 6 % of entries, so the search's output may change: SEARCH 14, regenerated on felix; 12-01: core/paths.py gains identified_path(), an addition read by no space code: the same computation, SEARCH unchanged; 12-01: the space terms moved to space/terms.py with the same values, every pool through core/procpool (spawn), output files through core/durable, rig_of typed: the same computation, SEARCH unchanged; 12-01: type annotations in space/project.py and space/space.py, no expression changed: re-pinned, SEARCH unchanged; tasks_path() moved space_tasks JSON to <state>, motion_space JSON unchanged: re-pinned, SEARCH unchanged; 12-01: the dedup moves (space/space.py, space/constrain.py -> space/runtime.py, space/constrain.py), closure.named, provenance c1:, docstrings: the same computation, SEARCH unchanged; 12-01: the ladder cache is initialised in space/space.py Space (where project.ladder reads it), not space/runtime.py: the same computation, SEARCH unchanged; 12-02: space/clearance.py's VERSION comment: the same computation, SEARCH unchanged; 12-02: space/cleartables.py decides only whether clearance.npz is remade (kept when its signature holds): the tables and the search are the same computation, SEARCH unchanged; 12-02: the unit constant MM and the record-name pattern have one owner each (core/units.py, core/paths.py), imported where they were copied: the same values, SEARCH unchanged; 12-02: two docstrings name the warm-up's new home (tests/kernwarm.py): the same computation, SEARCH unchanged; 12-02: kin/crank.py and kin/crankkernel.py renames only (CrankIK._candidates -> candidates, the chord state _fk_J and _fold -> fk_jacobian and fold_chord, crankkernel._core -> fill_candidates): the same computation, SEARCH unchanged; 12-02: comments and hoisted imports, no expression changed: the same computation, SEARCH unchanged; 12-02: modules renamed by role, no expression changed: the same computation, SEARCH unchanged; 12-02: source/jitcache.py gains keyed(), a read-only copy of its key table read by no space code: the same computation, SEARCH unchanged; 12-02: space/space.py takes CLEAR from space/terms.py and imports the collision probe in Space.__init__ where a CAD collider is used, so the judge's signature chain loads no coal: the same computation, SEARCH unchanged; 12-02: the signature takes the judged directory's own collision.npz key (default the built assets): the same computation, SEARCH unchanged; 12-02: core/paths.py gains FW_G474, a constant read by no space code: the same computation, SEARCH unchanged; 12-03: renames (space/scene.py _key -> load_key), the products judge reads a judged copy's own built inputs (source/provenance.py), host/rules/dynamics.py reads the drive fit beside its model (#215): the same computation, SEARCH unchanged; 12-03: space/cleartables.py _code -> code and source/provenance.py TERMS gains clearance.npz (#216): the same computation, SEARCH unchanged; 12-03: a term with an absent input reads absent (#167), and the joint-limits table's freshness check moved from space/limits.py to space/limits_load.py (#261): the same computation, SEARCH unchanged; 12-03: space/limits_load.py's docstring names the joint-limits table in prose (the cite guard): the same computation, SEARCH unchanged; 12-03: source/provenance.py terms_now gains its return annotation: the same computation, SEARCH unchanged; 12-03: a noqa reason and ruff-format reflows in the space kernels (#287), and source/provenance.py TERMS gains the ball lag product (#293): the same computation, SEARCH unchanged; 12-03: source/provenance.py gains parse_describe, read by no space code (#277): the same computation, SEARCH unchanged; 12-04: space/pipeline.py unchanged() skips a search whose signature holds (the run, not the computation), and kin/crank.py forward and jacobian go analytic (#326), which no space code calls (space uses CrankIK.solve and the legs' forward): the same computation, SEARCH unchanged; 12-05: plant/plant.py _sync_backlash -> sync_backlash (#348), a rename: the same computation, SEARCH unchanged; 12-05: space/clearstamp.py owns the clearance tables' VERSION and space/clearance.py imports it (#352: the tables are signed with VERSION, not a code hash): the same computation, SEARCH unchanged; 12-05: space/tracked_platform.py Platform keeps its rig (#337, an attribute no computation reads) and ruff-format reflows: the same computation, SEARCH unchanged; 12-06: core/paths.py routines_dir and core/durable.py free_name and move_all (the routines store), read by no space code: the same computation, SEARCH unchanged; 12-06: Drift's trees and the collision meshes come mapped from source/arrays.py (the same arrays, read-only; collision mode reads no model GLB): the same computation, SEARCH unchanged; 12-06: ruff-format reflows at line-length 160 (ADR-0017) in space/drift.py and space/scene.py: the same computation, SEARCH unchanged)


def test_search_is_decided_with_the_code_it_versions():
    files = sorted(imports(["space/pipeline.py"]))
    got = (SEARCH, fingerprint(files))
    assert got == PIN, (
        f"the motion space's code changed (closure of space/pipeline.py, {len(files)} files): {PIN} -> {got}. "
        "If motion_space.json changes, bump SEARCH (space/space.py), regenerate and audit; either way, pin "
        "(SEARCH, hash) in tests/test_space_search.py PIN"
    )
