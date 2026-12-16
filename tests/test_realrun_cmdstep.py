"""realrun's `cmd_step` (#384): a commanded step whose guard reading passes half the cap is logged with the host's command source and
the trim's own step; a reading under it is not."""

from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.link.linkio import Clock
from host.safety.accel import A_LIM
from host.served.realrun import RealRunner


class Log:
    def __init__(self):
        self.rows: list[tuple[str, dict]] = []

    def add(self, kind, **f):
        self.rows.append((kind, f))


def _runner():
    host = SimpleNamespace(trim=np.zeros(6), path="mode", power="on", mode=SimpleNamespace())
    log = Log()
    return RealRunner(cast(Any, host), cast(Any, SimpleNamespace()), Clock(), log=log), host, log


def _tick(r, t, q):
    r.accel.push(t, q)
    r.note_step(t, q)


def test_a_step_past_half_the_cap_names_its_source_and_the_trims_step():
    r, host, log = _runner()
    h = 1 / 800
    for k in range(3):
        _tick(r, k * h, np.zeros(6))
    _tick(r, 2 * h + 0.030, np.zeros(6))  # (a 30 ms gap, the command still)
    host.path, host.trim = "truth: power on, was fault, lost None", np.radians([0, 0, 0, 0, 0.07, 0])
    _tick(r, 3 * h + 0.030, np.radians([0, 0, 0, 0, -0.07, 0]))  # (then 0.07° in one tick: the #384 shape)
    rows = [f for k, f in log.rows if k == "cmd_step"]
    assert len(rows) == 1 and rows[0]["leg"] == 4 and rows[0]["a"] > 0.5 * A_LIM
    assert rows[0]["path"].startswith("truth") and rows[0]["dtrim_deg"][4] == 0.07 and rows[0]["dt_prev_ms"] == 30.0


def test_a_smooth_tick_is_not_logged():
    r, _, log = _runner()
    for k in range(5):
        _tick(r, k / 800, np.radians(np.full(6, 0.001 * k)))
    assert not log.rows


def test_a_host_that_names_no_source_logs_the_step_without_one():
    """The crank rig's Engine is the runner's host there (rigengine.py `runner.attach`): no trim, path or power. A step is still logged, and
    no tick raises (a raise in note_step is the runner thread's death)."""
    log = Log()
    r = RealRunner(cast(Any, SimpleNamespace(mode=SimpleNamespace())), cast(Any, SimpleNamespace()), Clock(), log=log)
    h = 1 / 800
    for k in range(3):
        _tick(r, k * h, np.zeros(6))
    _tick(r, 2 * h + 0.030, np.zeros(6))
    _tick(
        r, 3 * h + 0.030, np.radians([0, 0, 0, 0, -0.07, 0])
    )  # (the step of the test above: past half the cap, under it)
    rows = [f for kind, f in log.rows if kind == "cmd_step"]
    assert rows and rows[0]["path"] is None and rows[0]["state"] is None and rows[0]["dtrim_deg"] is None
