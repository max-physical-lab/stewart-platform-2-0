"""evals/balltests.py: the climb over the levels (no plant: the runs are made up) and the commands a hub's runs are."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from bench.card import __main__ as card
from control.balltests import program
from evals import balltests as bt
from hw.ball import BALLS


def verdict(test: str, seed: int, how: str) -> dict[str, Any]:
    void = "blind" if how == "void" else None
    v: dict[str, Any] = {
        "test": test,
        "seed": seed,
        "ok": how == "ok",
        "void": void,
        "rail": {"contacts": int(how == "rail")},
    }
    if how == "rail":
        v["fail"] = {"why": "rail", "at_s": 7.5, "out_mm": 131.0, "speed_mm_s": 300, "unseen_s": 0.01}
    return v


def runs(plan: Callable[[str, int, int], str], made: list[tuple[str, int, int]]) -> bt.Runs:
    """Runs whose outcome `plan(test, seed, attempt)` says; each one made is kept in `made`."""

    def go(test, seeds, attempt):
        for s in seeds:
            made.append((test, s, attempt))
            yield verdict(test, s, plan(test, s, attempt))

    return go


def climb(plan, n=3, first=1, last=6, stop_early=True):
    made: list[tuple[str, int, int]] = []
    out = bt.climb("G", first, last, n, runs(plan, made), stop_early=stop_early, say=lambda _: None)
    return out, made


def test_the_climb_ends_at_the_first_level_with_a_failure_and_names_it():
    out, made = climb(lambda test, s, _: "rail" if (test, s) == ("G4", 1) else "ok")
    assert out["passed"] == 3 and out["failure"]["seed"] == 1 and out["why"] is None
    assert made[-1] == ("G4", 1, 0) and len(made) == 11, "a level that has failed is not run on, on a machine"
    said = bt.line([out], 1)
    assert said.splitlines()[0] == "G3" and "G4 seed 1: at the rail at 7.5 s, 131 mm out" in said


def test_the_simulator_makes_every_run_of_the_level_that_fails():
    out, made = climb(lambda test, s, _: "rail" if test == "G2" and s < 4 else "ok", n=20, stop_early=False)
    assert len(made) == 40 and (out["levels"][-1]["passed"], out["levels"][-1]["runs"]) == (16, 20)
    assert out["passed"] == 1 and out["failure"]["seed"] == 0


def test_a_void_run_is_made_again_and_counts_for_neither_side():
    out, made = climb(lambda test, s, k: "void" if (test, s, k) == ("G2", 1, 0) else "ok", last=2)
    assert out["passed"] == 2 and out["voids"] == 1 and out["failure"] is None
    assert made[3:] == [("G2", 0, 0), ("G2", 1, 0), ("G2", 2, 0), ("G2", 1, 1)]
    assert bt.line([out], 1) == "G2"


def test_a_machine_that_cannot_see_the_ball_ends_the_ladder_without_a_failure():
    out, made = climb(lambda test, s, _: "void" if test == "G2" else "ok")
    assert out["passed"] == 1 and out["failure"] is None and len(made) == 3 + bt.VOIDS_MAX
    assert "G2: 3 void runs, the last: blind" in bt.line([out], 1)


def test_a_ladder_from_a_later_level_says_so():
    out, _ = climb(lambda *_: "ok", first=3, last=4)
    assert bt.line([out], 3) == "G4  (from level 3)"
    out, _ = climb(lambda *_: "rail", first=3, last=4)
    assert bt.line([out], 3).startswith("G2  (from level 3)\nG: first failure: G3 seed 0")


@pytest.mark.parametrize(
    "words, why",
    [
        (["G", "--from", "7"], "G has levels 1 to 6"),
        (["G", "--from", "3", "--to", "2"], "--from 3 is after --to 2"),
    ],
)
def test_a_ladder_with_no_level_in_it_is_refused_and_names_no_level_as_passed(words, why, capsys, tmp_path):
    with pytest.raises(SystemExit) as end:
        bt.main([*words, "--hub", "real", "-o", str(tmp_path)])
    out = capsys.readouterr()
    assert end.value.code == 2 and why in out.err and out.out == ""


@pytest.mark.parametrize("words", [["--kf", "accel=60"], ["--truth", "rand"], ["--ball", "golf"]])
def test_what_only_the_simulator_can_do_is_refused_on_a_hub(words, capsys, tmp_path, monkeypatch):
    """Dropped without a word, the runs would be read as those of a filter, or a ball, they never had."""
    monkeypatch.setattr(bt, "on_hub", lambda *_: runs(lambda *_: "ok", []))
    with pytest.raises(SystemExit) as end:
        bt.main(["G", "--to", "1", *words, "--hub", "real", "-o", str(tmp_path)])
    assert end.value.code == 2 and f"{words[0]} is for the simulator" in capsys.readouterr().err


def test_each_balls_ladder_is_told_apart_and_a_failure_names_the_ball_the_host_did_not_know():
    known, _ = climb(lambda test, s, _: "rail" if test == "G5" else "ok")
    unknown, _ = climb(lambda test, s, _: "rail" if (test, s) == ("G3", 2) else "ok")
    ball = {"radius_mm": 24.1, "k": 0.71, "breakaway_deg": 1.6}
    for x, truth in ((known, "tennis"), (unknown, "rand:2")):
        x["failure"] |= {"truth": truth, "ball": ball}
    said = bt.line([{**known, "truth": "tennis"}, {**unknown, "truth": bt.RAND}], 1).splitlines()
    assert [x.split()[0] for x in said] == ["G4", "G:", "G2", "G:"]
    assert "tennis" in said[0] and "unknown ball" in said[2] and "no gate" in said[2]
    assert "24.1" not in said[1] and said[3].endswith("with rand:2: radius_mm 24.1, k 0.71, breakaway_deg 1.6")


@pytest.mark.parametrize(
    "words, balls",
    [
        ("", ["tennis:draw=0", "rand:0"]),
        ("--truth rand", ["rand:0"]),
        ("--truth tennis", ["tennis:draw=0"]),
        ("--truth golf", ["golf"]),
    ],
)
def test_a_simulated_ladder_is_climbed_with_the_hosts_ball_and_with_unknown_ones(
    monkeypatch, capsys, tmp_path, words, balls
):
    """Each run says which it was, in the lines of a part and in the ladder's file."""

    def run(self, test, attempt, seed):
        return {**verdict(test, seed, "ok"), "truth": self.spec(seed)}

    monkeypatch.setattr(bt.Machine, "run", run)
    monkeypatch.setattr(bt.procpool, "pool", lambda _: ThreadPoolExecutor(1))
    bt.main(["G1", "--seeds", "0", *words.split()])
    assert [json.loads(x)["truth"] for x in capsys.readouterr().out.splitlines()] == balls
    bt.main(["G", "--to", "1", "--runs", "1", "-o", str(tmp_path), *words.split()])
    ladders = json.loads((tmp_path / "balltests.json").read_text())["ladders"]
    assert [x["levels"][0]["verdicts"][0]["truth"] for x in ladders] == balls
    assert [x["truth"] for x in ladders] == [b.partition(":")[0] for b in balls]


