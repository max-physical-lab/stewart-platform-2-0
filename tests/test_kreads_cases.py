"""The kernel's reads (SP2_KREADS=1, balance/fwread.py) against the closures (0) past
tests/test_kreads.py's story, bit for bit after each step, the kernel's copies of each fit (DF PHASE,
PERIOD, ORIGIN, LAST, DI FITV) too, brought up to date as every kernel run does first (`_kernel`):
a stall trip cleared over the buses (0x3D) then a release; a drive that serves nothing (dead: its
reads unanswered till the firmware faults); a stop while a read's reply is on a bus (KF[ON] drops
with it in flight); a session pickled and restored while a read is out (the views bound again).
The same numba arithmetic on either path: exact on any platform."""

import json

import numpy as np

from balance import canbank as CB
from balance import f5slots as S
from host import snapshot
from host.live import Live
from tests.stories import STEPS

ENABLE, MOVE = STEPS[1][0], ({"type": "mode", "mode": "move"}, {"type": "move", "target": [0] * 6, "speed": 1})


def _fw(s):
    return s.runner.machine.fw


def _state(s) -> dict:
    p, fw = s.plant, _fw(s)
    if fw.banked:
        fw._kernel()  # the kernel's copies as its next run takes them (host/fwkernel.py _elig)
    d = {k: getattr(p.d, k).tobytes() for k in ("qpos", "qvel", "act", "qacc_warmstart")}
    d["drives"] = [(dv.enabled, dv.tripped, dv.theta, dv.omega, dv.zero_at, dv.delta, dv.servo.r, dv.servo.target,
                    dv.heard, dv.dropped, dv.served, dv.n) for dv in p.drives]
    d["fw"] = (fw.state, tuple(fw.drives), fw.fault, np.array([fw.wake]).tobytes(), fw.DF.tobytes(), np.delete(fw.DI, S.KASK, axis=1).tobytes(),
               fw.KF.tobytes(), fw.WR.tobytes(), fw.BI.tobytes(), fw.PL.tobytes())
    d["ticks"] = [a.tobytes() for a in fw.tickbank.arrays[:4]]
    d["s"], d["load"] = p.s, p.load.tobytes()
    return d


def _frame(s) -> str:
    f = s._frame()
    f.pop("w")  # its wall clock (host/report.py)
    return json.dumps(f, sort_keys=True, default=str)


def _pair(rig, monkeypatch) -> list:
    out = []
    for k in ("0", "1"):
        monkeypatch.setenv("SP2_KREADS", k)
        out.append(Live(rig, lambda m: None, seed=11))
    monkeypatch.delenv("SP2_KREADS")
    assert [_fw(s).kreads for s in out] == [False, True]
    return out


def _go(pair, seconds: float, *cmds, dt: float = 0.05) -> None:
    """Commands, then `seconds` in steps of dt, the two compared after each."""
    for s in pair:
        for c in cmds:
            s._apply(c)
    t = 0.0
    while t < seconds - 1e-9:
        for s in pair:
            s.runner.advance(s.plant.t + dt)
            s._power()
        assert _state(pair[0]) == _state(pair[1]), (cmds, t)
        assert _frame(pair[0]) == _frame(pair[1]), (cmds, t)
        t += dt


def _until(pair, cond, limit: float = 1.0, dt: float = 1e-4) -> None:
    """Both on in lockstep, a plant step at a time, until cond(the kernel's session) holds."""
    t = 0.0
    while not cond(pair[1]):
        for s in pair:
            s.runner.advance(s.plant.t + dt)
        t += dt
        assert t < limit, "never happened"


def _in_flight(kind):
    def cond(s) -> bool:
        B = _fw(s).bus[0].bank
        return any(B.k[b, (B.i[b, CB.HEAD] + j) % B.k.shape[1], 0] == kind
                   for b in range(B.i.shape[0]) for j in range(B.i[b, CB.LEN]))
    return cond


def _on(pair) -> None:
    _go(pair, STEPS[0][1])  # the boot
    _go(pair, 0.3, ENABLE)
    _go(pair, 0.6, *MOVE)
    assert {_fw(s).state for s in pair} == {"on"}


def test_a_stall_trip_cleared_then_released(rig_json, monkeypatch):
    pair = _pair(rig_json, monkeypatch)
    _on(pair)
    for s in pair:
        s.plant.drives[2].stall_err = 1e-4  # trips at once under load (0x9D as if written so)
    _go(pair, 0.6)
    assert _fw(pair[1]).state == "fault" and "tripped" in _fw(pair[1]).drives
    _go(pair, 1.6, {"type": "power", "action": "clear"})
    # the tripped leg let the plate tilt past RELEASE_TILT (7.6° on the built geometry): a person's release, a hand on the plate (powerrules)
    _go(pair, 0.5, {"type": "power", "action": "release", "force": True, "hand_on_plate": True})
    assert _fw(pair[1]).state == "off" and _fw(pair[1]).asks.sum() > 50


def test_a_dead_drive_faults_the_firmware(rig_json, monkeypatch):
    pair = _pair(rig_json, monkeypatch)
    _on(pair)
    for s in pair:
        s.plant.drives[4].busy = np.inf  # serves nothing again: its reads go unanswered
    _go(pair, 0.5)
    fw = _fw(pair[1])
    assert fw.state == "fault" and "4" in fw.fault, fw.fault


def test_a_stop_with_a_reply_on_the_bus(rig_json, monkeypatch):
    pair = _pair(rig_json, monkeypatch)
    _on(pair)
    _until(pair, _in_flight(CB.REPLY))
    _go(pair, 0.4, {"type": "power", "action": "stop"}, dt=0.01)
    assert _fw(pair[1]).KF[S.ON] == 0  # not streaming: the kernel's slots and replies none
    _go(pair, 0.4, ENABLE)


def test_a_session_restored_mid_read(rig_json, monkeypatch, tmp_path):
    pair = _pair(rig_json, monkeypatch)
    _on(pair)
    _until(pair, _in_flight(CB.ASK))
    snapshot.save(pair[1], tmp_path / "snap.pkl")
    monkeypatch.setenv("SP2_KREADS", "1")
    b = Live(rig_json, lambda m: None, seed=99)
    monkeypatch.delenv("SP2_KREADS")
    snapshot.restore(b, tmp_path / "snap.pkl")
    assert np.shares_memory(_fw(b).read_slot, _fw(b).DF)  # its views of the restored arrays (__setstate__)
    pair = [pair[0], b]
    assert _state(pair[0]) == _state(pair[1])
    _go(pair, 0.6, {"type": "mode", "mode": "balance"})
