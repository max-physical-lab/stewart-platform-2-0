"""tools/stages.py: a long job as stages with a log each, a status file, a heartbeat and a stall watchdog (no /dev/null, no && chain)."""

import importlib.util
import json
import sys
from pathlib import Path

spec = importlib.util.spec_from_file_location("stages", Path(__file__).resolve().parent.parent / "tools" / "stages.py")
stages = importlib.util.module_from_spec(spec)
sys.modules["stages"] = stages
spec.loader.exec_module(stages)


def status(out):
    return json.loads((out / "status.json").read_text())


def test_every_stage_has_its_own_log_and_the_status_says_done(tmp_path):
    rc = stages.run("t", ["echo one", "echo two >&2"], tmp_path, tick=0.2)
    d = status(tmp_path)
    assert rc == 0 and d["state"] == "done" and [s["state"] for s in d["stages"]] == ["done", "done"]
    assert (tmp_path / d["stages"][0]["log"]).read_text() == "one\n" and (tmp_path / d["stages"][1]["log"]).read_text() == "two\n"
    assert d["commit"] and "dirty" in d


def test_a_failing_stage_stops_the_pipeline_and_leaves_the_rest_pending(tmp_path):
    rc = stages.run("t", ["echo a", "echo b; exit 3", "echo c"], tmp_path, tick=0.2)
    d = status(tmp_path)
    assert rc == 3 and d["state"] == "failed" and d["failed"] == 2
    assert [s["state"] for s in d["stages"]] == ["done", "failed", "pending"] and d["stages"][1]["rc"] == 3


def test_a_stage_with_no_output_and_no_cpu_is_killed_as_stalled(tmp_path):
    rc = stages.run("t", ["sleep 30"], tmp_path, tick=0.2, stall_min=0.03)  # 1.8 s
    d = status(tmp_path)
    assert rc == stages.STALLED_RC and d["state"] == "stalled" and d["stages"][0]["elapsed_s"] < 15


def test_a_silent_stage_that_burns_cpu_is_busy_not_stalled(tmp_path):
    busy = "python3 -c 'import time; t=time.time()\nwhile time.time()-t<4: pass'"
    rc = stages.run("t", [busy], tmp_path, tick=0.3, stall_min=0.03)
    assert rc == 0 and status(tmp_path)["state"] == "done"


def test_a_resume_from_a_stage_keeps_the_record_of_the_earlier_ones(tmp_path):
    stages.run("t", ["echo a", "exit 1"], tmp_path, tick=0.2)
    rc = stages.run("t", ["echo a", "echo fixed"], tmp_path, first=2, tick=0.2)
    d = status(tmp_path)
    assert rc == 0 and [s["state"] for s in d["stages"]] == ["done", "done"] and (tmp_path / d["stages"][0]["log"]).read_text() == "a\n"


def test_the_assets_pipeline_is_the_old_chain_stage_for_stage():
    assert stages.PIPELINES["assets"][:2] == ["npm run build", "npm run servo"] and stages.PIPELINES["assets"][-1] == "npm run delivery"
    assert stages.PIPELINES["assets"][2:-1] == stages.PIPELINES["space"] and len(stages.PIPELINES["space"]) == 10
