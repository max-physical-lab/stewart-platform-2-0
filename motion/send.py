"""The one door to the machine: a θ trajectory run on the legs daemon (host/legs/daemon.py, POST /api/start mode traj), the cap
as its `peak` (the daemon refuses a sample step past it). P1.10 replaces the daemon by the hub's `legs.start` (the same traj,
dt, peak, gate): only this file changes then."""

from __future__ import annotations

import json
import time
import urllib.request

import numpy as np

from host import paths


def url() -> str:
    return paths.url("legsd")


def _call(base: str, verb: str, body: dict | None = None, timeout: float = 30.0) -> dict:
    data = None if body is None else json.dumps(body).encode()
    with urllib.request.urlopen(urllib.request.Request(f"{base}/api/{verb}", data=data), timeout=timeout) as r:
        return json.loads(r.read())


def status(base: str) -> dict:
    return _call(base, "status")


def run(base: str, traj: np.ndarray, dt: float, peak: float, gate: float | None = None, wall: float | None = None) -> dict:
    """Start the traj, wait for it to end; its last status `run` (phase done | aborted, the stat line). RuntimeError: refused."""
    before = (status(base).get("run") or {}).get("n", 0)
    body = {"mode": "traj", "traj": np.round(traj, 4).tolist(), "dt": dt, "peak": peak}
    if gate is not None:
        body["gate"] = gate
    res = _call(base, "start", body)
    if not res.get("ok"):
        raise RuntimeError(f"refused: {res.get('msg')}")
    end = time.time() + (wall or (len(traj) * dt * 2 + 60))
    while time.time() < end:
        r = status(base).get("run") or {}
        if r.get("n", 0) > before and r.get("phase") in ("done", "aborted") and (r.get("stat") is not None or not r.get("file")):
            return r
        time.sleep(0.5)
    raise TimeoutError("the run did not end in time (it may still be running: lg st / lg stop)")
