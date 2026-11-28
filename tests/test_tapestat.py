"""host/tapestat.py is the one run statistic (docs/unify-plan/05 P2.4a): host.legs.runstat re-exports it; on a leg-bench run
(tests/fixtures/legs_run_real.jsonl.gz) it gives, bit for bit, what host/legs/runstat.py gave before the move (3cb331ce), and
host.legs.gap's table of it is unchanged. (The file's own stat line is the engine's, computed on its in-memory ticks before
they were rounded into the file: it differs in the 6th digit and is not the reference.)"""

from pathlib import Path

from host import tapestat
from host.legs import gap, record, runstat

RUN = Path(__file__).resolve().parent / "fixtures/legs_run_real.jsonl.gz"
GOLDEN = {'slow': False, 'n': 2031, 'peak': 96.37609372268753, 'delay_ms': 12.599999999999994, 'delay_leg_ms': [12.299999999999992, 12.499999999999996, 12.899999999999995, 12.399999999999991, 12.399999999999991, 13.099999999999994], 'rms': 0.12881291452451724, 'rms_leg': [0.11316024845347297, 0.1436213450678144, 0.12039386486496223, 0.14274583854746434, 0.11727026806633173, 0.13229095285987186], 'max': 0.7497713709678422, 'bias': 0.048290843148161545}
GAP_GOLDEN = [
    "run                                    machine  peak  delay ms  spread  rms deg  max deg    bias",
    "a                                         real    96     12.60    0.80    0.129    0.750   0.048",
    "b                                          emu    96     12.60    0.80    0.129    0.750   0.048",
    "  vs a                                            +0     +0.00   +0.00   +0.000   +0.000  +0.000",
]


def test_runstat_is_tapestat():
    assert runstat.stat is tapestat.stat and runstat.MIN_PEAK == tapestat.MIN_PEAK == 10.0
    assert runstat.MAX_DELAY == tapestat.MAX_DELAY == 0.060


def test_the_runs_stat_is_the_pre_move_algorithms_bit_for_bit():
    assert record.stat_of(record.read(str(RUN))) == GOLDEN


def test_min_peak_is_a_parameter_with_the_old_default():
    t = [k * 1e-3 for k in range(100)]
    cmd = [[0.001 * k] * 6 for k in range(100)]  # 1 deg/s
    assert tapestat.stat(t, cmd, cmd)["slow"] is True
    assert tapestat.stat(t, cmd, cmd, min_peak=0.5)["slow"] is False


def test_gap_table_is_unchanged():
    s = record.stat_of(record.read(str(RUN)))
    assert gap.table([("a", "real", s), ("b", "emu", s)]) == GAP_GOLDEN
