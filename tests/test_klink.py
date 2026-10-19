"""The USB link as arrays the plant's kernel pumps (balance/usblink.py, host/usbring.py) against
Python's pipes (SP2_KLINK=0: host/usb.py Pipe), one seed, the same commands, bit for bit after each:
MuJoCo's state, the drives', the firmware's, the link's draws and the status the host last read, every
frame the pages get. tests/test_live_parity.py's story: a cold machine's boot, enable, a move, a
balanced drop, a stop, a release (the firmware on and not: the kernel's pumps and Python's)."""

import json
from typing import Any

import numpy as np

from balance import usblink as L
from host.live import Live
from tests.test_kreads import _state
from tests.test_live_parity import STEPS


def _session(rig, klink: bool, monkeypatch) -> Any:  # (Live: its runner is made later)
    monkeypatch.setenv("SP2_KLINK", "1" if klink else "0")
    s = Live(rig, lambda m: None, seed=11)
    monkeypatch.delenv("SP2_KLINK")
    return s


def _link(s) -> tuple:
    link = s.runner.link
    st = link.status
    return (link.LK[L.K], link.u.U.tobytes(), st.t.tobytes(), st.q.tobytes(), st.state, st.drives, st.fault,
            st.clearable, np.array([st.now, st.off, link.wake]).tobytes())  # (bytes: NaN is NaN)


def test_the_kernels_link_is_pythons(rig_json, monkeypatch):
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
        assert _link(old) == _link(new), cmd
        assert frames[0] == frames[1], cmd
    assert old.runner.link.ring is None and new.runner.link.ring is not None
    sent = new.runner.link.ring.counts()
    assert sent["down"][0] == old.runner.link.down.sent and sent["up"][0] == old.runner.link.up.sent > 1000
    assert np.isfinite(new.runner.machine.fw.q).all()
