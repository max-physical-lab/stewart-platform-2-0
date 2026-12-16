"""bench/card: the scorecard's numbers on synthetic trials whose every value is known by construction."""

import json
import math

import numpy as np
import pytest

from bench.card.axes import AXES, BY_NAME, Axis, interval, passed, quantile, share_within
from bench.card.card import aa_check, across, ball_group, beats, build, censored, front, gap, stratum
from bench.card.plan import Z95, plan, trials_needed
from bench.card.plan import text as plan_text
from bench.card.measure import measure
from bench.card.read import mark_swaps
from bench.card.render import report
from bench.card.trial import SIGHT_HZ, Trial, from_log, of, thin


def make(path, secs=20.0, marks=(), tilt=None, hz=60.0, meta=None, **kw):
    """A trial: the ball at path(t) -> (x, y) mm sampled at `hz`, the tilt tilt(t) -> (roll, pitch) deg at 200 Hz (level by default)."""
    t = np.arange(0.0, secs, 1.0 / hz)
    tick = np.arange(0.0, secs, 0.005)
    xy = np.array([path(x) for x in t], float)
    tl = np.array([(tilt or (lambda s: (0.0, 0.0)))(x) for x in tick], float)
    return of(t, xy, tick, tl, list(marks), secs, meta=meta or {}, **{"cap_deg": 12.0, **kw})


def steps_of(rec):
    return rec["steps"]


def test_a_ball_that_decays_to_the_target_settles_when_the_log_says_and_ends_at_zero():
    rec = measure(make(lambda t: (50.0 * math.exp(-t), 0.0)))
    (s,) = steps_of(rec)
    assert s["settle_s"] == pytest.approx(math.log(5.0), abs=0.05)  # (inside 10 mm when 50 e^-t = 10)
    assert s["final_mm"] < 0.01 and s["hold_mm"] < 0.01 and s["overshoot_mm"] == 0.0 and s["exits"] == 0
    assert passed(rec) and not rec["tracking_lost"]


def test_a_step_that_overshoots_by_twelve_is_twelve_and_leaves_the_band_once():
    path = lambda t: (
        float(np.interp(t, [0, 2, 3, 5, 20], [0, 0, 72, 60, 60])),
        0.0,
    )  # (to 72 at 3 s, back to the target 60 at 5 s)
    rec = measure(make(path, marks=[(2.0, 60.0, 0.0)]))
    first, second = steps_of(rec)
    assert "settle_s" not in first  # (the ball sat at the target: no step)
    assert second["overshoot_mm"] == pytest.approx(12.0, abs=0.1)
    assert second["reach_s"] == pytest.approx(50 / 72, abs=0.03) and second["settle_s"] == pytest.approx(
        4 / 3, abs=0.03
    )
    assert second["exits"] == 1 and second["final_mm"] == pytest.approx(0.0, abs=0.01)


def test_a_step_that_never_settles_is_inf_and_fails_the_trial():
    rec = measure(make(lambda t: (30.0, 0.0)))
    assert steps_of(rec)[0]["settle_s"] == math.inf and not passed(rec)


def test_slips_are_the_times_a_resting_ball_starts_to_roll_per_minute_of_hold():
    def path(t):  # (rests; three hops of 10 mm in 0.1 s: 100 mm/s)
        return (10.0 * sum(float(np.clip((t - h) / 0.1, 0, 1)) for h in (6.0, 10.0, 14.0)), 0.0)

    rec = measure(make(path, secs=20.0))
    (s,) = steps_of(rec)
    assert s["slips"] == 3 and s["hold_s"] == 18.0
    assert BY_NAME["slips_per_min"].value([rec]) == pytest.approx(10.0)


def test_a_slow_drift_is_no_slip():
    rec = measure(make(lambda t: (2.0 * t, 0.0), secs=12.0))  # 2 mm/s never reaches 25
    assert steps_of(rec)[0]["slips"] == 0


