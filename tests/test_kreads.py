"""The firmware's reads as data the plant's kernel answers (balance/fwread.py, host/fwreads.py _kask)
against the closures they replace (SP2_KREADS=0: host/fwreads.py _request), one seed, the same
commands, bit for bit after each — MuJoCo's state, the drives', the firmware's (its reads, each drive's
tick fit), every frame the pages get. A cold machine (tests/test_live_parity.py's story): the boot's
reads over the CAN buses, enable, a move, a balanced drop, a stop, a release. The same numba arithmetic
on either path: exact on any platform (more cases: tests/test_kreads_cases.py)."""

import json
from typing import Any

import numpy as np

from balance import f5slots as S
from host.live import Live
from tests.test_live_parity import STEPS


def _state(s) -> dict:
    p, fw = s.plant, s.runner.machine.fw
    d = {k: getattr(p.d, k).tobytes() for k in ("qpos", "qvel", "act", "qacc_warmstart")}
    d["drives"] = [(dv.enabled, dv.tripped, dv.theta, dv.omega, dv.zero_at, dv.delta, dv.servo.r, dv.servo.target,
                    dv.heard, dv.dropped, dv.served, dv.n) for dv in p.drives]
    if fw.banked:
        fw._kernel()  # the kernel's copies of each fit (DF PHASE … LAST, DI FITV) as its next run takes them (_elig)
    d["fw"] = (fw.state, tuple(fw.drives), fw.fault, fw.wake, fw.DF.tobytes(), np.delete(fw.DI, S.KASK, axis=1).tobytes(), fw.target.tobytes(),
               fw.WR.tobytes(), fw.BI.tobytes())
    d["ticks"] = [a.tobytes() for a in fw.tickbank.arrays[:2]]
    d["s"], d["load"] = p.s, p.load.tobytes()
    return d


def _session(rig, kreads: bool, monkeypatch) -> Any:  # (Live: its runner is made later)
    monkeypatch.setenv("SP2_KREADS", "1" if kreads else "0")
    s: Any = Live(rig, lambda m: None, seed=11)
    monkeypatch.delenv("SP2_KREADS")
    assert s.runner.machine.fw.kreads == kreads
    return s


def test_the_kernels_reads_are_the_closures(rig_json, monkeypatch):
    old, new = _session(rig_json, False, monkeypatch), _session(rig_json, True, monkeypatch)
    for cmd, seconds in STEPS:
        frames = []
        for s in (old, new):
            if cmd:
                s._apply(cmd)
            s.runner.advance(s.plant.t + seconds)
            s._power()
            f = s._frame()
            f.pop("w")  # its wall clock (host/report.py)
            frames.append(json.dumps(f, sort_keys=True, default=str))
        assert _state(old) == _state(new), cmd
        assert frames[0] == frames[1], cmd
    fw = new.runner.machine.fw
    assert fw.asks.sum() > 50 and np.isfinite(fw.q).all()  # the whole story read (the boot's flags, positions)