def test_a_levels_steps_are_pooled_over_its_runs_and_a_hubs_are_not_made_up():
    step = {"settle_s": 0.6, "overshoot_mm": 2.0, "final_mm": 1.0, "exits": 0}
    runs = [{**verdict("G1", s, "ok"), "steps": {"n": 1, "each": [step]}} for s in range(3)]
    row = bt.climb("G", 1, 1, 3, lambda *_: iter(runs), stop_early=False, say=lambda _: None)["levels"][0]
    assert row["steps"]["settled"] == 3 and row["steps"]["settle_s"]["median"] == 0.6
    told = [{**verdict("G1", s, "ok"), "steps": {"n": 1, "settled": 1}} for s in range(3)]
    assert (
        bt.climb("G", 1, 1, 3, lambda *_: iter(told), stop_early=True, say=lambda _: None)["levels"][0]["steps"] is None
    )


def test_a_part_of_a_level_is_those_seeds_and_no_others_a_line_of_json_each(capsys):
    made: list[tuple[str, int, int]] = []
    raw = runs(lambda test, s, _: "rail" if s == 5 else "ok", made)
    bt.part(["G4"], bt.seeds("4-6"), lambda *x: ({**v, "trial": {"t": [0.0] * 9}} for v in raw(*x)))
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert made == [("G4", 4, 0), ("G4", 5, 0), ("G4", 6, 0)], "a failure does not end it: the other parts run on too"
    assert [(v["seed"], v["ok"]) for v in lines] == [(4, True), (5, False), (6, True)]
    assert not any("trial" in v for v in lines) and lines[1]["fail"]["why"] == "rail"