def test_jitter_is_the_rms_of_the_tilt_rate_and_the_cap_share_is_the_time_near_it():
    f = 2.0
    rec = measure(make(lambda t: (0.0, 0.0), tilt=lambda t: (math.sin(2 * math.pi * f * t), 0.0)))
    assert steps_of(rec)[0]["jitter_dps"] == pytest.approx(2 * math.pi * f / math.sqrt(2), rel=0.03)  # (A = 1 deg)
    rec = measure(make(lambda t: (0.0, 0.0), tilt=lambda t: (0.0, 0.0) if t < 0.01 else (11.5, 0.0), cap_deg=12.0))
    s = steps_of(rec)[0]
    assert s["peak_tilt_deg"] == pytest.approx(11.5) and s["near_cap_pct"] > 99.0  # (11.5 is within 1 deg of 12)
    rec = measure(make(lambda t: (0.0, 0.0), tilt=lambda t: (0.0, 5.0)))
    assert steps_of(rec)[0]["near_cap_pct"] == 0.0


def test_a_ball_unseen_at_the_end_or_off_the_plate_is_tracking_lost_and_one_that_stays_is_not():
    t = np.arange(0.0, 10.0, 1 / 60)
    tick = np.arange(0.0, 10.0, 0.005)
    zero = np.zeros((len(tick), 2))
    gone = of(t[t < 7.0], np.zeros((int((t < 7.0).sum()), 2)), tick, zero, [], 10.0, cap_deg=12.0)
    off = of(t, np.full((len(t), 2), 300.0), tick, zero, [], 10.0, cap_deg=12.0, edge_mm=140.0)
    here = of(t, np.zeros((len(t), 2)), tick, zero, [], 10.0, cap_deg=12.0)
    assert measure(gone)["tracking_lost"] and measure(off)["tracking_lost"] and not measure(here)["tracking_lost"]


def test_a_push_is_timed_from_leaving_the_far_ring_to_resting_again():
    path = lambda t: (float(np.interp(t, [0, 6, 6.5, 7.5, 9, 20], [0, 0, 80, 80, 0, 0])), 0.0)
    rec = measure(make(path))
    (p,) = rec["pushes"]
    assert p["peak_mm"] == pytest.approx(80.0, abs=0.5) and 2.0 < p["back_s"] < 3.5
    never = measure(make(lambda t: (float(np.interp(t, [0, 6, 6.5, 20], [0, 0, 80, 80])), 0.0)))
    assert never["pushes"][0]["back_s"] == math.inf


def test_a_dense_log_is_thinned_to_the_cameras_rate_and_from_log_reads_a_simulator_log():
    t = np.arange(0.0, 5.0, 0.001)
    assert np.diff(t[thin(t, SIGHT_HZ)]).min() >= 1 / SIGHT_HZ - 1e-9
    log = {"t": t, "pos": np.stack([40 * np.exp(-t), 0 * t], axis=1), "cmd": np.zeros((len(t), 6))}
    tr = from_log(log, meta={"variant": "a"}, cap_deg=12.0)
    assert len(tr.t) < 5 * 61 and tr.t_end == pytest.approx(4.999) and not measure(tr)["tracking_lost"]


def test_quantiles_have_no_nan_with_an_inf_and_the_worst_is_inf():
    assert quantile([1.0, 2.0, math.inf], 0.5) == 2.0 and quantile([1.0, math.inf, math.inf], 0.9) == math.inf
    assert quantile([], 0.5) is None


def rec_of(settles, variant="a", ball=None, source="sim"):
    steps = [
        {"seen": True, "secs": 5.0, "hold_s": 3.0, "slips": 0, "final_mm": 1.0, "settle_s": s, "overshoot_mm": 0.0}
        for s in settles
    ]
    return {
        "meta": {
            "variant": variant,
            "source": source,
            "ball": ball or {"radius_mm": 33.5, "roll_mm_s2": 110, "breakaway_deg": 3.9},
        },
        "tracking_lost": False,
        "steps": steps,
        "pushes": [],
    }


