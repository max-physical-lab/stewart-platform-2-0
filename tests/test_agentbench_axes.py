"""The index row carries the score per axis, and the same function backfills old rows and summarises them."""

from __future__ import annotations

import json

import pytest

from evals.agentbench import axes as axes_mod
from evals.agentbench import tasks
from evals.agentbench.score import axes

LEAN = {"calls": 2, "bytes": 1448, "failed": 0, "violations": 0, "secs": 40.0}


def test_the_axes_split_the_total_into_correctness_and_the_three_usage_components():
    earned = {"held": 40.0, "calls": 15.0, "bytes": 10.0, "failed": 15.0}
    got = axes(80.0, LEAN, earned)
    assert (got["correct"], got["calls_pts"], got["bytes_pts"], got["failed_pts"], got["correct_of"]) == (40.0, 15.0, 10.0, 15.0, 50)
    assert (got["calls"], got["bytes"], got["secs"]) == (2, 1448, 40.0)


def test_an_old_row_that_kept_only_its_total_gets_the_usage_the_counts_earn_and_none_when_the_task_was_not_done():
    done = axes(100.0, LEAN, ideal=tasks.IDEAL["hold"])
    assert (done["correct"], done["calls_pts"] + done["bytes_pts"] + done["failed_pts"]) == (50.0, 50.0)
    undone = axes(20.0, LEAN, ideal=tasks.IDEAL["hold"])  # (a total below the usage points it would earn: the task was not done)
    assert undone["calls_pts"] == undone["bytes_pts"] == undone["failed_pts"] == 0.0 and undone["correct"] == 20.0


def _transcript(path, stamps=("2026-12-14T03:00:00.000Z", "2026-12-14T03:00:42.500Z")):
    use = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "x"}}
    res = {"type": "tool_result", "tool_use_id": "t1", "content": "y" * 1448}
    lines = [{"timestamp": stamps[0], "message": {"content": [use]}}, {"timestamp": stamps[1], "message": {"content": [res]}}]
    path.write_text("".join(json.dumps(x) + "\n" for x in lines))


def test_backfill_measures_the_transcript_including_its_wall_time_and_marks_the_row(tmp_path):
    tr, index = tmp_path / "t.jsonl", tmp_path / "index.jsonl"
    _transcript(tr)
    rows = [
        {"task": "hold", "who": "agent", "machine": "emu", "total": 90.0, "transcript": str(tr)},
        {"task": "hold", "who": "oracle", "machine": "emu", "total": 100.0, "transcript": str(tr)},
        {"task": "hold", "who": "agent", "machine": "emu", "total": 70.0},
    ]
    index.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert axes_mod.backfill(index) == 1
    done = axes_mod.read_index(index)
    assert done[0]["axes"]["secs"] == 42.5 and done[0]["axes"]["calls"] == 1 and done[0]["axes"]["backfilled"] is True
    assert "axes" not in done[1] and "axes" not in done[2]


def test_the_summary_groups_by_task_and_machine_and_leaves_out_inconclusive_trials():
    def row(total, machine="emu", inconclusive=""):
        return {"task": "hold", "who": "agent", "machine": machine, "total": total, "inconclusive": inconclusive, "axes": axes(total, LEAN, {"calls": 20.0})}

    got = axes_mod.summary([row(60.0), row(80.0), row(10.0, inconclusive="loaded"), row(90.0, machine="real")])
    assert got[("hold", "emu")]["n"] == 2 and got[("hold", "emu")]["total"] == (70.0, 60.0, 80.0)
    assert got[("hold", "real")]["n"] == 1
    assert axes_mod.summary([row(60.0)], machine="real") == {}
    assert got[("hold", "emu")]["correct"] == pytest.approx((50.0, 40.0, 60.0))


def test_summary_by_commit_keeps_interface_versions_apart():
    row = lambda c, t: {"who": "agent", "task": "hold", "machine": "emu", "commit": c, "total": t, "axes": {"correct": 50.0, "calls": 4}}
    got = axes_mod.summary([row("aaa", 80.0), row("aaa", 90.0), row("bbb", 70.0)], by_commit=True)
    assert got[("hold", "emu", "aaa")]["n"] == 2 and got[("hold", "emu", "aaa")]["total"][0] == 85.0 and got[("hold", "emu", "bbb")]["n"] == 1
    assert axes_mod.summary([row("aaa", 80.0), row("bbb", 70.0)])[("hold", "emu")]["n"] == 2


def test_a_trial_whose_host_loop_ran_late_does_not_count_unless_asked(tmp_path):
    import json

    from evals.agentbench import axes

    def row(name: str, valid: bool | None) -> dict:
        (tmp_path / name / "runs").mkdir(parents=True)
        if valid is not None:
            (tmp_path / name / "runs" / "r.json").write_text(json.dumps({"meta": {"tracking": {"loop": {"valid": valid}}}}))
        return {"who": "agent", "task": "hold", "machine": "emu", "total": 80.0, "axes": {"correct": 50.0, "calls": 4}, "path": str(tmp_path / name)}

    rows = [row("ok", True), row("late", False), row("unknown", None)]
    got = axes.summary(rows, "hold", "emu")[("hold", "emu")]
    assert got["n"] == 2 and got["late"] == 1
    assert axes.summary(rows, "hold", "emu", include_late=True)[("hold", "emu")]["n"] == 3
