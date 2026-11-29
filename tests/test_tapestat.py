"""host/tapestat.py is the one home of a run's statistics and command identity (docs/unify-plan/05 P2.4a, 07 P4.3c). On a leg-bench run
(tests/fixtures/legs_realrun.jsonl.gz) it gives, bit for bit, what host/legs/runstat.py gave before the move (3cb331ce), and the gap
table of it is unchanged. (The file's own stat line is the engine's, computed on its in-memory ticks before they were rounded into the
file: it differs in the 6th digit and is not the reference.)"""

from pathlib import Path

import numpy as np

from host import tape, tapestat
from host.legs import gap, runstat
from host.legs.replay import request
from host.tape import Recording

RUN = Path(__file__).resolve().parent / "fixtures/legs_realrun.jsonl.gz"
GOLDEN = {'slow': False, 'n': 2031, 'peak': 96.37609372268753, 'delay_ms': 12.599999999999994, 'delay_leg_ms': [12.299999999999992, 12.499999999999996, 12.899999999999995, 12.399999999999991, 12.399999999999991, 13.099999999999994], 'rms': 0.12881291452451724, 'rms_leg': [0.11316024845347297, 0.1436213450678144, 0.12039386486496223, 0.14274583854746434, 0.11727026806633173, 0.13229095285987186], 'max': 0.7497713709678422, 'bias': 0.048290843148161545}
GAP_GOLDEN = [
    "run                                    machine  peak  delay ms  spread  rms deg  max deg    bias",
    "a                                         real    96     12.60    0.80    0.129    0.750   0.048",
    "b                                          emu    96     12.60    0.80    0.129    0.750   0.048",
    "  vs a                                            +0     +0.00   +0.00   +0.000   +0.000  +0.000",
]


def _rec(ticks, header=None, end=None, path="x.jsonl") -> Recording:
    return Recording(path, header=header or {}, ticks=ticks, end=end)


def _run_ticks(n: int, dt: float = tape.DT, traj=None) -> list[dict]:
    """A running ramp of n ticks: prog k*dt, command the trajectory (default: a 10 deg/s ramp on every leg)."""
    th = np.array([[16 + 10 * k * dt] * 6 for k in range(n)]) if traj is None else traj
    return [{"kind": "tick", "t": 1.0 + k * dt, "phase": "running", "prog": k * dt, "theta_cmd": th[k].tolist(),
             "theta_read": th[k].tolist()} for k in range(n)]


def test_runstat_is_tapestat():
    assert runstat.stat is tapestat.stat and runstat.MIN_PEAK == tapestat.MIN_PEAK == 10.0
    assert runstat.MAX_DELAY == tapestat.MAX_DELAY == 0.060


def test_the_runs_stat_is_the_pre_move_algorithms_bit_for_bit():
    assert tapestat.stat_of(tape.read(str(RUN))) == GOLDEN


def test_min_peak_is_a_parameter_with_the_old_default():
    t = [k * 1e-3 for k in range(100)]
    cmd = [[0.001 * k] * 6 for k in range(100)]  # 1 deg/s
    assert tapestat.stat(t, cmd, cmd)["slow"] is True
    assert tapestat.stat(t, cmd, cmd, min_peak=0.5)["slow"] is False


def test_gap_table_is_unchanged():
    s = tapestat.stat_of(tape.read(str(RUN)))
    assert tapestat.table([("a", "real", s), ("b", "emu", s)]) == GAP_GOLDEN


def test_command_keeps_final_sample():
    n = 37
    traj = np.stack([16 + np.sin(np.arange(n) * 0.3) * (k + 1) for k in range(6)], 1)
    c = tapestat.command(_rec(_run_ticks(n, traj=traj)))
    assert len(c) == n and np.allclose(c[-1], traj[-1], atol=1e-12) and np.allclose(c[0], traj[0], atol=1e-12)