@pytest.mark.parametrize(
    "words", ["G --seeds 0-4", "G4", "G4 --seeds 4-0", "G4 --seeds a", "G4 --seeds 0-1 --hub sim --kf accel=60"]
)
def test_a_part_that_is_not_one_is_refused(words, capsys):
    with pytest.raises(SystemExit) as why:
        bt.main(words.split())
    assert why.value.code == 2 and "error:" in capsys.readouterr().err


def test_a_levels_paths_are_pooled_over_its_runs_and_said():
    path = {"rms_mm": 3.0, "max_mm": 6.0, "at_s": 4.0, "lag_ms": 40}
    runs = [{**verdict("F1", s, "ok"), "path": {**path, "rms_mm": 3.0 + s, "lag_ms": 40 - s}} for s in range(3)]
    told: list[str] = []
    row = bt.climb("F", 1, 1, 3, lambda *_: iter(runs), stop_early=False, say=told.append)["levels"][0]
    assert row["path"]["rms_mm"] == {"median": 4.0, "max": 5.0} and row["steps"] is None
    assert told == [
        "F1  3/3 passed, 0 void, rms off the path 4 (worst 5) mm, at most 6 (worst 6) mm, behind 39 (worst 40) ms"
    ]


def test_how_precise_f_was_is_one_figure_over_its_levels_and_the_other_modes_have_none():
    def path(test: str) -> dict[str, Any]:
        return {"rms_mm": 4.0 if test == "F1" else 12.0, "max_mm": 20.0, "at_s": 4.0, "lag_ms": 40}

    def runs(test: str, seeds, _):
        return ({**verdict(test, s, "ok"), "path": path(test)} for s in seeds)

    out = bt.climb("F", 1, 2, 3, runs, stop_early=False, say=lambda _: None)
    assert out["precision"] == [
        {"under_mm": 5.0, "mm_s": 48, "at_least": False},
        {"under_mm": 10.0, "mm_s": 81, "at_least": False},
    ]
    assert bt.line([out], 1) == "F2\nF: rms off the path under 5 mm up to 48 mm/s, under 10 mm up to 81 mm/s"
    assert climb(lambda *_: "ok")[0]["precision"] == []


def test_the_scorecards_record_is_of_points_to_rest_at_and_a_path_has_none(tmp_path):
    t = np.arange(0.0, 26.0, 0.01)
    log = log_of(np.zeros_like(t), t, t < 99.0)
    meta = {
        "source": "sim",
        "variant": "default",
        "seed": 0,
        "case": "G4",
        "ball": {},
        "group": "tennis",
        "swap": False,
    }
    records = {test: bt.raw(program(test, 0), log, meta) for test in ("G4", "F1")}
    assert records["G4"] is not None and records["F1"] is None
    runs = [{**verdict(test, 0, "ok"), "trial": r} for test, r in records.items()]
    file = tmp_path / "balltests.json"
    file.write_text(json.dumps({"ladders": [{"levels": [{"verdicts": runs}]}]}))
    assert len(card.load([file])) == 1


def test_a_hubs_run_is_the_clis_command_and_a_refusal_ends_the_ladder(monkeypatch):
    asked: list[list[str]] = []
    answers = [
        {"result": {"recorded": None}},
        {
            "result": {"trial": {"ok": False, "checks": [1], "test": verdict("G3", 0, "rail")}},
            "error": {"message": "x"},
        },
        {"result": {}},
        {"error": {"message": "power: off"}},
    ]

    def cli(words, **_):
        asked.append(words[3:])
        doc = answers[len(asked) - 1]
        return SimpleNamespace(returncode=int("error" in doc), stdout=json.dumps(doc))

    monkeypatch.setattr(subprocess, "run", cli)
    go = bt.on_hub("sim", True, "r1", "e=3")("G3", [0, 1], 1)
    with pytest.raises(SystemExit, match="G3 seed 1: power: off"):
        got = []
        for v in go:
            got.append(v)
    assert got[0]["fail"]["why"] == "rail" and got[0]["run"] == "r1-G3-0-v1" and got[0]["checks"] == [1]
    assert asked[0] == ["--hub", "sim", "sim", "place", "xy=0,0"]
    assert asked[1] == ["--hub", "sim", *"mode balance --test G3 --seed 0 --record r1-G3-0-v1 --ctl e=3".split()]