def test_the_share_within_any_tolerance_comes_from_the_same_pool():
    recs = [rec_of([1.0]), rec_of([1.0])]
    recs[0]["steps"][0]["final_mm"] = 4.0
    assert share_within(recs, 3.0) == 0.5 and share_within(recs, 5.0) == 1.0


def test_balls_are_never_pooled_and_a_group_is_the_identified_ball():
    a, b = rec_of([1.0]), rec_of([1.0], ball={"radius_mm": 43.0, "roll_mm_s2": 0})
    card = build([a, b])
    assert set(card) == {ball_group(a["meta"]), ball_group(b["meta"])} and len(card) == 2
    assert ball_group({"group": "rand"}) == "rand" and ball_group({}) == "?"
    assert (
        stratum({"ball": {"breakaway_deg": 2.0}}) != stratum({"ball": {"breakaway_deg": 5.0}}) and stratum({}) is None
    )


def cell(**vals):
    return {"trials": 8, "steps": 40, "axes": {k: {"value": v, "lo": v - w, "hi": v + w} for k, (v, w) in vals.items()}}


def test_a_variant_better_on_one_axis_and_worse_on_another_is_on_the_front_with_the_other():
    cells = {
        "a": cell(final_mm_p50=(2.0, 0.2), slips_per_min=(5.0, 0.5)),
        "b": cell(final_mm_p50=(4.0, 0.2), slips_per_min=(1.0, 0.5)),
    }
    assert front(cells)["front"] == ["a", "b"]


def test_a_variant_clearly_worse_everywhere_is_beaten_and_says_by_whom_and_on_what():
    cells = {
        "a": cell(final_mm_p50=(2.0, 0.2), slips_per_min=(1.0, 0.5)),
        "c": cell(final_mm_p50=(4.0, 0.2), slips_per_min=(5.0, 0.5)),
    }
    f = front(cells)
    assert f["front"] == ["a"] and f["beaten_by"] == {"c": {"a": ["final_mm_p50", "slips_per_min"]}}


def test_a_difference_inside_the_interval_is_a_tie_and_higher_is_better_for_a_rate_of_passing():
    cells = {"a": cell(final_mm_p50=(2.0, 1.0)), "b": cell(final_mm_p50=(2.5, 1.0))}
    assert front(cells)["front"] == ["a", "b"]
    hi, lo = cell(pass_rate=(1.0, 0.05)), cell(pass_rate=(0.5, 0.05))
    assert beats(hi, lo, (BY_NAME["pass_rate"],)) == ["pass_rate"] and beats(lo, hi, (BY_NAME["pass_rate"],)) is None


def test_an_inf_never_beats_a_finite_value_and_two_infs_tie():
    inf, fin = cell(settle_s_p50=(math.inf, 0.0)), cell(settle_s_p50=(3.0, 0.1))
    ax = (BY_NAME["settle_s_p50"],)
    assert beats(fin, inf, ax) == ["settle_s_p50"] and beats(inf, fin, ax) is None and beats(inf, inf, ax) == []


def test_the_gap_is_the_real_value_over_the_sim_value_per_variant_on_both_machines_only():
    card = build(
        [
            rec_of([1.0, 1.0], source="sim"),
            rec_of([2.0, 2.0], source="real"),
            rec_of([1.0], variant="only-sim", source="sim"),
        ]
    )
    (group,) = card
    g = gap(card[group])
    assert list(g) == ["a"] and g["a"]["settle_s_p50"]["ratio"] == 2.0


def test_the_report_prints_every_axis_it_has_and_the_front():
    text = report(
        build([rec_of([1.0, 1.0], variant="a") for _ in range(3)] + [rec_of([5.0, 5.0], variant="b") for _ in range(3)])
    )
    assert "Pareto front" in text and "settle_s_p50" in text and "b is beaten by a" in text


def test_every_axis_has_a_unique_name_and_a_direction():
    assert len({a.name for a in AXES}) == len(AXES) and all(isinstance(a, Axis) and a.better in (-1, 1) for a in AXES)


