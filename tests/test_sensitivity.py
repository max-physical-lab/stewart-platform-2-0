"""balance/sensitivity.py: the paired verdicts of the calibration sweep (no simulation here)."""

from balance import sensitivity as S


def _t(i, settle, lost=False):
    return {"i": i, "settle": settle, "lost": lost}


def test_rows_start_with_the_unperturbed_run_and_a_level_row_moves_the_hidden_range_only():
    rs = S.rows("level")
    assert rs[0][0] == "base" and rs[0][2] == "" and [r[3] for r in rs[1:]] == [0.5, 3.0, 5.0] and all(r[2] == "" for r in rs)
    kp = S.rows("servo")
    assert ("kp", 0.7, "kp=0.7", S.MC.LEVEL) in kp


def test_a_row_is_paired_trial_by_trial_and_tolerated_inside_the_margins():
    base = [_t(i, 1.0 + 0.01 * i) for i in range(20)]
    same = S.paired(base, [_t(i, 1.0 + 0.01 * i) for i in range(20)])
    slower = S.paired(base, [_t(i, 1.2 + 0.01 * i) for i in range(20)])
    ref = S.paired(base, base)
    assert same["paired_median"] == 0 and S.tolerated(same, ref) and not S.tolerated(slower, ref)
    assert slower["paired_median"] > S.MEDIAN_S
    lost = S.paired(base, [_t(i, None if i == 3 else 1.0 + 0.01 * i) for i in range(20)])
    assert lost["unsettled"] == 1 and not S.tolerated(lost, ref)


def test_the_report_lists_the_largest_tolerated_step_and_the_smallest_out(tmp_path):
    import json
    base = {"quantity": "base", "level": None, "unsettled": 0, "paired_median": 0.0, "settle_p90": 1.3}
    rows = [base, {**base, "quantity": "kp", "level": 0.7}, {**base, "quantity": "kp", "level": 1.3, "paired_median": 0.2}]
    (tmp_path / "sensitivity.json").write_text(json.dumps({"rows": rows}))
    out = S.report([tmp_path])
    assert "| kp | 0.7✓, 1.3✗ | 0.7 | 1.3 |" in out


def test_a_row_where_nothing_settles_is_out_not_a_crash():
    base = [_t(i, 1.0 + 0.01 * i) for i in range(20)]
    none = S.paired(base, [_t(i, None) for i in range(20)])
    assert none["unsettled"] == 20 and none["paired_median"] is None and not S.tolerated(none, S.paired(base, base))
