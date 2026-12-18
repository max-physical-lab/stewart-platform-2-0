"""A Run keeps the G474's HEALTH frames (host/tapes/runlog.py Health): saved and loaded whole, a simulated run says it has none, and a file
from before the frames existed says so instead of reading as zeros."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from host.link import wire
from host.tapes.runlog import Health, Recorder, RunLog


def _run(health: Health) -> RunLog:
    n = 5
    z = np.zeros((n, 6))
    return RunLog(np.arange(n) * 1e-3, z, z, z, np.zeros(n), z, np.zeros(0), [], health)


def _frame(t: float, k: int) -> tuple:
    m = wire.HealthMsg(
        k,
        k,
        2 * k,
        3,
        4,
        5,
        (k, k + 1),
        (k + 2, k + 3),
        tuple(range(6)),
        tuple(range(6, 12)),
        tuple(range(12, 18)),
        tuple(range(18, 24)),
        tuple(range(24, 30)),
    )
    return t, m


def test_health_frames_round_trip_through_a_saved_run(tmp_path):
    h = Health.of([_frame(0.1, 1), _frame(0.2, 2)])
    p = tmp_path / "r.npz"
    _run(h).save(p)
    back = RunLog.load(p).health
    assert back.present and np.allclose(back.t, [0.1, 0.2])
    assert back.core["f5_clipped"].tolist() == [2, 4] and back.leg["asks"].shape == (2, 6)
    assert back.leg["slips"][1].tolist() == [18, 19, 20, 21, 22, 23] and back.leg["giveups"][1].tolist() == [
        24,
        25,
        26,
        27,
        28,
        29,
    ]


def test_each_buss_error_counters_are_kept_per_bus_and_saved(tmp_path):
    h = Health.of([_frame(0.1, 1), _frame(0.2, 2)])
    assert h.core["tec0"].tolist() == [1, 2] and h.core["tec1"].tolist() == [2, 3]
    assert h.core["rec0"].tolist() == [3, 4] and h.core["rec1"].tolist() == [4, 5]
    p = tmp_path / "r.npz"
    _run(h).save(p)
    back = RunLog.load(p).health
    assert back.core["rec1"].tolist() == [4, 5] and back.core["tec0"].tolist() == [1, 2]


def test_a_simulated_run_says_it_has_no_firmware_counts(tmp_path):
    p = tmp_path / "s.npz"
    _run(Health.absent()).save(p)
    h = RunLog.load(p).health
    assert not h.present and h.t.size == 0 and h.leg["asks"].shape == (0, 6)


def test_a_file_from_before_the_frames_reads_as_absent_not_zeros(tmp_path):
    p = tmp_path / "old.npz"
    _run(Health.absent()).save(p)
    d = dict(np.load(p))
    for k in [k for k in d if k.startswith("h_")]:
        del d[k]
    np.savez_compressed(p, **d)
    assert not RunLog.load(p).health.present


def _recorded(*frames: tuple) -> Recorder:
    """A Recorder over a machine with a G474 whose health() holds `frames`, after two ticks (0 and 4 ms): the run's window."""

    class Fw:
        has_firmware = True

        @staticmethod
        def health():
            return list(frames)

    z = np.zeros(6)
    host = SimpleNamespace(tick=lambda t, st: z, frame=lambda f: None, setpoint=z, sync=SimpleNamespace(theta=0.0))
    rec = Recorder().attach(host, Fw())  # pyright: ignore[reportArgumentType]  # a stand-in with only has_firmware and health(), the run's HEALTH source
    for t in (0.0, 0.004):
        host.tick(t, SimpleNamespace(t=z, q=z))
    return rec


def test_a_recorders_run_carries_the_machines_health_and_its_camera_truth_apart(tmp_path):
    # two HEALTH frames, one inside the run's ticks and one before it
    rec = _recorded(_frame(-1.0, 1), _frame(0.002, 2))
    rec.frame_seen(0.001, None, 0.5, None)  # (a camera frame the tick did not carry: its truth time is 0.5)
    run = rec.run()
    assert run.health.present and run.health.t.tolist() == [0.002] and run.frame_truth_t.tolist() == [0.5]
    run.save(tmp_path / "rec.npz")  # (the saved file is what the bench reads)
    assert RunLog.load(tmp_path / "rec.npz").health.core["f5_clipped"].tolist() == [4]


def test_a_recorders_run_leaves_out_an_untimed_health_and_keeps_the_timed_ones():
    """An RtMachine keeps a HEALTH that arrived before its first telemetry untimed (None: no offset maps its receipt, #1346) for as long as
    it holds frames. An untimed frame belongs to no run's window: a run recorded while one is held keeps its timed frames and its tape."""
    run = _recorded((None, _frame(0.0, 1)[1]), _frame(0.002, 2)).run()
    assert run.health.present and run.health.t.tolist() == [0.002]
    assert run.health.core["f5_clipped"].tolist() == [4]