def test_stat_tick_set_is_named():
    rec = tape.read(str(RUN))
    paused = [dict(x, phase="paused") if k % 7 == 0 else x for k, x in enumerate(rec.ticks)]
    r = _rec(paused)
    assert len(tapestat.ticks(r, "running")) < len(tapestat.ticks(r, "commanded")) == len(rec.ticks)
    assert tapestat.stat_of(r, "running") != tapestat.stat_of(r)  # the two sets are two statistics: each is named
    try:
        tapestat.ticks(r, "nope")
    except ValueError as e:
        assert "one of" in str(e)
    else:
        raise AssertionError("an unknown selector must be refused")


def test_replay_label_is_hash_of_sent_bytes_with_root():
    original = _rec(_run_ticks(40), header={"cmd_sha1": "b" * 40})
    assert tapestat.identity(original) == {"cmd_sha1": "b" * 40, "cmd_root": "b" * 40}  # no replay_of: its own root
    replay_of_it = _rec(_run_ticks(40), header={"replay_of": "b" * 40})
    body = request(replay_of_it, 600.0)
    assert body["cmd_sha1"] == tape.command_hash(body["traj"]) and body["dt"] == tape.DT  # the label: the bytes sent
    assert body["replay_of"] == "b" * 40  # the lineage: the original's root, through the replay
    twice = _rec(_run_ticks(40), header={"replay_of": "b" * 40, "cmd_sha1": "c" * 40})
    assert tapestat.identity(twice)["cmd_root"] == "b" * 40  # a replay keeps the root it came from


def test_gap_same_root_no_warning_different_root_warns():
    a = _rec(_run_ticks(40), header={"cmd_sha1": "a" * 40}, path="a.jsonl")
    same = _rec(_run_ticks(40), header={"replay_of": "a" * 40}, path="b.jsonl")
    other = _rec(_run_ticks(40), header={"cmd_sha1": "d" * 40}, path="c.jsonl")
    assert gap.root_warning([a, same]) is None
    warn = gap.root_warning([a, other])
    assert warn is not None and "c" in warn and "cmd_root differs" in warn


def test_lossy_none_for_tape0_true_for_dropped():
    assert tapestat.lossy(_rec([], end={})) is None  # tape/0: its drops are not said
    assert tapestat.lossy(_rec([], end={"dropped": 0})) is False
    assert tapestat.lossy(_rec([], end={"dropped": 2})) is True
    assert tapestat.lossy(_rec([], end={"dropped": 0, "write_error": "OSError()"})) is True
    assert gap.drop_notes([_rec([], end={"dropped": 2}, path="x.jsonl")]) == ["NOTE: x: lossy (lines dropped or a write failed: its stat may be off)"]


def test_ledger_appends_each_run_once(tmp_path):
    rec = _rec(_run_ticks(40), header={"cmd_sha1": "e" * 40, "wall": 1.0, "machine": "emu"}, end={"dropped": 0}, path="r1.jsonl")
    row = tapestat.ledger_row(rec, {"slow": True, "n": 40})
    assert row["run"] == "r1" and row["cmd_root"] == "e" * 40 and row["lossy"] is False and row["machine"] == "emu"
    led = str(tmp_path / "led.jsonl")
    assert len(tapestat.append_ledger(led, [row])) == 1 and tapestat.append_ledger(led, [row]) == []


def test_a_shadow_file_is_its_windows_as_rows_in_the_same_table(tmp_path, capsys):
    """host/shadow/replay.py's windows (radians) join the gap table as machine "shadow" rows, degrees, with `-` where a window keeps
    no peak or per-leg delay; the run's own rows print as before (the golden)."""
    import json
    import math

    win = {"t0": 0.0, "t1": 2.0, "window_s": 2.0, "n": 12, "q": [0.01] * 6, "rms": 0.01, "max": 0.02, "bias": 0.0, "delay_ms": 12.5}
    shadow = tmp_path / "x.shadow.json"
    shadow.write_text(json.dumps({"windows": [win, {**win, "delay_ms": None}]}))
    assert gap.main([str(RUN), str(shadow)]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[1].split()[0] == "legs_realrun"
    rows = [x for x in lines if "shadow" in x]
    assert len(rows) == 2 and "x.shadow.json#0" in rows[0] and "-" in rows[0] and "12.50" in rows[0]
    assert "too slow: no delay" in rows[1]
    assert math.isclose(tapestat.window_stat(win)["rms"], 0.01 * tapestat.DEG)
