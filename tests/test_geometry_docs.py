"""The docs quote the crank the machine is built with: one owner (cad/hardware.json crank_len, realised in rig JSON),
and the CAD's 68.8 mm only where a line says it is the CAD's (or the STEP's)."""

import json
import re
import subprocess

from core import paths
from core.rig import rig_of

SELECTED_BY = ("*.md", "*.py")

DOCS = ("README.md", "CLAUDE.md", "docs/hardware/lessons-from-1.0.md")
CAD_CRANK = re.compile(r"68\.8(?!\d)|68\.80+(?!\d)")  # 68.8, 68.80, 68.800: the CAD's crank (cad/hardware.json note)
EXEMPT_DIRS = ("tests/", "bench/", "web/assets/")  # fixtures and recorded data quote whatever they were run with


def test_docs_quote_the_built_crank():
    owner = json.loads((paths.ROOT / "cad" / "hardware.json").read_text())["crank_len"]
    assert all(abs(g["crank_len"] - owner) < 1e-3 for g in rig_of()["legs"])
    for name in DOCS:
        text = (paths.ROOT / name).read_text()
        assert f"{owner:g} mm" in text, name


def test_every_tracked_doc_and_comment_labels_the_cad_crank():
    """Every tracked .md/.py line that quotes the CAD's 68.8 mm says it is the CAD's or the STEP's (not the built 108.6 mm crank)."""
    names = subprocess.run(
        ["git", "-C", str(paths.ROOT), "ls-files", "*.md", "*.py"], capture_output=True, text=True, check=True
    ).stdout.split()
    bad = []
    for name in names:
        if name.startswith(EXEMPT_DIRS):
            continue
        for line in (paths.ROOT / name).read_text(errors="replace").splitlines():
            if CAD_CRANK.search(line) and not ("CAD" in line or "STEP" in line):
                bad.append((name, line.strip()[:120]))
    assert not bad, bad
