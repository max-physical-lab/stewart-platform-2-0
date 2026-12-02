"""The docs quote the crank the machine is built with: one owner (cad/hardware.json crank_len, realised in rig.json),
and the CAD's 68.8 mm only where a line says it is the CAD's (or the STEP's)."""

import json

from core import paths
from core.rig import rig_of

DOCS = ("README.md", "CLAUDE.md", "docs/hardware/lessons-from-1.0.md")


def test_docs_quote_the_built_crank():
    owner = json.loads((paths.ROOT / "cad" / "hardware.json").read_text())["crank_len"]
    assert all(abs(g["crank_len"] - owner) < 1e-3 for g in rig_of()["legs"])
    for name in DOCS:
        text = (paths.ROOT / name).read_text()
        assert f"{owner:g} mm" in text, name
        for line in text.splitlines():
            if "68.8" in line:
                assert "CAD" in line or "STEP" in line, (name, line)
