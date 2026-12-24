"""The memory a recorded run costs (#486): the recording's tick (the Recorder's rows, what a run holds from its first tick to its save) and the save's
peak (the tape written and exported, host/served/realrecord.py make). Before the fix a 120 s run held ~1 KB a tick in the Recorder and its save peaked at
~2 GB in the hub's heap (17 KB a tick). Each budget is the measured value rounded up, so a return of either shows here."""

from __future__ import annotations

import pickle
import subprocess
import sys
import tracemalloc
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from core.paths import ROOT
from host.tapes.runlog import Recorder
from tests.test_tape_export import served_run

N_SAVE = 24000  # ticks the save test writes and exports at 800 Hz (a 30 s run): the export keeps one sample in four (200 fps)
N_TAP = 20000  # ticks the tap test feeds (the Recorder's cost is per tick, measured on its own rows)
TAP_BYTES_PER_TICK = 300  # measured 212 with the columnar Recorder (zeros fed); the list of tuples it replaced measured 1,008 (tests/test_session_rec.py)
SAVE_BYTES_PER_TICK = 2_300  # the save's peak per tick written, measured 2,117 (#621: 2,939 with the sent samples, joints and document as Python objects)


def test_a_recorder_holds_a_tick_in_bytes_not_objects():
    host = SimpleNamespace(
        tick=lambda t, st: np.zeros(6), frame=lambda f: None, setpoint=np.zeros(6), sync=SimpleNamespace(theta=0.0)
    )
    Recorder().attach(host, cast(Any, SimpleNamespace(has_firmware=False, health=lambda: [])))
    status = SimpleNamespace(t=np.zeros(6), q=np.zeros(6))
    tracemalloc.start(8)  # frames: enough to reach from a Recorder's row back to this file
    for i in range(N_TAP):
        host.tick(i * 1e-3, status)
    # What these ticks allocated: the total also counts the other threads an earlier test's hub may have left in this process.
    from_here = tracemalloc.Filter(True, __file__, all_frames=True)
    per_tick = sum(t.size for t in tracemalloc.take_snapshot().filter_traces([from_here]).traces) / N_TAP
    tracemalloc.stop()
    assert per_tick <= TAP_BYTES_PER_TICK, f"the Recorder holds {per_tick:.0f} B a tick (budget {TAP_BYTES_PER_TICK})"


def test_a_save_peaks_at_a_bounded_size_per_tick(tmp_path, monkeypatch):
    from host.served import realrecord

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    run = served_run(N_SAVE)
    run.tick_t = 50.0 + np.arange(N_SAVE) * 0.00125  # 800 Hz, as a host's loop ticks
    meta = {
        "script": "excite",
        "params": {"secs": 5.0},
        "machine": "emu",
        "rate": 200.0,
        "fw": 1,
        "cfg": 2,
        "ended": "done",
        "loop": {"ticks": N_SAVE},
    }
    tracemalloc.start(1)
    base = tracemalloc.get_traced_memory()[0]
    tracemalloc.reset_peak()
    res = realrecord.make(run, None, "peak486", "peak", meta, str(tmp_path / "runs"))
    peak = tracemalloc.get_traced_memory()[1] - base
    tracemalloc.stop()
    per = peak / N_SAVE
    assert per <= SAVE_BYTES_PER_TICK, (
        f"the save peaks at {per:.0f} B a tick (budget {SAVE_BYTES_PER_TICK}; {res['samples']} samples)"
    )


WRITER = """import pickle, sys
from host.served import realrecord
run = pickle.load(open(sys.argv[1], "rb")).unwire()
meta = {"script": "excite", "params": {"secs": 5.0}, "machine": "emu", "rate": 200.0, "fw": 1, "cfg": 2, "ended": "done"}
realrecord.make(run, None, "light", "light", meta, sys.argv[2])
print(sorted(m for m in ("mujoco", "aiohttp") if m in sys.modules))
"""


def test_the_run_files_child_loads_neither_the_simulator_nor_the_server(tmp_path, monkeypatch):
    """What the child does with a run, in a fresh interpreter: MuJoCo and aiohttp were 43 MB of the writer's peak (#621)."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    run = served_run(800)
    run.tick_t = 50.0 + np.arange(800) * 0.00125
    (tmp_path / "run.pkl").write_bytes(pickle.dumps(run.wire()))
    args = [sys.executable, "-c", WRITER, str(tmp_path / "run.pkl"), str(tmp_path / "runs")]
    out = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.split("\n")[-2] == "[]", out.stdout


def test_a_run_packed_for_the_child_comes_back_as_it_was():
    """The run a save sends to the run-files child (RunLog.wire, pickled on the hub's thread) unwires to the same arrays, frames and dtypes."""
    run = served_run(200)
    back = run.wire().unwire()
    for k in ("tick_t", "sent", "setpoint", "stamp", "theta", "read_q", "frame_t"):
        assert np.array_equal(getattr(run, k), getattr(back, k), equal_nan=True), k
    assert len(back.frame_px) == len(run.frame_px)
    for a, b in zip(run.frame_px, back.frame_px, strict=True):
        assert (a is None and b is None) or (
            a is not None and b is not None and a.dtype == b.dtype and np.array_equal(a, b, equal_nan=True)
        )


LEGS_EXPORT = """import sys
from pathlib import Path
from host.served import tape_export
res = tape_export.export(Path(sys.argv[1]), Path(sys.argv[2]))
print(res["kind"], sorted(m for m in ("mujoco", "aiohttp") if m in sys.modules))
"""


def test_a_legs_run_export_loads_neither_the_simulator_nor_the_server(tmp_path):
    """The legs-run branch of the export (`legs_doc` builds the home joints with `Aim`) in a fresh interpreter: it must stay as light as the script-run branch (#621)."""
    from tests.test_tape_export import legs_tape0

    src = legs_tape0(tmp_path / "legs.jsonl")
    args = [sys.executable, "-c", LEGS_EXPORT, str(src), str(tmp_path / "runs")]
    out = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.split("\n")[-2] == "legs-run []", out.stdout
