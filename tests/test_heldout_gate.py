"""The held-out ball-detection gate (#1168, bench/heldout/gate.py): its scene list, its ball records, its checksum records and its
comparison, without the data. The scored table itself is `jobdesk` task `heldout` (python -m bench.heldout check): it needs the clips here."""

from pathlib import Path
from typing import cast

import pytest

from bench import detecteval
from bench.heldout import gate

TUNING = ["tune1", "tune1b", "tune1c"]


def one_scene(**scene: object) -> gate.Spec:
    """A spec of one scene (bias, its trial) with the given keys added: the only parts `unrecorded` and `check` read."""
    return cast(gate.Spec, {"scenes": [{"scene": "bias", "trial": "bal-bias-1216a", **scene}]})


def test_the_scene_list_is_thirteen_scenes_and_no_tuning_scene():
    s = gate.spec()
    scenes = [x["scene"] for x in s["scenes"]]
    trials = [x["trial"] for x in s["scenes"]]
    assert s["tuning_excluded"] == TUNING
    assert len(scenes) == len(set(scenes)) == 13
    assert len(trials) == len(set(trials)) == 13
    assert not set(scenes) & set(TUNING), "a tuning scene is in the scored set"
    assert not any(t.startswith(f"bal-{x}-") for x in TUNING for t in trials), "a tuning trial is in the scored set"


def test_every_scene_names_the_ball_its_trial_ran_with_at_that_balls_radius():
    s = gate.spec()
    assert gate.unrecorded(s) == []
    assert {x["ball"] for x in s["scenes"]} == {"pingpong"}
    assert {x["recorded_radius_mm"] for x in s["scenes"]} == {20.0}


def test_a_scene_without_its_ball_or_with_another_balls_radius_is_flagged():
    assert gate.unrecorded(one_scene(recorded_radius_mm=20.0)) == ["bias"]
    assert gate.unrecorded(one_scene(ball="tennis", recorded_radius_mm=20.0)) == ["bias"]
    assert gate.unrecorded(one_scene(ball="pingpong", recorded_radius_mm=33.5)) == ["bias"]
    assert gate.unrecorded(one_scene(ball="pingpong", recorded_radius_mm=20.0)) == []


def test_the_scorer_is_given_the_ball_each_clip_was_recorded_with():
    s = gate.spec()
    assert gate.balls_of(s) == {f"pp-{x['scene']}-0": "pingpong" for x in s["scenes"]}


def test_the_scorer_refuses_a_clip_that_names_no_ball(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    (tmp_path / "pp-bias-0.npz").write_bytes(b"")
    monkeypatch.setattr(detecteval, "clips_dir", lambda: tmp_path)
    with pytest.raises(SystemExit, match="pp-bias-0"):
        detecteval.score(None, None, None, None, {})


def test_check_refuses_a_scene_without_its_ball_before_it_scores(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(gate, "spec", lambda: one_scene(recorded_radius_mm=20.0))
    assert gate.check(False) == 1


def test_the_clip_checksums_name_exactly_the_scored_clips():
    s = gate.spec()
    names = [line.split("  ", 1)[1] for line in gate.SUMS.read_text().splitlines()]
    assert sorted(names) == sorted([f"{gate.clip_of(x['scene'])}.npz" for x in s["scenes"]] + ["calibration.json"])
    assert all(len(line.split("  ", 1)[0]) == 64 for line in gate.SUMS.read_text().splitlines())


def test_the_source_checksums_cover_every_trial_file():
    s = gate.spec()
    named = {line.split("  ", 1)[1] for line in (gate.HERE / "SOURCES.sha256").read_text().splitlines()}
    want = {"calibration.json"}
    for x in s["scenes"]:
        want |= {f"tapes/{x['trial']}.tape.mcap", f"board/{x['trial']}/rows.jsonl", f"board/{x['trial']}/video.avi"}
    assert named == want


def test_the_expected_table_has_one_group_line_per_scene():
    s = gate.spec()
    lines = gate.groups(gate.EXPECTED.read_text())
    assert [gate.parse(x)[0] for x in lines] == [f"pp-{x['scene']}" for x in s["scenes"]]
    assert all(len(gate.parse(x)[1]) == len(gate.parse(lines[0])[1]) for x in lines)


def test_the_comparison_passes_within_the_tolerance_and_fails_outside_it():
    want = gate.groups(gate.EXPECTED.read_text())
    assert gate.compare(want, want) == []
    moved = [want[0].replace("sensor hit  99.3", "sensor hit  99.7")]  # 0.4 percentage points
    assert gate.compare(moved, want[:1]) == []
    far = [want[0].replace("sensor hit  99.3", "sensor hit  98.6")]  # 0.7 percentage points
    assert gate.compare(far, want[:1]) != []


def test_the_comparison_names_a_missing_scene_and_a_renamed_one():
    want = gate.groups(gate.EXPECTED.read_text())
    assert any("groups scored" in d for d in gate.compare(want[:-1], want))
    renamed = [want[0].replace("pp-bias", "pp-other", 1)]
    assert any("expected" in d for d in gate.compare(renamed, want[:1]))


def test_groups_takes_only_the_group_lines_of_a_score_run():
    text = "pp-bias-0          search hit  95.9 false   0.0 | acquire  40/40\n\n" + gate.EXPECTED.read_text()
    assert gate.groups(text) == gate.groups(gate.EXPECTED.read_text())
    assert len(gate.groups(text)) == 13
