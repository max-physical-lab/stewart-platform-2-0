"""Round 19 #219: the crank rig's Enable checks the Stop admission under the engine's lock. A whole-turn fold stops the machine, saves the zero
and enables it again: a Stop admitted during the fold (the G474 already stopped) must not be undone by that Enable, and an Enable is refused
while a Stop is pending (admitted, not applied)."""

from __future__ import annotations

import numpy as np
import pytest

from host.base.refused import Refused
from host.cranklevel import rigfold
from tests.test_crankrig_engine import Machine, engine


class _Stops:
    """The admission's epoch and check, as StopAdmission exposes them (the epoch moves on a Stop's admission)."""

    def __init__(self):
        self.epoch = 0
        self.pending = False

    def check(self, epoch):
        if epoch != self.epoch:
            raise ValueError("not run: a Stop came since")


def _rig(state="stopped"):
    m = Machine(state=state)
    eng = engine(m)
    eng.zero_deg = np.array([200.0, 0, 0, 0, 0, 0])  # leg 0's zero beyond half a turn: it folds
    eng.th_now = lambda: np.zeros(6)
    stops = _Stops()
    eng.stop_epoch = lambda: stops.epoch
    eng.check_stop = stops.check
    eng.stop_pending = lambda: stops.pending
    return m, eng, stops


def test_a_stop_admitted_during_the_fold_refuses_its_enable():
    m, eng, stops = _rig()

    def persist(e, legs, th):  # the zero is saved; a Stop is admitted meanwhile (its G474 stop already went out)
        stops.epoch += 1

    eng.persist_zero = persist
    rigfold.fold_zero(eng, [0])
    rigfold.wait(eng)  # (the relabel and the Enable run on the fold's worker, outside the tick's lock: #255)
    assert ("enable", None) not in m.powers, "the fold re-enabled the machine after a Stop"
    assert eng.task.startswith("folded; enable refused")


def test_an_undisturbed_fold_enables_as_before():
    m, eng, _ = _rig()
    eng.persist_zero = lambda e, legs, th: None
    rigfold.fold_zero(eng, [0])
    rigfold.wait(eng)  # (the relabel and the Enable run on the fold's worker, outside the tick's lock: #255)
    assert ("enable", None) in m.powers


def test_an_enable_is_refused_while_a_stop_is_pending():
    m, eng, stops = _rig()
    stops.pending = True
    with pytest.raises(Refused, match="Stop is pending"):
        eng.begin_enable()
    assert ("enable", None) not in m.powers