def test_a_trial_survives_its_json_and_scores_the_same():
    path = lambda t: (float(np.interp(t, [0, 2, 3, 5, 20], [0, 0, 72, 60, 60])), 0.0)
    tr = make(path, marks=[(2.0, 60.0, 0.0)], tilt=lambda t: (math.sin(3 * t), 0.5), meta={"variant": "x"})
    again = Trial.from_dict(json.loads(json.dumps(tr.to_dict())))
    a, b = measure(tr), measure(again)
    assert a["meta"] == b["meta"] and a["pushes"] == b["pushes"]
    for x, y in zip(a["steps"], b["steps"], strict=True):
        assert {k: v for k, v in x.items() if k != "jitter_dps"} == pytest.approx(
            {k: v for k, v in y.items() if k != "jitter_dps"}, abs=0.02
        )
        assert x["jitter_dps"] == pytest.approx(y["jitter_dps"], rel=0.01)


def test_a_difference_under_the_axis_resolution_is_a_tie_and_an_axis_with_no_interval_makes_no_claim():
    a, b = (
        cell(near_cap_pct=(0.0, 0.0)),
        cell(near_cap_pct=(0.4, 0.0)),
    )  # (0.4 percentage points: under the 1 % the share is read at)
    assert beats(a, b, (BY_NAME["near_cap_pct"],)) == [] and beats(b, a, (BY_NAME["near_cap_pct"],)) == []
    few = {"trials": 2, "steps": 8, "axes": {"push_back_s_p90": {"value": 0.2, "lo": None, "hi": None}}}
    many = {"trials": 8, "steps": 40, "axes": {"push_back_s_p90": {"value": 9.0, "lo": None, "hi": None}}}
    assert beats(few, many, (BY_NAME["push_back_s_p90"],)) == []


def test_two_trials_give_no_interval_and_three_do():
    recs = [rec_of([1.0]) for _ in range(3)]
    ax = BY_NAME["final_mm_p50"]
    assert interval(ax, recs[:2]) is None and interval(ax, recs) is not None


def test_a_hole_in_the_sightings_is_the_dropout_gap_and_is_no_tracking_loss():
    t = np.arange(0.0, 10.0, 1 / 60)
    keep = (t < 5.0) | (t > 5.06)  # (a 60 ms hole in the middle)
    tick = np.arange(0.0, 10.0, 0.005)
    tr = of(t[keep], np.zeros((int(keep.sum()), 2)), tick, np.zeros((len(tick), 2)), [], 10.0, cap_deg=12.0)
    rec = measure(tr)
    assert steps_of(rec)[0]["dropout_gap_s"] == pytest.approx(0.077, abs=0.01) and not rec["tracking_lost"]


def swap_trial(first_seen=1.3, start=60.0, rate=1.0, **meta):
    """A trial on a new ball: unseen until `first_seen`, then at `start` mm from the target and decaying with `rate` per s."""
    gone = float("nan")
    return make(
        lambda t: (gone, gone) if t < first_seen else (start * math.exp(-rate * (t - first_seen)), 0.0),
        meta={"swap": True, **meta},
    )


def test_a_trial_on_a_new_ball_is_caught_when_first_seen_and_arrives_when_it_stays_inside_the_band():
    (row,) = measure(swap_trial())["swap"]
    assert row["catch_s"] == pytest.approx(1.3, abs=1 / SIGHT_HZ)
    assert row["arrive_s"] == pytest.approx(1.3 + math.log(6.0), abs=0.05)  # (60 e^-(t-1.3) = 10)


def test_a_trial_that_is_not_on_a_new_ball_has_no_swap_row_and_a_ball_never_inside_is_inf():
    assert measure(make(lambda t: (50.0 * math.exp(-t), 0.0)))["swap"] == []
    (row,) = measure(swap_trial(start=60.0, rate=0.0))["swap"]
    assert row["catch_s"] == pytest.approx(1.3, abs=0.02) and math.isinf(row["arrive_s"])


