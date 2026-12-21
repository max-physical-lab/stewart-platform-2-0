"""bench/score_tapes.py: the numbers its offline table is read from, by a hand-made document (not a recording)."""

import numpy as np
import pytest

from bench import score_tapes


def _doc(delay_s: float = 0.1, dt: float = 0.01, n: int = 200) -> dict:
    """A setpoint that ramps in z (and rolls) and a pose that follows it `delay_s` late."""
    t = np.arange(n) * dt
    sp = np.zeros((n, 6))
    sp[:, 2] = 100.0 * np.sin(2 * np.pi * t / 1.0)  # mm
    sp[:, 3] = 5.0 * np.sin(2 * np.pi * t / 2.0)  # deg
    k = round(delay_s / dt)
    pose = np.vstack([np.zeros((k, 6)), sp[: n - k]]) if k else sp.copy()
    return {"t": t.tolist(), "base": [{"pose": p.tolist()} for p in pose], "extra": {"setpoint": sp.tolist()}}


def test_the_delay_that_best_follows_the_setpoint_is_found_and_leaves_nothing():
    d = score_tapes.dynamics(_doc(0.1))
    assert d["lag_ms"] == 100.0
    assert d["left_mm"]["max"] == pytest.approx(
        0.0, abs=1e-6
    )  # (the first 0.1 s of the pose is the start: the shift leaves only the rest)


def test_no_delay_is_zero_and_the_span_and_speed_are_the_setpoints_own():
    d = score_tapes.dynamics(_doc(0.0))
    assert d["lag_ms"] == 0.0 and d["left_mm"]["max"] == 0.0
    assert d["sp_span_mm"] == pytest.approx(200.0, abs=1.0)  # +-100 mm in z
    assert d["sp_span_deg"] == pytest.approx(
        10.0, abs=0.2
    )  # +-5 deg in roll: the rotation columns, not the translation's
    assert d["sp_peak_mm_s"] == pytest.approx(2 * np.pi * 100.0, rel=0.02)


def test_the_distance_left_leaves_out_the_samples_whose_reads_were_old():
    """#635: as the score does; the file's ages are ms per leg, null: not read yet."""
    doc = _doc(0.1)
    doc["base"][50]["pose"] = [0, 0, 500.0, 0, 0, 0]
    doc["extra"]["read_age"] = [[5.0] * 6 for _ in doc["t"]]
    assert score_tapes.dynamics(doc)["left_mm"]["max"] > 100  # (read in time: the plate's)
    doc["extra"]["read_age"][50] = [5.0, 400.0, 5.0, 5.0, 5.0, 5.0]
    d = score_tapes.dynamics(doc)
    assert d["lag_ms"] == 100.0 and d["left_mm"]["max"] == pytest.approx(0.0, abs=1e-6)


def test_the_motion_type_is_the_mode_then_the_routine_then_the_script_then_the_run_kind():
    assert (
        score_tapes.kind_of({"meta": {"mode": "balance", "routine": "x", "script": "y"}, "run_kind": "z"})
        == "mode balance"
    )
    assert score_tapes.kind_of({"meta": {"routine": "x", "script": "y"}, "run_kind": "z"}) == "routine"
    assert score_tapes.kind_of({"meta": {"script": "y"}, "run_kind": "z"}) == "y"
    assert score_tapes.kind_of({"run_kind": "z"}) == "z"
    assert score_tapes.kind_of({}) == "unknown"


def _row(mm: float, name: str) -> dict:
    return {
        "name": name,
        "kind": "routine",
        "score": {"track_mm": {"max": mm}, "track_deg": {"max": mm / 10}},
        "dynamics": {"lag_ms": 10.0, "left_mm": {"max": mm / 2}},
    }


def test_the_table_reports_the_median_the_p90_the_worst_and_its_name():
    rows = [_row(float(i), f"t{i}") for i in range(1, 11)]  # 1 .. 10 mm
    line = score_tapes.table(rows).splitlines()[1].split()
    assert line[0] == "routine" and line[1] == "10"
    assert (
        float(line[2]) == 5.5 and float(line[3]) == 10.0 and float(line[4]) == 10.0
    )  # median, p90 (index int(0.9 * 10) = 9), max
    assert float(line[5]) == 1.0 and line[-1] == "t10"  # the largest deg, the worst's name
    assert float(line[7]) == 5.0  # the largest distance left after the delay


def test_the_ball_table_lists_each_balance_trial_s_own_score_and_says_when_a_tape_has_none():
    ball = {"ball_mm": {"max": 12.3, "rms": 4.5}, "settle_s": None, "held_s": 7.25, "unseen_s": 0.5}
    rows = [
        {"name": "s2-a", "kind": "mode balance", "ball": ball},
        {
            "name": "s2-b",
            "kind": "mode balance",
            "ball": {**ball, "untracked_s": 3.0},
        },  # (#772: a refused ball is not a clean tape)
        {"name": "old-b", "kind": "mode balance", "ball": None},
        {
            "name": "x",
            "kind": "mode balance",
            "ball": {"measured": False, "why": "the camera had the ball on fewer than two frames of the window"},
        },
        {"name": "w", "kind": "routine", "ball": None},
    ]
    lines = score_tapes.ball_table(rows).splitlines()[1:]
    assert len(lines) == 4  # (a routine is not a balance trial)
    assert lines[0].split() == ["s2-a", "12.3", "4.5", "-", "7.25", "0.50", "-"]  # (kept before #667: no untracked_s)
    assert lines[1].split() == ["s2-b", "12.3", "4.5", "-", "7.25", "0.50", "3.00"]
    assert "no ball score" in lines[2] and "fewer than two frames" in lines[3]


def test_scoring_a_tape_writes_nothing_beside_it(tmp_path):
    """#637: the export of a tape also writes its manifest; the scorer reads other people's folders and leaves them as they were."""
    from host.tapes.tapeout import write_run
    from tests.test_tape_export import LEGACY_HEADER, served_run

    tapes, out = tmp_path / "tapes", tmp_path / "scratch"
    tapes.mkdir()
    out.mkdir()
    p = write_run(
        tapes / "old1.tape.mcap", LEGACY_HEADER, served_run(1000), trim=None, loop={"ticks": 1000}, ended="done"
    )
    before = sorted(x.name for x in tapes.iterdir())
    row = score_tapes.score_tape(p, out)
    assert sorted(x.name for x in tapes.iterdir()) == before and row["score"]["track_mm"]
    assert (out / "old1.manifest.json").exists()  # (the manifest went to the scratch folder, with the document)
