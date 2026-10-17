"""The motion space from Python: design/space_server.mjs over JSON lines.

The same web/motion code the pages run, not a port: one node process per
Python process (started on first use, stopped at exit); each Space is a
platform of its own on it, starting at home and carrying its IK branch, so
every query walks on from where the last one left it.

    s = Space()
    w = s.segment([0, -60, 0, 0, 0, 0])   # Walk(pose≈[0, -44.5, …], u≈0.74, stop={…, 'text': …})

Poses are [x, y, z mm, roll, pitch, yaw deg] relative to home (web/kin).
A stop is the violation that ends a walk (web/motion/kinematic.js), with
'text', a one-line description; None means the target was reached.
"""

from __future__ import annotations

import atexit
import json
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent


class SpaceError(RuntimeError):
    pass


class _Server:
    def __init__(self):
        self.proc = subprocess.Popen(["node", str(ROOT / "design" / "space_server.mjs")], cwd=ROOT,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, bufsize=1)
        self.lock, self.next = threading.Lock(), 0
        ready = self._read()
        self.signature, self.margin = ready["signature"], ready["margin"]

    def _read(self) -> dict:
        line = self.proc.stdout.readline()
        if not line:
            raise SpaceError(f"design/space_server.mjs stopped:\n{self.proc.stderr.read()}")
        return json.loads(line)

    def request(self, op: str, **kw) -> dict:
        with self.lock:
            self.next += 1
            self.proc.stdin.write(json.dumps({"id": self.next, "op": op, **kw}) + "\n")
            self.proc.stdin.flush()
            out = self._read()
        if "error" in out:
            raise SpaceError(f"{op}: {out['error']}")
        if out.get("id") != self.next:
            raise SpaceError(f"{op}: answer {out.get('id')} to request {self.next}")
        return out

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.stdin.close()
            self.proc.wait(timeout=10)


_server: _Server | None = None


def server() -> _Server:
    """The process-wide server (started on first use)."""
    global _server
    if _server is None:
        _server = _Server()
        atexit.register(_server.close)
    return _server


@dataclass
class Walk:
    pose: np.ndarray  # the last feasible pose on the line
    u: float  # how far along it, 0..1
    stop: dict | None  # what ended it there (None: reached)


def _pose(v) -> list[float]:
    v = [float(x) for x in np.ravel(v)]
    if len(v) != 6:
        raise ValueError(f"a pose has 6 coordinates, got {len(v)}")
    return v


class Space:
    """A platform walking the motion space (starts at home)."""

    def __init__(self, srv: _Server | None = None):
        self.srv = srv or server()
        self.session = self.srv.request("open")["session"]

    def _ask(self, op: str, **kw) -> dict:
        return self.srv.request(op, session=self.session, **kw)

    def reset(self) -> None:
        """Back to home."""
        self._ask("reset")

    def check(self, pose) -> dict | None:
        """The stop at `pose` (None: feasible, and the platform moves there)."""
        return self._ask("check", pose=_pose(pose))["stop"]

    def segment(self, to, meshes: bool = True) -> Walk:
        """Walk the straight line to `to`; the platform ends at the walk's pose.
        meshes: False = the kinematic constraints only (IK, joint tables)."""
        out = self._ask("segment", to=_pose(to), meshes=meshes)
        return Walk(np.array(out["pose"]), out["u"], out["stop"])

    def slice(self, axis: int, sign: int) -> dict:
        """The feasible interval's end along one axis from the current pose:
        {'kinematic', 'scan', 'certify'} -> {'value', 'stop'} (certify is exact)."""
        return {k: v for k, v in self._ask("slice", axis=axis, sign=sign).items() if k != "id"}

    def pose(self) -> np.ndarray:
        return np.array(self._ask("state")["pose"])

    def crank_deg(self) -> np.ndarray:
        """Crank angles (web/kin q[0], deg) at the current pose."""
        return np.array(self._ask("state")["crankDeg"])