def test_a_ball_close_to_the_target_still_has_an_arrival_time_below_the_step_minimum():
    (row,) = measure(swap_trial(start=8.0, first_seen=0.5))[
        "swap"
    ]  # (under STEP_MIN_MM: step_score scores no step, the arrival is still known)
    assert row["arrive_s"] == pytest.approx(0.5, abs=0.02)


def test_the_swap_axes_pool_only_the_trials_that_begin_on_a_new_ball_and_old_records_without_the_key_still_read():
    swaps = [measure(swap_trial(first_seen=s)) for s in (1.0, 1.2, 1.4)]
    plain = [measure(make(lambda t: (50.0 * math.exp(-t), 0.0))) for _ in range(3)]
    old = {k: v for k, v in plain[0].items() if k != "swap"}
    assert BY_NAME["swap_catch_s_p50"].value(swaps + plain + [old]) == pytest.approx(1.2, abs=0.02)
    assert BY_NAME["swap_catch_s_p50"].value(plain + [old]) is None
    assert interval(BY_NAME["swap_arrive_s_p50"], swaps) is not None


def test_swaps_are_marked_where_the_read_radius_changes_in_the_order_run():
    def one(r, **m):
        return make(lambda t: (0.0, 0.0), secs=2.0, meta={"read_radius_mm": r, **m} if r is not None else dict(m))

    got = mark_swaps([one(33.5), one(33.7), one(42.4), one(None), one(42.5), one(33.5, swap=False)])
    assert [tr.meta.get("swap") for tr in got] == [
        None,
        None,
        True,
        None,
        None,
        False,
    ]  # (a trial that says so itself keeps it; the first is not known to follow one)


def test_the_step_axes_read_only_the_trials_that_kept_the_ball_and_the_loss_is_its_own_axis():
    kept = measure(make(lambda t: (50.0 * math.exp(-t), 0.0)))
    lost = measure(
        make(lambda t: (50.0 * math.exp(-t), 0.0) if t < 10 else (500.0, 0.0))
    )  # (the ball is off the plate at the end)
    assert lost["tracking_lost"] and not kept["tracking_lost"]
    assert BY_NAME["hold_mm_p50"].value([lost]) is None and BY_NAME["slips_per_min"].value([lost]) is None
    assert BY_NAME["hold_mm_p50"].value([lost, kept]) == BY_NAME["hold_mm_p50"].value([kept])
    assert BY_NAME["tracking_lost_rate"].value([lost, kept]) == 0.5


def test_report_group_pools_records_of_different_balls(tmp_path):
    from bench.card.__main__ import main

    rows = tmp_path / "rows.jsonl"
    recs = [
        {**measure(make(lambda t: (50.0 * math.exp(-t), 0.0), meta={"variant": "v", "ball": {"radius_mm": r}})), "n": r}
        for r in (22, 30, 34)
    ]
    rows.write_text("\n".join(json.dumps(x) for x in recs) + "\n")
    out = tmp_path / "card.json"
    main(["report", str(rows), "--group", "rand", "-o", str(out)])
    card = json.loads(out.read_text())["card"]
    assert list(card) == ["rand"] and card["rand"]["?"]["v"]["trials"] == 3


def lcell(lost, w=0.05, **vals):
    """A cell with a tracking-lost rate of `lost` and the other axes as in `cell`."""
    return cell(tracking_lost_rate=(lost, w), **vals)


def test_a_variant_that_loses_the_ball_clearly_more_often_cannot_win_on_the_axes_of_the_trials_that_kept_it():
    safe = lcell(0.0, final_mm_p50=(4.0, 0.2), pass_rate=(0.9, 0.05))
    risky = lcell(0.55, final_mm_p50=(2.0, 0.2), pass_rate=(0.45, 0.05))
    assert (
        beats(risky, safe, tuple(BY_NAME[n] for n in ("final_mm_p50",))) == []
    )  # (its 2 mm is of the trials it kept: not a win)
    assert (
        beats(safe, risky, tuple(BY_NAME[n] for n in ("final_mm_p50",))) == []
    )  # (and the safe one is not made worse by it)
    f = front({"safe": safe, "risky": risky})
    assert f["front"] == ["safe"] and "risky" in f["beaten_by"]
    assert censored({"safe": safe, "risky": risky}) == {"risky"}


