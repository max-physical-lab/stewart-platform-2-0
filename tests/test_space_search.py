"""SEARCH (space/space.py) is the motion space's code version: its signature
hashes only the inputs, so a change to the code that decides motion_space.json
went unseen twice (a7ebb50 loosened the mesh test, 23bbc4a changed the trees'
NaN rule; SEARCH stayed). This pins SEARCH with a hash of that code: every
repo source space/pipeline.py imports, transitively (source/closure.py). An
edit there fails this until one of:
  - the output changes: bump SEARCH, run `npm run space` (and space.audit),
    then pin the new pair here;
  - it does not (a comment, a refactor proven bit-identical on the same
    inputs): pin the new hash with SEARCH unchanged — that is the attestation.
balance/envelope.py (home.balance, written after) imports the whole plant: not
pinned here."""

SELECTED_BY = ("space/*.py", "source/*.py", "core/*.py", "kin/*.py", "twin/tessellation.py")  # space/pipeline.py's import closure: an edit there reaches this pin only through it, never at distance 1 (source/affected.py)

from source.closure import fingerprint, imports
from space.space import SEARCH

PIN = (13, "6fc8b265cdab06a8")  # (SEARCH, the closure's hash) when SEARCH was last decided (11-30: kin/ and core/ moves, rot_into rename, strict zips: the same definitions byte for byte, SEARCH unchanged)


def test_search_is_decided_with_the_code_it_versions():
    files = sorted(imports(["space/pipeline.py"]))
    got = (SEARCH, fingerprint(files))
    assert got == PIN, (
        f"the motion space's code changed (closure of space/pipeline.py, {len(files)} files): {PIN} -> {got}. "
        "If motion_space.json changes, bump SEARCH (space/space.py), regenerate and audit; either way, pin "
        "(SEARCH, hash) in tests/test_space_search.py PIN")
