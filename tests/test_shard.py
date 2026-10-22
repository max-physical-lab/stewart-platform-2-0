"""`--shard i/k` (space/shard.py) and its merge (tools/shardmerge.py): the k shards of a run are the whole run."""

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from space import shard

ROOT = Path(__file__).resolve().parent.parent
MERGE = ROOT / "tools" / "shardmerge.py"


def test_a_shard_spec_is_i_of_k_and_the_shards_partition_the_jobs():
    assert shard.parse("2/8") == (2, 8)
    for bad in ("8/8", "-1/4", "1", "a/b", "1/0", "1/2/3"):
        with pytest.raises(Exception):  # noqa: B017 — argparse's error type
            shard.parse(bad)
    jobs = list(range(23))
    for k in (1, 2, 5, 23, 30):
        got = sorted(j for i in range(k) for j in shard.take(jobs, (i, k)))
        assert got == jobs  # every job exactly once, whatever k
    assert shard.take(jobs, None) is jobs
    assert shard.name("limits", None) == "limits.json" and shard.name("limits", (1, 4)) == "limits.1-of-4.json"


def _trial(i, kind="offset"):
    return {"i": i, "case": {"kind": kind}, "ball": "golf", "latency": 0.02, "noise_px": 0.5, "settle": 0.5 + i / 100,
            "max_r": 10.0, "final_rms": 1.0, "peak_tilt": 5.0, "hop": 0.0, "lost": i == 3}


def _mc_part(i, k, n, trials, **over):
    return {"n": n, "seed": 0, "ctl": "", "kf": "", "summary": {}, "trials": trials, "shard": [i, k], **over}


def _put(d, stem, i, k, part):
    (d / f"{stem}.{i}-of-{k}.json").write_text(json.dumps(part))


def _merge(d):
    return subprocess.run([sys.executable, str(MERGE), str(d)], capture_output=True, text=True, cwd=ROOT)


@pytest.fixture
def no_figure(monkeypatch):  # the merge draws with matplotlib: not what is tested
    import balance.plots as plots
    monkeypatch.setattr(plots, "montecarlo_figure", lambda res, out: None)


def test_the_merge_refuses_a_missing_shard_mixed_runs_and_other_settings(tmp_path):
    n = 6
    ts = [_trial(i) for i in range(n)]
    _put(tmp_path, "montecarlo", 0, 2, _mc_part(0, 2, n, ts[0::2]))
    r = _merge(tmp_path)
    assert r.returncode != 0 and "missing" in r.stderr
    _put(tmp_path, "montecarlo", 1, 3, _mc_part(1, 3, n, ts[1::3]))
    r = _merge(tmp_path)
    assert r.returncode != 0 and "different runs" in r.stderr
    (tmp_path / "montecarlo.1-of-3.json").unlink()
    _put(tmp_path, "montecarlo", 1, 2, _mc_part(1, 2, n, ts[1::2], ctl="i_band=40"))
    r = _merge(tmp_path)
    assert r.returncode != 0 and "other settings" in r.stderr
    _put(tmp_path, "montecarlo", 1, 2, _mc_part(1, 2, n, ts[1:2]))  # trials short of n
    r = _merge(tmp_path)
    assert r.returncode != 0 and "not the whole run" in r.stderr
    assert not (tmp_path / "montecarlo.json").exists()


def test_the_merged_montecarlo_is_the_whole_run(tmp_path, no_figure):
    """In-process (the figure is not drawn): the shards' trials come back in the order of the run and summarise as one."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("shardmerge", MERGE)
    assert spec is not None and spec.loader is not None
    sm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sm)
    n = 7
    ts = [_trial(i, ("offset", "flick", "push", "drop")[i % 4]) for i in range(n)]
    for i in range(3):
        _put(tmp_path, "montecarlo", i, 3, _mc_part(i, 3, n, ts[i::3]))
    sm.montecarlo(tmp_path, sm.shards(tmp_path, "montecarlo"))
    got = json.loads((tmp_path / "montecarlo.json").read_text())
    from balance.montecarlo import result
    whole = result(n, 0, "", "", ts)
    assert [t["i"] for t in got["trials"]] == list(range(n)) and got["summary"] == whole["summary"]


def test_the_merged_limits_keep_the_runs_order(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("shardmerge", MERGE)
    assert spec is not None and spec.loader is not None
    sm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sm)
    from host.limits import BALL, DIRS
    names = list(BALL)[:2]
    ladders = [{"name": nm, "dir": d, "seed": s, "unit": "u", "margin": float(s), "fails": [], "runs": []}
               for nm in names for d in DIRS for s in (1, 2)]
    for i in range(3):
        _put(tmp_path, "limits", i, 3, {"ctl": "", "kf": "", "seeds": [1, 2], "ladders": ladders[i::3],
                                         "rest": [], "wall_s": 10.0 + i, "shard": [i, 3]})
    sm.limits(tmp_path, sm.shards(tmp_path, "limits"))
    got = json.loads((tmp_path / "limits.json").read_text())
    assert [(r["name"], r["dir"], r["seed"]) for r in got["ladders"]] == [(r["name"], r["dir"], r["seed"]) for r in ladders]
    assert got["wall_s"] == 12.0 and (tmp_path / "limits.md").exists()


@pytest.mark.slow  # 25 s (2026-10-20: n = 4 trials three times over)
def test_two_shards_of_a_montecarlo_are_the_run(tmp_path):
    """The real thing, small: n = 4 trials whole, and as 0/2 + 1/2 merged: the same trials and the same summary."""
    env = {"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "VECLIB_MAXIMUM_THREADS": "1", "SP2_WORKERS": "2"}
    import os
    env = {**os.environ, **env}
    run = lambda *a: subprocess.run([sys.executable, "-m", "balance.montecarlo", "-n", "4", "--seed", "3", *a], cwd=ROOT, env=env,  # noqa: E731
                                    capture_output=True, text=True, check=True)
    run("-j", "2", "-o", str(tmp_path / "whole"))
    for i in (0, 1):
        run("-j", "1", "--shard", f"{i}/2", "-o", str(tmp_path / "sharded"))
    assert not (tmp_path / "sharded" / "montecarlo.json").exists()
    r = _merge(tmp_path / "sharded")
    assert r.returncode == 0, r.stderr
    a = json.loads((tmp_path / "whole" / "montecarlo.json").read_text())
    b = json.loads((tmp_path / "sharded" / "montecarlo.json").read_text())
    assert b["summary"] == a["summary"]
    for x, y in zip(a["trials"], b["trials"], strict=True):
        assert x["i"] == y["i"] and x["case"] == y["case"]
        assert np.isclose(x["settle"] or -1, y["settle"] or -1, atol=1e-9) and x["lost"] == y["lost"]