def test_a_loss_rate_inside_the_interval_censors_nothing():
    a, b = lcell(0.1, w=0.2, final_mm_p50=(2.0, 0.2)), lcell(0.0, w=0.2, final_mm_p50=(4.0, 0.2))
    assert censored({"a": a, "b": b}) == set()
    assert beats(a, b, (BY_NAME["final_mm_p50"],)) == ["final_mm_p50"]


def test_an_a_a_pair_that_separates_marks_the_session_invalid_and_a_pair_that_does_not_is_valid():
    base = {"final_mm_p50": (2.0, 0.2), "slips_per_min": (1.0, 0.3)}
    ok = {
        "A": {**cell(**base), "ctl": "rest=8"},
        "A'": {**cell(final_mm_p50=(2.1, 0.2), slips_per_min=(1.1, 0.3)), "ctl": "rest=8"},
    }
    assert aa_check(ok) == {"pairs": [{"a": "A", "b": "A'", "separated": []}], "valid": True}
    bad = {
        "A": {**cell(**base), "ctl": "rest=8"},
        "A'": {**cell(final_mm_p50=(5.0, 0.2), slips_per_min=(1.1, 0.3)), "ctl": "rest=8"},
        "B": cell(**base),
    }
    got = aa_check(bad)
    assert got["valid"] is False and got["pairs"] == [{"a": "A", "b": "A'", "separated": ["final_mm_p50"]}]
    assert (
        aa_check({"x": cell(**base), "y": cell(**base)})["valid"] is None
    )  # (no ctl, no declared pair: nothing to check)
    assert aa_check({"x": cell(**base), "y": cell(**base)}, [("x", "y")])["valid"] is True
    text = report({"g": {"real": bad}})
    assert "A/A FAILED" in text and "INVALID" in text


def test_the_verdict_over_balls_is_per_ball_and_names_the_balls_a_variant_is_beaten_on_or_has_no_data_for():
    good, poor = cell(final_mm_p50=(2.0, 0.2)), cell(final_mm_p50=(4.0, 0.2))
    card = {"b1": {"real": {"a": good, "b": poor}}, "b2": {"real": {"a": poor, "b": good}}, "b3": {"real": {"a": good}}}
    got = across(card, "real")
    assert got["a"]["front"] == ["b1", "b3"] and got["a"]["beaten"] == {"b2": ["b"]} and not got["a"]["holds"]
    assert got["b"]["front"] == ["b2"] and got["b"]["beaten"] == {"b1": ["a"]} and got["b"]["missing"] == ["b3"]


def test_trials_needed_scales_with_the_square_of_the_spread_over_the_difference_and_is_none_inside_the_resolution():
    n = trials_needed(1.0, 8, 1.0, 0.5)  # (half-width 1 over 8 trials, tell a difference of 1)
    assert n == math.ceil(8 * ((1.0 / Z95) * (Z95 + 0.8416 * math.sqrt(2)) / 1.0) ** 2)
    half = trials_needed(1.0, 8, 2.0, 0.5)
    assert (
        n is not None and half is not None and half <= math.ceil(n / 4) + 1 and trials_needed(1.0, 8, 0.5, 0.5) is None
    )
    assert trials_needed(math.inf, 8, 1.0, 0.0) is None and trials_needed(0.01, 8, 1.0, 0.0) == 3


def test_plan_reads_each_cell_and_asks_for_three_trials_before_it_can_say_anything():
    recs = [rec_of([float(i % 3 + 1)], variant="v") for i in range(8)] + [rec_of([1.0], variant="w") for _ in range(2)]
    rows = plan(build(recs), "settle_s_p50", 0.5)
    by = {r["variant"]: r for r in rows}
    assert by["v"]["per_arm"] is not None and by["w"]["half_width"] is None
    assert "run at least 3 first" in plan_text(rows, "settle_s_p50", 0.5, 0.8)
