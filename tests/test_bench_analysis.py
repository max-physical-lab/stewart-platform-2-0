import gzip
import json

import pytest

from bench.lab_analysis import analyze


def test_speed_audit_uses_bracketing_samples_and_selected_drive(tmp_path):
    path = tmp_path / "raw.json.gz"
    frame = lambda counts: "31" + counts.to_bytes(6, "big", signed=True).hex() + "00"
    with gzip.open(path, "wt") as stream:
        json.dump({"frames": [[0, 3, frame(0)], [500_000, 3, frame(8192)], [250_000, 3, "32001e00"],
                              [250_000, 4, "32000000"]], "sends": [], "meta": {}}, stream)
    result = analyze(path, 3)
    assert result["drive_speed_samples"] == 1
    assert result["comparisons"][0]["drive_rpm"] == 30
    assert result["comparisons"][0]["position_rpm"] == pytest.approx(60)
