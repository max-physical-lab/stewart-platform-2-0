"""The loop's period histogram (X63 ②): fixed bins, written into a run's end line only (window(hist=True)), never into the 5 Hz status."""

from host.crankrig.looptime import BIN_MS, LoopStats


def test_the_window_histogram_counts_each_period_in_its_fixed_bin():
    s = LoopStats(200.0)
    for p in (0.005, 0.0062, 0.0062, 0.0100):
        s.observe(p)
    w = s.window(hist=True)
    assert w["loops"] == 4 and w["overruns"] == 1  # 10 ms > 1.5 x 5 ms
    h = w["period_hist"]
    assert h["bin_ms"] == BIN_MS and h["counts"] == [[500, 1], [620, 2], [1000, 1]]
    assert sum(c for _, c in h["counts"]) == w["loops"]


def test_the_status_carries_no_histogram_and_a_new_window_starts_empty():
    s = LoopStats(200.0)
    s.observe(0.005)
    assert "period_hist" not in s.window() and "period_hist" not in s.summary()
    s.mark()
    assert s.window(hist=True)["period_hist"]["counts"] == []
