"""tools/visionimport.py (P3.4): felix's skip-baseline.json imported into the store, report-only on the source, the board's yaw
flagged as the twin (felix's file: −120.4°). No camera: the file is written here."""

import importlib.util
import json
from pathlib import Path

import numpy as np

from host.calstore import CalStore
from vision.intrinsics import Intrinsics

TOOL = Path(__file__).resolve().parent.parent / "tools" / "visionimport.py"
_spec = importlib.util.spec_from_file_location("visionimport", TOOL)
assert _spec and _spec.loader
VI = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(VI)


def test_the_import_is_report_only_and_flags_the_twin(tmp_path):
    src = tmp_path / "skip-baseline.json"
    intr = Intrinsics(np.array([[650.0, 0, 640.0], [0, 650.0, 480.0], [0, 0, 1]]), np.zeros(5), (1280, 960), 0.6, 40, True)
    src.write_text(json.dumps({"cam": [1.0, 0, 0, 0, 0, 0], "board": [0.4, -0.3, -120.377, 0.002], "rod_mm": [0.5] * 6,
                               "intr": intr.to_json(), "rms_px": 0.6, "stills": 38}))
    before = src.read_bytes()
    calib = tmp_path / "calibration.json"
    assert VI.main([str(src), "--calib", str(calib)]) == 0
    doc = CalStore(calib).read()
    assert doc["lens"]["quality"] == "warn" and doc["lens"]["rec"] == "imported:skip-baseline"  # never "good" on its own word
    m = doc["board"]["model"]
    assert m["twin_suspect"] is True and m["stale"] == "imported: basis unknown" and m["basis"] == {"rev": None, "imported": True}
    assert src.read_bytes() == before  # the source is not moved or changed (D7)
