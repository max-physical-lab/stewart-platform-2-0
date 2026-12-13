"""#434: the IMU probe limits (host/calrun/imuturn.py D_OK_DEG, D_APART_DEG) are pinned to the Monte Carlo and the sweep that chose them
(bench/imu434/, record bench/results/2026-12-13-imu434/record.json). Rule (12-13): D_OK 0.30 fixed; D_APART the largest of 0.20/0.22/0.25/0.28
that keeps home noise-free resolved, home's noisy acceptance at least 85%, and the leg-model's wrong accepts within the prior limits' at
1.0/1.5/2.0× scale. No value passes, so the prior limits 0.17/0.20 ship. A change to either constant fails here until the record is re-run."""

import json
from pathlib import Path

from host.calrun import imuturn as T

REC = Path(__file__).resolve().parents[1] / "bench" / "results" / "2026-12-13-imu434"
SWEPT = [0.20, 0.22, 0.25, 0.28]


def _json(name: str) -> dict:
    return json.loads((REC / name).read_text())


def _jsonl(name: str) -> dict:
    return {scale: o for line in (REC / name).read_text().splitlines() if line.startswith("{") for scale, o in json.loads(line).items()}


def _wrong_bar() -> dict[str, int]:
    """The prior limits' wrong accepts per leg scale (probe_mc_leg.jsonl): no candidate may exceed them."""
    return {scale: o["pairs"]["0.17/0.2"]["wrong_pass"] for scale, o in _jsonl("probe_mc_leg.jsonl").items()}


def _passes(d_apart: float) -> bool:
    home = _json("sweep_home.json")["sweep"][f"{d_apart:.2f}"]["home"]
    free, noisy = home["noise_free"], home["noisy"]
    legs = _jsonl("probe_mc_leg2.jsonl")
    return (
        free["refused"] == 0
        and free["wrong"] == 0
        and noisy["ok"] >= 0.85 * noisy["trials"]
        and all(legs[s]["sweep"][f"0.30/{d_apart:.2f}"]["wrong_pass"] <= bar for s, bar in _wrong_bar().items())
    )


def test_the_limits_in_force_are_the_ones_the_sweep_chose():
    assert [T.D_OK_DEG, T.D_APART_DEG] == _json("record.json")["chosen"] == [0.17, 0.20]


def test_no_swept_d_apart_passes_all_three_criteria_so_the_prior_limits_ship():
    assert [d for d in SWEPT if _passes(d)] == []


def test_zero_model_no_wrong_accept_at_the_limits_in_force_for_every_zero_sd_and_pose():
    for name, sds in [("mc_zero_sd_run_a.json", None), ("mc_zero_sd_run_b.json", ["1.6"]), ("mc_zero_sd_home.json", ["1.6"])]:
        run = _json(name)
        for p in run["poses"].values():
            for sz, block in p["sigz"].items():
                if sds is None or sz in sds:
                    assert block["grid"]["0.17/0.20"]["wrong_all"] == 0, (name, sz)


def test_the_12_07_real_run_is_accepted_by_the_limits_in_force():
    assert 0.113 <= T.D_OK_DEG and 0.273 >= T.D_APART_DEG
