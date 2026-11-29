"""host/crankrig/looptime.py's p99: nearest rank over 0.01 ms bins (the upper edge reported), an overflow bin at 100 ms, window vs life."""

from host.crankrig.looptime import LoopStats


def test_no_iteration_has_no_p99():
    st = LoopStats(200.0)
    assert st.summary()["p99_ms"] is None and st.summary()["p99_samples"] == 0
    assert st.window()["p99_ms"] is None


def test_nearest_rank_is_the_ceiling_of_99_percent():
    st = LoopStats(200.0)
    for _ in range(99):
        st.observe(0.005)  # 5.00 ms: bin [5.00, 5.01)
    st.observe(0.020)
    out = st.summary()
    assert out["p99_ms"] == 5.01 and out["p99_samples"] == 100  # ceil(0.99·100) = 99 periods at or below 5.01
    st.observe(0.020)  # n = 101: rank ceil(99.99) = 100, the second 20 ms period is the 100th: 20 ms bin
    assert st.summary()["p99_ms"] == 20.01
    for _ in range(100):
        st.observe(0.005)  # n = 201: 199 at 5 ms, 2 at 20 ms; rank ceil(198.99) = 199 is still 5 ms
    assert st.summary()["p99_ms"] == 5.01 and st.summary()["p99_samples"] == 201


def test_overflow_is_reported_as_the_top_of_the_range():
    st = LoopStats(200.0)
    st.observe(0.5)
    assert st.summary()["p99_ms"] == 100.0 and st.summary()["loops"] == 1


def test_window_is_since_the_mark_and_life_is_the_whole_run():
    st = LoopStats(200.0)
    st.observe(0.030)  # before the mark: in the life, not the window
    st.mark()
    st.observe(0.005)
    assert st.window()["p99_ms"] == 5.01 and st.window()["p99_samples"] == 1
    assert st.summary()["p99_ms"] == 30.01 and st.summary()["p99_samples"] == 2
    assert {"loop_ms_max", "loop_ms_mean", "overruns", "loops"} <= set(st.window())  # the existing keys stay
