"""imuana's holds: each hold's IMU mean is taken over the hold's own span (mono0..mono1), not over a camera still's one `mono`."""

import json
from pathlib import Path

import numpy as np

from host.analysis.imuana import hold_data


class _Ik:
    def forward(self, q, guess):
        return np.array([0.0, 0.0, 32.5, 2.0, -1.0, 0.0])


def test_camera_hold_keeps_its_span(tmp_path: Path) -> None:
    row = {"k": 0, "q": [0.0] * 6, "mono0": 100.0, "mono1": 102.0, "mono": 101.0, "ids": [1], "px": [[0.0, 0.0]]}
    (tmp_path / "holds.jsonl").write_text(json.dumps(row) + "\n")
    tmap = np.arange(99.0, 103.0, 0.005)
    f = np.tile([0.0, 0.0, 1.0], (len(tmap), 1))
    R, fm, Rc, spans = hold_data(_Ik(), tmp_path, {"off": 0.0, "f": f}, tmap, 0.0)
    assert len(R) == 1 and spans == [(100.0, 102.0)]
    np.testing.assert_allclose(fm[0], [0.0, 0.0, 1.0])
    assert Rc == [None]