def log_of(x: np.ndarray, t: np.ndarray, seen: np.ndarray) -> dict[str, Any]:
    pos = np.column_stack([x, np.zeros_like(x)])
    frames = [SimpleNamespace(t=100.0 + a, xy=p if ok else None) for a, p, ok in zip(t, pos, seen, strict=True)]
    flat = np.zeros((len(t), 6))
    return {
        "t": t,
        "t0": 100.0,
        "began": 1.0,
        "level": 30.0,
        "told": [],
        "pushed": [],
        "cone": 12.0,
        "frames": frames,
        "pos": pos,
        "vel": 0 * pos,
        "cmd": flat,
        "pose": flat,
    }


def test_a_ball_that_left_the_plate_unseen_has_failed_where_the_plant_knows_it():
    """On a machine that run is void; the simulator's truth does not let a fall hide as one."""
    t = np.arange(0.0, 26.0, 0.01)
    p, x = program("G4", 0), np.where(t > 11.0, 200.0, 0.0)
    blind = bt.verdict(p, log_of(np.zeros_like(t), t, t < 11.0))
    assert blind["void"] is not None and "fail" not in blind
    fell = bt.verdict(p, log_of(x, t, t < 11.0))
    assert (
        fell["void"] is None and fell["fail"]["why"] == "rail" and fell["fail"]["at_s"] == pytest.approx(10.0, abs=0.05)
    )


def test_the_scorecards_record_of_a_push_run_has_the_targets_the_law_was_told():
    t = np.arange(0.0, 26.0, 0.01)
    p = program("H3", 0)
    (when, x, y), (at, *_) = p.targets[0], p.pushes[0]
    log = {**log_of(np.zeros_like(t), t, t >= 0), "told": [(1.0 + when, x, y), (1.0 + at + 0.1, 0.0, 0.0)]}
    kept = bt.raw(p, log, {})
    assert kept is not None and len(kept["marks"]) == 2
    assert kept["marks"][0] == pytest.approx(p.targets[0]) and kept["marks"][1] == pytest.approx([1.9, 0.0, 0.0])


def test_a_simulated_run_draws_its_level_error_and_camera_from_its_seed():
    assert bt.draw(3) == bt.draw(3) and bt.draw(3) != bt.draw(4) and bt.draw(3) != bt.draw(3, 1)


def test_a_simulated_run_is_given_the_ball_the_camera_and_the_lean_measured_on_real(monkeypatch):
    """With an even ball, a noisier camera and a machine that leant any way, main's law passed 20 of 20 runs in the simulator and 9 of 20 on REAL."""
    given: list[dict[str, Any]] = []

    def run(case, ball, **kw):
        given.append({"ball": ball, "level": case["level"], **kw})
        raise StopIteration  # (what it was given is all that is asked)

    monkeypatch.setattr(bt, "run", run)
    sim = bt.Machine("tennis", "tennis", "", "", {})
    for seed in range(20):
        with pytest.raises(StopIteration):
            sim.run("G1", 0, seed)
    balls = [g["truth"] for g in given]
    assert all(0.5 <= np.degrees(np.arctan(b.relief)) <= 0.8 and b.steep == BALLS["tennis"].steep > 0 for b in balls)
    assert len({b.relief_seed for b in balls}) == len({b.steep_share for b in balls}) == 20
    assert all(1.1 <= g["level"][0] <= 2.1 and -0.9 <= g["level"][1] <= 0.6 for g in given)
    assert all(0.024 <= g["camera"].latency <= 0.026 and 0.013 <= 0.33 * g["camera"].noise_px <= 0.05 for g in given)
    assert len({(*g["level"], g["camera"].latency, g["camera"].noise_px) for g in given}) == 20
