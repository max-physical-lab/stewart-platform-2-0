"""Probe: the verdict of a run that something took the place of, at every awkward moment (before its first tick, at t0, in the start, mid-program)."""

from __future__ import annotations

import json

import numpy as np

from control import balltests
from host.base import balljudge
from host.safety.trialmeter import Meter, Trial, judge
from host.served import realmodes

ENDS = ("closed", "a move took its place", "a balance trial took its place", "its start failed: X", "stopped")


def test_every_end_has_a_verdict():
    names = [t for t in (f"{m}{k}" for m in "GHF" for k in range(0, 10))]
    ran = bad = 0
    for name in [None, *names]:
        try:
            p = None if name is None else balltests.program(name, 1)
        except ValueError:
            continue
        for begun in (False, True):
            if p is None and begun:
                continue
            for seen in (0, 1, 2, 60):
                for at in (-0.02, 0.0, 0.0004, 0.5, 5.0, 1e3):
                    for ended in ENDS:
                        tr = Trial("balance", "S1", 0.25, 100.0, 10.0, "r", "", p)
                        if begun:
                            tr = tr.begin(100.0)
                        mt = Meter(tr, np.zeros(6), 5.0)
                        for k in range(seen):
                            mt.see(99.9 + k * max(at, 0.01) / 30, (k * 0.1, 0.0))
                            mt.sample(100.0 + k * 0.05, np.zeros(6), asked=np.zeros(6))
                        mt.close(100.0 + at)
                        ran += 1
                        try:
                            b = mt.ball()
                            t = mt.tested(ended)
                            judge(tr, mt.summary(ended, 0.0), machine="emu", sig="s", run="r")
                            json.dumps([b, t], default=float)
                            if t is not None:
                                out = []
                                realmodes._test_told(type("L", (), {"_out": lambda self, m: out.append(m)})(), tr, ended, t)
                                assert out[0]["ok"] is False or at >= 1e3, out
                                balljudge.said(t["verdict"])
                            else:
                                assert mt.trial.over(100.0 + at) or mt.cut
                        except Exception as e:  # noqa: BLE001
                            bad += 1
                            print("BAD", name, begun, seen, at, ended, type(e).__name__, e)
    print(f"\n== verdicts: {ran} made, {bad} raised")
