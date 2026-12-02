"""The geometric identification study of 12-01 (docs/geometric-identification.md), every number and figure of it reproduced from the
frozen records in DATA (bench/results/2026-12-01-geomid/records) by named experiments, each into DATA/study/<name>.json; the figures
into DATA/plots/; the doc's tables printed from those files only (`summary`), so a number in the doc has one source.

    main      model B (CAD's legs, each crank's zero, each drive's backlash: host/cal/geomfit.py) as geomfit fits it: the camera anchored,
              the four records (RECS, rev 88) and the symmetric scans (SCAN_RECS, rev 92, its frame's offsets fitted), the user's ruler
              (bench/results/2026-12-01-geomid/records/ruler-1201.json): every still and scan step as the camera sees it (pose, distance from home, loads, crank error with and
              without the backlash term, the camera's own noise on it), the region cards, the fitted values, the common mode (`gauge`)
    anchor    the camera's anchor (anchor.py): the camera's pose less the encoders' FK per still on the store's model, the old rod
              lengths' share of it, the camera re-fitted to CAD's legs and the store's zeros (the machine the ruler measured)
    jumps     the backlash jumps the camera measures on the controlled scans (jumps.py): fit-free, the anchored camera and CAD's legs
    variants  the models compared and the observability controls (experiments.VARIANTS): each a fit with its own free blocks and priors
              (the `anchored` ones start from the camera re-fitted to the store's mechanism, as geomfit does: host/cal/geomanchor.py)
    load      the statics' load (kin/lash.py) against the full gravity model (mech/dynamics.py): the side, on the stills and the box
    rep       the repeatability record (5 poses, ~20 random visits each, rev 86): the spread of the error from visit to visit
    pilot     the pilot (59 stills, rev 86): the vision model alone (lens, map) fitted, the held-out pixel error before and after
    plots     distance.png, lash.png (from main.json), jumps.png (from jumps.json)
    summary   the doc's tables (markdown) from the JSON files
    doc       those tables written into the doc's marked blocks (tests/test_geomstudy.py: the doc is in step with the files)

    sh tools/run.sh 4 uv run python -m ident.geomstudy main anchor jumps variants load rep pilot     (heavy: fits of ~200 stills; felix)
    uv run python -m ident.geomstudy plots doc                                         (light: from the JSON files)"""

from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "bench" / "results" / "2026-12-01-geomid"
RECS = ("geom-1201d", "geom-1201f", "geom-1201h", "geom-1201i")  # one encoder frame (rev 88, the same zero and turns)
SCAN_RECS = ("geom-1201t", "geom-1201u")  # the symmetric scans of legs 0-2 and 3-5 (rev 92: another encoder frame, its offsets fitted)
HEAVY = ("main", "anchor", "jumps", "variants", "load", "rep", "pilot")
LIGHT = ("plots", "summary", "doc")
DOC = Path(__file__).resolve().parents[2] / "docs" / "geometric-identification.md"  # its marked blocks: `doc` rewrites them
